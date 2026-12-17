-- Before this migration a picked title was indistinguishable from one inferred
-- from the script. Prefer keeping an old title to overwriting someone's work.
ALTER TABLE clip_candidates ADD COLUMN keep_title INTEGER NOT NULL DEFAULT 0;
ALTER TABLE clip_candidates ADD COLUMN keep_rationale INTEGER NOT NULL DEFAULT 0;
-- A conversation can produce many batches. Keep the turn ID even if its chat
-- is cleared, without storing any chat text or mixing it with Auto Clip runs.
ALTER TABLE clip_candidates ADD COLUMN request_id TEXT;
CREATE INDEX IF NOT EXISTS idx_portrait_attention ON portrait_reviews(candidate_id) WHERE status='attention';

UPDATE clip_candidates SET
    keep_title = (trim(title) <> ''),
    keep_rationale = (
        trim(coalesce(rationale, '')) <> ''
        AND rationale NOT LIKE 'Deterministic rule score:%'
        AND rationale NOT LIKE 'Created from project transcript. Deterministic rule score:%'
        AND rationale NOT LIKE 'Refreshed from the saved edit. Deterministic rule score:%'
    );
