"""HTML to main-content markdown, and the content hash that gates extraction."""

import hashlib
import re
from collections import defaultdict

import trafilatura
from markdownify import markdownify
from selectolax.lexbor import LexborHTMLParser, LexborNode

_BLANKS = re.compile(r"\n{3,}")
_EMPTY_LINK = re.compile(r"(?<!\\)\[\s*\]\([^)]*\)")
_SPACES = re.compile(r"[ \t\u00a0]+")


def _tidy(text: str) -> str:
    lines = [_SPACES.sub(" ", ln).strip() for ln in text.splitlines()]
    return _BLANKS.sub("\n\n", "\n".join(lines)).strip()


ITEM_MARK = "⁂"
"""On a line of its own before every item of a listing: where a long page may be cut. Never shown to the model."""
MIN_REPEATS = 4
MIN_ITEM_CHARS = 25
MAX_ITEM_CHARS = 1500

OVERLAY_MAX_CHARS = 3000
HEADING_KEEP = 0.8
_OVERLAY = re.compile(
    r"cookie|consent|gdpr|usercentrics|cmp-|datenschutz-einstell|privacy-(banner|notice|settings)", re.I
)


def _drop(nodes: list[LexborNode]) -> None:
    """Remove ``nodes`` (in document order) inner ones first: removing a parent frees its children."""
    for node in reversed(nodes):
        node.decompose()


def _strip_overlays(html: str) -> str:
    """Drop consent dialogs and modals: on a rendered page they can outweigh the content."""
    tree = LexborHTMLParser(html)
    _drop(tree.css("[role=dialog], [role=alertdialog], [aria-modal=true], dialog"))
    overlays = []
    for node in tree.css("[id], [class]"):
        if node.tag in {"html", "body", "main"} or node.parent is None:
            continue
        label = f"{node.attributes.get('id') or ''} {node.attributes.get('class') or ''}"
        # Size cap: a wrapper that merely carries a cookie class (body-level state flags) holds the content.
        if _OVERLAY.search(label) and len(node.text(strip=True)) < OVERLAY_MAX_CHARS:
            overlays.append(node)
    _drop(overlays)
    return tree.html or html


def html_to_markdown(html: str, url: str | None = None) -> str:
    """Convert to main-content markdown: trafilatura first, ``<main>``/``<body>`` via markdownify as fallback."""
    html = _strip_overlays(html)
    extracted = trafilatura.extract(
        html,
        url=url,
        output_format="markdown",
        include_links=True,
        include_tables=True,
        favor_recall=True,
        deduplicate=False,
    )
    fallback = _fallback_markdown(html)
    if ITEM_MARK in fallback:
        return fallback  # a listing: only this conversion knows where its items start
    # Listing pages are mostly cards, which trafilatura drops as boilerplate: it then returns a footer or an
    # intro paragraph. Trust it only when it kept a sizeable share of what the plain body conversion sees.
    if extracted and len(extracted.strip()) > 80 and len(extracted) >= 0.4 * len(fallback):  # noqa: PLR2004
        # ... and the headings and dates must survive: card titles are the items, <time> says when they are.
        wanted = _headings(html)
        if (not wanted or sum(h in extracted for h in wanted) >= HEADING_KEEP * len(wanted)) and _keeps_times(
            html, extracted, fallback
        ):
            return _tidy(extracted)
    return fallback


def _headings(html: str) -> list[str]:
    """Texts of the h1-h4 headings, the part of a listing that must not get lost."""
    return [t for n in LexborHTMLParser(html).css("h1, h2, h3, h4") if 3 <= len(t := n.text(strip=True)) <= 200]  # noqa: PLR2004


def _keeps_times(html: str, extracted: str, fallback: str) -> bool:
    """Tell whether ``extracted`` still has the ``<time>`` texts that ``fallback`` has."""
    have, could = "".join(extracted.split()), "".join(fallback.split())
    times = ["".join(n.text().split()) for n in LexborHTMLParser(html).css("time")]
    wanted = [t for t in times if t and t in could]
    return sum(t in have for t in wanted) >= HEADING_KEEP * len(wanted)


def _is_chrome(node: LexborNode) -> bool:
    """Tell a header or footer of the site from one inside a card, which holds the card's title or date."""
    cards = {"article", "li"} | ({"section"} if node.tag == "header" else set())  # not <main>: it may hold the footer
    parent = node.parent
    while parent is not None:
        if parent.tag in cards:
            return False
        parent = parent.parent
    return True


def _items(root: LexborNode) -> list[LexborNode]:
    """Return the cards or rows of the listings below ``root``: siblings of one tag and class, most with a link."""
    found: list[LexborNode] = []
    groups: dict[tuple[str | None, str], list[LexborNode]] = defaultdict(list)
    for child in root.iter(include_text=False):
        groups[child.tag, child.attributes.get("class") or ""].append(child)
    for (tag, _), nodes in groups.items():
        sizes = [len(n.text(strip=True)) for n in nodes]
        linked = sum(n.tag == "a" or n.css_first("a") is not None for n in nodes)
        repeated = (
            tag not in {"p", "td", "th", "br"}
            and len(nodes) >= MIN_REPEATS
            and sorted(sizes)[len(sizes) // 2] >= MIN_ITEM_CHARS
            and linked >= HEADING_KEEP * len(nodes)
        )
        for node, size in zip(nodes, sizes, strict=True):
            if repeated and size:
                found.append(node)
            if not repeated or size > MAX_ITEM_CHARS:  # a month of a calendar repeats too; the rows are inside
                found.extend(_items(node))
    return found


def _mark_items(root: LexborNode) -> None:
    for node in _items(root):
        if node.tag not in {"li", "tr"}:
            node.insert_before(ITEM_MARK)
        elif node.child is not None:  # text between list items or rows is not valid: put it into the first cell
            cell = node.child if node.tag == "li" else (node.css_first("td, th") or node).child
            if cell is not None:
                cell.insert_before(ITEM_MARK)


def _drop_images(tree: LexborHTMLParser) -> None:
    """Drop images, whose addresses and captions outweigh the listing, but keep the alt text of a title image."""
    named = {a.attributes.get("href") for a in tree.css("a[href]") if a.text(strip=True)}
    for img in tree.css("a[href] img[alt]"):
        link = img.parent
        while link is not None and link.tag != "a":
            link = link.parent
        if link is not None and link.attributes.get("href") not in named and (alt := img.attributes.get("alt")):
            named.add(link.attributes.get("href"))
            img.insert_before(alt)
    _drop(tree.css("img, picture, video, audio"))


def _fallback_markdown(html: str) -> str:
    """Convert ``<main>`` (or ``<body>``) without chrome and images to markdown, with ``ITEM_MARK`` before items."""
    tree = LexborHTMLParser(html)
    _drop([n for n in tree.css("header, footer") if _is_chrome(n)])
    for sel in ("script", "style", "nav", "noscript", "iframe", "svg", "form"):
        _drop(tree.css(sel))
    _drop_images(tree)
    root = tree.css_first("main") or tree.body
    if root is None:
        return ""
    _mark_items(root)
    text = _EMPTY_LINK.sub("", markdownify(root.html or "", heading_style="ATX"))
    return _tidy(text.replace(ITEM_MARK, f"\n\n{ITEM_MARK}\n\n"))


def apply_ignore_patterns(text: str, patterns: list[str]) -> str:
    """Drop every line matching one of the regexes, before hashing (counters, timestamps, tokens)."""
    if not patterns:
        return text
    compiled = [re.compile(p) for p in patterns]
    return "\n".join(ln for ln in text.splitlines() if not any(c.search(ln) for c in compiled))


def content_hash(text: str) -> str:
    """sha256 of the cleaned text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
