import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api/client'
import type { Project } from '../api/types'
import { Card, EmptyState, ErrorState, KeyValue, LoadingState, TableRegion } from '../components/ui'
import { useApi } from '../hooks/useApi'

export function ProjectsPage() {
  const navigate = useNavigate()
  const [search, setSearch] = useState('')
  const [path, setPath] = useState('')
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [startingId, setStartingId] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const projects = useApi(() => api.listProjects(1, search), [search], { resetOnChange: true })
  const detail = useApi(() => (selected ? api.getProject(selected) : Promise.resolve(null)), [selected], { resetOnChange: true })

  const history = useApi(() => selected ? api.listAudits({ project_id: selected, page_size: 5 }) : Promise.resolve(null), [selected], { resetOnChange: true })

  const register = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!path.trim()) {
      setFormError('Enter a project path on the server filesystem.')
      return
    }
    setBusy(true)
    setFormError(null)
    try {
      const project = await api.createProject(path.trim(), name.trim() || undefined)
      setPath('')
      setName('')
      setSelected(project.id)
      projects.reload()
    } catch (err) {
      setFormError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const startAudit = async (project: Project, mode: 'audit' | 'audit_fix') => {
    setStartingId(project.id)
    setActionError(null)
    try {
      const task = await api.createAudit({ project_id: project.id, mode, start: true })
      navigate(`/audits/${task.id}`)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err))
    } finally {
      setStartingId(null)
    }
  }

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-xl font-semibold">Projects</h1>
        <p className="text-sm text-slate-400">Registered repositories, detected stacks and audit history</p>
      </header>

      <Card title="Register a project">
        <form onSubmit={register} className="grid gap-3 sm:grid-cols-[2fr_1fr_auto] sm:items-end">
          <div>
            <label className="label" htmlFor="project-path">Path on the server</label>
            <input
              id="project-path"
              className="input"
              placeholder="/path/to/repository"
              value={path}
              onChange={(e) => setPath(e.target.value)}
              aria-invalid={formError ? true : undefined}
              aria-describedby={formError ? 'project-path-error' : undefined}
            />
          </div>
          <div>
            <label className="label" htmlFor="project-name">Display name (optional)</label>
            <input id="project-name" className="input" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <button className="btn-primary" type="submit" disabled={busy}>{busy ? 'Scanning…' : 'Register'}</button>
        </form>
        {formError && <p id="project-path-error" className="mt-2 text-sm text-rose-300" role="alert">{formError}</p>}
      </Card>

      {actionError && <ErrorState message={actionError} />}

      <Card
        title="Registered projects"
        actions={
          <input
            type="search"
            className="input w-full sm:w-56"
            placeholder="Search name or path"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Search projects"
          />
        }
      >
        {projects.loading && !projects.data && <LoadingState />}
        {projects.error && <ErrorState message={projects.error} onRetry={projects.reload} />}
        {projects.data && projects.data.items.length === 0 && (
          <EmptyState title="No projects yet" hint="Register a repository above to start auditing it." />
        )}
        {projects.data && projects.data.items.length > 0 && (
          <TableRegion label="Registered projects">
            <table className="w-full">
              <caption className="sr-only">Registered projects</caption>
              <thead>
                <tr className="border-b border-slate-800">
                  <th scope="col" className="th">Name</th>
                  <th scope="col" className="th">Language</th>
                  <th scope="col" className="th">Files</th>
                  <th scope="col" className="th">Tests</th>
                  <th scope="col" className="th">Audits</th>
                  <th scope="col" className="th">Actions</th>
                </tr>
              </thead>
              <tbody>
                {projects.data.items.map((p) => (
                  <tr key={p.id} className="border-b border-slate-800/60 hover:bg-slate-800/30">
                    <td className="td">
                      <button
                        type="button"
                        className="link text-left"
                        aria-expanded={p.id === selected}
                        onClick={() => setSelected(p.id === selected ? null : p.id)}
                      >
                        {p.name}
                      </button>
                      <div className="font-mono text-[11px] text-slate-500">{p.root_path}</div>
                    </td>
                    <td className="td">{p.primary_language ?? '—'}</td>
                    <td className="td">{p.source_files ?? '—'}</td>
                    <td className="td">{p.has_tests == null ? '—' : p.has_tests ? 'yes' : 'no'}</td>
                    <td className="td">{p.audit_count ?? 0}</td>
                    <td className="td">
                      <div className="flex flex-wrap gap-1">
                        <button
                          type="button"
                          className="btn-primary"
                          aria-label={`Audit ${p.name}`}
                          disabled={startingId === p.id}
                          onClick={() => startAudit(p, 'audit')}
                        >
                          {startingId === p.id ? 'Starting…' : 'Audit'}
                        </button>
                        <button
                          type="button"
                          className="btn-ghost"
                          aria-label={`Audit and auto repair ${p.name}`}
                          disabled={startingId === p.id}
                          onClick={() => startAudit(p, 'audit_fix')}
                        >
                          Audit + fix
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableRegion>
        )}
      </Card>

      {selected && detail.error && <ErrorState message={detail.error} onRetry={detail.reload} />}
      {selected && detail.loading && !detail.data && <LoadingState label="Loading project detail…" />}
      {selected && detail.data && !detail.error && (
        <Card title={`Project detail — ${detail.data.name}`}>
          <KeyValue
            rows={[
              ['ID', <span className="font-mono">{detail.data.id}</span>],
              ['Root', <span className="font-mono text-xs">{detail.data.root_path}</span>],
              ['Primary language', detail.data.primary_language ?? '—'],
              ['Languages', detail.data.languages.map((l) => `${l.language} (${l.files} files, ${l.lines} lines)`).join(', ') || '—'],
              ['Ecosystems', detail.data.ecosystems.join(', ') || '—'],
              ['Manifests', detail.data.manifests.join(', ') || '—'],
              ['Dependencies', Object.entries(detail.data.dependency_counts ?? {}).map(([file, count]) => `${file} · ${count}`).join(', ') || '—'],
              ['Recent tasks', history.error ? <ErrorState message={history.error} onRetry={history.reload} /> : history.loading && !history.data ? <LoadingState /> : history.data?.items.length ? <ul>{history.data.items.map(task => <li key={task.id}><Link className="link" to={`/audits/${task.id}`}>{task.status} · {new Date(task.created_at).toLocaleString()}</Link></li>)}</ul> : '—'],
              ['Test frameworks', detail.data.test_frameworks.join(', ') || '—'],
              ['Test command', detail.data.test_command?.join(' ') ?? '—'],
              ['Entry points', detail.data.entry_points.join(', ') || '—'],
              ['Git dirty', String(Boolean(detail.data.git?.dirty))],
              ['Last audit', detail.data.last_audit_at ? new Date(detail.data.last_audit_at).toLocaleString() : 'never'],
            ]}
          />
        </Card>
      )}
    </div>
  )
}
