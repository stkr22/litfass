"""Radius, unknown locations, what is farther away, and travel times, through the MCP tools."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from psycopg import AsyncConnection
from psycopg.rows import DictRow
from starlette.testclient import TestClient

from litfass.config import Settings
from litfass.geocode import Geocoder
from litfass.ingest import Item, upsert_event, upsert_source
from litfass.server import State, create_app
from litfass.travel import TravelClient

from .conftest import FakeEmbedder, days
from .test_server import HEADERS, call, rpc

HOME = (52.52, 13.4)
PLACES: dict[str, tuple[str | None, tuple[float, float] | None, str | None]] = {
    # name: town, position, precision; distances from home in km
    "Fabrik": ("Berlin", (52.53, 13.33), "exact"),  # 4.9
    "Schloss": ("Bernau", (52.68, 13.59), "exact"),  # 22
    "Kulturforum": ("Eberswalde", (52.83, 13.82), "town"),  # 45
    "Residenz": ("München", (48.14, 11.58), "exact"),  # 504
    "Mystery": (None, None, None),
}


@pytest.fixture
async def placed(conn: AsyncConnection[DictRow]) -> dict[str, int]:
    source = await upsert_source(conn, "portal", "feed", "https://portal.example", "Berlin")
    ids: dict[str, int] = {}
    for n, (venue, (town, at, precision)) in enumerate(PLACES.items(), 1):
        item = Item(
            title=f"Concert {venue}",
            dedupe_key=venue,
            kind="event",
            summary="music",
            starts_at=days(5 - n / 2),  # the farthest is the earliest
            ends_at=days(6),
            registration_closes_at=days(1),
            city=town,
            venue={"name": venue, "city": town},
        )
        ids[venue], _ = await upsert_event(conn, source, item, FakeEmbedder.vector("music"), FakeEmbedder.model)
        if at:
            await conn.execute(
                "UPDATE venues SET lat = %s, lon = %s, precision = %s, town = %s WHERE name = %s",
                (*at, precision, town, venue),
            )
    video = Item(title="Concert film", dedupe_key="video", kind="video", summary="music", starts_at=days(1))
    ids["video"], _ = await upsert_event(conn, source, video)
    return ids


type Start = Callable[..., tuple[TestClient, State]]


@pytest.fixture
def start(placed: dict[str, int], schema: str):
    clients = []

    def _start(**settings: Any) -> tuple[TestClient, State]:
        values: dict[str, Any] = {"home_lat": HOME[0], "home_lon": HOME[1], **settings}
        app, state = create_app(
            Settings(database_url=schema, mcp_token="secret", **values),
            FakeEmbedder(),
            run_migrations=False,
            metrics_loop=False,
        )
        client = TestClient(app, headers=HEADERS)
        client.__enter__()
        clients.append(client)
        return client, state

    yield _start
    for c in clients:
        c.__exit__(None, None, None)


def names(out: dict) -> list[str]:
    return [r["title"].removeprefix("Concert ") for r in out["results"]]


def error(client: TestClient, tool: str, **arguments: Any) -> str:
    result = rpc(client, "tools/call", {"name": tool, "arguments": arguments}).json()["result"]
    assert result["isError"], result
    return result["content"][0]["text"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("search_events", {}),
        ("search_events", {"query": "music", "kind": "event"}),
        ("upcoming", {}),
        ("ending_soon", {}),
        ("registration_deadlines", {}),
    ],
)
def test_the_default_radius_applies_and_says_what_it_left_out(start: Start, tool: str, arguments: dict) -> None:
    client, _ = start()
    out = call(client, tool, **arguments)
    assert out["area"] == {"near": "home", "max_km": 20}
    got = [n for n in names(out) if n != "film"]
    assert got == ["Fabrik", "Mystery"]  # the unknown one last, though it starts first
    fabrik, mystery = (next(r for r in out["results"] if r["title"].endswith(n)) for n in got)
    assert fabrik["distance_km"] == pytest.approx(4.8, abs=0.3) and "location" not in fabrik
    assert mystery["location"] == "unknown" and "distance_km" not in mystery
    farther = out["farther_away"]
    assert (farther["count"], farther["within_km"]) == (3, {"25": 1, "50": 2})
    assert (farther["nearest"]["title"], farther["nearest"]["city"]) == ("Concert Schloss", "Bernau")
    assert not [k for r in out["results"] for k in r if k.startswith(("_", "geo_"))]


def test_a_reported_radius_can_be_passed_on(start: Start) -> None:
    client, _ = start()
    out = call(client, "upcoming", max_km=25, kind="event", compact=True)
    assert names(out) == ["Schloss", "Fabrik", "Mystery"]
    assert out["farther_away"]["within_km"] == {"55": 1}
    assert "distance_km" in out["results"][0]
    out = call(client, "upcoming", max_km=0, kind="event")
    assert names(out) == ["Residenz", "Kulturforum", "Schloss", "Fabrik", "Mystery"]
    assert "farther_away" not in out and out["area"]["max_km"] is None
    assert out["results"][1]["location"] == "town_only"


def test_a_city_or_source_replaces_the_default_radius(start: Start) -> None:
    client, _ = start()
    assert names(call(client, "upcoming", city="münchen")) == ["Residenz"]
    # The source is in Berlin: what names no place may be there too, and is marked.
    out = call(client, "upcoming", city="Berlin", kind="event")
    assert names(out) == ["Fabrik", "Mystery"]
    assert out["results"][1]["location"] == "unknown"
    assert len(names(call(client, "search_events", source="portal", kind="event"))) == 5


def test_videos_have_no_location_to_miss(start: Start) -> None:
    client, _ = start()
    film = next(r for r in call(client, "search_events")["results"] if r["kind"] == "video")
    assert "location" not in film and "distance_km" not in film


def test_configurable_and_off(start: Start) -> None:
    client, _ = start(default_max_km=30)
    assert names(call(client, "upcoming", kind="event")) == ["Schloss", "Fabrik", "Mystery"]
    client, _ = start(default_max_km=0)
    out = call(client, "upcoming", kind="event")
    assert len(out["results"]) == 5 and "distance_km" in out["results"][0]


def test_without_a_home_nothing_is_limited(start: Start) -> None:
    client, _ = start(home_lat=None, home_lon=None)
    out = call(client, "upcoming", kind="event")
    assert len(out["results"]) == 5 and "area" not in out
    assert "no home is configured" in error(client, "upcoming", max_km=10)
    assert names(call(client, "upcoming", near="48.1, 11.5", kind="event")) == ["Residenz", "Mystery"]


def test_near_a_place(start: Start) -> None:
    client, state = start()
    status = 200

    def nominatim(request: httpx.Request) -> httpx.Response:
        known = request.url.params["q"] == "Eberswalde"
        return httpx.Response(status, json=[{"lat": "52.83", "lon": "13.82"}] if known else [])

    http = httpx.AsyncClient(transport=httpx.MockTransport(nominatim))
    state.area.geocoder = Geocoder("https://geo.example", "test", http, pause=0)
    out = call(client, "upcoming", near="Eberswalde", kind="event")
    assert out["area"] == {"near": "Eberswalde", "lat": 52.83, "lon": 13.82, "max_km": 20}
    assert names(out) == ["Kulturforum", "Mystery"]
    assert "not found" in error(client, "upcoming", near="Nowhere")
    assert "not a latitude" in error(client, "upcoming", near="99, 10")
    status = 503
    assert "right now" in error(client, "upcoming", near="Eberswalde")


def test_get_event_says_how_far(start: Start, placed: dict[str, int]) -> None:
    client, _ = start()
    assert call(client, "get_event", event_id=placed["Residenz"])["distance_km"] > 490
    assert call(client, "get_event", event_id=placed["Mystery"])["location"] == "unknown"


def travel(state: State, answer: Callable[[dict], Any]) -> list[dict]:
    asked: list[dict] = []

    async def server(_: str, arguments: dict[str, Any]) -> Any:
        asked.append(arguments)
        return answer(arguments)

    state.area.travel = TravelClient("https://travel.example", call=server)
    return asked


def test_travel_time_decides_and_the_unknown_stay(start: Start, conn: AsyncConnection[DictRow]) -> None:
    client, state = start()

    def answer(arguments: dict) -> dict:
        near, far = sorted(arguments["destinations"], key=lambda d: d["lon"])
        return {
            "results": [{"id": near["id"], "minutes": 17, "basis": "fresh", "borderline": True}],
            "not_reachable": [far["id"]],
            "unknown": [],
            "attribution": "Transitous",
        }

    asked = travel(state, answer)
    for tool in ("upcoming", "search_events"):
        out = call(client, tool, max_minutes=30, kind="event")
        assert names(out)[0] == "Fabrik" and set(names(out)[1:]) == {"Kulturforum", "Mystery"}
        assert (out["results"][0]["travel_minutes"], out["results"][0]["travel_time"]) == (17, "borderline")
        assert all(r["travel_time"] == "unknown" for r in out["results"][1:])  # no exact position
        # Schloss is out of reach, Residenz too far to ask.
        assert out["travel"] == {"mode": "transit", "max_minutes": 30, "out_of_reach": 2, "attribution": "Transitous"}
        assert "farther_away" not in out
    assert len(asked[0]["destinations"]) == 2
    assert "T18:00" in asked[0]["departure"]


def test_a_guess_of_the_travel_server_is_not_passed_on(start: Start) -> None:
    client, state = start()

    def answer(arguments: dict) -> dict:
        first, second = arguments["destinations"]
        rows = [(first["id"], "fresh"), (second["id"], "straight_line")]
        return {"results": [{"id": i, "minutes": 20, "basis": basis} for i, basis in rows]}

    travel(state, answer)
    out = call(client, "upcoming", max_minutes=30, kind="event")
    assert len([r for r in out["results"] if "travel_minutes" in r]) == 1


def test_without_travel_times_the_radius_applies_and_the_answer_says_so(start: Start) -> None:
    client, state = start()
    out = call(client, "upcoming", max_minutes=30, kind="event")
    assert "not configured" in out["travel_note"]
    assert names(out) == ["Fabrik", "Mystery"] and out["farther_away"]["count"] == 3

    def broken(_: dict) -> Any:
        raise RuntimeError("down")

    travel(state, broken)
    out = call(client, "upcoming", max_minutes=30, kind="event")
    assert "not available" in out["travel_note"] and names(out) == ["Fabrik", "Mystery"]
    assert "at most 60" in error(client, "upcoming", max_minutes=90)


def test_blank_values_of_small_models_are_unset(start: Start) -> None:
    client, _ = start()
    out = call(client, "upcoming", near="", max_km="", max_minutes="", kind="event")
    assert names(out) == ["Fabrik", "Mystery"]
    assert names(call(client, "upcoming", near=None, max_km=None, max_minutes=None, kind="event")) == names(out)
    error(client, "upcoming", max_km=-1)


def test_home_needs_both_coordinates() -> None:
    with pytest.raises(ValueError, match="go together"):
        Settings(database_url="x", home_lat=53.0)
