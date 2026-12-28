import { useCallback, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../api/client'
import type { AuditTask, TaskEvent } from '../api/types'
import { Card, EmptyState, ErrorState, KeyValue, LoadingState, SeverityBadge, StatusBadge, TableRegion } from '../components/ui'
import { useApi } from '../hooks/useApi'
import { useTaskSocket } from '../hooks/useTaskSocket'

const STAGE_ORDER = [
  'initialize', 'project_discovery', 'project_understanding', 'static_analysis', 'ai_audit',
  'finding_validation', 'finding_deduplication', 'severity_assessment', 'repair_planning',
  'patch_generation', 'patch_validation', 'isolated_execution', 'regression_testing',
  'independent_review', 'final_reporting',
]

function stageLabel(key: string): string {
  return key.split('#')[0].replace(/_/g, ' ')
}

export function AuditCenterPage() {
  const { taskId } = useParams()
  if (taskId) return <AuditDetail taskId={taskId} />
  return <AuditList />
}

function AuditList() {
  const navigate = useNavigate()
  const [path, setPath] = useState('')
  const [mode, setMode] = useState<'audit' | 'audit_fix'>('audit')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const audits = useApi(() => api.listAudits({ page_size: 50 }), [], { intervalMs: 10000 })

  const create = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!path.trim()) {
      setError('Enter a project path on the server filesystem.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const task = await api.createAudit({ path: path.trim(), mode, start: true })
      navigate(`/audits/${task.id}`)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-semibold">Audit Center</h1>
        <p className="text-sm text-slate-400">Run audits and watch the workflow progress in real time</p>
      </header>
      <Card title="New audit">
        <form onSubmit={create} className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="flex-1">
            <label className="label" htmlFor="ac-path">Project path</label>
            <input
              id="ac-path"
              className="input"
              placeholder="/path/to/project"
              value={path}
              onChange={(e) => setPath(e.target.value)}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? 'ac-path-error' : undefined}
            />
          </div>
          <div>
            <label className="label" htmlFor="ac-mode">Mode</label>
            <select id="ac-mode" className="input" value={mode} onChange={(e) => setMode(e.target.value as 'audit' | 'audit_fix')}>
              <option value="audit">Audit only</option>
              <option value="audit_fix">Audit + auto repair</option>
            </select>
          </div>
          <button className="btn-primary" type="submit" disabled={busy}>{busy ? 'Starting…' : 'Start'}</button>
        </form>
        {error && <p id="ac-path-error" className="mt-2 text-sm text-rose-300" role="alert">{error}</p>}
      </Card>
      <Card title="Audits">
        {audits.loading && !audits.data && <LoadingState />}
        {audits.error && <ErrorState message={audits.error} onRetry={audits.reload} />}
        {audits.data && audits.data.items.length === 0 && <EmptyState title="No audits yet" />}
        {audits.data && audits.data.items.length > 0 && (
          <TableRegion label="Audits">
            <table className="w-full">
              <caption className="sr-only">Audits</caption>
              <thead>
                <tr className="border-b border-slate-800">
                  <th scope="col" className="th">Task</th>
                  <th scope="col" className="th">Project</th>
                  <th scope="col" className="th">Mode</th>
                  <th scope="col" className="th">Status</th>
                  <th scope="col" className="th">Current stage</th>
                  <th scope="col" className="th">Created</th>
                </tr>
              </thead>
              <tbody>
                {audits.data.items.map((a) => (
                  <tr key={a.id} className="border-b border-slate-800/60 hover:bg-slate-800/30">
                    <td className="td"><Link className="link font-mono text-xs" to={`/audits/${a.id}`}>{a.id}</Link></td>
                    <td className="td font-mono text-xs">{a.project_id}</td>
                    <td className="td">{a.mode}</td>
                    <td className="td"><StatusBadge status={a.status} /></td>
                    <td className="td text-xs text-slate-400">{a.current_stage ? stageLabel(a.current_stage) : '—'}</td>
                    <td className="td text-xs text-slate-400">{new Date(a.created_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableRegion>
        )}
      </Card>
    </div>
  )
}

function AuditDetail({ taskId }: { taskId: string }) {
  const [actionError, setActionError] = useState<string | null>(null)
  const [resuming, setResuming] = useState(false)
  const audit = useApi(() => api.getAudit(taskId), [taskId], { intervalMs: 4000, resetOnChange: true })
  const findings = useApi(() => api.getAuditFindings(taskId), [taskId], { intervalMs: 8000, resetOnChange: true })
  const backlog = useApi(() => api.getAuditEvents(taskId), [taskId], { resetOnChange: true })
  const onEvent = useCallback((_event: TaskEvent) => {
    audit.reload()
    findings.reload()
  }, [audit, findings])
  const socket = useTaskSocket(taskId, onEvent)

  const events = useMemo(() => {
    const merged = new Map<string, TaskEvent>()
    for (const e of backlog.data?.items ?? []) merged.set(`${e.id}-${e.ts}`, e)
    for (const e of socket.events) merged.set(`${e.id}-${e.ts}`, e)
    return [...merged.values()].sort((a, b) => (a.id ?? 0) - (b.id ?? 0)).slice(-200)
  }, [backlog.data, socket.events])

  const resume = async () => {
    setResuming(true)
    setActionError(null)
    try {
      await api.resumeAudit(taskId)
      audit.reload()
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      setResuming(false)
    }
  }

  if (audit.loading && !audit.data) return <LoadingState label="Loading audit…" />
  if (audit.error && !audit.data) return <ErrorState message={audit.error} onRetry={audit.reload} />
  if (!audit.data) return <EmptyState title="Audit not found" />
  const task: AuditTask = audit.data
  const stages = task.workflow?.stages ?? []
  const stageMap = new Map(stages.map((s) => [s.key, s]))
  const roundKeys = stages.map((s) => s.key).filter((k) => k.includes('#r')).sort()
  const orderedKeys = [...STAGE_ORDER, ...roundKeys.filter((k) => !STAGE_ORDER.includes(k))]
  const done = stages.filter((s) => s.status === 'succeeded' || s.status === 'skipped').length
  const progress = stages.length ? Math.round((done / Math.max(stages.length, STAGE_ORDER.length)) * 100) : 0
  const running = task.status === 'running' || task.status === 'pending'

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Audit <span className="font-mono text-base text-slate-300">{task.id}</span></h1>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-slate-400">
            <StatusBadge status={task.status} />
            <span>mode: {task.mode}</span>
            {task.workflow?.degraded && <StatusBadge status="degraded" />}
            <span className={`inline-flex items-center gap-1 text-xs ${socket.connected ? 'text-emerald-400' : 'text-slate-500'}`} role="status" aria-live="polite">
              <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${socket.connected ? 'bg-emerald-400' : 'bg-slate-600'}`} />
              {socket.connected ? 'live' : 'polling (live stream unavailable)'}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {(task.status === 'paused' || task.status === 'failed') && (
            <button type="button" className="btn-primary" onClick={resume} disabled={resuming}>{resuming ? 'Resuming…' : 'Resume'}</button>
          )}
          {task.status === 'completed' && (
            <Link className="btn-primary" to={`/reports?task=${task.id}`}>View report</Link>
          )}
          <Link className="btn-ghost" to={`/findings?task=${task.id}`}>Findings ({task.finding_counts?.total ?? 0})</Link>
        </div>
      </header>
      {audit.error && <ErrorState message={audit.error} onRetry={audit.reload} />}
      {actionError && <ErrorState message={actionError} />}
      {task.error && <ErrorState message={`Task error: ${task.error}`} />}

      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Workflow" className="min-w-0 lg:col-span-2">
          <div
            className="mb-3 h-2 w-full overflow-hidden rounded-full bg-slate-800"
            role="progressbar"
            aria-label="Workflow progress"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={progress}
          >
            <div className={`h-full rounded-full transition-all ${task.status === 'failed' ? 'bg-rose-500' : 'bg-sky-500'}`} style={{ width: `${progress}%` }} />
          </div>
          <ol className="space-y-1.5" aria-label="Workflow stages">
            {orderedKeys.map((key) => {
              const st = stageMap.get(key)
              const status = st?.status ?? (running && key === task.workflow?.current_stage ? 'running' : 'pending')
              const isActive = task.workflow?.current_stage === key && running
              return (
                <li key={key} className={`flex flex-wrap items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-sm ${isActive ? 'bg-sky-500/10' : ''}`}>
                  <span className="flex items-center gap-2">
                    <span className="w-5 text-right font-mono text-[11px] text-slate-500">{orderedKeys.indexOf(key) + 1}</span>
                    <span className={st ? 'text-slate-200' : 'text-slate-500'}>{stageLabel(key)}</span>
                    {key.includes('#r') && <span className="rounded bg-slate-800 px-1 text-[10px] text-slate-400">{key.split('#')[1]}</span>}
                  </span>
                  <span className="flex items-center gap-2">
                    {st?.error && <span className="max-w-[280px] truncate text-xs text-rose-300" title={st.error}>{st.error}</span>}
                    {st?.duration_ms != null && <span className="text-[11px] text-slate-500">{st.duration_ms} ms</span>}
                    <StatusBadge status={status} />
                  </span>
                </li>
              )
            })}
          </ol>
        </Card>

        <div className="min-w-0 space-y-4">
          <Card title="Summary">
            <KeyValue
              rows={[
                ['Findings', task.finding_counts?.total ?? 0],
                ['By severity', Object.entries(task.finding_counts?.by_severity ?? {}).map(([k, v]) => `${k}:${v}`).join(' ') || '—'],
                ['By status', Object.entries(task.finding_counts?.by_status ?? {}).map(([k, v]) => `${k}:${v}`).join(' ') || '—'],
                ['Started', task.started_at ? new Date(task.started_at).toLocaleTimeString() : '—'],
                ['Finished', task.finished_at ? new Date(task.finished_at).toLocaleTimeString() : '—'],
                ['Notes', (task.summary?.notes as string[] | undefined)?.join(' ') || '—'],
              ]}
            />
          </Card>
          <Card title="Findings snapshot">
            {findings.loading && !findings.data && <LoadingState />}
            {findings.error && <ErrorState message={findings.error} onRetry={findings.reload} />}
            {findings.data && findings.data.items.length === 0 && <p className="text-sm text-slate-500">No findings yet.</p>}
            <ul className="max-h-72 space-y-1 overflow-auto text-sm">
              {(findings.data?.items ?? []).slice(0, 30).map((f) => (
                <li key={f.id} className="flex items-center gap-2">
                  <SeverityBadge severity={f.severity} />
                  <Link className="link truncate" to={`/findings?focus=${f.id}`}>{f.title}</Link>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>

      <Card title={`Live event log (${events.length})`}>
        {backlog.error && <ErrorState message={backlog.error} onRetry={backlog.reload} />}
        {events.length === 0 ? (
          <p className="text-sm text-slate-500">Waiting for events…</p>
        ) : (
          <div className="max-h-80 space-y-1 overflow-auto font-mono text-xs">
            {events.slice(-120).map((e, i) => (
              <div key={`${e.id}-${i}`} className="flex gap-2">
                <span className="shrink-0 text-slate-500">{new Date(e.ts).toLocaleTimeString()}</span>
                <span className="shrink-0 text-sky-400">{e.type}</span>
                <span className="truncate text-slate-400">{JSON.stringify(e.payload)}</span>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  )
}
