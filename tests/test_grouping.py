"""The rules that say which stored rows are the same event."""

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from litfass.duplicates import Listing, group_events

TZ = ZoneInfo("Europe/Berlin")
START = datetime(2026, 11, 18, 11, tzinfo=TZ)
HALL = "Kunsthalle"
SHORT, LONG = "LICHT", "LICHT. Die neue Sammlung"
END = datetime(2029, 1, 31, tzinfo=TZ)


def nov(day: int, year: int = 2026) -> datetime:
    return datetime(year, 11, day, 10, tzinfo=TZ)


def li(id_: int, title: str, starts_at: datetime | None = START, **kw: Any) -> Listing:
    """An aggregator's row."""
    fields: dict[str, Any] = {"source_id": 1, "aggregator": True, "kind": "event"} | kw
    return Listing(id=id_, title=title, starts_at=starts_at, **fields)


def own(id_: int, title: str, starts_at: datetime | None = START, **kw: Any) -> Listing:
    """An organiser's row."""
    return li(id_, title, starts_at, **{"source_id": 2, "aggregator": False} | kw)


def daily(
    title: str, days: tuple[int, ...] = (18, 20, 21), first_id: int = 10, year: int = 2026, **kw: Any
) -> list[Listing]:
    return [li(first_id + n, title, nov(d, year), **kw) for n, d in enumerate(days)]


def groups(*listings: Listing) -> dict[int, int]:
    return group_events(listings, TZ)


def exhibition(id_: int = 1, title: str = SHORT, **kw: Any) -> Listing:
    return own(id_, title, None, **{"kind": "exhibition", "venue": HALL, "ends_at": END} | kw)


# Rule 1: the same event


def test_same_event_at_a_venue_or_none() -> None:
    rows = (li(1, "Family Hour", venue="kunsthalle "), li(2, "Family Hour"), own(3, "Family Hour", venue=HALL))
    assert groups(*rows) == {1: 3, 2: 3}


def test_two_slots_stay_apart() -> None:
    assert groups(own(1, "Family Hour", venue=HALL), li(2, "Family Hour", START + timedelta(hours=2))) == {}


def test_no_guess_between_two_venues() -> None:
    assert groups(own(1, "Guided Tour", venue="A"), li(2, "Guided Tour", venue="B"), li(3, "Guided Tour")) == {}


def test_soft_hyphen_and_case_do_not_matter() -> None:
    assert groups(own(1, "Weihnachts\u00admarkt"), li(2, "WEIHNACHTSMARKT!")) == {2: 1}


def test_undated_twins() -> None:
    assert groups(own(1, "The Collection", None, venue=HALL), own(2, "The Collection", None, venue=HALL)) == {2: 1}


def test_titles_without_letters_are_not_compared() -> None:
    assert groups(own(1, "???"), li(2, "!!!")) == {}


# Rule 2: an organiser's exhibition and an aggregator's daily listings


def test_exhibition_joins_with_a_subtitle() -> None:
    first, second, third = daily(LONG)
    rows = (
        exhibition(),
        first,
        li(second.id, LONG, second.starts_at, kind="exhibition", venue=HALL),
        third,
    )
    assert groups(*rows) == {10: 1, 11: 1, 12: 1}


def test_two_listed_days_are_not_enough() -> None:
    assert groups(exhibition(), *daily(LONG, (18, 20))) == {}


def test_single_event_named_after_an_exhibition() -> None:
    assert groups(exhibition(title="Jane Doe"), li(10, "Jane Doe: A Conversation", nov(18))) == {}


def test_only_whole_words_count() -> None:
    assert groups(exhibition(title="Lumen"), *daily("Lumenia")) == {}


def test_exhibition_at_another_venue() -> None:
    assert groups(exhibition(), *daily(LONG, venue="Elsewhere")) == {}


def test_no_guess_between_exhibitions_of_two_venues() -> None:
    assert groups(exhibition(1), exhibition(2, venue="Elsewhere"), *daily(LONG)) == {}


def test_listing_outside_the_exhibition() -> None:
    assert groups(exhibition(ends_at=nov(19)), *daily(LONG)) == {10: 1}
    late = own(1, SHORT, datetime(2026, 11, 20, 18, tzinfo=TZ), kind="exhibition", venue=HALL)
    assert groups(late, *daily(LONG)) == {11: 1, 12: 1}  # from its first day on, whatever the hour


def test_two_own_exhibitions_are_not_joined() -> None:
    assert groups(exhibition(1), exhibition(2, LONG)) == {}


def test_an_organisers_exhibition_that_returns_is_new() -> None:
    this, following = exhibition(1, ends_at=nov(30)), exhibition(2, ends_at=nov(30, 2027))
    assert groups(this, following) == {}
    assert groups(this, following, *daily(LONG)) == {10: 1, 11: 1, 12: 1}
    assert groups(this, following, *daily(LONG), *daily(LONG, first_id=20, year=2027)) == {
        10: 1,
        11: 1,
        12: 1,
        20: 2,
        21: 2,
        22: 2,
    }
    undated = li(30, LONG, None)  # either year's
    assert groups(this, following, *daily(LONG), undated) == {10: 1, 11: 1, 12: 1}


def test_a_listing_joins_the_exhibition_with_the_closest_title() -> None:
    assert groups(exhibition(1), exhibition(2, LONG), *daily(LONG)) == {10: 2, 11: 2, 12: 2}
    assert groups(exhibition(1, "Collection One"), exhibition(2, "Collection Two"), *daily("Collection")) == {}


def test_an_exhibition_without_a_venue_does_not_join_two_venues() -> None:
    a, b = daily(LONG, venue="A"), daily(LONG, first_id=20, venue="B")
    assert groups(exhibition(venue=None), *a, *b) == {}
    assert groups(exhibition(venue=None), *a) == {10: 1, 11: 1, 12: 1}


def test_rules_do_not_add_up_to_two_venues() -> None:
    event = own(1, SHORT, nov(18), venue="A")
    joined = groups(event, exhibition(2, venue="B"), *daily(SHORT))
    assert joined == {10: 1, 11: 2, 12: 2}  # the listing of the event's day stays with the event


# Rule 3: an exhibition only the aggregator lists


def test_aggregator_only_exhibition() -> None:
    assert groups(*daily("Dialogue", kind="exhibition")) == {10: 12, 11: 12}


def test_repeated_event_is_no_exhibition() -> None:
    assert groups(*daily("Dialogue")) == {}


def test_aggregator_only_exhibitions_at_two_venues() -> None:
    a = daily("Dialogue", kind="exhibition", venue="A")
    b = daily("Dialogue", first_id=20, kind="exhibition", venue="B")
    assert groups(*a, *b, li(30, "Dialogue", nov(24), kind="exhibition")) == {10: 12, 11: 12, 20: 22, 21: 22}


def test_next_years_exhibition_is_new() -> None:
    this = daily("Winter Garden", kind="exhibition")
    following = daily("Winter Garden", first_id=20, year=2027, kind="exhibition")
    undated = li(30, "Winter Garden", None, kind="exhibition")
    assert groups(*this, undated) == {10: 12, 11: 12, 30: 12}
    # it could be either year's: a dismissal of the first must not travel to the second with it
    assert groups(*this, *following, undated) == {10: 12, 11: 12, 20: 22, 21: 22}


# Which row is shown


def test_an_exhibition_is_not_represented_by_an_event() -> None:
    """An event ends the same day, and would take the running exhibition with it."""
    listings = daily("Dialogue", kind="exhibition")
    assert groups(*listings, li(1, "Dialogue", nov(18), source_id=3, has_tickets=True)) == {1: 12, 10: 12, 11: 12}
    assert groups(*listings, own(1, "Dialogue", nov(18))) == {1: 12, 10: 12, 11: 12}
    assert groups(li(10, "Opening", kind="exhibition"), own(1, "Opening")) == {10: 1}  # one day: it is the event


def test_a_row_without_dates_does_not_hide_dated_ones() -> None:
    assert groups(exhibition(ends_at=None), *daily(LONG, kind="exhibition")) == {1: 12, 10: 12, 11: 12}


def test_which_row_is_shown() -> None:
    rows = [
        li(1, "Gig"),
        li(2, "Gig"),
        li(3, "Gig", has_url=True),
        li(4, "Gig", has_url=True, venue=HALL),
        li(5, "Gig", ends_at=START + timedelta(hours=1)),
        li(6, "Gig", has_tickets=True),
        own(7, "Gig", is_stale=True),
        own(8, "Gig"),
    ]
    shown = []
    while len(rows) > 1:
        [main] = set(groups(*rows).values())
        shown.append(main)
        rows = [r for r in rows if r.id != main]
    assert shown == [8, 7, 6, 5, 4, 3, 1]
    assert groups(li(1, "Gig", is_stale=True, has_tickets=True), li(2, "Gig")) == {1: 2}
