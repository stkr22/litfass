import type { EventSummary } from '../api/types';
import { eventWhen } from '../lib/events';
import { sourceHref } from '../lib/route';
import { Badge, Link, type Tone } from './ui';

export const eventHref = (id: number): string => `#/events/${id}`;

const STATE_TONE: Record<string, Tone> = { upcoming: 'info', ongoing: 'ok', ended: 'neutral', undated: 'neutral', published: 'neutral' };
const STATE_HINT: Record<string, string> = {
  undated: 'Stored without any date', published: 'A video: it has a publishing date and never ends',
};

export function EventState({ event }: { event: EventSummary }) {
  return (
    <span className="inline-flex flex-wrap gap-1">
      <Badge tone={STATE_TONE[event.lifecycle] ?? 'neutral'} title={STATE_HINT[event.lifecycle]}>{event.lifecycle}</Badge>
      {event.is_stale && event.lifecycle !== 'ended' && <Badge tone="warn" title="The source has not listed it for three crawl intervals">stale</Badge>}
      {event.status && event.status !== 'scheduled' && <Badge tone="bad">{event.status.replace(/_/g, ' ')}</Badge>}
    </span>
  );
}

/** The source of a row; one that was only imported has no page to link to. */
export const SourceName = ({ event }: { event: EventSummary }) =>
  event.source_configured ? <Link href={sourceHref(event.source)}>{event.source}</Link> : <span title="Imported; not a source the crawler reads">{event.source}</span>;

export const When = ({ event }: { event: EventSummary }) => <span className={event.starts_at || event.ends_at ? '' : 'text-dim'}>{eventWhen(event)}</span>;

export function Where({ event }: { event: EventSummary }) {
  const place = [event.venue, event.city].filter(Boolean).join(', ');
  if (event.kind === 'video' || event.kind === 'sale') return <span className="text-dim">{place || '–'}</span>;
  return (
    <span>
      {place}
      {event.precision !== 'exact' && <span className="block text-sm text-dim">{event.precision === 'town' ? 'Only the town is located' : 'No known location'}</span>}
    </span>
  );
}
