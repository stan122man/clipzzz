-- A montage now becomes an ordinary editable clip: the chosen moments are
-- stitched into one local source file, imported, given a transcript, and
-- turned into a single candidate the editor can reorder, recrop and recaption.
ALTER TABLE montages ADD COLUMN source_id TEXT REFERENCES sources(id) ON DELETE SET NULL;
ALTER TABLE montages ADD COLUMN candidate_id TEXT REFERENCES clip_candidates(id) ON DELETE SET NULL;
