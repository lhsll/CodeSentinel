import type {
  AgentExecution, AppConfig, AuditTask, ComparisonKind, DoctorReport, Finding, Health, Page, Project, ReportComparison, RepairAttempt, RepairBrief, Report, TaskEvent,
} from './types'

export class ApiError extends Error {
  status: number
  code: string
  details: unknown

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(path, {
      ...init,
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    })
  } catch {
    throw new ApiError(0, 'network_error', 'Network error: cannot reach the CodeSentinel API.')
  }
  if (!res.ok) {
    let code = `http_${res.status}`
    let message = res.statusText || `Request failed (HTTP ${res.status})`
    let details: unknown = undefined
    try {
      const body = (await res.json()) as { error?: { code?: string; message?: string; details?: unknown } }
      if (body.error) {
        code = body.error.code ?? code
        message = body.error.message ?? message
        details = body.error.details
      }
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, code, message, details)
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') sp.set(k, String(v))
  }
  const s = sp.toString()
  return s ? `?${s}` : ''
}

export const api = {
  health: () => request<Health>('/api/v1/health'),
  doctor: (checkProviders = false) => request<DoctorReport>(`/api/v1/doctor${qs({ check_providers: checkProviders })}`),
  getConfig: () => request<AppConfig>('/api/v1/config'),
  updateConfig: (key: string, value: unknown) =>
    request<AppConfig>('/api/v1/config', { method: 'PUT', body: JSON.stringify({ key, value }) }),
  providers: () => request<{ providers: Array<Record<string, unknown>>; router: Record<string, unknown> }>('/api/v1/providers'),
  plugins: () => request<{ plugins: Array<Record<string, unknown>> }>('/api/v1/plugins'),

  listProjects: (page = 1, search = '') => request<Page<Project>>(`/api/v1/projects${qs({ page, page_size: 50, search })}`),
  createProject: (path: string, name?: string) =>
    request<Project>('/api/v1/projects', { method: 'POST', body: JSON.stringify({ path, name: name || null }) }),
  getProject: (id: string) => request<Project>(`/api/v1/projects/${id}`),

  listAudits: (params: { project_id?: string; status?: string; page?: number; page_size?: number } = {}) =>
    request<Page<AuditTask>>(`/api/v1/audits${qs({ ...params })}`),
  createAudit: (body: { project_id?: string; path?: string; mode?: 'audit' | 'audit_fix'; start?: boolean }) =>
    request<AuditTask>('/api/v1/audits', { method: 'POST', body: JSON.stringify(body) }),
  getAudit: (id: string) => request<AuditTask>(`/api/v1/audits/${id}`),
  resumeAudit: (id: string) => request<AuditTask>(`/api/v1/audits/${id}/resume`, { method: 'POST' }),
  getAuditFindings: (id: string, params: Record<string, string | number> = {}) =>
    request<Page<Finding>>(`/api/v1/audits/${id}/findings${qs({ page_size: 200, ...params })}`),
  getAuditAgents: (id: string) => request<{ items: AgentExecution[] }>(`/api/v1/audits/${id}/agents`),
  getAuditEvents: (id: string, afterId?: number) =>
    request<{ items: TaskEvent[] }>(`/api/v1/audits/${id}/events${qs({ after_id: afterId, limit: 500 })}`),

  listFindings: (params: Record<string, string | number> = {}) => request<Page<Finding>>(`/api/v1/findings${qs(params)}`),
  getFinding: (id: string) => request<Finding>(`/api/v1/findings/${id}`),
  updateFindingStatus: (id: string, status: string, reason = '') =>
    request<Finding>(`/api/v1/findings/${id}/status`, { method: 'PATCH', body: JSON.stringify({ status, reason }) }),
  suppressFinding: (id: string, reason = 'suppressed by user') =>
    request<Finding>(`/api/v1/findings/${id}/suppress`, { method: 'POST', body: JSON.stringify({ reason }) }),
  repairFinding: (id: string) =>
    request<{ finding: Finding; outcome: Record<string, unknown> }>(`/api/v1/findings/${id}/repair`, { method: 'POST' }),

  listRepairs: (params: Record<string, string | number> = {}) => request<Page<RepairAttempt>>(`/api/v1/repairs${qs(params)}`),
  repairHistory: (params: { task_id?: string; page: number; page_size: number }) =>
    request<Page<RepairBrief>>(`/api/v1/repairs${qs({ ...params, brief: 1 })}`),
  getRepair: (id: string) => request<RepairAttempt>(`/api/v1/repairs/${encodeURIComponent(id)}`),
  repairPatchUrl: (id: string, sha256: string) =>
    `/api/v1/repairs/${encodeURIComponent(id)}/patch${qs({ sha256 })}`,

  listReports: (page = 1) => request<Page<Report>>(`/api/v1/reports${qs({ page, page_size: 20 })}`),
  getReport: (id: string) => request<Report>(`/api/v1/reports/${encodeURIComponent(id)}`),
  getReportByTask: (taskId: string) => request<Report>(`/api/v1/reports/by-task/${encodeURIComponent(taskId)}`),
  compareReport: (
    reportId: string,
    params: { baseline: string; page?: number; page_size?: number; kind?: ComparisonKind | 'all' },
    signal?: AbortSignal,
  ) =>
    request<ReportComparison>(
      `/api/v1/reports/${encodeURIComponent(reportId)}/compare${qs({
        baseline: params.baseline,
        page: params.page ?? 1,
        page_size: params.page_size ?? 20,
        kind: params.kind ?? 'all',
      })}`,
      { signal },
    ),
  exportUrl: (reportId: string, format: 'markdown' | 'json' | 'summary' = 'markdown') =>
    `/api/v1/reports/${encodeURIComponent(reportId)}/export${qs({ format })}`,

  listEvents: (params: Record<string, string | number> = {}) => request<{ items: TaskEvent[] }>(`/api/v1/events${qs(params)}`),
}

export function taskSocketUrl(taskId: string): string {
  const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${proto}://${window.location.host}/api/v1/ws/tasks/${taskId}`
}
