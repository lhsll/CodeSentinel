export type Severity = 'P0' | 'P1' | 'P2' | 'P3' | 'P4'
export type FindingStatus =
  | 'detected' | 'confirmed' | 'fix_planned' | 'fixed' | 'verified' | 'failed' | 'unresolved' | 'suppressed'

export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  pages: number
}

export interface Health {
  status: string
  version: string
  database: string
  providers_available: string[]
  time: string
}

export interface LanguageStat {
  language: string
  files: number
  lines: number
  bytes: number
}

export interface Project {
  id: string
  name: string
  root_path: string
  primary_language: string | null
  languages: LanguageStat[]
  ecosystems: string[]
  test_frameworks: string[]
  test_command: string[] | null
  has_tests: boolean | null
  source_files: number | null
  total_lines: number | null
  entry_points: string[]
  manifests: string[]
  dependency_counts?: Record<string, number>
  git: Record<string, unknown>
  created_at: string
  updated_at: string
  last_audit_at: string | null
  audit_count: number | null
}

export interface StageState {
  key: string
  stage: string
  status: string
  started_at?: string | null
  finished_at?: string | null
  duration_ms?: number
  attempts?: number
  error?: string | null
  summary?: Record<string, unknown>
}

export interface Workflow {
  id: string
  task_id: string
  status: string
  current_stage: string | null
  degraded: boolean
  error: string | null
  stages: StageState[]
  created_at: string
  updated_at: string
}

export interface AuditTask {
  id: string
  project_id: string
  status: string
  mode: string
  config: Record<string, unknown>
  summary: Record<string, unknown>
  error: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  workflow?: Workflow
  finding_counts?: {
    total: number
    by_severity: Record<string, number>
    by_status: Record<string, number>
  }
  workflow_status?: string
  current_stage?: string | null
}

export interface Finding {
  id: string
  task_id: string
  project_id: string
  rule_id: string
  title: string
  category: string
  severity: Severity
  severity_rationale: string | null
  confidence: number
  status: FindingStatus
  verified: boolean
  location: { path: string; line: number; column?: number | null; end_line?: number | null }
  snippet: string | null
  message: string
  root_cause: string | null
  trigger_condition: string | null
  impact: string | null
  remediation: string | null
  cwe: string | null
  tags: string[]
  source: string
  validation_method: string
  validation: Record<string, unknown>
  evidence: Array<Record<string, unknown>>
  model_proposed: boolean
  created_at: string
  updated_at: string
  repair_count?: number
  latest_repair?: { id: string; attempt_no: number; status: string; strategy: string | null } | null
  history?: Array<{ from: string | null; to: string; reason: string | null; actor: string; at: string | null }>
  repairs?: RepairAttempt[]
}

export interface PatchInfo {
  id: string
  repair_attempt_id: string
  finding_id: string
  format: string
  content: string
  files: string[]
  lines_added: number
  lines_removed: number
  generator: string
  validation: Record<string, unknown>
  applied: boolean
  created_at: string
}

export interface TestInfo {
  id: string
  kind: string
  command: string[]
  status: string
  exit_code: number | null
  passed: number
  failed: number
  errors: number
  skipped: number
  duration_ms: number
  output_excerpt: string | null
  created_at: string
}

export interface RepairTestCounts {
  passed: number
  failed: number
  errors: number
  skipped: number
}

export interface RepairHandoff {
  available: boolean
  reason: string
  sha256: string | null
  source_sha256: string | null
  bytes: number
  baseline: RepairTestCounts | null
  regression: RepairTestCounts | null
}

export type RepairBrief = Pick<RepairAttempt,
  'id' | 'finding_id' | 'task_id' | 'attempt_no' | 'status' | 'strategy' | 'started_at' | 'finished_at'
> & { finding: { id: string; title: string; rule_id: string } | null }

export interface RepairAttempt {
  id: string
  finding_id: string
  task_id: string
  attempt_no: number
  status: string
  strategy: string | null
  error: string | null
  worktree_path: string | null
  test_summary: Record<string, unknown>
  review: Record<string, unknown> & { verdict?: string; reasons?: string[]; checks?: Record<string, boolean> }
  started_at: string
  finished_at: string | null
  patches: PatchInfo[]
  tests: TestInfo[]
  finding?: { id: string; rule_id: string; title: string; severity: string; status: string; location: { path: string; line: number } }
  /** Optional verified patch handoff metadata (0.3.0). Legacy records omit it. */
  handoff?: RepairHandoff | null
}

export interface AgentExecution {
  id: string
  task_id: string
  stage: string
  agent_name: string
  status: string
  provider_id: string | null
  model_name: string | null
  input_summary: Record<string, unknown>
  output: Record<string, unknown>
  tokens_in: number
  tokens_out: number
  latency_ms: number
  attempts: number
  degraded: boolean
  error: string | null
  created_at: string
  finished_at: string | null
}

export interface Report {
  id: string
  task_id: string
  format: string
  path: string | null
  created_at: string
  summary: {
    total_findings?: number
    by_severity?: Record<string, number>
    by_category?: Record<string, number>
    by_status?: Record<string, number>
    verified?: number
    model_proposed?: number
    fixed?: number
    verified_fixed?: number
    repairs?: { attempts: number; succeeded: number; by_status: Record<string, number> }
    degraded?: boolean
    notes?: string[]
  }
  project?: { name?: string; root_path?: string }
  project_name?: string | null
  project_id?: string | null
  task_status?: string | null
  content?: Record<string, unknown>
  markdown?: string
}

export type ComparisonKind = 'added' | 'changed' | 'removed' | 'unchanged'

export interface SnapshotHit {
  id: string
  rule_id: string
  category: string
  path: string
  line: number
  column: number | null
  severity: Severity
  status: FindingStatus
  verified: boolean
  title: string
}

export interface ReportComparisonCounts {
  added: number
  removed: number
  changed: number
  unchanged: number
}

export interface ReportComparisonItem {
  kind: ComparisonKind
  before: SnapshotHit | null
  after: SnapshotHit | null
}

export interface ReportComparison {
  report_id: string
  baseline_id: string
  counts: ReportComparisonCounts
  added_by_severity?: Partial<Record<Severity, number>>
  warnings: string[]
  items: ReportComparisonItem[]
  page: number
  page_size: number
  total: number
  pages: number
}

export interface TaskEvent {
  id: number | null
  type: string
  task_id: string | null
  payload: Record<string, unknown>
  /** Stream frames carry `ts`; events persisted by the API carry `created_at` instead. */
  ts?: string | null
  created_at?: string | null
  kind?: string
}

export interface AppConfig {
  data_dir: string
  database_url: string
  api_host: string
  api_port: number
  log_level: string
  config_file: string | null
  models: {
    providers: Array<Record<string, unknown>>
    routing: Record<string, string[]>
  }
  audit: Record<string, unknown>
  repair: Record<string, unknown>
  sandbox: Record<string, unknown>
  workflow: Record<string, unknown>
  runtime_overrides: Record<string, unknown>
}

export interface DoctorReport {
  status: string
  version: string
  platform: string
  checks: Array<{ name: string; status: string; detail: string }>
  providers: Array<{ provider_id: string; model: string; reachable: boolean; detail: string; latency_ms: number }>
  time: string
}
