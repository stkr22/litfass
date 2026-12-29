"""Default venues, stated places and the venue lookup."""

from datetime import timedelta

import httpx
from psycopg import AsyncConnection
from psycopg.rows import DictRow

from litfass.crawl.config import Venue
from litfass.crawl.extractors import Context
from litfass.crawl.extractors.common import venue_from
from litfass.crawl.extractors.ical import extract_ical
from litfass.crawl.extractors.jsonld import extract_jsonld
from litfass.crawl.locate import locate_venues
from litfass.crawl.models import Page, RawItem, VenueRef
from litfass.crawl.pipeline import build_items
from litfass.geocode import Geocoder
from litfass.ingest import Item, apply_default_venue, upsert_event, upsert_source

from .conftest import NOW, TZ, make_source

KULTURHAUS = {"name": "Kulturhaus", "address": "Beispielstr. 20", "city": "Berlin"}


def page(ctype: str, text: str) -> list[Page]:
    return [Page(url="https://x.example/", status=200, content_type=ctype, text=text)]


def test_a_place_is_read_from_what_there_is() -> None:
    ref = venue_from("Fabrik", "Musterstr. 36, 10115 Berlin", None, (52.53, 13.33))
    assert ref == VenueRef(name="Fabrik", address="Musterstr. 36, 10115 Berlin", city="Berlin", lat=52.53, lon=13.33)
    only_town = venue_from(None, None, "Eberswalde", (0, 0))
    assert only_town is not None and (only_town.name, only_town.lat) == ("Eberswalde", None)
    assert venue_from(None, None, None, (52.5, 13.4)) is None


def test_coordinates_in_ical_and_jsonld() -> None:
    when = NOW + timedelta(days=5)
    ics = (
        "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:x\nBEGIN:VEVENT\nUID:1\nSUMMARY:Gig\n"
        f"DTSTART:{when:%Y%m%dT%H%M%SZ}\nLOCATION:Fabrik\\, Musterstr. 36\\, 10115 Berlin\nGEO:52.53;13.33\n"
        "END:VEVENT\nEND:VCALENDAR\n"
    )
    ld = (
        '<script type="application/ld+json">{"@context":"https://schema.org","@type":"MusicEvent","name":"Gig",'
        f'"startDate":"{when.isoformat()}","location":{{"@type":"Place","name":"Fabrik",'
        '"address":"Musterstr. 36, 10115 Berlin","geo":{"latitude":"52.53","longitude":13.33}}}</script>'
    )
    ctx = Context(make_source(city="Potsdam"), TZ, NOW)
    for got in (extract_ical(page("text/calendar", ics), ctx), extract_jsonld(page("text/html", ld), ctx)):
        assert got is not None and got.items[0].venue is not None
        venue = got.items[0].venue
        assert (venue.name, venue.city, venue.lat, venue.lon) == ("Fabrik", "Berlin", 52.53, 13.33)


def test_the_default_venue_stands_in_unless_another_place_is_stated() -> None:
    source = make_source(city="Berlin", venue=Venue.model_validate(KULTURHAUS))

    def stored(venue: VenueRef | None) -> tuple[str | None, str | None]:
        raw = RawItem(title="Dance", kind="event", starts_at=NOW + timedelta(days=3), venue=venue)
        [(item, ref)], _ = build_items([raw], source, TZ, NOW)
        return ref.name if ref else None, item.city

    for house in (None, VenueRef(name="K6"), VenueRef(name="K6", city="berlin")):
        assert stored(house) == (None, None)  # filled in with the default when stored
    assert stored(VenueRef(name="Theater", city="Eberswalde")) == ("Theater", "Eberswalde")
    assert stored(VenueRef(name="Alte Post", address="Poststr. 1")) == ("Alte Post", None)
    source = make_source(city="Berlin", venue=Venue(address="Beispielstr. 20"))
    assert source.default_venue is not None
    assert (source.default_venue["name"], source.default_venue["city"]) == ("Beispielstr. 20", "Berlin")


async def venues_of(conn: AsyncConnection[DictRow]) -> dict[str, str | None]:
    cur = await conn.execute("SELECT e.title, v.address FROM events e LEFT JOIN venues v ON v.id = e.venue_id")
    return {r["title"]: r["address"] for r in await cur.fetchall()}


async def test_a_default_venue_reaches_stored_events_and_can_be_corrected(conn: AsyncConnection[DictRow]) -> None:
    source = await upsert_source(conn, "house", "venue", "https://x.example", "Berlin")
    for title, kind, venue in (
        ("Dance", "event", None),
        ("Trailer", "video", None),
        ("Tour", "event", {"name": "Theater", "city": "Eberswalde", "address": "Am Markt"}),
    ):
        await upsert_event(conn, source, Item(title=title, dedupe_key=title, kind=kind, venue=venue))
    assert await apply_default_venue(conn, source, {"name": "Str. 1", "address": "Str. 1", "city": "Berlin"}) == 1
    assert await venues_of(conn) == {"Dance": "Str. 1", "Trailer": None, "Tour": "Am Markt"}
    # Goes by its address, so a corrected one is another venue; the event moves along.
    assert await apply_default_venue(conn, source, {"name": "Str. 2", "address": "Str. 2", "city": "Berlin"}) == 1
    assert (await venues_of(conn))["Dance"] == "Str. 2"
    assert await apply_default_venue(conn, source, {"name": "Str. 2", "address": "Str. 2", "city": "Berlin"}) == 0
    # Once the page names the place, the default lets go of it.
    dance = Item(title="Dance", dedupe_key="Dance", kind="event", venue={"name": "Alte Post", "address": "Poststr."})
    await upsert_event(conn, source, dance)
    assert await apply_default_venue(conn, source, None) == 0
    assert (await venues_of(conn))["Dance"] == "Poststr."


async def test_removing_the_default_leaves_the_location_unknown(conn: AsyncConnection[DictRow]) -> None:
    source = await upsert_source(conn, "house", "venue", "https://x.example", "Berlin")
    await upsert_event(conn, source, Item(title="Dance", dedupe_key="d", kind="event"))
    await apply_default_venue(conn, source, KULTURHAUS)
    assert await apply_default_venue(conn, source, None) == 1
    assert await venues_of(conn) == {"Dance": None}


async def test_the_lookup_fills_in_what_is_missing_and_survives_an_outage(conn: AsyncConnection[DictRow]) -> None:
    source = await upsert_source(conn, "portal", "feed", "https://x.example", "Berlin")
    given = {"city": "Berlin", "lat": 52.5, "lon": 13.3}
    for name, where in {"Fabrik": {"city": "Berlin"}, "Nirgends": {}, "Given": given}.items():
        item = Item(title=name, dedupe_key=name, kind="event", venue={"name": name, **where})
        await upsert_event(conn, source, item)
    status, asked = 503, 0

    def nominatim(request: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += 1
        hit = {"lat": "52.52", "lon": "13.33", "address": {"city": "Berlin"}}
        return httpx.Response(status, json=[hit] if "Berlin" in request.url.params["q"] else [])

    async def state() -> dict[str, tuple]:
        cur = await conn.execute("SELECT name, precision, town, lookup_at IS NOT NULL AS asked FROM venues")
        return {r["name"]: (r["precision"], r["town"], r["asked"]) for r in await cur.fetchall()}

    geo = Geocoder("https://g.example", "t", httpx.AsyncClient(transport=httpx.MockTransport(nominatim)), pause=0)
    assert await locate_venues(conn, geo) == 0
    assert asked == 4  # stops after several failures in a row and will ask again
    assert set((await state()).values()) == {(None, None, False), ("exact", None, False)}
    status = 200
    assert await locate_venues(conn, geo) == 1
    assert await state() == {
        "Fabrik": ("exact", "Berlin", True),
        "Nirgends": (None, None, True),
        "Given": ("exact", None, False),
    }
    before = asked
    await locate_venues(conn, geo)
    assert asked == before  # not again within the month
    # An address that turns up later is worth another try.
    late = Item(title="Nirgends", dedupe_key="Nirgends", kind="event", venue={"name": "Nirgends", "address": "Weg 1"})
    await upsert_event(conn, source, late)
    await locate_venues(conn, geo)
    assert asked > before


async def test_single_timeouts_do_not_end_the_lookup(conn: AsyncConnection[DictRow]) -> None:
    source = await upsert_source(conn, "portal", "feed", "https://x.example", None)
    for i in range(8):
        venue = {"name": f"Haus {i}", "city": f"Ort {i}"}
        await upsert_event(conn, source, Item(title=f"E{i}", dedupe_key=f"e{i}", kind="event", venue=venue))
    asked: dict[str, int] = {}

    def nominatim(request: httpx.Request) -> httpx.Response:
        q = request.url.params["q"]
        asked[q] = asked.get(q, 0) + 1
        # Every second town times out once; "Ort 5" always does.
        if q == "Ort 5" or (q in {"Ort 1", "Ort 3", "Ort 7"} and asked[q] == 1):
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json=[{"lat": "52.52", "lon": "13.33"}])

    geo = Geocoder("https://g.example", "t", httpx.AsyncClient(transport=httpx.MockTransport(nominatim)), pause=0)
    assert await locate_venues(conn, geo) == 7
    assert asked["Ort 5"] == 2  # retried, then left for the next run
    cur = await conn.execute("SELECT name FROM venues WHERE lookup_at IS NULL")
    assert [r["name"] for r in await cur.fetchall()] == ["Haus 5"]
