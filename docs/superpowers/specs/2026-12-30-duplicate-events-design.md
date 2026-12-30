# Duplicate events across sources

**Why:** the same event comes from the venue's own site and from an aggregator, a site that lists other people's events,
and shows up twice or more. Dismissing one copy leaves the others. Exhibitions are the worst case: an aggregator may list
a running one again for each day.

Until now rows were merged in query results when normalised title, start and `venue_id` were all equal. That misses copies
whose venue is stored as another row (the same name with and without a city) and every exhibition.

## Example

| Source | Title | Start | End |
|---|---|---|---|
| kunsthalle | LICHT | – | 2029-01-31 |
| city-guide | LICHT. Die neue Sammlung | 2026-10-05 | – |
| city-guide | LICHT. Die neue Sammlung | 2026-10-08 | – |

This becomes one result: the museum's row, with the other ids in `also_listed_as`.

## Approaches

- **A group stored after each crawl (chosen).** Sees all rows, so a filter cannot hide the copy that matters.
- **Merge at query time, as before.** No new column, but the rules only see the rows a filter left over, and the
  exhibition rule needs all listings of a title.
- **Nearest neighbours on the embeddings, an LLM for unclear pairs.** Cannot tell two slots of one event on the same day
  apart, and the rules below leave it almost nothing to find.

## Decisions

- **New source type `aggregator`.** Every other type counts as the organiser's own source.
- **Rule 1, same event:** same normalised title and same start, and the same venue *name* or no venue on one side. If the
  rows without a venue could belong to several venues, they stay apart. Applies to all sources. Two rows without a
  start have the same one, unless they end on different days.
- **Rule 2, exhibition:** joins an aggregator's listings to an exhibition of an organiser's own source when
  - one title equals the other or begins with it, at a word boundary,
  - the venue name is the same or missing on one side, and only one venue fits,
  - the listing's start lies within the exhibition's dates, as far as they are known,
  - the aggregator lists that title on at least 3 different days.

  A listing joins one exhibition only: the one with the closest title, and of several years the one it falls into. If it
  could be either, it joins none.
- **Rule 3, exhibition only the aggregator lists:** its own exhibition listings are grouped with each other when title
  and venue name match and there are at least 3 different days. It applies to listings rule 2 left over. A gap of more
  than 180 days starts a new group, so that dismissing this year's show does not hide next year's;
  a listing without a date then stays on its own.
- **Why 3 days:** it keeps out single events named after an exhibition, such as a talk. From the third listed day on, all
  listings are grouped, the first two included. Days are counted by the listings' dates, not by the calendar.
- **Titles** are compared without case, punctuation and invisible characters such as soft hyphens.
- **No group** ever holds two venue names, or two exhibitions of organisers' own sources that rule 1 did not join.
- **The group** is recomputed for all events after a crawl and after an import. No row is deleted or changed otherwise.
- **The row shown** is the organiser's own; then one the source still lists; then the one with a ticket link, an end
  date, a venue, a URL; then the oldest. Under rule 3 it is the newest listing. An event never stands for an
  exhibition, nor a row without any date for one that has one: both would hide a running exhibition. A venue, ticket link
  or registration dates it lacks are taken from a copy.
- **Dates and status** are those of the row shown. A copy never appears on its own: an aggregator's exhibition rows may
  have no end date and would otherwise come back as "ongoing" when the exhibition is over.
- **Filters** apply to the row shown, except source, search text and tracking: a match on any copy finds the event.
- **Dismissed or planned** on one copy counts for the whole group, also for copies added later, for as long as the
  row shown is kept. Tracking or untracking one id replaces or clears the status of all.

## Out of scope

- One row per real venue. Comparing names is enough here.
- Events with a subtitle on one side only.
- Merging two organisers' exhibitions with each other, beyond rule 1.
