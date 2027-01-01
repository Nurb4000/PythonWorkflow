import React, { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import api from '../services/api'
import { useTranslation } from '../i18n'

interface DateTargetRow {
  id: number
  workflow_run_id: number | null
  step_id: number | null
  task_id: number | null
  target_key: string
  target_datetime: string | null
  status: string
  custom_data: Record<string, any>
}

interface DateTargetResponse {
  items: DateTargetRow[]
  total: number
  page: number
  page_size: number
  pages: number
}

const PAGE_SIZE = 100

const isoDay = (d: Date) => {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

const monthBounds = (monthValue: string) => {
  const [year, month] = monthValue.split('-').map(Number)
  const start = new Date(year, (month || 1) - 1, 1, 0, 0, 0, 0)
  const end = new Date(year, month || 1, 0, 23, 59, 59, 999)
  return { from: start.toISOString(), to: end.toISOString() }
}

const statusBadge = (status: string) => {
  if (status === 'met') return 'badge-success'
  if (status === 'breached') return 'badge-danger'
  if (status === 'pending') return 'badge-warning'
  return 'badge-neutral'
}

export const CalendarPage: React.FC = () => {
  const { t } = useTranslation()
  const today = new Date()
  const [month, setMonth] = useState(`${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`)
  const [status, setStatus] = useState('')
  const [page, setPage] = useState(1)

  const { from, to } = useMemo(() => monthBounds(month), [month])

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ['calendar-date-targets', month, status, page],
    queryFn: async () => {
      const res = await api.get('/date-targets', {
        params: {
          from_date: from,
          to_date: to,
          status: status || undefined,
          page,
          page_size: PAGE_SIZE,
        },
      })
      return res.data as DateTargetResponse
    },
  })

  const items = data?.items || []
  const grouped = useMemo(() => {
    const map = new Map<string, DateTargetRow[]>()
    for (const item of items) {
      const day = item.target_datetime ? item.target_datetime.slice(0, 10) : 'unknown'
      const list = map.get(day) || []
      list.push(item)
      map.set(day, list)
    }
    return Array.from(map.entries()).sort(([a], [b]) => a.localeCompare(b))
  }, [items])

  return (
    <div className="page-container">
      <h2>{t('calendar.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>{t('calendar.subtitle')}</p>

      <div className="card" style={{ marginBottom: '1rem' }}>
        <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'end' }}>
          <div className="form-group" style={{ minWidth: '170px', marginBottom: 0 }}>
            <label className="form-label">{t('calendar.month')}</label>
            <input
              className="form-input"
              type="month"
              value={month}
              onChange={(e) => { setPage(1); setMonth(e.target.value || month) }}
            />
          </div>
          <div className="form-group" style={{ minWidth: '170px', marginBottom: 0 }}>
            <label className="form-label">{t('calendar.status')}</label>
            <select
              className="form-select"
              value={status}
              onChange={(e) => { setPage(1); setStatus(e.target.value) }}
            >
              <option value="">{t('calendar.allStatuses')}</option>
              <option value="pending">pending</option>
              <option value="met">met</option>
              <option value="breached">breached</option>
            </select>
          </div>
          <button className="btn btn-secondary" type="button" onClick={() => refetch()}>
            {t('calendar.refresh')}
          </button>
        </div>
      </div>

      {error && <div className="alert alert-error">{t('calendar.loadFailed')}</div>}
      {isLoading ? (
        <div className="loading">{t('common.loading')}</div>
      ) : grouped.length === 0 ? (
        <div className="card">{t('calendar.empty')}</div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          {grouped.map(([day, rows]) => (
            <div className="card" key={day}>
              <h3 className="card-title">{day}</h3>
              <div className="table-responsive">
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t('calendar.target')}</th>
                      <th>{t('calendar.time')}</th>
                      <th>{t('calendar.status')}</th>
                      <th>{t('calendar.run')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr key={row.id}>
                        <td><strong>{row.target_key}</strong></td>
                        <td>{row.target_datetime ? new Date(row.target_datetime).toLocaleString() : '—'}</td>
                        <td><span className={`badge ${statusBadge(row.status)}`}>{row.status}</span></td>
                        <td>
                          {row.workflow_run_id ? (
                            <Link to="/admin/runs">{t('calendar.runLink', { id: row.workflow_run_id })}</Link>
                          ) : '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      )}

      {(data?.pages || 1) > 1 && (
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '0.5rem', marginTop: '1rem' }}>
          <button className="btn btn-secondary btn-sm" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
            {t('common.previous')}
          </button>
          <span style={{ alignSelf: 'center' }}>{page} / {data?.pages}</span>
          <button className="btn btn-secondary btn-sm" disabled={page >= (data?.pages || 1)} onClick={() => setPage((p) => p + 1)}>
            {t('common.next')}
          </button>
        </div>
      )}
    </div>
  )
}
