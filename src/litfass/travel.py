"""Travel times from the travel-time MCP server. Without an answer from it they are unknown, never guessed."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel

from litfass.geocode import Point

log = logging.getLogger(__name__)

Mode = Literal["transit", "walk", "bike", "car"]
BATCH = 500
TOP_SPEED_KMH: dict[str, float] = {"walk": 8, "bike": 40, "car": 150, "transit": 200}
"""Faster than anyone averages in a straight line: what is farther is out of reach without asking."""


class _Time(BaseModel):
    id: int
    minutes: int
    basis: str
    borderline: bool = False


class _Answer(BaseModel):
    """What is in neither list is out of reach."""

    results: list[_Time]
    unknown: list[int] = []
    attribution: str = ""


@dataclass
class TravelAnswer:
    """Minutes by venue id. A venue in neither field is out of reach within the limit."""

    minutes: dict[int, int] = field(default_factory=dict)
    borderline: set[int] = field(default_factory=set)
    unknown: set[int] = field(default_factory=set)
    attribution: str = ""


type Call = Callable[[str, dict[str, Any]], Awaitable[Any]]


class TravelClient:
    """Asks the travel-time server."""

    def __init__(self, url: str, token: str = "", timeout_sec: float = 20.0, call: Call | None = None) -> None:
        """``call`` replaces the connection in tests."""
        self.url = url
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._timeout = timeout_sec
        self._call = call or self._call_tool

    async def times(
        self, origin: Point, mode: str, max_minutes: int, places: Mapping[int, Point], departure: datetime
    ) -> TravelAnswer | None:
        """Return which places are within the limit; ``None`` if the server gave no answer."""
        out = TravelAnswer()
        ids = list(places)
        try:
            async with asyncio.timeout(self._timeout):
                for start in range(0, len(ids), BATCH):
                    destinations = [
                        {"id": str(i), "lat": places[i][0], "lon": places[i][1]} for i in ids[start : start + BATCH]
                    ]
                    arguments = {
                        "origin": {"lat": origin[0], "lon": origin[1]},
                        "mode": mode,
                        "max_minutes": max_minutes,
                        "destinations": destinations,
                        "departure": departure.isoformat(),
                    }
                    answer = _Answer.model_validate(await self._call("travel_times", arguments))
                    for t in answer.results:
                        if t.basis == "straight_line":  # the server's own guess from the distance
                            out.unknown.add(t.id)
                            continue
                        out.minutes[t.id] = t.minutes
                        if t.borderline:
                            out.borderline.add(t.id)
                    out.unknown |= set(answer.unknown)
                    out.attribution = answer.attribution or out.attribution
        except Exception as exc:
            log.warning("travel-time server failed: %r", exc)
            return None
        return None if ids and out.unknown >= set(ids) else out

    async def _call_tool(self, tool: str, arguments: dict[str, Any]) -> Any:
        async with (
            httpx2.AsyncClient(headers=self._headers, timeout=self._timeout) as http,
            Client(streamable_http_client(self.url, http_client=http)) as client,
        ):
            result = await client.call_tool(tool, arguments)
        if result.is_error:
            raise RuntimeError(f"{tool} failed: {result.content}")
        return result.structured_content
