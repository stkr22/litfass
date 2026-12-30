import { useId, useRef, useState } from 'react';
import { useRunSource } from '../api/hooks';
import type { RunMode, SourceView } from '../api/types';
import { Button, ConfirmDialog, useToast } from './ui';

const TICK = 'the crawler picks it up on its next 15-minute tick.';

/** Ask for a run of one source; a toast says what came of it. */
export function useRequestRun(name: string) {
  const run = useRunSource();
  const toast = useToast();
  return {
    isPending: run.isPending,
    request: (mode: RunMode) =>
      run.mutate({ name, mode }, {
        onSuccess: () => toast('ok', `${name}: ${mode === 'full' ? 're-extraction' : 'check'} requested; ${TICK}`),
        onError: (e) => toast('bad', `${name}: ${e.message}`),
      }),
  };
}

export function ReextractDialog({ name, open, onCancel, onConfirm }: { name: string; open: boolean; onCancel: () => void; onConfirm: () => void }) {
  return (
    <ConfirmDialog open={open} title={`Re-extract ${name}?`} confirmLabel="Request re-extraction" onCancel={onCancel} onConfirm={onConfirm}>
      <p>This ignores the unchanged-page check, so the page is read and sent to the extractor again even if it did not change. Use it after editing the intent.</p>
      <p>The crawler picks the request up on its next 15-minute tick. It may use LLM calls.</p>
    </ConfirmDialog>
  );
}

/** Why a run cannot be asked for now, or null. */
export function blocked(s: SourceView): string | null {
  if (s.run_request) return `${s.run_request === 'full' ? 'A re-extraction' : 'A check'} is requested; ${TICK}`;
  if (!s.enabled) return 'Enable the source first.';
  if (s.problem) return 'The crawler skips a source whose configuration is invalid.';
  return null;
}

/** "Check now" for a row of the list, with the run that may cost LLM calls in a menu of its own. */
export function RecrawlButton({ source }: { source: SourceView }) {
  const run = useRequestRun(source.name);
  const [confirm, setConfirm] = useState(false);
  const menu = useRef<HTMLDivElement>(null);
  const more = useRef<HTMLButtonElement>(null);
  const id = useId();
  const why = blocked(source);
  const disabled = why !== null || run.isPending;
  // The menu is in the top layer, because the table clips what sticks out of it.
  const place = () => {
    const at = more.current?.getBoundingClientRect();
    if (!at || !menu.current) return;
    const below = at.bottom + 110 < window.innerHeight;
    Object.assign(menu.current.style, {
      top: below ? `${at.bottom + 4}px` : 'auto', bottom: below ? 'auto' : `${window.innerHeight - at.top + 4}px`,
      left: `${Math.max(8, at.right - 256)}px`, right: 'auto',
    });
    // It does not move along, so it closes once the button does; a scroll that was just ending is no reason to.
    const onScroll = () => {
      const now = more.current?.getBoundingClientRect();
      if (now && Math.abs(now.top - at.top) < 4 && Math.abs(now.left - at.left) < 4) return;
      window.removeEventListener('scroll', onScroll, true);
      if (menu.current?.matches(':popover-open')) menu.current.hidePopover();
    };
    window.addEventListener('scroll', onScroll, true);
  };
  return (
    <span className="inline-flex" title={why ?? undefined}>
      <Button className="rounded-r-none" disabled={disabled} aria-label={`${source.run_request ? 'Requested' : 'Check now'}: ${source.name}`} onClick={() => run.request('due')}>
        {source.run_request ? 'Requested' : 'Check now'}
      </Button>
      <button ref={more} type="button" popoverTarget={id} disabled={disabled} onClick={place} aria-label={`More ways to crawl ${source.name}`}
        className="-ml-px cursor-pointer rounded-r border border-field bg-surface px-2 hover:bg-subtle disabled:cursor-not-allowed disabled:opacity-50">
        <svg viewBox="0 0 10 6" className="w-2.5" aria-hidden="true"><path d="M1 1l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.6" /></svg>
      </button>
      <div ref={menu} id={id} popover="auto" className="fixed m-0 w-64 rounded border border-field bg-surface p-1 text-left text-fg shadow-lg">
        <button type="button" className="block w-full cursor-pointer rounded-sm px-3 py-2 text-left hover:bg-subtle"
          onClick={() => { menu.current?.hidePopover(); setConfirm(true); }}>
          <span className="block font-medium">Re-extract…</span>
          <span className="block text-sm text-dim">Reads the page again even if it did not change. May use LLM calls.</span>
        </button>
      </div>
      <ReextractDialog name={source.name} open={confirm} onCancel={() => setConfirm(false)} onConfirm={() => { setConfirm(false); run.request('full'); }} />
    </span>
  );
}
