-- On a copy of an event that is stored more than once: the row that listings show for it. NULL on every other row.
-- Recomputed after each crawl and import (litfass.duplicates).
ALTER TABLE events ADD COLUMN main_id bigint REFERENCES events (id) ON DELETE SET NULL;
CREATE INDEX events_main_id_idx ON events (main_id) WHERE main_id IS NOT NULL;

-- The view of 0006 with main_id added at the end.
CREATE OR REPLACE VIEW event_lifecycle AS
SELECT
    e.id, e.source_id, e.venue_id, e.title, e.summary, e.raw_text, e.url,
    e.starts_at, e.ends_at, e.city, e.kind, e.first_seen, e.last_seen,
    e.dedupe_key, e.embedding, e.embedding_model, e.status, e.search,
    w.window_start,
    w.window_end,
    CASE
        WHEN e.kind = 'video' THEN 'published'
        WHEN e.starts_at IS NULL AND e.ends_at IS NULL THEN 'undated'
        WHEN w.window_end < now() THEN 'ended'
        WHEN e.starts_at > now() THEN 'upcoming'
        ELSE 'ongoing'
    END AS lifecycle,
    e.last_seen < now() - greatest(3 * s.scrape_interval, interval '3 days') AS is_stale,
    e.registration_opens_at,
    e.registration_closes_at,
    e.tickets_url,
    CASE
        WHEN e.registration_opens_at IS NULL AND e.registration_closes_at IS NULL AND e.tickets_url IS NULL THEN NULL
        WHEN e.registration_opens_at > now() THEN 'not_yet_open'
        WHEN coalesce(e.registration_closes_at, w.window_end) < now() THEN 'closed'
        ELSE 'open'
    END AS registration_state,
    e.main_id
FROM events e
JOIN sources s ON s.id = e.source_id
CROSS JOIN LATERAL (
    SELECT
        e.starts_at AS window_start,
        coalesce(
            e.ends_at,
            CASE
                WHEN e.kind = 'video' THEN e.starts_at
                WHEN e.kind IN ('event', 'other') THEN e.starts_at + CASE
                    WHEN (e.starts_at AT TIME ZONE 'Europe/Berlin')::time = '00:00' THEN interval '24 hours'
                    ELSE interval '12 hours'
                END
            END
        ) AS window_end
) w;
