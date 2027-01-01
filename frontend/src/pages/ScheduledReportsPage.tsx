import React, { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { alertDialog, confirmDialog } from '../components/AppDialogs'
import { aiApi, scheduledReportApi } from '../services/api'
import { AiAssistPanel, unwrapAiAssistResponse } from '../components/AiAssistPanel'
import { useTranslation } from '../i18n'

interface ReportOption {
  id: number
  name: string
}

interface ScheduleRow {
  id: number
  report_definition_id: number
  report_name: string | null
  name: string
  cron_expression: string
  timezone: string
  format: string
  recipients: string
  subject_template: string
  body_template: string
  include_attachment: boolean
  enabled: boolean
  last_run_at: string | null
  last_status: string | null
  next_run_at: string | null
}

interface RunRow {
  id: number
  status: string
  triggered_by: string
  started_at: string | null
  completed_at: string | null
  rows_exported: number
  email_sent: boolean
  error: string | null
  output_path: string | null
}

const EMPTY_FORM = {
  report_definition_id: '',
  name: '',
  cron_expression: '',
  timezone: 'UTC',
  format: 'csv',
  recipients: '',
  subject_template: '{report_name} - {date}',
  body_template: '',
  include_attachment: true,
  enabled: true,
}

type ScheduleForm = typeof EMPTY_FORM

const errorText = (err: any, fallback: string) =>
  err?.response?.data?.detail || fallback

export const ScheduledReportsPage: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [form, setForm] = useState<ScheduleForm>(EMPTY_FORM)
  const [notice, setNotice] = useState('')
  const [isError, setIsError] = useState(false)
  const [historyReportId, setHistoryReportId] = useState<number | null>(null)

  const showMessage = (text: string, error = false) => {
    setIsError(error)
    setNotice(text)
  }

  const { data: reports } = useQuery({
    queryKey: ['scheduled-reports-report-options'],
    queryFn: async () => {
      const res = await scheduledReportApi.listReports()
      return (res.data.items || []) as ReportOption[]
    },
  })

  const { data: schedules, isLoading } = useQuery({
    queryKey: ['scheduled-reports'],
    queryFn: async () => {
      const res = await scheduledReportApi.listSchedules()
      return (res.data.items || []) as ScheduleRow[]
    },
  })

  const { data: history, isLoading: historyLoading } = useQuery({
    queryKey: ['scheduled-reports-history', historyReportId],
    queryFn: async () => {
      const res = await scheduledReportApi.history(historyReportId as number)
      return (res.data.items || []) as RunRow[]
    },
    enabled: historyReportId !== null,
  })

  const saveMutation = useMutation({
    mutationFn: (data: any) => scheduledReportApi.upsertSchedule(Number(form.report_definition_id), data),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['scheduled-reports'] })
      showMessage(res.data?.message || t('scheduledReports.saved'))
    },
    onError: (err: any) => showMessage(errorText(err, t('scheduledReports.saveFailed')), true),
  })

  const deleteMutation = useMutation({
    mutationFn: (reportId: number) => scheduledReportApi.deleteSchedule(reportId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['scheduled-reports'] })
      showMessage(t('scheduledReports.deleted'))
    },
    onError: (err: any) => showMessage(errorText(err, t('scheduledReports.deleteFailed')), true),
  })

  const runNowMutation = useMutation({
    mutationFn: (reportId: number) => scheduledReportApi.runNow(reportId),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['scheduled-reports'] })
      queryClient.invalidateQueries({ queryKey: ['scheduled-reports-history'] })
      const run = res.data?.run
      void alertDialog(t('scheduledReports.runResult', {
        status: run?.status || 'unknown',
        rows: run?.rows_exported ?? 0,
      }))
    },
    onError: (err: any) => showMessage(errorText(err, t('scheduledReports.runFailed')), true),
  })

  const update = (key: keyof ScheduleForm, value: string | boolean) =>
    setForm((prev) => ({ ...prev, [key]: value }))

  const handleEdit = (schedule: ScheduleRow) => {
    setForm({
      report_definition_id: String(schedule.report_definition_id),
      name: schedule.name || '',
      cron_expression: schedule.cron_expression || '',
      timezone: schedule.timezone || 'UTC',
      format: schedule.format || 'csv',
      recipients: schedule.recipients || '',
      subject_template: schedule.subject_template || '',
      body_template: schedule.body_template || '',
      include_attachment: schedule.include_attachment,
      enabled: schedule.enabled,
    })
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.report_definition_id) {
      showMessage(t('scheduledReports.reportRequired'), true)
      return
    }
    const { report_definition_id: _reportId, ...payload } = form
    saveMutation.mutate(payload)
  }

  const handleDelete = async (schedule: ScheduleRow) => {
    const ok = await confirmDialog(t('scheduledReports.deleteConfirm', {
      name: schedule.name || schedule.report_name || String(schedule.report_definition_id),
    }))
    if (ok) deleteMutation.mutate(schedule.report_definition_id)
  }

  const handleAiEmailTemplate = async (description: string) => {
    const res = await aiApi.assistEmailTemplate({ action: 'generate', description })
    const result = unwrapAiAssistResponse(res.data) || {}
    const subject = result.subject || result.name || ''
    const body = result.body_text || result.body || result.body_html || ''
    if (!subject && !body) throw new Error(t('scheduledReports.aiNoResult'))
    setForm((prev) => ({
      ...prev,
      subject_template: subject || prev.subject_template,
      body_template: body || prev.body_template,
    }))
    return t('scheduledReports.aiApplied')
  }

  return (
    <div style={{ padding: '1.5rem' }}>
      <h2 style={{ marginBottom: '0.5rem' }}>{t('scheduledReports.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: 0 }}>{t('scheduledReports.intro')}</p>

      {notice && (
        <div style={{
          padding: '0.75rem', borderRadius: '4px', marginBottom: '1rem',
          backgroundColor: isError ? '#f8d7da' : '#d4edda',
          color: isError ? '#721c24' : '#155724',
        }}>
          {notice}
        </div>
      )}

      <div className="card" style={{ marginBottom: '1rem' }}>
        <h3 className="card-title">{t('scheduledReports.formTitle')}</h3>
        <AiAssistPanel
          testId="email-template-ai-assist"
          label={t('scheduledReports.aiLabel')}
          placeholder={t('scheduledReports.aiPlaceholder')}
          buttonLabel={t('scheduledReports.aiButton')}
          loadingLabel={t('scheduledReports.aiGenerating')}
          errorFallback={t('scheduledReports.aiFailed')}
          onAssist={handleAiEmailTemplate}
        />
        <form onSubmit={handleSubmit}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '0.75rem' }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('scheduledReports.report')}</span>
              <select
                className="form-select"
                aria-label={t('scheduledReports.report')}
                value={form.report_definition_id}
                onChange={(e) => update('report_definition_id', e.target.value)}
              >
                <option value="">{t('scheduledReports.selectReport')}</option>
                {(reports || []).map((r) => (
                  <option key={r.id} value={r.id}>{r.name}</option>
                ))}
              </select>
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('scheduledReports.name')}</span>
              <input
                type="text" className="form-input"
                aria-label={t('scheduledReports.name')}
                value={form.name}
                onChange={(e) => update('name', e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('scheduledReports.cron')}</span>
              <input
                type="text" className="form-input"
                aria-label={t('scheduledReports.cron')}
                placeholder="0 9 * * 1"
                value={form.cron_expression}
                onChange={(e) => update('cron_expression', e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('scheduledReports.timezone')}</span>
              <input
                type="text" className="form-input"
                aria-label={t('scheduledReports.timezone')}
                value={form.timezone}
                onChange={(e) => update('timezone', e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('scheduledReports.format')}</span>
              <select
                className="form-select"
                aria-label={t('scheduledReports.format')}
                value={form.format}
                onChange={(e) => update('format', e.target.value)}
              >
                <option value="csv">CSV</option>
                <option value="json">JSON</option>
                <option value="excel">Excel (CSV)</option>
              </select>
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('scheduledReports.recipients')}</span>
              <input
                type="text" className="form-input"
                aria-label={t('scheduledReports.recipients')}
                placeholder="ops@example.com"
                value={form.recipients}
                onChange={(e) => update('recipients', e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('scheduledReports.subjectTemplate')}</span>
              <input
                type="text" className="form-input"
                aria-label={t('scheduledReports.subjectTemplate')}
                value={form.subject_template}
                onChange={(e) => update('subject_template', e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('scheduledReports.bodyTemplate')}</span>
              <input
                type="text" className="form-input"
                aria-label={t('scheduledReports.bodyTemplate')}
                value={form.body_template}
                onChange={(e) => update('body_template', e.target.value)}
              />
            </label>
          </div>
          <div style={{ marginTop: '0.75rem', display: 'flex', gap: '1rem', alignItems: 'center', flexWrap: 'wrap' }}>
            <label style={{ display: 'flex', gap: '0.35rem', alignItems: 'center' }}>
              <input
                type="checkbox"
                checked={form.include_attachment}
                onChange={(e) => update('include_attachment', e.target.checked)}
              />
              {t('scheduledReports.includeAttachment')}
            </label>
            <label style={{ display: 'flex', gap: '0.35rem', alignItems: 'center' }}>
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(e) => update('enabled', e.target.checked)}
              />
              {t('scheduledReports.enabled')}
            </label>
          </div>
          <div style={{ marginTop: '0.75rem', display: 'flex', gap: '0.5rem' }}>
            <button type="submit" className="btn btn-primary" disabled={saveMutation.isPending}>
              {saveMutation.isPending ? t('scheduledReports.saving') : t('scheduledReports.save')}
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setForm(EMPTY_FORM)}>
              {t('scheduledReports.reset')}
            </button>
          </div>
        </form>
      </div>

      <div className="card" style={{ marginBottom: '1rem' }}>
        <h3 className="card-title">{t('scheduledReports.schedulesTitle')}</h3>
        {isLoading ? (
          <p>{t('scheduledReports.loading')}</p>
        ) : !schedules || schedules.length === 0 ? (
          <p style={{ color: '#7f8c8d' }}>{t('scheduledReports.empty')}</p>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>{t('scheduledReports.colReport')}</th>
                  <th>{t('scheduledReports.colName')}</th>
                  <th>{t('scheduledReports.colCron')}</th>
                  <th>{t('scheduledReports.colFormat')}</th>
                  <th>{t('scheduledReports.colRecipients')}</th>
                  <th>{t('scheduledReports.colEnabled')}</th>
                  <th>{t('scheduledReports.colLastRun')}</th>
                  <th>{t('scheduledReports.colNextRun')}</th>
                  <th>{t('scheduledReports.colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {schedules.map((schedule) => (
                  <tr key={schedule.id}>
                    <td>{schedule.report_name || `#${schedule.report_definition_id}`}</td>
                    <td>{schedule.name}</td>
                    <td><code>{schedule.cron_expression}</code> ({schedule.timezone})</td>
                    <td>{schedule.format}</td>
                    <td>{schedule.recipients}</td>
                    <td>{schedule.enabled ? t('scheduledReports.yes') : t('scheduledReports.no')}</td>
                    <td>
                      {schedule.last_run_at ? new Date(schedule.last_run_at).toLocaleString() : '-'}
                      {schedule.last_status ? ` (${schedule.last_status})` : ''}
                    </td>
                    <td>{schedule.next_run_at ? new Date(schedule.next_run_at).toLocaleString() : '-'}</td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      <button type="button" className="btn btn-sm btn-secondary" onClick={() => handleEdit(schedule)}>
                        {t('scheduledReports.edit')}
                      </button>
                      <button
                        type="button" className="btn btn-sm btn-secondary" style={{ marginLeft: '0.25rem' }}
                        onClick={() => runNowMutation.mutate(schedule.report_definition_id)}
                        disabled={runNowMutation.isPending}
                      >
                        {t('scheduledReports.runNow')}
                      </button>
                      <button
                        type="button" className="btn btn-sm btn-secondary" style={{ marginLeft: '0.25rem' }}
                        onClick={() => setHistoryReportId(schedule.report_definition_id)}
                      >
                        {t('scheduledReports.history')}
                      </button>
                      <button
                        type="button" className="btn btn-sm btn-danger" style={{ marginLeft: '0.25rem' }}
                        onClick={() => { void handleDelete(schedule) }}
                      >
                        {t('scheduledReports.delete')}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {historyReportId !== null && (
        <div className="card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <h3 className="card-title" style={{ margin: 0 }}>{t('scheduledReports.historyTitle')}</h3>
            <button type="button" className="btn btn-sm btn-secondary" onClick={() => setHistoryReportId(null)}>
              {t('scheduledReports.close')}
            </button>
          </div>
          {historyLoading ? (
            <p>{t('scheduledReports.historyLoading')}</p>
          ) : !history || history.length === 0 ? (
            <p style={{ color: '#7f8c8d' }}>{t('scheduledReports.historyEmpty')}</p>
          ) : (
            <div style={{ overflowX: 'auto', marginTop: '0.75rem' }}>
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('scheduledReports.colStatus')}</th>
                    <th>{t('scheduledReports.colTrigger')}</th>
                    <th>{t('scheduledReports.colStarted')}</th>
                    <th>{t('scheduledReports.colRows')}</th>
                    <th>{t('scheduledReports.colEmail')}</th>
                    <th>{t('scheduledReports.colError')}</th>
                    <th>{t('scheduledReports.colOutput')}</th>
                  </tr>
                </thead>
                <tbody>
                  {history.map((run) => (
                    <tr key={run.id}>
                      <td>{run.status}</td>
                      <td>{run.triggered_by}</td>
                      <td>{run.started_at ? new Date(run.started_at).toLocaleString() : '-'}</td>
                      <td>{run.rows_exported}</td>
                      <td>{run.email_sent ? t('scheduledReports.yes') : t('scheduledReports.no')}</td>
                      <td>{run.error || '-'}</td>
                      <td>{run.output_path || '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
