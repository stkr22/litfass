from litfass.crawl.clean import ITEM_MARK, apply_ignore_patterns, content_hash, html_to_markdown
from litfass.crawl.llm import chunk_text

CARDS = "".join(
    f'<article><h3><a href="/e/{i}">Ausstellung Nummer {i}</a></h3>'
    f"<p>Vom {i}. Dezember bis 31. Januar im Haupthaus.</p></article>"
    for i in range(1, 9)
)


def test_overlay_dialog_is_dropped_but_content_stays() -> None:
    html = (
        '<html><body class="cookie-consent-active"><div id="cookie-banner"><h2>Datenschutz-Einstellungen</h2>'
        "<p>Wir verwenden Cookies und andere Technologien für Analysen.</p></div>"
        f"<main><h1>Programm</h1>{CARDS}</main></body></html>"
    )
    text = html_to_markdown(html)
    assert "Datenschutz" not in text and "Cookies" not in text
    assert "Ausstellung Nummer 8" in text


def test_card_listings_survive_when_extraction_would_keep_only_an_intro() -> None:
    html = (
        f"<html><body><main><p>{'Willkommen in unserem Haus. ' * 6}</p><section>{CARDS}</section></main></body></html>"
    )
    text = html_to_markdown(html)
    assert all(f"Ausstellung Nummer {i}" in text for i in range(1, 9))


def test_ignore_patterns_make_the_hash_stable() -> None:
    a = apply_ignore_patterns("Programm\nBesucher heute: 1234\nKonzert", [r"^Besucher heute"])
    b = apply_ignore_patterns("Programm\nBesucher heute: 9999\nKonzert", [r"^Besucher heute"])
    assert content_hash(a) == content_hash(b)


def test_nested_overlays_are_removed_once() -> None:
    inner = '<div class="cookie-row"><dialog><div id="consent-text">Accept</div></dialog></div>'
    html = f"<html><body><main><h2>Gig</h2></main><div class='cookie'>{inner * 50}</div></body></html>"
    out = html_to_markdown(html)
    assert "Gig" in out and "Accept" not in out


def test_dates_survive_when_extraction_keeps_the_headings_but_drops_the_times() -> None:
    # As seen on a real site: trafilatura keeps titles and summaries, and drops every date and location.
    summary = "Ein Gespräch über Politik, Forschung und Gesellschaft mit Gästen aus dem ganzen Land. " * 3
    cards = "".join(
        f'<li class="eventlist_item"><a href="/v/{i}/"><div class="eventlist_item_meta">'
        f'<time class="eventlist_item_meta_date" datetime="2027-01-{i}T19:00:00+01:00">'
        f'<span>Do, {i}. Jan <span>2027</span></span> <span class="hours">19:00 Uhr</span></time>'
        f'<ul class="eventlist_item_meta_list"><li class="eventlist_item_meta_list_location">Forum {i}</li></ul></div>'
        f'<div class="eventlist_item_details"><h2>Veranstaltung Nummer {i}</h2><p>{summary}</p></div></a></li>'
        for i in range(11, 21)
    )
    html = f'<html><body><main><h1>Veranstaltungen</h1><ul class="eventlist">{cards}</ul></main></body></html>'
    text = html_to_markdown(html)
    for i in range(11, 21):
        assert f"Veranstaltung Nummer {i}" in text and f"{i}. Jan 2027" in text and f"Forum {i}" in text


def test_a_card_title_inside_a_header_element_survives() -> None:
    # As seen on a real site: <article><a><header><h2>title</h2></header></a></article>; only the site header is chrome.
    cards = "".join(
        f'<article><a href="/t/{i}"><div><span>April</span> <span>{i:02}</span> <span>2027</span></div>'
        f"<header><div>Regionalgruppe Nord</div><h2>Ausstellungsbesuch {i}</h2></header>"
        "<button>→</button></a></article>"
        for i in range(1, 10)
    )
    html = (
        "<html><body><header><p>Mitglied werden</p></header>"
        f"<main><h1>Termine</h1>{cards}<footer>Impressum</footer></main></body></html>"
    )
    text = html_to_markdown(html)
    assert all(f"Ausstellungsbesuch {i}" in text for i in range(1, 10))
    assert "Mitglied werden" not in text and "Impressum" not in text


def rows_html(n: int) -> str:
    """A listing whose rows start with the date, as real sites have them: only the markup says what belongs together."""
    rows = "".join(
        f'<div class="row"><div>{i:02}.03.2027</div><div>SA</div><div>20:00</div>'
        f'<h3><a href="/e/{i}">Konzert Nummer {i}</a></h3><p>präsentiert von einem Radiosender</p></div>'
        for i in range(1, n + 1)
    )
    return f"<html><body><main><h1>Programm</h1>{rows}</main></body></html>"


def test_a_long_listing_is_only_cut_between_its_rows() -> None:
    # Cut between date and title, the model gave every following event the date of the next row.
    chunks = chunk_text(html_to_markdown(rows_html(28)), 600)
    assert len(chunks) > 3 and all(len(c) <= 600 for c in chunks)
    for i in range(1, 29):
        [chunk] = [c for c in chunks if f"Konzert Nummer {i}]" in c]
        assert f"{i:02}.03.2027" in chunk
    assert all(c.startswith(("# Programm", *(f"{i:02}.03." for i in range(1, 29)))) for c in chunks)
    assert not any(ITEM_MARK in c for c in chunks)


def test_images_go_but_a_title_that_is_only_an_image_stays() -> None:
    cards = "".join(
        f'<article><a href="/e/{i}"><img src="/i/{i}.jpg?itok=x" alt="Gemälde von 1927, Foto: Museum"></a>'
        f'<h3><a href="/e/{i}">Ausstellung {i}</a></h3><p>Bis 02.05.2027</p></article>'
        for i in range(1, 6)
    )
    poster = (
        '<article><a href="/e/poster"><img src="/p.jpg" alt="Lange Nacht der Museen"></a><p>17.04.2027</p></article>'
    )
    text = html_to_markdown(f"<html><body><main><h1>Programm</h1>{cards}{poster}</main></body></html>")
    assert "Ausstellung 3" in text and "[Lange Nacht der Museen](/e/poster)" in text
    assert "1927" not in text and ".jpg" not in text and "[](" not in text


def test_rows_inside_month_groups_are_cut_points_too() -> None:
    months = "".join(
        f'<section class="month"><h2>Monat {m}</h2>'
        + "".join(
            f'<div class="row"><div>{d:02}.{m:02}.2027, 20:00 Uhr</div><p>{"Musik im Saal " * 3}</p>'
            f'<h3><a href="/e/{m}-{d}">Konzert {m}-{d}</a></h3></div>'
            for d in range(1, 26)
        )
        + "</section>"
        for m in range(1, 6)
    )
    chunks = chunk_text(html_to_markdown(f"<html><body><main>{months}</main></body></html>"), 1000)
    for m in range(1, 6):
        for d in range(1, 26):
            [chunk] = [c for c in chunks if f"Konzert {m}-{d}]" in c]
            assert f"{d:02}.{m:02}.2027" in chunk
