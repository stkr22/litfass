"""The stored events in the admin API: what is listed, how copies are shown and what each filter means."""

from typing import Any

import httpx
import pytest
from psycopg import AsyncConnection
from psycopg.rows import DictRow

from litfass.admin.app import create_admin_app
from litfass.admin.settings import AdminSettings
from litfass.db import Pool

Ids = dict[str, int]


@pytest.fixture
async def ids(conn: AsyncConnection[DictRow]) -> Ids:
    """A museum's show with two copies at an aggregator, and single rows in every other state."""
    await conn.execute("UPDATE crawler_defaults SET config = '{}'")
    await conn.execute(
        """INSERT INTO sources (name, type, url, config) VALUES
             ('museum', 'museum', 'https://museum.example',
              '{"name": "museum", "type": "museum", "url": "https://museum.example", "timezone": "Europe/Paris"}'),
             ('guide', 'aggregator', 'https://guide.example',
              '{"name": "guide", "type": "aggregator", "url": "https://guide.example"}')"""
    )
    await conn.execute(
        """INSERT INTO venues (name, city, lat, lon, precision) VALUES
             ('Kunsthalle', 'Hamburg', 53.5, 10, 'exact'), ('Nowhere', NULL, NULL, NULL, NULL)"""
    )
    await conn.execute(
        """INSERT INTO events (source_id, venue_id, title, kind, dedupe_key, url, raw_text, starts_at, ends_at,
                               first_seen, last_seen)
           SELECT s.id, v.id, title, kind, key, 'https://x.example/' || key, 'text of ' || key,
                  now() + d1 * interval '1 day', now() + d2 * interval '1 day',
                  now() - seen * interval '1 day', now() - last * interval '1 day'
           FROM (VALUES
             ('show',   'museum', 'Kunsthalle', 'LICHT',          'exhibition', -5,   30,   9, 0),
             ('copy1',  'guide',  'Kunsthalle', 'LICHT. Die neue', 'exhibition', 1,   NULL, 8, 0),
             ('copy2',  'guide',  NULL,         'LICHT. Die neue', 'exhibition', 2,   NULL, 7, 0),
             ('gig',    'guide',  'Nowhere',    '100% Jazz_Night', 'event',      3,   NULL, 6, 0),
             ('past',   'guide',  NULL,         'Old talk',        'event',      -9,  NULL, 5, 0),
             ('gone',   'guide',  NULL,         'Vanished',        'event',      4,   NULL, 40, 30),
             ('film',   'museum', NULL,         'Trailer',         'video',      -1,  NULL, 3, 0),
             ('always', 'museum', 'Kunsthalle', 'Collection',      'other',      NULL, NULL, 2, 0)
           ) t (key, source, venue, title, kind, d1, d2, seen, last)
           JOIN sources s ON s.name = source LEFT JOIN venues v ON v.name = venue"""
    )
    await conn.execute(
        "UPDATE events SET main_id = (SELECT id FROM events WHERE dedupe_key = 'show') WHERE dedupe_key LIKE 'copy%'"
    )
    return {
        r["dedupe_key"]: r["id"] for r in await (await conn.execute("SELECT id, dedupe_key FROM events")).fetchall()
    }


async def found(api: httpx.AsyncClient, ids: Ids, **params: Any) -> list[str]:
    r = await api.get("/api/events", params=params)
    assert r.status_code == 200, r.text
    keys = {v: k for k, v in ids.items()}
    assert r.json()["total"] == len(r.json()["items"])
    return [keys[i["id"]] for i in r.json()["items"]]


async def test_only_admins_read_events(pool: Pool) -> None:
    app = create_admin_app(AdminSettings(database_url="postgresql://x", dev_auth=True), pool)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/events")).status_code == 401
        assert (await c.get("/api/events/1")).status_code == 401


async def test_an_event_is_listed_once_with_its_copies(api: httpx.AsyncClient, ids: Ids) -> None:
    assert await found(api, ids) == ["always", "film", "past", "gig", "show", "gone"]  # newest found first
    items = (await api.get("/api/events")).json()["items"]
    show = next(i for i in items if i["id"] == ids["show"])
    assert [c["id"] for c in show["copies"]] == [ids["copy1"], ids["copy2"]]
    assert show["copies"][0]["source"] == "guide" and show["copies"][0]["main_id"] == ids["show"]
    assert (show["timezone"], show["copies"][0]["timezone"]) == ("Europe/Paris", "Europe/Berlin")


async def test_every_stored_row_can_be_listed(api: httpx.AsyncClient, ids: Ids) -> None:
    assert len(await found(api, ids, view="rows")) == 8
    assert await found(api, ids, view="rows", duplicates=True) == ["copy2", "copy1", "show"]
    assert await found(api, ids, duplicates=True) == ["show"]


async def test_by_date_puts_undated_rows_last(api: httpx.AsyncClient, ids: Ids) -> None:
    assert await found(api, ids, view="rows", sort="date") == [
        "gone", "gig", "copy2", "copy1", "film", "show", "past", "always",
    ]  # fmt: skip


async def test_text_and_source_match_any_copy(api: httpx.AsyncClient, ids: Ids) -> None:
    assert await found(api, ids, q="die neue") == ["show"]
    assert await found(api, ids, q="x.example/copy2") == ["show"]
    assert "show" in await found(api, ids, q=str(ids["copy1"]))  # digits may be part of a title, too
    assert await found(api, ids, q=f" #{ids['copy1']} ") == ["show"]
    assert await found(api, ids, q="kunsthalle", kind="exhibition") == ["show"]
    assert await found(api, ids, source="guide") == ["past", "gig", "show", "gone"]
    assert await found(api, ids, source="guide", view="rows", q="licht") == ["copy2", "copy1"]
    # One copy has to match both, not one copy the text and another the source.
    assert await found(api, ids, source="museum", q="die neue") == []


async def test_search_text_is_taken_literally(api: httpx.AsyncClient, ids: Ids) -> None:
    assert await found(api, ids, q="100%") == ["gig"]
    assert await found(api, ids, q="jazz_n") == ["gig"]
    assert await found(api, ids, q="j_zz") == []
    assert await found(api, ids, q="\\") == []
    assert await found(api, ids, q="old\x00 talk") == ["past"]


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("upcoming", ["gig", "gone"]),
        ("ongoing", ["show"]),
        ("ended", ["past"]),
        ("undated", ["always"]),
        ("published", ["film"]),
        ("stale", ["gone"]),
    ],
)
async def test_states(api: httpx.AsyncClient, ids: Ids, state: str, expected: list[str]) -> None:
    assert await found(api, ids, state=state) == expected


async def test_without_a_location_agrees_with_the_count_on_the_source(api: httpx.AsyncClient, ids: Ids) -> None:
    assert await found(api, ids, source="guide", view="rows", unlocated=True) == ["gig", "copy2"]
    guide = next(s for s in (await api.get("/api/sources")).json() if s["name"] == "guide")
    assert guide["unlocated_count"] == 2


async def test_pages(api: httpx.AsyncClient, ids: Ids) -> None:
    first = (await api.get("/api/events", params={"limit": 4})).json()
    second = (await api.get("/api/events", params={"limit": 4, "offset": 4})).json()
    assert (first["total"], second["total"]) == (6, 6)
    assert [i["id"] for i in second["items"]] == [ids["show"], ids["gone"]]
    beyond = (await api.get("/api/events", params={"offset": 100})).json()
    assert (beyond["total"], beyond["items"]) == (6, [])


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 999}, {"offset": -1}, {"state": "x"}, {"view": "x"}])
async def test_bad_filters_are_refused(api: httpx.AsyncClient, params: dict[str, Any]) -> None:
    assert (await api.get("/api/events", params=params)).status_code == 422


async def test_one_event_with_everything_stored(api: httpx.AsyncClient, ids: Ids) -> None:
    show = (await api.get(f"/api/events/{ids['show']}")).json()
    assert show["raw_text"] == "text of show" and show["dedupe_key"] == "show" and show["embedding_model"] is None
    assert show["venue_detail"]["precision"] == "exact" and show["venue_detail"]["lat"] == 53.5
    assert [g["id"] for g in show["group"]] == [ids["show"], ids["copy1"], ids["copy2"]]
    copy = (await api.get(f"/api/events/{ids['copy2']}")).json()
    assert copy["main_id"] == ids["show"] and copy["venue_detail"] is None
    assert [g["id"] for g in copy["group"]] == [ids["show"], ids["copy1"], ids["copy2"]]
    assert (await api.get(f"/api/events/{ids['gig']}")).json()["group"] == []
    assert (await api.get("/api/events/99999999")).status_code == 404
    assert (await api.get("/api/events/99999999999999999999")).status_code in {404, 422}


async def test_an_imported_source_is_listed_but_has_no_page(
    api: httpx.AsyncClient, ids: Ids, conn: AsyncConnection[DictRow]
) -> None:
    await conn.execute("INSERT INTO sources (name, type, url) VALUES ('by-hand', 'feed', 'https://hand.example')")
    await conn.execute(
        "INSERT INTO events (source_id, title, kind, dedupe_key) SELECT id, 'Import', 'event', 'i' FROM sources "
        "WHERE name = 'by-hand'"
    )
    page = (await api.get("/api/events", params={"source": "by-hand"})).json()
    assert page["sources"] == ["by-hand", "guide", "museum"]  # all there are, whatever the filter
    assert [i["source_configured"] for i in page["items"]] == [False]
    assert (await api.get(f"/api/events/{ids['show']}")).json()["source_configured"] is True
