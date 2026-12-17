-- How long each step of a job took, so a run that was slow can be explained
-- afterwards. A JSON list of {"step", "started_at", "seconds"}; the step still
-- running has no "seconds" yet. Empty for jobs that ran before this existed.
ALTER TABLE processing_jobs ADD COLUMN timings_json TEXT;
