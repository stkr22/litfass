"""Where a venue is, from Nominatim. Shared by the crawler (venues) and the server (``near``)."""

import asyncio
import logging
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

log = logging.getLogger(__name__)

Point = tuple[float, float]
Precision = Literal["exact", "town"]

MAX_KM_FROM_TOWN = 40
"""A match farther from the centre of the stated town is another place of that name. Berlin reaches 30 km."""
AMBIGUOUS_KM = 5
CLEARLY_KNOWN = 0.2
"""``importance`` from which a match is a known place, and the lead that settles which of several is meant: a venue
(0.29) rather than a bus stop of the same name (0.0), but neither of two parks (0.35 and 0.19)."""
REGION_DEGREES = 1.0
"""Half the height of the box around a source's city, about 110 km."""
_TOWN_KEYS = ("city", "town", "village", "municipality")
_NO_PLACE = re.compile(
    r"online|digital|virtuell|zoom|(live)?stream|tba|tbd|n\.? ?n\.?|diverse( orte)?|verschiedene orte", re.IGNORECASE
)
_ROOM = re.compile(
    r"((gro(ß|ss)er?|kleiner?|haupt|neuer?|alter?|main|great|small)?[\s-]*"
    r"(saal|bühne|foyer|studio|halle|hall|stage|raum|room|garten|hof|café|bar|club|lounge)\s*\w{0,2})",
    re.IGNORECASE,
)


class LookupUnavailableError(Exception):
    """The service did not answer: nothing is known about the place, not even that it does not exist."""


@dataclass(frozen=True)
class Location:
    """A position and how much it says."""

    lat: float
    lon: float
    precision: Precision
    town: str | None = None
    importance: float = field(default=0.0, compare=False)
    """How well known Nominatim takes it to be, 0 to 1."""


def distance_km(a: Point, b: Point) -> float:
    """Great-circle distance."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def is_room(name: str) -> bool:
    """Tell whether ``name`` only says which room ("Großer Saal"): it is in many buildings."""
    return _ROOM.fullmatch(name.strip()) is not None


def _box(center: Point) -> str:
    lat, lon = center
    wide = REGION_DEGREES / max(math.cos(math.radians(lat)), 0.2)
    return f"{lon - wide:.3f},{lat + REGION_DEGREES:.3f},{lon + wide:.3f},{lat - REGION_DEGREES:.3f}"


class Geocoder:
    """One request per second at most, as the Nominatim usage policy demands. Towns are remembered."""

    def __init__(self, url: str, user_agent: str, client: httpx.AsyncClient | None = None, pause: float = 1.0) -> None:
        """``client`` and ``pause`` are injectable for tests."""
        self.url = url
        self._client = client or httpx.AsyncClient(timeout=15.0, headers={"User-Agent": user_agent})
        self._pause = pause
        self._lock = asyncio.Lock()
        self._last = -math.inf
        self._towns: dict[tuple[str, Point | None], Location | None] = {}

    async def aclose(self) -> None:
        """Close the client."""
        await self._client.aclose()

    async def town(self, name: str, region: Point | None = None) -> Location | None:
        """Return the centre of a town; of several with the name, the one in the region."""
        key = (name.casefold(), region)
        if key not in self._towns:
            hits = await self._search(name, region, featureType="settlement") if region else []
            hits = hits or await self._search(name, featureType="settlement")
            self._towns[key] = Location(hits[0].lat, hits[0].lon, "town", hits[0].town or name) if hits else None
        return self._towns[key]

    async def find(
        self, name: str | None, address: str | None, city: str | None, region: Point | None = None
    ) -> Location | None:
        """Return the best answer to "where is this", or ``None``. ``region`` is around where the source is."""
        if name and _NO_PLACE.fullmatch(name.strip()):
            return None
        town = await self.town(city, region) if city else None
        if town:
            for query in _queries(name, address):
                for hit in await self._search(f"{query}, {city}"):
                    if distance_km((hit.lat, hit.lon), (town.lat, town.lon)) <= MAX_KM_FROM_TOWN:
                        return hit
            return town
        if region is None:
            return None
        for query in filter(None, (address, None if name and is_room(name) else name)):
            hits = await self._search(query, region)
            # "Stadtpark" or "Hauptstraße 5" is in many towns: no answer is better than any of them.
            if found := _clear(hits):
                return found
        return None

    async def near(self, text: str, region: Point | None = None) -> Location | None:
        """Return the place a person means by ``text``: a known one in the region, a known town, or any match."""
        around = []
        if region:
            if known := _known(await self._search(text, region, featureType="settlement")):
                return _clear(known)
            around = await self._search(text, region)
            if known := _known(around):
                return _clear(known)
        if known := _known(await self._search(text, featureType="settlement")):
            return _clear(known)
        return _clear(around or await self._search(text))

    async def _search(self, query: str, region: Point | None = None, **params: str) -> list[Location]:
        params |= {"q": query, "format": "jsonv2", "limit": "3", "addressdetails": "1"}
        if region:
            params |= {"viewbox": _box(region), "bounded": "1"}
        async with self._lock:
            if (wait := self._pause - (time.monotonic() - self._last)) > 0:
                await asyncio.sleep(wait)
            try:
                resp = await self._client.get(self.url, params=params)
                resp.raise_for_status()
                hits: list[dict[str, Any]] = resp.json()
                return [
                    Location(
                        float(h["lat"]),
                        float(h["lon"]),
                        "exact",
                        _town_of(h.get("address") or {}),
                        float(h.get("importance") or 0),
                    )
                    for h in hits
                ]
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                raise LookupUnavailableError(f"{type(exc).__name__}: {exc}") from exc
            finally:
                self._last = time.monotonic()


def _known(hits: list[Location]) -> list[Location]:
    return [h for h in hits if h.importance >= CLEARLY_KNOWN]


def _clear(hits: list[Location]) -> Location | None:
    """Return the best match unless another one, elsewhere, could be meant just as well."""
    if not hits:
        return None
    best = max(hits, key=lambda h: h.importance)
    rivals = (h for h in hits if best.importance - h.importance < CLEARLY_KNOWN)
    same = all(distance_km((best.lat, best.lon), (h.lat, h.lon)) <= AMBIGUOUS_KM for h in rivals)
    return best if same else None


def _town_of(address: dict[str, str]) -> str | None:
    return next((address[k] for k in _TOWN_KEYS if k in address), None)


def _queries(name: str | None, address: str | None) -> list[str]:
    """Address, then name, then the name without its last words: "Kulturhaus K6" is a hall of "Kulturhaus"."""
    out = [address] if address else []
    if name and not is_room(name):
        words = name.split()
        out += [" ".join(words[:n]) for n in range(len(words), max(0, len(words) - 3), -1)]
    # A short remainder ("Das", "Club") would match anything.
    return list(dict.fromkeys(q for i, q in enumerate(out) if i <= bool(address) or len(q) > 5))  # noqa: PLR2004
