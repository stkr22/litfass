# Admin app: stored events, recrawl from the list, new look

**Why:** the admin app shows how sources are doing, but not what they found. Whether the crawler read a page right and
whether the duplicate rules linked the right rows could only be seen in the database.

## Decisions

**Events page** (`#/events`, `#/events/<id>`; `GET /api/events`, `GET /api/events/{id}`)

- One row per event, as listings show it. An event stored more than once says how many copies it has and expands to
  them. A switch lists every stored row instead.
- Filters: text (title, venue, URL, or an event id), source, kind, state (`upcoming`, `ongoing`, `ended`, `undated`,
  `published`, `stale`), stored more than once, current without a location. As in the MCP listings they apply to the row
  shown, except text and source: a match on any copy finds the event.
- "Without a location" is the same condition as the count on the sources page, so the two numbers agree.
- Newest found first, or by date. 50 per page. The filters are part of the address, so back and a shared link work.
- The event page shows everything stored except the embedding vector itself, and all rows of its group with the one shown.
- Read-only. Tracking (`event_user_state`) stays out: the admin role has no access to it, on purpose.
- Links from crawled pages are only clickable when they are http(s).

**Recrawl on the sources list:** "Check now", with "Re-extract" in a menu behind a confirmation, because it can cost LLM
calls. The button says "Requested" until the crawler took the request. Off for a disabled source and for one whose
configuration is invalid, which the crawler would skip.

**Look:** the Litfaßsäule. A dark cap with the column as logo, paper background, ink text and buttons, poster red only for
the mark and what is selected, so it does not compete with errors. Headlines in Sofia Sans Extra Condensed, text in Sofia
Sans, both bundled: the app loads nothing from other hosts. Tables become cards on a phone. A source's recent runs move
above its settings.

## Approaches

- **Filter and page in SQL (chosen).** One source alone holds almost 5,000 rows.
- Load everything and filter in the browser, as the sources list does: too much for a page that refreshes.
- Reuse the MCP search: it hides copies and ended events and ranks, and this page must show what is really stored.
- Look, not chosen: a neutral one that keeps the blue. Safer, but it says nothing about litfass.

## Out of scope

Editing, deleting or regrouping events; showing why two rows were linked.
