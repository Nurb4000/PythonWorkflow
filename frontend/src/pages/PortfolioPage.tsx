import React, { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import api from '../services/api'
import { useTranslation } from '../i18n'

interface DateTargetItem {
  id: number
  target_key: string
  target_datetime: string | null
  status: string
}

interface PortfolioItem {
  run_id: number
  workflow_id: number | null
  workflow_name: string
  project_title: string
  status: string
  requester_name: string
  department: string
  sponsor_name: string
  project_type: string
  project_tier: string
  business_priority: string
  estimated_budget: number | null
  approved_budget: number | null
  budget_spent: number | null
  actual_cost: number | null
  currency: string
  percent_complete: number | null
  target_start_date: string | null
  target_end_date: string | null
  actual_end_date: string | null
  current_task: string | null
  date_targets: DateTargetItem[]
}

interface BudgetSummary {
  estimated_budget: number
  approved_budget: number
  budget_spent: number
  actual_cost: number
  actual_vs_estimated: number
  actual_vs_approved: number
}

interface PortfolioResponse {
  items: PortfolioItem[]
  total: number
  page: number
  page_size: number
  pages: number
  summary: {
    project_count: number
    by_status: Record<string, number>
    by_tier: Record<string, number>
    budgets: Record<string, BudgetSummary>
  }
}

const PAGE_SIZE = 25

const statusBadge = (status: string) => {
  if (status === 'completed') return 'badge-success'
  if (status === 'failed') return 'badge-danger'
  if (status === 'waiting') return 'badge-warning'
  if (status === 'running') return 'badge-info'
  return 'badge-neutral'
}

const money = (value: number | null | undefined, currency: string) => {
  if (value === null || value === undefined) return '—'
  return `${currency} ${Number(value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

export const PortfolioPage: React.FC = () => {
  const { t } = useTranslation()
  const [page, setPage] = useState(1)
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [appliedSearch, setAppliedSearch] = useState('')

  const { data, isLoading, error } = useQuery({
    queryKey: ['portfolio-projects', page, appliedSearch, status],
    queryFn: async () => {
      const res = await api.get('/portfolio/projects', {
        params: {
          page,
          page_size: PAGE_SIZE,
          search: appliedSearch || undefined,
          status: status || undefined,
        },
      })
      return res.data as PortfolioResponse
    },
  })

  const items = data?.items || []
  const summary = data?.summary
  const budgetRows = useMemo(
    () => Object.entries(summary?.budgets || {}),
    [summary],
  )

  const applySearch = (e: React.FormEvent) => {
    e.preventDefault()
    setPage(1)
    setAppliedSearch(search.trim())
  }

  return (
    <div className="page-container">
      <h2>{t('portfolio.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>{t('portfolio.subtitle')}</p>

      {summary && (
        <>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: '1rem', margin: '1rem 0' }}>
            <div className="stat-card">
              <div className="stat-value">{summary.project_count}</div>
              <div className="stat-label">{t('portfolio.projects')}</div>
            </div>
            <div className="stat-card">
              <div className="stat-value">{Object.entries(summary.by_status).map(([k, v]) => `${k}: ${v}`).join(' · ') || '—'}</div>
              <div className="stat-label">{t('portfolio.byStatus')}</div>
            </div>
            <div className="stat-card">
              <div className="stat-value">{Object.entries(summary.by_tier).map(([k, v]) => `${k}: ${v}`).join(' · ') || '—'}</div>
              <div className="stat-label">{t('portfolio.byTier')}</div>
            </div>
          </div>
          {budgetRows.length > 0 && (
            <div className="card" style={{ marginBottom: '1rem' }}>
              <h3 className="card-title">{t('portfolio.budgets')}</h3>
              <div className="table-responsive">
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t('portfolio.currency')}</th>
                      <th>{t('portfolio.estimated')}</th>
                      <th>{t('portfolio.approved')}</th>
                      <th>{t('portfolio.spent')}</th>
                      <th>{t('portfolio.actual')}</th>
                      <th>{t('portfolio.variance')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {budgetRows.map(([currency, b]) => (
                      <tr key={currency}>
                        <td>{currency}</td>
                        <td>{money(b.estimated_budget, currency)}</td>
                        <td>{money(b.approved_budget, currency)}</td>
                        <td>{money(b.budget_spent, currency)}</td>
                        <td>{money(b.actual_cost, currency)}</td>
                        <td style={{ color: b.actual_vs_estimated > 0 ? 'var(--danger, #c0392b)' : 'inherit' }}>
                          {money(b.actual_vs_estimated, currency)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}

      <div className="card" style={{ marginBottom: '1rem' }}>
        <form onSubmit={applySearch} style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'end' }}>
          <div className="form-group" style={{ flex: 1, minWidth: '220px', marginBottom: 0 }}>
            <label className="form-label">{t('portfolio.search')}</label>
            <input
              className="form-input"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={t('portfolio.searchPlaceholder')}
            />
          </div>
          <div className="form-group" style={{ minWidth: '170px', marginBottom: 0 }}>
            <label className="form-label">{t('portfolio.status')}</label>
            <select
              className="form-select"
              value={status}
              onChange={(e) => { setPage(1); setStatus(e.target.value) }}
            >
              <option value="">{t('portfolio.allStatuses')}</option>
              <option value="running">running</option>
              <option value="waiting">waiting</option>
              <option value="completed">completed</option>
              <option value="failed">failed</option>
              <option value="cancelled">cancelled</option>
            </select>
          </div>
          <button className="btn btn-primary" type="submit">{t('portfolio.apply')}</button>
        </form>
      </div>

      {error && <div className="alert alert-error">{t('portfolio.loadFailed')}</div>}
      {isLoading ? (
        <div className="loading">{t('common.loading')}</div>
      ) : items.length === 0 ? (
        <div className="card">{t('portfolio.empty')}</div>
      ) : (
        <div className="card">
          <div className="table-responsive">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('portfolio.project')}</th>
                  <th>{t('portfolio.status')}</th>
                  <th>{t('portfolio.tier')}</th>
                  <th>{t('portfolio.department')}</th>
                  <th>{t('portfolio.estimated')}</th>
                  <th>{t('portfolio.actual')}</th>
                  <th>{t('portfolio.progress')}</th>
                  <th>{t('portfolio.currentTask')}</th>
                  <th>{t('portfolio.targets')}</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.run_id}>
                    <td>
                      <strong>{item.project_title}</strong>
                      <div style={{ fontSize: '0.8rem', color: '#7f8c8d' }}>
                        {item.requester_name}{item.sponsor_name ? ` · ${item.sponsor_name}` : ''}
                      </div>
                      <Link to="/admin/runs" style={{ fontSize: '0.8rem' }}>
                        {t('portfolio.runLink', { id: item.run_id })}
                      </Link>
                    </td>
                    <td><span className={`badge ${statusBadge(item.status)}`}>{item.status}</span></td>
                    <td>{item.project_tier}</td>
                    <td>{item.department || '—'}</td>
                    <td>{money(item.estimated_budget, item.currency)}</td>
                    <td>{money(item.actual_cost, item.currency)}</td>
                    <td>{item.percent_complete != null ? `${item.percent_complete}%` : '—'}</td>
                    <td>{item.current_task || '—'}</td>
                    <td>
                      {item.date_targets.length === 0 ? '—' : (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '0.15rem' }}>
                          {item.date_targets.map((dt) => (
                            <small key={dt.id}>
                              {dt.target_key}: {dt.status} ({dt.target_datetime ? dt.target_datetime.slice(0, 10) : '—'})
                            </small>
                          ))}
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: '1rem' }}>
            <span style={{ color: '#7f8c8d' }}>
              {t('portfolio.pageInfo', { page: data?.page || 1, pages: data?.pages || 1, total: data?.total || 0 })}
            </span>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button className="btn btn-secondary btn-sm" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
                {t('common.previous')}
              </button>
              <button className="btn btn-secondary btn-sm" disabled={page >= (data?.pages || 1)} onClick={() => setPage((p) => p + 1)}>
                {t('common.next')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
