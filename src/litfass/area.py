"""Where a question is about: the point distances are measured from, the radius, and travel times within it."""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, time
from typing import Any

from litfass.config import Settings
from litfass.geocode import Geocoder, LookupUnavailableError, Point
from litfass.queries import Filters
from litfass.travel import TOP_SPEED_KMH, TravelClient

_COORDINATES = re.compile(r"\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;]\s*(-?\d{1,3}(?:\.\d+)?)\s*")
MAX_ROWS = 1000
"""Rows considered for travel times, which decide what is left before ``limit`` applies."""
MAX_TRANSIT_MINUTES = 60
EVENING = time(18)

type Fetch = Callable[[Filters, int], Awaitable[dict[str, Any]]]
"""Runs a listing with these filters and this limit."""


@dataclass
class Area:
    """Turns ``near``, ``max_km`` and ``max_minutes`` into filters, and says in the answer what applied."""

    settings: Settings
    geocoder: Geocoder
    travel: TravelClient | None

    async def run(
        self,
        fetch: Fetch,
        filters: Filters,
        limit: int,
        near: str | None,
        max_km: float | None,
        max_minutes: int | None = None,
        mode: str = "transit",
    ) -> dict[str, Any]:
        """Run ``fetch`` with ``limit + 1`` (see ``queries.listing``) inside the area asked for."""
        origin = await self._point(near) if near else self.settings.home
        if origin is None and (max_km or max_minutes):
            raise ValueError("no home is configured: say near which place, as a name with its town or 'lat,lon'")
        # A question that names a town or a venue already says where.
        default = None if filters.city or filters.source else self.settings.default_max_km or None
        radius = default if max_km is None else (max_km or None)
        filters = replace(filters, near=origin, max_km=radius if origin else None, params={})
        note = None
        if max_minutes and origin:
            answer = await self._within(fetch, filters, limit, origin, max_minutes, mode, max_km)
            if isinstance(answer, dict):
                return {"area": self._describe(near, origin, max_km or None), **answer}
            note = answer
        out = await fetch(filters, limit + 1)
        if note:
            out["travel_note"] = note
        return {"area": self._describe(near, origin, filters.max_km), **out} if origin else out

    @staticmethod
    def _describe(near: str | None, origin: Point, max_km: float | None) -> dict[str, Any]:
        """``max_km`` null means that no radius applied."""
        place = {"near": near, "lat": round(origin[0], 4), "lon": round(origin[1], 4)} if near else {"near": "home"}
        return {**place, "max_km": max_km}

    async def _point(self, near: str) -> Point:
        if match := _COORDINATES.fullmatch(near):
            lat, lon = float(match[1]), float(match[2])
            if abs(lat) > 90 or abs(lon) > 180:  # noqa: PLR2004
                raise ValueError(f"near={near!r} is not a latitude,longitude")
            return lat, lon
        try:
            found = await self.geocoder.near(near.strip(), self.settings.home)
        except LookupUnavailableError as exc:
            raise ValueError(f"places cannot be looked up right now: give near={near!r} as 'lat,lon'") from exc
        if found is None:
            raise ValueError(f"near={near!r} is not found or in several places: add the town, or give 'lat,lon'")
        return found.lat, found.lon

    async def _within(
        self,
        fetch: Fetch,
        filters: Filters,
        limit: int,
        origin: Point,
        max_minutes: int,
        mode: str,
        max_km: float | None,
    ) -> dict[str, Any] | str:
        """Return the listing limited by travel time, or why there is none."""
        if mode == "transit" and max_minutes > MAX_TRANSIT_MINUTES:
            raise ValueError(f"max_minutes is at most {MAX_TRANSIT_MINUTES} for transit")
        instead = "only the filters and the radius in `area` applied: give distances, never a travel time"
        if self.travel is None:
            return f"Travel times are not configured; {instead}."
        reach = min(TOP_SPEED_KMH[mode] * max_minutes / 60, max_km or float("inf"))
        out = await fetch(replace(filters, max_km=reach, params={}), MAX_ROWS)
        places = {
            row["_geo"][0]: (row["_geo"][1], row["_geo"][2])
            for row in out["results"]
            if row["_geo"][0] is not None and "distance_km" in row and "location" not in row
        }
        day = (filters.date_from or datetime.now(self.settings.tz)).astimezone(self.settings.tz).date()
        evening = datetime.combine(day, EVENING, tzinfo=self.settings.tz)
        times = await self.travel.times(origin, mode, max_minutes, places, evening)
        if times is None:
            return f"Travel times are not available right now; {instead}."
        known: list[dict[str, Any]] = []
        unknown: list[dict[str, Any]] = []
        beyond = out.pop("farther_away", {}).get("count", 0)
        for row in out["results"]:
            venue = row["_geo"][0]
            if venue in places and venue in times.minutes:
                row["travel_minutes"] = times.minutes[venue]
                if venue in times.borderline:
                    row["travel_time"] = "borderline"
                known.append(row)
            elif venue in places and venue not in times.unknown:
                beyond += 1
            elif "distance_km" in row or "location" in row:
                row["travel_time"] = "unknown"
                unknown.append(row)
            else:  # videos and sales are not at a place
                known.append(row)
        out["results"] = (known + unknown)[: limit + 1]
        out["travel"] = {"mode": mode, "max_minutes": max_minutes, "out_of_reach": beyond}
        if times.attribution:
            out["travel"]["attribution"] = times.attribution
        return out
