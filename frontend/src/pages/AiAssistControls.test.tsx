import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { ReportBuilder } from './ReportBuilder'
import { ScheduleManager } from '../components/ScheduleManager'
import { ScheduledReportsPage } from './ScheduledReportsPage'
import { StepEditorPanel } from './workflowDesigner/StepEditorPanel'
import { AiWorkflowGenerator } from './workflowDesigner/AiWorkflowGenerator'
import { translate } from '../i18n'

const renderWithProviders = (ui: React.ReactNode) => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <I18nProvider initialLocale="en">{ui}</I18nProvider>
    </QueryClientProvider>
  )
}

const StepEditorHarness = ({ step, initialDef, users = [], groups = [] }: any) => {
  const [editingDef, setEditingDef] = React.useState(initialDef)
  const ctx = {
    END_TARGET: -1,
    QueryBuilder: () => null,
    addRoute: () => {},
    cmdbTypes: [],
    dbTables: [],
    dbVisualMode: false,
    dbVisualQuery: {},
    draftSteps: [step],
    editingDef,
    editingDescription: '',
    editingTitle: '',
    forms: [],
    groups,
    handleDeleteStep: () => {},
    handleSaveStep: () => {},
    handleUpdateStepField: (key: string, value: any) => setEditingDef((prev: any) => ({ ...prev, [key]: value })),
    nodeAiPanelOpen: false,
    removeRoute: () => {},
    renderFormActions: () => null,
    renderNodeAiPanel: () => null,
    reportVisualMode: false,
    reportVisualQuery: {},
    selectedStep: step,
    setDbVisualMode: () => {},
    setDbVisualQuery: () => {},
    setEditingDef,
    setEditingDescription: () => {},
    setEditingTitle: () => {},
    setNodeAiPanelOpen: () => {},
    setReportVisualMode: () => {},
    setReportVisualQuery: () => {},
    setSaveNodeError: () => {},
    setSaveNodeForm: () => {},
    setSaveNodeSuccess: () => {},
    setSelectedStep: () => {},
    setShowSaveNodeModal: () => {},
    stepEditDialogRef: { current: null },
    t: (key: string, vars?: Record<string, string | number>) => translate('en', key, vars),
    updateRoute: () => {},
    users,
    workflows: [],
  }
  return <StepEditorPanel ctx={ctx} />
}

describe('AI assist controls stay optional and fill forms', () => {
  const originalAdapter = api.defaults.adapter
  let calls: Array<{ url: string; method: string; data?: any; params?: any }> = []

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    calls = []
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      const method = String(config.method || 'get').toLowerCase()
      calls.push({ url, method, data: config.data, params: config.params })
      const ok = (data: any) => ({ data, status: 200, statusText: 'OK', headers: {}, config })
      if (url.endsWith('/reports')) return ok({ items: [] })
      if (url.endsWith('/scheduled')) return ok({ items: [] })
      if (url.endsWith('/admin/schedules')) return ok({ items: [] })
      if (url.endsWith('/ai/assist-email-template') && method === 'post') {
        return ok({
          success: true,
          result: {
            action: 'generate',
            result: {
              name: 'Weekly Server Report',
              subject: 'Weekly Server Report - {date}',
              body_text: 'Report {report_name}: {record_count} rows.',
              body_html: '<p>Report</p>',
              variables: ['report_name', 'record_count'],
            },
          },
        })
      }
      if (url.endsWith('/ai/assist-webhook') && method === 'post') {
        return ok({
          success: true,
          result: {
            action: 'generate',
            result: {
              url: 'https://hooks.example.com/orders',
              method: 'post',
              timeout: 45,
              retry_count: 2,
              headers: { 'Content-Type': 'application/json' },
            },
          },
        })
      }
      if (url.endsWith('/ai/assist-task') && method === 'post') {
        return ok({
          success: true,
          result: {
            action: 'suggest',
            result: {
              assigned_to_user_id: 'admin',
              assignment_type: 'direct',
              priority: 1,
              escalation_rules: [],
            },
          },
        })
      }
      if (url.endsWith('/ai/generate-workflow') && method === 'post') {
        return ok({
          success: true,
          steps: [
            { step_type: 'api_call', definition: { method: 'GET', url: 'https://example.com/status' } },
            { step_type: 'email', definition: { to: 'ops@example.com', subject: 'Status', body: 'Done' } },
          ],
        })
      }
      if (url.endsWith('/ai/assist-report') && method === 'post') {
        return ok({
          success: true,
          result: {
            action: 'generate',
            result: {
              name: 'Active Servers',
              description: 'Servers that are currently active',
              table: 'v_ci_server',
              columns: [{ field: 'name', label: 'Name' }],
              filters: [{ column: 'status', operator: '=', value: 'active' }],
              sort: [{ column: 'name', direction: 'desc' }],
              limit: 50,
            },
          },
        })
      }
      if (url.endsWith('/ai/assist-cron') && method === 'post') {
        return ok({
          success: true,
          result: {
            cron_expression: '30 8 * * 1-5',
            timezone: 'UTC',
            description: 'Weekdays at 8:30 AM UTC',
          },
        })
      }
      return ok({})
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.clear()
  })

  it('ReportBuilder opens a new report normally and can apply an AI-generated definition', async () => {
    renderWithProviders(<ReportBuilder />)

    fireEvent.click(await screen.findByRole('button', { name: '+ New Report' }))
    expect(await screen.findByRole('heading', { name: 'New Report' })).toBeTruthy()

    fireEvent.change(screen.getByTestId('report-ai-prompt'), {
      target: { value: 'active servers by name' },
    })
    fireEvent.click(screen.getByTestId('report-ai-assist'))

    await waitFor(() => {
      const nameInput = screen.getByPlaceholderText('e.g., Weekly Server Inventory') as HTMLInputElement
      expect(nameInput.value).toBe('Active Servers')
    })
    expect((screen.getByPlaceholderText('e.g., v_ci_server') as HTMLInputElement).value).toBe('v_ci_server')
    expect((screen.getByPlaceholderText('column_name') as HTMLInputElement).value).toBe('name')
    const selects = screen.getAllByRole('combobox') as HTMLSelectElement[]
    expect(selects.some((select) => select.value === 'desc')).toBe(true)
    expect((screen.getByRole('spinbutton') as HTMLInputElement).value).toBe('50')
    expect(await screen.findByText('AI suggestions applied. Review before saving.')).toBeTruthy()
    const aiCall = calls.find((call) => call.url.endsWith('/ai/assist-report'))
    expect(JSON.parse(aiCall!.data).description).toBe('active servers by name')
  }, 15000)

  it('ScheduleManager creates schedules normally and can apply an AI cron suggestion', async () => {
    renderWithProviders(<ScheduleManager />)

    fireEvent.click(await screen.findByRole('button', { name: '+ New Schedule' }))
    const cronInput = screen.getByPlaceholderText('e.g., 0 0 * * * (daily at midnight)') as HTMLInputElement
    expect(cronInput.value).toBe('0 0 * * *')

    fireEvent.change(screen.getByTestId('schedule-ai-prompt'), {
      target: { value: 'every weekday at 8:30am UTC' },
    })
    fireEvent.click(screen.getByTestId('schedule-ai-assist'))

    await waitFor(() => {
      expect(cronInput.value).toBe('30 8 * * 1-5')
    })
    expect(await screen.findByText('Applied: Weekdays at 8:30 AM UTC (UTC)')).toBeTruthy()
    expect(screen.getByPlaceholderText('Enter workflow ID')).toBeTruthy()
    const aiCall = calls.find((call) => call.url.endsWith('/ai/assist-cron'))
    expect(JSON.parse(aiCall!.data).description).toBe('every weekday at 8:30am UTC')
  }, 15000)

  it('ScheduledReportsPage can apply an AI-generated email template', async () => {
    renderWithProviders(<ScheduledReportsPage />)

    expect(await screen.findByText('Schedule Delivery')).toBeTruthy()
    fireEvent.change(screen.getByTestId('email-template-ai-assist-prompt'), {
      target: { value: 'weekly server report summary' },
    })
    fireEvent.click(screen.getByTestId('email-template-ai-assist'))

    await waitFor(() => {
      expect((screen.getByLabelText('Subject template') as HTMLInputElement).value).toBe('Weekly Server Report - {date}')
    })
    expect((screen.getByLabelText('Body template') as HTMLInputElement).value).toBe('Report {report_name}: {record_count} rows.')
    expect(await screen.findByText('AI suggestions applied. Review before saving.')).toBeTruthy()
    const aiCall = calls.find((call) => call.url.endsWith('/ai/assist-email-template'))
    expect(JSON.parse(aiCall!.data).description).toBe('weekly server report summary')
  }, 15000)

  it('Webhook step editor can apply an AI-generated webhook configuration', async () => {
    renderWithProviders(
      <StepEditorHarness step={{ id: 1, step_type: 'webhook', definition: {} }} initialDef={{ url: '' }} />
    )

    fireEvent.change(screen.getByTestId('webhook-ai-assist-prompt'), {
      target: { value: 'POST order events to a webhook' },
    })
    fireEvent.click(screen.getByTestId('webhook-ai-assist'))

    await waitFor(() => {
      expect((screen.getByPlaceholderText('https://example.com/webhook') as HTMLInputElement).value)
        .toBe('https://hooks.example.com/orders')
    })
    expect((screen.getByRole('spinbutton') as HTMLInputElement).value).toBe('45')
    const selects = screen.getAllByRole('combobox') as HTMLSelectElement[]
    expect(selects.some((select) => select.value === 'POST')).toBe(true)
    expect(await screen.findByText('AI suggestions applied. Review before saving.')).toBeTruthy()
    const aiCall = calls.find((call) => call.url.endsWith('/ai/assist-webhook'))
    expect(JSON.parse(aiCall!.data)).toMatchObject({ action: 'generate', description: 'POST order events to a webhook' })
  }, 15000)

  it('Task step editor can apply an AI-suggested assignee', async () => {
    renderWithProviders(
      <StepEditorHarness
        step={{ id: 2, step_type: 'human_task', definition: {} }}
        initialDef={{ assigned_to_user_id: null, assigned_group_id: null, form_id: null }}
        users={[{ id: 1, username: 'admin', full_name: 'Administrator', email: 'admin@example.com' }]}
      />
    )

    fireEvent.change(screen.getByTestId('task-ai-assist-prompt'), {
      target: { value: 'assign to the admin user' },
    })
    fireEvent.click(screen.getByTestId('task-ai-assist'))

    await waitFor(() => {
      const selects = screen.getAllByRole('combobox') as HTMLSelectElement[]
      expect(selects.some((select) => select.value === '1')).toBe(true)
    })
    expect(await screen.findByText('AI suggestions applied. Review before saving.')).toBeTruthy()
    const aiCall = calls.find((call) => call.url.endsWith('/ai/assist-task'))
    expect(JSON.parse(aiCall!.data)).toMatchObject({ action: 'suggest', description: 'assign to the admin user' })
  }, 15000)

  it('Email step editor can apply an AI-generated email template', async () => {
    renderWithProviders(
      <StepEditorHarness
        step={{ id: 3, step_type: 'email', definition: {} }}
        initialDef={{ to: 'ops@example.com', subject: '', body: '' }}
      />
    )

    fireEvent.change(screen.getByTestId('email-step-ai-assist-prompt'), {
      target: { value: 'weekly summary email' },
    })
    fireEvent.click(screen.getByTestId('email-step-ai-assist'))

    await waitFor(() => {
      expect((screen.getByPlaceholderText('Workflow Notification') as HTMLInputElement).value)
        .toBe('Weekly Server Report - {date}')
    })
    expect((screen.getByPlaceholderText('Email body text...') as HTMLTextAreaElement).value)
      .toBe('Report {report_name}: {record_count} rows.')
  }, 15000)

  it('Workflow generator returns generated steps to the designer', async () => {
    const onGenerated = vi.fn()
    renderWithProviders(<AiWorkflowGenerator onGenerated={onGenerated} />)

    fireEvent.change(screen.getByTestId('workflow-ai-prompt'), {
      target: { value: 'fetch server status and email the team' },
    })
    fireEvent.click(screen.getByTestId('workflow-ai-generate'))

    await waitFor(() => expect(onGenerated).toHaveBeenCalledTimes(1))
    expect(onGenerated.mock.calls[0][0]).toHaveLength(2)
    expect(await screen.findByText('Generated 2 steps. Review them before saving.')).toBeTruthy()
    const aiCall = calls.find((call) => call.url.endsWith('/ai/generate-workflow'))
    expect(aiCall?.params?.description).toBe('fetch server status and email the team')
  }, 15000)
})
