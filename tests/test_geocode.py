import httpx
import pytest

from litfass.geocode import Geocoder, LookupUnavailableError, Point, distance_km, is_room

BERLIN = (52.52, 13.4)
EBERSWALDE = (52.83, 13.82)
MUNICH = (48.14, 11.58)


def hit(at: Point, town: str = "Berlin", importance: float = 0.4) -> dict:
    return {"lat": str(at[0]), "lon": str(at[1]), "address": {"city": town}, "importance": importance}


class Nominatim:
    """Answers by exact query; ``bounded:`` and ``town:`` prefixes tell the kinds of search apart."""

    def __init__(self, places: dict[str, list[dict]]) -> None:
        self.places = places
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        p = request.url.params
        key = ("bounded:" if "bounded" in p else "") + ("town:" if "featureType" in p else "") + p["q"]
        self.asked.append(key)
        return httpx.Response(200, json=self.places.get(key, []))

    def geocoder(self) -> Geocoder:
        return Geocoder("https://geo.example", "test", httpx.AsyncClient(transport=httpx.MockTransport(self)), pause=0)


async def test_the_address_wins_then_the_name_then_the_name_without_its_last_words() -> None:
    web = Nominatim(
        {
            "town:Berlin": [hit(BERLIN)],
            "Beispielstr. 20, Berlin": [hit((52.55, 13.42))],
            "Kulturhaus, Berlin": [hit((52.551, 13.421))],
        }
    )
    geo = web.geocoder()
    found = await geo.find("Kulturhaus K6", "Beispielstr. 20", "Berlin")
    assert found is not None and (found.lat, found.precision, found.town) == (52.55, "exact", "Berlin")
    found = await geo.find("Kulturhaus K6", None, "Berlin")
    assert found is not None and found.lat == 52.551
    assert web.asked.count("town:Berlin") == 1  # remembered


async def test_a_match_far_from_the_stated_town_is_refused_and_the_town_remains() -> None:
    geo = Nominatim(
        {"town:Eberswalde": [hit(EBERSWALDE, "Eberswalde")], "Kulturhaus, Eberswalde": [hit(MUNICH)]}
    ).geocoder()
    found = await geo.find("Kulturhaus", None, "Eberswalde")
    assert found is not None and (found.lat, found.precision, found.town) == (52.83, "town", "Eberswalde")


async def test_without_a_town_only_an_unambiguous_match_in_the_region_counts() -> None:
    web = Nominatim(
        {
            "bounded:Fabrik": [hit(BERLIN)],
            "bounded:Stadtpark": [hit(BERLIN), hit(EBERSWALDE)],
            "Fabrik": [hit(MUNICH)],
            "bounded:Großer Saal": [hit(BERLIN)],
        }
    )
    geo = web.geocoder()
    found = await geo.find("Fabrik", None, None, BERLIN)
    assert found is not None and found.lat == BERLIN[0]
    assert await geo.find("Stadtpark", None, None, BERLIN) is None
    assert await geo.find("Großer Saal", None, None, BERLIN) is None  # a room is in many buildings
    assert await geo.find("Fabrik", None, None, None) is None
    before = len(web.asked)
    assert await geo.find("Online", None, "Berlin", BERLIN) is None
    assert len(web.asked) == before


async def test_near_prefers_known_places_and_the_region() -> None:
    geo = Nominatim(
        {
            "bounded:town:Eberswalde": [hit(EBERSWALDE)],
            # A small quarter of another town has the name of two well-known parks.
            "bounded:town:Stadtpark": [hit((52.35, 14.55), importance=0.13)],
            "bounded:Stadtpark": [hit(BERLIN, importance=0.35), hit(EBERSWALDE, importance=0.2)],
            "bounded:München": [hit(EBERSWALDE, importance=0), hit(BERLIN, importance=0)],
            "town:München": [hit(MUNICH, importance=0.8)],
            "bounded:Musterstr. 36": [hit(BERLIN, importance=0)],
        }
    ).geocoder()
    for text, at in (("Eberswalde", EBERSWALDE), ("München", MUNICH), ("Musterstr. 36", BERLIN)):
        found = await geo.near(text, BERLIN)
        assert found is not None and (found.lat, found.lon) == at
    assert await geo.near("Stadtpark", BERLIN) is None
    assert await geo.near("Nowhere") is None


async def test_the_well_known_one_of_several_is_meant() -> None:
    bus_stop = hit((53.03, 13.41), importance=0)
    geo = Nominatim({"bounded:Fabrik": [bus_stop, hit(BERLIN, importance=0.29)]}).geocoder()
    found = await geo.find("Fabrik", None, None, BERLIN)
    assert found is not None and found.lat == BERLIN[0]


async def test_no_answer_is_not_no_match() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(503)))
    with pytest.raises(LookupUnavailableError):
        await Geocoder("https://geo.example", "test", client, pause=0).find("Fabrik", None, "Berlin")


def test_helpers() -> None:
    assert 40 < distance_km(BERLIN, EBERSWALDE) < 46
    assert is_room("Großer Saal") and is_room("Studio 2")
    assert not is_room("Konzerthalle") and not is_room("Fabrik")
