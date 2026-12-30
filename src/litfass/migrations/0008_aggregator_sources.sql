-- A source that lists other people's events, as opposed to the organiser's own site.
ALTER TABLE sources DROP CONSTRAINT sources_type_check;
ALTER TABLE sources ADD CONSTRAINT sources_type_check
    CHECK (type IN ('venue', 'museum', 'youtube', 'feed', 'shop', 'aggregator'));
