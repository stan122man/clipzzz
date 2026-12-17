-- Additional hot-path indexes verified via EXPLAIN QUERY PLAN:
-- bootstrap polling, prior-use filtering, watch-folder lookups, and FK cascades.
CREATE INDEX IF NOT EXISTS idx_candidates_profile_building_status
    ON clip_candidates(profile_id, building, status);

CREATE INDEX IF NOT EXISTS idx_exports_created_desc
    ON exports(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_sources_original_path
    ON sources(original_path);

CREATE INDEX IF NOT EXISTS idx_jobs_created_desc
    ON processing_jobs(created_at DESC);

CREATE INDEX IF NOT EXISTS idx_future_analytics_candidate
    ON future_analytics(candidate_id);

CREATE INDEX IF NOT EXISTS idx_future_analytics_export
    ON future_analytics(export_id);
