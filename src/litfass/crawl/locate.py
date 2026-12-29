"""Look up where venues are, after the crawl: a slow service must not eat into a source's time limit."""

import logging
import time
from collections import deque
from typing import Any

from psycopg import AsyncConnection

from litfass.geocode import Geocoder, Location, LookupUnavailableError

log = logging.getLogger(__name__)

BUDGET_SEC = 300
"""At a request per second, a first run over many venues spreads over several crawler ticks."""

ATTEMPTS = 2
MAX_FAILURES = 4
"""Failed requests in a row after which the service counts as down. A single timeout is normal on the public one."""

# Next: venues never looked up, then those without a match (or with only a town) a month ago. The city of a source
# that lists the venue is not the venue's, but says around where to look.
_NEXT = """
    SELECT v.id, v.name, v.address, v.city,
           (SELECT s.city FROM events e JOIN sources s ON s.id = e.source_id
             WHERE e.venue_id = v.id AND s.city IS NOT NULL ORDER BY e.id DESC LIMIT 1) AS region
    FROM venues v
    WHERE v.precision IS DISTINCT FROM 'exact' AND (v.lookup_at IS NULL OR v.lookup_at < now() - interval '30 days')
      AND EXISTS (SELECT 1 FROM events e WHERE e.venue_id = v.id)
    ORDER BY v.lookup_at NULLS FIRST, v.id DESC
"""


async def _look_up(geocoder: Geocoder, venue: dict[str, Any]) -> Location | None:
    region = await geocoder.town(venue["region"]) if venue["region"] else None
    around = (region.lat, region.lon) if region else None
    return await geocoder.find(venue["name"], venue["address"], venue["city"], around)


async def locate_venues(conn: AsyncConnection[Any], geocoder: Geocoder, budget_sec: float = BUDGET_SEC) -> int:
    """Look up the venues that need it, until the time is used up. Returns how many now have a position.

    A venue whose lookup fails twice is left for the next run; ``MAX_FAILURES`` in a row end this one.
    """
    started = time.monotonic()
    rows = await (await conn.execute(_NEXT)).fetchall()
    located = asked = failures = 0
    queue = deque((r, 1) for r in rows)
    while queue and time.monotonic() - started <= budget_sec:
        r, attempt = queue.popleft()
        try:
            found = await _look_up(geocoder, r)
        except LookupUnavailableError as exc:
            failures += 1
            if failures >= MAX_FAILURES:
                log.warning("venue lookup unavailable, trying again on the next run: %s", exc)
                break
            log.info("lookup of venue %d failed (attempt %d): %s", r["id"], attempt, exc)
            if attempt < ATTEMPTS:
                queue.appendleft((r, attempt + 1))
            continue
        failures = 0
        asked += 1
        located += found is not None
        await conn.execute(
            "UPDATE venues SET lat = %s, lon = %s, precision = %s, town = %s, lookup_at = now() WHERE id = %s",
            (found.lat, found.lon, found.precision, found.town, r["id"])
            if found
            else (None, None, None, None, r["id"]),
        )
    if rows:
        log.info("looked up %d of %d venues, %d located", asked, len(rows), located)
    return located
