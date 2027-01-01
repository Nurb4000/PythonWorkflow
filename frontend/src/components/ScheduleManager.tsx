import React, { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { adminApi, aiApi } from '../services/api'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface Schedule {
  id: number
  workflow_id: number
  cron_expression: string
  is_enabled: boolean
  last_run_at: string
  next_run_at: string
}

export const ScheduleManager: React.FC = () => {
  const { t } = useTranslation()
  const [showAdd, setShowAdd] = useState(false)
  const [newSchedule, setNewSchedule] = useState({
    workflow_id: '',
    cron_expression: '0 0 * * *',
    is_enabled: true
  })
  const [cronPrompt, setCronPrompt] = useState('')
  const [cronAiLoading, setCronAiLoading] = useState(false)
  const [cronAiError, setCronAiError] = useState('')
  const [cronAiHint, setCronAiHint] = useState('')
  const queryClient = useQueryClient()

  const { data: schedules, isLoading } = useQuery({
    queryKey: ['schedules'],
    queryFn: async () => {
      const response = await adminApi.listSchedules()
      return listItems<Schedule>(response.data)
    }
  })

  const createMutation = useMutation({
    mutationFn: (data: any) => adminApi.createSchedule(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['schedules'] })
      setShowAdd(false)
      setNewSchedule({ workflow_id: '', cron_expression: '0 0 * * *', is_enabled: true })
    }
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: any }) => 
      adminApi.updateSchedule(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['schedules'] })
    }
  })

  const deleteMutation = useMutation({
    mutationFn: (id: number) => adminApi.deleteSchedule(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['schedules'] })
    }
  })

  const handleToggle = async (schedule: Schedule) => {
    await updateMutation.mutateAsync({
      id: schedule.id,
      data: { is_enabled: !schedule.is_enabled }
    })
  }

  const handleAiCron = async () => {
    if (!cronPrompt.trim()) return
    setCronAiLoading(true)
    setCronAiError('')
    setCronAiHint('')
    try {
      const res = await aiApi.assistCron(cronPrompt.trim())
      const payload = res.data?.result || res.data || {}
      const result = payload.result || payload
      if (typeof result.cron_expression === 'string' && result.cron_expression) {
        setNewSchedule((prev) => ({ ...prev, cron_expression: result.cron_expression }))
        setCronAiHint(t('scheduleManager.aiApplied', {
          description: result.description || result.cron_expression,
          timezone: result.timezone || 'UTC',
        }))
      } else {
        setCronAiError(t('scheduleManager.aiFailed'))
      }
    } catch (error: any) {
      setCronAiError(error.response?.data?.detail || error.message || t('scheduleManager.aiFailed'))
    } finally {
      setCronAiLoading(false)
    }
  }

  if (isLoading) {
    return <div className="loading">{t('scheduleManager.loading')}</div>
  }

  return (
    <div style={{ marginTop: '1rem' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
        <button 
          className="btn btn-primary"
          onClick={() => setShowAdd(!showAdd)}
        >
          {showAdd ? t('scheduleManager.cancel') : t('scheduleManager.new')}
        </button>
      </div>

      {showAdd && (
        <div className="card">
          <h4 className="card-title">{t('scheduleManager.createTitle')}</h4>
          <form onSubmit={(e) => {
            e.preventDefault()
            createMutation.mutate({
              ...newSchedule,
              workflow_id: parseInt(newSchedule.workflow_id),
              cron_expression: newSchedule.cron_expression
            })
          }}>
            <div className="form-group">
              <label className="form-label">{t('scheduleManager.workflowId')}</label>
              <input
                type="number"
                className="form-input"
                value={newSchedule.workflow_id}
                onChange={(e) => setNewSchedule({...newSchedule, workflow_id: e.target.value})}
                required
                placeholder={t('scheduleManager.workflowIdPlaceholder')}
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('scheduleManager.cronExpression')}</label>
              <input
                type="text"
                className="form-input"
                value={newSchedule.cron_expression}
                onChange={(e) => setNewSchedule({...newSchedule, cron_expression: e.target.value})}
                required
                placeholder={t('scheduleManager.cronPlaceholder')}
              />
              <small style={{ color: '#7f8c8d', display: 'block', marginTop: '0.25rem' }}>
                {t('scheduleManager.cronFormat')}
              </small>
              <div style={{ marginTop: '0.5rem', padding: '0.75rem', background: '#fef9e7', borderRadius: '6px', border: '1px solid #f9e79f' }}>
                <label className="form-label">{t('scheduleManager.aiAssistLabel')}</label>
                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  <input
                    type="text"
                    className="form-input"
                    data-testid="schedule-ai-prompt"
                    value={cronPrompt}
                    onChange={(e) => setCronPrompt(e.target.value)}
                    placeholder={t('scheduleManager.aiAssistPlaceholder')}
                    style={{ flex: 1 }}
                  />
                  <button
                    type="button"
                    className="btn btn-warning"
                    data-testid="schedule-ai-assist"
                    onClick={handleAiCron}
                    disabled={cronAiLoading || !cronPrompt.trim()}
                  >
                    {cronAiLoading ? t('scheduleManager.aiGenerating') : t('scheduleManager.aiAssistButton')}
                  </button>
                </div>
                {cronAiError && <div role="alert" style={{ color: '#c0392b', marginTop: '0.5rem' }}>{cronAiError}</div>}
                {cronAiHint && <div role="status" style={{ color: '#1e8449', marginTop: '0.5rem' }}>{cronAiHint}</div>}
              </div>
            </div>
            <div className="form-group">
              <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                <input
                  type="checkbox"
                  checked={newSchedule.is_enabled}
                  onChange={(e) => setNewSchedule({...newSchedule, is_enabled: e.target.checked})}
                />
                {t('scheduleManager.enabled')}
              </label>
            </div>
            <button type="submit" className="btn btn-success" disabled={createMutation.isPending}>
              {createMutation.isPending ? t('scheduleManager.creating') : t('scheduleManager.create')}
            </button>
          </form>
        </div>
      )}

      <div className="card">
        <table className="table">
          <thead>
            <tr>
              <th>ID</th>
              <th>{t('scheduleManager.workflowId')}</th>
              <th>{t('scheduleManager.cronExpression')}</th>
              <th>{t('scheduleManager.status')}</th>
              <th>{t('scheduleManager.lastRun')}</th>
              <th>{t('scheduleManager.nextRun')}</th>
              <th>{t('scheduleManager.actions')}</th>
            </tr>
          </thead>
          <tbody>
            {schedules?.map((schedule: Schedule) => (
              <tr key={schedule.id}>
                <td>{schedule.id}</td>
                <td>{schedule.workflow_id}</td>
                <td style={{ fontFamily: 'monospace' }}>{schedule.cron_expression}</td>
                <td>
                  <span className={`badge ${schedule.is_enabled ? 'badge-success' : 'badge-danger'}`}>
                    {schedule.is_enabled ? t('scheduleManager.enabled') : t('scheduleManager.disabled')}
                  </span>
                </td>
                <td>{schedule.last_run_at ? new Date(schedule.last_run_at).toLocaleString() : t('scheduleManager.never')}</td>
                <td>{schedule.next_run_at ? new Date(schedule.next_run_at).toLocaleString() : '-'}</td>
                <td>
                  <button 
                    className="btn btn-sm btn-secondary"
                    onClick={() => handleToggle(schedule)}
                    style={{marginRight: '0.5rem'}}
                  >
                    {schedule.is_enabled ? t('scheduleManager.disable') : t('scheduleManager.enable')}
                  </button>
                  <button 
                    className="btn btn-sm btn-danger"
                    onClick={() => deleteMutation.mutate(schedule.id)}
                  >
                    {t('scheduleManager.delete')}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
