ALTER TABLE discovery_monitors ADD COLUMN schedule_enabled INTEGER NOT NULL DEFAULT 0 CHECK(schedule_enabled IN (0,1));
CREATE INDEX idx_discovery_monitors_schedule ON discovery_monitors(schedule_enabled, enabled, last_checked_at);
