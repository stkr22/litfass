import { describe, expect, it } from 'vitest';
import { NO_EVENT_FILTERS, eventWhen, eventsHref, eventsQuery, parseEventFilters, safeUrl } from './events';
import { parseHash } from './route';

describe('event filters in the address', () => {
  it('writes only what differs from the default, and reads it back', () => {
    expect(eventsHref({})).toBe('#/events');
    const f = { ...NO_EVENT_FILTERS, q: 'a&b #1', source: 'club', view: 'rows' as const, unlocated: true, page: 3 };
    expect(parseEventFilters(eventsHref(f))).toEqual(f);
  });
  it('ignores what it does not know', () => {
    expect(parseEventFilters('#/events?state=nope&view=x&sort=y&page=-2&foo=1')).toEqual(NO_EVENT_FILTERS);
    expect(parseEventFilters('#/events?page=abc')).toEqual(NO_EVENT_FILTERS);
  });
  it('turns the page into an offset', () => {
    expect(eventsQuery({ ...NO_EVENT_FILTERS, page: 3, duplicates: true })).toBe('view=events&sort=found&duplicates=true&limit=50&offset=100');
  });
});

describe('routes', () => {
  it('reads the events pages, with and without filters', () => {
    expect(parseHash('#/events')).toEqual({ page: 'events' });
    expect(parseHash('#/events?source=a%2Fb')).toEqual({ page: 'events' });
    expect(parseHash('#/events/42')).toEqual({ page: 'event', id: 42 });
    expect(parseHash('#/events/x')).toEqual({ page: 'events' });
    expect(parseHash('#/sources/what%3F')).toEqual({ page: 'source', name: 'what?' });
  });
});

describe('safeUrl', () => {
  it('lets only web addresses through', () => {
    expect(safeUrl('https://a.example/x')).toBe('https://a.example/x');
    expect(safeUrl(' javascript:alert(1)')).toBeNull();
    expect(safeUrl('java\nscript:alert(1)')).toBeNull();
    expect(safeUrl('data:text/html,x')).toBeNull();
    expect(safeUrl('/relative')).toBeNull();
    expect(safeUrl(null)).toBeNull();
  });
});

describe('eventWhen', () => {
  const when = (starts_at: string | null, ends_at: string | null, timezone = 'Europe/Berlin') => eventWhen({ starts_at, ends_at, timezone }, 'en-GB');
  it('shows the time in the zone of the source, and none for a whole day', () => {
    expect(when('2026-07-10T18:00:00Z', null)).toBe('Fri, 10 Jul 2026, 20:00');
    expect(when('2026-07-09T22:00:00Z', null)).toBe('Fri, 10 Jul 2026');
  });
  it('shows an end that adds something', () => {
    expect(when('2026-07-10T18:00:00Z', '2026-07-10T20:30:00Z')).toBe('Fri, 10 Jul 2026, 20:00 to 22:30');
    expect(when('2026-07-09T22:00:00Z', '2026-07-10T21:59:59Z')).toBe('Fri, 10 Jul 2026');
    expect(when('2026-07-09T22:00:00Z', '2026-07-12T21:59:59Z')).toBe('Fri, 10 Jul 2026 to Sun, 12 Jul 2026');
    expect(when(null, '2026-07-12T21:59:59Z')).toBe('until Sun, 12 Jul 2026');
    expect(when('2026-07-10T18:00:00Z', '2026-07-10T22:00:00Z')).toBe('Fri, 10 Jul 2026, 20:00 to Sat, 11 Jul 2026, 00:00');
    expect(when(null, null)).toBe('No date');
  });
  it('survives a zone the browser does not know', () => {
    expect(when('2026-07-10T18:00:00Z', null, 'Mars/Base')).toBe('Fri, 10 Jul 2026, 18:00');
  });
});
