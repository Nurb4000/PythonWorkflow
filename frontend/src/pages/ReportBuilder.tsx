/**
 * Visual Report Builder — Drag-and-drop report definition tool.
 *
 * F1 adds a "Run & visualize" panel: the existing /reports/{id}/execute
 * endpoint supplies rows, and dependency-free SVG charts render them without
 * changing the report schema or the definition editor.
 */
import React, { useMemo, useState } from 'react'
import { confirmDialog } from '../components/AppDialogs'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import api, { aiApi, isAxiosError } from '../services/api'
import { ReportCharts, ReportChartType } from '../components/ReportCharts'
import { useTranslation } from '../i18n'


interface ReportDefinition {
  id: number
  name: string
  description: string
  view_name?: string
  columns: any[]
  filters: any[]
  sort_by: string
  sort_order: string
  limit: number
  schedule_cron?: string
  export_format: string
  is_active: boolean
}

interface ReportResult {
  report_id: number
  name: string
  columns: string[]
  rows: Array<Record<string, any>>
  total_rows: number
}

const COUNT_MODE = '__count__'

const errorMessage = (error: unknown, fallback: string): string => {
  if (isAxiosError(error)) {
    const detail = (error.response?.data as { detail?: string } | undefined)?.detail
    return detail || error.message
  }
  return fallback
}

export const ReportBuilder: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [editingReport, setEditingReport] = useState<ReportDefinition | null>(null)
  const [showEditor, setShowEditor] = useState(false)
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  const [aiError, setAiError] = useState('')
  const [aiNotice, setAiNotice] = useState('')
  const [result, setResult] = useState<ReportResult | null>(null)
  const [chartType, setChartType] = useState<ReportChartType>('bar')
  const [labelField, setLabelField] = useState('')
  const [valueField, setValueField] = useState('')
  const [formData, setFormData] = useState({
    name: '',
    description: '',
    view_name: '',
    columns: [] as any[],
    filters: [] as any[],
    sort_by: '',
    sort_order: 'asc',
    limit: 100,
    schedule_cron: '',
    export_format: 'csv',
    is_active: true
  })

  const { data: reports } = useQuery({
    queryKey: ['reports'],
    queryFn: async () => {
      const res = await api.get(`/reports`)
      return res.data.items as ReportDefinition[]
    }
  })

  const createMutation = useMutation({
    mutationFn: async (data: typeof formData) => {
      return await api.post(`/reports/`, data)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reports'] })
      resetForm()
    }
  })

  const updateMutation = useMutation({
    mutationFn: async ({ id, data }: { id: number; data: typeof formData }) => {
      return await api.put(`/reports/${id}`, data)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reports'] })
      resetForm()
    }
  })

  const deleteMutation = useMutation({
    mutationFn: async (id: number) => {
      return await api.delete(`/reports/${id}`)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['reports'] })
      setResult((current) => current?.report_id === undefined ? current : null)
    }
  })

  const executeMutation = useMutation({
    mutationFn: async (id: number) => {
      const res = await api.post(`/reports/${id}/execute`)
      return res.data as ReportResult
    },
    onSuccess: (data) => {
      setResult(data)
      setLabelField('')
      setValueField('')
    }
  })

  const resultColumns = useMemo(
    () => result?.columns?.length
      ? result.columns
      : Object.keys(result?.rows?.[0] || {}),
    [result]
  )

  const numericColumns = useMemo(
    () => resultColumns.filter((column) =>
      (result?.rows || []).some((row) => typeof row[column] === 'number')
    ),
    [result, resultColumns]
  )

  // Aggregate before charting: repeated category labels (or a count-only
  // result) become one bar/slice/point per label.
  const chartData = useMemo(() => {
    if (!result || !resultColumns.length) return { labels: [] as string[], values: [] as number[] }
    const label = labelField || resultColumns[0]
    const countMode = valueField === COUNT_MODE || (!valueField && !numericColumns.length)
    const value = countMode ? '' : (valueField || numericColumns[0])
    const grouped = new Map<string, number>()
    for (const row of result.rows) {
      const key = String(row[label] ?? t('reports.blank'))
      const measure = countMode ? 1 : Number(row[value])
      if (!countMode && !Number.isFinite(measure)) continue
      grouped.set(key, (grouped.get(key) || 0) + measure)
    }
    return {
      labels: Array.from(grouped.keys()),
      values: Array.from(grouped.values()),
    }
  }, [result, resultColumns, labelField, valueField, numericColumns, t])

  const resetForm = () => {
    setEditingReport(null)
    setShowEditor(false)
    setAiPrompt('')
    setAiError('')
    setAiNotice('')
    setFormData({
      name: '',
      description: '',
      view_name: '',
      columns: [],
      filters: [],
      sort_by: '',
      sort_order: 'asc',
      limit: 100,
      schedule_cron: '',
      export_format: 'csv',
      is_active: true
    })
  }

  const openNewReport = () => {
    resetForm()
    setShowEditor(true)
  }

  const handleAiReport = async () => {
    if (!aiPrompt.trim()) return
    setAiLoading(true)
    setAiError('')
    setAiNotice('')
    try {
      const res = await aiApi.assistReport({ action: 'generate', description: aiPrompt.trim() })
      const payload = (res.data?.result || {}) as Record<string, any>
      const generated = (payload.result || payload) as Record<string, any>
      const sortEntry = Array.isArray(generated.sort) ? generated.sort[0] : null
      setFormData((prev) => ({
        ...prev,
        name: typeof generated.name === 'string' && generated.name ? generated.name : prev.name,
        description: typeof generated.description === 'string' && generated.description ? generated.description : prev.description,
        view_name: typeof generated.view_name === 'string' && generated.view_name
          ? generated.view_name
          : (typeof generated.table === 'string' ? generated.table : prev.view_name),
        columns: Array.isArray(generated.columns)
          ? generated.columns.map((column: any) => typeof column === 'string' ? { field: column, label: column } : column)
          : prev.columns,
        filters: Array.isArray(generated.filters) ? generated.filters : prev.filters,
        sort_by: typeof generated.sort_by === 'string' && generated.sort_by
          ? generated.sort_by
          : (sortEntry && typeof sortEntry.column === 'string' ? sortEntry.column : prev.sort_by),
        sort_order: sortEntry && sortEntry.direction === 'desc' ? 'desc' : (sortEntry && sortEntry.direction ? 'asc' : prev.sort_order),
        limit: typeof generated.limit === 'number' && generated.limit > 0 ? Math.min(generated.limit, 10000) : prev.limit,
        schedule_cron: typeof generated.schedule_cron === 'string' ? generated.schedule_cron : prev.schedule_cron,
      }))
      setAiNotice(t('reports.aiApplied'))
    } catch (error: any) {
      setAiError(error.response?.data?.detail || error.message || t('reports.aiFailed'))
    } finally {
      setAiLoading(false)
    }
  }

  const handleEdit = (report: ReportDefinition) => {
    setEditingReport(report)
    setShowEditor(true)
    setAiError('')
    setAiNotice('')
    setFormData({
      name: report.name,
      description: report.description,
      view_name: report.view_name || '',
      columns: report.columns || [],
      filters: report.filters || [],
      sort_by: report.sort_by || '',
      sort_order: report.sort_order || 'asc',
      limit: report.limit || 100,
      schedule_cron: report.schedule_cron || '',
      export_format: report.export_format || 'csv',
      is_active: report.is_active
    })
  }

  const handleSave = () => {
    if (editingReport) {
      updateMutation.mutate({ id: editingReport.id, data: formData })
    } else {
      createMutation.mutate(formData)
    }
  }

  return (
    <div style={{ padding: '1.5rem' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1.5rem' }}>
        <h2 style={{ margin: 0 }}>{t('reports.title')}</h2>
        <button className="btn btn-primary" onClick={showEditor ? resetForm : openNewReport}>
          {showEditor ? t('reports.cancel') : t('reports.newReport')}
        </button>
      </div>

      {/* Report List */}
      {!showEditor && (
        <div style={{ marginBottom: '2rem' }}>
          <h3 style={{ marginBottom: '1rem' }}>{t('reports.existingReports')}</h3>
          {reports?.map(report => (
            <div key={report.id} className="card report-list-row" style={{ marginBottom: '0.5rem', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div>
                <strong>{report.name}</strong>
                <div style={{ fontSize: '0.85rem', color: '#666' }}>{report.description}</div>
              </div>
              <div className="report-row-actions" style={{ display: 'flex', gap: '0.5rem' }}>
                <button
                  className="btn btn-sm btn-primary"
                  onClick={() => executeMutation.mutate(report.id)}
                  disabled={executeMutation.isPending}
                >
                  {executeMutation.isPending ? t('reports.running') : t('reports.run')}
                </button>
                <button className="btn btn-sm btn-secondary" onClick={() => handleEdit(report)}>{t('reports.edit')}</button>
                <button className="btn btn-sm btn-danger" onClick={async () => {
                  if (await confirmDialog(t('reports.deleteConfirm', { name: report.name }))) {
                    deleteMutation.mutate(report.id)
                  }
                }}>{t('reports.delete')}</button>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* F1: execution results + charts */}
      {!showEditor && executeMutation.isError && (
        <div className="report-error" role="alert">
          {errorMessage(executeMutation.error, t('reports.executionFailed'))}
        </div>
      )}
      {!showEditor && result && (
        <div className="card report-results" style={{ marginBottom: '2rem' }}>
          <div className="card-header">
            <h3 className="card-title">{t('reports.resultsTitle', { name: result.name })}</h3>
            <span className="stat-label">{t('reports.rows', { count: result.total_rows })}</span>
          </div>
          <div style={{ padding: '1rem' }}>
            <div className="report-chart-controls">
              <label>
                {t('reports.chart')}
                <select
                  className="form-input"
                  value={chartType}
                  onChange={(e) => setChartType(e.target.value as ReportChartType)}
                >
                  <option value="bar">{t('reports.chartBar')}</option>
                  <option value="line">{t('reports.chartLine')}</option>
                  <option value="donut">{t('reports.chartDonut')}</option>
                </select>
              </label>
              <label>
                {t('reports.label')}
                <select
                  className="form-input"
                  value={labelField || resultColumns[0] || ''}
                  onChange={(e) => setLabelField(e.target.value)}
                >
                  {resultColumns.map((column) => (
                    <option key={column} value={column}>{column}</option>
                  ))}
                </select>
              </label>
              <label>
                {t('reports.value')}
                <select
                  className="form-input"
                  value={valueField}
                  onChange={(e) => setValueField(e.target.value)}
                >
                  <option value="">{t('reports.auto')}</option>
                  {numericColumns.map((column) => (
                    <option key={column} value={column}>{column}</option>
                  ))}
                  <option value={COUNT_MODE}>{t('reports.countRows')}</option>
                </select>
              </label>
            </div>

            <ReportCharts
              type={chartType}
              labels={chartData.labels}
              values={chartData.values}
              title={`${result.name}: ${labelField || resultColumns[0] || t('reports.chartTitleFallback')}`}
            />

            <details className="report-raw-rows">
              <summary>{t('reports.viewRawRows')}</summary>
              <div className="table-responsive">
                <table className="table">
                  <thead>
                    <tr>{resultColumns.map((column) => <th key={column}>{column}</th>)}</tr>
                  </thead>
                  <tbody>
                    {result.rows.slice(0, 50).map((row, index) => (
                      <tr key={index}>
                        {resultColumns.map((column) => (
                          <td key={column}>{String(row[column] ?? '')}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          </div>
        </div>
      )}

      {/* Report Editor */}
      {showEditor && (
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">{editingReport ? t('reports.editTitle', { name: editingReport.name }) : t('reports.newReportTitle')}</h3>
          </div>
          <div style={{ padding: '1rem' }}>
            <div style={{ marginBottom: '1rem', padding: '0.75rem', background: '#fef9e7', borderRadius: '6px', border: '1px solid #f9e79f' }}>
              <label className="form-label">{t('reports.aiAssistLabel')}</label>
              <div style={{ display: 'flex', gap: '0.5rem' }}>
                <input
                  type="text"
                  className="form-input"
                  data-testid="report-ai-prompt"
                  value={aiPrompt}
                  onChange={(e) => setAiPrompt(e.target.value)}
                  placeholder={t('reports.aiAssistPlaceholder')}
                  style={{ flex: 1 }}
                />
                <button
                  type="button"
                  className="btn btn-warning"
                  data-testid="report-ai-assist"
                  onClick={handleAiReport}
                  disabled={aiLoading || !aiPrompt.trim()}
                >
                  {aiLoading ? t('reports.aiGenerating') : t('reports.aiAssistButton')}
                </button>
              </div>
              {aiError && <div role="alert" style={{ color: '#c0392b', marginTop: '0.5rem' }}>{aiError}</div>}
              {aiNotice && <div role="status" style={{ color: '#1e8449', marginTop: '0.5rem' }}>{aiNotice}</div>}
            </div>
            <div className="form-group">
              <label className="form-label">{t('reports.reportName')}</label>
              <input
                type="text"
                className="form-input"
                value={formData.name}
                onChange={(e) => setFormData({...formData, name: e.target.value})}
                placeholder={t('reports.reportNamePlaceholder')}
              />
            </div>

            <div className="form-group">
              <label className="form-label">{t('reports.description')}</label>
              <textarea
                className="form-textarea"
                value={formData.description}
                onChange={(e) => setFormData({...formData, description: e.target.value})}
                rows={3}
                placeholder={t('reports.descriptionPlaceholder')}
              />
            </div>

            <div className="form-group">
              <label className="form-label">{t('reports.sourceView')}</label>
              <input
                type="text"
                className="form-input"
                value={formData.view_name}
                onChange={(e) => setFormData({...formData, view_name: e.target.value})}
                placeholder={t('reports.sourceViewPlaceholder')}
              />
              <small style={{ color: '#666' }}>{t('reports.sourceViewHint')}</small>
            </div>

            <div className="form-group">
              <label className="form-label">{t('reports.columnsLabel')}</label>
              <textarea
                className="form-textarea"
                value={JSON.stringify(formData.columns, null, 2)}
                onChange={(e) => {
                  try {
                    setFormData({...formData, columns: JSON.parse(e.target.value)})
                  } catch (err) {
                    // Ignore invalid JSON
                  }
                }}
                rows={6}
                placeholder='[{"field": "name", "label": "Server Name"}]'
              />
            </div>

            <div className="form-group">
              <label className="form-label">{t('reports.filtersLabel')}</label>
              <textarea
                className="form-textarea"
                value={JSON.stringify(formData.filters, null, 2)}
                onChange={(e) => {
                  try {
                    setFormData({...formData, filters: JSON.parse(e.target.value)})
                  } catch (err) {
                    // Ignore invalid JSON
                  }
                }}
                rows={4}
                placeholder='[{"column": "status", "operator": "=", "value": "active"}]'
              />
            </div>

            <div className="grid grid-2">
              <div className="form-group">
                <label className="form-label">{t('reports.sortBy')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={formData.sort_by}
                  onChange={(e) => setFormData({...formData, sort_by: e.target.value})}
                  placeholder={t('reports.sortByPlaceholder')}
                />
              </div>
              <div className="form-group">
                <label className="form-label">{t('reports.sortOrder')}</label>
                <select
                  className="form-input"
                  value={formData.sort_order}
                  onChange={(e) => setFormData({...formData, sort_order: e.target.value})}
                >
                  <option value="asc">{t('reports.ascending')}</option>
                  <option value="desc">{t('reports.descending')}</option>
                </select>
              </div>
            </div>

            <div className="grid grid-2">
              <div className="form-group">
                <label className="form-label">{t('reports.limit')}</label>
                <input
                  type="number"
                  className="form-input"
                  value={formData.limit}
                  onChange={(e) => setFormData({...formData, limit: parseInt(e.target.value) || 100})}
                  min={1}
                  max={10000}
                />
              </div>
              <div className="form-group">
                <label className="form-label">{t('reports.exportFormat')}</label>
                <select
                  className="form-input"
                  value={formData.export_format}
                  onChange={(e) => setFormData({...formData, export_format: e.target.value})}
                >
                  <option value="csv">CSV</option>
                  <option value="json">JSON</option>
                  <option value="excel">Excel</option>
                </select>
              </div>
            </div>

            <div className="form-group">
              <label className="form-label">{t('reports.scheduleCron')}</label>
              <input
                type="text"
                className="form-input"
                value={formData.schedule_cron}
                onChange={(e) => setFormData({...formData, schedule_cron: e.target.value})}
                placeholder={t('reports.scheduleCronPlaceholder')}
              />
            </div>

            <div className="form-group">
              <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                <input
                  type="checkbox"
                  checked={formData.is_active}
                  onChange={(e) => setFormData({...formData, is_active: e.target.checked})}
                />
                {t('reports.active')}
              </label>
            </div>

            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button className="btn btn-success" onClick={handleSave} disabled={createMutation.isPending || updateMutation.isPending}>
                {createMutation.isPending || updateMutation.isPending ? t('reports.saving') : t('reports.saveReport')}
              </button>
              <button className="btn btn-secondary" onClick={resetForm}>{t('reports.cancel')}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
