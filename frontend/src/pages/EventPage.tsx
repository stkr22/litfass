import type { ReactNode } from 'react';
import { useEvent } from '../api/hooks';
import type { EventDetail } from '../api/types';
import { EventState, When, Where, eventHref } from '../components/events';
import { Badge, Card, Link, LoadError, Loading, PageTitle, TableFrame } from '../components/ui';
import { safeUrl } from '../lib/events';
import { absoluteTime, relativeTime } from '../lib/format';
import { sourceHref } from '../lib/route';
import { lastEventsHref } from './EventsPage';

export function EventPage({ id }: { id: number }) {
  const q = useEvent(id);
  return (
    <div className="space-y-5">
      <p className="text-sm"><Link href={lastEventsHref()}>Events</Link> / #{id}</p>
      {q.isPending ? <Loading what="event" /> : q.isLoadingError ? <LoadError error={q.error} onRetry={() => void q.refetch()} /> : <Detail event={q.data} />}
    </div>
  );
}

/** A crawled link: followed only when it is a web address, otherwise shown as text. */
function Out({ url }: { url: string }) {
  const href = safeUrl(url);
  const cls = 'break-all';
  return href ? <a href={href} target="_blank" rel="noopener noreferrer" className={`${cls} underline decoration-field underline-offset-3 hover:decoration-accent`}>{url}</a> : <span className={cls}>{url}</span>;
}

const Time = ({ iso }: { iso: string }) => <time dateTime={iso}>{absoluteTime(iso)} <span className="text-dim">({relativeTime(iso)})</span></time>;

function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-[9rem_1fr]">
      {rows.map(([k, v]) => (
        <div key={k} className="sm:contents"><dt className="text-dim">{k}</dt><dd className="min-w-0 break-words">{v ?? <span className="text-dim">Not stored</span>}</dd></div>
      ))}
    </dl>
  );
}

function Detail({ event: e }: { event: EventDetail }) {
  const v = e.venue_detail;
  return (
    <>
      <div className="space-y-2">
        <PageTitle className="max-w-4xl break-words">{e.title}</PageTitle>
        <div className="flex flex-wrap items-center gap-2"><Badge>{e.kind}</Badge><EventState event={e} /></div>
        {e.main_id !== null && <p>This row is a copy. Listings show <Link href={eventHref(e.main_id)}>#{e.main_id}</Link> instead.</p>}
      </div>

      {e.group.length > 0 && (
        <section className="space-y-2">
          <h2 className="font-poster text-2xl font-bold">Stored {e.group.length} times</h2>
          <TableFrame>
            <table className="table">
              <thead><tr>{['Title', 'When', 'Where', 'Source', 'Last seen'].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
              <tbody>
                {e.group.map((g) => (
                  <tr key={g.id} className={g.id === e.id ? 'bg-subtle' : ''}>
                    <td data-main>
                      {g.id === e.id ? <span className="font-semibold">{g.title}</span> : <Link href={eventHref(g.id)} className="font-semibold">{g.title}</Link>}
                      <span className="flex flex-wrap items-center gap-2 text-sm text-dim">#{g.id}{g.id === e.id && ', this row'}{g.main_id === null && <Badge tone="info">shown in listings</Badge>}</span>
                    </td>
                    <td data-label="When"><When event={g} /></td>
                    <td data-label="Where"><Where event={g} /></td>
                    <td data-label="Source"><Link href={sourceHref(g.source)}>{g.source}</Link></td>
                    <td data-label="Last seen" className="whitespace-nowrap"><time dateTime={g.last_seen} title={absoluteTime(g.last_seen)}>{relativeTime(g.last_seen)}</time></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableFrame>
        </section>
      )}

      <div className="grid items-start gap-5 lg:grid-cols-2">
        <Card title="Event">
          <Facts rows={[
            ['When', <When event={e} />],
            ['Page', e.url && <Out url={e.url} />],
            ['Tickets', e.tickets_url && <Out url={e.tickets_url} />],
            ['Registration', e.registration_state && (
              <>{e.registration_state.replace(/_/g, ' ')}
                {e.registration_opens_at && <span className="block">opens <Time iso={e.registration_opens_at} /></span>}
                {e.registration_closes_at && <span className="block">closes <Time iso={e.registration_closes_at} /></span>}</>
            )],
          ]} />
        </Card>
        <Card title="Place">
          <Facts rows={[
            ['Venue', v?.name], ['Address', v?.address], ['City', e.city],
            ['Location', v?.precision ? (
              <a href={`https://www.openstreetmap.org/?mlat=${v.lat}&mlon=${v.lon}#map=16/${v.lat}/${v.lon}`} target="_blank" rel="noopener noreferrer" className="underline decoration-field underline-offset-3 hover:decoration-accent">
                {v.lat?.toFixed(5)}, {v.lon?.toFixed(5)}{v.precision === 'town' && ` (middle of ${v.town ?? 'the town'})`}
              </a>
            ) : 'Not known'],
            ['Looked up', v?.lookup_at && <Time iso={v.lookup_at} />],
            ['Taken from', v && (e.at_default_venue ? "The source's default venue" : 'The page')],
          ]} />
        </Card>
        <Card title="Crawl">
          <Facts rows={[
            ['Source', <><Link href={sourceHref(e.source)}>{e.source}</Link> <span className="text-dim">({e.source_type})</span></>],
            ['First seen', <Time iso={e.first_seen} />], ['Last seen', <Time iso={e.last_seen} />],
            ['Key', <span className="break-all">{e.dedupe_key}</span>],
            ['Embedding', e.embedding_model ?? 'None yet, so semantic search does not find it'],
          ]} />
        </Card>
        <Card title="Text">
          {e.summary && <p className="mb-3 font-medium">{e.summary}</p>}
          {e.raw_text ? <p className="max-h-[32rem] max-w-[75ch] overflow-y-auto break-words whitespace-pre-wrap">{e.raw_text}</p> : <p className="text-dim">No page text is stored.</p>}
        </Card>
      </div>
    </>
  );
}
