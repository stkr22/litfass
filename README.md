# litfass

A self-hosted service that knows what is on in town. It has three parts around one Postgres + pgvector database:

- a **crawler** that reads venue, museum and cinema sites, calendars, feeds and YouTube channels, using structured data
  where a page has it and an LLM where it does not
- an **MCP server** (streamable HTTP) with hybrid search, distances, deadlines and tracking for AI agents
- an **admin app** to edit the sources and see how each one is doing

The name comes from the *Litfaßsäule*, the round advertising column covered in posters. A personal assistant uses it to
answer questions such as:

- "What's on this weekend in Berlin?"
- "Which exhibitions end in the next 3 weeks?"
- "Anything new from <channel/venue> since last week?"
- "Something quiet and arty for a rainy day"

Postgres is the source of truth. The crawler (`litfass scrape`, its own image) writes through the
upsert SQL in `litfass.ingest`. The MCP server owns the schema: its migrations run at startup.

## Tools

| Tool | What it does |
|---|---|
| `search_events(query, date_from, date_to, city, near, max_km, max_minutes, mode, kind, source, new_since, include_ended, limit)` | Hybrid search. Full-text search (German + English stems) always runs. pgvector similarity runs when the embedding endpoint answers. The two are fused by reciprocal rank. When the endpoint is down, the result says `semantic_search: "unavailable"` and holds keyword matches only. |
| `upcoming(city, near, max_km, max_minutes, mode, days, kind)` | Items running now or starting within `days`: today's and later starts first, then what began before today, soonest end first. Cancelled items are left out |
| `ending_soon(city, near, max_km, days, kind)` | Items whose explicit `ends_at` falls within `days` |
| `registration_deadlines(city, near, max_km, days, which, kind)` | Items whose stated registration / ticket-sale window closes (`which="closing"`, default) or opens (`"opening"`) within `days`, soonest first. Ended and cancelled items are left out |
| `get_event(event_id)` | One item, with page text, venue, distance from home and source |
| `list_sources()` | Sources with item counts and their last successful scrape |
| `track_event(event_id, status, task_ref)` | Record that the user was told about an event (`raised`), turned it down (`dismissed`) or that it is now in their task manager (`planned`, `task_ref` = the task id). Working state, not a knowledge store |
| `my_events(status, changed)` | Tracked events with current data; `changes` shows what differs from what the user was told |
| `untrack_event(event_id)` | Forget one event |

Listings say `truncated: true` when `limit` cut them. `compact=true` returns only the fields that name an event, its
dates, city, distance and a cancelled/stale/tracked mark. Answers are JSON text, sent once (no structured content). An unknown
argument is an error, so a misspelt filter cannot pass for an unfiltered answer; a blank one counts as unset.

`search_events` without a query sorts like `upcoming`, counting from `date_from` instead of today.

Bare dates (`2026-11-21`) are local days in `EVENTS_TIMEZONE`. A `date_to` bound includes that whole day.

### Where

With a home point configured, listings cover `EVENTS_DEFAULT_MAX_KM` (20 km) around it, and every item has its
straight-line `distance_km`. The default radius does not apply when the question names a `city` or a `source`. `max_km`
sets another radius (0: none), `near` another centre: a place with its town, or `lat,lon`. The answer says what applied
(`area`) and what the radius left out:

```json
"farther_away": {"count": 7, "within_km": {"25": 2, "35": 5, "50": 7}, "nearest": {"id": 12, "title": "…", "city": "Bernau", "distance_km": 22.0}}
```

`within_km` counts how many more there are up to that distance from the centre; each key can be passed on as `max_km`.
A search with a query counts among its best 50 keyword and 50 semantic matches.

Items whose place is not known are never dropped by a radius: they come last, with `location: "unknown"`.
`location: "town_only"` means that the distance is to the middle of the town. Videos and sales have no location.

`max_minutes` with `mode` (`transit`, `walk`, `bike`, `car`) asks a travel-time-mcp server instead, for a departure at
18:00 on the first day of the search (or today). Items it cannot place exactly stay, marked `travel_time: "unknown"`;
`travel.out_of_reach` counts the others. If the server does not answer, the radius applies and `travel_note` says so. A
travel time is never estimated.

## Data model

- `sources`: venue sites, museums, channels and feeds (`type` is `venue`, `museum`, `youtube`, `feed`, `shop` or
  `aggregator`, a site that lists other people's events). A `youtube`
  source takes the channel's `channel_id` (`UC...`) and reads its uploads playlist (`UULF...`), which has the same videos
  as the channel feed without the Shorts, each with its full description
- `venues`: name, city, address, lat/lon with `precision` (`exact`; `town`: the middle of the town; NULL: unknown),
  the `town` the lookup found and when it was asked (`lookup_at`). Distances use `cube` + `earthdistance`
- `events.city` is only what the page (or the default venue) says, never a guess from the source's city;
  `at_default_venue` marks the events that name no place themselves
- `events`: one row per listing, unique on `(source_id, dedupe_key)`. Upserts keep `first_seen`
  and move `last_seen`. A stored embedding survives an upsert that leaves title, summary and raw_text
  unchanged; otherwise it is cleared, and `backfill-embeddings` re-embeds the row. `raw_text` holds the
  cleaned page text (never HTML), capped at 20 000 characters.
- `events.main_id`: on a copy of an event that is stored more than once, the row that listings show for it. All groups are
  recomputed after each crawl and import; no row is deleted. Grouped are
  - rows with the same title and start whose venue has the same name or is missing on one side
  - an aggregator's listings of an exhibition, one per day, with that exhibition on the organiser's own site. The titles
    may differ by a subtitle; it takes listings of at least 3 different days
  - such listings with each other when no organiser's site has the exhibition; the newest one is shown

  The organiser's own row is preferred. It keeps its dates and status, and takes a missing venue, ticket link or
  registration dates from a copy. A search or `source` filter that matches a copy finds it. Set `type: aggregator` for every source that lists other
  people's events: without it, the exhibition rules do nothing. After the update to this version, rows are listed
  separately until the crawler has run once
- `scrape_runs`: one row per scrape with status, items seen and error

The generated `search` column combines `to_tsvector('german', …)` and `to_tsvector('english', …)`
over title, summary and raw_text (weights A/B/C) and has one GIN index. There is no vector index;
a brute-force scan is fine at this volume.

Lifecycle is computed at query time in views, never stored:

| View | Contents |
|---|---|
| `event_lifecycle` | every item plus `window_start`/`window_end`, `lifecycle` (`upcoming`, `ongoing`, `ended`, `undated`, `published`) and `is_stale` |
| `upcoming` | `upcoming` or `ongoing`, not cancelled |
| `ended` | the calendar window has passed |
| `stale` | not seen for 3 scrape intervals (at least 3 days) and not ended |

An event without an end time is treated as lasting 12 hours, or its whole day when only the date is known. An exhibition without an end date
stays open-ended. A video occupies its publish instant and never ends.

## Configuration

| Variable | Default | |
|---|---|---|
| `EVENTS_DATABASE_URL` | required | libpq URL |
| `EVENTS_MCP_TOKEN` | unset | Static bearer token. If unset, the server runs unauthenticated (development only). |
| `EVENTS_EMBEDDING_BASE_URL` | unset | OpenAI-compatible base URL (`…/v1`); unset disables semantic search |
| `EVENTS_EMBEDDING_MODEL` | `Qwen3-Embedding-0.6B-8bit` | must produce 1024-dim vectors (the column is `vector(1024)`) |
| `EVENTS_EMBEDDING_API_KEY` | `local` | Bearer key sent to the embedding endpoint; set it when the endpoint requires auth |
| `EVENTS_EMBEDDING_TIMEOUT_SEC` | `5` | per request |
| `EVENTS_EMBEDDING_RETRY_AFTER_SEC` | `60` | how long a failed endpoint is skipped before being retried |
| `EVENTS_SEMANTIC_MAX_DISTANCE` | `0.75` | cosine distance beyond which a vector hit is dropped. With Qwen3-Embedding-0.6B, relevant listings scored 0.49–0.64 and unrelated ones 0.83+. Each semantic hit reports `semantic_distance`. |
| `EVENTS_EMBEDDING_QUERY_PREFIX` | Qwen3 instruction | prepended to search queries only, never to documents |
| `EVENTS_TIMEZONE` | `Europe/Berlin` | |
| `EVENTS_HOME_LAT`, `EVENTS_HOME_LON` | unset | home: the centre of the default radius and of every distance. Unset: no radius, no distances without `near` |
| `EVENTS_DEFAULT_MAX_KM` | `20` | default radius around home; `0` lists everything, with its distance |
| `EVENTS_TRAVEL_TIME_URL` / `EVENTS_TRAVEL_TIME_TOKEN` | unset | MCP endpoint (`…/mcp`) and bearer token of travel-time-mcp. Unset: `max_minutes` falls back to the radius |
| `EVENTS_TRAVEL_TIME_TIMEOUT_SEC` | `20` | for one listing |
| `EVENTS_GEOCODER_URL` | public Nominatim | looks up `near` when it is a name: the text is sent there, `lat,lon` is not. Needs egress |
| `EVENTS_USER_AGENT` | `litfass (+repository)` | sent to the geocoder, whose usage policy asks for an identifying one |
| `EVENTS_PORT` / `EVENTS_METRICS_PORT` | `8000` / `9090` | MCP at `/mcp`, `/healthz`, `/readyz`; Prometheus on its own port |

## Commands

```
litfass serve                     # default: migrate, then serve
litfass migrate
litfass import items.jsonl --source-name "Kunsthalle" --source-type museum \
    --source-url https://kunsthalle.example --city Berlin
litfass backfill-embeddings

# one-off: delete URL-less rows that also exist with a URL (dry run; add --apply to delete)
litfass dedupe-linkless
litfass import-sources sources.yaml   # one-off: load defaults and sources into the database
litfass admin                     # the admin app (needs the [admin] extra or the -admin image)
litfass scrape [--config sources.yaml] [--source NAME ...] [--force] [--dry-run] [--extractor TIER]
litfass reextract --source NAME [--snapshot KEY]
```

`import` upserts one JSON object per line (`title`, `dedupe_key`, `kind`, optional `summary`,
`raw_text`, `url`, `starts_at`, `ends_at`, `registration_opens_at`, `registration_closes_at`, `tickets_url`, `city`, `status`,
`venue: {name, city, address, lat, lon}`).
The whole file is recorded as one `scrape_runs` row. Running the same import twice changes nothing
except `last_seen`.

## Crawler

`litfass scrape` reads the sources from the database (`sources.config` and `crawler_defaults`, edited in the admin app,
see below) and processes the due ones. A `--config sources.yaml` reads that file instead and, for a live run, syncs it
into the database as before (sources dropped from the file are disabled, never deleted); `litfass import-sources FILE`
loads such a file once. Install with `pip install litfass[crawl]` or use the
`ghcr.io/stkr22/litfass-crawler` image. A source is due when its `interval` has passed since the last success, after a
failed run on a 15 min / 30 min / 1 h backoff, or when the admin app asked for a run. A source whose stored config no
longer validates is logged and skipped; the others still run.

Each page is fetched politely (per-host rate limit, robots.txt; a robots block is the run status `blocked_robots`),
then run through the cheapest tier that yields items: iCal, RSS/Atom, YouTube uploads feed, schema.org Event
(JSON-LD/microdata). The result is hashed; an unchanged hash only bumps `last_seen` (`touch_source`) and costs
no extraction. A calendar the page advertises (`<link rel="alternate">`) is followed too; an advertised RSS/Atom feed only
for `type: feed`, because elsewhere it is usually the site's blog. `--dry-run` prints the import records as JSONL and writes nothing: use it to onboard a source.

Pages without structured data go through the **LLM tier**: cleaned markdown, hashed, then (only if the hash changed)
cut between two items of the listing into chunks of at most `LLM_CHUNK_CHARS` (12000), without images, and sent to an OpenAI-compatible provider chain (`LLM_PROVIDER_ORDER`, default `openai,gemini`: any
OpenAI-compatible endpoint first, Gemini as fallback). The model only writes content fields; keys, validation and the write
are code. Code-side guards reject titles that are not on the page (fuzzy match >= 90), implausible or unparseable
dates, unknown kinds, and foreign URLs; a link the model left out is read from the page if the title has just one. The model leaves out
items that are over and says how many. Rejected and past items are counted in `scrape_runs.items_rejected`. If no provider
answers, the run is `pending_extraction`: nothing is touched, nothing is marked extracted, and the next run retries.
A model can also stop early. If it finds nothing on a page with text, or less than half of what the last good run found
(from 5 items up), the run is `partial`: what it found is stored, the page does not count as extracted, and it is read
again on the retry backoff. A list that stays that short on the same page is believed after three partial runs; an empty
one never is, so a source that really has no events stays `partial`.
Budget per source: `max_llm_calls` (10) and `max_input_chars` (150000).

After a good LLM extraction of a listing (3 or more items) the crawler asks the LLM once for a CSS schema
(`base_selector` plus `title`, `url`, `date_text`, `venue`, `address`, `city` selectors, from the trimmed HTML) and keeps it only if replaying it
reproduces at least 80% of the items the LLM found, with their dates. From then on the **selectors tier** runs first and costs no LLM
call. If it later matches nothing, or more than half of its matches have no title (a redesign), the schema is dropped,
the LLM extracts again and writes a new one. Dates come from a day-first German/English date reader; a date without
a year takes the nearest plausible one. A schema that misses the
venues of a listing of several is not kept; a venue the LLM found is not erased by selectors that read none. `type: shop` sources default to `kind: sale`.

**Where an event is.** Coordinates on the page (iCal `GEO`, schema.org `geo`) are used as they are. Otherwise the place the
page states is looked up at Nominatim after the crawl, one request per second and at most 5 minutes per tick, so many new
venues take several ticks. A match more than 40 km from the stated town is refused, and the town itself is used. Without
a town, only an unambiguous match around the source's `city` counts. A place without a match is
tried again after 30 days, or as soon as an address turns up. A failed lookup is retried once; after four failures in a
row the service counts as unreachable and is asked again on the next tick.

A venue's own site rarely says where it is: give such a source a **default venue** (`venue: {name, address, city, lat,
lon}`; a name or an address is enough, `city` falls back to that of the source). It is used for events that name no
place, or only a name such as a room ("Großer Saal"). An event that states another address, coordinates or town keeps
that. Stored events follow on the next tick, also when the default changes or goes. The admin app shows how many current
events of a source have no known location.

`search_events` and `upcoming` leave out `kind=sale` unless `kind` or `kinds` asks for it; `ending_soon` includes
every kind.

**Registration phase.** An item can carry the phase before the event: `registration_opens_at`, `registration_closes_at`
and `tickets_url` (which may be another site). `starts_at`/`ends_at` stay the event's own window. Listings return a
derived `registration_state`: `not_yet_open`, `open` or `closed`; it is absent when the item says nothing about
registration. With no stated close, registration counts as open until the item ends. `search_events` and `upcoming`
take `registration=<state>`. The LLM tier reads the fields from the page, the JSON-LD tier from schema.org `offers`
(`validFrom`, `validThrough`, `url`); iCal, RSS, YouTube and the stored-selector tier do not carry them. A later run
that does not state them keeps the stored values; a new date pair replaces the old pair as a whole. Registration data
is usually on an event's own page, not on the listing the crawler reads, so expect it where the listing shows it.

**Tracking.** `event_user_state` holds, per event, what the agent told the user: `raised`, `dismissed` or `planned` (with an opaque
`task_ref` into the task manager), plus a snapshot of the title, start, registration window and status at that moment.
Every listing shows `tracked_status`; `hide_handled=true` leaves dismissed and planned events out, also when they are stored more than once (off by default, so a
search for a title still finds it). `my_events(changed=true)` compares the snapshot with the crawler's current data, which is
how a moved date or a newly found registration window reaches the agent. A postponed event that has no stable id or
URL becomes a new row at the source; the old one goes `is_stale`. It is deliberately **not** a place for notes, reminders,
calendar links or preferences: planning belongs in the user's task manager, long-term preferences elsewhere.
Rows for events that ended over 60 days ago are hidden and purged on the next write. This is the only per-user data in the
database and the one thing a re-crawl cannot rebuild, so it is covered by the database backup, not by the crawler.
The crawler role has no grant on it.

`render: browser` / `browser_stealth` fetch through a shared Chrome over CDP (`CDP_URL`, an IP: Chrome rejects
hostnames), one fresh context per page, at most one at a time. Stealth is per context only (UA, locale, timezone,
init scripts); Chrome's launch flags are never changed. Robots rules and pacing apply to browser renders too.

With `S3_*` set, the cleaned text is stored as `snapshots/<source>/<date>/<sha256>.md.zst` whenever the hash changes and
pruned after 90 days; `reextract` reruns the LLM tier on the newest (or a given) snapshot.

LLM provider settings: `LLM_PROVIDER_ORDER`; for the `openai` provider, which is any server that speaks the OpenAI API, hosted or self-hosted, `LLM_OPENAI_BASE_URL`, `LLM_OPENAI_MODEL`, `LLM_OPENAI_API_KEY` (default `local`, enough for an endpoint without auth), `LLM_OPENAI_TEMPERATURE` / `LLM_GEMINI_TEMPERATURE` (default `0`; set empty to send none, so the server's sampling preset applies), `LLM_OPENAI_RESPONSE_FORMAT` / `LLM_GEMINI_RESPONSE_FORMAT` (`json_schema` or `none`, see below), `LLM_OPENAI_TIMEOUT_SEC` (180) / `LLM_GEMINI_TIMEOUT_SEC` (60) and `LLM_GEMINI_*` / `GEMINI_API_KEY`. A provider whose key is refused (HTTP 401 or 403) counts as unavailable, so the chain falls through to the next one and a run with no other provider is `pending_extraction`.

A reasoning model behind an endpoint that enforces the schema cannot think and tends to end the list early: set its
`*_RESPONSE_FORMAT` to `none`. The answer is validated and repaired all the same, but takes longer (35-73 s instead of
about 20 s measured with a Qwen model). The provider timeout is per call; `SOURCE_TIMEOUT_SEC` (900, or `timeout_sec` of a
source) covers the fetch and all chunks together. A run that hits it before the last chunk stores nothing.

Environment: `DATABASE_URL` (or `EVENTS_DATABASE_URL`), `SOURCES_FILE` (optional, reads a file instead of the database), `USER_AGENT`, `GEOCODER_URL`.
The database role `events_crawler`, if it exists, is granted exactly the privileges it needs on every startup
of the server (`migrate`).

## Admin app

`litfass admin` (image `ghcr.io/stkr22/litfass-admin`) serves a React UI and a JSON API to edit the crawler's
sources and defaults and to see how each source is doing (last run, error, items, change history). Everything the
`sources.yaml` schema offers is editable; the API validates with the crawler's own models, so a saved source is one the
crawler accepts. Edits are logged with who made them and the values before and after (`source_config_history`).
"Re-extract now" (like `scrape --force`) also skips the stored selectors, so the LLM reads the page again.
The **Events** page lists what is stored: each event once with its copies, or every row, with filters for source, kind,
state, copies and missing locations. An event's own page shows all stored fields and which row of a group listings show.
It is read-only and does not show tracking. The "LLM calls" of a run name the provider as it was called at that time.
"Check now" / "Re-extract now", on the source and in the list of sources, set a flag the crawler picks up on its next tick (every 15 minutes); a source with stored
items cannot be deleted from the UI (disable it: deleting would cascade to its events and to what users were told).

Sign-in is OIDC (Zitadel, authorization code with PKCE); the browser holds no token, only a signed session cookie.
Being signed in is not enough: the user needs the Zitadel project role `events-admin` (`EVENTS_ADMIN_ADMIN_ROLE`). A
refused user is told which role is missing and which roles arrived. The roles are read at sign-in (the `urn:zitadel:iam:org:project:roles` scope, from the ID token or userinfo), so a revoked role lasts until the session ends (8 h). State-changing requests from another origin are refused.

| Variable | |
|---|---|
| `EVENTS_ADMIN_DATABASE_URL` | the `events_admin` role: may edit the two config tables and read crawl state and events; nothing else |
| `EVENTS_ADMIN_OIDC_ISSUER`, `EVENTS_ADMIN_OIDC_CLIENT_ID` | e.g. `https://zitadel.example`; the redirect URI `<public url>/auth/callback` must be registered |
| `EVENTS_ADMIN_PUBLIC_BASE_URL` | where users reach it (https sets `Secure` cookies and the origin check) |
| `EVENTS_ADMIN_SESSION_SECRET` | at least 32 characters |
| `EVENTS_ADMIN_ADMIN_ROLE` | Zitadel project role that may edit (default `events-admin`); grant it in Zitadel |
| `EVENTS_ADMIN_DEV_AUTH` | `true` signs in as a fixed developer at `/auth/dev-login`; refused together with an issuer |

Local development: `EVENTS_ADMIN_DATABASE_URL=… EVENTS_ADMIN_DEV_AUTH=true litfass admin`, and `npm run dev` in
`frontend/` (the Vite server proxies `/api` and `/auth` to port 8080). The API documents itself at `/api/docs`.

## Metrics

| Metric | |
|---|---|
| `events_last_successful_scrape_timestamp_seconds{source}` | Newest successful `scrape_runs.finished_at` per source. A source that has never succeeded reports its creation time, so new sources get a grace period. Alert on `time() - …`. |
| `events_items{kind,lifecycle}` | item counts |
| `events_items_missing_embedding` | backfill backlog |
| `events_source_scrape_interval_seconds{source}`, `events_scrape_last_status{source,status}`, `events_source_items{source,lifecycle}`, `events_pending_extraction_seconds{source}`, `events_llm_calls_24h{provider}` | crawler health, enabled sources only |
| `events_scrape_consecutive_failures{source}` | runs since the last success that failed, were partial or blocked, or waited for an LLM; alert on `>= 3`, independent of the interval |
| `events_source_latest_starts_at_timestamp_seconds{source}` | newest `starts_at` among a source's live items; `... - time()` is its horizon in seconds |
| `events_db_up`, `events_embedding_endpoint_up` | refreshed every 60 s |
| `events_mcp_tool_calls_total{tool,outcome}`, `events_mcp_searches_total{semantic}` | usage |

## Development

```
uv sync --dev --all-extras
EVENTS_TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres uv run pytest
```

The tests need a Postgres with pgvector (`docker run -e POSTGRES_PASSWORD=postgres -p 5432:5432
pgvector/pgvector:0.8.2-pg18`); they drop and recreate the `public` schema of that database.
