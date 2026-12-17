CREATE UNIQUE INDEX idx_discovered_items_source_unique
ON discovered_items(local_source_id)
WHERE local_source_id IS NOT NULL;
