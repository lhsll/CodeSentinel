import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import type { ComparisonKind, Report, ReportComparison, ReportComparisonItem, SnapshotHit } from '../api/types'
import { Badge, Card, EmptyState, ErrorState, SeverityBadge, Spinner, StatusBadge } from '../components/ui'

type ComparisonFilter = ComparisonKind | 'all'

const KINDS: Array<{ value: ComparisonFilter; label: string }> = [
  { value: 'all', label: 'All' },
  { value: 'added', label: 'Added' },
  { value: 'changed', label: 'Changed' },
  { value: 'removed', label: 'Removed' },
  { value: 'unchanged', label: 'Unchanged' },
]

const KIND_LABELS: Record<string, string> = {
  added: 'Added',
  changed: 'Changed',
  removed: 'Removed',
  unchanged: 'Unchanged',
}

const KIND_TONES: Record<string, string> = {
  added: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-200',
  changed: 'border-amber-500/30 bg-amber-500/10 text-amber-200',
  removed: 'border-rose-500/30 bg-rose-500/10 text-rose-200',
  unchanged: 'border-slate-700 bg-slate-800 text-slate-300',
}

function formatLocation(hit: SnapshotHit): string {
  if (typeof hit.column === 'number') return `${hit.path}:${hit.line}:${hit.column}`
  return `${hit.path}:${hit.line}`
}

function HitDetails({ label, hit }: { label: string; hit: SnapshotHit | null }) {
  if (!hit) return null
  return (
    <div className="min-w-0 rounded-lg border border-slate-800/80 p-2">
      <div className="mb-1 flex flex-wrap items-center gap-1.5 text-xs text-slate-400">
        <span className="font-medium text-slate-300">{label}</span>
        <SeverityBadge severity={hit.severity} />
        <StatusBadge status={hit.status} />
        <span>{hit.verified ? 'Evidence matched' : 'Evidence not matched'}</span>
      </div>
      <p className="break-words text-sm text-slate-200">{hit.title}</p>
      <div className="mt-1 flex flex-wrap gap-x-2 gap-y-0.5 text-xs text-slate-400">
        <span className="break-all font-mono">{hit.rule_id}</span>
        <span className="break-all">{hit.category}</span>
        <span className="break-all font-mono">{formatLocation(hit)}</span>
      </div>
    </div>
  )
}

function ComparisonItem({ item }: { item: ReportComparisonItem }) {
  const before = item.kind === 'added' ? null : item.before
  const after = item.kind === 'removed' ? null : item.after
  const showBoth = Boolean(before && after)
  return (
    <li className="min-w-0 rounded-xl border border-slate-800 p-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Badge className={KIND_TONES[item.kind]}>{KIND_LABELS[item.kind] ?? item.kind}</Badge>
        {item.kind === 'removed' && (
          <span className="text-xs text-slate-400">No longer observed at this location — not marked as fixed.</span>
        )}
      </div>
      <div className={`grid min-w-0 gap-2 ${showBoth ? 'md:grid-cols-2' : 'grid-cols-1'}`}>
        <HitDetails label="Before" hit={before} />
        <HitDetails label="After" hit={after} />
      </div>
    </li>
  )
}

export function canCompareReports(target: Report | null | undefined, baseline: Report | null | undefined): boolean {
  if (!target || !baseline) return false
  if (target.task_status !== 'completed' || baseline.task_status !== 'completed') return false
  if (!target.project_id || !baseline.project_id) return false
  if (target.project_id !== baseline.project_id) return false
  return target.id !== baseline.id && target.task_id !== baseline.task_id
}

export function ReportComparisonPanel({
  target,
  baseline,
  onClearBaseline,
}: {
  target: Report
  baseline: Report | null
  onClearBaseline: () => void
}) {
  const [kind, setKind] = useState<ComparisonFilter>('all')
  const [page, setPage] = useState(1)
  const [active, setActive] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<ReportComparison | null>(null)
  const seqRef = useRef(0)
  const abortRef = useRef<AbortController | null>(null)

  const targetReady = target.task_status === 'completed' && Boolean(target.project_id)
  const baselineUsable = canCompareReports(target, baseline)

  useEffect(() => {
    seqRef.current += 1
    abortRef.current?.abort()
    abortRef.current = null
    setActive(false)
    setLoading(false)
    setError(null)
    setResult(null)
    setKind('all')
    setPage(1)
    return () => {
      seqRef.current += 1
      abortRef.current?.abort()
      abortRef.current = null
    }
  }, [target.id, baseline?.id])

  const runCompare = async (nextKind: ComparisonFilter = kind, nextPage: number = page) => {
    if (!baseline || !canCompareReports(target, baseline)) return
    const seq = ++seqRef.current
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setActive(true)
    setLoading(true)
    setError(null)
    setResult(null)
    try {
      const response = await api.compareReport(
        target.id,
        { baseline: baseline.id, page: nextPage, page_size: 20, kind: nextKind },
        controller.signal,
      )
      if (seqRef.current !== seq) return
      setResult(response)
    } catch (err) {
      if (seqRef.current !== seq) return
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      if (seqRef.current === seq) setLoading(false)
    }
  }

  const changeKind = (next: ComparisonFilter) => {
    setKind(next)
    setPage(1)
    if (active) void runCompare(next, 1)
  }

  const changePage = (next: number) => {
    setPage(next)
    void runCompare(kind, next)
  }

  return (
    <Card title="Report comparison" className="mt-4" actions={baseline ? (
      <button type="button" className="btn-ghost" onClick={onClearBaseline}>Clear baseline</button>
    ) : undefined}>
      <div data-testid="report-comparison" className="space-y-3 text-sm">
        <p className="break-words text-xs text-slate-500">
          Matching uses rule, category, path, line and column. Changed means status, severity or evidence match (verified)
          changed. Removed means no longer observed at the same location — it is not the same as fixed.
        </p>

        {!targetReady && (
          <p className="text-sm text-slate-400">Comparison is only available for completed reports from the same project.</p>
        )}

        {targetReady && !baseline && (
          <p className="text-sm text-slate-400">
            No baseline pinned. Use <span className="font-medium text-slate-300">Pin baseline</span> on another completed report from the
            same project in History. Pinned baselines stay selected while you change History pages.
          </p>
        )}

        {baseline && targetReady && !baselineUsable && (
          <div role="status" className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-100">
            <p className="break-words">
              Pinned baseline <span className="font-mono">{baseline.id}</span> is not eligible for this report. Choose two different
              completed reports from the same project.
            </p>
          </div>
        )}

        {baselineUsable && baseline && (
          <>
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
              <span>Baseline</span>
              <span className="break-all font-mono text-slate-200">{baseline.id}</span>
              {baseline.task_id && <span className="break-all font-mono text-slate-500">{baseline.task_id}</span>}
            </div>
            <div className="flex flex-wrap items-end gap-2">
              <div className="min-w-0">
                <label className="label" htmlFor="compare-kind">Category</label>
                <select
                  id="compare-kind"
                  className="input"
                  value={kind}
                  onChange={(e) => changeKind(e.target.value as ComparisonFilter)}
                >
                  {KINDS.map((k) => (
                    <option key={k.value} value={k.value}>{k.label}</option>
                  ))}
                </select>
              </div>
              <button
                type="button"
                className="btn-primary"
                onClick={() => void runCompare(kind, page)}
                disabled={loading}
                aria-busy={loading}
              >
                Compare
              </button>
              <span className="text-xs text-slate-500">Choose Compare to start. Filtering and paging then refresh the results.</span>
            </div>
          </>
        )}

        {loading && <Spinner label="Comparing reports…" />}
        {!loading && error && <ErrorState message={error} onRetry={() => void runCompare(kind, page)} />}

        {!loading && !error && result && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-400">
              <span className="break-all font-mono">{result.report_id}</span>
              <span aria-hidden="true">vs</span>
              <span className="break-all font-mono">{result.baseline_id}</span>
            </div>

            <ul className="grid grid-cols-2 gap-2 sm:grid-cols-4" aria-label="Comparison counts">
              <li className="rounded-lg border border-slate-800 p-2">
                <p className="text-xs text-slate-400">Added</p>
                <p className="text-lg font-semibold text-emerald-200" data-testid="compare-count-added">{result.counts.added}</p>
              </li>
              <li className="rounded-lg border border-slate-800 p-2">
                <p className="text-xs text-slate-400">Changed</p>
                <p className="text-lg font-semibold text-amber-200" data-testid="compare-count-changed">{result.counts.changed}</p>
              </li>
              <li className="rounded-lg border border-slate-800 p-2">
                <p className="text-xs text-slate-400">Removed</p>
                <p className="text-lg font-semibold text-rose-200" data-testid="compare-count-removed">{result.counts.removed}</p>
              </li>
              <li className="rounded-lg border border-slate-800 p-2">
                <p className="text-xs text-slate-400">Unchanged</p>
                <p className="text-lg font-semibold text-slate-200" data-testid="compare-count-unchanged">{result.counts.unchanged}</p>
              </li>
            </ul>

            {result.warnings.length > 0 && (
              <div role="note" data-testid="compare-warnings" className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-100">
                <p className="font-medium">Warnings</p>
                <ul className="mt-1 list-disc space-y-1 pl-4">
                  {result.warnings.map((warning, index) => (
                    <li key={index} className="break-words">{warning}</li>
                  ))}
                </ul>
              </div>
            )}

            <p className="text-xs text-slate-500">
              Showing {result.items.length} of {result.total} matching items on this page.
            </p>

            {result.items.length === 0 ? (
              <EmptyState
                title="No items for this category"
                hint="The server returned no comparison items for this page and category. An empty result does not mean findings were fixed."
              />
            ) : (
              <ul className="space-y-2" aria-label="Comparison items">
                {result.items.map((item, index) => (
                  <ComparisonItem key={`${item.kind}-${item.before?.id ?? 'none'}-${item.after?.id ?? 'none'}-${index}`} item={item} />
                ))}
              </ul>
            )}

            {result.pages > 1 && (
              <nav className="flex flex-wrap items-center justify-end gap-2 text-sm" aria-label="Comparison pagination">
                <button
                  type="button"
                  className="btn-ghost"
                  disabled={result.page <= 1}
                  onClick={() => changePage(result.page - 1)}
                >
                  Previous page
                </button>
                <span className="text-slate-400" aria-live="polite">Page {result.page} / {result.pages}</span>
                <button
                  type="button"
                  className="btn-ghost"
                  disabled={result.page >= result.pages}
                  onClick={() => changePage(result.page + 1)}
                >
                  Next page
                </button>
              </nav>
            )}
          </div>
        )}
      </div>
    </Card>
  )
}
