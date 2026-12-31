import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { AppDialogHost } from '../components/AppDialogs'
import { UserRoleManager } from './UserRoleManager'

describe('UserRoleManager privacy actions (GDPR UI)', () => {
  const originalAdapter = api.defaults.adapter
  const originalCreate = window.URL.createObjectURL
  const originalRevoke = window.URL.revokeObjectURL
  const originalClick = HTMLAnchorElement.prototype.click
  let calls: Array<{ url: string; method?: string }> = []

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    calls = []
    window.URL.createObjectURL = (() => 'blob:test') as any
    window.URL.revokeObjectURL = (() => undefined) as any
    HTMLAnchorElement.prototype.click = (() => undefined) as any
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      const method = String(config.method || 'get').toLowerCase()
      calls.push({ url, method })
      if (url.includes('/auth/users')) {
        return {
          data: [
            { id: 2, username: 'alice', email: 'alice@example.com', full_name: 'Alice Example', roles: ['user'], is_active: true },
          ],
          status: 200, statusText: 'OK', headers: {}, config,
        }
      }
      if (url.includes('/admin/roles')) {
        return { data: { items: [] }, status: 200, statusText: 'OK', headers: {}, config }
      }
      if (url.includes('/privacy/users/2/export')) {
        return {
          data: new Blob([JSON.stringify({ user: { id: 2, username: 'alice' } })]),
          status: 200, statusText: 'OK', headers: {}, config,
        }
      }
      if (url.includes('/privacy/users/2/erase')) {
        return {
          data: { message: 'User data erased', user_id: 2 },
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
          <UserRoleManager />
          <AppDialogHost />
        </I18nProvider>
      </QueryClientProvider>
    )
  }

  it('exports and erases the selected user through the privacy API', async () => {
    renderPage()
    fireEvent.click(await screen.findByText('Alice Example'))
    const exportBtn = await screen.findByRole('button', { name: 'Export Data (JSON)' })
    fireEvent.click(exportBtn)
    await waitFor(() => {
      expect(calls.some((c) => c.url.includes('/privacy/users/2/export'))).toBe(true)
    })
    expect(await screen.findByText('User data exported.')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Erase User' }))
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeTruthy()
    expect(screen.getByText(/Erase personal data for alice/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'post' && c.url.includes('/privacy/users/2/erase'))).toBe(true)
    })
    expect(await screen.findByText('User data erased.')).toBeTruthy()
    expect(await screen.findByText('Select a user')).toBeTruthy()
  })
})
