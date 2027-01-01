import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { AuditTrailPage } from './AuditTrailPage'

describe('AuditTrailPage', () => {
  const originalAdapter = api.defaults.adapter
  const originalCreate = window.URL.createObjectURL
  const originalRevoke = window.URL.revokeObjectURL
  const originalClick = HTMLAnchorElement.prototype.click
  let calls: Array<{ url: string; params?: any; responseType?: string }> = []

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    calls = []
    window.URL.createObjectURL = (() => 'blob:test') as any
    window.URL.revokeObjectURL = (() => undefined) as any
    HTMLAnchorElement.prototype.click = (() => undefined) as any
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      calls.push({ url, params: config.params, responseType: config.responseType })
      if (url.includes('/audit/export')) {
        return {
          data: new Blob(['id,timestamp,action\n1,2026-01-01,login\n']),
          status: 200, statusText: 'OK',
          headers: { 'content-disposition': 'attachment; filename="audit_20260101.csv"' },
          config,
        }
      }
      if (url.includes('/audit/')) {
        return {
          data: {
            items: [{
              id: 1,
              entity_type: 'workflow',
              entity_id: 5,
              action: 'update_workflow',
              user_id: 3,
              user_name: 'alice',
              details: '{"name": "Demo"}',
              ip_address: '127.0.0.1',
              user_agent: 'test',
              timestamp: '2026-01-01T10:00:00Z',
            }],
            total: 1,
            page: 1,
            page_size: 50,
            pages: 1,
          },
          status: 200, statusText: 'OK', headers: {}, config,
        }
      }
      return { data: {}, status: 200, statusText: 'OK', headers: {}, config }
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    window.URL.createObjectURL = originalCreate
    window.URL.revokeObjectURL = originalRevoke
    HTMLAnchorElement.prototype.click = originalClick
    localStorage.clear()
  })

  const renderPage = () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return render(
      <QueryClientProvider client={queryClient}>
        <I18nProvider>
          <AuditTrailPage />
        </I18nProvider>
      </QueryClientProvider>
    )
  }

  it('loads the trail, applies filters and exports the filtered CSV', async () => {
    renderPage()
    expect(await screen.findByText('alice')).toBeTruthy()
    expect(screen.getByText('update_workflow')).toBeTruthy()
    expect(screen.getByText('workflow #5')).toBeTruthy()
    expect(screen.getByText('Showing 1 of 1 entries')).toBeTruthy()

    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'update_workflow' } })
    fireEvent.click(screen.getByRole('button', { name: 'Apply Filters' }))
    await waitFor(() => {
      const listCall = calls.filter((c) => c.url.includes('/audit/') && !c.url.includes('/audit/export')).pop()
      expect(listCall?.params?.search).toBe('update_workflow')
    })

    fireEvent.click(screen.getByRole('button', { name: 'Export CSV' }))
    await waitFor(() => {
      const exportCall = calls.find((c) => c.url.includes('/audit/export'))
      expect(exportCall?.params?.search).toBe('update_workflow')
      expect(exportCall?.responseType).toBe('blob')
    })
  })
})
