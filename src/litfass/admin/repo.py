"""Reads for the admin API; writes go through ``litfass.crawl.store``."""

from typing import Any, LiteralString

from psycopg import AsyncConnection

from litfass.admin.models import (
    Effective,
    EventDetail,
    EventFilters,
    EventPage,
    EventRow,
    EventSort,
    EventSummary,
    HistoryEntry,
    RunView,
    SourceView,
)
from litfass.crawl import store
from litfass.crawl.config import Defaults, ResolvedSource

_RUN_COLUMNS = (
    "id, status, started_at, finished_at, error, extractor, llm_provider, llm_calls, llm_input_chars, "
    "items_seen, items_new, items_updated, items_touched, items_rejected"
)

# Current events (alias ``e``, with their venue ``v``) whose place is not known; the count and the filter share it.
_UNLOCATED = "v.precision IS NULL AND e.kind NOT IN ('video', 'sale') AND e.lifecycle <> 'ended' AND NOT e.is_stale"

_SOURCES = f"""
SELECT s.name, s.type, s.url, s.enabled, s.config, s.run_request, s.updated_at,
       (SELECT count(*) FROM events e WHERE e.source_id = s.id) AS item_count,
       (SELECT count(*) FROM event_lifecycle e LEFT JOIN venues v ON v.id = e.venue_id
         WHERE e.source_id = s.id AND {_UNLOCATED}) AS unlocated_count,
       (SELECT max(finished_at) FROM scrape_runs r WHERE r.source_id = s.id AND r.status = 'success')
           AS last_success_at,
       (SELECT to_jsonb(lr) FROM (
            SELECT {_RUN_COLUMNS} FROM scrape_runs WHERE source_id = s.id ORDER BY started_at DESC, id DESC LIMIT 1
        ) lr) AS last_run
FROM sources s
WHERE s.config <> '{{}}'::jsonb
"""


def _effective(s: ResolvedSource) -> Effective:
    return Effective(
        interval=s.interval,
        city=s.city,
        timezone=s.timezone,
        render=s.render,
        extractor=s.extractor,
        kind=s.kind,
        hosts=s.hosts,
        primary_url=s.primary_url,
    )


async def list_sources(conn: AsyncConnection[Any], name: str | None = None) -> list[SourceView]:
    """Every configured source (or one), with its last run, newest crawl info and validity."""
    cur = await conn.execute(
        _SOURCES + (" AND s.name = %s" if name else "") + " ORDER BY s.name", (name,) if name else ()
    )
    rows = await cur.fetchall()
    resolved, problems = await store.load_sources(conn, include_disabled=True)
    by_name = {s.name: s for s in resolved}
    return [
        SourceView(
            **{k: v for k, v in r.items() if k != "last_run"},
            effective=_effective(by_name[r["name"]]) if r["name"] in by_name else None,
            problem=problems.get(r["name"]),
            last_run=RunView.model_validate(r["last_run"]) if r["last_run"] else None,
        )
        for r in rows
    ]


async def runs(conn: AsyncConnection[Any], name: str, limit: int = 20) -> list[RunView]:
    """Recent crawls of one source, newest first."""
    cur = await conn.execute(
        f"SELECT {_RUN_COLUMNS} FROM scrape_runs WHERE source_id = (SELECT id FROM sources WHERE name = %s) "
        "ORDER BY started_at DESC, id DESC LIMIT %s",
        (name, limit),
    )
    return [RunView.model_validate(r) for r in await cur.fetchall()]


async def history(conn: AsyncConnection[Any], name: str | None = None, limit: int = 50) -> list[HistoryEntry]:
    """List configuration changes, newest first; one source's, or all."""
    cur = await conn.execute(
        "SELECT id, source_name, action, actor, changed_at, before, after FROM source_config_history "
        "WHERE (%(n)s::text IS NULL OR source_name = %(n)s) ORDER BY changed_at DESC, id DESC LIMIT %(l)s",
        {"n": name, "l": limit},
    )
    return [HistoryEntry.model_validate(r) for r in await cur.fetchall()]


_EVENT_COLUMNS = """
    e.id, e.main_id, e.title, e.kind, s.name AS source, s.type AS source_type,
    s.config <> '{}'::jsonb AS source_configured, v.name AS venue,
    coalesce(e.city, v.city) AS city, v.precision, e.starts_at, e.ends_at,
    coalesce(s.config ->> 'timezone', (SELECT config ->> 'timezone' FROM crawler_defaults), %(tz)s) AS timezone,
    e.lifecycle, e.is_stale, e.status, e.url, e.first_seen, e.last_seen
"""
_EVENT_TABLES = "event_lifecycle e JOIN sources s ON s.id = e.source_id LEFT JOIN venues v ON v.id = e.venue_id"
_EVENT_ORDER: dict[EventSort, LiteralString] = {
    "found": "e.first_seen DESC, e.id DESC",
    "date": "coalesce(e.starts_at, e.ends_at) DESC NULLS LAST, e.id DESC",
}
_TIMEZONE = Defaults().timezone


def _event_where(f: EventFilters) -> tuple[LiteralString, dict[str, Any]]:
    """Conditions on the row shown, except text and source: those may match any copy of it."""
    params: dict[str, Any] = {"kind": f.kind, "state": f.state, "source": f.source}
    where: list[LiteralString] = ["true"]
    if f.view == "events":
        where.append("e.main_id IS NULL")
    if f.kind:
        where.append("e.kind = %(kind)s")
    if f.state == "stale":
        where.append("e.is_stale AND e.lifecycle <> 'ended'")
    elif f.state:
        where.append("e.lifecycle = %(state)s")
    if f.duplicates:
        where.append("(e.main_id IS NOT NULL OR EXISTS (SELECT 1 FROM events c WHERE c.main_id = e.id))")
    if f.unlocated:
        where.append(_UNLOCATED)

    match: list[LiteralString] = []
    if f.source:
        match.append("ms.name = %(source)s")
    if q := f.q.replace("\x00", "").strip():
        literal = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params |= {"like": f"%{literal}%", "id": q.removeprefix("#")}
        match.append(
            "(m.title ILIKE %(like)s OR mv.name ILIKE %(like)s OR m.url ILIKE %(like)s OR m.id::text = %(id)s)"
        )
    if match:
        row = "coalesce(m.main_id, m.id)" if f.view == "events" else "m.id"
        where.append(
            f"e.id IN (SELECT {row} FROM events m JOIN sources ms ON ms.id = m.source_id "
            f"LEFT JOIN venues mv ON mv.id = m.venue_id WHERE {' AND '.join(match)})"
        )
    return " AND ".join(where), params


async def list_events(conn: AsyncConnection[Any], f: EventFilters) -> EventPage:
    """One page of the stored events, each with the copies it stands for."""
    where, params = _event_where(f)
    params |= {"tz": _TIMEZONE, "limit": f.limit, "offset": f.offset}
    cur = await conn.execute(f"SELECT count(*) AS n FROM {_EVENT_TABLES} WHERE {where}", params)
    total = (await cur.fetchall())[0]["n"]
    cur = await conn.execute(
        f"SELECT {_EVENT_COLUMNS} FROM {_EVENT_TABLES} WHERE {where} "
        f"ORDER BY {_EVENT_ORDER[f.sort]} LIMIT %(limit)s OFFSET %(offset)s",
        params,
    )
    rows = await cur.fetchall()
    copies: dict[int, list[EventSummary]] = {r["id"]: [] for r in rows}
    cur = await conn.execute(
        f"SELECT {_EVENT_COLUMNS} FROM {_EVENT_TABLES} WHERE e.main_id = ANY(%(ids)s) ORDER BY e.id",
        {"ids": list(copies), "tz": _TIMEZONE},
    )
    for c in await cur.fetchall():
        copies[c["main_id"]].append(EventSummary.model_validate(c))
    cur = await conn.execute("SELECT name FROM sources ORDER BY name")
    sources = [r["name"] for r in await cur.fetchall()]
    return EventPage(total=total, items=[EventRow(**r, copies=copies[r["id"]]) for r in rows], sources=sources)


async def get_event(conn: AsyncConnection[Any], event_id: int) -> EventDetail | None:
    """Everything stored about one row, and the other rows of the same event."""
    cur = await conn.execute(
        f"""
        SELECT {_EVENT_COLUMNS}, e.summary, e.raw_text, e.tickets_url, e.registration_opens_at,
               e.registration_closes_at, e.registration_state, e.dedupe_key, e.embedding_model,
               (SELECT at_default_venue FROM events x WHERE x.id = e.id) AS at_default_venue,
               CASE WHEN v.id IS NOT NULL THEN to_jsonb(v) END AS venue_detail
        FROM {_EVENT_TABLES} WHERE e.id = %(id)s
        """,
        {"id": event_id, "tz": _TIMEZONE},
    )
    row = await cur.fetchone()
    if row is None:
        return None
    cur = await conn.execute(
        f"SELECT {_EVENT_COLUMNS} FROM {_EVENT_TABLES} WHERE %(main)s IN (e.id, e.main_id) "
        "ORDER BY e.main_id NULLS FIRST, e.id",
        {"main": row["main_id"] or row["id"], "tz": _TIMEZONE},
    )
    group = [EventSummary.model_validate(r) for r in await cur.fetchall()]
    return EventDetail(**row, group=group if len(group) > 1 else [])
