import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { WorkflowRunsAdmin } from './WorkflowRunsAdmin'

const runs = [
  {
    id: 104,
    workflow_id: 5,
    workflow_name: 'Order Sync',
    status: 'running',
    triggered_by: 'manual',
    started_at: '2026-12-31T10:00:00Z',
    completed_at: null,
    created_at: '2026-12-31T09:59:00Z',
    error_message: '',
    steps_total: 2,
    steps_completed: 1,
    steps_failed: 0,
    steps_running: 1,
    steps_pending: 0,
    steps_skipped: 0,
  },
  {
    id: 101,
    workflow_id: 5,
    workflow_name: 'Order Sync',
    status: 'failed',
    triggered_by: 'user:2',
    started_at: '2026-12-31T09:00:00Z',
    completed_at: '2026-12-31T09:01:00Z',
    created_at: '2026-12-31T08:59:00Z',
    error_message: 'boom',
    steps_total: 2,
    steps_completed: 1,
    steps_failed: 1,
    steps_running: 0,
    steps_pending: 0,
    steps_skipped: 0,
  },
  {
    id: 105,
    workflow_id: 8,
    workflow_name: 'Old Flow',
    status: 'failed',
    triggered_by: 'manual',
    started_at: '2026-12-31T08:00:00Z',
    completed_at: '2026-12-31T08:01:00Z',
    created_at: '2026-12-31T07:59:00Z',
    error_message: 'inactive wf',
    steps_total: 1,
    steps_completed: 0,
    steps_failed: 1,
    steps_running: 0,
    steps_pending: 0,
    steps_skipped: 0,
  },
  {
    id: 102,
    workflow_id: 5,
    workflow_name: 'Order Sync',
    status: 'completed',
    triggered_by: 'manual',
    started_at: '2026-12-31T07:00:00Z',
    completed_at: '2026-12-31T07:01:00Z',
    created_at: '2026-12-31T06:59:00Z',
    error_message: '',
    steps_total: 2,
    steps_completed: 2,
    steps_failed: 0,
    steps_running: 0,
    steps_pending: 0,
    steps_skipped: 0,
  },
]

describe('WorkflowRunsAdmin', () => {
  const originalAdapter = api.defaults.adapter
  let calls: Array<{ url: string; method: string; data?: any }> = []

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    localStorage.removeItem('columns:admin-runs')
    calls = []
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      const method = String(config.method || 'get').toLowerCase()
      const data = config.data ? JSON.parse(config.data) : undefined
      calls.push({ url, method, data })
      const ok = (payload: any) => ({ data: payload, status: 200, statusText: 'OK', headers: {}, config })
      if (url === '/admin/runs' && method === 'get') return ok(runs)
      if (url === '/bulk/runs/cancel' && method === 'post') {
        return ok({ cancelled: [104], failed: [], cancelled_count: 1, failed_count: 0 })
      }
      if (url === '/bulk/runs/retry' && method === 'post') {
        return ok({
          retried: [{ run_id: 101, new_run_id: 501 }],
          failed: [{ run_id: 105, error: 'Workflow 8 is not active' }],
          retried_count: 1,
          failed_count: 1,
        })
      }
      return ok({})
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.removeItem('language')
    localStorage.removeItem('columns:admin-runs')
  })

  const renderPage = () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <I18nProvider>
            <WorkflowRunsAdmin />
          </I18nProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('cancels selected active runs in bulk', async () => {
    renderPage()
    await screen.findByLabelText('Select run #104')
    fireEvent.click(screen.getByLabelText('Select run #104'))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel selected (1)' }))

    expect(await screen.findByText('Cancelled 1 run(s).')).toBeTruthy()
    await waitFor(() => {
      const call = calls.find(c => c.url === '/bulk/runs/cancel' && c.method === 'post')
      expect(call?.data).toEqual({ run_ids: [104] })
    })
  })

  it('retries selected failed runs in bulk and shows partial failures', async () => {
    renderPage()
    await screen.findByLabelText('Select run #104')
    fireEvent.click(screen.getByRole('button', { name: 'All' }))
    await screen.findByLabelText('Select run #101')
    expect((screen.getByLabelText('Select run #102') as HTMLInputElement).disabled).toBe(true)

    fireEvent.click(screen.getByLabelText('Select all runs'))
    expect(screen.getByRole('button', { name: 'Retry selected (2)' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Retry selected (2)' }))

    expect(await screen.findByText('Retried 1 run(s).')).toBeTruthy()
    expect(screen.getByText('Run #101 -> new run #501')).toBeTruthy()
    expect(screen.getByText('#105: Workflow 8 is not active')).toBeTruthy()
    await waitFor(() => {
      const call = calls.find(c => c.url === '/bulk/runs/retry' && c.method === 'post')
      expect(call?.data).toEqual({ run_ids: [101, 105] })
    })
  })
})
