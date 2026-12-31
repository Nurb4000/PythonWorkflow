import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { SearchPage } from './SearchPage'

vi.mock('../components/Auth', () => ({
  useAuth: () => ({ user: { id: 1, role: 'admin', username: 'admin' } }),
}))

describe('SearchPage runs and tasks', () => {
  const originalAdapter = api.defaults.adapter

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      const ok = (payload: any) => ({ data: payload, status: 200, statusText: 'OK', headers: {}, config })
      if (url === '/search/') {
        return ok({
          query: 'reset',
          results: {
            workflows: [],
            runs: [{
              id: 7,
              workflow_name: 'Password reset flow',
              status: 'failed',
              error_message: 'Reset failed',
            }],
            tasks: [{
              id: 9,
              title: 'Approve password reset',
              status: 'open',
              description: 'Check the user identity',
            }],
            forms: [],
            field_definitions: [],
            ci_types: [],
            ci_items: [],
          },
          totals: { workflow_runs: 1, tasks: 1 },
        })
      }
      return ok({})
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.removeItem('language')
  })

  it('shows matching runs and tasks with links', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <I18nProvider>
          <MemoryRouter initialEntries={['/search?q=reset']}>
            <SearchPage />
          </MemoryRouter>
        </I18nProvider>
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Runs (1)')).toBeTruthy()
    expect(screen.getByText('Tasks (1)')).toBeTruthy()
    const runLink = screen.getByRole('link', { name: /#7 Password reset flow/ }) as HTMLAnchorElement
    expect(runLink.getAttribute('href')).toBe('/runs/7')
    const taskLink = screen.getByRole('link', { name: 'Approve password reset' }) as HTMLAnchorElement
    expect(taskLink.getAttribute('href')).toBe('/tasks/9')
    expect(screen.getByText('Reset failed')).toBeTruthy()
    expect(screen.getByText('Check the user identity')).toBeTruthy()
  })
})
