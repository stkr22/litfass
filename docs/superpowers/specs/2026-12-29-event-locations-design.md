# Event locations

**Why:** the agent suggested events far out of town without saying so, and had no way to limit the distance.

## Approach

Distance from a home point is the base: instant, and it needs no other service. Travel time (travel-time-mcp) is an
optional filter on top. Rejected: travel time only (no answer for events without an exact position), city names only
(misses nearby towns).

## Decisions

- **Position with a level.** `exact` (coordinates on the page, or a matched address or venue), `town` (only the town is
  known: its centre), otherwise unknown. A source's city is never passed off as the event's location.
- **Default venue per source.** Used when an event names no place, or only a name such as a room. A stated address,
  coordinates or other town wins. An address alone is enough. It is applied to stored events without a venue too.
- **Lookup** (Nominatim) is a step of its own after the crawl. No match is retried after 30 days, an unreachable service
  on the next run. Without a town, only an unambiguous match in the region of the source counts.
- **Default radius** 20 km around a configured home point, configurable, can be switched off. It does not apply when the
  question names a city, a source or a radius.
- **Nothing disappears silently.** Listings report how many shows are farther away, cumulated at some larger radii, and
  the nearest one. Shows without a known location stay in the list, marked and last.
- **Travel time** is asked for `exact` positions only and never estimated. Without an answer the distance filter applies
  and the result says so.

## Out of scope

Borders of regions, a map in the admin app, a home point per user.
