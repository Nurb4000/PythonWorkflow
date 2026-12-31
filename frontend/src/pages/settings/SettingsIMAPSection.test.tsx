import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { SettingsIMAPSection } from './GeneralSettingsSections'
import en from '../../i18n/locales/en'

const t = (key: string, vars?: Record<string, any>) => {
  let text = (en as Record<string, string>)[key] ?? key
  if (vars) {
    for (const [name, value] of Object.entries(vars)) {
      text = text.split(`{${name}}`).join(String(value))
    }
  }
  return text
}

const baseCtx = () => ({
  handleImapPollNow: vi.fn(),
  handleImapSimulate: vi.fn(),
  handleImapTest: vi.fn(),
  handleImapUpdate: vi.fn(),
  imapPassword: '',
  imapPolling: false,
  imapSettings: {
    imap_monitor_enabled: false,
    imap_host: 'imap.example.com',
    imap_port: 993,
    imap_username: 'user@example.com',
    imap_poll_interval: 300,
    imap_folder: 'INBOX',
    imap_trash_folder: 'Trash',
    imap_default_workflow_id: '5',
  },
  imapSimulateForm: {
    email_from: 'customer@example.com',
    subject: 'Test email {Rule1}',
    body: 'Hello from the simulated email test.',
  },
  imapSimulateResult: null as any,
  imapSimulating: false,
  imapTestResult: null as any,
  imapTesting: false,
  setImapPassword: vi.fn(),
  setImapSettings: vi.fn(),
  setImapSimulateForm: vi.fn(),
  t,
})

describe('SettingsIMAPSection simulate email setup', () => {
  it('renders the simulate form, updates fields and calls the handler', () => {
    const ctx = baseCtx()
    render(<SettingsIMAPSection ctx={ctx} />)
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))

    expect(screen.getByText('Simulate Incoming Email')).toBeTruthy()
    expect(screen.getByLabelText('From')).toBeTruthy()
    const subject = screen.getByLabelText('Subject') as HTMLInputElement
    expect(subject.value).toBe('Test email {Rule1}')

    fireEvent.change(screen.getByLabelText('Body'), { target: { value: 'New body' } })
    expect(ctx.setImapSimulateForm).toHaveBeenCalledWith({
      ...ctx.imapSimulateForm,
      body: 'New body',
    })

    fireEvent.click(screen.getByRole('button', { name: 'Simulate Email' }))
    expect(ctx.handleImapSimulate).toHaveBeenCalledTimes(1)
  })

  it('shows the workflow run result and errors from a simulated email', () => {
    const ctx = baseCtx()
    ctx.imapSimulateResult = {
      success: true,
      workflow_id: 5,
      run_id: 77,
      rule_tag: 'Rule5',
      matched_by: 'rule_tag',
    }
    const { rerender } = render(<SettingsIMAPSection ctx={ctx} />)
    fireEvent.click(screen.getByRole('button', { name: 'Show' }))
    expect(screen.getByText('Simulated email triggered workflow 5, run #77.')).toBeTruthy()
    expect(screen.getByText('Rule5')).toBeTruthy()
    expect(screen.getByText('rule_tag')).toBeTruthy()

    rerender(
      <SettingsIMAPSection
        ctx={{ ...ctx, imapSimulateResult: { success: false, error: 'Workflow 5 is not active' } }}
      />
    )
    expect(screen.getByText('Workflow 5 is not active')).toBeTruthy()
  })
})
