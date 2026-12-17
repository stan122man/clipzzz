-- Remember exactly which stretch of which episode each part of a montage
-- came from, so a part can later be extended with more of its own episode.
ALTER TABLE montages ADD COLUMN pieces_json TEXT NOT NULL DEFAULT '[]';
