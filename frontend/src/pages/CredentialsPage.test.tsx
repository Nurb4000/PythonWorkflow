import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { AppDialogHost } from '../components/AppDialogs'
import { CredentialsPage } from './CredentialsPage'

describe('CredentialsPage', () => {
  const originalAdapter = api.defaults.adapter
  let calls: Array<{ url: string; method: string; data?: any }> = []

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    calls = []
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      const method = String(config.method || 'get').toLowerCase()
      calls.push({ url, method, data: config.data })
      const ok = (data: any) => ({ data, status: 200, statusText: 'OK', headers: {}, config })
      if (url === '/credentials' && method === 'get') {
        return ok({
          items: [{
            id: 1,
            name: 'billing-api',
            description: 'Billing service',
            auth_type: 'bearer',
            username: '',
            header_name: '',
            has_secret: true,
            created_at: '2026-01-01T10:00:00Z',
            updated_at: '2026-01-01T10:00:00Z',
            last_rotated_at: null,
          }],
          total: 1,
        })
      }
      if (url === '/credentials' && method === 'post') {
        return ok({ message: 'Credential created', credential: { id: 2, name: 'payments-api' } })
      }
      if (url === '/credentials/1' && method === 'put') {
        return ok({ message: 'Credential updated', credential: { id: 1 } })
      }
      if (url === '/credentials/1/rotate' && method === 'post') {
        return ok({ message: 'Credential rotated', credential: { id: 1 } })
      }
      if (url === '/credentials/1' && method === 'delete') {
        return ok({ message: 'Credential deleted' })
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
          <CredentialsPage />
          <AppDialogHost />
        </I18nProvider>
      </QueryClientProvider>
    )
  }

  it('lists credentials, creates, edits, rotates and deletes without exposing secrets', async () => {
    renderPage()
    expect(await screen.findByText('billing-api')).toBeTruthy()
    expect(screen.queryByText('secret')).toBeNull()

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'payments-api' } })
    fireEvent.change(screen.getByLabelText('Auth type'), { target: { value: 'api_key' } })
    fireEvent.change(screen.getByLabelText('Header name'), { target: { value: 'X-Key' } })
    fireEvent.change(screen.getByLabelText('Secret'), { target: { value: 's3cr3t' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save credential' }))
    await waitFor(() => {
      const createCall = calls.find((c) => c.method === 'post' && c.url === '/credentials')
      expect(JSON.parse(createCall!.data)).toEqual({
        name: 'payments-api',
        description: '',
        auth_type: 'api_key',
        header_name: 'X-Key',
        secret: 's3cr3t',
      })
    })
    expect(await screen.findByText('Credential created')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Updated description' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save credential' }))
    await waitFor(() => {
      const updateCall = calls.find((c) => c.method === 'put' && c.url === '/credentials/1')
      expect(JSON.parse(updateCall!.data).description).toBe('Updated description')
      expect(JSON.parse(updateCall!.data).secret).toBeUndefined()
    })
    expect(await screen.findByText('Credential updated')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Rotate' }))
    fireEvent.change(screen.getByLabelText('New secret'), { target: { value: 'rotated-secret' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm rotation' }))
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => {
      const rotateCall = calls.find((c) => c.method === 'post' && c.url === '/credentials/1/rotate')
      expect(JSON.parse(rotateCall!.data)).toEqual({ secret: 'rotated-secret' })
    })
    expect(await screen.findByText('Credential rotated')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'delete' && c.url === '/credentials/1')).toBe(true)
    })
    expect(await screen.findByText('Credential deleted')).toBeTruthy()
  }, 15000)

  it('creates an OAuth2 client-credentials credential with token settings', async () => {
    renderPage()
    expect(await screen.findByText('billing-api')).toBeTruthy()

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'orders-oauth' } })
    fireEvent.change(screen.getByLabelText('Auth type'), { target: { value: 'oauth2' } })
    fireEvent.change(screen.getByLabelText('Token URL'), {
      target: { value: 'https://auth.example.com/oauth/token' },
    })
    fireEvent.change(screen.getByLabelText('Client ID'), { target: { value: 'orders-client' } })
    fireEvent.change(screen.getByLabelText('Scope (optional)'), { target: { value: 'read:orders' } })
    fireEvent.change(screen.getByLabelText('Client secret'), { target: { value: 'client-secret' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save credential' }))

    await waitFor(() => {
      const createCall = calls.find((c) => c.method === 'post' && c.url === '/credentials')
      expect(JSON.parse(createCall!.data)).toEqual({
        name: 'orders-oauth',
        description: '',
        auth_type: 'oauth2',
        token_url: 'https://auth.example.com/oauth/token',
        client_id: 'orders-client',
        scope: 'read:orders',
        secret: 'client-secret',
      })
    })
    expect(await screen.findByText('Credential created')).toBeTruthy()
  })
})
