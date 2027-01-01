import React, { useMemo, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { taskApi, dateTargetsApi } from '../services/api'
import { listItems } from '../utils/listItems'
import { TaskDashboard, TaskColumnDef } from '../components/TaskDashboard'
import { DateTargetBadge, DateTargetInfo, describeTarget, pickRunTarget } from '../components/DateTargetBadge'
import { useTranslation } from '../i18n'

interface Task {
  id: number
  workflow_run_id: number | null
  step_id: number | null
  title: string
  description: string
  status: string
  assigned_to_user_id: number | null
  assigned_group_id: number | null
  form_id: number | null
  task_data: any
  result_data: any
  created_at: string
  updated_at: string
  completed_at: string | null
  closed_at: string | null
  assigned_user: { id: number; username: string; full_name: string } | null
  assigned_group: { id: number; name: string } | null
  sla_response_met?: boolean | null
  sla_resolution_met?: boolean | null
}

type Tab = 'active' | 'open' | 'review' | 'owned' | 'completed' | 'closed' | 'all'

const getStatusBadgeClass = (status: string) => {
  switch (status) {
    case 'open': return 'badge-warning'
    case 'review': return 'badge-info'
    case 'owned': return 'badge-primary'
    case 'completed': return 'badge-success'
    case 'closed': return 'badge-secondary'
    default: return 'badge-secondary'
  }
}

export const AdminTaskDashboard: React.FC = () => {
  const { t } = useTranslation()
  const [tab, setTab] = useState<Tab>('active')
  const queryClient = useQueryClient()

  const { data: tasks, isLoading, error: taskError } = useQuery({
    queryKey: ['admin-tasks'],
    queryFn: async () => {
      const response = await taskApi.listTasks({ page_size: 200 })
      return listItems<Task>(response.data)
    }
  })

  const runIds = useMemo(
    () => Array.from(new Set((tasks || []).map(t => t.workflow_run_id).filter((x): x is number => x != null))),
    [tasks]
  )

  const { data: dateTargets } = useQuery({
    queryKey: ['date-targets', 'admin-task-runs', runIds],
    queryFn: async () => {
      const response = await dateTargetsApi.list({ run_ids: runIds })
      return listItems<DateTargetInfo>(response.data)
    },
    enabled: runIds.length > 0
  })

  const targetsByRun = useMemo(() => {
    const map = new Map<number, DateTargetInfo[]>()
    for (const target of dateTargets || []) {
      const list = map.get(target.workflow_run_id)
      if (list) list.push(target)
      else map.set(target.workflow_run_id, [target])
    }
    return map
  }, [dateTargets])

  const completeMutation = useMutation({
    mutationFn: (taskId: number) => taskApi.completeTask(taskId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin-tasks'] })
  })

  const closeMutation = useMutation({
    mutationFn: (taskId: number) => taskApi.closeTask(taskId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin-tasks'] })
  })

  const filtered = useMemo(() => {
    if (!tasks) return []
    if (tab === 'all') return tasks
    if (tab === 'active') return tasks.filter(t => ['open', 'review', 'owned'].includes(t.status))
    return tasks.filter(t => t.status === tab)
  }, [tasks, tab])

  const columns: TaskColumnDef[] = useMemo(() => [
    {
      key: 'id',
      label: t('adminTasks.colId'),
      csv: r => String(r.id)
    },
    {
      key: 'title',
      label: t('adminTasks.colTitle'),
      render: r => <Link to={`/tasks/${r.id}`}>{r.title}</Link>,
      csv: r => r.title
    },
    {
      key: 'status',
      label: t('adminTasks.colStatus'),
      render: r => <span className={`badge ${getStatusBadgeClass(r.status)}`}>{r.status}</span>,
      csv: r => r.status
    },
    {
      key: 'form',
      label: t('adminTasks.colForm'),
      render: r => r.form_id ? <span className="badge badge-info">{t('adminTasks.formBadge')}</span> : '-',
      csv: r => r.form_id ? 'Yes' : 'No'
    },
    {
      key: 'assigned_user',
      label: t('adminTasks.colAssignedTo'),
      render: r => r.assigned_user?.full_name || r.assigned_user?.username || '-',
      csv: r => r.assigned_user?.full_name || r.assigned_user?.username || ''
    },
    {
      key: 'assigned_group',
      label: t('adminTasks.colGroup'),
      render: r => r.assigned_group?.name || '-',
      csv: r => r.assigned_group?.name || ''
    },
    {
      key: 'workflow_run_id',
      label: t('adminTasks.colWorkflowRun'),
      render: r => r.workflow_run_id ? <Link to={`/runs/${r.workflow_run_id}`}>#{r.workflow_run_id}</Link> : '-',
      csv: r => r.workflow_run_id ? `#${r.workflow_run_id}` : ''
    },
    {
      key: 'date_target',
      label: t('adminTasks.colDateTarget'),
      render: r => <DateTargetBadge target={pickRunTarget(targetsByRun.get(r.workflow_run_id))} />,
      csv: r => describeTarget(pickRunTarget(targetsByRun.get(r.workflow_run_id)))
    },
    {
      key: 'created_at',
      label: t('adminTasks.colCreated'),
      render: r => new Date(r.created_at).toLocaleString(),
      csv: r => r.created_at || ''
    },
    {
      key: 'completed_at',
      label: t('adminTasks.colCompleted'),
      render: r => r.completed_at ? new Date(r.completed_at).toLocaleString() : '-',
      csv: r => r.completed_at || ''
    },
    {
      key: 'sla_response',
      label: t('adminTasks.colSlaResponse'),
      render: r => {
        if (r.sla_response_met === null || r.sla_response_met === undefined) return <span className="badge badge-warning">{t('adminTasks.pending')}</span>
        return r.sla_response_met
          ? <span className="badge badge-success">{t('adminTasks.met')}</span>
          : <span className="badge badge-danger">{t('adminTasks.breached')}</span>
      },
      csv: r => r.sla_response_met === null ? 'Pending' : r.sla_response_met ? 'Met' : 'Breached'
    },
    {
      key: 'sla_resolution',
      label: t('adminTasks.colSlaResolution'),
      render: r => {
        if (r.sla_resolution_met === null || r.sla_resolution_met === undefined) return <span className="badge badge-warning">{t('adminTasks.pending')}</span>
        return r.sla_resolution_met
          ? <span className="badge badge-success">{t('adminTasks.met')}</span>
          : <span className="badge badge-danger">{t('adminTasks.breached')}</span>
      },
      csv: r => r.sla_resolution_met === null ? 'Pending' : r.sla_resolution_met ? 'Met' : 'Breached'
    }
  ], [targetsByRun, t])

  const actions = (task: Task) => (
    <div style={{ display: 'flex', gap: '0.35rem' }}>
      <Link to={`/tasks/${task.id}`} className="btn btn-sm btn-secondary">{t('adminTasks.view')}</Link>
      {task.status === 'open' && !task.form_id && (
        <button
          className="btn btn-sm btn-info"
          onClick={() => completeMutation.mutate(task.id)}
          disabled={completeMutation.isPending}
        >
          {t('adminTasks.complete')}
        </button>
      )}
      {task.status === 'completed' && (
        <button
          className="btn btn-sm btn-success"
          onClick={() => closeMutation.mutate(task.id)}
          disabled={closeMutation.isPending}
        >
          {t('adminTasks.close')}
        </button>
      )}
    </div>
  )

  if (isLoading) {
    return <div className="loading">{t('adminTasks.loading')}</div>
  }

  if (taskError) {
    return <div className="error">{t('adminTasks.loadFailed', { message: (taskError as Error).message })}</div>
  }

  return (
    <div>
      <div className="card-header">
        <h2>{t('adminTasks.title')}</h2>
        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
          {(['active', 'open', 'review', 'owned', 'completed', 'closed', 'all'] as Tab[]).map(tabKey => (
            <button
              key={tabKey}
              className={`btn btn-sm ${tab === tabKey ? 'btn-primary' : 'btn-secondary'}`}
              onClick={() => setTab(tabKey)}
            >
              {t(`adminTasks.tab${tabKey.charAt(0).toUpperCase()}${tabKey.slice(1)}`)}
            </button>
          ))}
        </div>
      </div>

      <div className="card">
        <TaskDashboard
          rows={filtered}
          columns={columns}
          storageKey="admin-tasks"
          actions={actions}
          emptyMessage={t('adminTasks.empty')}
        />
      </div>
    </div>
  )
}
