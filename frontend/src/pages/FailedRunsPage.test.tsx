import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { FailedRunsPage } from './FailedRunsPage'

describe('FailedRunsPage', () => {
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
      if (url === '/portal/failed-runs' && method === 'get') {
        return ok({
          items: [
            {
              id: 101,
              workflow_id: 5,
              workflow_name: 'Order Sync',
              status: 'failed',
              triggered_by: 'user:2',
              started_at: null,
              completed_at: '2026-12-31T10:00:00Z',
              created_at: '2026-12-31T09:59:00Z',
              error_message: 'boom',
              can_retry: true,
            },
            {
              id: 105,
              workflow_id: 8,
              workflow_name: 'Old Flow',
              status: 'failed',
              triggered_by: 'manual',
              started_at: null,
              completed_at: '2026-12-31T08:00:00Z',
              created_at: '2026-12-31T07:59:00Z',
              error_message: 'inactive wf',
              can_retry: false,
            },
          ],
          total: 2,
        })
      }
      if (url === '/portal/failed-runs/retry' && method === 'post') {
        return ok({
          retried: [{ run_id: 101, new_run_id: 501 }],
          failed: [],
          retried_count: 1,
          failed_count: 0,
        })
      }
      return ok({})
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.removeItem('language')
  })

  const renderPage = () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <I18nProvider>
            <FailedRunsPage />
          </I18nProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
  }

  it('lists failed runs, disables retry for inactive workflows and retries selected runs', async () => {
    renderPage()
    await screen.findByText('#101')
    expect(screen.getByText('Order Sync')).toBeTruthy()
    expect(screen.getByText('Old Flow')).toBeTruthy()
    expect(screen.getByText('boom')).toBeTruthy()
    expect((screen.getByLabelText('Select run #105') as HTMLInputElement).disabled).toBe(true)

    fireEvent.click(screen.getByLabelText('Select run #101'))
    fireEvent.click(screen.getByRole('button', { name: 'Retry selected (1)' }))

    expect(await screen.findByText('Retried 1 run(s).')).toBeTruthy()
    expect(screen.getByText('Run #101 -> new run #501')).toBeTruthy()
    await waitFor(() => {
      const retryCall = calls.find(c => c.url === '/portal/failed-runs/retry' && c.method === 'post')
      expect(retryCall?.data).toEqual({ run_ids: [101] })
    })
  })

  it('retries a single run from its row action', async () => {
    renderPage()
    await screen.findByText('#101')
    const retryButtons = screen.getAllByRole('button', { name: 'Retry' })
    fireEvent.click(retryButtons[0])
    await waitFor(() => {
      const retryCall = calls.find(c => c.url === '/portal/failed-runs/retry' && c.method === 'post')
      expect(retryCall?.data).toEqual({ run_ids: [101] })
    })
  })
})
