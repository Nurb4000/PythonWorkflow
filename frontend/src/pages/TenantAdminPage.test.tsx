import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { AppDialogHost } from '../components/AppDialogs'
import { TenantAdminPage } from './TenantAdminPage'

describe('TenantAdminPage', () => {
  const originalAdapter = api.defaults.adapter
  let calls: Array<{ url: string; method: string; data?: any }> = []

  const tenant = {
    id: 1,
    name: 'Acme Corp',
    slug: 'acme-corp',
    is_active: true,
    max_concurrent_runs: 0,
    max_run_duration_seconds: 0,
    max_steps_per_run: 0,
    max_run_input_bytes: 0,
    created_at: '2026-01-01T10:00:00Z',
    updated_at: '2026-01-01T10:00:00Z',
  }

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    calls = []
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      const method = String(config.method || 'get').toLowerCase()
      calls.push({ url, method, data: config.data })
      const ok = (data: any) => ({ data, status: 200, statusText: 'OK', headers: {}, config })
      if (url === '/tenants/' && method === 'get') return ok([tenant])
      if (url === '/tenants/1' && method === 'put') return ok({ ...tenant, max_concurrent_runs: 2 })
      if (url === '/users/' || url === '/users') return ok([])
      if (url === '/tenants/1/members' && method === 'get') return ok([])
      return ok({})
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.clear()
  })

  const renderPage = () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return render(
      <QueryClientProvider client={queryClient}>
        <I18nProvider>
          <TenantAdminPage />
          <AppDialogHost />
        </I18nProvider>
      </QueryClientProvider>
    )
  }

  it('loads and saves run quota fields in the tenant edit form', async () => {
    renderPage()
    expect(await screen.findByText('Acme Corp')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
    expect((screen.getByLabelText('Max concurrent runs') as HTMLInputElement).value).toBe('0')
    expect((screen.getByLabelText('Max run duration (seconds)') as HTMLInputElement).value).toBe('0')
    expect((screen.getByLabelText('Max steps per run') as HTMLInputElement).value).toBe('0')
    expect((screen.getByLabelText('Max run input (bytes)') as HTMLInputElement).value).toBe('0')

    fireEvent.change(screen.getByLabelText('Max concurrent runs'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Max run duration (seconds)'), { target: { value: '600' } })
    fireEvent.change(screen.getByLabelText('Max steps per run'), { target: { value: '50' } })
    fireEvent.change(screen.getByLabelText('Max run input (bytes)'), { target: { value: '4096' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => {
      const updateCall = calls.find((c) => c.method === 'put' && c.url === '/tenants/1')
      expect(JSON.parse(updateCall!.data)).toEqual({
        name: 'Acme Corp',
        max_concurrent_runs: 2,
        max_run_duration_seconds: 600,
        max_steps_per_run: 50,
        max_run_input_bytes: 4096,
      })
    })
    expect(await screen.findByText('Tenant updated')).toBeTruthy()
  })
})
