import type { ReactNode } from 'react'

export const SEVERITY_TONES: Record<string, string> = {
  P0: 'bg-rose-600/20 text-rose-300 border-rose-600/40',
  P1: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  P2: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  P3: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
  P4: 'bg-slate-500/15 text-slate-300 border-slate-500/30',
}

export const STATUS_TONES: Record<string, string> = {
  succeeded: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  completed: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  verified: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  passed: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  confirmed: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  fixed: 'bg-teal-500/15 text-teal-300 border-teal-500/30',
  running: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  paused: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  pending: 'bg-slate-500/15 text-slate-300 border-slate-500/30',
  planned: 'bg-slate-500/15 text-slate-300 border-slate-500/30',
  skipped: 'bg-slate-500/15 text-slate-400 border-slate-600/30',
  detected: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
  failed: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  error: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  timeout: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  rolled_back: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  rejected: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  unresolved: 'bg-orange-500/15 text-orange-300 border-orange-500/30',
  degraded: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  suppressed: 'bg-slate-500/15 text-slate-400 border-slate-600/30',
}

export function Badge({ children, className = '', title }: { children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-xs font-medium ${className || 'border-slate-700 bg-slate-800 text-slate-200'}`}>
      {children}
    </span>
  )
}

export function SeverityBadge({ severity }: { severity: string }) {
  return <Badge className={SEVERITY_TONES[severity] ?? SEVERITY_TONES.P4}>{severity}</Badge>
}

export function StatusBadge({ status }: { status: string }) {
  return <Badge className={STATUS_TONES[status] ?? 'border-slate-700 bg-slate-800 text-slate-200'}>{status.replace(/_/g, ' ')}</Badge>
}

export function Card({ title, actions, children, className = '' }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <header className="mb-3 flex flex-wrap items-center justify-between gap-2">
          {title && <h2 className="text-sm font-semibold uppercase tracking-wide text-slate-300">{title}</h2>}
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  )
}

export function Spinner({ label }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 text-sm text-slate-400" role="status" aria-live="polite">
      <span aria-hidden="true" className="h-4 w-4 animate-spin rounded-full border-2 border-slate-600 border-t-sky-400" />
      {label ?? 'Loading…'}
    </div>
  )
}

export function LoadingState({ label }: { label?: string }) {
  return <div className="card"><Spinner label={label} /></div>
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="card border-rose-700/50 bg-rose-950/30" role="alert">
      <p className="text-sm text-rose-200">{message}</p>
      {onRetry && (
        <button type="button" className="btn-ghost mt-3" onClick={onRetry}>Retry</button>
      )}
    </div>
  )
}

export function EmptyState({ title, hint, action }: { title: string; hint?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-slate-700 px-4 py-10 text-center">
      <p className="text-sm font-medium text-slate-300">{title}</p>
      {hint && <p className="max-w-md text-xs text-slate-500">{hint}</p>}
      {action}
    </div>
  )
}

export function StatCard({ label, value, hint, tone = 'text-slate-100' }: { label: string; value: ReactNode; hint?: string; tone?: string }) {
  return (
    <div className="card">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-400">{label}</p>
      <p className={`mt-1 text-2xl font-semibold ${tone}`}>{value}</p>
      {hint && <p className="mt-1 text-xs text-slate-500">{hint}</p>}
    </div>
  )
}

export function BarChart({ data, order }: { data: Record<string, number>; order?: string[] }) {
  const keys = order ?? Object.keys(data).sort()
  const max = Math.max(1, ...keys.map((k) => data[k] ?? 0))
  const colors: Record<string, string> = { P0: 'bg-rose-500', P1: 'bg-rose-400', P2: 'bg-amber-400', P3: 'bg-sky-400', P4: 'bg-slate-400' }
  if (!keys.some((k) => (data[k] ?? 0) > 0)) return <p className="text-sm text-slate-500">No data yet.</p>
  return (
    <ul className="space-y-2" aria-label="Distribution">
      {keys.map((k) => (
        <li key={k} className="flex items-center gap-3 text-sm" aria-label={`${k}: ${data[k] ?? 0}`}>
          <span className="w-24 shrink-0 truncate text-slate-400" aria-hidden="true">{k}</span>
          <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-slate-800" aria-hidden="true">
            <div className={`h-full rounded-full ${colors[k] ?? 'bg-sky-500'}`} style={{ width: `${((data[k] ?? 0) / max) * 100}%` }} />
          </div>
          <span className="w-8 text-right tabular-nums text-slate-300" aria-hidden="true">{data[k] ?? 0}</span>
        </li>
      ))}
    </ul>
  )
}

export function Pagination({ page, pages, onPage }: { page: number; pages: number; onPage: (p: number) => void }) {
  if (pages <= 1) return null
  return (
    <nav className="mt-3 flex items-center justify-end gap-2 text-sm" aria-label="Pagination">
      <button type="button" className="btn-ghost" disabled={page <= 1} onClick={() => onPage(page - 1)}>Prev</button>
      <span className="text-slate-400" aria-live="polite">Page {page} / {pages}</span>
      <button type="button" className="btn-ghost" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</button>
    </nav>
  )
}

export function CodeBlock({ code, className = '' }: { code: string; className?: string }) {
  return (
    <pre tabIndex={0} aria-label="Code snippet" className={`overflow-x-auto rounded-lg border border-slate-800 bg-ink-950 p-3 text-xs leading-relaxed text-slate-200 ${className}`}>
      <code className="font-mono">{code}</code>
    </pre>
  )
}

export function DiffView({ diff }: { diff: string }) {
  const lines = diff.split('\n')
  return (
    <pre tabIndex={0} aria-label="Patch diff" className="max-h-[480px] overflow-auto rounded-lg border border-slate-800 bg-ink-950 p-3 text-xs leading-relaxed">
      <code className="font-mono">
        {lines.map((line, i) => {
          let cls = 'text-slate-400'
          if (line.startsWith('+++') || line.startsWith('---')) cls = 'text-slate-300 font-semibold'
          else if (line.startsWith('@@')) cls = 'text-sky-400'
          else if (line.startsWith('+')) cls = 'text-emerald-300 bg-emerald-500/10'
          else if (line.startsWith('-')) cls = 'text-rose-300 bg-rose-500/10'
          return (
            <span key={i} className={`block whitespace-pre-wrap ${cls}`}>
              {line || ' '}
            </span>
          )
        })}
      </code>
    </pre>
  )
}

/** Horizontally scrollable table wrapper that is also reachable by keyboard. */
export function TableRegion({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="overflow-x-auto" role="region" aria-label={label} tabIndex={0}>
      {children}
    </div>
  )
}

export function KeyValue({ rows }: { rows: Array<[string, ReactNode]> }) {
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-1 text-sm sm:grid-cols-[minmax(120px,200px)_1fr]">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-slate-500">{k}</dt>
          <dd className="break-words text-slate-200">{v}</dd>
        </div>
      ))}
    </dl>
  )
}
