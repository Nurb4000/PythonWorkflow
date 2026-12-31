import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../../services/api'
import { I18nProvider } from '../../i18n'
import { AppDialogHost } from '../../components/AppDialogs'
import { SettingsSecretsSection } from './SettingsSecretsSection'

describe('SettingsSecretsSection', () => {
  const originalAdapter = api.defaults.adapter
  let calls: Array<{ url: string; method: string }> = []

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    calls = []
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      const method = String(config.method || 'get').toLowerCase()
      calls.push({ url, method })
      const ok = (data: any) => ({ data, status: 200, statusText: 'OK', headers: {}, config })
      if (url === '/settings/secrets') {
        return ok({
          secret_backend: 'db',
          secret_key_fingerprint: 'fp-1234',
          previous_keys_configured: 1,
          secrets: [
            { key: 'webhook_secret', source: 'database', encryption: 'current' },
            { key: 'smtp_password', source: 'database', encryption: 'previous_key' },
          ],
        })
      }
      if (url === '/settings/secrets/rotate-encryption') {
        return ok({
          message: 'Stored secrets re-encrypted with the current SECRET_KEY',
          rotated: ['smtp_password'],
          already_current: ['webhook_secret'],
          failed: [],
          total: 2,
        })
      }
      if (url === '/settings/secrets/rotate') {
        return ok({ key: 'webhook_secret', value: 'new-secret-value', message: 'rotated' })
      }
      return ok({})
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.clear()
  })

  const renderSection = () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return render(
      <QueryClientProvider client={queryClient}>
        <I18nProvider>
          <SettingsSecretsSection />
          <AppDialogHost />
        </I18nProvider>
      </QueryClientProvider>
    )
  }

  it('shows secret status, re-encrypts stored secrets and rotates the webhook secret', async () => {
    renderSection()
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(await screen.findByText('db')).toBeTruthy()
    expect(screen.getByText('fp-1234')).toBeTruthy()
    expect(screen.getByText('smtp_password')).toBeTruthy()
    expect(screen.getByText('previous_key')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Re-encrypt stored secrets' }))
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByText(/rotated: smtp_password/)).toBeTruthy()
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'post' && c.url === '/settings/secrets/rotate-encryption')).toBe(true)
    })

    fireEvent.click(screen.getByRole('button', { name: 'Rotate webhook signing secret' }))
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByText('new-secret-value')).toBeTruthy()
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'post' && c.url === '/settings/secrets/rotate')).toBe(true)
    })
  })
})
