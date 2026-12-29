"""Ask the LLM for a CSS schema once, and keep it only if it reproduces what the LLM itself extracted."""

import logging
from collections.abc import Sequence
from datetime import datetime
from zoneinfo import ZoneInfo

from rapidfuzz import fuzz
from selectolax.lexbor import LexborHTMLParser

from litfass.crawl.config import ResolvedSource
from litfass.crawl.extractors import Context
from litfass.crawl.extractors.selectors import SelectorSchema, extract_selectors
from litfass.crawl.llm import BadOutputError, ChatClient, NoProviderError, ask_model
from litfass.crawl.models import Page, RawItem
from litfass.crawl.normalize import norm_text

log = logging.getLogger(__name__)

MIN_ITEMS = 3
HTML_LIMIT = 40_000
MIN_REPRODUCED = 0.8
KEEP_ATTRS = {"class", "id", "href", "datetime", "itemprop", "role"}

SYSTEM = (
    "You write CSS selectors that extract listings from one kind of web page. Answer with one JSON object "
    '{"base_selector": "...", "fields": {"title": "...", "url": "...", '
    '"date_text": "...", "venue": "...", "address": "...", "city": "..."}}. '
    "base_selector matches ONE element per listing (a card or row). Each field selector is relative to that "
    "element; append ::attr(href) to read an attribute (use it for url). title and date_text read element text. "
    "Use plain CSS3 selectors (tag, class, descendant, child, :nth-child). Prefer stable class names over positions. "
    "venue is the name of the place, address its street, city its town. Omit every field the listings do not show."
)


def trim_html(html: str, limit: int = HTML_LIMIT) -> str:
    """Strip everything that is not structure: scripts, styles, head, svg and most attributes."""
    tree = LexborHTMLParser(html)
    for sel in ("script", "style", "noscript", "svg", "iframe", "head", "link", "meta", "img", "picture", "form"):
        for node in reversed(tree.css(sel)):  # inner matches first: removing a parent frees its children
            node.decompose()
    for node in tree.css("*"):
        for name in [a for a in node.attributes if a not in KEEP_ATTRS]:
            del node.attrs[name]
    body = tree.body.html if tree.body else tree.html
    return " ".join((body or "").split())[:limit]


def _reproduces(found: RawItem, reference: RawItem, tz: ZoneInfo) -> bool:
    """Compare title, and day if the LLM read one: a replay without dates would erase the stored ones."""
    if fuzz.ratio(norm_text(reference.title), norm_text(found.title)) < 90:  # noqa: PLR2004
        return False
    if reference.starts_at is None:
        return True
    return found.starts_at is not None and (
        found.starts_at.astimezone(tz).date() == reference.starts_at.astimezone(tz).date()
    )


async def generate_selectors(
    chain: Sequence[ChatClient],
    source: ResolvedSource,
    pages: list[Page],
    reference: list[RawItem],
    tz: ZoneInfo,
    now: datetime,
) -> tuple[SelectorSchema | None, str | None]:
    """Return ``(schema, provider)``; ``schema`` is ``None`` unless it reproduces >= 80% of ``reference``."""
    html_pages = [p for p in pages if p.is_html]
    if len(reference) < MIN_ITEMS or not html_pages:
        return None, None
    examples = "\n".join(f"- {i.title}" for i in reference[:6])
    user = (
        f"Source: {source.name}. These listings are on the page:\n{examples}\n\n"
        f"Write the selectors that find all listings like these.\n\nHTML:\n{trim_html(html_pages[0].text)}"
    )
    try:
        schema, provider = await ask_model(chain, SYSTEM, user, SelectorSchema)
    except (NoProviderError, BadOutputError) as exc:
        log.info("%s: no selector schema (%s)", source.name, exc)
        return None, None
    try:
        replay = extract_selectors(pages, schema, Context(source, tz, now))
    except Exception as exc:  # selectolax raises on selectors it cannot parse
        log.info("%s: generated selectors do not run: %s", source.name, exc)
        return None, provider
    found = replay.items if replay else []
    hits = sum(any(_reproduces(f, r, tz) for f in found) for r in reference)
    ratio = hits / len(reference)
    if ratio < MIN_REPRODUCED:
        log.info("%s: generated selectors reproduce only %.0f%% of the LLM items; discarded", source.name, ratio * 100)
        return None, provider
    venues = {norm_text(r.venue.name) for r in reference if r.venue}
    if len(venues) > 1 and sum(f.venue is not None for f in found) < len(found) / 2:
        log.info("%s: generated selectors miss the venues of a listing of several; discarded", source.name)
        return None, provider
    return schema, provider
