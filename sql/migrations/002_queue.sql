-- The queue (12 Nov 2026): raw_events is the queue of calls to assess. The webhook adds a
-- row ('received'); a worker claims it ('processing', claimed_at, attempts + 1), then marks
-- it 'assessed', or puts it back to retry, or 'failed' after 3 attempts. Safe to run twice.
ALTER TABLE raw_events
    ADD COLUMN IF NOT EXISTS attempts   int NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS claimed_at timestamptz;

-- Only the waiting and in-progress rows are searched, oldest first
CREATE INDEX IF NOT EXISTS raw_events_queue ON raw_events (received_at)
    WHERE status IN ('received', 'processing');
