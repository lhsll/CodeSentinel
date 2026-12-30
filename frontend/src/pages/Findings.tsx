import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import type { Finding } from '../api/types'
import { Badge, Card, CodeBlock, DiffView, EmptyState, ErrorState, KeyValue, LoadingState, SeverityBadge, StatusBadge, TableRegion } from '../components/ui'
import { useApi } from '../hooks/useApi'

const SEVERITIES = ['', 'P0', 'P1', 'P2', 'P3', 'P4']
const CATEGORIES = ['', 'bug', 'security', 'performance', 'quality', 'architecture', 'dependency', 'type']
const STATUSES = ['', 'detected', 'confirmed', 'fix_planned', 'fixed', 'verified', 'failed', 'unresolved', 'suppressed']

export function FindingsPage() {
  const [params, setParams] = useSearchParams()
  const taskFilter = params.get('task') ?? ''
  const focus = params.get('focus') ?? ''
  const [severity, setSeverity] = useState('')
  const [category, setCategory] = useState('')
  const [status, setStatus] = useState('')
  const [search, setSearch] = useState('')
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionMessage, setActionMessage] = useState<string | null>(null)
  // Repairs are tracked per finding so a repair started on A stays disabled when A is selected
  // again, and the same finding can never have two repair requests running at once.
  const [repairingIds, setRepairingIds] = useState<string[]>([])
  const repairingRef = useRef<Set<string>>(new Set())
  // Actions resolve asynchronously; their banner and busy state belong to the selection that
  // started them and must not appear on a finding selected in the meantime. The token also drops
  // a late banner when the user leaves a finding and comes back to it (A -> B -> A).
  const focusRef = useRef(focus)
  focusRef.current = focus
  const selectionRef = useRef(0)

  const list = useApi(
    () => api.listFindings({ task_id: taskFilter, severity, category, status, search, page_size: 100 }),
    [taskFilter, severity, category, status, search],
    { resetOnChange: true },
  )
  const detail = useApi(() => (focus ? api.getFinding(focus) : Promise.resolve(null)), [focus], { resetOnChange: true })

  useEffect(() => {
    selectionRef.current += 1
    setActionError(null)
    setActionMessage(null)
  }, [focus])

  const trackRepairing = (id: string, active: boolean) => {
    if (active) repairingRef.current.add(id)
    else repairingRef.current.delete(id)
    setRepairingIds([...repairingRef.current])
  }

  const select = (id: string) => {
    const next = new URLSearchParams(params)
    next.set('focus', id)
    setParams(next, { replace: true })
  }

  const clearTaskFilter = () => {
    const next = new URLSearchParams(params)
    next.delete('task')
    setParams(next, { replace: true })
  }

  const runAction = async (action: () => Promise<unknown>, okMessage: string) => {
    const origin = focusRef.current
    const token = selectionRef.current
    setActionError(null)
    setActionMessage(null)
    try {
      await action()
      list.reload()
      if (focusRef.current !== origin || selectionRef.current !== token) return
      setActionMessage(okMessage)
      detail.reload()
    } catch (err) {
      if (focusRef.current !== origin || selectionRef.current !== token) return
      setActionError(err instanceof Error ? err.message : String(err))
    }
  }

  const repair = async () => {
    if (!focus) return
    const origin = focus
    if (repairingRef.current.has(origin)) return
    const token = selectionRef.current
    trackRepairing(origin, true)
    setActionError(null)
    setActionMessage(null)
    try {
      const result = await api.repairFinding(origin)
      const outcome = result.outcome as { status: string; message: string; verified: boolean }
      list.reload()
      if (focusRef.current !== origin || selectionRef.current !== token) return
      setActionMessage(`Repair ${outcome.status}${outcome.verified ? ' (verified by tests)' : ''}: ${outcome.message}`)
      detail.reload()
    } catch (err) {
      if (focusRef.current !== origin || selectionRef.current !== token) return
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      trackRepairing(origin, false)
    }
  }

  const finding: Finding | null | undefined = detail.data

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Findings</h1>
          <p className="text-sm text-slate-400">Code quality, correctness and performance findings with evidence, root cause and repair status</p>
        </div>
        {taskFilter && (
          <button type="button" className="btn-ghost" onClick={clearTaskFilter} aria-label="Clear task filter">
            Task filter: <span className="font-mono">{taskFilter}</span> ✕
          </button>
        )}
      </header>

      <Card>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div>
            <label className="label" htmlFor="f-sev">Severity</label>
            <select id="f-sev" className="input" value={severity} onChange={(e) => setSeverity(e.target.value)}>
              {SEVERITIES.map((s) => <option key={s} value={s}>{s || 'All'}</option>)}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="f-cat">Category</label>
            <select id="f-cat" className="input" value={category} onChange={(e) => setCategory(e.target.value)}>
              {CATEGORIES.map((s) => <option key={s} value={s}>{s || 'All'}</option>)}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="f-status">Status</label>
            <select id="f-status" className="input" value={status} onChange={(e) => setStatus(e.target.value)}>
              {STATUSES.map((s) => <option key={s} value={s}>{s || 'All'}</option>)}
            </select>
          </div>
          <div>
            <label className="label" htmlFor="f-search">Search</label>
            <input id="f-search" type="search" className="input" placeholder="title, message, path" value={search} onChange={(e) => setSearch(e.target.value)} />
          </div>
        </div>
      </Card>

      <div className="grid gap-4 xl:grid-cols-5">
        <div className="min-w-0 xl:col-span-3">
          <Card title={`Results (${list.data?.total ?? 0})`}>
            {list.loading && !list.data && <LoadingState />}
            {list.error && <ErrorState message={list.error} onRetry={list.reload} />}
            {list.data && list.data.items.length === 0 && <EmptyState title="No findings match these filters" />}
            {list.data && list.data.items.length > 0 && (
              <TableRegion label="Findings results">
                <table className="w-full">
                  <caption className="sr-only">Findings results</caption>
                  <thead>
                    <tr className="border-b border-slate-800">
                      <th scope="col" className="th">Severity</th>
                      <th scope="col" className="th">Rule</th>
                      <th scope="col" className="th">Title</th>
                      <th scope="col" className="th">Location</th>
                      <th scope="col" className="th">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.data.items.map((f) => (
                      <tr
                        key={f.id}
                        onClick={() => select(f.id)}
                        className={`cursor-pointer border-b border-slate-800/60 hover:bg-slate-800/40 ${focus === f.id ? 'bg-sky-500/10' : ''}`}
                      >
                        <td className="td"><SeverityBadge severity={f.severity} /></td>
                        <td className="td font-mono text-xs">{f.rule_id}</td>
                        <td className="td">
                          <button
                            type="button"
                            className="link text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-400"
                            aria-pressed={focus === f.id}
                            onClick={(e) => {
                              e.stopPropagation()
                              select(f.id)
                            }}
                          >
                            {f.title}
                          </button>
                          {f.model_proposed && <Badge className="mt-1 border-violet-500/30 bg-violet-500/10 text-violet-300">model</Badge>}
                        </td>
                        <td className="td font-mono text-xs text-slate-400">{f.location.path}:{f.location.line}</td>
                        <td className="td"><StatusBadge status={f.status} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableRegion>
            )}
          </Card>
        </div>

        <div className="min-w-0 xl:col-span-2">
          {!focus && <Card title="Finding detail"><p className="text-sm text-slate-500">Select a finding to inspect evidence, history and repairs.</p></Card>}
          {focus && detail.loading && !finding && <LoadingState label="Loading finding…" />}
          {focus && detail.error && !finding && <ErrorState message={detail.error} onRetry={detail.reload} />}
          {finding && (
            <Card
              title={<span className="flex items-center gap-2"><SeverityBadge severity={finding.severity} /><span>{finding.rule_id}</span></span>}
              actions={<StatusBadge status={finding.status} />}
            >
              <h3 className="text-base font-semibold">{finding.title}</h3>
              <p className="mt-1 font-mono text-xs text-slate-400">{finding.location.path}:{finding.location.line}</p>
              {actionError && <div className="mt-3 rounded-lg border border-rose-700/50 bg-rose-950/30 p-2 text-sm text-rose-200" role="alert">{actionError}</div>}
              {actionMessage && <div className="mt-3 rounded-lg border border-emerald-700/50 bg-emerald-950/30 p-2 text-sm text-emerald-200" role="status">{actionMessage}</div>}
              <div className="mt-3 flex flex-wrap gap-2">
                {finding.status === 'detected' && (
                  <button type="button" className="btn-primary" onClick={() => runAction(() => api.updateFindingStatus(finding.id, 'confirmed', 'confirmed by reviewer'), 'Finding confirmed')}>Confirm</button>
                )}
                {['confirmed', 'fix_planned', 'failed', 'unresolved'].includes(finding.status) && (
                  <button type="button" className="btn-primary" onClick={repair} disabled={repairingIds.includes(finding.id)}>{repairingIds.includes(finding.id) ? 'Repairing…' : 'Repair now'}</button>
                )}
                {!['suppressed', 'verified'].includes(finding.status) && (
                  <button type="button" className="btn-ghost" onClick={() => runAction(() => api.suppressFinding(finding.id, 'suppressed from web UI'), 'Finding suppressed')}>Suppress</button>
                )}
              </div>
              <div className="mt-4 space-y-3 text-sm">
                <p className="text-slate-200">{finding.message}</p>
                {finding.snippet && <CodeBlock code={finding.snippet} />}
                <KeyValue
                  rows={[
                    ['Category', finding.category],
                    ['Confidence', `${typeof finding.confidence === 'number' ? finding.confidence.toFixed(2) : '—'} · ${finding.verified ? 'static evidence checked' : 'needs confirmation'}`],
                    ['Source', finding.source],
                    ['Validation', finding.validation_method],
                    ['CWE', finding.cwe ?? '—'],
                    ['Severity rationale', finding.severity_rationale ?? '—'],
                    ['Root cause', finding.root_cause ?? '—'],
                    ['Trigger', finding.trigger_condition ?? '—'],
                    ['Impact', finding.impact ?? '—'],
                    ['Remediation', finding.remediation ?? '—'],
                    ['Tags', finding.tags.join(', ') || '—'],
                  ]}
                />
                {finding.history && finding.history.length > 0 && (
                  <div>
                    <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">History</h4>
                    <ol className="space-y-1 border-l border-slate-700 pl-3 text-xs text-slate-400">
                      {finding.history.map((h, i) => (
                        <li key={`${h.at ?? 'na'}-${i}`}>
                          <span className="text-slate-300">{h.from ?? '∅'} → {h.to}</span> · {h.actor} · {h.at ? new Date(h.at).toLocaleString() : ''}
                          {h.reason && <div className="text-slate-500">{h.reason}</div>}
                        </li>
                      ))}
                    </ol>
                  </div>
                )}
                {finding.repairs && finding.repairs.length > 0 && (
                  <div>
                    <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">Repair attempts</h4>
                    {finding.repairs.map((r) => (
                      <div key={r.id} className="mb-3 rounded-lg border border-slate-800 p-2">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="font-mono">#{r.attempt_no}</span>
                          <StatusBadge status={r.status} />
                          <Link className="link" to={`/repairs?task=${encodeURIComponent(finding.task_id)}&id=${encodeURIComponent(r.id)}`}>Review patch</Link>
                          <span className="text-slate-500">{r.strategy}</span>
                          {r.error && <span className="text-rose-300">{r.error}</span>}
                        </div>
                        {r.patches.map((p) => (
                          <div key={p.id} className="mt-2">
                            <div className="mb-1 text-[11px] text-slate-500">generator: {p.generator} · +{p.lines_added} −{p.lines_removed}</div>
                            <DiffView diff={p.content} />
                          </div>
                        ))}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </Card>
          )}
        </div>
      </div>
    </div>
  )
}
