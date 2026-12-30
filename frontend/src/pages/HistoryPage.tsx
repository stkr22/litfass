import { useState } from 'react';
import { useHistory } from '../api/hooks';
import { HistoryList } from '../components/History';
import { Card, LoadError, Loading, PageTitle } from '../components/ui';

export function HistoryPage() {
  const [limit, setLimit] = useState(50);
  const q = useHistory(limit);
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <PageTitle>Configuration history</PageTitle>
        <label className="flex items-center gap-2 text-sm text-dim">Show
          <select value={limit} onChange={(e) => setLimit(Number(e.target.value))} className="rounded border border-field bg-surface px-2 py-1 text-fg">
            {[50, 100, 200].map((n) => <option key={n}>{n}</option>)}
          </select>
        </label>
      </div>
      {q.isPending ? <Loading what="history" /> : q.isLoadingError ? <LoadError error={q.error} onRetry={() => void q.refetch()} /> : (
        <Card><HistoryList entries={q.data} showSource /></Card>
      )}
    </div>
  );
}
