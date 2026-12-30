import { useQueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import { api } from './api/endpoints';
import { useMe } from './api/hooks';
import type { Me } from './api/types';
import { Button, ConfirmDialog, Link, LoadError, Loading, PageTitle, ToastProvider, useToast } from './components/ui';
import { Logo } from './components/Logo';
import { DefaultsPage } from './pages/DefaultsPage';
import { EventPage } from './pages/EventPage';
import { EventsPage } from './pages/EventsPage';
import { HistoryPage } from './pages/HistoryPage';
import { NewSourcePage, SourceEditPage } from './pages/SourcePage';
import { SourcesPage } from './pages/SourcesPage';
import { cancelPending, navigateNow, pageTitle, useRoute, usePendingNavigation, type Route } from './lib/route';

function Centered({ children }: { children: React.ReactNode }) {
  return <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-4 px-4 py-10">
    <span className="flex size-16 items-center justify-center rounded bg-cap"><Logo className="h-11" /></span>
    {children}
  </main>;
}

function SignIn({ me }: { me: Me }) {
  return (
    <Centered>
      <PageTitle>litfass admin</PageTitle>
      <p className="text-dim">Sign in to manage the crawler configuration.</p>
      <div>
        {/* Full navigation: the server starts the OIDC redirect. */}
        <a href="/auth/login" className="inline-block rounded bg-action px-4 py-2 text-sm font-medium text-onaction hover:opacity-85">Sign in</a>
      </div>
      {!me.oidc && (
        <p className="text-sm text-dim">Single sign-on is not configured on this server. For local development use <a className="underline" href="/auth/dev-login">the development sign-in</a>.</p>
      )}
    </Centered>
  );
}

function NotAuthorised({ me }: { me: Me }) {
  return (
    <Centered>
      <PageTitle>Not authorised</PageTitle>
      <p>{me.name ?? me.email ?? 'This account'} is signed in but is not allowed to edit the crawler configuration.</p>
      <p className="text-sm text-dim">
        Editing needs the role <code className="font-semibold">{me.required_role}</code> in Zitadel. Ask an administrator to grant it, then sign out and in again.
      </p>
      <p className="text-sm text-dim" data-testid="roles">
        Roles received for this session: {me.roles && me.roles.length > 0 ? me.roles.join(', ') : 'none'}
      </p>
      <div><SignOut /></div>
    </Centered>
  );
}

function SignOut({ className }: { className?: string }) {
  const toast = useToast();
  return (
    <Button className={className} onClick={() => api.logout().then(() => window.location.reload(), (e: Error) => toast('bad', e.message))}>Sign out</Button>
  );
}

function Nav({ me, route }: { me: Me; route: Route }) {
  const item = (href: string, label: string, on: boolean) => (
    <Link plain href={href} className={`border-b-4 px-3 pt-3.5 pb-2.5 ${on ? 'border-[#e5343b] font-semibold text-oncap' : 'border-transparent text-oncapdim hover:text-oncap'}`}>
      <span {...(on ? { 'aria-current': 'page' as const } : {})}>{label}</span>
    </Link>
  );
  return (
    <header className="bg-cap text-oncap">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-6 px-4">
        <span className="flex items-center gap-2.5 py-2">
          <Logo className="h-8" />
          <span className="font-poster text-3xl leading-none font-extrabold">litfass</span>
        </span>
        <nav aria-label="Main" className="order-last -mx-3 flex w-full sm:order-none sm:mx-0 sm:w-auto">
          {item('#/', 'Sources', route.page === 'sources' || route.page === 'source' || route.page === 'new')}
          {item('#/events', 'Events', route.page === 'events' || route.page === 'event')}
          {item('#/defaults', 'Defaults', route.page === 'defaults')}
          {item('#/history', 'History', route.page === 'history')}
        </nav>
        <span className="ml-auto flex items-center gap-3 text-sm text-oncapdim">
          <span className="max-w-[10rem] truncate" title={me.sub ?? ''}>{me.name ?? me.email ?? me.sub}</span>
          <SignOut className="border-oncapdim! bg-transparent! text-oncap! hover:border-oncap!" />
        </span>
      </div>
    </header>
  );
}

function Shell({ me }: { me: Me }) {
  const route = useRoute();
  const pending = usePendingNavigation();
  const title = pageTitle(route);
  useEffect(() => { document.title = title; }, [title]);
  return (
    <>
      <Nav me={me} route={route} />
      <main className="mx-auto max-w-7xl px-4 py-7">
        {route.page === 'sources' && <SourcesPage />}
        {route.page === 'events' && <EventsPage />}
        {route.page === 'event' && <EventPage key={route.id} id={route.id} />}
        {route.page === 'source' && <SourceEditPage name={route.name} />}
        {route.page === 'new' && <NewSourcePage />}
        {route.page === 'defaults' && <DefaultsPage />}
        {route.page === 'history' && <HistoryPage />}
      </main>
      <ConfirmDialog open={pending !== null} title="Discard unsaved changes?" confirmLabel="Discard and leave" cancelLabel="Keep editing" danger
        onCancel={cancelPending} onConfirm={() => pending && navigateNow(pending)}>
        <p>This form has edits that were not saved.</p>
      </ConfirmDialog>
    </>
  );
}

function Gate() {
  const me = useMe();
  const qc = useQueryClient();
  if (me.isPending) return <Centered><Loading what="session" /></Centered>;
  if (me.isError) return <Centered><LoadError error={me.error} onRetry={() => void qc.invalidateQueries({ queryKey: ['me'] })} /></Centered>;
  if (!me.data.authenticated) return <SignIn me={me.data} />;
  if (!me.data.admin) return <NotAuthorised me={me.data} />;
  return <Shell me={me.data} />;
}

export default function App() {
  return (
    <ToastProvider>
      <Gate />
    </ToastProvider>
  );
}
