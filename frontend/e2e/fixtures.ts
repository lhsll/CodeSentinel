/**
 * FIXED LOCAL FIXTURE DATA for the browser regression suite.
 *
 * Everything in this file is static sample data served by Playwright `page.route` interception.
 * It is NOT a live CodeSentinel API, NOT a real project and must never be described as real backend
 * output. Every entity is intentionally labelled `[FIXTURE]` / `fixture-*` so screenshots and page
 * text make the difference obvious.
 */

export const FIXTURE_LABEL = 'FIXTURE DATA — static local samples intercepted by the browser; not a live API'

export const health = {
  status: 'ok',
  version: '0.1.0-fixture',
  database: 'ok',
  providers_available: ['fixture-provider'],
  time: '2026-01-01T00:00:00Z',
}

export const project = {
  id: 'proj-fixture-1',
  name: '[FIXTURE] demo-repo',
  root_path: '/fixtures/demo-repo',
  primary_language: 'TypeScript',
  languages: [{ language: 'TypeScript', files: 12, lines: 320, bytes: 9000 }],
  ecosystems: ['node'],
  test_frameworks: ['vitest'],
  test_command: ['npm', 'test'],
  has_tests: true,
  source_files: 12,
  total_lines: 320,
  entry_points: ['src/index.ts'],
  manifests: ['package.json'],
  git: { dirty: false },
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  last_audit_at: '2026-01-02T00:00:00Z',
  audit_count: 1,
}

export const findings = [
  {
    id: 'finding-fixture-1',
    task_id: 'task-fixture-1',
    project_id: 'proj-fixture-1',
    rule_id: 'CS-F001',
    title: '[FIXTURE] Off-by-one in pagination helper',
    category: 'bug',
    severity: 'P1',
    severity_rationale: 'Fixture severity rationale',
    confidence: 0.82,
    status: 'detected',
    verified: false,
    location: { path: 'src/pagination.ts', line: 42 },
    snippet: 'for (let i = 0; i <= pageSize; i++) {}',
    message: 'Fixture finding message for regression testing.',
    root_cause: 'Fixture root cause',
    trigger_condition: 'When page size equals total items',
    impact: 'Last item is duplicated in results',
    remediation: 'Use a strict less-than comparison',
    cwe: null,
    tags: ['fixture', 'correctness'],
    source: 'fixture',
    validation_method: 'fixture-static',
    validation: {},
    evidence: [],
    model_proposed: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    history: [{ from: null, to: 'detected', reason: 'fixture created', actor: 'fixture', at: '2026-01-01T00:00:00Z' }],
  },
  {
    id: 'finding-fixture-2',
    task_id: 'task-fixture-1',
    project_id: 'proj-fixture-1',
    rule_id: 'CS-F002',
    title: '[FIXTURE] Redundant array copy in hot loop',
    category: 'performance',
    severity: 'P2',
    severity_rationale: 'Fixture severity rationale',
    confidence: 0.7,
    status: 'confirmed',
    verified: true,
    location: { path: 'src/loop.ts', line: 7 },
    snippet: 'const copy = [...items]',
    message: 'Fixture performance finding.',
    root_cause: null,
    trigger_condition: null,
    impact: null,
    remediation: null,
    cwe: null,
    tags: ['fixture', 'performance'],
    source: 'fixture',
    validation_method: 'fixture-static',
    validation: {},
    evidence: [],
    model_proposed: true,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
]

export const patch = {
  id: 'patch-fixture-1',
  repair_attempt_id: 'repair-fixture-1',
  finding_id: 'finding-fixture-2',
  format: 'diff',
  content: '--- a/src/loop.ts\n+++ b/src/loop.ts\n@@ -1 +1 @@\n-const copy = [...items]\n+const view = items',
  files: ['src/loop.ts'],
  lines_added: 1,
  lines_removed: 1,
  generator: 'fixture-generator',
  validation: {},
  applied: true,
  created_at: '2026-01-01T00:00:00Z',
}

export const repair = {
  id: 'repair-fixture-1',
  finding_id: 'finding-fixture-2',
  task_id: 'task-fixture-1',
  attempt_no: 1,
  status: 'succeeded',
  strategy: 'inline-copy',
  error: null,
  worktree_path: '/tmp/fixture-worktree',
  test_summary: { passed: 12, failed: 0 },
  review: { verdict: 'approve', reasons: [], checks: { tests_pass: true, patch_scoped: true } },
  started_at: '2026-01-01T00:00:00Z',
  finished_at: '2026-01-01T00:01:00Z',
  patches: [patch],
  tests: [
    {
      id: 'test-fixture-1',
      kind: 'unit',
      command: ['npm', 'test'],
      status: 'passed',
      exit_code: 0,
      passed: 12,
      failed: 0,
      errors: 0,
      skipped: 0,
      duration_ms: 1234,
      output_excerpt: null,
      created_at: '2026-01-01T00:00:00Z',
    },
  ],
  finding: { id: 'finding-fixture-2', rule_id: 'CS-F002', title: '[FIXTURE] Redundant array copy in hot loop', severity: 'P2', status: 'confirmed', location: { path: 'src/loop.ts', line: 7 } },
}

export const task = {
  id: 'task-fixture-1',
  project_id: 'proj-fixture-1',
  status: 'completed',
  mode: 'audit_fix',
  config: {},
  summary: { notes: ['Fixture workflow finished'] },
  error: null,
  created_at: '2026-01-01T00:00:00Z',
  started_at: '2026-01-01T00:00:01Z',
  finished_at: '2026-01-01T00:05:00Z',
  workflow: {
    id: 'wf-fixture-1',
    task_id: 'task-fixture-1',
    status: 'succeeded',
    current_stage: 'final_reporting',
    degraded: false,
    error: null,
    stages: [
      { key: 'initialize', stage: 'initialize', status: 'succeeded', duration_ms: 100 },
      { key: 'project_discovery', stage: 'project_discovery', status: 'succeeded', duration_ms: 200 },
      { key: 'static_analysis', stage: 'static_analysis', status: 'failed', error: 'fixture analyzer timeout' },
    ],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:05:00Z',
  },
  finding_counts: { total: 2, by_severity: { P1: 1, P2: 1 }, by_status: { detected: 1, confirmed: 1 } },
  current_stage: 'final_reporting',
}

export const events = [
  { id: 1, type: 'task_started', task_id: 'task-fixture-1', payload: { fixture: true }, ts: '2026-01-01T00:00:01Z', kind: 'event' },
  { id: 2, type: 'task_completed', task_id: 'task-fixture-1', payload: { fixture: true, findings: 2 }, ts: '2026-01-01T00:05:00Z', kind: 'event' },
]

export const reportMarkdown = [
  '# FIXTURE Report (fixed local sample)',
  '',
  'Static fixture markdown used by the browser regression suite. **Not a live API response.**',
  '',
  '<script>window.__fixtureXss = true</script>',
  '',
  '<img src="x" onerror="window.__fixtureXss = true" />',
  '',
  '[unsafe link](javascript:alert(1)) [safe link](https://example.invalid/fixture)',
  '',
  '| Metric | Value |',
  '| --- | --- |',
  '| Findings | 2 |',
].join('\n')

export const report = {
  id: 'report-fixture-1',
  task_id: 'task-fixture-1',
  format: 'markdown',
  path: '/fixtures/report-fixture-1.md',
  created_at: '2026-01-01T00:05:00Z',
  summary: {
    total_findings: 2,
    by_severity: { P1: 1, P2: 1 },
    verified: 1,
    verified_fixed: 1,
    repairs: { attempts: 1, succeeded: 1, by_status: { succeeded: 1 } },
    degraded: false,
  },
  project_name: '[FIXTURE] demo-repo',
  markdown: reportMarkdown,
}

export const agents = [
  {
    id: 'agent-fixture-1',
    task_id: 'task-fixture-1',
    stage: 'ai_audit#r1',
    agent_name: '[FIXTURE] correctness-reviewer',
    status: 'succeeded',
    provider_id: 'fixture-provider',
    model_name: 'fixture-model',
    input_summary: {},
    output: { summary: 'Reviewed 12 fixture files' },
    tokens_in: 1200,
    tokens_out: 300,
    latency_ms: 850,
    attempts: 1,
    degraded: false,
    error: null,
    created_at: '2026-01-01T00:00:00Z',
    finished_at: '2026-01-01T00:00:01Z',
  },
  {
    id: 'agent-fixture-2',
    task_id: 'task-fixture-1',
    stage: 'finding_validation',
    agent_name: '[FIXTURE] validator',
    status: 'failed',
    provider_id: null,
    model_name: null,
    input_summary: {},
    output: {},
    tokens_in: 0,
    tokens_out: 0,
    latency_ms: 10,
    attempts: 2,
    degraded: true,
    error: 'fixture provider unavailable',
    created_at: '2026-01-01T00:00:00Z',
    finished_at: '2026-01-01T00:00:01Z',
  },
]

export const config = {
  data_dir: '/fixtures/data',
  database_url: 'sqlite:////fixtures/data/fixture.db',
  api_host: '127.0.0.1',
  api_port: 8765,
  log_level: 'INFO',
  config_file: null,
  models: {
    providers: [{ id: 'fixture-provider', type: 'openai_compatible', model: 'fixture-model', base_url: 'http://127.0.0.1:9', api_key_set: true, enabled: true }],
    routing: {},
  },
  audit: { max_files: 100, max_ai_files: 3 },
  repair: { max_attempts_per_finding: 2, run_tests: true, require_review: true },
  sandbox: { timeout_s: 30, allow_network: false },
  workflow: { max_stage_retries: 1 },
  runtime_overrides: {},
}

export const doctor = {
  status: 'ok',
  version: '0.1.0-fixture',
  platform: 'linux-fixture',
  checks: [
    { name: 'database', status: 'ok', detail: 'fixture database reachable' },
    { name: 'sandbox', status: 'warn', detail: 'fixture sandbox limited' },
  ],
  providers: [],
  time: '2026-01-01T00:00:00Z',
}

export const page = <T,>(items: T[], total = items.length) => ({ items, total, page: 1, page_size: 50, pages: total > 0 ? 1 : 0 })

export const fixtureError = { error: { code: 'fixture_unavailable', message: 'Fixture API deliberately unavailable (fixed local fixture, not a live API)' } }
