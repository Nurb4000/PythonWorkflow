import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { EscalationRulesPage } from './EscalationRulesPage'

describe('EscalationRulesPage', () => {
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
      if (url === '/escalation-rules' && method === 'get') {
        return ok({
          items: [{
            id: 1,
            workflow_id: null,
            name: 'Remind before deadline',
            description: 'one hour before',
            enabled: true,
            trigger_type: 'before_due',
            offset_minutes: 60,
            fallback_hours: 24,
            action: 'remind',
            target_user_id: null,
            target_group_id: null,
            message: 'Please finish soon',
          }],
          total: 1,
        })
      }
      if (url === '/escalation-rules' && method === 'post') {
        return ok({ message: 'Escalation rule created', rule: { id: 2, name: 'Auto reassign' } })
      }
      if (url === '/auth/users') return ok({ items: [{ id: 3, username: 'alice', full_name: 'Alice' }] })
      if (url === '/auth/groups') return ok({ items: [{ id: 4, name: 'Service Desk' }] })
      if (url === '/workflows/') return ok({ items: [{ id: 5, name: 'Onboarding' }] })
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
        <I18nProvider>
          <EscalationRulesPage />
        </I18nProvider>
      </QueryClientProvider>,
    )
  }

  it('lists rules and creates an auto-reassign rule', async () => {
    renderPage()
    await screen.findByText('Remind before deadline')
    expect(screen.getAllByText(/Before deadline/).length).toBeGreaterThan(1)
    expect(screen.getAllByText(/Remind assignee/).length).toBeGreaterThan(1)

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Auto reassign' } })
    fireEvent.change(screen.getByLabelText('Trigger'), { target: { value: 'after_due' } })
    fireEvent.change(screen.getByLabelText('Offset (minutes)'), { target: { value: '30' } })
    fireEvent.change(screen.getByLabelText('Action'), { target: { value: 'reassign' } })
    fireEvent.change(screen.getByLabelText('Target user'), { target: { value: '3' } })
    fireEvent.click(screen.getByText('Save Rule'))

    await screen.findByText('Escalation rule saved.')
    const createCall = calls.find((c) => c.url === '/escalation-rules' && c.method === 'post')
    expect(createCall?.data).toMatchObject({
      name: 'Auto reassign',
      trigger_type: 'after_due',
      offset_minutes: 30,
      action: 'reassign',
      target_user_id: 3,
      enabled: true,
    })
  })
})
