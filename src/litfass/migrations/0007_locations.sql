-- Where a venue is, and how sure that is. NULL precision means unknown.
ALTER TABLE venues
    -- exact: the venue or its address; town: only the town is known, lat/lon is its centre.
    ADD COLUMN precision text CHECK (precision IN ('exact', 'town')),
    -- The town the lookup found, which may be more than the page stated.
    ADD COLUMN town text,
    -- When the lookup last had an answer (also "no match"); NULL asks for one. Existing venues are all looked up
    -- again, because until now a match anywhere in the world was accepted.
    ADD COLUMN lookup_at timestamptz;
CREATE INDEX venues_lookup_idx ON venues (lookup_at NULLS FIRST) WHERE precision IS DISTINCT FROM 'exact';

-- The venue is the default one of the source, not what the page says.
ALTER TABLE events ADD COLUMN at_default_venue boolean NOT NULL DEFAULT false;

-- events.city held the source's own city wherever the page named none. That is a guess, not a location.
UPDATE events e SET city = NULL
WHERE e.venue_id IS NULL OR EXISTS (SELECT 1 FROM venues v WHERE v.id = e.venue_id AND v.city IS NULL);

-- Selectors that read no venue would leave every new event of a listing of several venues without a location:
-- let the LLM write new ones.
UPDATE sources s SET selector_schema = NULL, selector_schema_at = NULL
WHERE s.selector_schema IS NOT NULL AND NOT (s.selector_schema -> 'fields') ? 'venue'
  AND (SELECT count(DISTINCT e.venue_id) FROM events e WHERE e.source_id = s.id) > 1;
