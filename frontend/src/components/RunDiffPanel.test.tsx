import React from 'react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { I18nProvider } from '../i18n'
import { RunDiffPanel } from './RunDiffPanel'

const diffMock = vi.fn()
vi.mock('../services/api', () => ({
  runApi: {
    diff: (...args: any[]) => diffMock(...args),
  },
}))

const sampleDiff = {
  same_workflow: true,
  run_a: { id: 2, workflow_name: 'Demo', status: 'failed', duration_seconds: 1.5, error_message: 'boom' },
  run_b: { id: 1, workflow_name: 'Demo', status: 'completed', duration_seconds: 2, error_message: '' },
  input_changes: [{ path: 'order', kind: 'changed', before: 1, after: 2 }],
  output_changes: [],
  error_changed: true,
  steps: [
    {
      only_in: null, step_id: 5, title: 'Call API', step_type: 'api_call', position: 0,
      status_a: 'failed', status_b: 'completed', duration_a: 1.5, duration_b: 2,
      route_a: [], route_b: [], error_a: 'boom', error_b: '', error_changed: true,
      input_changes: [], output_changes: [{ path: 'result', kind: 'changed', before: 'old', after: 'new' }],
      changed: true,
    },
    {
      only_in: 'b', step_id: 6, title: 'Only B', step_type: 'end', position: 1,
      status_a: null, status_b: 'completed', duration_a: null, duration_b: 0,
      route_a: [], route_b: [], error_a: null, error_b: '',
      input_changes: [], output_changes: [], changed: true,
    },
  ],
  summary: {
    identical: false, status_changed: true, input_changed: true, output_changed: false,
    error_changed: true, steps_total: 2, steps_changed: 2, steps_unchanged: 0,
    steps_only_a: 0, steps_only_b: 1,
  },
}

describe('RunDiffPanel', () => {
  beforeEach(() => {
    diffMock.mockReset()
  })

  it('compares a run with another run and shows changes', async () => {
    diffMock.mockResolvedValue({ data: sampleDiff })
    render(
      <I18nProvider>
        <RunDiffPanel runId={2} />
      </I18nProvider>,
    )
    fireEvent.change(screen.getByLabelText('Other run ID'), { target: { value: '1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))

    await waitFor(() => expect(diffMock).toHaveBeenCalledWith(2, 1))
    expect(await screen.findByText('2 of 2 steps changed.')).toBeTruthy()
    expect(screen.getByText('Call API')).toBeTruthy()
    expect(screen.getByText('Only B')).toBeTruthy()
    expect(screen.getByText('order')).toBeTruthy()
    expect(screen.getByText('old')).toBeTruthy()
    expect(screen.getByText('new')).toBeTruthy()
  })

  it('shows the API error detail and rejects an empty ID', async () => {
    diffMock.mockRejectedValue({ response: { data: { detail: 'Runs belong to different workflows' } } })
    render(
      <I18nProvider>
        <RunDiffPanel runId={2} />
      </I18nProvider>,
    )
    const button = screen.getByRole('button', { name: 'Compare' })
    expect((button as HTMLButtonElement).disabled).toBe(true)

    fireEvent.change(screen.getByLabelText('Other run ID'), { target: { value: '9' } })
    fireEvent.click(button)
    expect(await screen.findByText('Runs belong to different workflows')).toBeTruthy()
  })
})
