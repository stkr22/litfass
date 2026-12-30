import type { EventSummary } from '../api/types';

export const EVENT_STATES = ['upcoming', 'ongoing', 'ended', 'undated', 'published', 'stale'] as const;
export type EventState = (typeof EVENT_STATES)[number];
export const PAGE_SIZE = 50;

export interface EventFilters {
  /** `events`: one row per event. `rows`: every stored row, copies included. */
  view: 'events' | 'rows';
  q: string;
  source: string;
  kind: string;
  state: EventState | '';
  duplicates: boolean;
  unlocated: boolean;
  sort: 'found' | 'date';
  page: number;
}

export const NO_EVENT_FILTERS: EventFilters = {
  view: 'events', q: '', source: '', kind: '', state: '', duplicates: false, unlocated: false, sort: 'found', page: 1,
};

/** The list with these filters; they live in the address, so that back and a shared link work. */
export function eventsHref(filters: Partial<EventFilters>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries({ ...NO_EVENT_FILTERS, ...filters })) {
    if (v !== NO_EVENT_FILTERS[k as keyof EventFilters]) p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `#/events?${s}` : '#/events';
}

export function parseEventFilters(hash: string): EventFilters {
  const p = new URLSearchParams(hash.split('?').slice(1).join('?'));
  const state = p.get('state') as EventState;
  const page = Number(p.get('page'));
  return {
    view: p.get('view') === 'rows' ? 'rows' : 'events',
    q: p.get('q') ?? '',
    source: p.get('source') ?? '',
    kind: p.get('kind') ?? '',
    state: EVENT_STATES.includes(state) ? state : '',
    duplicates: p.get('duplicates') === 'true',
    unlocated: p.get('unlocated') === 'true',
    sort: p.get('sort') === 'date' ? 'date' : 'found',
    page: Number.isSafeInteger(page) && page > 0 ? page : 1,
  };
}

/** The same filters as the API takes them. */
export function eventsQuery(f: EventFilters): string {
  const p = new URLSearchParams({ view: f.view, sort: f.sort });
  if (f.q) p.set('q', f.q);
  if (f.source) p.set('source', f.source);
  if (f.kind) p.set('kind', f.kind);
  if (f.state) p.set('state', f.state);
  if (f.duplicates) p.set('duplicates', 'true');
  if (f.unlocated) p.set('unlocated', 'true');
  p.set('limit', String(PAGE_SIZE));
  p.set('offset', String((f.page - 1) * PAGE_SIZE));
  return p.toString();
}

/** A link from a crawled page, if it is one a browser may follow; never `javascript:` and the like. */
export function safeUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : null;
  } catch {
    return null;
  }
}

function zoned(iso: string, timeZone: string, locale?: string) {
  const d = new Date(iso);
  const make = (tz: string) => ({
    day: d.toLocaleDateString(locale, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', timeZone: tz }),
    time: d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: tz }),
  });
  try {
    return make(timeZone);
  } catch {
    return make('UTC');
  }
}

/** When an event is, in the zone of its source. Midnight means that only the day is known, and so does an end at 23:59. */
export function eventWhen(e: Pick<EventSummary, 'starts_at' | 'ends_at' | 'timezone'>, locale?: string): string {
  const start = e.starts_at ? zoned(e.starts_at, e.timezone, locale) : null;
  const end = e.ends_at ? zoned(e.ends_at, e.timezone, locale) : null;
  const wholeDays = !start || start.time === '00:00';
  const endTime = end && end.time !== '23:59' && !(wholeDays && end.time === '00:00') ? end.time : '';
  const full = (day: string, time: string) => (time ? `${day}, ${time}` : day);
  if (!start) return end ? `until ${full(end.day, endTime)}` : 'No date';
  const from = full(start.day, start.time === '00:00' ? '' : start.time);
  if (!end) return from;
  if (end.day === start.day) return endTime && endTime !== start.time ? `${from} to ${endTime}` : from;
  return `${from} to ${full(end.day, endTime)}`;
}
