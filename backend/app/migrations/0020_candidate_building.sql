-- Clips created by an Auto Clip run stay hidden while the deterministic
-- pipeline applies the brand template and directs the cameras; a clip only
-- becomes visible once it is completely finished.
ALTER TABLE clip_candidates ADD COLUMN building INTEGER NOT NULL DEFAULT 0;
