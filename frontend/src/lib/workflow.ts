import type { AuditTask } from '../api/types'

const beforeRepair = [
  'initialize', 'project_discovery', 'project_understanding', 'static_analysis', 'ai_audit',
  'finding_validation', 'finding_deduplication', 'severity_assessment', 'repair_planning',
]
const repairSteps = [
  'patch_generation', 'patch_validation', 'isolated_execution', 'regression_testing', 'independent_review',
]

/** Mirror the execution plan, not the insertion order of a database JSON object.
 * Keep legacy and future records visible, but never count a placeholder twice. */
export function workflowRows(task: AuditTask) {
  const states = new Map((task.workflow?.stages ?? []).map(s => [s.key, s]))
  const plan = states.get('initialize')?.summary?.plan as {repair_enabled?: boolean} | undefined
  const enabled = plan?.repair_enabled ?? (task.mode === 'audit_fix')
  const rounds = new Set<number>()
  for (const key of states.keys()) {
    const match = /#r([1-9]\d*)$/.exec(key)
    if (match && repairSteps.includes(key.split('#')[0])) rounds.add(Number(match[1]))
  }
  if (enabled) rounds.add(1)
  const keys = [...beforeRepair]
  for (const round of [...rounds].sort((a,b) => a-b)) {
    for (const step of repairSteps) {
      const key = `${step}#r${round}`
      keys.push(round === 1 && states.has(step) && !states.has(key) ? step : key)
    }
  }
  const planned = new Set([...keys,'final_reporting'])
  for (const key of states.keys()) if (!planned.has(key)) keys.push(key)
  keys.push('final_reporting')
  const done = keys.filter(key => ['succeeded','skipped'].includes(states.get(key)?.status ?? '')).length
  return { orderedKeys: keys, stageMap: states, progress: Math.round(100 * done / keys.length) }
}
