import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { AppDialogHost } from '../components/AppDialogs'
import { NotificationsPage } from './NotificationsPage'

vi.mock('../components/Auth', () => ({
  useAuth: () => ({ user: { id: 1, role: 'admin', username: 'admin' } }),
}))

describe('NotificationsPage channels', () => {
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
      if (url === '/notifications/channels' && method === 'get') {
        return ok({
          channels: [
            { type: 'email', name: 'Email', configured: false },
            { type: 'slack', name: 'Slack', configured: true },
            { type: 'teams', name: 'Teams', configured: false },
            { type: 'webhook', name: 'Webhook', configured: false },
          ],
          routing: {},
        })
      }
      if (url === '/notifications/channels' && method === 'put') return ok({ message: 'ok' })
      if (url === '/notifications') return ok({ notifications: [], total: 0, page: 1, page_size: 25 })
      if (url === '/notifications/unread-count') return ok({ unread: 0 })
      return ok({})
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.removeItem('language')
  })

  it('shows Teams channel status and saves the Teams webhook URL', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <I18nProvider>
          <>
            <NotificationsPage />
            <AppDialogHost />
          </>
        </I18nProvider>
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByText('Channels'))
    await screen.findByText('Teams')
    const teamsInput = await screen.findByLabelText('Microsoft Teams webhook URL')
    fireEvent.change(teamsInput, { target: { value: 'https://outlook.office.com/webhook/test' } })
    fireEvent.click(screen.getByText('Save channel settings'))
    await waitFor(() => {
      const put = calls.find((c) => c.url === '/notifications/channels' && c.method === 'put')
      expect(put?.data).toMatchObject({
        teams_webhook_url: 'https://outlook.office.com/webhook/test',
      })
    })
  })
})
