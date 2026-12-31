import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { AppDialogHost } from '../components/AppDialogs'
import { ScheduledReportsPage } from './ScheduledReportsPage'

describe('ScheduledReportsPage', () => {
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
      if (url.endsWith('/reports')) {
        return ok({ items: [{ id: 5, name: 'Weekly Server Report' }] })
      }
      if (url.endsWith('/scheduled')) {
        return ok({
          items: [{
            id: 1,
            report_definition_id: 5,
            report_name: 'Weekly Server Report',
            name: 'Weekly schedule',
            cron_expression: '0 9 * * 1',
            timezone: 'UTC',
            format: 'csv',
            recipients: 'ops@example.com',
            subject_template: '{report_name} - {date}',
            body_template: '',
            include_attachment: true,
            enabled: true,
            last_run_at: null,
            last_status: null,
            next_run_at: null,
          }],
          total: 1,
        })
      }
      if (url.includes('/5/history')) {
        return ok({
          items: [{
            id: 9,
            status: 'success',
            triggered_by: 'manual',
            started_at: '2026-01-01T10:00:00Z',
            completed_at: '2026-01-01T10:00:02Z',
            rows_exported: 3,
            email_sent: true,
            error: null,
            output_path: 'exports/reports/weekly.csv',
          }],
          total: 1,
        })
      }
      if (url.includes('/5/run-now')) {
        return ok({ message: 'Scheduled report run now', run: { status: 'success', rows_exported: 3 } })
      }
      if (url.includes('/5/schedule')) {
        if (method === 'delete') return ok({ message: 'Scheduled report deleted' })
        return ok({ message: 'Scheduled report updated', schedule: { id: 1 } })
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
          <ScheduledReportsPage />
          <AppDialogHost />
        </I18nProvider>
      </QueryClientProvider>
    )
  }

  it('lists schedules, edits, saves, runs now, shows history and deletes', async () => {
    renderPage()
    expect(await screen.findByText('Weekly schedule')).toBeTruthy()
    expect(screen.getByText('0 9 * * 1')).toBeTruthy()
    expect(screen.getByText('ops@example.com')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Edit' }))
    const recipients = screen.getByLabelText('Recipients') as HTMLInputElement
    expect(recipients.value).toBe('ops@example.com')
    fireEvent.change(recipients, { target: { value: 'new@example.com' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save Schedule' }))
    await waitFor(() => {
      const call = calls.find((c) => c.method === 'post' && c.url.includes('/5/schedule'))
      expect(call).toBeTruthy()
      expect(JSON.parse(call!.data).recipients).toBe('new@example.com')
    })
    expect(await screen.findByText('Scheduled report updated')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'History' }))
    expect(await screen.findByText('success')).toBeTruthy()
    expect(screen.getByText('exports/reports/weekly.csv')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Run now' }))
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'post' && c.url.includes('/5/run-now'))).toBe(true)
    })
    expect(await screen.findByText('Run finished with status success (3 rows exported).')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    await waitFor(() => {
      expect(calls.some((c) => c.method === 'delete' && c.url.includes('/5/schedule'))).toBe(true)
    })
    expect(await screen.findByText('Schedule deleted.')).toBeTruthy()
  }, 15000)
})
