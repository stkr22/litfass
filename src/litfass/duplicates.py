"""Which stored rows are the same event: the rules behind ``events.main_id``."""

import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from litfass.crawl.normalize import norm_text  # standard library only, so the server image can import it

MIN_LISTED_DAYS = 3
"""An aggregator lists a running exhibition again each day; a talk named after one is listed once."""
MAX_GAP_DAYS = 180
"""Listings farther apart are next year's exhibition, not the same one."""


@dataclass(frozen=True)
class Listing:
    """What the rules look at in one stored event."""

    id: int
    source_id: int
    aggregator: bool
    title: str
    kind: str
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    venue: str | None = None
    has_tickets: bool = False
    has_url: bool = False
    is_stale: bool = False


@dataclass(frozen=True)
class _Row:
    """A listing with its texts normalised and its start as a local day."""

    listing: Listing
    title: str
    venue: str
    day: date | None


class _Groups:
    """Union-find over event ids."""

    def __init__(self) -> None:
        self._parent: dict[int, int] = {}

    def find(self, id_: int) -> int:
        while (parent := self._parent.get(id_, id_)) != id_:
            id_ = parent
        return id_

    def join(self, rows: list[_Row]) -> None:
        for row in rows[1:]:
            a, b = sorted((self.find(rows[0].listing.id), self.find(row.listing.id)))
            if a != b:
                self._parent[b] = a


def _norm(text: str | None) -> str:
    # Soft hyphens and the like split a word for ``norm_text``, which stored keys depend on.
    return norm_text("".join(c for c in text or "" if unicodedata.category(c) != "Cf"))


def _by_venue(rows: list[_Row]) -> list[list[_Row]]:
    """Split by venue name. Rows without one go with the only venue there is; between several there is no telling."""
    named: dict[str, list[_Row]] = defaultdict(list)
    for row in rows:
        named[row.venue].append(row)
    unnamed = named.pop("", [])
    if not named:
        return [unnamed]
    if len(named) == 1:
        return [next(iter(named.values())) + unnamed]
    return list(named.values())


def _same_or_longer(a: str, b: str) -> bool:
    """Tell whether one title is the other, or begins with it at a word boundary ("X" and "X. Subtitle")."""
    return a == b or a.startswith(f"{b} ") or b.startswith(f"{a} ")


def _during(row: _Row, exhibition: _Row) -> bool:
    if row.day is None or row.listing.starts_at is None:
        return True
    end = exhibition.listing.ends_at
    return (exhibition.day is None or row.day >= exhibition.day) and (end is None or row.listing.starts_at <= end)


def _runs(rows: list[_Row]) -> list[list[_Row]]:
    """Cut the listings where nothing was listed for ``MAX_GAP_DAYS``. Undated ones go to the newest run."""
    runs: list[list[_Row]] = [[]]
    last: date | None = None
    for day, row in sorted(((r.day, r) for r in rows if r.day is not None), key=lambda x: x[0]):
        if last is not None and (day - last).days > MAX_GAP_DAYS:
            runs.append([])
        runs[-1].append(row)
        last = day
    runs[-1] += [r for r in rows if r.day is None]
    return runs


def _listed_days(rows: Iterable[_Row]) -> int:
    return len({r.day for r in rows if r.day is not None})


def _join_exhibitions(rows: list[_Row], groups: _Groups) -> set[int]:
    """Join aggregators' listings to the exhibitions of organisers; returns the ids of the listings joined."""
    exhibitions = [r for r in rows if r.listing.kind == "exhibition" and not r.listing.aggregator]
    listed: dict[tuple[int, str], list[_Row]] = defaultdict(list)
    for row in rows:
        if row.listing.aggregator:
            listed[row.listing.source_id, row.title].append(row)
    joined: set[int] = set()
    for (_, title), listings in listed.items():
        named = [e for e in exhibitions if _same_or_longer(title, e.title)]
        if not named or _listed_days(listings) < MIN_LISTED_DAYS:
            continue
        for row in listings:
            fits = [e for e in named if _during(row, e) and (not row.venue or e.venue in {"", row.venue})]
            if fits and len({e.venue for e in fits if e.venue}) <= 1:
                groups.join([row, *fits])
                joined.add(row.listing.id)
    return joined


def _join_aggregator_exhibitions(rows: list[_Row], groups: _Groups) -> None:
    """Join an aggregator's daily listings of one exhibition with each other."""
    listed: dict[tuple[int, str], list[_Row]] = defaultdict(list)
    for row in rows:
        if row.listing.aggregator and row.listing.kind == "exhibition":
            listed[row.listing.source_id, row.title].append(row)
    for listings in listed.values():
        for at_venue in _by_venue(listings):
            for run in _runs(at_venue):
                if _listed_days(run) >= MIN_LISTED_DAYS:
                    groups.join(run)


def _shown(group: list[Listing]) -> Listing:
    """Pick the row that stands for the others."""
    newest_first = all(x.aggregator and x.kind == "exhibition" for x in group)

    def rank(x: Listing) -> tuple[bool | float, ...]:
        age = -x.starts_at.timestamp() if newest_first and x.starts_at else 0.0
        return (
            x.aggregator,
            newest_first and x.starts_at is None,
            age,
            x.is_stale,
            not x.has_tickets,
            x.ends_at is None,
            not _norm(x.venue),
            not x.has_url,
            x.id,
        )

    return min(group, key=rank)


def group_events(listings: Iterable[Listing], tz: ZoneInfo) -> dict[int, int]:
    """Map the id of each copy to the id of the row shown for it; ids that are not in it stand on their own."""
    rows = [
        _Row(x, title, _norm(x.venue), x.starts_at.astimezone(tz).date() if x.starts_at else None)
        for x in listings
        if (title := _norm(x.title))
    ]
    groups = _Groups()
    same_start: dict[tuple[str, datetime | None], list[_Row]] = defaultdict(list)
    for row in rows:
        same_start[row.title, row.listing.starts_at].append(row)
    for same in same_start.values():
        for at_venue in _by_venue(same):
            groups.join(at_venue)
    joined = _join_exhibitions(rows, groups)
    _join_aggregator_exhibitions([r for r in rows if r.listing.id not in joined], groups)

    members: dict[int, list[Listing]] = defaultdict(list)
    for row in rows:
        members[groups.find(row.listing.id)].append(row.listing)
    copies: dict[int, int] = {}
    for group in members.values():
        main = _shown(group).id
        copies |= {x.id: main for x in group if x.id != main}
    return copies


async def regroup(conn: AsyncConnection[Any], tz: ZoneInfo) -> int:
    """Apply the rules to all events and store the result in ``events.main_id``. Returns how many rows changed."""
    async with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            """
            SELECT l.id, l.source_id, s.type = 'aggregator' AS aggregator, l.title, l.kind, l.starts_at, l.ends_at,
                   v.name AS venue, l.tickets_url IS NOT NULL AS has_tickets, l.url IS NOT NULL AS has_url,
                   l.is_stale, l.main_id
            FROM event_lifecycle l
            JOIN sources s ON s.id = l.source_id
            LEFT JOIN venues v ON v.id = l.venue_id
            """
        )
        stored = {}
        listings = []
        for row in await cur.fetchall():
            stored[row["id"]] = row.pop("main_id")
            listings.append(Listing(**row))
        copies = group_events(listings, tz)
        changed = [i for i, main in stored.items() if copies.get(i) != main]
        if changed:
            await cur.execute(
                "UPDATE events e SET main_id = n.main_id "
                "FROM unnest(%s::bigint[], %s::bigint[]) AS n (id, main_id) WHERE e.id = n.id",
                (changed, [copies.get(i) for i in changed]),
            )
    return len(changed)
