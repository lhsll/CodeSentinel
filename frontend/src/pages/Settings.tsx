import { useEffect, useState } from 'react'
import { api } from '../api/client'
import type { AppConfig, DoctorReport } from '../api/types'
import { Card, ErrorState, KeyValue, LoadingState, StatusBadge, TableRegion } from '../components/ui'
import { useApi } from '../hooks/useApi'

// Presentation mirrors the server's hard policy. The API remains authoritative.
const LOCKED = new Set([
  'sandbox.allowed_env', 'sandbox.allow_network', 'sandbox.require_network_isolation',
  'repair.require_review', 'repair.allow_ai_patches', 'repair.run_tests',
])

const SECTIONS: Array<{ key: 'audit' | 'repair' | 'sandbox' | 'workflow'; title: string }> = [
  { key: 'audit', title: 'Audit policy' },
  { key: 'repair', title: 'Repair policy' },
  { key: 'sandbox', title: 'Sandbox limits' },
  { key: 'workflow', title: 'Workflow' },
]

function Field({ sectionKey, field, value, onSave }: { sectionKey: string; field: string; value: unknown; onSave: (key: string, value: unknown) => Promise<void> }) {
  const [draft, setDraft] = useState(typeof value === 'object' ? JSON.stringify(value) : String(value))
  const locked = LOCKED.has(`${sectionKey}.${field}`)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  useEffect(() => {
    setDraft(typeof value === 'object' ? JSON.stringify(value) : String(value))
    setError(null)
  }, [value])

  const commit = async () => {
    if (locked || saving) return
    setSaving(true)
    setError(null)
    setSaved(false)
    let parsed: unknown = draft
    if (typeof value === 'boolean') parsed = draft === 'true'
    else if (typeof value === 'number') {
      const num = Number(draft)
      if (draft.trim() === '' || !Number.isFinite(num)) {
        setError('Expected a number')
        setSaving(false)
        return
      }
      parsed = num
    } else if (Array.isArray(value) || (typeof value === 'object' && value !== null)) {
      try {
        parsed = JSON.parse(draft)
        if (Array.isArray(value) && !Array.isArray(parsed)) throw new Error('Expected array')
      } catch {
        setError(Array.isArray(value) ? 'Expected a JSON array, e.g. ["CS-B022"]' : 'Expected valid JSON')
        setSaving(false)
        return
      }
    }
    try {
      await onSave(`${sectionKey}.${field}`, parsed)
      setSaved(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setSaving(false)
    }
  }

  const id = `cfg-${sectionKey}-${field}`
  const errorId = `${id}-error`
  return (
    <div className="grid gap-1 py-2 sm:grid-cols-[220px_1fr_auto] sm:items-center sm:gap-3">
      <label className="text-sm text-slate-300" htmlFor={id}>{field}</label>
      {typeof value === 'boolean' ? (
        <select disabled={locked || saving} id={id} className="input" value={draft} onChange={(e) => { setDraft(e.target.value); setSaved(false) }}>
          <option value="true">true</option>
          <option value="false">false</option>
        </select>
      ) : (
        <input
          id={id}
          className="input font-mono text-xs"
          disabled={locked || saving}
          inputMode={typeof value === 'number' ? 'decimal' : undefined}
          value={draft}
          onChange={(e) => { setDraft(e.target.value); setSaved(false) }}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
        />
      )}
      <div className="flex flex-wrap items-center gap-2">
        {locked ? <span className="text-xs text-slate-400">Read only</span> : (
          <button type="button" className="btn-ghost" onClick={commit} disabled={saving} aria-label={`Save ${field}`}>{saving ? 'Saving…' : 'Save'}</button>
        )}
        {saved && <span className="text-xs text-emerald-400" role="status">saved</span>}
        {error && <span id={errorId} className="text-xs text-rose-300" role="alert">{error}</span>}
      </div>
    </div>
  )
}

export function SettingsPage() {
  const config = useApi(() => api.getConfig(), [])
  const providers = useApi(() => api.providers(), [])
  const [doctor, setDoctor] = useState<DoctorReport | null>(null)
  const [doctorError, setDoctorError] = useState<string | null>(null)
  const [probe, setProbe] = useState(false)
  const [doctorBusy, setDoctorBusy] = useState(false)

  const save = async (key: string, value: unknown) => {
    const updated = await api.updateConfig(key, value)
    config.setData(updated as AppConfig)
  }

  const runDoctor = async () => {
    setDoctorBusy(true)
    setDoctorError(null)
    try {
      setProbe(false)
      setDoctor(await api.doctor(probe))
    } catch (err) {
      setDoctorError(err instanceof Error ? err.message : String(err))
    } finally {
      setDoctorBusy(false)
    }
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-semibold">Settings</h1>
        <p className="text-sm text-slate-400">Model providers, audit policy, repair policy, sandbox limits and system diagnostics</p>
      </header>

      {config.loading && !config.data && <LoadingState />}
      {config.error && <ErrorState message={config.error} onRetry={config.reload} />}
      {config.data && (
        <>
          <Card title="Model providers">
            {providers.loading && !providers.data && <LoadingState label="Loading provider status…" />}
            {providers.error && <ErrorState message={providers.error} onRetry={providers.reload} />}
            {config.data.models.providers.length === 0 ? (
              <p className="text-sm text-slate-400">
                No model provider configured — CodeSentinel runs in static-only (degraded) mode. Use a trusted config outside the project, e.g. <code className="break-all">~/.config/codesentinel/config.yaml</code>, reference keys through environment variables, then restart the service.
              </p>
            ) : (
              <TableRegion label="Model providers">
                <table className="w-full">
                  <caption className="sr-only">Model providers</caption>
                  <thead>
                    <tr className="border-b border-slate-800">
                      <th scope="col" className="th">ID</th>
                      <th scope="col" className="th">Type</th>
                      <th scope="col" className="th">Model</th>
                      <th scope="col" className="th">Base URL</th>
                      <th scope="col" className="th">API key</th>
                      <th scope="col" className="th">Enabled</th>
                    </tr>
                  </thead>
                  <tbody>
                    {config.data.models.providers.map((p) => (
                      <tr key={String(p.id)} className="border-b border-slate-800/60">
                        <td className="td font-mono text-xs">{String(p.id)}</td>
                        <td className="td">{String(p.type)}</td>
                        <td className="td font-mono text-xs">{String(p.model)}</td>
                        <td className="td font-mono text-xs">{String(p.base_url ?? 'default')}</td>
                        <td className="td">{p.api_key_set ? <StatusBadge status="confirmed" /> : <StatusBadge status="skipped" />}</td>
                        <td className="td">{String(p.enabled)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableRegion>
            )}
            <div className="mt-3">
              <KeyValue
                rows={[
                  ['Data directory', <span className="font-mono text-xs">{config.data.data_dir}</span>],
                  ['Database', <span className="font-mono text-xs">{config.data.database_url}</span>],
                  ['API', `${config.data.api_host}:${config.data.api_port}`],
                  ['Config file', config.data.config_file ?? '(defaults + environment)'],
                  ['Runtime overrides', Object.keys(config.data.runtime_overrides).join(', ') || '—'],
                ]}
              />
            </div>
          </Card>

          {SECTIONS.map((section) => (
            <Card key={section.key} title={section.title}>
              <div className="divide-y divide-slate-800/60">
                {Object.entries(config.data![section.key]).map(([field, value]) => (
                  <Field key={field} sectionKey={section.key} field={field} value={value} onSave={save} />
                ))}
              </div>
            </Card>
          ))}
        </>
      )}

      <Card title="Diagnostics" actions={<button type="button" className="btn-primary" onClick={runDoctor} disabled={doctorBusy}>{doctorBusy ? 'Checking…' : 'Run doctor'}</button>}>
        {config.data && config.data.models.providers.length > 0 && (
          <label className="mb-3 flex min-h-11 items-center gap-3 text-sm text-slate-300">
            <input type="checkbox" checked={probe} onChange={(e) => setProbe(e.currentTarget.checked)} disabled={doctorBusy} />
            Contact model providers for this run (sends configured authentication to their endpoints)
          </label>
        )}
        {doctorError && <ErrorState message={doctorError} />}
        {doctor && (
          <TableRegion label="Diagnostics checks">
            <div className="mb-2 text-sm">Overall: <StatusBadge status={doctor.status === 'ok' ? 'succeeded' : doctor.status === 'error' ? 'failed' : 'degraded'} /></div>
            <table className="w-full">
              <caption className="sr-only">Diagnostics checks</caption>
              <thead>
                <tr className="border-b border-slate-800">
                  <th scope="col" className="th">Check</th>
                  <th scope="col" className="th">Status</th>
                  <th scope="col" className="th">Detail</th>
                </tr>
              </thead>
              <tbody>
                {doctor.checks.map((c) => (
                  <tr key={c.name} className="border-b border-slate-800/60">
                    <td className="td font-mono text-xs">{c.name}</td>
                    <td className="td"><StatusBadge status={c.status === 'ok' ? 'succeeded' : c.status === 'warn' ? 'degraded' : 'failed'} /></td>
                    <td className="td text-xs text-slate-400">{c.detail}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableRegion>
        )}
        {!doctor && !doctorError && <p className="text-sm text-slate-500">Local checks by default: Python, database, analyzers, sandbox and provider configuration.</p>}
      </Card>
    </div>
  )
}
