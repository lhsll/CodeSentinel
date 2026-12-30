import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import { Card, DiffView, EmptyState, ErrorState, KeyValue, LoadingState, Pagination, StatusBadge, TableRegion } from '../components/ui'
import { useApi } from '../hooks/useApi'
import { RepairHandoffPanel } from './RepairHandoff'

const LIST_PAGE_SIZE = 20

export function RepairCenterPage() {
  const [params, setParams] = useSearchParams()
  const focus = params.get('id') ?? ''
  const taskFilter = (params.get('task') ?? '').trim()
  const [pageState, setPageState] = useState<{ task: string; page: number }>({ task: taskFilter, page: 1 })
  const page = pageState.task === taskFilter ? pageState.page : 1
  const setPage = (next: number) => setPageState({ task: taskFilter, page: Math.max(1, next) })

  const repairs = useApi(
    () => api.repairHistory({ task_id: taskFilter || undefined, page, page_size: LIST_PAGE_SIZE }),
    [page, taskFilter],
    { intervalMs: 8000, resetOnChange: true },
  )
  const detail = useApi(() => (focus ? api.getRepair(focus) : Promise.resolve(null)), [focus], { resetOnChange: true })

  const select = (id: string) => {
    const next = new URLSearchParams(params)
    next.set('id', id)
    setParams(next, { replace: true })
  }

  const clearTaskFilter = () => {
    const next = new URLSearchParams(params)
    next.delete('task')
    setParams(next, { replace: true })
    setPageState({ task: '', page: 1 })
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-semibold">Repair Center</h1>
        <p className="text-sm text-slate-400">Generated patches, isolated execution, regression tests and independent review</p>
      </header>

      <div className="grid gap-4 xl:grid-cols-5">
        <div className="min-w-0 xl:col-span-2">
          <Card title={`Repair attempts (${repairs.data?.total ?? 0})`}>
            {taskFilter && (
              <div className="mb-3 flex min-w-0 flex-wrap items-center justify-between gap-2 rounded-lg border border-sky-500/30 bg-sky-500/10 px-2.5 py-2 text-xs">
                <span className="min-w-0 break-all text-sky-100">
                  Task filter: <span className="font-mono">{taskFilter}</span>
                </span>
                <button type="button" className="btn-ghost shrink-0 text-xs" onClick={clearTaskFilter}>Clear filter</button>
              </div>
            )}
            {repairs.loading && !repairs.data && <LoadingState />}
            {repairs.error && <ErrorState message={repairs.error} onRetry={repairs.reload} />}
            {repairs.data && repairs.data.items.length === 0 && (
              taskFilter ? (
                <EmptyState
                  title="No repair attempts for this task"
                  hint="No repair attempts are recorded for the selected task, or the task has no repairs yet."
                  action={<button type="button" className="btn-ghost mt-1" onClick={clearTaskFilter}>Clear filter</button>}
                />
              ) : (
                <EmptyState title="No repair attempts yet" hint="Run an audit in 'audit + auto repair' mode or click 'Repair now' on a confirmed finding." />
              )
            )}
            {repairs.data && repairs.data.items.length > 0 && (
              <>
                <ul className="divide-y divide-slate-800/60">
                  {repairs.data.items.map((r) => (
                    <li key={r.id} className="py-2">
                      <button
                        type="button"
                        aria-pressed={focus === r.id}
                        className={`w-full min-w-0 rounded-lg px-2 py-1 text-left hover:bg-slate-800/40 ${focus === r.id ? 'bg-sky-500/10' : ''}`}
                        onClick={() => select(r.id)}
                      >
                        <div className="flex flex-wrap items-center gap-2 text-sm">
                          <StatusBadge status={r.status} />
                          <span className="font-mono text-xs text-slate-400">attempt #{r.attempt_no}</span>
                          <span className="text-xs text-slate-500">{r.strategy}</span>
                        </div>
                        <div className="mt-0.5 break-words text-xs text-slate-400">{r.finding?.rule_id} · {r.finding?.title ?? r.finding_id}</div>
                        <div className="mt-0.5 break-all font-mono text-[11px] text-slate-500" data-testid={`repair-id-${r.id}`}>{r.id}</div>
                      </button>
                    </li>
                  ))}
                </ul>
                <Pagination page={repairs.data.page || page} pages={repairs.data.pages} onPage={setPage} />
              </>
            )}
          </Card>
        </div>

        <div className="min-w-0 xl:col-span-3">
          {!focus && <Card title="Repair detail"><p className="text-sm text-slate-500">Select a repair attempt to view its patch, tests and review checks.</p></Card>}
          {focus && detail.loading && <LoadingState label="Loading repair attempt…" />}
          {focus && detail.error && <ErrorState message={detail.error} onRetry={detail.reload} />}
          {focus && !detail.loading && !detail.error && detail.data && taskFilter && detail.data.task_id !== taskFilter && (
            <p role="alert" className="text-sm text-amber-200">This repair is outside the selected task. Choose a listed attempt or clear the task filter.</p>
          )}
          {focus && !detail.loading && !detail.error && detail.data && (!taskFilter || detail.data.task_id === taskFilter) && (
            <Card title={<span className="flex flex-wrap items-center gap-2">Repair attempt <StatusBadge status={detail.data.status} /></span>}>
              <button type="button" className="btn-ghost mb-2 text-xs" onClick={detail.reload}>Refresh evidence</button>
              <KeyValue
                rows={[
                  ['Repair ID', <span className="break-all font-mono text-xs">{detail.data.id}</span>],
                  ['Attempt', `#${detail.data.attempt_no}`],
                  ['Strategy', detail.data.strategy ?? '—'],
                  ['Finding', detail.data.finding ? <Link className="link" to={`/findings?focus=${detail.data.finding.id}`}>{detail.data.finding.rule_id} — {detail.data.finding.title}</Link> : detail.data.finding_id],
                  [
                    'Task',
                    <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                      <span className="break-all font-mono text-xs">{detail.data.task_id}</span>
                      <Link className="link text-xs" to={`/audits/${encodeURIComponent(detail.data.task_id)}`}>View task history</Link>
                    </span>,
                  ],
                  ['Error', detail.data.error ?? '—'],
                  ['Worktree', detail.data.worktree_path ?? '—'],
                  ['Started', new Date(detail.data.started_at).toLocaleString()],
                  ['Finished', detail.data.finished_at ? new Date(detail.data.finished_at).toLocaleString() : '—'],
                ]}
              />
              <RepairHandoffPanel repair={detail.data} selectedId={focus} />
              {detail.data.patches.map((p) => (
                <div key={p.id} className="mt-4">
                  <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Patch ({p.generator}, +{p.lines_added} −{p.lines_removed}, applied: {String(p.applied)})</h4>
                  <DiffView diff={p.content} />
                </div>
              ))}
              {detail.data.tests.length > 0 && (
                <div className="mt-4">
                  <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Test runs</h4>
                  <TableRegion label="Test runs">
                    <table className="w-full">
                      <caption className="sr-only">Test runs</caption>
                      <thead>
                        <tr className="border-b border-slate-800">
                          <th scope="col" className="th">Kind</th>
                          <th scope="col" className="th">Status</th>
                          <th scope="col" className="th">Passed</th>
                          <th scope="col" className="th">Failed</th>
                          <th scope="col" className="th">Errors</th>
                          <th scope="col" className="th">Duration</th>
                        </tr>
                      </thead>
                      <tbody>
                        {detail.data.tests.map((t) => (
                          <tr key={t.id} className="border-b border-slate-800/60">
                            <td className="td">{t.kind}</td>
                            <td className="td"><StatusBadge status={t.status} /></td>
                            <td className="td">{t.passed}</td>
                            <td className="td">{t.failed}</td>
                            <td className="td">{t.errors}</td>
                            <td className="td">{t.duration_ms} ms</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </TableRegion>
                </div>
              )}
              {detail.data.review && Object.keys(detail.data.review).length > 0 && (
                <div className="mt-4">
                  <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Independent review: {detail.data.review.verdict ?? '—'}</h4>
                  {detail.data.review.reasons && detail.data.review.reasons.length > 0 && (
                    <ul className="mb-2 list-disc pl-5 text-xs text-rose-300">
                      {detail.data.review.reasons.map((r, i) => <li key={i}>{r}</li>)}
                    </ul>
                  )}
                  {detail.data.review.checks && (
                    <div className="grid grid-cols-1 gap-1 text-xs sm:grid-cols-2">
                      {Object.entries(detail.data.review.checks).map(([k, v]) => (
                        <div key={k} className="flex items-center gap-2">
                          <span aria-hidden="true" className={v ? 'text-emerald-400' : 'text-rose-400'}>{v ? '✓' : '✗'}</span>
                          <span className="sr-only">{v ? 'passed' : 'failed'}</span>
                          <span className="text-slate-300">{k.replace(/_/g, ' ')}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </Card>
          )}
        </div>
      </div>
    </div>
  )
}
