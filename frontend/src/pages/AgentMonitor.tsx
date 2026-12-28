import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from '../api/client'
import { Card, EmptyState, ErrorState, LoadingState, StatCard, StatusBadge, TableRegion } from '../components/ui'
import { useApi } from '../hooks/useApi'

export function AgentMonitorPage() {
  const [params, setParams] = useSearchParams()
  const urlTask = params.get('task') ?? ''
  const [autoTask, setAutoTask] = useState('')
  const taskId = urlTask || autoTask
  const audits = useApi(() => api.listAudits({ page_size: 50 }), [])
  const agents = useApi(() => (taskId ? api.getAuditAgents(taskId) : Promise.resolve(null)), [taskId], { intervalMs: 5000, resetOnChange: true })

  useEffect(() => {
    if (!urlTask && !autoTask && audits.data && audits.data.items.length > 0) {
      setAutoTask(audits.data.items[0].id)
    }
  }, [audits.data, urlTask, autoTask])

  const choose = (id: string) => {
    setAutoTask(id)
    const next = new URLSearchParams(params)
    if (id) next.set('task', id)
    else next.delete('task')
    setParams(next, { replace: true })
  }

  const items = agents.data?.items ?? []
  const succeeded = items.filter((a) => a.status === 'succeeded').length
  const degraded = items.filter((a) => a.degraded).length
  const failed = items.filter((a) => a.status === 'failed' || a.status === 'timeout').length
  const tokens = items.reduce((acc, a) => acc + a.tokens_in + a.tokens_out, 0)

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Agent Monitor</h1>
          <p className="text-sm text-slate-400">Per-agent executions, model usage, latency and degradation</p>
        </div>
        <div className="w-full sm:w-auto">
          <label className="label" htmlFor="agent-task">Audit task</label>
          <select id="agent-task" className="input w-full sm:min-w-[260px]" value={taskId} onChange={(e) => choose(e.target.value)}>
            <option value="">Select a task…</option>
            {(audits.data?.items ?? []).map((a) => (
              <option key={a.id} value={a.id}>{a.id} ({a.status})</option>
            ))}
          </select>
        </div>
      </header>

      {audits.loading && !audits.data && <LoadingState label="Loading audits…" />}
      {audits.error && <ErrorState message={audits.error} onRetry={audits.reload} />}

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard label="Executions" value={items.length} />
        <StatCard label="Succeeded" value={succeeded} tone="text-emerald-300" />
        <StatCard label="Degraded / failed" value={`${degraded} / ${failed}`} tone={failed ? 'text-rose-300' : 'text-amber-300'} />
        <StatCard label="Tokens" value={tokens.toLocaleString()} hint="input + output" />
      </div>

      <Card title="Executions">
        {!taskId && !(audits.loading && !audits.data) && <EmptyState title="No audit task selected" hint="Pick a task above or run an audit first." />}
        {taskId && agents.loading && !agents.data && <LoadingState label="Loading agent executions…" />}
        {taskId && agents.error && <ErrorState message={agents.error} onRetry={agents.reload} />}
        {taskId && agents.data && items.length === 0 && <EmptyState title="No agent executions recorded for this task yet" />}
        {items.length > 0 && (
          <TableRegion label="Agent executions">
            <table className="w-full">
              <caption className="sr-only">Agent executions</caption>
              <thead>
                <tr className="border-b border-slate-800">
                  <th scope="col" className="th">Agent</th>
                  <th scope="col" className="th">Stage</th>
                  <th scope="col" className="th">Status</th>
                  <th scope="col" className="th">Provider / model</th>
                  <th scope="col" className="th">Tokens</th>
                  <th scope="col" className="th">Latency</th>
                  <th scope="col" className="th">Attempts</th>
                  <th scope="col" className="th">Detail</th>
                </tr>
              </thead>
              <tbody>
                {items.map((a) => {
                  const output = a.output ?? {}
                  const summary = typeof output.summary === 'string' ? output.summary : null
                  return (
                    <tr key={a.id} className="border-b border-slate-800/60 align-top">
                      <td className="td font-medium">{a.agent_name}</td>
                      <td className="td text-xs text-slate-400">{a.stage.split('#')[0]}</td>
                      <td className="td">
                        <div className="flex flex-wrap gap-1">
                          <StatusBadge status={a.status} />
                          {a.degraded && <StatusBadge status="degraded" />}
                        </div>
                      </td>
                      <td className="td text-xs">{a.provider_id ? `${a.provider_id} / ${a.model_name ?? '?'}` : '—'}</td>
                      <td className="td text-xs tabular-nums">{a.tokens_in} / {a.tokens_out}</td>
                      <td className="td text-xs tabular-nums">{a.latency_ms} ms</td>
                      <td className="td text-xs">{a.attempts}</td>
                      <td className="td max-w-[320px] text-xs text-slate-400">
                        {a.error ? <span className="text-rose-300">{a.error}</span> : null}
                        {!a.error && summary && <span>{summary}</span>}
                        {!a.error && !summary && <span className="font-mono">{Object.keys(output).slice(0, 6).join(', ') || '—'}</span>}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </TableRegion>
        )}
      </Card>
    </div>
  )
}
