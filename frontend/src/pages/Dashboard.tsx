import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import { BarChart, Card, EmptyState, ErrorState, LoadingState, StatCard, StatusBadge, SeverityBadge, TableRegion } from '../components/ui'
import { useApi } from '../hooks/useApi'

export function DashboardPage() {
  const navigate = useNavigate()
  const health = useApi(() => api.health(), [], { intervalMs: 30000 })
  const projects = useApi(() => api.listProjects(1), [])
  const audits = useApi(() => api.listAudits({ page_size: 10 }), [], { intervalMs: 15000 })
  const findings = useApi(() => api.listFindings({ page_size: 200 }), [], { intervalMs: 15000 })

  const [path, setPath] = useState('')
  const [mode, setMode] = useState<'audit' | 'audit_fix'>('audit')
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)

  const startAudit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!path.trim()) {
      setFormError('Enter a project path on the server filesystem.')
      return
    }
    setBusy(true)
    setFormError(null)
    try {
      const task = await api.createAudit({ path: path.trim(), mode, start: true })
      navigate(`/audits/${task.id}`)
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const severityCounts: Record<string, number> = { P0: 0, P1: 0, P2: 0, P3: 0, P4: 0 }
  for (const f of findings.data?.items ?? []) {
    severityCounts[f.severity] = (severityCounts[f.severity] ?? 0) + 1
  }
  const trend = (audits.data?.items ?? []).filter(a => a.status === 'completed' && typeof a.summary?.total_findings === 'number').reverse()
  const peak = Math.max(1, ...trend.map(t => Number(t.summary.total_findings)))
  const fixedCount = (findings.data?.items ?? []).filter((f) => f.status === 'fixed' || f.status === 'verified').length

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Dashboard</h1>
          <p className="text-sm text-slate-400">Code correctness, performance, quality &amp; repair overview</p>
        </div>
        {health.data && (
          <div className="text-xs text-slate-400">
            API <span className={health.data.status === 'ok' ? 'text-emerald-400' : 'text-amber-400'}>{health.data.status}</span> · v{health.data.version} · db {health.data.database}
            {health.data.providers_available.length === 0 && ' · no model provider (static-only mode)'}
          </div>
        )}
      </header>

      {health.error && <ErrorState message={health.error} onRetry={health.reload} />}

      <Card title="Start a new audit">
        <form onSubmit={startAudit} className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="flex-1">
            <label className="label" htmlFor="audit-path">Project path</label>
            <input
              id="audit-path"
              name="path"
              className="input"
              placeholder="/path/to/project"
              value={path}
              onChange={(e) => setPath(e.target.value)}
              aria-invalid={formError ? true : undefined}
              aria-describedby={formError ? 'audit-path-error' : undefined}
            />
          </div>
          <div>
            <label className="label" htmlFor="audit-mode">Mode</label>
            <select id="audit-mode" className="input" value={mode} onChange={(e) => setMode(e.target.value as 'audit' | 'audit_fix')}>
              <option value="audit">Audit only</option>
              <option value="audit_fix">Audit + auto repair</option>
            </select>
          </div>
          <button className="btn-primary" type="submit" disabled={busy}>{busy ? 'Starting…' : 'Run audit'}</button>
        </form>
        {formError && <p id="audit-path-error" className="mt-2 text-sm text-rose-300" role="alert">{formError}</p>}
      </Card>

      {projects.error && <ErrorState message={`Projects: ${projects.error}`} onRetry={projects.reload} />}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard label="Projects" value={projects.data?.total ?? '—'} hint="registered repositories" />
        <StatCard label="Audit tasks" value={audits.data?.total ?? '—'} hint="all time" />
        <StatCard label="Findings" value={findings.data?.total ?? '—'} hint="across all audits" tone="text-amber-300" />
        <StatCard label="Fixed / verified" value={fixedCount} hint="latest 200 findings" tone="text-emerald-300" />
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Findings by severity">
          <BarChart data={severityCounts} order={['P0', 'P1', 'P2', 'P3', 'P4']} />
        </Card>
        {trend.length > 0 && <Card title="Findings trend · recent completed audits">
        <ol className="flex gap-2 overflow-auto" aria-label="Finding totals in chronological order">
          {trend.map(a => <li key={a.id} className="min-w-14 flex-1">
            <Link to={`/audits/${a.id}`} title={a.id} className="flex h-24 items-center justify-end flex-col rounded text-xs hover:bg-slate-800">
              <strong>{Number(a.summary.total_findings)}</strong>
              <span aria-hidden="true" className="my-1 w-5 rounded-t-sm bg-cyan-400" style={{height: `${58 * Number(a.summary.total_findings) / peak + 1}px`}} />
              <time className="text-slate-400" dateTime={a.created_at}>{new Date(a.created_at).toLocaleDateString(undefined,{ month:'short', day:'numeric' })}</time>
            </Link>
          </li>)}
        </ol>
      </Card>}

      <Card title="Recent audits" actions={<Link className="link text-sm" to="/audits">View all</Link>}>
          {audits.loading && !audits.data && <LoadingState />}
          {audits.error && <ErrorState message={audits.error} onRetry={audits.reload} />}
          {audits.data && audits.data.items.length === 0 && <EmptyState title="No audits yet" hint="Run your first audit above or register a project." />}
          {audits.data && audits.data.items.length > 0 && (
            <TableRegion label="Recent audits">
              <table className="w-full">
                <caption className="sr-only">Recent audits</caption>
                <thead>
                  <tr className="border-b border-slate-800">
                    <th scope="col" className="th">Task</th>
                    <th scope="col" className="th">Mode</th>
                    <th scope="col" className="th">Status</th>
                    <th scope="col" className="th">Created</th>
                  </tr>
                </thead>
                <tbody>
                  {audits.data.items.map((a) => (
                    <tr key={a.id} className="border-b border-slate-800/60 hover:bg-slate-800/30">
                      <td className="td"><Link className="link font-mono text-xs" to={`/audits/${a.id}`}>{a.id}</Link></td>
                      <td className="td">{a.mode}</td>
                      <td className="td"><StatusBadge status={a.status} /></td>
                      <td className="td text-xs text-slate-400">{new Date(a.created_at).toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </TableRegion>
          )}
        </Card>
      </div>

      <Card title="Latest findings">
        {findings.loading && !findings.data && <LoadingState />}
        {findings.error && <ErrorState message={findings.error} onRetry={findings.reload} />}
        {findings.data && findings.data.items.length === 0 && <EmptyState title="No findings recorded yet" />}
        {findings.data && findings.data.items.length > 0 && (
          <ul className="divide-y divide-slate-800/60">
            {findings.data.items.slice(0, 8).map((f) => (
              <li key={f.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
                <SeverityBadge severity={f.severity} />
                <Link className="link" to={`/findings?focus=${f.id}`}>{f.title}</Link>
                <span className="font-mono text-xs text-slate-500">{f.location.path}:{f.location.line}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  )
}
