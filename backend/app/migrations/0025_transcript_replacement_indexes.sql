-- SQLite does not create indexes for child foreign keys automatically. Without
-- these, replacing one episode scans the entire word library for every segment.
CREATE INDEX IF NOT EXISTS idx_words_segment ON transcript_words(segment_id);
CREATE INDEX IF NOT EXISTS idx_caption_corrections_word ON caption_corrections(word_id);
