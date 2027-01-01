import React, { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { auditApi } from '../services/api'
import { useTranslation } from '../i18n'

interface AuditEntry {
  id: number
  entity_type: string
  entity_id: number | null
  action: string
  user_id: number | null
  user_name: string | null
  details: string | null
  ip_address: string | null
  user_agent: string | null
  timestamp: string | null
}

interface AuditResponse {
  items: AuditEntry[]
  total: number
  page: number
  page_size: number
  pages: number
}

const EMPTY_FILTERS = {
  search: '',
  entity_type: '',
  entity_id: '',
  user_id: '',
  start_date: '',
  end_date: '',
}

type Filters = typeof EMPTY_FILTERS

const cleanParams = (filters: Filters) => {
  const params: Record<string, string> = {}
  for (const [key, value] of Object.entries(filters)) {
    if (value.trim() !== '') params[key] = value.trim()
  }
  return params
}

export const AuditTrailPage: React.FC = () => {
  const { t } = useTranslation()
  const [form, setForm] = useState<Filters>(EMPTY_FILTERS)
  const [applied, setApplied] = useState<Filters>(EMPTY_FILTERS)
  const [exporting, setExporting] = useState(false)
  const [exportError, setExportError] = useState('')

  const { data, isLoading, isError } = useQuery({
    queryKey: ['audit-trail', applied],
    queryFn: async () => {
      const res = await auditApi.list({ ...cleanParams(applied), page: 1, page_size: 200 })
      return res.data as AuditResponse
    },
  })

  const update = (key: keyof Filters, value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }))

  const handleApply = (e: React.FormEvent) => {
    e.preventDefault()
    setApplied({ ...form })
  }

  const handleReset = () => {
    setForm(EMPTY_FILTERS)
    setApplied(EMPTY_FILTERS)
  }

  const handleExport = async () => {
    setExporting(true)
    setExportError('')
    try {
      const res = await auditApi.exportCsv(cleanParams(applied))
      const url = window.URL.createObjectURL(new Blob([res.data]))
      const a = document.createElement('a')
      a.href = url
      const disposition = res.headers?.['content-disposition'] || ''
      const match = /filename="?([^";]+)"?/.exec(disposition)
      a.download = match ? match[1] : 'audit_export.csv'
      document.body.appendChild(a)
      a.click()
      a.remove()
      window.URL.revokeObjectURL(url)
    } catch {
      setExportError(t('auditTrail.exportFailed'))
    } finally {
      setExporting(false)
    }
  }

  return (
    <div style={{ padding: '1.5rem' }}>
      <h2 style={{ marginBottom: '0.5rem' }}>{t('auditTrail.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: 0 }}>{t('auditTrail.intro')}</p>

      <form onSubmit={handleApply} className="card" style={{ marginBottom: '1rem' }}>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: '0.75rem' }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
            <span>{t('auditTrail.searchLabel')}</span>
            <input
              type="text"
              className="input"
              aria-label={t('auditTrail.searchLabel')}
              placeholder={t('auditTrail.searchPlaceholder')}
              value={form.search}
              onChange={(e) => update('search', e.target.value)}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
            <span>{t('auditTrail.entityType')}</span>
            <input
              type="text"
              className="input"
              aria-label={t('auditTrail.entityType')}
              placeholder={t('auditTrail.entityTypePlaceholder')}
              value={form.entity_type}
              onChange={(e) => update('entity_type', e.target.value)}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
            <span>{t('auditTrail.entityId')}</span>
            <input
              type="number"
              className="input"
              aria-label={t('auditTrail.entityId')}
              value={form.entity_id}
              onChange={(e) => update('entity_id', e.target.value)}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
            <span>{t('auditTrail.userId')}</span>
            <input
              type="number"
              className="input"
              aria-label={t('auditTrail.userId')}
              value={form.user_id}
              onChange={(e) => update('user_id', e.target.value)}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
            <span>{t('auditTrail.startDate')}</span>
            <input
              type="date"
              className="input"
              aria-label={t('auditTrail.startDate')}
              value={form.start_date}
              onChange={(e) => update('start_date', e.target.value)}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
            <span>{t('auditTrail.endDate')}</span>
            <input
              type="date"
              className="input"
              aria-label={t('auditTrail.endDate')}
              value={form.end_date}
              onChange={(e) => update('end_date', e.target.value)}
            />
          </label>
        </div>
        <div style={{ marginTop: '0.75rem', display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
          <button type="submit" className="btn btn-primary">{t('auditTrail.apply')}</button>
          <button type="button" className="btn btn-secondary" onClick={handleReset}>{t('auditTrail.reset')}</button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => { void handleExport() }}
            disabled={exporting}
          >
            {exporting ? t('auditTrail.exporting') : t('auditTrail.exportCsv')}
          </button>
        </div>
        {exportError && <p style={{ color: '#e74c3c', marginBottom: 0 }}>{exportError}</p>}
      </form>

      <div className="card">
        {isLoading ? (
          <p>{t('auditTrail.loading')}</p>
        ) : isError ? (
          <p style={{ color: '#e74c3c' }}>{t('auditTrail.loadFailed')}</p>
        ) : !data || data.items.length === 0 ? (
          <p style={{ color: '#7f8c8d' }}>{t('auditTrail.empty')}</p>
        ) : (
          <>
            <p style={{ color: '#7f8c8d', marginTop: 0 }}>
              {t('auditTrail.showing', { returned: data.items.length, total: data.total })}
            </p>
            <div style={{ overflowX: 'auto' }}>
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('auditTrail.colTime')}</th>
                    <th>{t('auditTrail.colUser')}</th>
                    <th>{t('auditTrail.colAction')}</th>
                    <th>{t('auditTrail.colEntity')}</th>
                    <th>{t('auditTrail.colDetails')}</th>
                    <th>{t('auditTrail.colIp')}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((entry) => (
                    <tr key={entry.id}>
                      <td style={{ whiteSpace: 'nowrap' }}>
                        {entry.timestamp ? new Date(entry.timestamp).toLocaleString() : '-'}
                      </td>
                      <td>{entry.user_name || entry.user_id || '-'}</td>
                      <td>{entry.action}</td>
                      <td>{entry.entity_type}{entry.entity_id != null ? ` #${entry.entity_id}` : ''}</td>
                      <td style={{ maxWidth: '360px', wordBreak: 'break-word' }}>{entry.details || '-'}</td>
                      <td>{entry.ip_address || '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>
    </div>
  )
}
