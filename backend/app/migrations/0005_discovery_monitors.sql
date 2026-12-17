CREATE TABLE discovery_monitors (
    id TEXT PRIMARY KEY,
    profile_id TEXT NOT NULL REFERENCES page_profiles(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('rss_atom','authorised_metadata')),
    locator TEXT NOT NULL,
    permission_basis TEXT NOT NULL CHECK(permission_basis IN ('official_api','public_feed','owned_or_licensed')),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
    check_interval_minutes INTEGER NOT NULL DEFAULT 360 CHECK(check_interval_minutes BETWEEN 15 AND 10080),
    config_json TEXT NOT NULL DEFAULT '{}',
    last_checked_at TEXT,
    last_success_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(profile_id, locator)
);
CREATE INDEX idx_discovery_monitors_enabled ON discovery_monitors(enabled, last_checked_at);

CREATE TABLE discovered_items (
    id TEXT PRIMARY KEY,
    monitor_id TEXT NOT NULL REFERENCES discovery_monitors(id) ON DELETE CASCADE,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    author TEXT,
    published_at TEXT,
    source_url TEXT,
    status TEXT NOT NULL DEFAULT 'local_file_required' CHECK(status IN ('metadata_only','local_file_required','linked')),
    local_source_id TEXT REFERENCES sources(id) ON DELETE SET NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    discovered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(monitor_id, external_id)
);
CREATE INDEX idx_discovered_items_monitor ON discovered_items(monitor_id, published_at DESC, discovered_at DESC);
CREATE INDEX idx_discovered_items_status ON discovered_items(status, discovered_at DESC);
