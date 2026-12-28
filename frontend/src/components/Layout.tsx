import { useEffect, useRef } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { api } from '../api/client'
import { useApi } from '../hooks/useApi'

const NAV = [
  { to: '/', label: 'Dashboard', end: true },
  { to: '/projects', label: 'Projects' },
  { to: '/audits', label: 'Audit Center' },
  { to: '/findings', label: 'Findings' },
  { to: '/repairs', label: 'Repair Center' },
  { to: '/reports', label: 'Reports' },
  { to: '/agents', label: 'Agent Monitor' },
  { to: '/settings', label: 'Settings' },
]

export function Layout() {
  const location = useLocation()
  const mainRef = useRef<HTMLElement>(null)
  const previousPath = useRef<string | null>(null)
  const health = useApi(() => api.health(), [], { intervalMs: 30000 })
  const ok = health.data?.status === 'ok'
  const statusText = ok ? `API ${health.data?.version}` : health.error ? 'API offline' : 'Connecting…'

  useEffect(() => {
    if (previousPath.current !== null && previousPath.current !== location.pathname) {
      mainRef.current?.focus()
    }
    previousPath.current = location.pathname
  }, [location.pathname])

  return (
    <div className="flex min-h-screen flex-col lg:flex-row">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:left-3 focus:top-3 focus:z-50 focus:rounded-lg focus:bg-sky-500 focus:px-3 focus:py-2 focus:text-sm focus:font-medium focus:text-white"
      >
        Skip to main content
      </a>
      <aside className="border-b border-slate-800 bg-ink-900 lg:sticky lg:top-0 lg:h-screen lg:w-56 lg:shrink-0 lg:border-b-0 lg:border-r">
        <div className="flex items-center justify-between gap-2 px-4 py-4">
          <div className="flex items-center gap-2">
            <div aria-hidden="true" className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500 text-sm font-bold text-white">CS</div>
            <div>
              <div className="text-sm font-semibold">CodeSentinel</div>
              <div className="text-[11px] text-slate-500">Code Quality &amp; Repair</div>
            </div>
          </div>
          <span className="flex items-center lg:hidden" role="status" aria-live="polite" title={statusText}>
            <span aria-hidden="true" className={`h-2.5 w-2.5 rounded-full ${ok ? 'bg-emerald-400' : health.error ? 'bg-rose-500' : 'bg-slate-500'}`} />
            <span className="sr-only">{statusText}</span>
          </span>
        </div>
        <nav aria-label="Primary navigation" className="flex gap-1 overflow-x-auto px-2 pb-2 lg:flex-col lg:overflow-visible">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                `inline-flex min-h-[44px] items-center whitespace-nowrap rounded-lg px-3 text-sm transition ${isActive ? 'bg-sky-500/15 text-sky-300' : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'}`
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="hidden px-4 py-4 text-[11px] text-slate-500 lg:block">
          <div className="flex items-center gap-2" role="status" aria-live="polite">
            <span aria-hidden="true" className={`h-2 w-2 rounded-full ${ok ? 'bg-emerald-400' : health.error ? 'bg-rose-500' : 'bg-slate-500'}`} />
            <span>{statusText}</span>
          </div>
        </div>
      </aside>
      <main id="main-content" ref={mainRef} tabIndex={-1} className="min-w-0 flex-1 px-4 py-5 focus:outline-none sm:px-6">
        <Outlet />
      </main>
    </div>
  )
}
