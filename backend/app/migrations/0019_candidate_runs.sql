-- Each Auto Clip pass is a standalone run: clips remember which run made
-- them so the library can show one folder per run instead of pooling every
-- batch ever made from the same episode.
ALTER TABLE clip_candidates ADD COLUMN run_id TEXT;
CREATE INDEX idx_candidates_run ON clip_candidates(source_id, run_id);
