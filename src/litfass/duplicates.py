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
GROUPING_LOCK_ID = 0x6772_6F75_7073  # "groups"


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
    """Union-find over the rows. No group ever holds two venues, or two exhibitions of organisers' own sources."""

    def __init__(self, rows: Iterable[_Row]) -> None:
        self._parent: dict[int, int] = {}
        self._venues = {r.listing.id: {r.venue} - {""} for r in rows}
        self._exhibitions: dict[int, set[int]] = {}

    def find(self, row: _Row) -> int:
        id_ = row.listing.id
        while (parent := self._parent.get(id_, id_)) != id_:
            id_ = parent
        return id_

    def keep_apart(self, exhibitions: Iterable[_Row]) -> None:
        """Never join the groups these are in now with each other."""
        for row in exhibitions:
            root = self.find(row)
            self._exhibitions[root] = {root}

    def join(self, first: _Row, row: _Row) -> bool:
        """Join two groups, unless the result would break the promise above. Tells whether they are one now."""
        a, b = sorted((self.find(first), self.find(row)))
        if a == b:
            return True
        venues = self._venues[a] | self._venues[b]
        exhibitions = self._exhibitions.get(a, set()) | self._exhibitions.get(b, set())
        if len(venues) > 1 or len(exhibitions) > 1:
            return False
        self._parent[b] = a
        self._venues[a], self._exhibitions[a] = venues, exhibitions
        return True

    def join_all(self, rows: list[_Row]) -> None:
        for row in rows[1:]:
            self.join(rows[0], row)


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
    """Cut the listings where nothing was listed for ``MAX_GAP_DAYS``. Undated ones belong to a run if there is one."""
    runs: list[list[_Row]] = [[]]
    last: date | None = None
    for day, row in sorted(((r.day, r) for r in rows if r.day is not None), key=lambda x: x[0]):
        if last is not None and (day - last).days > MAX_GAP_DAYS:
            runs.append([])
        runs[-1].append(row)
        last = day
    if len(runs) == 1:
        runs[0] += [r for r in rows if r.day is None]
    return runs


def _listed_days(rows: Iterable[_Row]) -> int:
    return len({r.day for r in rows if r.day is not None})


def _join_same_events(rows: list[_Row], groups: _Groups) -> None:
    """Join rows with the same title, start and venue. Without a start, two different ends are two events."""
    same_start: dict[tuple[str, datetime | None], list[_Row]] = defaultdict(list)
    for row in rows:
        same_start[row.title, row.listing.starts_at].append(row)
    for (_, start), same in same_start.items():
        for at_venue in _by_venue(same):
            by_end: dict[datetime | None, list[_Row]] = defaultdict(list)
            for row in at_venue:
                by_end[row.listing.ends_at if start is None else None].append(row)
            if len(by_end.keys() - {None}) > 1:
                for ending in by_end.values():
                    groups.join_all(ending)
            else:
                groups.join_all(at_venue)


def _exhibition_of(row: _Row, named: list[_Row], groups: _Groups) -> _Row | None:
    """Pick the organiser's exhibition an aggregator's listing is about; ``None`` if none fits or several do."""
    fits = [e for e in named if _during(row, e) and (not row.venue or e.venue in {"", row.venue})]
    if not fits or len({e.venue for e in fits if e.venue}) > 1:
        return None
    if begins := [e for e in fits if f"{row.title} ".startswith(f"{e.title} ")]:
        closest = max(len(e.title) for e in begins)
        fits = [e for e in begins if len(e.title) == closest]
    elif len({e.title for e in fits}) > 1:
        return None
    if len({groups.find(e) for e in fits}) > 1 and row.day is None:
        return None
    # An exhibition that returns has several rows: the latest to have started, else the first to end.
    return min(
        fits,
        key=lambda e: (
            -e.day.toordinal() if e.day else 0,
            e.listing.ends_at.timestamp() if e.listing.ends_at else float("inf"),
            e.listing.id,
        ),
    )


def _join_exhibitions(rows: list[_Row], groups: _Groups) -> set[int]:
    """Join aggregators' listings to the exhibitions of organisers; returns the ids of the listings joined."""
    exhibitions = [r for r in rows if r.listing.kind == "exhibition" and not r.listing.aggregator]
    groups.keep_apart(exhibitions)
    listed: dict[tuple[int, str], list[_Row]] = defaultdict(list)
    for row in rows:
        if row.listing.aggregator:
            listed[row.listing.source_id, row.title].append(row)
    found: dict[int, list[tuple[_Row, _Row]]] = defaultdict(list)
    for (_, title), listings in listed.items():
        named = [e for e in exhibitions if _same_or_longer(title, e.title)]
        if named and _listed_days(listings) >= MIN_LISTED_DAYS:
            for row in listings:
                if exhibition := _exhibition_of(row, named, groups):
                    found[groups.find(exhibition)].append((exhibition, row))
    joined: set[int] = set()
    for pairs in found.values():
        if len({row.venue or e.venue for e, row in pairs} - {""}) <= 1:  # else its venue is anyone's guess
            joined |= {row.listing.id for e, row in pairs if groups.join(e, row)}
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
                    groups.join_all(run)


def _shown(group: list[_Row]) -> Listing:
    """Pick the row that stands for the others."""
    # An event is over the same day. It must not stand for an exhibition that goes on.
    exhibitions = [r for r in group if r.listing.kind == "exhibition"]
    if any(not r.listing.aggregator for r in exhibitions) or _listed_days(exhibitions) >= MIN_LISTED_DAYS:
        group = exhibitions
    # The organiser's row, unless it has no date and would keep the exhibition out of every dated listing.
    group = [r for r in group if r.listing.starts_at or r.listing.ends_at] or group
    newest_first = all(r.listing.aggregator and r.listing.kind == "exhibition" for r in group)

    def rank(row: _Row) -> tuple[bool | float, ...]:
        x = row.listing
        return (
            x.aggregator,
            -x.starts_at.timestamp() if newest_first and x.starts_at else 0.0,
            x.is_stale,
            not x.has_tickets,
            x.ends_at is None,
            not row.venue,
            not x.has_url,
            x.id,
        )

    return min(group, key=rank).listing


def group_events(listings: Iterable[Listing], tz: ZoneInfo) -> dict[int, int]:
    """Map the id of each copy to the id of the row shown for it; ids that are not in it stand on their own."""
    rows = [
        _Row(x, title, _norm(x.venue), x.starts_at.astimezone(tz).date() if x.starts_at else None)
        for x in sorted(listings, key=lambda x: x.id)
        if (title := _norm(x.title))
    ]
    groups = _Groups(rows)
    _join_same_events(rows, groups)
    joined = _join_exhibitions(rows, groups)
    _join_aggregator_exhibitions([r for r in rows if r.listing.id not in joined], groups)

    members: dict[int, list[_Row]] = defaultdict(list)
    for row in rows:
        members[groups.find(row)].append(row)
    copies: dict[int, int] = {}
    for group in members.values():
        main = _shown(group).id
        copies |= {r.listing.id: main for r in group if r.listing.id != main}
    return copies


async def regroup(conn: AsyncConnection[Any], tz: ZoneInfo) -> int:
    """Apply the rules to all events and store the result in ``events.main_id``. Returns how many rows changed."""
    async with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        # One at a time: two that read different states could make two rows copies of each other, and both vanish.
        await cur.execute("SELECT pg_advisory_xact_lock(%s)", (GROUPING_LOCK_ID,))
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
