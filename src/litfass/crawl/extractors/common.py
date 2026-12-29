"""Helpers shared by the structured tiers."""

import html
import re
from datetime import UTC, datetime
from time import struct_time
from typing import Any

from selectolax.lexbor import LexborHTMLParser

from litfass.crawl.models import Status, VenueRef

_SPACES = re.compile(r"\s+")
_BLOCK_END = re.compile(r"</(p|div|li|h[1-6]|tr)>|<br\s*/?>", re.IGNORECASE)


def plain_text(value: Any) -> str | None:
    """Strip tags and collapse whitespace; ``None`` for empty or non-string input."""
    if not isinstance(value, str) or not value.strip():
        return None
    if "<" in value:
        value = _BLOCK_END.sub(" ", value)
        value = LexborHTMLParser(f"<div>{value}</div>").text(separator="")
    text = _SPACES.sub(" ", html.unescape(value)).strip()
    return text or None


def struct_to_dt(value: struct_time | None) -> datetime | None:
    """Feedparser's UTC ``struct_time`` as an aware datetime."""
    if value is None:
        return None
    return datetime(*value[:6], tzinfo=UTC)


_STATUS_WORDS: dict[str, Status] = {
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "postponed": "postponed",
    "rescheduled": "rescheduled",
    "scheduled": "scheduled",
    "confirmed": "scheduled",
    "tentative": "scheduled",
}


def map_status(value: Any) -> Status | None:
    """schema.org ``eventStatus`` (``https://schema.org/EventCancelled``) or iCal ``STATUS`` to our vocabulary."""
    if not isinstance(value, str):
        return None
    word = value.rsplit("/", 1)[-1].lower().removeprefix("event")
    return _STATUS_WORDS.get(word)


_POSTCODE_TOWN = re.compile(r"\b\d{5}\s+([^\W\d][^,;()|\n]*)")


def venue_from(name: str | None, address: str | None, city: str | None, geo: Any = None) -> VenueRef | None:
    """Build a venue from what is known; one without a name goes by its address or town. ``None`` if nothing is.

    A town that is only part of the address ("Musterstraße 36, 10115 Berlin") is read from there.
    """
    if not city and address and (m := _POSTCODE_TOWN.search(address)):
        city = m[1].strip()
    if not (label := name or address or city):
        return None
    lat, lon = geo if geo and _on_earth(*geo) else (None, None)
    return VenueRef(name=label, address=address, city=city, lat=lat, lon=lon)


def _on_earth(lat: float, lon: float) -> bool:
    return -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0, 0)  # noqa: PLR2004 - 0,0 is an unset field
