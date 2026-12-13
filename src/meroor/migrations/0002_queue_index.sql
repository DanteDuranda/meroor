-- A worker másodpercenként keres munkát; a lezárt importok számától ne függjön a költsége.
CREATE INDEX imports_open_idx ON imports (queued_at) WHERE status IN ('queued', 'processing');
