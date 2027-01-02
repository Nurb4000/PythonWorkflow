import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { adminApi, bulkApi, runApi, aiApi } from '../services/api'
import { RunsTable, ColumnDef } from '../components/RunsTable'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface Run {
  id: number
  workflow_id: number | null
  workflow_name: string
  status: string
  triggered_by: string
  started_at: string
  completed_at: string
  created_at: string
  error_message: string
  steps_total: number
  steps_completed: number
  steps_failed: number
  steps_running: number
  steps_pending: number
  steps_skipped: number
}

type Tab = 'active' | 'completed' | 'all'

const TERMINAL = ['completed', 'failed', 'cancelled']
const ACTIVE_STATUSES = ['pending', 'running']
const CANCELLABLE = ['pending', 'running', 'waiting', 'timeout', 'paused']

type BulkResult =
  | { kind: 'cancel'; cancelled: number[]; failed: Array<{ run_id: number; error: string }> }
  | { kind: 'retry'; retried: Array<{ run_id: number; new_run_id: number }>; failed: Array<{ run_id: number; error: string }> }

export const getStatusBadgeClass = (status: string) => {
  switch (status) {
    case 'completed': return 'badge-success'
    case 'failed': return 'badge-danger'
    case 'running': return 'badge-info'
    case 'pending': return 'badge-warning'
    default: return 'badge-warning'
  }
}

export const formatDuration = (startedAt: string, completedAt: string) => {
  if (!startedAt || !completedAt) return '-'
  const start = new Date(startedAt).getTime()
  const end = new Date(completedAt).getTime()
  const seconds = Math.round((end - start) / 1000)
  if (seconds < 60) return `${seconds}s`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`
}

export const WorkflowRunsAdmin: React.FC = () => {
  const { t, formatDateTime } = useTranslation()
  const [tab, setTab] = useState<Tab>('active')
  const [workflowFilter, setWorkflowFilter] = useState<string>('')
  const [aiDiagnosing, setAiDiagnosing] = useState<number | null>(null)
  const [aiDiagnosis, setAiDiagnosis] = useState<Record<number, any>>({})
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [bulkResult, setBulkResult] = useState<BulkResult | null>(null)
  const [bulkError, setBulkError] = useState('')
  const queryClient = useQueryClient()

  const { data: runs, isLoading } = useQuery({
    queryKey: ['admin-runs-all'],
    queryFn: async () => {
      const response = await adminApi.listRuns({ page: 1, page_size: 200 })
      return listItems<Run>(response.data)
    }
  })

  const cancelMutation = useMutation({
    mutationFn: (run: Run) => runApi.cancel(run.workflow_id!, run.id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin-runs-all'] })
  })

  const bulkCancelMutation = useMutation({
    mutationFn: (runIds: number[]) => bulkApi.cancelRuns(runIds),
    onSuccess: (response) => {
      const data = response.data || {}
      setBulkResult({ kind: 'cancel', cancelled: data.cancelled || [], failed: data.failed || [] })
      setSelectedIds(new Set())
      queryClient.invalidateQueries({ queryKey: ['admin-runs-all'] })
    },
    onError: (err: any) => {
      setBulkError(err.response?.data?.detail || t('workflowRuns.bulkError'))
    },
  })

  const bulkRetryMutation = useMutation({
    mutationFn: (runIds: number[]) => bulkApi.retryRuns(runIds),
    onSuccess: (response) => {
      const data = response.data || {}
      setBulkResult({ kind: 'retry', retried: data.retried || [], failed: data.failed || [] })
      setSelectedIds(new Set())
      queryClient.invalidateQueries({ queryKey: ['admin-runs-all'] })
    },
    onError: (err: any) => {
      setBulkError(err.response?.data?.detail || t('workflowRuns.bulkError'))
    },
  })

  const handleAiDiagnose = useCallback(async (run: Run) => {
    if (!run.error_message) return
    setAiDiagnosing(run.id)
    try {
      const res = await aiApi.explainError({
        step_type: 'unknown',
        step_config: {},
        error_message: run.error_message,
        input_data_sample: {},
      })
      setAiDiagnosis(prev => ({ ...prev, [run.id]: res.data.result }))
    } catch (err: any) {
      setAiDiagnosis(prev => ({ ...prev, [run.id]: { error: err.response?.data?.detail || t('workflowRuns.aiDiagnosisFailed') } }))
    } finally {
      setAiDiagnosing(null)
    }
  }, [t])

  const workflows = useMemo(() => {
    const map = new Map<number, string>()
    ;(runs || []).forEach(r => {
      if (r.workflow_id != null && !map.has(r.workflow_id)) map.set(r.workflow_id, r.workflow_name || `#${r.workflow_id}`)
    })
    return Array.from(map.entries())
      .sort((a, b) => a[1].localeCompare(b[1]))
      .map(([id, name]) => ({ id, name }))
  }, [runs])

  const filtered = useMemo(() => {
    let list = runs || []
    if (tab === 'active') list = list.filter(r => ACTIVE_STATUSES.includes(r.status))
    else if (tab === 'completed') list = list.filter(r => TERMINAL.includes(r.status))
    if (workflowFilter) list = list.filter(r => r.workflow_id === Number(workflowFilter))
    return list
  }, [runs, tab, workflowFilter])

  useEffect(() => {
    setSelectedIds(new Set())
    setBulkResult(null)
    setBulkError('')
  }, [tab, workflowFilter])

  const selectedRuns = useMemo(
    () => (runs || []).filter(r => selectedIds.has(r.id)),
    [runs, selectedIds]
  )
  const cancellableIds = useMemo(
    () => selectedRuns.filter(r => CANCELLABLE.includes(r.status)).map(r => r.id),
    [selectedRuns]
  )
  const retryableIds = useMemo(
    () => selectedRuns.filter(r => r.status === 'failed').map(r => r.id),
    [selectedRuns]
  )
  const runBulkCancel = () => {
    setBulkError('')
    setBulkResult(null)
    bulkCancelMutation.mutate(cancellableIds)
  }
  const runBulkRetry = () => {
    setBulkError('')
    setBulkResult(null)
    bulkRetryMutation.mutate(retryableIds)
  }

  const columns: ColumnDef[] = useMemo(() => [
    {
      key: 'id',
      label: t('workflowRuns.columnId'),
      csv: r => String(r.id)
    },
    {
      key: 'workflow',
      label: t('workflowRuns.columnWorkflow'),
      render: r => r.workflow_id
        ? <Link to={`/workflows/${r.workflow_id}`}>{r.workflow_name || `#${r.workflow_id}`}</Link>
        : <span>{r.workflow_name || t('workflowRuns.unknownWorkflow')}</span>,
      csv: r => r.workflow_name || (r.workflow_id ? `#${r.workflow_id}` : t('workflowRuns.unknownWorkflow'))
    },
    {
      key: 'status',
      label: t('workflowRuns.columnStatus'),
      render: r => <span className={`badge ${getStatusBadgeClass(r.status)}`}>{r.status}</span>,
      csv: r => r.status
    },
    {
      key: 'triggered_by',
      label: t('workflowRuns.columnTriggeredBy'),
      csv: r => r.triggered_by || ''
    },
    {
      key: 'steps',
      label: t('workflowRuns.columnSteps'),
      render: r => `${r.steps_completed}/${r.steps_total}`,
      csv: r => `${r.steps_completed}/${r.steps_total}`
    },
    {
      key: 'started_at',
      label: t('workflowRuns.columnStarted'),
      render: r => r.started_at ? formatDateTime(r.started_at) : '-',
      csv: r => r.started_at || ''
    },
    {
      key: 'completed_at',
      label: t('workflowRuns.columnCompleted'),
      render: r => r.completed_at ? formatDateTime(r.completed_at) : '-',
      csv: r => r.completed_at || ''
    },
    {
      key: 'duration',
      label: t('workflowRuns.columnDuration'),
      render: r => formatDuration(r.started_at, r.completed_at),
      csv: r => formatDuration(r.started_at, r.completed_at)
    },
    {
      key: 'error_message',
      label: t('workflowRuns.columnError'),
      render: r => (
        <div style={{ maxWidth: '280px' }}>
          <span style={{
            color: r.error_message ? '#e74c3c' : 'inherit',
            maxWidth: '220px',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            display: 'inline-block'
          }}>
            {r.error_message || '-'}
          </span>
          {r.error_message && (
            <div style={{ marginTop: '0.25rem' }}>
              <button
                className="btn btn-sm btn-warning"
                onClick={() => handleAiDiagnose(r)}
                disabled={aiDiagnosing === r.id}
                style={{ fontSize: '0.7rem', padding: '0.15rem 0.4rem' }}
              >
                {aiDiagnosing === r.id ? '...' : 'AI'}
              </button>
            </div>
          )}
          {aiDiagnosis[r.id] && (
            <div style={{ marginTop: '0.25rem', padding: '0.4rem', background: '#fef9e7', borderRadius: '4px', border: '1px solid #f9e79f', fontSize: '0.75rem' }}>
              {aiDiagnosis[r.id].error ? (
                <span style={{ color: '#e74c3c' }}>{aiDiagnosis[r.id].error}</span>
              ) : (
                <>
                  {aiDiagnosis[r.id].explanation && <div>{aiDiagnosis[r.id].explanation}</div>}
                  {aiDiagnosis[r.id].suggested_fix && <div><strong>{t('workflowRuns.fix')}</strong> {aiDiagnosis[r.id].suggested_fix}</div>}
                </>
              )}
            </div>
          )}
        </div>
      ),
      csv: r => r.error_message || ''
    }
  ], [t, aiDiagnosing, aiDiagnosis, formatDateTime, handleAiDiagnose])

  const actions = (run: Run) => (
    <div style={{ display: 'flex', gap: '0.35rem' }}>
      <Link to={`/runs/${run.id}`} className="btn btn-sm btn-primary">{t('workflowRuns.view')}</Link>
      {run.workflow_id != null && (
        <Link to={`/workflows/${run.workflow_id}/design`} className="btn btn-sm btn-secondary">{t('workflowRuns.edit')}</Link>
      )}
      {run.status === 'failed' && (
        <button
          className="btn btn-sm btn-warning"
          onClick={() => {
            setBulkError('')
            setBulkResult(null)
            bulkRetryMutation.mutate([run.id])
          }}
          disabled={bulkRetryMutation.isPending}
        >
          {t('workflowRuns.retry')}
        </button>
      )}
      {CANCELLABLE.includes(run.status) && run.workflow_id != null && (
        <button
          className="btn btn-sm btn-danger"
          onClick={() => cancelMutation.mutate(run)}
          disabled={cancelMutation.isPending}
        >
          {t('workflowRuns.cancel')}
        </button>
      )}
    </div>
  )

  if (isLoading) {
    return <div className="loading">{t('workflowRuns.loading')}</div>
  }

  return (
    <div>
      <div className="card-header">
        <h2>{t('workflowRuns.title')}</h2>
        <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
          <select
            className="form-select"
            style={{ width: 'auto' }}
            value={workflowFilter}
            onChange={(e) => setWorkflowFilter(e.target.value)}
          >
            <option value="">{t('workflowRuns.allWorkflows')}</option>
            {workflows.map(w => (
              <option key={w.id} value={w.id}>{w.name}</option>
            ))}
          </select>
          <button
            className={`btn btn-sm ${tab === 'active' ? 'btn-info' : 'btn-secondary'}`}
            onClick={() => setTab('active')}
          >
            {t('workflowRuns.tabActive')}
          </button>
          <button
            className={`btn btn-sm ${tab === 'completed' ? 'btn-success' : 'btn-secondary'}`}
            onClick={() => setTab('completed')}
          >
            {t('workflowRuns.tabCompleted')}
          </button>
          <button
            className={`btn btn-sm ${tab === 'all' ? 'btn-primary' : 'btn-secondary'}`}
            onClick={() => setTab('all')}
          >
            {t('workflowRuns.tabAll')}
          </button>
        </div>
      </div>

      <div className="card" style={{ marginBottom: '1rem', padding: '0.75rem 1rem' }}>
        <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
          <button
            className="btn btn-sm btn-danger"
            onClick={runBulkCancel}
            disabled={bulkCancelMutation.isPending || cancellableIds.length === 0}
          >
            {bulkCancelMutation.isPending
              ? t('workflowRuns.cancellingSelected')
              : t('workflowRuns.cancelSelected', { count: cancellableIds.length })}
          </button>
          <button
            className="btn btn-sm btn-warning"
            onClick={runBulkRetry}
            disabled={bulkRetryMutation.isPending || retryableIds.length === 0}
          >
            {bulkRetryMutation.isPending
              ? t('workflowRuns.retryingSelected')
              : t('workflowRuns.retrySelected', { count: retryableIds.length })}
          </button>
          <span style={{ fontSize: '0.85rem', opacity: 0.75 }}>
            {t('runsTable.recordCount', { filtered: filtered.length, total: (runs || []).length })}
          </span>
        </div>
        {bulkError && (
          <div role="alert" style={{ marginTop: '0.5rem', color: '#e74c3c' }}>{bulkError}</div>
        )}
        {bulkResult && (
          <div style={{ marginTop: '0.5rem', fontSize: '0.9rem' }}>
            {bulkResult.kind === 'cancel' && bulkResult.cancelled.length > 0 && (
              <div>{t('workflowRuns.bulkCancelled', { count: bulkResult.cancelled.length })}</div>
            )}
            {bulkResult.kind === 'retry' && bulkResult.retried.length > 0 && (
              <div>
                <div>{t('workflowRuns.bulkRetried', { count: bulkResult.retried.length })}</div>
                {bulkResult.retried.map(item => (
                  <div key={item.run_id}>
                    <Link to={`/runs/${item.new_run_id}`}>
                      {t('workflowRuns.bulkNewRun', { id: item.run_id, newId: item.new_run_id })}
                    </Link>
                  </div>
                ))}
              </div>
            )}
            {bulkResult.failed.length > 0 && (
              <div style={{ marginTop: '0.25rem' }}>
                <strong>{t('workflowRuns.bulkFailed', { count: bulkResult.failed.length })}</strong>
                {bulkResult.failed.map(item => (
                  <div key={item.run_id}>#{item.run_id}: {item.error}</div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="card">
        <RunsTable
          rows={filtered}
          columns={columns}
          storageKey="admin-runs"
          actions={actions}
          emptyMessage={t('workflowRuns.noRuns')}
          selectable
          selectedIds={selectedIds}
          onSelectionChange={setSelectedIds}
          isRowSelectable={r => CANCELLABLE.includes(r.status) || r.status === 'failed'}
        />
      </div>
    </div>
  )
}
