import { describe, it, expect } from 'vitest'
import { lintWorkflow, outgoingTargets, LintStep } from './workflowLint'

const codes = (issues: ReturnType<typeof lintWorkflow>) => issues.map((issue) => issue.code)

describe('lintWorkflow', () => {
  it('reports no issues for a connected delay -> end chain', () => {
    const steps: LintStep[] = [
      { id: 1, step_type: 'delay', definition: { seconds: 1, next_step_ids: [2] } },
      { id: 2, step_type: 'end', definition: {} },
    ]
    expect(lintWorkflow({ steps, startStepIds: [1] })).toEqual([])
  })

  it('warns on unreachable steps and unknown start steps', () => {
    const steps: LintStep[] = [
      { id: 1, step_type: 'delay', definition: { seconds: 1, next_step_ids: [2] } },
      { id: 2, step_type: 'end', definition: {} },
      { id: 3, step_type: 'delay', definition: { seconds: 1, next_step_ids: [2] }, title: 'Orphan' },
    ]
    const issues = lintWorkflow({ steps, startStepIds: [1] })
    expect(issues).toHaveLength(1)
    expect(issues[0]).toMatchObject({ code: 'unreachable', stepId: 3, stepTitle: 'Orphan', severity: 'warning' })

    const badStart = lintWorkflow({ steps, startStepIds: [99] })
    expect(codes(badStart)).toContain('start_unknown')
  })

  it('warns on dead ends, missing failure routes and missing timeouts', () => {
    const steps: LintStep[] = [
      { id: 1, step_type: 'api_call', definition: { method: 'GET', url: 'https://example.com' } },
      { id: 2, step_type: 'custom_code', definition: { code: 'output = {}' } },
      { id: 3, step_type: 'delay', definition: { seconds: 1 } },
    ]
    const issues = lintWorkflow({ steps, startStepIds: [1] })
    const forStep = (id: number) => issues.filter((i) => i.stepId === id).map((i) => i.code)

    expect(forStep(1)).toContain('missing_failure_route')
    expect(forStep(1)).toContain('dead_end')
    expect(forStep(2)).toContain('missing_timeout')
    expect(forStep(3)).toContain('dead_end')

    const safe = lintWorkflow({
      steps: [{
        id: 1,
        step_type: 'api_call',
        definition: { url: 'https://example.com', next_step_id: 2, on_failure_target_step_id: 2 },
      }, { id: 2, step_type: 'end', definition: {} }],
      startStepIds: [1],
    })
    expect(safe).toEqual([])
  })

  it('checks condition routes', () => {
    const steps: LintStep[] = [
      {
        id: 1,
        step_type: 'condition',
        definition: {
          routes: [
            { expression: '', target_step_id: 2 },
            { expression: 'data["x"] > 1', target_step_id: null },
          ],
        },
      },
      { id: 2, step_type: 'end', definition: {} },
    ]
    const issues = lintWorkflow({ steps, startStepIds: [1] })
    expect(codes(issues)).toContain('condition_empty_expression')
    expect(codes(issues)).toContain('condition_route_no_target')

    const noRoutes = lintWorkflow({
      steps: [{ id: 1, step_type: 'condition', definition: {} }],
      startStepIds: [1],
    })
    expect(codes(noRoutes)).toContain('condition_no_routes')
  })

  it('checks webhook URLs and response validation', () => {
    const missing = lintWorkflow({
      steps: [{ id: 1, step_type: 'webhook', definition: {} }],
      startStepIds: [1],
    })
    expect(codes(missing)).toContain('webhook_missing_url')
    expect(codes(missing)).toContain('webhook_unvalidated')

    const badScheme = lintWorkflow({
      steps: [{ id: 1, step_type: 'webhook', definition: { url: 'ftp://example.com' } }],
      startStepIds: [1],
    })
    expect(codes(badScheme)).toContain('webhook_bad_url')

    const privateUrl = lintWorkflow({
      steps: [{
        id: 1,
        step_type: 'webhook',
        definition: { url: 'http://localhost:8080/hook', timeout: 10, on_failure_target_step_id: 2, next_step_ids: [2] },
      }, { id: 2, step_type: 'end', definition: {} }],
      startStepIds: [1],
    })
    expect(codes(privateUrl)).toContain('webhook_private_url')
    expect(codes(privateUrl)).not.toContain('webhook_unvalidated')

    const good = lintWorkflow({
      steps: [{
        id: 1,
        step_type: 'webhook',
        definition: { url: 'https://example.com/hook', timeout: 10, on_failure_target_step_id: 2, next_step_ids: [2] },
      }, { id: 2, step_type: 'end', definition: {} }],
      startStepIds: [1],
    })
    expect(good).toEqual([])
  })

  it('treats join sources as incoming edges and condition defaults as outgoing edges', () => {
    const steps: LintStep[] = [
      { id: 1, step_type: 'delay', definition: { seconds: 1 } },
      { id: 2, step_type: 'join', definition: { sources: [{ step_id: 1 }], next_step_ids: [3] } },
      { id: 3, step_type: 'end', definition: {} },
    ]
    expect(Array.from(outgoingTargets(steps[0], new Set([1, 2, 3])))).toEqual([])
    // Step 1 reaches step 2 through the join's sources list.
    const issues = lintWorkflow({ steps, startStepIds: [1] })
    expect(issues.some((i) => i.code === 'unreachable')).toBe(false)

    const cond: LintStep = {
      id: 4,
      step_type: 'condition',
      definition: { routes: [{ expression: 'a', target_step_id: 5 }], default_target_step_id: 6 },
    }
    expect(outgoingTargets(cond, new Set([4, 5, 6]))).toEqual(new Set([5, 6]))
  })
})
