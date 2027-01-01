import React, { useMemo, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { taskApi, dateTargetsApi } from '../services/api'
import { listItems } from '../utils/listItems'
import { TaskDashboard, TaskColumnDef } from '../components/TaskDashboard'
import { DateTargetBadge, DateTargetInfo, describeTarget, pickRunTarget } from '../components/DateTargetBadge'
import { useAuth } from '../components/Auth'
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
  priority?: number | null
  ola_pickup_met?: boolean | null
  ola_closure_met?: boolean | null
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

interface RoleTaskDashboardProps {
  role: 'developer' | 'staff' | 'user'
  title: string
}

export const RoleTaskDashboard: React.FC<RoleTaskDashboardProps> = ({ role, title }) => {
  const { user } = useAuth()
  const { t: tr } = useTranslation()
  const [tab, setTab] = useState<Tab>('active')
  const queryClient = useQueryClient()

  const { data: tasks, isLoading, error: taskError } = useQuery({
    queryKey: ['role-tasks', role],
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
    queryKey: ['date-targets', 'role-task-runs', runIds],
    queryFn: async () => {
      const response = await dateTargetsApi.list({ run_ids: runIds })
      return listItems<DateTargetInfo>(response.data)
    },
    enabled: runIds.length > 0
  })

  const targetsByRun = useMemo(() => {
    const map = new Map<number, DateTargetInfo[]>()
    for (const t of dateTargets || []) {
      const list = map.get(t.workflow_run_id)
      if (list) list.push(t)
      else map.set(t.workflow_run_id, [t])
    }
    return map
  }, [dateTargets])

  const takeMutation = useMutation({
    mutationFn: (taskId: number) => taskApi.takeTask(taskId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['role-tasks', role] })
  })

  const completeMutation = useMutation({
    mutationFn: (taskId: number) => taskApi.completeTask(taskId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['role-tasks', role] })
  })

  const filtered = useMemo(() => {
    if (!tasks) return []

    // Filter by tab status
    let list = tab === 'all' ? tasks : tab === 'active' ? tasks.filter(t => ['open', 'review', 'owned'].includes(t.status)) : tasks.filter(t => t.status === tab)
    
    // Role-based filtering
    if (role === 'user') {
      // Users see only their own tasks
      list = list.filter(t => t.assigned_to_user_id === user?.id)
    } else if (role === 'developer' || role === 'staff') {
      // Developers/Staff see their own + group tasks, but hide closed by default
      const userGroupIds = user?.groups?.map((g: any) => g.id) || []
      list = list.filter(t => 
        t.assigned_to_user_id === user?.id || 
        (t.assigned_group_id && userGroupIds.includes(t.assigned_group_id))
      )
      // Hide closed tasks by default for developer/staff
      if (tab === 'all') {
        list = list.filter(t => t.status !== 'closed')
      }
    }
    
    return list
  }, [tasks, tab, role, user])

  const columns: TaskColumnDef[] = useMemo(() => [
    {
      key: 'id',
      label: 'ID',
      csv: r => String(r.id)
    },
    {
      key: 'title',
      label: tr('roleTasks.colTitle'),
      render: r => <Link to={`/tasks/${r.id}`}>{r.title}</Link>,
      csv: r => r.title
    },
    {
      key: 'status',
      label: tr('roleTasks.colStatus'),
      render: r => <span className={`badge ${getStatusBadgeClass(r.status)}`}>{r.status}</span>,
      csv: r => r.status
    },
    {
      key: 'form',
      label: tr('roleTasks.colForm'),
      render: r => r.form_id ? <span className="badge badge-info">{tr('roleTasks.formBadge')}</span> : '-',
      csv: r => r.form_id ? tr('roleTasks.csvYes') : tr('roleTasks.csvNo')
    },
    {
      key: 'assigned_user',
      label: tr('roleTasks.colAssignedTo'),
      render: r => r.assigned_user?.full_name || r.assigned_user?.username || '-',
      csv: r => r.assigned_user?.full_name || r.assigned_user?.username || ''
    },
    {
      key: 'assigned_group',
      label: tr('roleTasks.colGroup'),
      render: r => r.assigned_group?.name || '-',
      csv: r => r.assigned_group?.name || ''
    },
    {
      key: 'workflow_run_id',
      label: tr('roleTasks.colWorkflowRun'),
      render: r => r.workflow_run_id ? <Link to={`/runs/${r.workflow_run_id}`}>#{r.workflow_run_id}</Link> : '-',
      csv: r => r.workflow_run_id ? `#${r.workflow_run_id}` : ''
    },
    {
      key: 'date_target',
      label: tr('roleTasks.colDateTarget'),
      render: r => <DateTargetBadge target={pickRunTarget(targetsByRun.get(r.workflow_run_id))} />,
      csv: r => describeTarget(pickRunTarget(targetsByRun.get(r.workflow_run_id)))
    },
    {
      key: 'created_at',
      label: tr('roleTasks.colCreated'),
      render: r => new Date(r.created_at).toLocaleString(),
      csv: r => r.created_at || ''
    },
    {
      key: 'priority',
      label: tr('roleTasks.colPriority'),
      render: r => r.priority !== null && r.priority !== undefined
        ? <span className="badge" style={{ backgroundColor: ['#dc3545', '#fd7e14', '#ffc107', '#28a745'][r.priority - 1] || '#6c757d', color: r.priority <= 2 ? 'white' : 'inherit' }}>
            P{r.priority}
          </span>
        : '-',
      csv: r => r.priority ? `P${r.priority}` : ''
    },
    {
      key: 'ola_pickup',
      label: tr('roleTasks.colOlaPickup'),
      render: r => {
        if (r.ola_pickup_met === null || r.ola_pickup_met === undefined) return <span className="badge badge-warning">{tr('roleTasks.statusPending')}</span>
        return r.ola_pickup_met
          ? <span className="badge badge-success">{tr('roleTasks.statusMet')}</span>
          : <span className="badge badge-danger">{tr('roleTasks.statusBreached')}</span>
      },
      csv: r => r.ola_pickup_met === null ? tr('roleTasks.statusPending') : r.ola_pickup_met ? tr('roleTasks.statusMet') : tr('roleTasks.statusBreached')
    },
    {
      key: 'ola_closure',
      label: tr('roleTasks.colOlaClosure'),
      render: r => {
        if (r.ola_closure_met === null || r.ola_closure_met === undefined) return <span className="badge badge-warning">{tr('roleTasks.statusPending')}</span>
        return r.ola_closure_met
          ? <span className="badge badge-success">{tr('roleTasks.statusMet')}</span>
          : <span className="badge badge-danger">{tr('roleTasks.statusBreached')}</span>
      },
      csv: r => r.ola_closure_met === null ? tr('roleTasks.statusPending') : r.ola_closure_met ? tr('roleTasks.statusMet') : tr('roleTasks.statusBreached')
    },
    {
      key: 'sla_response',
      label: tr('roleTasks.colSlaResponse'),
      render: r => {
        if (r.sla_response_met === null || r.sla_response_met === undefined) return <span className="badge badge-warning">{tr('roleTasks.statusPending')}</span>
        return r.sla_response_met
          ? <span className="badge badge-success">{tr('roleTasks.statusMet')}</span>
          : <span className="badge badge-danger">{tr('roleTasks.statusBreached')}</span>
      },
      csv: r => r.sla_response_met === null ? tr('roleTasks.statusPending') : r.sla_response_met ? tr('roleTasks.statusMet') : tr('roleTasks.statusBreached')
    },
    {
      key: 'sla_resolution',
      label: tr('roleTasks.colSlaResolution'),
      render: r => {
        if (r.sla_resolution_met === null || r.sla_resolution_met === undefined) return <span className="badge badge-warning">{tr('roleTasks.statusPending')}</span>
        return r.sla_resolution_met
          ? <span className="badge badge-success">{tr('roleTasks.statusMet')}</span>
          : <span className="badge badge-danger">{tr('roleTasks.statusBreached')}</span>
      },
      csv: r => r.sla_resolution_met === null ? tr('roleTasks.statusPending') : r.sla_resolution_met ? tr('roleTasks.statusMet') : tr('roleTasks.statusBreached')
    }
  ], [targetsByRun, tr])

  const actions = (task: Task) => (
    <div style={{ display: 'flex', gap: '0.35rem' }}>
      <Link to={`/tasks/${task.id}`} className="btn btn-sm btn-secondary">{tr('roleTasks.actionView')}</Link>
      {task.status === 'open' && role !== 'user' && (
        <button
          className="btn btn-sm btn-info"
          onClick={() => takeMutation.mutate(task.id)}
          disabled={takeMutation.isPending}
        >
          {tr('roleTasks.actionTake')}
        </button>
      )}
      {task.status === 'owned' && !task.form_id && (
        <button
          className="btn btn-sm btn-success"
          onClick={() => completeMutation.mutate(task.id)}
          disabled={completeMutation.isPending}
        >
          {tr('roleTasks.actionComplete')}
        </button>
      )}
    </div>
  )

  if (isLoading) {
    return <div className="loading">{tr('roleTasks.loading')}</div>
  }

  if (taskError) {
    return <div className="error">{tr('roleTasks.loadFailed', { message: (taskError as Error).message })}</div>
  }

  return (
    <div>
      <div className="card-header">
        <h2>{title}</h2>
        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
          {(['active', 'open', 'review', 'owned', 'completed', 'closed', 'all'] as Tab[]).map(tabKey => (
            <button
              key={tabKey}
              className={`btn btn-sm ${tab === tabKey ? 'btn-primary' : 'btn-secondary'}`}
              onClick={() => setTab(tabKey)}
            >
              {tr(`roleTasks.tab${tabKey.charAt(0).toUpperCase() + tabKey.slice(1)}`)}
            </button>
          ))}
        </div>
      </div>

      <div className="card">
        <TaskDashboard
          rows={filtered}
          columns={columns}
          storageKey={`${role}-tasks`}
          actions={actions}
          emptyMessage={tr('roleTasks.empty', { role })}
        />
      </div>
    </div>
  )
}
