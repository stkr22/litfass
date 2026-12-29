"""HTML pages without structured data: clean, hash, snapshot, LLM, store."""

from datetime import UTC, datetime, timedelta

import pytest
from psycopg import AsyncConnection
from psycopg.rows import DictRow

from litfass.crawl.config import CrawlerSettings
from litfass.crawl.fetch import Fetcher
from litfass.crawl.runner import Services, _process, is_due, load_state, sync_sources
from litfass.crawl.snapshots import SnapshotStore
from litfass.metrics import Metrics

from .conftest import make_source
from .fakes import FakeChat, FakeS3
from .test_pipeline_db import Web

HTML = """<!doctype html><html><head><title>Programm</title></head><body><nav>Menü Start</nav><main>
<h1>Programm November</h1>
<h2>Konzert Nordlicht</h2><p>Sa. 21.11. um 20 Uhr spielt die Band Nordlicht in der großen Halle. Eintritt frei.</p>
<h2>Ausstellung Salz und Stein</h2><p>Noch bis 14.02.2027 im Foyer, täglich von 10 bis 18 Uhr geöffnet.</p>
</main><footer>Impressum</footer></body></html>"""
ANSWER = {
    "items": [
        {"title": "Konzert Nordlicht", "kind": "event", "starts_at": "2026-11-21T20:00", "raw_text": "spielt die Band"},
        {"title": "Salz und Stein", "kind": "exhibition", "starts_at": "2026-11-01", "ends_at": "2027-02-14"},
        {"title": "Erfundenes Festival der Phantasie", "starts_at": "2026-12-24"},
    ]
}


@pytest.fixture
def web() -> Web:
    w = Web()
    w.routes["/programm"] = ("text/html", HTML)
    return w


@pytest.fixture
def settings(schema: str) -> CrawlerSettings:
    return CrawlerSettings(database_url=schema, geocode=False)


def source(**kw: object):
    return make_source(**{"url": "https://venue.example/programm", "type": "venue", **kw})


async def go(
    web: Web,
    settings: CrawlerSettings,
    sid: int,
    chain: list[FakeChat],
    s3: FakeS3 | None = None,
    *,
    force: bool = False,
    **kw: object,
):
    fetcher = Fetcher("test-agent", client=web.client())
    store = SnapshotStore(CrawlerSettings(database_url="x", s3_bucket="b"), client=s3) if s3 is not None else None
    svc = Services(settings, fetcher, None, None, store, chain)
    try:
        assert settings.database_url is not None
        return await _process(
            settings.database_url.get_secret_value(), source(**kw), sid, svc, force=force, extractor=None
        )
    finally:
        await fetcher.aclose()


async def setup(conn: AsyncConnection[DictRow]) -> int:
    return (await sync_sources(conn, [source()]))["club"]


async def last_run(conn: AsyncConnection[DictRow]) -> dict:
    cur = await conn.execute("SELECT * FROM scrape_runs ORDER BY id DESC LIMIT 1")
    row = await cur.fetchone()
    assert row is not None
    return row


@pytest.fixture(autouse=True)
def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 16, 12, 0, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr("litfass.crawl.runner.datetime", Frozen)


async def test_llm_path_stores_items_rejects_hallucinations_and_snapshots(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid, s3 = await setup(conn), FakeS3()
    primary = FakeChat("openai", [ANSWER])
    assert await go(web, settings, sid, [primary], s3) == "success"
    run = await last_run(conn)
    assert (run["extractor"], run["llm_provider"], run["llm_calls"], run["items_new"], run["items_rejected"]) == (
        "llm",
        "openai",
        1,
        2,
        1,
    )
    assert run["snapshot_key"] in s3.objects and run["snapshot_key"].startswith("snapshots/club/2026-11-16/")
    cur = await conn.execute("SELECT title, kind FROM events ORDER BY title")
    assert [(r["title"], r["kind"]) for r in await cur.fetchall()] == [
        ("Konzert Nordlicht", "event"),
        ("Salz und Stein", "exhibition"),
    ]
    store = SnapshotStore(CrawlerSettings(database_url="x", s3_bucket="b"), client=s3)
    assert "Konzert Nordlicht" in await store.get(run["snapshot_key"])


async def test_unchanged_page_makes_zero_llm_calls_and_no_new_snapshot(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid, s3 = await setup(conn), FakeS3()
    await go(web, settings, sid, [FakeChat("openai", [ANSWER])], s3)
    second = FakeChat("openai", [])
    assert await go(web, settings, sid, [second], s3) == "success"
    run = await last_run(conn)
    assert (run["llm_calls"], run["items_touched"], run["snapshot_key"]) == (0, 2, None)
    assert second.calls == [] and len(s3.objects) == 1


async def test_changed_page_extracts_again_and_snapshots_again(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid, s3 = await setup(conn), FakeS3()
    await go(web, settings, sid, [FakeChat("openai", [ANSWER])], s3)
    web.routes["/programm"] = ("text/html", HTML.replace("Eintritt frei", "Eintritt 5 Euro"))
    await go(web, settings, sid, [FakeChat("openai", [ANSWER])], s3)
    assert len(s3.objects) == 2


async def test_no_provider_is_pending_and_leaves_state_alone(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid = await setup(conn)
    chain = [FakeChat("openai", [], up=False), FakeChat("gemini", [], up=False)]
    assert await go(web, settings, sid, chain) == "pending_extraction"
    cur = await conn.execute("SELECT last_extracted_hash, last_extracted_at FROM sources")
    assert await cur.fetchone() == {"last_extracted_hash": None, "last_extracted_at": None}
    # The endpoint comes back: the next run extracts, because the hash was never marked as done.
    assert await go(web, settings, sid, [FakeChat("openai", [ANSWER])]) == "success"


async def test_gemini_used_when_openai_is_offline(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid = await setup(conn)
    chain = [FakeChat("openai", [], up=False), FakeChat("gemini", [ANSWER])]
    assert await go(web, settings, sid, chain) == "success"
    assert (await last_run(conn))["llm_provider"] == "gemini"


async def test_dropped_item_goes_stale_after_llm_change(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid = await setup(conn)
    await go(web, settings, sid, [FakeChat("openai", [ANSWER])])
    web.routes["/programm"] = ("text/html", HTML.replace("Konzert Nordlicht", "Konzert Nordlicht (ausverkauft)"))
    await go(web, settings, sid, [FakeChat("openai", [{"items": [ANSWER["items"][1]]}])])
    cur = await conn.execute("SELECT title FROM events WHERE last_seen < (SELECT last_extracted_at FROM sources)")
    assert [r["title"] for r in await cur.fetchall()] == ["Konzert Nordlicht"]


async def test_snapshot_prune_drops_old_objects() -> None:
    s3 = FakeS3()
    store = SnapshotStore(CrawlerSettings(database_url="x", s3_bucket="b"), client=s3)
    await store.put("snapshots/a/2026-01-01/old.md.zst", "old")
    await store.put("snapshots/a/2026-11-16/new.md.zst", "new")
    body, ts = s3.objects["snapshots/a/2026-01-01/old.md.zst"]
    s3.objects["snapshots/a/2026-01-01/old.md.zst"] = (body, ts - timedelta(days=100))
    assert await store.prune() == 1
    assert list(s3.objects) == ["snapshots/a/2026-11-16/new.md.zst"]
    assert await store.latest("a") == "snapshots/a/2026-11-16/new.md.zst"


LISTING = [f"Lesung Nummer {i} im Haus" for i in range(10, 20)]


def listing_html(titles: list[str], note: str = "") -> str:
    cards = "".join(f"<h2>{t}</h2><p>Am 21.11.2026 um 20 Uhr in der großen Halle. Eintritt frei.</p>" for t in titles)
    return f"<html><body><main><h1>Programm</h1><p>{note}</p>{cards}</main></body></html>"


def listing_answer(titles: list[str], day: str = "2026-11-21") -> dict:
    return {"items": [{"title": t, "kind": "event", "starts_at": f"{day}T20:00"} for t in titles]}


async def read_page(web: Web, settings: CrawlerSettings, sid: int, answer: dict) -> tuple[str, int]:
    """One run with one canned answer: its status, and how often the model was asked. ``llm`` tier: no selectors."""
    primary = FakeChat("openai", [answer])
    return await go(web, settings, sid, [primary], extractor="llm"), len(primary.calls)


async def extracted_hash(conn: AsyncConnection[DictRow]) -> str | None:
    row = await (await conn.execute("SELECT last_extracted_hash FROM sources")).fetchone()
    assert row is not None
    return row["last_extracted_hash"]


async def test_an_empty_answer_is_partial_and_the_unchanged_page_is_read_again(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid = await setup(conn)
    web.routes["/programm"] = ("text/html", listing_html(LISTING))
    for _ in range(5):  # however often: nothing is never taken for the content of a page
        assert await read_page(web, settings, sid, {"items": []}) == ("partial", 1)
        assert await extracted_hash(conn) is None
    assert "no items" in (await last_run(conn))["error"]
    assert await read_page(web, settings, sid, listing_answer(LISTING)) == ("success", 1)
    assert (await last_run(conn))["items_new"] == 10
    assert await read_page(web, settings, sid, {"items": []}) == ("success", 0)  # now the gate holds


async def test_a_page_stored_as_extracted_with_nothing_is_read_again(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    # What earlier versions left behind: a successful run with 0 items and its hash as extracted.
    sid = await setup(conn)
    web.routes["/programm"] = ("text/html", listing_html(LISTING))
    await read_page(web, settings, sid, {"items": []})
    await conn.execute("UPDATE scrape_runs SET status = 'success', error = NULL")
    await conn.execute("UPDATE sources SET last_extracted_hash = (SELECT content_hash FROM scrape_runs)")
    await conn.execute("UPDATE sources SET last_extracted_at = now()")
    assert await read_page(web, settings, sid, listing_answer(LISTING)) == ("success", 1)


async def test_a_page_of_past_events_only_was_read_and_is_not_partial(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid = await setup(conn)
    web.routes["/programm"] = ("text/html", listing_html(LISTING))
    assert await read_page(web, settings, sid, listing_answer(LISTING, "2024-01-05")) == ("success", 1)
    run = await last_run(conn)
    assert (run["items_seen"], run["items_rejected"]) == (0, 10)
    for _ in range(2):  # and an unchanged page stays unread, also after a run that touched nothing
        assert await read_page(web, settings, sid, {"items": []}) == ("success", 0)


async def test_far_fewer_items_are_stored_but_partial_until_the_retries_agree(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid = await setup(conn)
    web.routes["/programm"] = ("text/html", listing_html(LISTING))
    await read_page(web, settings, sid, listing_answer(LISTING))
    before = await extracted_hash(conn)
    web.routes["/programm"] = ("text/html", listing_html([*LISTING, "Neue Lesung"]))
    short = listing_answer(["Neue Lesung", *LISTING[:2]])
    for _ in range(3):
        assert await read_page(web, settings, sid, short) == ("partial", 1)
        assert await extracted_hash(conn) == before
    assert "3 items" in (await last_run(conn))["error"]
    cur = await conn.execute("SELECT count(*) AS n FROM events")
    assert await cur.fetchone() == {"n": 11}  # what was read is stored all the same
    # The list really got shorter: the fourth reading of the same page is believed.
    assert await read_page(web, settings, sid, short) == ("success", 1)
    assert await extracted_hash(conn) != before


async def test_a_moderately_shorter_list_is_a_success(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid = await setup(conn)
    web.routes["/programm"] = ("text/html", listing_html(LISTING))
    await read_page(web, settings, sid, listing_answer(LISTING))
    web.routes["/programm"] = ("text/html", listing_html(LISTING[:6]))
    assert await read_page(web, settings, sid, listing_answer(LISTING[:6])) == ("success", 1)


async def test_a_partial_run_is_retried_on_the_backoff_and_counted_in_the_metric(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid = await setup(conn)
    await read_page(web, settings, sid, {"items": []})
    state = await load_state(conn, sid)
    assert state.failures_since_success == 1 and state.last_finished is not None
    assert is_due(timedelta(days=1), state, state.last_finished + timedelta(minutes=15))
    m = Metrics()
    await m._refresh_crawl(conn)
    assert m.consecutive_failures.labels(source="club")._value.get() == 1


async def test_an_archive_the_model_skipped_is_not_partial(
    conn: AsyncConnection[DictRow], web: Web, settings: CrawlerSettings
) -> None:
    sid = await setup(conn)
    web.routes["/programm"] = ("text/html", listing_html(LISTING))
    await read_page(web, settings, sid, listing_answer(LISTING))
    web.routes["/programm"] = ("text/html", listing_html(LISTING, "Neu"))
    # Season over: the same ten listings are still there, all of them past.
    assert await read_page(web, settings, sid, {"items": [], "skipped_past": 10}) == ("success", 1)
    assert await read_page(web, settings, sid, {"items": []}) == ("success", 0)
    run = await last_run(conn)
    assert run["items_touched"] == 0
