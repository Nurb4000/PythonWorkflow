/**
 * Designer lint: offline checks for workflow draft steps. It mirrors the
 * runtime edge model (next_step_id(s), condition routes/default, on-failure
 * targets) and warns about common design mistakes before a workflow is saved.
 */

export type LintSeverity = 'error' | 'warning'

export type LintCode =
  | 'start_unknown'
  | 'unreachable'
  | 'dead_end'
  | 'missing_failure_route'
  | 'missing_timeout'
  | 'condition_no_routes'
  | 'condition_empty_expression'
  | 'condition_route_no_target'
  | 'webhook_missing_url'
  | 'webhook_bad_url'
  | 'webhook_private_url'
  | 'webhook_unvalidated'

export interface LintIssue {
  id: string
  severity: LintSeverity
  code: LintCode
  stepId?: number
  stepTitle?: string
  params?: Record<string, string | number>
}

export interface LintStep {
  id: number
  step_type: string
  definition?: Record<string, any> | null
  title?: string
  condition_expr?: string
  is_enabled?: boolean
  max_retries?: number
  failure_hook_url?: string
}

export interface LintInput {
  steps: LintStep[]
  startStepIds?: Array<number | string> | null
}

const CONDITION_TYPES = new Set(['condition', 'ai_condition'])
const RISKY_TYPES = new Set([
  'api_call', 'database_query', 'custom_code', 'webhook', 'email', 'sub_workflow', 'cmdb_update', 'report',
])
const TIMEOUT_FIELDS: Record<string, string> = {
  webhook: 'timeout',
  custom_code: 'timeout',
  sub_workflow: 'timeout_seconds',
}
const PRIVATE_HOST_PATTERN =
  /^(localhost|127\.|10\.|192\.168\.|169\.254\.|0\.0\.0\.0|\[::1\]|::1)/i

const toId = (value: any): number | null => {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && /^-?\d+$/.test(value.trim())) return Number(value.trim())
  return null
}

const isObject = (value: any): value is Record<string, any> =>
  Boolean(value) && typeof value === 'object' && !Array.isArray(value)

/** Outgoing target step ids for one step, following the engine's edge model. */
export function outgoingTargets(step: LintStep, knownIds: Set<number>): Set<number> {
  const targets = new Set<number>()
  const def = isObject(step.definition) ? step.definition : {}
  const add = (value: any) => {
    const id = toId(value)
    if (id != null && knownIds.has(id)) targets.add(id)
  }

  if (CONDITION_TYPES.has(step.step_type)) {
    for (const route of Array.isArray(def.routes) ? def.routes : []) {
      if (isObject(route)) add(route.target_step_id)
    }
    add(def.default_target_step_id)
    add(def.on_true)
    add(def.on_false)
  }
  for (const value of Array.isArray(def.next_step_ids) ? def.next_step_ids : []) {
    add(value)
  }
  add(def.next_step_id)
  add(def.on_failure_target_step_id)
  return targets
}

/** Incoming source ids: normal predecessors plus join sources. */
function incomingSources(step: LintStep): Set<number> {
  const def = isObject(step.definition) ? step.definition : {}
  const sources = new Set<number>()
  if (step.step_type !== 'join' || !Array.isArray(def.sources)) return sources
  for (const source of def.sources) {
    if (!isObject(source)) continue
    const id = toId(source.step_id)
    if (id != null) sources.add(id)
  }
  return sources
}

function webhookUrlIssue(url: string, step: LintStep): Omit<LintIssue, 'id' | 'stepId' | 'stepTitle'> | null {
  if (!url) {
    return { severity: 'error', code: 'webhook_missing_url' }
  }
  if (!/^https?:\/\//i.test(url)) {
    return { severity: 'error', code: 'webhook_bad_url' }
  }
  try {
    const host = new URL(url).hostname
    if (PRIVATE_HOST_PATTERN.test(host)) {
      return { severity: 'warning', code: 'webhook_private_url' }
    }
  } catch {
    return { severity: 'error', code: 'webhook_bad_url' }
  }
  void step
  return null
}

export function lintWorkflow(input: LintInput): LintIssue[] {
  const issues: LintIssue[] = []
  const steps = Array.isArray(input.steps) ? input.steps : []
  const knownIds = new Set(steps.map((step) => step.id))
  const stepTitle = (step: LintStep) => step.title || `#${step.id}`

  const push = (
    step: LintStep | null,
    issue: Omit<LintIssue, 'id' | 'stepId' | 'stepTitle'>,
    key?: string,
  ) => {
    const stepId = step?.id
    const title = step ? stepTitle(step) : undefined
    issues.push({
      ...issue,
      id: `${stepId ?? 'wf'}-${issue.code}-${key ?? ''}`,
      stepId,
      stepTitle: title,
    })
  }

  // Outgoing edges for every step (plus join sources as incoming edges).
  const outgoing = new Map<number, Set<number>>()
  const incoming = new Map<number, Set<number>>()
  for (const step of steps) {
    outgoing.set(step.id, outgoingTargets(step, knownIds))
    incoming.set(step.id, new Set())
  }
  for (const step of steps) {
    for (const target of outgoing.get(step.id) || []) {
      incoming.get(target)?.add(step.id)
    }
    for (const source of incomingSources(step)) {
      if (!knownIds.has(source)) continue
      outgoing.get(source)?.add(step.id)
      incoming.get(step.id)?.add(source)
    }
  }

  // Reachability from configured start steps. Without configuration, treat
  // steps with no incoming edge as roots so a brand-new draft is not flooded.
  const configuredStarts = (Array.isArray(input.startStepIds) ? input.startStepIds : [])
    .map((value) => ({ value, id: toId(value) }))
  const startIds: number[] = []
  for (const start of configuredStarts) {
    if (start.id != null && knownIds.has(start.id)) {
      startIds.push(start.id)
    } else {
      push(null, {
        severity: 'error',
        code: 'start_unknown',
        params: { ref: String(start.value) },
      }, String(start.value))
    }
  }
  if (startIds.length === 0 && configuredStarts.length === 0) {
    for (const step of steps) {
      if ((incoming.get(step.id)?.size || 0) === 0) startIds.push(step.id)
    }
  }
  if (startIds.length > 0) {
    const reachable = new Set<number>()
    const stack = [...startIds]
    while (stack.length > 0) {
      const current = stack.pop() as number
      if (reachable.has(current)) continue
      reachable.add(current)
      for (const next of outgoing.get(current) || []) {
        if (!reachable.has(next)) stack.push(next)
      }
    }
    for (const step of steps) {
      if (!reachable.has(step.id)) {
        push(step, { severity: 'warning', code: 'unreachable' })
      }
    }
  }

  for (const step of steps) {
    const def = isObject(step.definition) ? step.definition : {}
    const targets = outgoing.get(step.id) || new Set<number>()

    // Dead end: any non-end step without an outgoing connection.
    if (step.step_type !== 'end' && targets.size === 0) {
      push(step, { severity: 'warning', code: 'dead_end' })
    }

    // Risky steps should have a failure route or failure hook.
    if (RISKY_TYPES.has(step.step_type)) {
      const hasFailureTarget = def.on_failure_target_step_id != null && def.on_failure_target_step_id !== ''
      const hasFailureHook = Boolean(step.failure_hook_url && String(step.failure_hook_url).trim())
      if (!hasFailureTarget && !hasFailureHook) {
        push(step, { severity: 'warning', code: 'missing_failure_route' })
      }
    }

    // Steps with a configurable timeout should set one.
    const timeoutField = TIMEOUT_FIELDS[step.step_type]
    if (timeoutField) {
      const value = def[timeoutField]
      const numeric = typeof value === 'number' ? value : toId(value)
      if (numeric == null || numeric <= 0) {
        push(step, {
          severity: 'warning',
          code: 'missing_timeout',
          params: { field: timeoutField },
        })
      }
    }

    // Condition steps: routes need expressions and targets.
    if (CONDITION_TYPES.has(step.step_type)) {
      const routes = Array.isArray(def.routes) ? def.routes : []
      const legacyOnTrue = def.on_true != null
      const legacyOnFalse = def.on_false != null
      if (routes.length === 0 && !legacyOnTrue && !legacyOnFalse && def.default_target_step_id == null) {
        push(step, { severity: 'warning', code: 'condition_no_routes' })
      } else if (routes.length === 0 && legacyOnTrue && !String(step.condition_expr || def.expression || '').trim()) {
        push(step, { severity: 'error', code: 'condition_empty_expression' }, 'legacy')
      }
      routes.forEach((route: any, index: number) => {
        if (!isObject(route)) {
          push(step, { severity: 'warning', code: 'condition_route_no_target' }, String(index))
          return
        }
        if (!String(route.expression || '').trim()) {
          push(step, { severity: 'error', code: 'condition_empty_expression' }, String(index))
        }
        const target = toId(route.target_step_id)
        if (target == null || !knownIds.has(target)) {
          push(step, { severity: 'warning', code: 'condition_route_no_target' }, String(index))
        }
      })
    }

    // Webhook steps: URL and response handling.
    if (step.step_type === 'webhook') {
      const url = typeof def.url === 'string' ? def.url.trim() : ''
      const urlIssue = webhookUrlIssue(url, step)
      if (urlIssue) push(step, urlIssue)
      const hasFailureTarget = def.on_failure_target_step_id != null && def.on_failure_target_step_id !== ''
      const hasFailureHook = Boolean(step.failure_hook_url && String(step.failure_hook_url).trim())
      if (!hasFailureTarget && !hasFailureHook) {
        push(step, { severity: 'warning', code: 'webhook_unvalidated' })
      }
    }
  }

  return issues
}
