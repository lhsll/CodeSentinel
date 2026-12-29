import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import type { Report } from '../api/types'
import { Card, EmptyState, ErrorState, KeyValue, LoadingState, Pagination, StatusBadge } from '../components/ui'
import { useApi } from '../hooks/useApi'
import { renderMarkdown } from '../lib/markdown'
import { ReportComparisonPanel, canCompareReports } from './ReportComparison'

export function ReportsPage() {
  const [params, setParams] = useSearchParams()
  const taskFilter = params.get('task') ?? ''
  const reportId = params.get('id') ?? ''
  const [historyPage, setHistoryPage] = useState(1)
  const [baseline, setBaseline] = useState<Report | null>(null)
  const [defaultSelectedId, setDefaultSelectedId] = useState('')
  const reports = useApi(() => api.listReports(historyPage), [historyPage], { intervalMs: 15000, resetOnChange: true })
  const byTask = useApi(() => (taskFilter ? api.getReportByTask(taskFilter) : Promise.resolve(null)), [taskFilter], { resetOnChange: true })
  const selectedId = reportId || (taskFilter ? (byTask.data?.id ?? '') : (defaultSelectedId || (reports.data?.items[0]?.id ?? '')))
  const detail = useApi(() => (selectedId ? api.getReport(selectedId) : Promise.resolve(null)), [selectedId], { resetOnChange: true })

  useEffect(() => {
    if (reportId || taskFilter || defaultSelectedId) return
    const first = reports.data?.items[0]?.id
    if (first) setDefaultSelectedId(first)
  }, [reportId, taskFilter, defaultSelectedId, reports.data])

  const select = (id: string) => {
    const next = new URLSearchParams(params)
    next.delete('task')
    next.set('id', id)
    setParams(next, { replace: true })
    setBaseline((current) => (current && current.id === id ? null : current))
  }

  const toggleBaseline = (report: Report) => {
    setBaseline((current) => (current && current.id === report.id ? null : report))
  }

  const html = useMemo(() => {
    const md = detail.data?.markdown
    if (!md) return ''
    return renderMarkdown(md, true)
  }, [detail.data?.markdown])

  const taskLookupPending = Boolean(taskFilter) && byTask.loading && !byTask.data
  const showSelectPrompt = !selectedId && !taskFilter && !(reports.loading && !reports.data)

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-semibold">Reports</h1>
        <p className="text-sm text-slate-400">Historical audit reports with evidence, repair diffs and workflow trace</p>
      </header>

      <div className="grid gap-4 xl:grid-cols-4">
        <div className="min-w-0 xl:col-span-1">
          <Card title="History">
            {reports.loading && !reports.data && <LoadingState />}
            {reports.error && <ErrorState message={reports.error} onRetry={reports.reload} />}
            {reports.data && reports.data.items.length === 0 && <EmptyState title="No reports yet" hint="Reports are generated at the end of every audit." />}
            {reports.data && reports.data.items.length > 0 && (
              <>
                <ul className="divide-y divide-slate-800/60">
                  {reports.data.items.map((r) => {
                    const pinned = baseline?.id === r.id
                    const canPin = Boolean(detail.data) && canCompareReports(detail.data, r)
                    return (
                      <li key={r.id} className="py-2">
                        <div className="flex min-w-0 flex-wrap items-start gap-2">
                          <button
                            type="button"
                            aria-pressed={selectedId === r.id}
                            data-testid={`report-select-${r.id}`}
                            className={`min-w-0 flex-1 rounded-lg px-2 py-1 text-left hover:bg-slate-800/40 ${selectedId === r.id ? 'bg-sky-500/10' : ''}`}
                            onClick={() => select(r.id)}
                          >
                            <div className="break-words text-sm text-slate-200">{r.project_name ?? r.task_id}</div>
                            <div className="break-all font-mono text-[11px] text-slate-500">{r.task_id}</div>
                            <div className="mt-1 flex flex-wrap gap-1 text-[11px] text-slate-400">
                              <span>{r.summary.total_findings ?? 0} findings</span>
                              {r.summary.degraded && <StatusBadge status="degraded" />}
                            </div>
                          </button>
                          {canPin && (
                            <button
                              type="button"
                              className="btn-ghost shrink-0 text-xs"
                              aria-pressed={pinned}
                              data-testid={`report-baseline-${r.id}`}
                              onClick={() => toggleBaseline(r)}
                            >
                              {pinned ? 'Unpin baseline' : 'Pin baseline'}
                            </button>
                          )}
                        </div>
                      </li>
                    )
                  })}
                </ul>
                <Pagination page={reports.data.page} pages={reports.data.pages} onPage={setHistoryPage} />
              </>
            )}
          </Card>
        </div>

        <div className="min-w-0 xl:col-span-3">
          {byTask.error && taskFilter && <ErrorState message={byTask.error} onRetry={byTask.reload} />}
          {taskLookupPending && <LoadingState label="Loading report for task…" />}
          {showSelectPrompt && !byTask.error && <Card><p className="text-sm text-slate-500">Select a report.</p></Card>}
          {selectedId && detail.loading && !detail.data && <LoadingState label="Loading report…" />}
          {selectedId && detail.error && !detail.data && <ErrorState message={detail.error} onRetry={detail.reload} />}
          {detail.data && (
            <>
              <Card
                title={`Report ${detail.data.id}`}
                actions={
                  <>
                    <a className="btn-primary" href={api.exportUrl(detail.data.id, 'markdown')} download={`codesentinel-report-${detail.data.id}.md`} aria-label="Download report as Markdown">Download Markdown</a>
                    <a className="btn-ghost" href={api.exportUrl(detail.data.id, 'json')} download={`codesentinel-report-${detail.data.id}.json`} aria-label="Download report as JSON">Download JSON</a>
                  </>
                }
              >
                <KeyValue
                  rows={[
                    ['Task', <span className="font-mono">{detail.data.task_id}</span>],
                    ['Generated', new Date(detail.data.created_at).toLocaleString()],
                    ['Total findings', detail.data.summary.total_findings ?? 0],
                    ['By severity', Object.entries(detail.data.summary.by_severity ?? {}).map(([k, v]) => `${k}:${v}`).join(' ') || '—'],
                    ['Evidence matched', detail.data.summary.verified ?? 0],
                    ['Fixed & verified', detail.data.summary.verified_fixed ?? 0],
                    ['Repairs', detail.data.summary.repairs ? `${detail.data.summary.repairs.attempts} attempt(s), ${detail.data.summary.repairs.succeeded} succeeded` : '—'],
                    ['Degraded', String(Boolean(detail.data.summary.degraded))],
                  ]}
                />
                {detail.data.task_status === 'completed' && (
                  <div className="mt-3 space-y-2">
                    <a
                      className="btn-ghost"
                      href={api.exportUrl(detail.data.id, 'summary')}
                      download="codesentinel-summary.json"
                      aria-label="Download counts only"
                      aria-describedby="summary-export-note"
                    >
                      Download counts only
                    </a>
                    <p id="summary-export-note" className="break-words text-xs text-slate-500">
                      Download fixed summary counts only: no code, file paths, or finding IDs. Full reports remain private. Do not publish comparisons.
                    </p>
                  </div>
                )}
              </Card>
              <ReportComparisonPanel key={`${detail.data.id}/${baseline?.id ?? ''}`} target={detail.data} baseline={baseline} onClearBaseline={() => setBaseline(null)} />
              <Card title="Rendered report" className="mt-4">
                {html ? (
                  <div className="report-md max-w-none text-sm leading-relaxed text-slate-200" dangerouslySetInnerHTML={{ __html: html }} />
                ) : (
                  <p className="text-sm text-slate-500">No markdown content.</p>
                )}
              </Card>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
