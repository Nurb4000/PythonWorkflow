import React, { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { adminApi } from '../services/api'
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
