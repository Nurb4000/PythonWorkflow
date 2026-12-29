/**
 * T2.2: Saved report dashboards with KPI cards.
 *
 * A dashboard is a saved grid of cards. Each card runs a report definition and
 * shows one aggregated value (row count, sum, avg, min, max, first/last field).
 * Cards and dashboards are stored through /reports/dashboards.
 */
import React, { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import axios from 'axios'
import { useTranslation } from '../i18n'

const API_URL = '/api'

const authHeaders = () => ({
  Authorization: `Bearer ${localStorage.getItem('token')}`,
})

interface ReportDefinition {
  id: number
  name: string
  description: string
  columns: Array<{ field?: string; label?: string }>
}

interface DashboardCard {
  id?: string
  report_id: number
  title: string
  metric: string
  field: string | null
  format: string
}

interface Dashboard {
  id: number
  name: string
  description: string
  cards: DashboardCard[]
  is_active: boolean
}

interface CardResult {
  card_id: string | null
  title: string
  report_id: number
  report_name: string | null
  metric: string
  field: string | null
  format: string
  value: any
  row_count: number
  error: string | null
}

interface ExecuteResult {
  dashboard_id: number
  name: string
  cards: CardResult[]
}

interface DashboardForm {
  name: string
  description: string
  cards: DashboardCard[]
}

const METRICS = ['count', 'sum', 'avg', 'min', 'max', 'first', 'last'] as const
const FORMATS = ['number', 'decimal', 'percent', 'text'] as const

const errorMessage = (error: unknown, fallback: string): string => {
  if (axios.isAxiosError(error)) {
    const detail = (error.response?.data as { detail?: string } | undefined)?.detail
    return detail || error.message
  }
  return fallback
}

const emptyForm = (): DashboardForm => ({ name: '', description: '', cards: [] })

export const ReportDashboards: React.FC = () => {
  const { t, locale } = useTranslation()
  const queryClient = useQueryClient()
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [editingId, setEditingId] = useState<number | 'new' | null>(null)
  const [form, setForm] = useState<DashboardForm>(emptyForm())
  const [formError, setFormError] = useState('')

  const { data: reports = [] } = useQuery({
    queryKey: ['reports'],
    queryFn: async () => {
      const res = await axios.get(`${API_URL}/reports/`, { headers: authHeaders() })
      return (res.data.items || []) as ReportDefinition[]
    },
  })

  const { data: dashboards = [], isError: dashboardsError } = useQuery({
    queryKey: ['reportDashboards'],
    queryFn: async () => {
      const res = await axios.get(`${API_URL}/reports/dashboards`, { headers: authHeaders() })
      return (res.data.items || []) as Dashboard[]
    },
  })

  useEffect(() => {
    if (dashboards.length === 0) {
      setSelectedId(null)
      return
    }
    if (selectedId === null || !dashboards.some((d) => d.id === selectedId)) {
      setSelectedId(dashboards[0].id)
    }
  }, [dashboards, selectedId])

  const selected = useMemo(
    () => dashboards.find((d) => d.id === selectedId) || null,
    [dashboards, selectedId]
  )

  const executeQuery = useQuery({
    queryKey: ['reportDashboardExecute', selectedId],
    enabled: selectedId !== null && editingId === null,
    queryFn: async () => {
      const res = await axios.post(
        `${API_URL}/reports/dashboards/${selectedId}/execute`,
        {},
        { headers: authHeaders() }
      )
      return res.data as ExecuteResult
    },
  })

  const reportById = useMemo(() => {
    const map = new Map<number, ReportDefinition>()
    reports.forEach((r) => map.set(r.id, r))
    return map
  }, [reports])

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['reportDashboards'] })
    queryClient.invalidateQueries({ queryKey: ['reportDashboardExecute'] })
  }

  const saveMutation = useMutation({
    mutationFn: async ({ id, data }: { id: number | 'new'; data: DashboardForm }) => {
      const payload = {
        name: data.name,
        description: data.description,
        cards: data.cards.map((c) => ({
          ...c,
          report_id: Number(c.report_id),
          field: c.metric === 'count' ? null : c.field,
        })),
      }
      if (id === 'new') {
        return await axios.post(`${API_URL}/reports/dashboards`, payload, { headers: authHeaders() })
      }
      return await axios.put(`${API_URL}/reports/dashboards/${id}`, payload, { headers: authHeaders() })
    },
    onSuccess: (res, variables) => {
      setFormError('')
      invalidate()
      if (variables.id === 'new' && res.data?.id) {
        setSelectedId(res.data.id)
      }
      setEditingId(null)
    },
    onError: (err) => {
      setFormError(errorMessage(err, t('dashboards.saveFailed')))
    },
  })

  const deleteMutation = useMutation({
    mutationFn: async (id: number) => {
      return await axios.delete(`${API_URL}/reports/dashboards/${id}`, { headers: authHeaders() })
    },
    onSuccess: () => {
      setEditingId(null)
      setSelectedId(null)
      invalidate()
    },
  })

  const startNew = () => {
    setForm(emptyForm())
    setFormError('')
    setEditingId('new')
  }

  const startEdit = (dashboard: Dashboard) => {
    setForm({
      name: dashboard.name,
      description: dashboard.description || '',
      cards: (dashboard.cards || []).map((c) => ({ ...c })),
    })
    setFormError('')
    setEditingId(dashboard.id)
  }

  const updateCard = (index: number, patch: Partial<DashboardCard>) => {
    setForm((current) => ({
      ...current,
      cards: current.cards.map((card, i) => {
        if (i !== index) return card
        const next = { ...card, ...patch }
        if (next.metric === 'count') next.field = null
        return next
      }),
    }))
  }

  const addCard = () => {
    const firstReport = reports[0]
    setForm((current) => ({
      ...current,
      cards: [
        ...current.cards,
        {
          report_id: firstReport?.id || 0,
          title: '',
          metric: 'count',
          field: null,
          format: 'number',
        },
      ],
    }))
  }

  const removeCard = (index: number) => {
    setForm((current) => ({
      ...current,
      cards: current.cards.filter((_, i) => i !== index),
    }))
  }

  const formatValue = (value: any, format: string): string => {
    if (value === null || value === undefined || value === '') return t('dashboards.noValue')
    if (format === 'text') return String(value)
    const num = Number(value)
    if (!Number.isFinite(num)) return String(value)
    if (format === 'decimal') {
      return new Intl.NumberFormat(locale, {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }).format(num)
    }
    const text = new Intl.NumberFormat(locale, { maximumFractionDigits: 2 }).format(num)
    return format === 'percent' ? `${text} %` : text
  }

  const metricLabel = (metric: string): string => {
    const key = `dashboards.metric.${metric}`
    const translated = t(key)
    return translated === key ? metric : translated
  }

  return (
    <div style={{ padding: '1.5rem' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1.5rem' }}>
        <h2 style={{ margin: 0 }}>{t('dashboards.title')}</h2>
        {editingId === null && (
          <button className="btn btn-primary" onClick={startNew}>
            {t('dashboards.newDashboard')}
          </button>
        )}
      </div>

      {editingId === null && dashboardsError && (
        <div className="report-error" role="alert">{t('dashboards.loadFailed')}</div>
      )}

      {editingId === null && dashboards.length === 0 && !dashboardsError && (
        <div className="card" style={{ padding: '1.5rem' }}>
          <p style={{ margin: 0, color: '#666' }}>{t('dashboards.empty')}</p>
        </div>
      )}

      {/* Dashboard picker + view */}
      {editingId === null && dashboards.length > 0 && (
        <>
          <div className="form-group" style={{ maxWidth: '420px' }}>
            <label className="form-label">{t('dashboards.selectDashboard')}</label>
            <select
              className="form-input"
              value={selectedId ?? ''}
              onChange={(e) => setSelectedId(Number(e.target.value))}
            >
              {dashboards.map((d) => (
                <option key={d.id} value={d.id}>{d.name}</option>
              ))}
            </select>
          </div>

          {selected && (
            <>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', marginBottom: '1rem', flexWrap: 'wrap' }}>
                <div>
                  <h3 style={{ margin: 0 }}>{selected.name}</h3>
                  {selected.description && (
                    <div style={{ fontSize: '0.9rem', color: '#666' }}>{selected.description}</div>
                  )}
                </div>
                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  <button
                    className="btn btn-sm btn-primary"
                    onClick={() => executeQuery.refetch()}
                    disabled={executeQuery.isFetching}
                  >
                    {executeQuery.isFetching ? t('dashboards.refreshing') : t('dashboards.refresh')}
                  </button>
                  <button className="btn btn-sm btn-secondary" onClick={() => startEdit(selected)}>
                    {t('dashboards.edit')}
                  </button>
                  <button
                    className="btn btn-sm btn-danger"
                    onClick={() => {
                      if (confirm(t('dashboards.deleteConfirm', { name: selected.name }))) {
                        deleteMutation.mutate(selected.id)
                      }
                    }}
                  >
                    {t('dashboards.delete')}
                  </button>
                </div>
              </div>

              {executeQuery.isError && (
                <div className="report-error" role="alert">{t('dashboards.loadFailed')}</div>
              )}

              {selected.cards.length === 0 && (
                <div className="card" style={{ padding: '1.5rem' }}>
                  <p style={{ margin: 0, color: '#666' }}>{t('dashboards.noCards')}</p>
                </div>
              )}

              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(230px, 1fr))', gap: '1rem' }}>
                {(executeQuery.data?.cards || selected.cards.map((c) => ({
                  card_id: c.id || null,
                  title: c.title,
                  report_id: c.report_id,
                  report_name: reportById.get(c.report_id)?.name || null,
                  metric: c.metric,
                  field: c.field,
                  format: c.format,
                  value: undefined,
                  row_count: 0,
                  error: null,
                }))).map((card, index) => (
                  <div key={card.card_id || index} className="card" style={{ padding: '1rem' }}>
                    <div style={{ fontSize: '0.9rem', color: '#555', marginBottom: '0.5rem' }}>
                      {card.title || card.report_name || t('dashboards.report')}
                    </div>
                    {card.error ? (
                      <div role="alert" style={{ color: '#b00020', fontSize: '0.9rem' }}>
                        {t('dashboards.cardError')}: {card.error}
                      </div>
                    ) : (
                      <div style={{ fontSize: '2rem', fontWeight: 600, marginBottom: '0.35rem' }}>
                        {card.value === undefined
                          ? (executeQuery.isFetching ? '…' : formatValue(null, card.format))
                          : formatValue(card.value, card.format)}
                      </div>
                    )}
                    <div style={{ fontSize: '0.8rem', color: '#777' }}>
                      {card.report_name || t('dashboards.report')} · {metricLabel(card.metric)}
                      {card.metric !== 'count' && card.field ? ` (${card.field})` : ''}
                      {card.metric === 'count' ? ` · ${t('dashboards.rows', { count: card.value ?? 0 })}` : ''}
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
        </>
      )}

      {/* Dashboard editor */}
      {editingId !== null && (
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">
              {editingId === 'new'
                ? t('dashboards.newTitle')
                : t('dashboards.editTitle', { name: selected?.name || '' })}
            </h3>
          </div>
          <div style={{ padding: '1rem' }}>
            {formError && <div className="report-error" role="alert">{formError}</div>}

            <div className="form-group">
              <label className="form-label">{t('dashboards.name')}</label>
              <input
                type="text"
                className="form-input"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder={t('dashboards.namePlaceholder')}
              />
            </div>

            <div className="form-group">
              <label className="form-label">{t('dashboards.description')}</label>
              <textarea
                className="form-textarea"
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                rows={2}
                placeholder={t('dashboards.descriptionPlaceholder')}
              />
            </div>

            <h4 style={{ marginTop: '1rem' }}>{t('dashboards.cards')}</h4>
            {form.cards.length === 0 && (
              <p style={{ color: '#666', fontSize: '0.9rem' }}>{t('dashboards.noCards')}</p>
            )}

            {form.cards.map((card, index) => {
              const report = reportById.get(Number(card.report_id))
              const datalistId = `dash-card-fields-${index}`
              return (
                <div key={index} className="card" style={{ padding: '1rem', marginBottom: '0.75rem' }}>
                  <div className="grid grid-2">
                    <div className="form-group">
                      <label className="form-label">{t('dashboards.cardReport')}</label>
                      <select
                        className="form-input"
                        value={card.report_id}
                        onChange={(e) => updateCard(index, { report_id: Number(e.target.value) })}
                      >
                        {reports.map((r) => (
                          <option key={r.id} value={r.id}>{r.name}</option>
                        ))}
                      </select>
                    </div>
                    <div className="form-group">
                      <label className="form-label">{t('dashboards.cardTitle')}</label>
                      <input
                        type="text"
                        className="form-input"
                        value={card.title}
                        onChange={(e) => updateCard(index, { title: e.target.value })}
                        placeholder={t('dashboards.cardTitlePlaceholder')}
                      />
                    </div>
                  </div>
                  <div className="grid grid-2">
                    <div className="form-group">
                      <label className="form-label">{t('dashboards.metricLabel')}</label>
                      <select
                        className="form-input"
                        value={card.metric}
                        onChange={(e) => updateCard(index, { metric: e.target.value })}
                      >
                        {METRICS.map((metric) => (
                          <option key={metric} value={metric}>{metricLabel(metric)}</option>
                        ))}
                      </select>
                    </div>
                    {card.metric !== 'count' && (
                      <div className="form-group">
                        <label className="form-label">{t('dashboards.field')}</label>
                        <input
                          type="text"
                          className="form-input"
                          list={datalistId}
                          value={card.field || ''}
                          onChange={(e) => updateCard(index, { field: e.target.value })}
                          placeholder={t('dashboards.fieldPlaceholder')}
                        />
                        <datalist id={datalistId}>
                          {(report?.columns || []).map((col) =>
                            col.field ? <option key={col.field} value={col.field} /> : null
                          )}
                        </datalist>
                      </div>
                    )}
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', gap: '1rem' }}>
                    <div className="form-group" style={{ marginBottom: 0, minWidth: '180px' }}>
                      <label className="form-label">{t('dashboards.format')}</label>
                      <select
                        className="form-input"
                        value={card.format}
                        onChange={(e) => updateCard(index, { format: e.target.value })}
                      >
                        {FORMATS.map((format) => (
                          <option key={format} value={format}>
                            {t(`dashboards.format.${format}`)}
                          </option>
                        ))}
                      </select>
                    </div>
                    <button
                      type="button"
                      className="btn btn-sm btn-danger"
                      onClick={() => removeCard(index)}
                    >
                      {t('dashboards.removeCard')}
                    </button>
                  </div>
                </div>
              )
            })}

            <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem', flexWrap: 'wrap' }}>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={addCard}
                disabled={reports.length === 0}
              >
                {t('dashboards.addCard')}
              </button>
              <button
                type="button"
                className="btn btn-success"
                onClick={() => saveMutation.mutate({ id: editingId, data: form })}
                disabled={saveMutation.isPending || !form.name.trim()}
              >
                {saveMutation.isPending ? t('dashboards.saving') : t('dashboards.save')}
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  setEditingId(null)
                  setFormError('')
                }}
              >
                {t('dashboards.cancel')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
