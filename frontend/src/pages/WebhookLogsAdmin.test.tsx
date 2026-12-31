import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { AppDialogHost } from '../components/AppDialogs'
import { WebhookLogsAdmin } from './WebhookLogsAdmin'

describe('WebhookLogsAdmin inbound tab', () => {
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
      if (url === '/admin/webhook-logs' && method === 'get') {
        return ok({ items: [], total: 0, page: 1, page_size: 50 })
      }
      if (url === '/admin/webhook-logs/stats') {
        return ok({
          total: 0, incoming: 0, outgoing: 0, success: 0, failed: 0,
          retries: 0, avg_duration_ms: null, dead_letter: 0,
        })
      }
      if (url === '/admin/inbound-webhooks' && method === 'get') {
        return ok({
          items: [
            { id: 5, name: 'Order Sync', description: 'Sync orders', endpoint: '/api/webhook/5' },
          ],
          total: 1,
          webhook_secret_configured: true,
        })
      }
      if (url === '/admin/inbound-webhooks/5/test' && method === 'post') {
        return ok({
          message: 'Test webhook delivered',
          success: true,
          run_id: 42,
          workflow_id: 5,
        })
      }
      if (url === '/settings/secrets' && method === 'get') {
        return ok({
          secret_backend: 'db',
          secret_key_fingerprint: 'abcd',
          previous_keys_configured: 0,
          secrets: [
            { key: 'secret_key', source: 'env', encryption: 'current' },
            { key: 'webhook_secret', source: 'database', encryption: 'current' },
          ],
        })
      }
      if (url === '/settings/secrets/rotate' && method === 'post') {
        return ok({ key: 'webhook_secret', value: 'new-shared-secret', message: 'rotated' })
      }
      return ok({})
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.removeItem('language')
  })

  it('shows URL, sample payload, test delivery and secret rotation', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <I18nProvider>
          <>
            <WebhookLogsAdmin />
            <AppDialogHost />
          </>
        </I18nProvider>
      </QueryClientProvider>,
    )

    fireEvent.click(screen.getByText('Inbound'))
    expect(await screen.findByText('Inbound webhook endpoints')).toBeTruthy()
    expect(await screen.findByText(/\/api\/webhook\/5/)).toBeTruthy()
    expect(screen.getByText(/Order Sync \(#5\)/)).toBeTruthy()

    const payload = screen.getByLabelText('Sample JSON payload') as HTMLTextAreaElement
    expect(JSON.parse(payload.value)).toMatchObject({ event: 'test' })
    fireEvent.change(payload, { target: { value: '{"event":"custom","data":{"id":9}}' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send test request' }))
    expect(await screen.findByText('Test request accepted. Run #42 started for workflow #5.')).toBeTruthy()
    const testCall = calls.find((c) => c.url === '/admin/inbound-webhooks/5/test' && c.method === 'post')
    expect(testCall?.data).toEqual({ payload: { event: 'custom', data: { id: 9 } } })

    fireEvent.click(screen.getByRole('button', { name: 'Rotate signing secret' }))
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => {
      expect(calls.some((c) => c.url === '/settings/secrets/rotate' && c.method === 'post')).toBe(true)
    })
    expect(await screen.findByText('new-shared-secret')).toBeTruthy()
  }, 15000)
})
