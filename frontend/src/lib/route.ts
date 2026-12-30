import { useSyncExternalStore } from 'react';

export type Route =
  | { page: 'sources' }
  | { page: 'events' }
  | { page: 'event'; id: number }
  | { page: 'source'; name: string }
  | { page: 'new' }
  | { page: 'defaults' }
  | { page: 'history' };

export function parseHash(hash: string): Route {
  const path = hash.replace(/\?.*$/, '').replace(/^#\/?/, '').replace(/\/+$/, '');
  if (path === 'new') return { page: 'new' };
  if (path === 'defaults') return { page: 'defaults' };
  if (path === 'history') return { page: 'history' };
  const event = /^events\/(\d{1,15})$/.exec(path);
  if (event) return { page: 'event', id: Number(event[1]) };
  if (path === 'events' || path.startsWith('events/')) return { page: 'events' };
  const m = /^sources\/(.+)$/.exec(path);
  if (m?.[1]) {
    try {
      return { page: 'source', name: decodeURIComponent(m[1]) };
    } catch {
      return { page: 'sources' };
    }
  }
  return { page: 'sources' };
}

export function pageTitle(route: Route): string {
  const name = { sources: 'Sources', events: 'Events', event: 'Event', source: '', new: 'New source', defaults: 'Defaults', history: 'History' }[route.page];
  return `${route.page === 'source' ? route.name : name} · litfass admin`;
}

export const sourceHref = (name: string): string => `#/sources/${encodeURIComponent(name)}`;

function subscribe(cb: () => void): () => void {
  window.addEventListener('hashchange', cb);
  return () => window.removeEventListener('hashchange', cb);
}

const hashSnapshot = (): string => window.location.hash;

export function useHash(): string {
  return useSyncExternalStore(subscribe, hashSnapshot);
}

export function useRoute(): Route {
  return parseHash(useHash());
}

// --- unsaved-changes guard: links ask before leaving a dirty form -------------------------------------
let dirty = false;
let pending: string | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

/** The browser's back button changes the hash without asking: put it back and ask first. Runs before any subscriber. */
let shown = typeof window === 'undefined' ? '' : window.location.hash;
if (typeof window !== 'undefined') {
  window.addEventListener('hashchange', () => {
    const wanted = window.location.hash;
    if (dirty && wanted !== shown) {
      window.history.replaceState(null, '', shown || '#/');
      pending = wanted || '#/';
      emit();
    } else {
      shown = wanted;
    }
  });
}

export function setDirty(v: boolean): void {
  if (dirty !== v) {
    dirty = v;
    emit();
  }
}

/** Navigate, but ask first when a form has unsaved edits. */
export function go(href: string): void {
  if (dirty) {
    pending = href;
    emit();
  } else {
    window.location.hash = href;
    window.scrollTo(0, 0);
  }
}

/** Change the address without a new entry in the browser's history, e.g. while someone types a filter. */
export function replaceHash(href: string): void {
  window.history.replaceState(null, '', href);
  window.dispatchEvent(new HashChangeEvent('hashchange'));
}

export function navigateNow(href: string): void {
  dirty = false;
  pending = null;
  window.location.hash = href;
  window.scrollTo(0, 0);
  emit();
}

export function cancelPending(): void {
  pending = null;
  emit();
}

export function usePendingNavigation(): string | null {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => pending,
  );
}
