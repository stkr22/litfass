import { useEffect, useState, type MouseEvent } from 'react';
import { useOptions, useSetEnabled, useSources } from '../api/hooks';
import { FALLBACK_OPTIONS, type SourceView } from '../api/types';
import { RecrawlButton } from '../components/Recrawl';
import { Badge, Button, LoadError, Loading, Link, PageTitle, StatusBadge, Switch, TableFrame, useToast } from '../components/ui';
import { absoluteTime, formatInterval, relativeTime } from '../lib/format';
import { eventsHref } from '../lib/events';
import { isDirty } from '../lib/form';
import { go, sourceHref } from '../lib/route';
import { NO_FILTERS, STATUSES, filterSources, sortSources, summarise, type Filters, type SortKey } from '../lib/sources';

const sel = 'w-full rounded border border-field bg-surface px-2 h-9';
const COLUMNS = ['Name', 'Type', 'Last run', 'Last success', 'Items', 'Interval', 'Render / extractor', 'Enabled', 'Crawl'];

/** A count that also filters the table to what it counts. */
function Stat({ label, value, tone, active, onClick }: { label: string; value: number; tone?: string; active: boolean; onClick: () => void }) {
  return (
    <button type="button" aria-pressed={active} onClick={onClick}
      className={`flex min-w-[8rem] flex-1 cursor-pointer items-baseline gap-2 border-b-4 px-4 pt-2.5 pb-1.5 text-left hover:bg-subtle ${active ? 'border-b-accent' : 'border-b-transparent'}`}>
      <span className={`font-poster text-4xl leading-none font-extrabold tabular-nums ${value > 0 && tone ? tone : ''}`}>{value}</span>
      <span className="text-sm text-dim">{label}</span>
    </button>
  );
}

// Kept while the app is open, so that coming back from a source shows the same list.
let lastFilters = NO_FILTERS;
let lastSort: SortKey = 'name';

export function SourcesPage() {
  const q = useSources();
  const options = useOptions().data ?? FALLBACK_OPTIONS;
  const [filters, setFilters] = useState<Filters>(lastFilters);
  const [sort, setSort] = useState<SortKey>(lastSort);
  const toast = useToast();
  const setEnabled = useSetEnabled();
  useEffect(() => {
    lastFilters = filters;
    lastSort = sort;
  }, [filters, sort]);

  if (q.isPending) return <Loading what="sources" />;
  if (q.isLoadingError) return <LoadError error={q.error} onRetry={() => void q.refetch()} />;

  const all = q.data;
  const sum = summarise(all);
  const rows = sortSources(filterSources(all, filters), sort);
  const set = (p: Partial<Filters>) => setFilters((f) => ({ ...f, ...p }));
  const filtered = isDirty(filters, NO_FILTERS);
  /** Show only what a count stands for; a second click shows everything again. */
  const stat = (only: Partial<Filters>) => {
    const target = { ...NO_FILTERS, ...only };
    const active = !isDirty(filters, target);
    return { active, onClick: () => setFilters(active ? NO_FILTERS : target) };
  };
  const openRow = (e: MouseEvent, name: string) => {
    // The name is a link of its own: ctrl-click on it opens a tab and must not also leave this page.
    if (!(e.target as Element).closest('a') && !window.getSelection()?.toString()) go(sourceHref(name));
  };
  const toggle = (s: SourceView) =>
    setEnabled.mutate({ name: s.name, enabled: !s.enabled }, {
      onSuccess: () => toast('ok', `${s.name} ${s.enabled ? 'disabled' : 'enabled'}.`),
      onError: (e) => toast('bad', e.message),
    });

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <PageTitle>Sources</PageTitle>
        <Button variant="primary" onClick={() => go('#/new')}>New source</Button>
      </div>

      <div className="flex flex-wrap divide-x divide-line overflow-hidden rounded border border-line bg-surface" role="group" aria-label="Summary; choose one to filter the list">
        <Stat label="Sources" value={sum.sources} {...stat({})} />
        <Stat label="Failing" value={sum.failing} tone="text-bad" {...stat({ failingOnly: true })} />
        <Stat label="Pending extraction" value={sum.pending} tone="text-info" {...stat({ status: 'pending_extraction' })} />
        <Stat label="Blocked by robots" value={sum.blocked} tone="text-warn" {...stat({ status: 'blocked_robots' })} />
        <Stat label="Disabled" value={sum.disabled} {...stat({ enabled: 'disabled' })} />
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <label className="flex min-w-[12rem] flex-1 flex-col gap-1 text-sm text-dim">Search
          <input type="search" value={filters.q} onChange={(e) => set({ q: e.target.value })} placeholder="Name or URL" className={`${sel} text-fg`} />
        </label>
        <label className="flex flex-col gap-1 text-sm text-dim">Type
          <select value={filters.type} onChange={(e) => set({ type: e.target.value })} className={`${sel} text-fg`}>
            <option value="">All</option>{options.source_types.map((t) => <option key={t}>{t}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm text-dim">Last run
          <select value={filters.status} onChange={(e) => set({ status: e.target.value })} className={`${sel} text-fg`}>
            <option value="">All</option><option value="never">never run</option>{STATUSES.map((s) => <option key={s} value={s}>{s.replace(/_/g, ' ')}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm text-dim">State
          <select value={filters.enabled} onChange={(e) => set({ enabled: e.target.value as Filters['enabled'] })} className={`${sel} text-fg`}>
            <option value="all">All</option><option value="enabled">Enabled</option><option value="disabled">Disabled</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-sm text-dim">Sort by
          <select value={sort} onChange={(e) => setSort(e.target.value as SortKey)} className={`${sel} text-fg`}>
            <option value="name">Name</option><option value="last_success">Last success</option>
          </select>
        </label>
        <label className="flex items-center gap-2 pb-1.5">
          <input type="checkbox" checked={filters.failingOnly} onChange={(e) => set({ failingOnly: e.target.checked })} className="size-4 accent-[var(--action)]" /> Failing only
        </label>
        {filtered && <Button variant="ghost" onClick={() => setFilters(NO_FILTERS)}>Clear filters</Button>}
      </div>

      <TableFrame>
        <table className="table">
          <caption className="sr-only">Sources and how their last run went</caption>
          <thead><tr>{COLUMNS.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s.name} onClick={(e) => openRow(e, s.name)} className="cursor-pointer hover:bg-subtle">
                <td data-main><Link href={sourceHref(s.name)} className="font-semibold wrap-anywhere sm:whitespace-nowrap">{s.name}</Link></td>
                <td data-label="Type">{s.type}</td>
                <td data-label="Last run">
                  <div className="min-w-0">
                    <StatusBadge status={s.last_run?.status} error={s.last_run?.error} />
                    {s.last_run?.error && <div className="mt-0.5 max-w-[15rem] truncate text-sm text-bad" title={s.last_run.error}>{s.last_run.error}</div>}
                    {s.problem && <div className="mt-1"><Badge tone="bad" title={s.problem}>invalid config</Badge><div className="mt-0.5 max-w-[15rem] truncate text-sm text-bad" title={s.problem}>{s.problem}</div></div>}
                  </div>
                </td>
                <td data-label="Last success" className="whitespace-nowrap"><time dateTime={s.last_success_at ?? undefined} title={absoluteTime(s.last_success_at)}>{relativeTime(s.last_success_at)}</time></td>
                <td data-label="Items" className="tabular-nums">
                  <div>
                    <Link href={eventsHref({ source: s.name, view: 'rows' })}>{s.item_count}</Link>
                    {s.unlocated_count > 0 && <span className="block text-sm whitespace-nowrap"><Link href={eventsHref({ source: s.name, view: 'rows', unlocated: true })} className="text-dim">{s.unlocated_count} without location</Link></span>}
                  </div>
                </td>
                <td data-label="Interval" className="whitespace-nowrap">{s.effective ? formatInterval(s.effective.interval) : '–'}</td>
                <td data-label="Render / extractor" className="whitespace-nowrap">{s.effective ? `${s.effective.render} / ${s.effective.extractor}` : '–'}</td>
                <td data-label="Enabled" onClick={(e) => e.stopPropagation()}>
                  <Switch checked={s.enabled} label={`${s.name} enabled`} disabled={setEnabled.isPending} onChange={() => toggle(s)} />
                </td>
                <td data-label="Crawl" onClick={(e) => e.stopPropagation()}><RecrawlButton source={s} /></td>
              </tr>
            ))}
            {rows.length === 0 && <tr><td data-main colSpan={COLUMNS.length} className="py-8 text-center text-dim">{all.length ? 'No source matches these filters.' : 'No sources yet. Add one to start crawling.'}</td></tr>}
          </tbody>
        </table>
      </TableFrame>
      <p className="text-sm text-dim">{rows.length} of {all.length} shown. Refreshes every 30 seconds.{q.isRefetchError && ' The last refresh failed, so this may be out of date.'}</p>
    </div>
  );
}
