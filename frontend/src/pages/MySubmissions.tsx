import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { portalApi } from '../services/api'
import { listItems } from '../utils/listItems'
import { getStatusBadgeClass, formatDuration } from './WorkflowRunsAdmin'
import { useTranslation } from '../i18n'

interface MyRun {
  id: number
  workflow_id: number
  workflow_name: string
  status: string
  triggered_by: string
  started_at: string
  completed_at: string
  error_message: string
  created_at: string
}

export const MySubmissions: React.FC = () => {
  const { t } = useTranslation()
  const [runs, setRuns] = useState<MyRun[]>([])
  const [loading, setLoading] = useState(true)
  const [statusFilter, setStatusFilter] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const pageSize = 20

  const load = useCallback(async () => {
    try {
      const res = await portalApi.myRuns()
      setRuns(listItems<MyRun>(res.data))
    } catch (error) {
      console.error('Failed to load runs:', error)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const filtered = runs.filter(r => {
    if (statusFilter && r.status !== statusFilter) return false
    const q = search.trim().toLowerCase()
    if (!q) return true
    return (
      `#${r.id}`.includes(q) ||
      String(r.id) === q.replace('#', '') ||
      (r.workflow_name || '').toLowerCase().includes(q) ||
      (r.error_message || '').toLowerCase().includes(q)
    )
  })
  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize))
  const currentPage = Math.min(page, totalPages)
  const paged = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize)

  const statuses = Array.from(new Set(runs.map(r => r.status)))

  if (loading) return <div className="loading">{t('submissions.loading')}</div>

  return (
    <div>
      <h2>{t('submissions.title')}</h2>

      {runs.length === 0 ? (
        <div className="card" style={{ textAlign: 'center', padding: '3rem', opacity: 0.7 }}>
          {t('submissions.empty')}
        </div>
      ) : (
        <>
          <div style={{ marginBottom: '1rem', maxWidth: '360px' }}>
            <input
              type="text"
              className="form-input"
              placeholder={t('submissions.searchPlaceholder')}
              value={search}
              onChange={(e) => { setSearch(e.target.value); setPage(1) }}
            />
          </div>
          <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '1rem', flexWrap: 'wrap' }}>
            <button
              className={`btn btn-sm ${!statusFilter ? 'btn-primary' : 'btn-secondary'}`}
              onClick={() => { setStatusFilter(''); setPage(1) }}
            >
              {t('submissions.allCount', { count: runs.length })}
            </button>
            {statuses.map(s => (
              <button
                key={s}
                className={`btn btn-sm ${statusFilter === s ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => { setStatusFilter(s); setPage(1) }}
              >
                {s} ({runs.filter(r => r.status === s).length})
              </button>
            ))}
          </div>

          <table className="table">
            <thead>
              <tr>
                <th>{t('submissions.colId')}</th>
                <th>{t('submissions.colWorkflow')}</th>
                <th>{t('submissions.colStatus')}</th>
                <th>{t('submissions.colStarted')}</th>
                <th>{t('submissions.colDuration')}</th>
                <th>{t('submissions.colError')}</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {paged.map(run => (
                <tr key={run.id}>
                  <td>#{run.id}</td>
                  <td>{run.workflow_name || t('submissions.workflowFallback', { id: run.workflow_id })}</td>
                  <td>
                    <span className={`badge ${getStatusBadgeClass(run.status)}`}>{run.status}</span>
                  </td>
                  <td>{run.started_at ? new Date(run.started_at).toLocaleString() : '-'}</td>
                  <td>{formatDuration(run.started_at, run.completed_at)}</td>
                  <td style={{ maxWidth: '180px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {run.error_message ? <span style={{ color: '#e74c3c', fontSize: '0.8rem' }}>{run.error_message}</span> : '-'}
                  </td>
                  <td>
                    <Link to={`/runs/${run.id}`} className="btn btn-sm btn-primary">{t('submissions.view')}</Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {filtered.length === 0 && (
            <div style={{ textAlign: 'center', padding: '2rem', color: '#7f8c8d' }}>
              {t('submissions.noMatch')}
            </div>
          )}
          {filtered.length > pageSize && (
            <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', justifyContent: 'center', marginTop: '1rem' }}>
              <button className="btn btn-sm btn-secondary" onClick={() => setPage(currentPage - 1)} disabled={currentPage <= 1}>
                {t('submissions.prev')}
              </button>
              <span>{t('submissions.pageInfo', { page: currentPage, pages: totalPages })}</span>
              <button className="btn btn-sm btn-secondary" onClick={() => setPage(currentPage + 1)} disabled={currentPage >= totalPages}>
                {t('submissions.next')}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  )
}
