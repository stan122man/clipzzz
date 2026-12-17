"""Bounded, rebuildable playback storage. Originals and editing assets are never candidates."""
from __future__ import annotations
import logging
import re
import threading
import time
from pathlib import Path
from .media import editor_can_play_audio

HEX_MEDIA = re.compile(r"[a-f0-9]{32,64}(?:\.partial)?\.(?:mp4|wav|json|video\.txt|audio\.txt)$")

class PlaybackStorage:
    def __init__(self, ops):
        self.ops = ops
        self.root = ops.config.cache_dir.resolve()
        self.lock = threading.RLock()
        self.maintenance_lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None
        self.touches = {}

    def start(self):
        def run():
            # Startup grace lets already-open editors renew their working set.
            while not self.stop.wait(300):
                try: self.cleanup()
                except Exception: logging.getLogger(__name__).exception('Playback cache maintenance deferred')
        self.thread = threading.Thread(target=run, name='playback-storage', daemon=True)
        self.thread.start()

    def shutdown(self):
        self.stop.set()
        if self.thread: self.thread.join(timeout=10)

    def touch(self, source_id):
        if not re.fullmatch(r'src-[a-zA-Z0-9_-]+', source_id): return
        with self.lock:
            now = time.time()
            if now - self.touches.get(source_id, 0) < 60: return
            folder = self.root / source_id
            if not folder.is_dir() or not self._inside(folder): return
            marker = folder / '.playback-use'
            if not self._inside(marker): return
            marker.touch()
            self.touches[source_id] = now

    def _inside(self, path):
        # Resolve both containment and every reparse/symlink component. Never
        # follow a junction into an episode folder, even if its name looks safe.
        try:
            path.absolute().relative_to(self.root)
            if path.resolve() != path.absolute(): return False
            for parent in [path, *path.parents]:
                if parent == self.root.parent: break
                if parent.exists() and (parent.is_symlink() or getattr(parent.stat(), 'st_file_attributes', 0) & 1024): return False
            for protected in (self.ops.config.episode_library_dir, self.ops.config.output_dir):
                if protected and path.resolve().is_relative_to(protected.resolve()): return False
            return True
        except (ValueError, OSError): return False

    def limit(self):
        row = self.ops.db.query_one("SELECT value FROM app_preferences WHERE key='playback_cache_limit_gb'")
        try: return max(10, min(500, int(row['value']))) if row else 20
        except (ValueError, TypeError): return 20

    def set_limit(self, gb):
        if type(gb) is not int or not 10 <= gb <= 500: raise ValueError('Choose a cache target between 10 and 500 GB.')
        self.ops.db.execute("INSERT INTO app_preferences(key,value) VALUES ('playback_cache_limit_gb',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(gb),))
        return self.status()

    def busy(self):
        from .codex_agent import active_chat_count
        if active_chat_count(self.ops.db.path): return True
        for query in ["SELECT id FROM processing_jobs WHERE status='running' OR (status='queued' AND COALESCE(pause_requested,0)=0) LIMIT 1",
                      "SELECT id FROM portrait_jobs WHERE status IN ('running','queued') LIMIT 1"]:
            if self.ops.db.query_one(query): return True
        with self.ops.edit_previews.lock:
            return any(j['status'] in ('queued','preparing') and not j['cancel'].is_set() for j in self.ops.edit_previews.jobs.values())

    def entries(self):
        sources = self.ops.db.query_all('SELECT id,original_path,proxy_path,audio_path,size_bytes,audio_codec FROM sources')
        transcribed_sources = {r['source_id'] for r in self.ops.db.query_all('SELECT DISTINCT source_id FROM transcripts')}
        originals = {Path(s['original_path']).resolve() for s in sources}
        recent = {r['source_id'] for r in self.ops.db.query_all("SELECT DISTINCT c.source_id FROM edit_timelines t JOIN clip_candidates c ON c.id=t.candidate_id WHERE datetime(t.updated_at)>datetime('now','-2 days')")}
        active = self.ops.db.query_one("SELECT value FROM app_preferences WHERE key='active_source_id'")
        if active: recent.add(active['value'])
        result = []
        for source in sources:
            folder = self.root / source['id']
            if not re.fullmatch(r'src-[a-zA-Z0-9_-]+', source['id']) or not self._inside(folder): continue
            files = []; pinned = []
            proxy = folder/'proxy.mp4'
            proxy_files = [proxy, folder/'proxy.editing.json']
            # The editor cannot decode Dolby/DTS sound, so for those sources the
            # AAC proxy is the only preview with sound: keep it. Per-clip smooth
            # previews stay cleanable; they rebuild with sound from the proxy.
            keep_proxy = not editor_can_play_audio(source.get('audio_codec'))
            candidates = list(proxy_files)
            # Reclaimable temporary Whisper WAV once the episode already has a saved transcript.
            if source['id'] in transcribed_sources:
                candidates += [folder/'transcription.wav', folder/'transcription.track']
            preview = folder/'edit-previews'
            # Explicit depths/filenames only. B-roll, music, waveforms, audio,
            # generated art, originals and montage sources are never traversed.
            if self._inside(preview) and preview.is_dir():
                candidates += [p for p in preview.iterdir() if HEX_MEDIA.fullmatch(p.name)]
                segments = preview/'segments'
                if self._inside(segments) and segments.is_dir():
                    candidates += [p for p in segments.iterdir() if HEX_MEDIA.fullmatch(p.name)]
            for p in candidates:
                if p.is_symlink() or p.absolute() in originals: continue
                try:
                    if p.is_file():
                        st=p.stat()
                        if getattr(st, 'st_file_attributes', 0) & 1024: continue
                        (pinned if keep_proxy and p in proxy_files else files).append((p,st.st_size,st.st_mtime_ns))
                except OSError: continue
            if not files and not pinned: continue
            original = Path(source['original_path'])
            try: recoverable = original.is_file() and original.stat().st_size == source['size_bytes']
            except OSError: recoverable = False
            # Protect an entire source family if another imported original lives
            # inside it. A cache-like filename does not make it disposable.
            if any(p.is_relative_to(folder) for p in originals): recoverable = False
            marker=folder/'.playback-use'
            try: accessed=marker.stat().st_mtime if marker.is_file() else 0
            except OSError: accessed=0
            newest=max(f[2]/1e9 for f in files+pinned)
            used=max(accessed,newest,self.touches.get(source['id'],0))
            protected = not recoverable or source['id'] in recent or time.time()-used < 86400
            pinned_size=sum(f[1] for f in pinned)
            result.append(dict(source=source,files=files,size=sum(f[1] for f in files)+pinned_size,pinned_size=pinned_size,used=used,protected=protected))
        return result

    def status(self):
        # Inventory runs outside the short lease lock: opening a clip must not
        # wait behind a disk scan or a Settings page refresh.
        entries=self.entries(); used=sum(e['size'] for e in entries); protected=sum(e['size'] if e['protected'] else e['pinned_size'] for e in entries)
        return dict(limit_gb=self.limit(),used_bytes=used,protected_bytes=protected,reclaimable_bytes=used-protected,
                    over_budget=used>self.limit()*1_000_000_000,
                    message='Originals, full episodes, exports, B-roll and saved edits are never cleaned. Active/recent clips, missing-original previews and preview copies of Dolby-sound episodes are protected.')

    def cleanup(self):
        freed=0; count=0
        with self.maintenance_lock:
            if self.busy(): return {**self.status(),'freed_bytes':0,'removed_files':0,'deferred':True}
            entries=self.entries();used=sum(e['size'] for e in entries);target=self.limit()*1_000_000_000
            for entry in sorted(entries,key=lambda e:e['used']):
                if self.stop.is_set() or used<=target or self.busy(): break
                if entry['protected']: continue
                source=entry['source'];original=Path(source['original_path'])
                # A viewer may have opened this source while inventory ran.
                with self.lock:
                    if time.time()-self.touches.get(source['id'],0)<86400: continue
                    try:
                        if not original.is_file() or original.stat().st_size != source['size_bytes']: continue
                    except OSError:
                        continue
                    for path,size,stamp in entry['files']:
                        if not self._inside(path): continue
                        try:
                            st=path.stat()
                            if (st.st_size,st.st_mtime_ns)!=(size,stamp): continue
                            path.unlink();freed+=size;used-=size;count+=1
                        except OSError: continue # Windows may still have a decoder open
                    expected_proxy = self.root/source['id']/'proxy.mp4'
                    if source['proxy_path'] and Path(source['proxy_path']).absolute() == expected_proxy and not expected_proxy.exists():
                        self.ops.db.execute('UPDATE sources SET proxy_path=NULL WHERE id=? AND proxy_path=?', (source['id'],source['proxy_path']))
                    expected_audio = self.root/source['id']/'transcription.wav'
                    if source.get('audio_path') and Path(source['audio_path']).absolute() == expected_audio and not expected_audio.exists():
                        self.ops.db.execute('UPDATE sources SET audio_path=NULL WHERE id=? AND audio_path=?', (source['id'],source['audio_path']))
            return {**self.status(),'freed_bytes':freed,'removed_files':count,'deferred':False}
