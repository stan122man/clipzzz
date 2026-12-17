from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import logging
import re
import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlparse
import urllib.request
import xml.etree.ElementTree as ET
from uuid import uuid4
from weakref import WeakValueDictionary

_LOG = logging.getLogger(__name__)
_XML_DANGEROUS_DECL_RE = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)

from ..db import Database
from ..domain import canonical_json
from .notifications import NotificationService


class DiscoveryError(RuntimeError):
    pass


MAX_FEED_BYTES = 2 * 1024 * 1024
ALLOWED_KINDS = {"rss_atom", "authorised_metadata"}
ALLOWED_PERMISSIONS = {"official_api", "public_feed", "owned_or_licensed"}
ALLOWED_CONTENT_TYPES = {"application/atom+xml", "application/rss+xml", "application/xml", "text/xml"}


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _clean(value: Optional[str], limit: int) -> str:
    return " ".join((value or "").split()).strip()[:limit]


def _child_text(element: ET.Element, names: set[str], limit: int = 500) -> str:
    for child in element.iter():
        if child is element:
            continue
        if _local_name(child.tag) in names and child.text:
            return _clean(child.text, limit)
    return ""


class DiscoveryService:
    """Metadata-only feed discovery with no media ingestion capability."""

    def __init__(self, db: Database, notifications: NotificationService | None = None) -> None:
        self.db = db
        self.notifications = notifications
        self._scheduler_stop = threading.Event()
        self._scheduler_thread: threading.Thread | None = None
        self._check_locks_guard = threading.Lock()
        self._check_locks: WeakValueDictionary[str, threading.Lock] = WeakValueDictionary()

    def _monitor_lock(self, monitor_id: str) -> threading.Lock:
        with self._check_locks_guard:
            lock = self._check_locks.get(monitor_id)
            if lock is None:
                lock = threading.Lock()
                self._check_locks[monitor_id] = lock
            return lock

    @staticmethod
    def _parse_database_time(value: Optional[str]) -> Optional[datetime]:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _next_check_at(self, row: dict[str, Any]) -> Optional[str]:
        if not row.get("schedule_enabled") or not row.get("enabled"):
            return None
        base = self._parse_database_time(row.get("last_checked_at") or row.get("updated_at") or row.get("created_at"))
        if base is None:
            return None
        return (base + timedelta(minutes=int(row["check_interval_minutes"]))).isoformat()

    def start_scheduler(self) -> None:
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            return
        self._scheduler_stop.clear()
        self._scheduler_thread = threading.Thread(target=self._scheduler_loop, name="stanley-discovery-scheduler", daemon=True)
        self._scheduler_thread.start()

    def stop_scheduler(self) -> None:
        self._scheduler_stop.set()
        thread = self._scheduler_thread
        if thread and thread.is_alive():
            thread.join(timeout=16)
        self._scheduler_thread = None

    def _scheduler_loop(self) -> None:
        while not self._scheduler_stop.is_set():
            try:
                self._run_due_once()
            except Exception:
                _LOG.exception("Discovery scheduler tick failed; retrying on next interval")
            self._scheduler_stop.wait(30)

    def _run_due_once(self, now: Optional[datetime] = None) -> list[str]:
        current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        rows = self.db.query_all(
            "SELECT * FROM discovery_monitors WHERE enabled=1 AND schedule_enabled=1 ORDER BY created_at"
        )
        checked: list[str] = []
        for row in rows:
            if self._scheduler_stop.is_set():
                break
            next_at = self._next_check_at(row)
            due_at = self._parse_database_time(next_at)
            if due_at is not None and due_at > current:
                continue
            try:
                self.check(str(row["id"]))
            except DiscoveryError:
                pass
            checked.append(str(row["id"]))
        return checked

    @staticmethod
    def _validate_locator_syntax(locator: str) -> str:
        value = locator.strip()
        if len(value) > 2048:
            raise DiscoveryError("monitor URL is too long")
        parsed = urlparse(value)
        if parsed.scheme.lower() != "https":
            raise DiscoveryError("monitor URL must use HTTPS")
        if not parsed.hostname or parsed.username or parsed.password:
            raise DiscoveryError("monitor URL must have a public hostname and no credentials")
        if parsed.port not in {None, 443}:
            raise DiscoveryError("monitor URL may only use the standard HTTPS port")
        host = parsed.hostname.rstrip(".").casefold()
        if host == "localhost" or host.endswith(".local"):
            raise DiscoveryError("monitor URL must use a public hostname")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and (address.is_multicast or not address.is_global):
            raise DiscoveryError("monitor URL cannot target a private or local address")
        return value

    def _resolve_and_validate_feed_url(self, locator: str) -> tuple[str, list[str]]:
        value = self._validate_locator_syntax(locator)
        host = urlparse(value).hostname
        try:
            addresses = [item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]
        except OSError as exc:
            raise DiscoveryError(f"monitor hostname could not be resolved: {exc}") from exc
        if not addresses:
            raise DiscoveryError("monitor hostname did not resolve")
        validated_ips: list[str] = []
        seen: set[str] = set()
        for raw in addresses:
            try:
                address = ipaddress.ip_address(raw)
            except ValueError as exc:
                raise DiscoveryError("monitor hostname returned an invalid address") from exc
            if address.is_multicast or not address.is_global:
                raise DiscoveryError("monitor hostname resolved to a private or local address")
            if raw not in seen:
                seen.add(raw)
                validated_ips.append(raw)
        return value, validated_ips

    def _validate_feed_url(self, locator: str, *, pinned_target: Optional[dict[str, list[str]]] = None) -> str:
        safe_url, validated_ips = self._resolve_and_validate_feed_url(locator)
        host = (urlparse(safe_url).hostname or "").casefold()
        if pinned_target is not None:
            pinned_target[host] = validated_ips
        else:
            lock = getattr(self, "_pinned_lock", None)
            if lock is None:
                lock = threading.Lock()
                self._pinned_lock = lock
            with lock:
                pinned = getattr(self, "_pinned_ips", None)
                if pinned is None:
                    pinned = {}
                    self._pinned_ips = pinned
                pinned[host] = validated_ips
        return safe_url

    def _fetch_feed(self, locator: str) -> bytes:
        service = self
        request_pinned: dict[str, list[str]] = {}

        def _validate_for_request(url: str) -> str:
            # Support test monkeypatches that replace _validate_feed_url with a 1-arg function.
            try:
                return service._validate_feed_url(url, pinned_target=request_pinned)
            except TypeError:
                return service._validate_feed_url(url)

        safe_url = _validate_for_request(locator)

        class SafeRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
                resolved_url = _validate_for_request(newurl)
                return super().redirect_request(req, fp, code, msg, headers, resolved_url)

        class PinnedHTTPSConnection(http.client.HTTPSConnection):
            def connect(self) -> None:
                host_key = (self.host or "").casefold()
                targets = request_pinned.get(host_key)
                if not targets:
                    fallback = getattr(service, "_pinned_ips", {}).get(host_key)
                    if isinstance(fallback, str):
                        targets = [fallback]
                    elif isinstance(fallback, list):
                        targets = list(fallback)
                if not targets:
                    raise DiscoveryError("monitor hostname was not pre-validated")
                last_exc: Optional[OSError] = None
                for target_ip in targets:
                    raw_sock = None
                    try:
                        raw_sock = socket.create_connection((target_ip, self.port), self.timeout, self.source_address)
                        self.sock = self._context.wrap_socket(raw_sock, server_hostname=self.host)
                        return
                    except OSError as exc:
                        last_exc = exc
                        if raw_sock is not None:
                            try:
                                raw_sock.close()
                            except OSError:
                                pass
                raise last_exc or DiscoveryError("monitor connection failed")

        class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
            def https_open(self, req: urllib.request.Request) -> Any:
                return self.do_open(
                    lambda host, **kwargs: PinnedHTTPSConnection(
                        host,
                        context=ssl.create_default_context(),
                        **kwargs,
                    ),
                    req,
                )

        request = urllib.request.Request(
            safe_url,
            headers={"Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml", "User-Agent": "Clipzzz metadata-monitor"},
        )
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({}), SafeRedirect(), PinnedHTTPSHandler()).open(request, timeout=15) as response:
                content_type = response.headers.get_content_type().lower()
                if content_type not in ALLOWED_CONTENT_TYPES:
                    raise DiscoveryError(f"monitor returned unsupported content type: {content_type}")
                declared = response.headers.get("Content-Length")
                if declared and int(declared) > MAX_FEED_BYTES:
                    raise DiscoveryError("monitor response exceeds the 2 MB metadata limit")
                payload = response.read(MAX_FEED_BYTES + 1)
        except DiscoveryError:
            raise
        except (OSError, ValueError) as exc:
            raise DiscoveryError(f"monitor check failed: {exc}") from exc
        if len(payload) > MAX_FEED_BYTES:
            raise DiscoveryError("monitor response exceeds the 2 MB metadata limit")
        return payload

    @staticmethod
    def _parse_feed(payload: bytes) -> list[dict[str, Any]]:
        if _XML_DANGEROUS_DECL_RE.search(payload):
            raise DiscoveryError("monitor XML contains disallowed DOCTYPE or ENTITY declarations")
        # Use Expat handlers directly so UTF-16/UTF-32 BOM-encoded DOCTYPE/ENTITY
        # declarations cannot bypass the ASCII byte regex.
        from xml.parsers import expat

        guard = expat.ParserCreate()

        def _forbid_dtd(*_args: Any, **_kwargs: Any) -> None:
            raise DiscoveryError("monitor XML contains disallowed DOCTYPE or ENTITY declarations")

        guard.StartDoctypeDeclHandler = _forbid_dtd
        guard.EntityDeclHandler = _forbid_dtd
        guard.UnparsedEntityDeclHandler = _forbid_dtd
        guard.ExternalEntityRefHandler = lambda *_a, **_kw: (_forbid_dtd(), 0)[1]
        try:
            guard.Parse(payload, True)
            root = ET.fromstring(payload)
        except DiscoveryError:
            raise
        except (ET.ParseError, expat.ExpatError) as exc:
            raise DiscoveryError(f"monitor returned invalid RSS/Atom XML: {exc}") from exc
        elements = [item for item in root.iter() if _local_name(item.tag) in {"item", "entry"}]
        items: list[dict[str, Any]] = []
        for element in elements[:200]:
            title = _child_text(element, {"title"}, 500)
            description = _child_text(element, {"description", "summary", "content"}, 4000)
            external_id = _child_text(element, {"guid", "id"}, 1000)
            published = _child_text(element, {"pubdate", "published", "updated"}, 200)
            author = _child_text(element, {"author", "creator", "name"}, 300)
            source_url = ""
            for child in element:
                if _local_name(child.tag) != "link":
                    continue
                href = child.attrib.get("href") or child.text or ""
                if child.attrib.get("rel", "alternate") in {"alternate", ""} and href:
                    source_url = _clean(href, 2048)
                    break
            if source_url and urlparse(source_url).scheme.lower() not in {"http", "https"}:
                source_url = ""
            if not title:
                continue
            if not external_id:
                seed = f"{source_url}|{title}|{published}".encode("utf-8")
                external_id = hashlib.sha256(seed).hexdigest()
            items.append(
                {"external_id": external_id, "title": title, "description": description, "author": author or None, "published_at": published or None, "source_url": source_url or None}
            )
        return items

    def _monitor(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row["id"], "profile_id": row["profile_id"], "name": row["name"], "kind": row["kind"],
            "locator": row["locator"], "permission_basis": row["permission_basis"], "enabled": bool(row["enabled"]),
            "check_interval_minutes": row["check_interval_minutes"], "last_checked_at": row["last_checked_at"],
            "last_success_at": row["last_success_at"], "last_error": row["last_error"], "created_at": row["created_at"],
            "schedule_enabled": bool(row.get("schedule_enabled", 0)), "next_check_at": self._next_check_at(row),
        }

    def create(self, profile_id: str, name: str, kind: str, locator: str, permission_basis: str, check_interval_minutes: int = 360) -> dict[str, Any]:
        if not self.db.query_one("SELECT id FROM page_profiles WHERE id=?", (profile_id,)):
            raise DiscoveryError("profile not found")
        clean_name = " ".join(name.split()).strip()
        if not clean_name or len(clean_name) > 120:
            raise DiscoveryError("monitor name must be between 1 and 120 characters")
        if kind not in ALLOWED_KINDS:
            raise DiscoveryError(f"monitor kind must be one of {sorted(ALLOWED_KINDS)}")
        if permission_basis not in ALLOWED_PERMISSIONS:
            raise DiscoveryError(f"permission basis must be one of {sorted(ALLOWED_PERMISSIONS)}")
        url = self._validate_locator_syntax(locator)
        interval = int(check_interval_minutes)
        if not 15 <= interval <= 10080:
            raise DiscoveryError("monitor interval must be between 15 and 10080 minutes")
        monitor_id = f"monitor-{uuid4().hex}"
        try:
            self.db.execute(
                """INSERT INTO discovery_monitors(id,profile_id,name,kind,locator,permission_basis,check_interval_minutes)
                VALUES (?,?,?,?,?,?,?)""",
                (monitor_id, profile_id, clean_name, kind, url, permission_basis, interval),
            )
        except Exception as exc:
            if "UNIQUE" in str(exc).upper():
                raise DiscoveryError("this feed is already monitored for the page") from exc
            raise
        row = self.db.query_one("SELECT * FROM discovery_monitors WHERE id=?", (monitor_id,))
        if not row:
            raise DiscoveryError("monitor did not persist")
        return self._monitor(row)

    def list(self, profile_id: Optional[str] = None) -> list[dict[str, Any]]:
        if profile_id:
            rows = self.db.query_all("SELECT * FROM discovery_monitors WHERE profile_id=? ORDER BY created_at DESC", (profile_id,))
        else:
            rows = self.db.query_all("SELECT * FROM discovery_monitors ORDER BY created_at DESC")
        return [self._monitor(row) for row in rows]

    def set_enabled(self, monitor_id: str, enabled: bool) -> dict[str, Any]:
        if not self.db.query_one("SELECT id FROM discovery_monitors WHERE id=?", (monitor_id,)):
            raise DiscoveryError("monitor not found")
        self.db.execute("UPDATE discovery_monitors SET enabled=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (int(enabled), monitor_id))
        row = self.db.query_one("SELECT * FROM discovery_monitors WHERE id=?", (monitor_id,))
        return self._monitor(row or {})

    def set_schedule_enabled(self, monitor_id: str, enabled: bool) -> dict[str, Any]:
        if not self.db.query_one("SELECT id FROM discovery_monitors WHERE id=?", (monitor_id,)):
            raise DiscoveryError("monitor not found")
        self.db.execute(
            "UPDATE discovery_monitors SET schedule_enabled=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (int(enabled), monitor_id),
        )
        row = self.db.query_one("SELECT * FROM discovery_monitors WHERE id=?", (monitor_id,))
        return self._monitor(row or {})

    def check(self, monitor_id: str) -> dict[str, Any]:
        with self._monitor_lock(monitor_id):
            monitor = self.db.query_one("SELECT * FROM discovery_monitors WHERE id=?", (monitor_id,))
            if not monitor:
                raise DiscoveryError("monitor not found")
            if not monitor["enabled"]:
                raise DiscoveryError("monitor is disabled")
            try:
                items = self._parse_feed(self._fetch_feed(monitor["locator"]))
                new_count = 0
                with self.db.transaction() as connection:
                    for item in items:
                        existing = connection.execute(
                            "SELECT id FROM discovered_items WHERE monitor_id=? AND external_id=?", (monitor_id, item["external_id"])
                        ).fetchone()
                        if existing:
                            connection.execute(
                                """UPDATE discovered_items SET title=?,description=?,author=?,published_at=?,source_url=?,
                                metadata_json=?,last_seen_at=CURRENT_TIMESTAMP WHERE id=?""",
                                (item["title"], item["description"], item["author"], item["published_at"], item["source_url"], canonical_json({"feed_kind": monitor["kind"]}), existing["id"]),
                            )
                        else:
                            new_count += 1
                            connection.execute(
                                """INSERT INTO discovered_items(
                                id,monitor_id,external_id,title,description,author,published_at,source_url,status,metadata_json
                                ) VALUES (?,?,?,?,?,?,?,?, 'local_file_required', ?)""",
                                (f"discovered-{uuid4().hex}", monitor_id, item["external_id"], item["title"], item["description"], item["author"], item["published_at"], item["source_url"], canonical_json({"feed_kind": monitor["kind"]})),
                            )
                    connection.execute(
                        """UPDATE discovery_monitors SET last_checked_at=CURRENT_TIMESTAMP,last_success_at=CURRENT_TIMESTAMP,
                        last_error=NULL,updated_at=CURRENT_TIMESTAMP WHERE id=?""", (monitor_id,)
                    )
            except DiscoveryError as exc:
                self.db.execute(
                    "UPDATE discovery_monitors SET last_checked_at=CURRENT_TIMESTAMP,last_error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (str(exc)[:1000], monitor_id),
                )
                if self.notifications:
                    updated = self.db.query_one("SELECT last_checked_at FROM discovery_monitors WHERE id=?", (monitor_id,)) or {}
                    self.notifications.record(
                        f"monitor:{monitor_id}:error:{updated.get('last_checked_at')}", "monitor", "error",
                        "Discovery check failed", f"{monitor['name']}: {exc}", entity_id=monitor_id,
                        profile_id=monitor.get("profile_id"), action_view="discovery",
                    )
                raise
            if new_count and self.notifications:
                updated = self.db.query_one("SELECT last_checked_at FROM discovery_monitors WHERE id=?", (monitor_id,)) or {}
                self.notifications.record(
                    f"monitor:{monitor_id}:new:{updated.get('last_checked_at')}", "monitor", "info",
                    "New metadata discovered", f"{monitor['name']}: {new_count} new item{'s' if new_count != 1 else ''} waiting for a local file.",
                    entity_id=monitor_id, profile_id=monitor.get("profile_id"), action_view="discovery",
                )
            return {"monitor": self._monitor(self.db.query_one("SELECT * FROM discovery_monitors WHERE id=?", (monitor_id,)) or {}), "seen": len(items), "new": new_count, "items": self.list_items(monitor_id=monitor_id, limit=200)}

    def _get_item(self, item_id: str) -> Optional[dict[str, Any]]:
        row = self.db.query_one(
            """SELECT i.*,m.profile_id,m.name AS monitor_name FROM discovered_items i
            JOIN discovery_monitors m ON m.id=i.monitor_id WHERE i.id=?""",
            (item_id,),
        )
        if not row:
            return None
        return {
            "id": row["id"], "monitor_id": row["monitor_id"], "monitor_name": row["monitor_name"], "profile_id": row["profile_id"],
            "external_id": row["external_id"], "title": row["title"], "description": row["description"], "author": row["author"],
            "published_at": row["published_at"], "source_url": row["source_url"], "status": row["status"],
            "local_source_id": row["local_source_id"], "discovered_at": row["discovered_at"], "last_seen_at": row["last_seen_at"],
        }

    def link_local_source(self, item_id: str, source_id: str) -> dict[str, Any]:
        item = self.db.query_one(
            """SELECT i.*,m.profile_id FROM discovered_items i
            JOIN discovery_monitors m ON m.id=i.monitor_id WHERE i.id=?""", (item_id,)
        )
        if not item:
            raise DiscoveryError("discovered item not found")
        source = self.db.query_one("SELECT id FROM sources WHERE id=?", (source_id,))
        if not source:
            raise DiscoveryError("local source not found")
        existing = self.db.query_one("SELECT id FROM discovered_items WHERE local_source_id=? AND id<>?", (source_id, item_id))
        if existing:
            raise DiscoveryError("this local source is already linked to another discovered item")
        self.db.execute(
            """UPDATE discovered_items SET local_source_id=?,status='linked',last_seen_at=CURRENT_TIMESTAMP
            WHERE id=?""", (source_id, item_id)
        )
        linked = self._get_item(item_id)
        if not linked:
            raise DiscoveryError("discovery link did not persist")
        return linked

    def unlink_local_source(self, item_id: str) -> dict[str, Any]:
        item = self.db.query_one("SELECT * FROM discovered_items WHERE id=?", (item_id,))
        if not item:
            raise DiscoveryError("discovered item not found")
        self.db.execute(
            """UPDATE discovered_items SET local_source_id=NULL,status='local_file_required',last_seen_at=CURRENT_TIMESTAMP
            WHERE id=?""", (item_id,)
        )
        unlinked = self._get_item(item_id)
        if not unlinked:
            raise DiscoveryError("discovery unlink did not persist")
        return unlinked

    def list_items(self, monitor_id: Optional[str] = None, profile_id: Optional[str] = None, query: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if monitor_id:
            clauses.append("i.monitor_id=?"); params.append(monitor_id)
        if profile_id:
            clauses.append("m.profile_id=?"); params.append(profile_id)
        if query:
            clean = " ".join(query.split()).strip().casefold()
            if len(clean) > 200:
                raise DiscoveryError("monitor search query is too long")
            escaped = clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            clauses.append("(LOWER(i.title) LIKE ? ESCAPE '\\' OR LOWER(i.description) LIKE ? ESCAPE '\\' OR LOWER(COALESCE(i.author,'')) LIKE ? ESCAPE '\\')")
            params.extend([pattern, pattern, pattern])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(max(1, min(200, int(limit))))
        rows = self.db.query_all(
            f"""SELECT i.*,m.profile_id,m.name AS monitor_name FROM discovered_items i
            JOIN discovery_monitors m ON m.id=i.monitor_id{where}
            ORDER BY COALESCE(i.published_at,i.discovered_at) DESC LIMIT ?""", tuple(params)
        )
        return [{
            "id": row["id"], "monitor_id": row["monitor_id"], "monitor_name": row["monitor_name"], "profile_id": row["profile_id"],
            "external_id": row["external_id"], "title": row["title"], "description": row["description"], "author": row["author"],
            "published_at": row["published_at"], "source_url": row["source_url"], "status": row["status"],
            "local_source_id": row["local_source_id"], "discovered_at": row["discovered_at"], "last_seen_at": row["last_seen_at"],
        } for row in rows]
