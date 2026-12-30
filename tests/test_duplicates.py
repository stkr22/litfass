"""Rows an upstream lists twice collapse in every listing; an empty dated search explains itself."""

import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from psycopg import AsyncConnection
from psycopg.rows import DictRow

from litfass import cli, queries
from litfass.config import Settings
from litfass.db import Pool
from litfass.duplicates import GROUPING_LOCK_ID, regroup
from litfass.ingest import Item, upsert_event, upsert_source
from litfass.queries import Filters, parse_when

from .conftest import FakeEmbedder, days

TZ = ZoneInfo("Europe/Berlin")
VENUE = {"name": "Comedy Club", "city": "Berlin"}


def item(key: str, title: str, start: datetime | None, **kw: Any) -> Item:
    return Item(title=title, dedupe_key=key, kind="event", starts_at=start, city="Berlin", venue=VENUE, **kw)


@pytest.fixture
async def twins(conn: AsyncConnection[DictRow]) -> dict[str, int]:
    """WAKE UP twice at the same start (no link / link), once with a different link, and a lone show."""
    src = await upsert_source(conn, "Listings", "venue", "https://rg.example", "Berlin")
    start = days(3).replace(minute=0, second=0, microsecond=0)
    rows = {
        "nolink": item("t:abc", "WAKE UP Comedy", start, summary="Weekly open mic comedy."),
        "link": item("u:wake-up-205", "wake-up  comedy!", start, url="https://rg.example/wake-up-205"),
        "tickets": item(
            "u:wake-up-223",
            "WAKE UP Comedy",
            start,
            url="https://rg.example/wake-up-223",
            tickets_url="https://t.example/1",
        ),
        "other-day": item("u:wake-up-300", "WAKE UP Comedy", days(10), url="https://rg.example/wake-up-300"),
        "lone": item("u:quiz", "Quiz Night", days(4), url="https://rg.example/quiz"),
    }
    ids = {}
    for name, it in rows.items():
        ids[name], _ = await upsert_event(conn, src, it)
    await regroup(conn, TZ)
    return ids


async def test_upcoming_collapses_to_the_row_with_tickets(pool: Pool, twins: dict[str, int]) -> None:
    rows = await queries.upcoming(pool, Filters(), 30, TZ)
    titles = [(r["id"], r["title"]) for r in rows]
    assert len(rows) == 3  # the 3-fold show, the other-day show, the quiz
    first = rows[0]
    assert first["id"] == twins["tickets"]  # tickets_url beats url beats no url
    assert first["also_listed_as"] == sorted([twins["nolink"], twins["link"]])
    assert "dup_ids" not in first and "dup_rank" not in first
    assert "also_listed_as" not in next(r for r in rows if r["id"] == twins["lone"])
    assert twins["other-day"] in {i for i, _ in titles}  # a different start is a different event


async def test_handling_one_twin_handles_the_show(pool: Pool, twins: dict[str, int]) -> None:
    await queries.track_event(pool, twins["tickets"], "dismissed")
    shown = await queries.upcoming(pool, Filters(hide_handled=True), 30, TZ)
    assert {r["id"] for r in shown} == {twins["other-day"], twins["lone"]}  # not its twin as a fresh suggestion
    found = await queries.search(pool, None, "wake up comedy", Filters(hide_handled=True), TZ)
    assert [r["id"] for r in found["results"]] == [twins["other-day"]]
    await queries.untrack_event(pool, twins["tickets"])
    await queries.track_event(pool, twins["nolink"], "planned")
    first = (await queries.upcoming(pool, Filters(), 30, TZ))[0]
    assert (first["id"], first["tracked_status"]) == (twins["tickets"], "planned")


async def test_limit_counts_collapsed_rows(pool: Pool, twins: dict[str, int]) -> None:
    rows = await queries.upcoming(pool, Filters(), 30, TZ, limit=2)
    assert [r["id"] for r in rows] == [twins["tickets"], twins["lone"]]


async def test_search_collapses_and_reports_the_others(pool: Pool, twins: dict[str, int]) -> None:
    out = await queries.search(pool, None, "wake up comedy", Filters(), TZ)
    assert out["count"] == 2
    first = out["results"][0]
    assert first["id"] == twins["tickets"] and len(first["also_listed_as"]) == 2
    listed = await queries.search(pool, None, "", Filters(), TZ)
    assert [r["id"] for r in listed["results"]].count(twins["nolink"]) == 0


async def test_ending_soon_and_registration_deadlines_collapse(conn: AsyncConnection[DictRow], pool: Pool) -> None:
    src = await upsert_source(conn, "S", "venue", "https://s.example", "Berlin")
    kw = {"ends_at": days(5), "registration_closes_at": days(2)}
    start = days(1)
    for key, url in (("t:x", None), ("u:x", "https://s.example/x")):
        await upsert_event(conn, src, item(key, "Workshop", start, url=url, **kw))
    await regroup(conn, TZ)
    ending = await queries.ending_soon(pool, Filters(), 10, TZ)
    closing = await queries.registration_deadlines(pool, Filters(), 10, "closing", TZ)
    for rows in (ending, closing):
        assert len(rows) == 1 and rows[0]["url"] == "https://s.example/x" and len(rows[0]["also_listed_as"]) == 1


async def test_same_title_at_another_venue_is_not_a_duplicate(conn: AsyncConnection[DictRow], pool: Pool) -> None:
    src = await upsert_source(conn, "S", "venue", "https://s.example", "Berlin")
    start = days(2)
    await upsert_event(conn, src, item("u:a", "Quiz", start, url="https://s.example/a"))
    other = Item(
        title="Quiz",
        dedupe_key="u:b",
        kind="event",
        starts_at=start,
        city="Berlin",
        url="https://s.example/b",
        venue={"name": "Elsewhere", "city": "Berlin"},
    )
    await upsert_event(conn, src, other)
    await regroup(conn, TZ)
    assert len(await queries.upcoming(pool, Filters(), 10, TZ)) == 2


def test_compact_row_keeps_the_agent_fields() -> None:
    full = {"id": 1, "title": "t", "starts_at": "s", "venue": "v", "summary": "long", "tickets_url": "https://t"}
    assert queries.compact_row(full) == {"id": 1, "title": "t", "starts_at": "s", "venue": "v", "url": "https://t"}
    assert queries.listing([full], 1) == {"count": 1, "results": [full]}


async def test_empty_dated_search_names_the_closest_match(pool: Pool, twins: dict[str, int]) -> None:
    window = Filters(date_from=parse_when("2026-01-01", TZ), date_to=parse_when("2026-01-07", TZ, end_of_day=True))
    out = await queries.search(pool, None, "wake up", window, TZ)
    assert out["count"] == 0
    assert "Nothing matches within 2026-01-01 to 2026-01-07" in out["note"]
    assert "'WAKE UP Comedy'" in out["note"] and "2 match(es)" in out["note"]  # collapsed: 3-fold show + other day
    assert "recurring series" in out["note"].lower()
    closest = out["closest_without_date_filter"]
    assert closest["count"] == 2 and closest["nearest"]["id"] == twins["tickets"]
    assert "No undated items were excluded" in out["note"]


async def test_empty_dated_search_says_when_undated_items_were_excluded(
    conn: AsyncConnection[DictRow], pool: Pool
) -> None:
    src = await upsert_source(conn, "S", "museum", "https://m.example", "Berlin")
    await upsert_event(
        conn, src, Item(title="Permanent collection", dedupe_key="u:perm", kind="exhibition", city="Berlin")
    )
    window = Filters(date_from=days(1), date_to=days(2))
    out = await queries.search(pool, None, "permanent collection", window, TZ)
    assert out["count"] == 0 and "1 undated match(es) were excluded" in out["note"]
    assert out["closest_without_date_filter"] == {"count": 1, "undated_excluded_by_window": 1}


async def test_no_note_without_a_date_filter_or_with_results(pool: Pool, twins: dict[str, int]) -> None:
    assert "note" not in await queries.search(pool, None, "nothing like this xyz", Filters(), TZ)
    hit = await queries.search(pool, None, "wake up", Filters(date_from=days(0), date_to=days(20)), TZ)
    assert hit["count"] == 2 and "note" not in hit


async def test_cleanup_removes_linkless_twins_and_spares_tracked_ones(
    conn: AsyncConnection[DictRow], pool: Pool, twins: dict[str, int]
) -> None:
    from litfass.ingest import remove_linkless_twins  # noqa: PLC0415

    src = await upsert_source(conn, "Listings", "venue", "https://rg.example", "Berlin")
    lonely, _ = await upsert_event(conn, src, item("t:lonely", "Only Linkless", days(6)))
    assert await remove_linkless_twins(conn, apply=False) == (1, 0)  # dry run: the "nolink" twin only
    assert len(await (await conn.execute("SELECT id FROM events")).fetchall()) == 6
    await queries.track_event(pool, twins["nolink"], "raised")
    assert await remove_linkless_twins(conn, apply=True) == (0, 1)
    await queries.untrack_event(pool, twins["nolink"])
    assert await remove_linkless_twins(conn, apply=True) == (1, 0)
    left = {r["id"] for r in await (await conn.execute("SELECT id FROM events")).fetchall()}
    assert twins["nolink"] not in left and lonely in left and twins["link"] in left


async def main_ids(conn: AsyncConnection[DictRow]) -> dict[int, int]:
    rows = await (await conn.execute("SELECT id, main_id FROM event_lifecycle WHERE main_id IS NOT NULL")).fetchall()
    return {r["id"]: r["main_id"] for r in rows}


async def test_regroup_stores_and_clears(conn: AsyncConnection[DictRow], twins: dict[str, int]) -> None:
    await conn.execute("UPDATE events SET main_id = NULL")
    assert await regroup(conn, TZ) == 2
    assert await main_ids(conn) == {twins["nolink"]: twins["tickets"], twins["link"]: twins["tickets"]}
    assert await regroup(conn, TZ) == 0  # nothing to do the second time
    await conn.execute("UPDATE events SET title = 'Moved' WHERE id = %s", (twins["link"],))
    assert await regroup(conn, TZ) == 1
    assert await main_ids(conn) == {twins["nolink"]: twins["tickets"]}


async def test_deleting_the_row_shown_frees_its_copies(conn: AsyncConnection[DictRow], twins: dict[str, int]) -> None:
    await regroup(conn, TZ)
    assert await main_ids(conn)
    await conn.execute("DELETE FROM events WHERE id = %s", (twins["tickets"],))
    assert await main_ids(conn) == {}


async def test_an_import_groups_duplicates(
    conn: AsyncConnection[DictRow], schema: str, tmp_path: Path, twins: dict[str, int]
) -> None:
    file = tmp_path / "items.jsonl"
    start = days(4).isoformat()
    rows = [{"title": "Trivia", "dedupe_key": k, "kind": "event", "starts_at": start} for k in ("a", "b")]
    file.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    args = argparse.Namespace(
        file=str(file), no_embed=True, source_name="F", source_type="feed", source_url="https://f.example", city=None
    )
    await cli._import(Settings(database_url=schema), args)
    cur = await conn.execute("SELECT count(*) AS n FROM events WHERE title = 'Trivia' AND main_id IS NOT NULL")
    assert await cur.fetchone() == {"n": 1}


LONG = "LICHT. Die neue Sammlung"
FAR_AWAY = (54.3, 10.1)


async def add_listing(conn: AsyncConnection[DictRow], day: int, **kw: Any) -> int:
    """Add the aggregator's listing of the exhibition ``show`` sets up, for the day ``day`` days from now."""
    guide = await upsert_source(conn, "City Guide", "aggregator", "https://guide.example")
    key = f"u:{day}"
    id_, _ = await upsert_event(
        conn, guide, Item(title=LONG, dedupe_key=key, kind="exhibition", starts_at=days(day), **kw)
    )
    return id_


@pytest.fixture
async def show(conn: AsyncConnection[DictRow]) -> dict[str, Any]:
    """A museum's exhibition without a venue or ticket link, and an aggregator's listings of it, which have both."""
    museum = await upsert_source(conn, "Museum", "museum", "https://museum.example")
    own, _ = await upsert_event(
        conn, museum, Item(title="LICHT", dedupe_key="licht", kind="exhibition", ends_at=days(60))
    )
    venue = {"name": "Kunsthalle", "city": "Berlin", "lat": 52.52, "lon": 13.4}
    copies = [
        await add_listing(conn, -4, venue=venue, city="Berlin"),
        await add_listing(conn, -3, venue=venue, tickets_url="https://t.example/1"),
        await add_listing(conn, -2),
    ]
    await regroup(conn, TZ)
    return {"own": own, "copies": copies}


async def test_the_organisers_row_is_shown(pool: Pool, show: dict[str, Any]) -> None:
    [row] = await queries.upcoming(pool, Filters(), 30, TZ)
    assert (row["id"], row["title"], row["source"]) == (show["own"], "LICHT", "Museum")
    assert row["also_listed_as"] == show["copies"]
    # what only the copies know
    assert (row["venue"], row["city"], row["tickets_url"]) == ("Kunsthalle", "Berlin", "https://t.example/1")
    assert len(await queries.upcoming(pool, Filters(city="berlin"), 30, TZ)) == 1
    assert await queries.upcoming(pool, Filters(city="Potsdam"), 30, TZ) == []


async def test_a_borrowed_venue_counts_for_the_distance(pool: Pool, show: dict[str, Any]) -> None:
    assert len(await queries.upcoming(pool, Filters(near=(52.5, 13.4), max_km=20), 30, TZ)) == 1
    out = await queries.search(pool, None, "", Filters(near=FAR_AWAY, max_km=20), TZ)
    assert out["count"] == 0 and out["farther_away"]["count"] == 1


async def test_text_of_a_copy_finds_the_event(conn: AsyncConnection[DictRow], pool: Pool, show: dict[str, Any]) -> None:
    out = await queries.search(pool, None, "Sammlung", Filters(), TZ)
    assert [(r["id"], r["matched_by"]) for r in out["results"]] == [(show["own"], "keyword")]
    vec = FakeEmbedder.vector("quiet art")
    for id_ in show["copies"][:2]:
        await conn.execute(
            "UPDATE events SET embedding = %s::vector, embedding_model = %s WHERE id = %s",
            (str(vec), FakeEmbedder.model, id_),
        )
    out = await queries.search(pool, FakeEmbedder(), "quiet art", Filters(), TZ)
    assert [(r["id"], r["matched_by"]) for r in out["results"]] == [(show["own"], "semantic")]
    assert out["results"][0]["semantic_distance"] < 0.01


async def test_source_of_a_copy_finds_the_event(pool: Pool, show: dict[str, Any]) -> None:
    for name in ("City Guide", "Museum", "Kunsthalle"):
        rows = await queries.upcoming(pool, Filters(source=name), 30, TZ)
        assert [r["id"] for r in rows] == [show["own"]], name
    assert await queries.upcoming(pool, Filters(source="Elsewhere"), 30, TZ) == []


async def test_dismissing_covers_copies_added_later(
    conn: AsyncConnection[DictRow], pool: Pool, show: dict[str, Any]
) -> None:
    await queries.track_event(pool, show["copies"][0], "dismissed")
    await add_listing(conn, -1)
    await regroup(conn, TZ)
    assert await queries.upcoming(pool, Filters(hide_handled=True), 30, TZ) == []
    [row] = await queries.upcoming(pool, Filters(), 30, TZ)
    assert row["tracked_status"] == "dismissed" and len(row["also_listed_as"]) == 4


async def test_raised_is_not_handled(pool: Pool, show: dict[str, Any]) -> None:
    await queries.track_event(pool, show["copies"][0], "raised")
    [row] = await queries.upcoming(pool, Filters(hide_handled=True), 30, TZ)
    assert row["tracked_status"] == "raised"


async def test_an_ended_exhibition_does_not_come_back(
    conn: AsyncConnection[DictRow], pool: Pool, show: dict[str, Any]
) -> None:
    await conn.execute("UPDATE events SET ends_at = %s WHERE id = %s", (days(-1), show["own"]))
    await regroup(conn, TZ)
    assert await queries.upcoming(pool, Filters(), 30, TZ) == []
    assert (await queries.search(pool, None, "licht", Filters(), TZ))["count"] == 0


async def test_my_events_keeps_a_tracked_copy(pool: Pool, show: dict[str, Any]) -> None:
    await queries.track_event(pool, show["copies"][1], "planned")
    assert [r["id"] for r in await queries.my_events(pool, None, False, TZ)] == [show["copies"][1]]


async def test_get_event_knows_what_the_listing_shows(pool: Pool, show: dict[str, Any]) -> None:
    event = await queries.get_event(pool, show["own"], TZ)
    assert event is not None and event["also_listed_as"] == show["copies"]
    assert (event["venue"], event["city"], event["tickets_url"]) == ("Kunsthalle", "Berlin", "https://t.example/1")
    assert "location" not in event  # exact
    copy = await queries.get_event(pool, show["copies"][2], TZ)
    assert copy is not None and "venue" not in copy and "also_listed_as" not in copy


async def test_tracking_through_a_new_shown_id(conn: AsyncConnection[DictRow], pool: Pool) -> None:
    """Of an exhibition only aggregators list, the newest listing is shown: its id changes, the answer must not."""
    old = [await add_listing(conn, d) for d in (-4, -3, -2)]
    await regroup(conn, TZ)
    await queries.track_event(pool, old[2], "dismissed")
    new = await add_listing(conn, -1)
    await regroup(conn, TZ)

    async def shown() -> tuple[int, str | None]:
        [row] = await queries.upcoming(pool, Filters(), 30, TZ)
        return row["id"], row.get("tracked_status")

    assert await shown() == (new, "dismissed")
    await queries.track_event(pool, new, "planned", "task-1")
    assert await shown() == (new, "planned")
    assert [r["id"] for r in await queries.my_events(pool, None, False, TZ)] == [new]
    await queries.track_event(pool, old[0], "raised")
    assert await queries.untrack_event(pool, new) is True
    assert await shown() == (new, None)
    assert await queries.untrack_event(pool, new) is False


async def test_a_dismissal_lasts_as_long_as_the_exhibition(
    conn: AsyncConnection[DictRow], pool: Pool, show: dict[str, Any], twins: dict[str, int]
) -> None:
    old = show["copies"][0]
    await conn.execute("UPDATE events SET kind = 'event', starts_at = %s WHERE id = %s", (days(-80), old))
    await regroup(conn, TZ)
    await queries.track_event(pool, old, "dismissed")
    await queries.track_event(pool, twins["lone"], "raised")  # purges what is long over
    assert old in {r["id"] for r in await queries.my_events(pool, None, False, TZ)}
    rows = await queries.upcoming(pool, Filters(hide_handled=True, source="Museum"), 30, TZ)
    assert rows == []


async def test_a_borrowed_ticket_link_counts_for_registration(conn: AsyncConnection[DictRow], pool: Pool) -> None:
    hall = await upsert_source(conn, "Hall", "venue", "https://hall.example")
    guide = await upsert_source(conn, "City Guide", "aggregator", "https://guide.example")
    start = days(9)
    own, _ = await upsert_event(conn, hall, item("a", "Workshop", start))
    closes = {"tickets_url": "https://t.example/2", "registration_closes_at": days(5)}
    copy, _ = await upsert_event(conn, guide, item("b", "Workshop", start, **closes))
    await regroup(conn, TZ)
    [row] = await queries.upcoming(pool, Filters(registration="open"), 30, TZ)
    assert (row["id"], row["registration_state"]) == (own, "open")
    [row] = await queries.registration_deadlines(pool, Filters(), 10, "closing", TZ)
    assert row["id"] == own and "registration_closes_at" in row
    event = await queries.get_event(pool, own, TZ)
    assert event is not None and event["registration_state"] == "open"
    await queries.track_event(pool, own, "raised")
    assert await queries.my_events(pool, None, True, TZ) == []  # borrowing is no change of the event
    assert "changes" not in (await queries.my_events(pool, None, False, TZ))[0]
    assert copy in row["also_listed_as"]


async def test_grouping_waits_for_another_one(
    conn: AsyncConnection[DictRow], pool: Pool, twins: dict[str, int]
) -> None:
    await conn.execute("UPDATE events SET main_id = NULL")
    async with pool.connection() as other:
        async with other.transaction():
            await other.execute("SELECT pg_advisory_xact_lock(%s)", (GROUPING_LOCK_ID,))
            waiting = asyncio.create_task(regroup(conn, TZ))
            await asyncio.sleep(0.2)
            assert not waiting.done()
        assert await waiting == 2
