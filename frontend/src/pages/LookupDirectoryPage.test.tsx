import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { LookupDirectoryPage } from './LookupDirectoryPage'

describe('LookupDirectoryPage', () => {
  const originalAdapter = api.defaults.adapter
  let calls: Array<{ url: string; method: string; params?: any; data?: any }> = []

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    calls = []
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      const method = String(config.method || 'get').toLowerCase()
      calls.push({ url, method, params: config.params, data: config.data })
      const ok = (data: any) => ({ data, status: 200, statusText: 'OK', headers: {}, config })
      if (url === '/lookup/users') {
        return ok({ results: [{ id: 1, username: 'jdoe', email: 'j@x.test', full_name: 'John Doe', role: 'staff' }] })
      }
      if (url === '/lookup/ci-items') {
        return ok({ results: [{ id: 157, name: 'web-prod-01', type_id: 3, ci_data: { ip_address: '10.0.1.50' } }] })
      }
      if (url === '/lookup/perform') {
        return ok({ id: 42, username: 'jdoe', full_name: 'John Doe', extracted_fields: { email: 'j@x.test' } })
      }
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
          <LookupDirectoryPage />
        </I18nProvider>
      </QueryClientProvider>
    )
  }

  it('searches users, CI items and performs a configured lookup', async () => {
    renderPage()
    fireEvent.change(screen.getByLabelText('Search query'), { target: { value: 'jdoe' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search users' }))
    expect(await screen.findByText('jdoe')).toBeTruthy()
    expect(screen.getByText('John Doe')).toBeTruthy()
    const userCall = calls.find((c) => c.url === '/lookup/users')
    expect(userCall?.params).toEqual({ q: 'jdoe', field: 'username', limit: 10 })

    fireEvent.click(screen.getByRole('tab', { name: 'CI Items' }))
    fireEvent.change(screen.getByLabelText('CI type key'), { target: { value: 'server' } })
    fireEvent.change(screen.getByLabelText('Search query'), { target: { value: 'web' } })
    fireEvent.click(screen.getByRole('button', { name: 'Search CI items' }))
    expect(await screen.findByText('web-prod-01')).toBeTruthy()
    expect(screen.getByText('ip_address: 10.0.1.50')).toBeTruthy()
    const ciCall = calls.find((c) => c.url === '/lookup/ci-items')
    expect(ciCall?.params).toEqual({ q: 'web', type_key: 'server', field: 'name', limit: 10 })

    fireEvent.click(screen.getByRole('tab', { name: 'Advanced Lookup' }))
    fireEvent.change(screen.getByLabelText('Result fields (comma-separated)'), { target: { value: 'email' } })
    fireEvent.change(screen.getByLabelText('Search value'), { target: { value: 'jdoe' } })
    fireEvent.click(screen.getByRole('button', { name: 'Perform lookup' }))
    expect(await screen.findByText(/email=j@x\.test/)).toBeTruthy()
    await waitFor(() => {
      const performCall = calls.find((c) => c.url === '/lookup/perform')
      expect(performCall?.method).toBe('post')
      const body = JSON.parse(performCall!.data)
      expect(body.search_value).toBe('jdoe')
      expect(body.lookup_config.target_type).toBe('users')
      expect(body.lookup_config.search_field).toBe('username')
      expect(body.lookup_config.result_fields).toEqual(['email'])
    })
  })
})
