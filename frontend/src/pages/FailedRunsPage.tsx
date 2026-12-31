import React, { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { portalApi } from '../services/api'
import { useTranslation } from '../i18n'

interface FailedRun {
  id: number
  workflow_id: number | null
  workflow_name: string
  status: string
  triggered_by: string
  started_at: string | null
  completed_at: string | null
  created_at: string | null
  error_message: string
  can_retry: boolean
}

export const FailedRunsPage: React.FC = () => {
  const { t, formatDateTime } = useTranslation()
  const queryClient = useQueryClient()
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [retryError, setRetryError] = useState('')

  const { data, isLoading, refetch } = useQuery({
    queryKey: ['portal-failed-runs'],
    queryFn: async () => {
      const response = await portalApi.failedRuns()
      return (response.data.items || []) as FailedRun[]
    },
  })

  const runs = useMemo(() => data || [], [data])
  const retryableIds = useMemo(() => runs.filter(r => r.can_retry).map(r => r.id), [runs])
  const allSelected = retryableIds.length > 0 && retryableIds.every(id => selected.has(id))

  const retryMutation = useMutation({
    mutationFn: (runIds: number[]) => portalApi.retryFailedRuns(runIds),
    onSuccess: () => {
      setRetryError('')
      setSelected(new Set())
      queryClient.invalidateQueries({ queryKey: ['portal-failed-runs'] })
    },
    onError: (err: any) => {
      setRetryError(err.response?.data?.detail || t('failedRuns.retryError'))
    },
  })

  const toggleRun = (run: FailedRun) => {
    if (!run.can_retry) return
    setSelected(prev => {
      const next = new Set(prev)
      if (next.has(run.id)) next.delete(run.id)
      else next.add(run.id)
      return next
    })
  }

  const toggleAll = () => {
    setSelected(allSelected ? new Set() : new Set(retryableIds))
  }

  const retrySelected = () => {
    if (selected.size === 0) {
      setRetryError(t('failedRuns.selectFirst'))
      return
    }
    retryMutation.mutate(Array.from(selected))
  }

  const retryResult = retryMutation.data?.data as
    | { retried?: Array<{ run_id: number; new_run_id: number }>; failed?: Array<{ run_id: number; error: string }> }
    | undefined

  if (isLoading) return <div className="loading">{t('failedRuns.loading')}</div>

  return (
    <div>
      <div className="card-header" style={{ marginBottom: '1rem' }}>
        <div>
          <h2>{t('failedRuns.title')}</h2>
          <p style={{ margin: '0.25rem 0 0', color: '#7f8c8d' }}>{t('failedRuns.subtitle')}</p>
        </div>
        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
          <button type="button" className="btn btn-sm btn-secondary" onClick={() => refetch()}>
            {t('failedRuns.refresh')}
          </button>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={retrySelected}
            disabled={retryMutation.isPending || selected.size === 0}
          >
            {retryMutation.isPending
              ? t('failedRuns.retrying')
              : t('failedRuns.retrySelected', { count: selected.size })}
          </button>
        </div>
      </div>

      {retryError && (
        <div role="alert" style={{ marginBottom: '1rem', padding: '0.75rem', backgroundColor: '#f8d7da', borderRadius: '4px' }}>
          {retryError}
        </div>
      )}

      {retryResult && ((retryResult.retried?.length || 0) > 0 || (retryResult.failed?.length || 0) > 0) && (
        <div style={{ marginBottom: '1rem', padding: '0.75rem', backgroundColor: '#d4edda', borderRadius: '4px' }}>
          {(retryResult.retried?.length || 0) > 0 && (
            <strong>{t('failedRuns.retried', { count: retryResult.retried!.length })}</strong>
          )}
          {(retryResult.retried || []).map(item => (
            <div key={item.run_id} style={{ marginTop: '0.25rem', fontSize: '0.9rem' }}>
              <Link to={`/runs/${item.new_run_id}`}>
                {t('failedRuns.newRun', { id: item.run_id, newId: item.new_run_id })}
              </Link>
            </div>
          ))}
          {(retryResult.failed?.length || 0) > 0 && (
            <div style={{ marginTop: '0.5rem' }}>
              <strong>{t('failedRuns.failed', { count: retryResult.failed!.length })}</strong>
              {(retryResult.failed || []).map(item => (
                <div key={item.run_id} style={{ marginTop: '0.25rem', fontSize: '0.9rem' }}>
                  #{item.run_id}: {item.error}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {runs.length === 0 ? (
        <div className="card" style={{ textAlign: 'center', padding: '3rem', opacity: 0.7 }}>
          {t('failedRuns.empty')}
        </div>
      ) : (
        <div className="card" style={{ overflowX: 'auto' }}>
          <table className="table">
            <thead>
              <tr>
                <th>
                  <input
                    type="checkbox"
                    aria-label={t('failedRuns.selectAll')}
                    checked={allSelected}
                    onChange={toggleAll}
                    disabled={retryableIds.length === 0}
                  />
                </th>
                <th>{t('failedRuns.colRun')}</th>
                <th>{t('failedRuns.colWorkflow')}</th>
                <th>{t('failedRuns.colTriggeredBy')}</th>
                <th>{t('failedRuns.colFailedAt')}</th>
                <th>{t('failedRuns.colError')}</th>
                <th>{t('failedRuns.colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {runs.map(run => (
                <tr key={run.id}>
                  <td>
                    <input
                      type="checkbox"
                      aria-label={t('failedRuns.selectRun', { id: run.id })}
                      checked={selected.has(run.id)}
                      onChange={() => toggleRun(run)}
                      disabled={!run.can_retry}
                    />
                  </td>
                  <td>#{run.id}</td>
                  <td>{run.workflow_name || t('failedRuns.workflowFallback', { id: run.workflow_id ?? '?' })}</td>
                  <td>{run.triggered_by || '-'}</td>
                  <td>
                    {run.completed_at || run.created_at
                      ? formatDateTime(run.completed_at || run.created_at || '')
                      : '-'}
                  </td>
                  <td style={{ maxWidth: '280px' }}>
                    {run.error_message ? (
                      <span title={run.error_message} style={{ color: '#e74c3c', fontSize: '0.85rem' }}>
                        {run.error_message}
                      </span>
                    ) : '-'}
                  </td>
                  <td>
                    <div style={{ display: 'flex', gap: '0.35rem', flexWrap: 'wrap', alignItems: 'center' }}>
                      <Link to={`/runs/${run.id}`} className="btn btn-sm btn-primary">
                        {t('failedRuns.view')}
                      </Link>
                      <button
                        type="button"
                        className="btn btn-sm btn-warning"
                        onClick={() => retryMutation.mutate([run.id])}
                        disabled={!run.can_retry || retryMutation.isPending}
                        title={!run.can_retry ? t('failedRuns.notRetryable') : undefined}
                      >
                        {t('failedRuns.retry')}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
