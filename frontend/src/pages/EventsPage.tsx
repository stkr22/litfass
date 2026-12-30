import { Fragment, useEffect, useState } from 'react';
import { useEvents, useOptions } from '../api/hooks';
import { FALLBACK_OPTIONS, type EventRow, type EventSummary } from '../api/types';
import { EventState, SourceName, When, Where, eventHref } from '../components/events';
import { Badge, Button, Link, LoadError, Loading, PageTitle, TableFrame } from '../components/ui';
import { EVENT_STATES, NO_EVENT_FILTERS, PAGE_SIZE, eventsHref, eventsQuery, parseEventFilters, type EventFilters } from '../lib/events';
import { isDirty } from '../lib/form';
import { absoluteTime, relativeTime } from '../lib/format';
import { replaceHash, useHash } from '../lib/route';

const sel = 'w-full rounded border border-field bg-surface px-2 h-9 text-fg';
const COLUMNS = ['Title', 'When', 'Where', 'Source', 'State', 'First seen'];

/** The list as it was last shown, for the way back from an event. */
let lastList = eventsHref({});
export const lastEventsHref = (): string => lastList;

/** Text goes into the address once typing pauses. */
function Search({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [text, setText] = useState(value);
  const [seen, setSeen] = useState(value);
  if (seen !== value) {
    setSeen(value);
    if (text.trim() !== value) setText(value);
  }
  useEffect(() => {
    if (text.trim() === value) return;
    const t = window.setTimeout(() => onChange(text.trim()), 300);
    return () => window.clearTimeout(t);
  });
  return <input type="search" value={text} maxLength={200} onChange={(e) => setText(e.target.value)} placeholder="Title, venue, URL or #id" className={sel} />;
}

function Cells({ event, children }: { event: EventSummary; children?: React.ReactNode }) {
  return (
    <>
      <td data-main className="min-w-[16rem]">
        <Link href={eventHref(event.id)} className="font-semibold">{event.title}</Link>
        <span className="block text-sm text-dim">{event.kind}, #{event.id}</span>
        {children}
      </td>
      <td data-label="When" className="min-w-[11rem]"><When event={event} /></td>
      <td data-label="Where" className="min-w-[9rem]"><Where event={event} /></td>
      <td data-label="Source" className="sm:whitespace-nowrap"><SourceName event={event} /></td>
      <td data-label="State"><EventState event={event} /></td>
      <td data-label="First seen" className="whitespace-nowrap"><time dateTime={event.first_seen} title={absoluteTime(event.first_seen)}>{relativeTime(event.first_seen)}</time></td>
    </>
  );
}

function Row({ event, rows }: { event: EventRow; rows: boolean }) {
  const [open, setOpen] = useState(false);
  const n = event.copies.length;
  const label = `${n} ${n === 1 ? 'copy' : 'copies'}`;
  return (
    <Fragment>
      <tr className="hover:bg-subtle">
        <Cells event={event}>
          {event.main_id !== null && <span className="mt-1 block text-sm">Copy of <Link href={eventHref(event.main_id)}>#{event.main_id}</Link></span>}
          {n > 0 && (rows ? <span className="mt-1 block"><Badge tone="info">shown for {label}</Badge></span> : (
            <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
              className="mt-1.5 inline-flex cursor-pointer items-center gap-1.5 rounded-sm bg-infobg px-1.5 py-0.5 text-sm font-semibold text-info hover:underline">
              <svg viewBox="0 0 6 10" className={`h-2.5 ${open ? 'rotate-90' : ''}`} aria-hidden="true"><path d="M1 1l4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.8" /></svg>
              +{label}
            </button>
          ))}
        </Cells>
      </tr>
      {open && !rows && event.copies.map((c) => <tr key={c.id} className="bg-subtle [&>td:first-child]:pl-8!"><Cells event={c} /></tr>)}
    </Fragment>
  );
}

export function EventsPage() {
  const hash = useHash();
  const f = parseEventFilters(hash);
  const q = useEvents(eventsQuery(f));
  const kinds = (useOptions().data ?? FALLBACK_OPTIONS).kinds;
  const sources = q.data?.sources ?? [];
  const [cleared, setCleared] = useState(0);
  useEffect(() => { lastList = eventsHref(parseEventFilters(hash)); }, [hash]);

  /** Any other filter starts over at the first page. */
  const set = (p: Partial<EventFilters>) => replaceHash(eventsHref({ ...f, page: 1, ...p }));
  const filtered = isDirty({ ...f, view: '', sort: '', page: 1 }, { ...NO_EVENT_FILTERS, view: '', sort: '' });
  const rows = f.view === 'rows';
  const total = q.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const first = (f.page - 1) * PAGE_SIZE + 1;
  const viewCls = (on: boolean) => `cursor-pointer border-b-4 px-3 py-1.5 ${on ? 'border-accent font-semibold' : 'border-transparent text-dim hover:text-fg'}`;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div>
          <PageTitle>Events</PageTitle>
          <p className="mt-2 text-dim">{rows ? 'Every stored row, copies included.' : 'What the crawler found, each event once as listings show it.'}</p>
        </div>
        <div role="group" aria-label="What to list" className="flex">
          <button type="button" aria-pressed={!rows} className={viewCls(!rows)} onClick={() => set({ view: 'events' })}>Events</button>
          <button type="button" aria-pressed={rows} className={viewCls(rows)} onClick={() => set({ view: 'rows' })}>All stored rows</button>
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <label className="flex min-w-[14rem] flex-1 flex-col gap-1 text-sm text-dim">Search
          <Search key={cleared} value={f.q} onChange={(v) => set({ q: v })} />
        </label>
        <label className="flex flex-col gap-1 text-sm text-dim">Source
          <select value={f.source} onChange={(e) => set({ source: e.target.value })} className={sel}>
            <option value="">All</option>{[...new Set([...sources, ...(f.source ? [f.source] : [])])].map((s) => <option key={s}>{s}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm text-dim">Kind
          <select value={f.kind} onChange={(e) => set({ kind: e.target.value })} className={sel}>
            <option value="">All</option>{kinds.map((k) => <option key={k}>{k}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm text-dim">State
          <select value={f.state} onChange={(e) => set({ state: e.target.value as EventFilters['state'] })} className={sel}>
            <option value="">All</option>{EVENT_STATES.map((s) => <option key={s}>{s}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm text-dim">Sort by
          <select value={f.sort} onChange={(e) => set({ sort: e.target.value as EventFilters['sort'] })} className={sel}>
            <option value="found">Newest found</option><option value="date">Latest date</option>
          </select>
        </label>
        <div className="flex flex-wrap gap-x-4 gap-y-1 pb-1.5">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={f.duplicates} onChange={(e) => set({ duplicates: e.target.checked })} className="size-4 accent-[var(--action)]" /> With copies
          </label>
          <label className="flex items-center gap-2" title="Current ones whose place is not known; the same as the count on the sources page">
            <input type="checkbox" checked={f.unlocated} onChange={(e) => set({ unlocated: e.target.checked })} className="size-4 accent-[var(--action)]" /> Current, no location
          </label>
        </div>
        {filtered && <Button variant="ghost" onClick={() => { setCleared(cleared + 1); replaceHash(eventsHref({ view: f.view, sort: f.sort })); }}>Clear filters</Button>}
      </div>

      {q.isPending ? <Loading what="events" /> : q.isError ? <LoadError error={q.error} onRetry={() => void q.refetch()} /> : (
        <>
          <div className={q.isPlaceholderData ? 'opacity-60' : ''} aria-busy={q.isPlaceholderData}>
            <TableFrame>
              <table className="table">
                <caption className="sr-only">Stored events</caption>
                <thead><tr>{COLUMNS.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
                <tbody>
                  {q.data.items.map((e) => <Row key={e.id} event={e} rows={rows} />)}
                  {q.data.items.length === 0 && (
                    <tr><td data-main colSpan={COLUMNS.length} className="py-8 text-center text-dim">
                      {total > 0 ? <>There is no page {f.page}. <Link href={eventsHref({ ...f, page: 1 })}>Go to the first page</Link></>
                        : filtered ? 'Nothing stored matches these filters.' : 'Nothing is stored yet. Events appear here after the first crawl.'}
                    </td></tr>
                  )}
                </tbody>
              </table>
            </TableFrame>
          </div>
          <nav aria-label="Pages" className="flex flex-wrap items-center justify-between gap-3 text-dim">
            <span role="status">{q.data.items.length > 0 && !q.isPlaceholderData && `${first} to ${first + q.data.items.length - 1} of ${total}`}</span>
            {pages > 1 && (
              <span className="flex items-center gap-4">
                {f.page > 1 && <Link href={eventsHref({ ...f, page: f.page - 1 })}>Previous</Link>}
                <span>Page {f.page} of {pages}</span>
                {f.page < pages && <Link href={eventsHref({ ...f, page: f.page + 1 })}>Next</Link>}
              </span>
            )}
          </nav>
        </>
      )}
    </div>
  );
}
