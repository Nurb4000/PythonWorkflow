import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../../services/api'
import { I18nProvider } from '../../i18n'
import { WorkflowTestingPanel } from './WorkflowTestingPanel'

const steps = [
  { id: 101, title: 'Wait', step_type: 'delay', position: 0 },
  { id: 102, title: 'Mail', step_type: 'email', position: 1 },
]

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <I18nProvider>
        <WorkflowTestingPanel workflowId={5} steps={steps} />
      </I18nProvider>
    </QueryClientProvider>,
  )
}

describe('WorkflowTestingPanel', () => {
  const originalAdapter = api.defaults.adapter
  let calls: Array<{ url: string; method: string; data?: any }> = []

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    calls = []
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      const method = String(config.method || 'get').toLowerCase()
      const data = config.data ? JSON.parse(config.data) : undefined
      calls.push({ url, method, data })
      const ok = (payload: any) => ({ data: payload, status: 200, statusText: 'OK', headers: {}, config })
      if (url === '/workflows/5/test-cases' && method === 'get') {
        return ok({
          items: [{
            id: 21,
            name: 'High priority',
            description: 'ticket context',
            input_data: { ticket: 7 },
            expected_output: { ticket: 7 },
            enabled: true,
            last_run_passed: true,
          }],
          total: 1,
        })
      }
      if (url === '/workflows/5/test-cases' && method === 'post') {
        return ok({ message: 'Test case created', test_case: { id: 22, name: 'Smoke' } })
      }
      if (url === '/workflows/5/test-cases/run' && method === 'post') {
        return ok({
          workflow_id: 5, total: 1, run: 1, passed: 1, failed: 0, skipped: 0,
          results: [{ test_case_id: 21, name: 'High priority', passed: true, errors: [] }],
        })
      }
      if (url === '/workflows/5/test-cases/21/run' && method === 'post') {
        return ok({
          test_case_id: 21, name: 'High priority', passed: true, errors: [],
          final_context: { ticket: 7, delayed: true },
        })
      }
      if (url === '/workflows/5/debug/sessions' && method === 'post') {
        return ok({
          id: 11, status: 'paused', context: { ticket: 7 }, steps: [],
          next_step_id: 101, next_step_title: 'Wait',
          completed_steps: 0, total_steps: 2, errors: [], warnings: [],
        })
      }
      if (url === '/workflows/5/debug/sessions/11/step' && method === 'post') {
        return ok({
          id: 11, status: 'paused', context: { ticket: 7, delayed: true },
          steps: [{ step_id: 101, title: 'Wait', step_type: 'delay', status: 'simulated', route_taken: [] }],
          next_step_id: 102, next_step_title: 'Mail',
          completed_steps: 1, total_steps: 2, errors: [], warnings: [],
        })
      }
      if (url === '/workflows/5/debug/sessions/11/continue' && method === 'post') {
        return ok({
          id: 11, status: 'completed', context: { ticket: 7, delayed: true, email_sent: false },
          steps: [
            { step_id: 101, title: 'Wait', step_type: 'delay', status: 'simulated', route_taken: [] },
            { step_id: 102, title: 'Mail', step_type: 'email', status: 'simulated', route_taken: [] },
          ],
          next_step_id: null, completed_steps: 2, total_steps: 2, errors: [], warnings: [],
        })
      }
      return ok({})
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.removeItem('language')
  })

  it('starts a debug session, steps and continues while showing context', async () => {
    renderPanel()
    fireEvent.change(screen.getByLabelText('Pinned input (JSON)'), { target: { value: '{"ticket": 7}' } })
    fireEvent.click(screen.getByText('Start Debug'))

    await waitFor(() => {
      const startCall = calls.find((c) => c.url === '/workflows/5/debug/sessions')
      expect(startCall?.data).toMatchObject({ input_data: { ticket: 7 } })
    })
    const panel = screen.getByTestId('workflow-testing-panel')
    await waitFor(() => expect(panel.textContent).toContain('Next step:'))

    fireEvent.click(screen.getByText('Step'))
    await waitFor(() => expect(panel.textContent).toContain('"delayed": true'))
    expect(calls.some((c) => c.url === '/workflows/5/debug/sessions/11/step')).toBe(true)

    fireEvent.click(screen.getByText('Continue'))
    await waitFor(() => expect(panel.textContent).toContain('Status: completed'))
    expect(calls.some((c) => c.url === '/workflows/5/debug/sessions/11/continue')).toBe(true)
  })

  it('lists test cases, runs all and creates a new test case', async () => {
    renderPanel()
    fireEvent.click(screen.getByText('Test Cases'))
    await screen.findByText('High priority')
    expect(screen.getByText('Passed')).toBeTruthy()

    fireEvent.click(screen.getByText('Run All'))
    await screen.findByText('1 passed, 0 failed, 0 skipped')
    expect(calls.some((c) => c.url === '/workflows/5/test-cases/run' && c.method === 'post')).toBe(true)

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Smoke' } })
    fireEvent.change(screen.getByLabelText('Input (JSON)'), { target: { value: '{"ticket": 9}' } })
    fireEvent.change(screen.getByLabelText('Expected output (JSON)'), { target: { value: '{"ticket": 9}' } })
    fireEvent.click(screen.getByText('Save'))

    await screen.findByText('Test case saved.')
    const createCall = calls.find((c) => c.url === '/workflows/5/test-cases' && c.method === 'post')
    expect(createCall?.data).toMatchObject({
      name: 'Smoke',
      input_data: { ticket: 9 },
      expected_output: { ticket: 9 },
      enabled: true,
    })

    fireEvent.click(screen.getByText('Run'))
    await screen.findByText('High priority: Passed')
    expect(calls.some((c) => c.url === '/workflows/5/test-cases/21/run')).toBe(true)
  })
})
