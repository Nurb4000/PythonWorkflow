import React, { useState } from 'react'
import { confirmDialog } from '../components/AppDialogs'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { sqlViewApi, aiApi, dataQueryApi } from '../services/api'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface SQLView {
  id: number
  name: string
  description: string
  definition_sql: string
  is_active: boolean
  created_by: number
  created_at: string
  updated_at: string
}

export const SQLViewManager: React.FC = () => {
  const queryClient = useQueryClient()
  const { t } = useTranslation()
  const [showForm, setShowForm] = useState(false)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [formData, setFormData] = useState({ name: '', description: '', definition_sql: '' })
  const [error, setError] = useState('')
  const [successMessage, setSuccessMessage] = useState('')
  const [previewSql, setPreviewSql] = useState('')

  // AI assist state
  const [aiMode, setAiMode] = useState<'generate' | 'explain' | 'fix' | null>(null)
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  const [aiResponse, setAiResponse] = useState<string | null>(null)
  const [aiError, setAiError] = useState('')

  // Fetch available tables for AI context
  const { data: tables } = useQuery({
    queryKey: ['data-query-tables'],
    queryFn: async () => {
      const res = await dataQueryApi.listTables()
      return (res.data.tables || res.data) as Array<{ table: string; display_name: string; columns: Array<{ name: string; type: string }> }>
    },
  })

  const { data: views, isLoading } = useQuery({
    queryKey: ['sql-views'],
    queryFn: async () => {
      const res = await sqlViewApi.list()
      return listItems<SQLView>(res.data)
    }
  })

  const createMutation = useMutation({
    mutationFn: (data: typeof formData) => sqlViewApi.create(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['sql-views'] })
      resetForm()
      setSuccessMessage(t('sqlViews.created'))
      setError('')
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('sqlViews.createFailed'))
    }
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: Partial<typeof formData> }) => sqlViewApi.update(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['sql-views'] })
      resetForm()
      setSuccessMessage(t('sqlViews.updated'))
      setError('')
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('sqlViews.updateFailed'))
    }
  })

  const deleteMutation = useMutation({
    mutationFn: (id: number) => sqlViewApi.delete(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['sql-views'] })
      setSuccessMessage(t('sqlViews.deleted'))
      setError('')
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('sqlViews.deleteFailed'))
    }
  })

  const toggleActiveMutation = useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) => sqlViewApi.update(id, { is_active }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['sql-views'] })
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('sqlViews.toggleFailed'))
    }
  })

  const resetForm = () => {
    setShowForm(false)
    setEditingId(null)
    setFormData({ name: '', description: '', definition_sql: '' })
    setPreviewSql('')
  }

  const startEdit = (view: SQLView) => {
    setFormData({
      name: view.name,
      description: view.description,
      definition_sql: view.definition_sql
    })
    setEditingId(view.id)
    setShowForm(true)
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    setError('')

    if (!formData.name.trim()) {
      setError(t('sqlViews.nameRequired'))
      return
    }
    if (!formData.definition_sql.trim()) {
      setError(t('sqlViews.sqlRequired'))
      return
    }

    if (editingId) {
      updateMutation.mutate({ id: editingId, data: formData })
    } else {
      createMutation.mutate(formData)
    }
  }

  const handlePreview = () => {
    setPreviewSql(formData.definition_sql)
  }

  // AI assist handlers
  const handleAiAction = async () => {
    if (!aiMode) return
    setAiLoading(true)
    setAiError('')
    setAiResponse(null)

    try {
      let res: any
      if (aiMode === 'generate') {
        if (!aiPrompt.trim()) {
          setAiError(t('sqlViews.aiDescribeRequired'))
          return
        }
        res = await aiApi.assistQuery({
          action: 'generate',
          description: aiPrompt,
          available_columns: tables?.map(tbl => ({ table: tbl.table, columns: tbl.columns.map(c => c.name) })).flat().map(c => c),
        })
      } else if (aiMode === 'explain') {
        if (!formData.definition_sql.trim()) {
          setAiError(t('sqlViews.aiExplainRequired'))
          return
        }
        res = await aiApi.assistQuery({
          action: 'explain',
          sql: formData.definition_sql,
        })
      } else if (aiMode === 'fix') {
        if (!formData.definition_sql.trim()) {
          setAiError(t('sqlViews.aiFixRequired'))
          return
        }
        res = await aiApi.assistQuery({
          action: 'fix',
          sql: formData.definition_sql,
          error_message: aiPrompt || 'Please review and improve this SQL',
        })
      }

      const result = res?.data?.result
      if (result) {
        if (aiMode === 'generate' && result.sql) {
          // Wrap in CREATE VIEW if needed
          const sql = result.sql.trim().toUpperCase().startsWith('CREATE VIEW') ? result.sql : `CREATE VIEW ${formData.name || 'my_view'} AS\n${result.sql}`
          setFormData(prev => ({ ...prev, definition_sql: sql }))
          setAiResponse(result.explanation || t('sqlViews.aiGenerated'))
        } else if (aiMode === 'fix' && result.fixed_sql) {
          const fixed = result.fixed_sql.trim().toUpperCase().startsWith('CREATE VIEW') ? result.fixed_sql : `CREATE VIEW ${formData.name || 'my_view'} AS\n${result.fixed_sql}`
          setFormData(prev => ({ ...prev, definition_sql: fixed }))
          setAiResponse(result.explanation || t('sqlViews.aiFixed'))
        } else {
          setAiResponse(result.explanation || result.sql || JSON.stringify(result))
        }
      }
    } catch (err: any) {
      setAiError(err.response?.data?.detail || t('sqlViews.aiFailed'))
    } finally {
      setAiLoading(false)
    }
  }

  const resetAi = () => {
    setAiMode(null)
    setAiPrompt('')
    setAiResponse(null)
    setAiError('')
  }

  if (isLoading) return <div className="loading">{t('sqlViews.loading')}</div>

  return (
    <div>
      {error && <div className="error" style={{ marginBottom: '1rem' }}>{error}</div>}
      {successMessage && <div className="success" style={{ marginBottom: '1rem' }}>{successMessage}</div>}

      <div className="card-header">
        <h2>{t('sqlViews.title')}</h2>
        <button className="btn btn-primary" onClick={() => { resetForm(); setShowForm(true); }}>
          {t('sqlViews.newView')}
        </button>
      </div>

      <p style={{ color: '#666', marginBottom: '1.5rem' }}>
        {t('sqlViews.intro')}
      </p>

      {showForm && (
        <div className="card" style={{ marginBottom: '1.5rem', borderTop: '3px solid #3498db' }}>
          <h3 className="card-title">{editingId ? t('sqlViews.editView') : t('sqlViews.createNewView')}</h3>
          <form onSubmit={handleSubmit}>
            <div className="grid grid-2">
              <div className="form-group">
                <label className="form-label">{t('sqlViews.viewName')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={formData.name}
                  onChange={(e) => setFormData({ ...formData, name: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '_') })}
                  placeholder={t('sqlViews.namePlaceholder')}
                  required
                  style={{ fontFamily: 'monospace' }}
                />
                <small style={{ color: '#7f8c8d' }}>{t('sqlViews.nameHint')}</small>
              </div>

              <div className="form-group">
                <label className="form-label">{t('sqlViews.description')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={formData.description}
                  onChange={(e) => setFormData({ ...formData, description: e.target.value })}
                  placeholder={t('sqlViews.descriptionPlaceholder')}
                />
              </div>
            </div>

            <div className="form-group">
              <label className="form-label">{t('sqlViews.sqlDefinition')}</label>
              <textarea
                className="form-textarea"
                rows={8}
                value={formData.definition_sql}
                onChange={(e) => setFormData({ ...formData, definition_sql: e.target.value })}
                placeholder="CREATE VIEW active_users_summary AS SELECT u.name, COUNT(t.id) as task_count FROM users u LEFT JOIN tasks t ON u.id = t.assigned_to_user_id WHERE u.is_active = true GROUP BY u.name"
                required
                style={{ fontFamily: 'monospace', fontSize: '0.85rem' }}
              />
              <small style={{ color: '#7f8c8d' }}>
                {t('sqlViews.sqlHint')}
              </small>
            </div>

            {/* AI Assist Panel */}
            {!aiMode ? (
              <div style={{ marginTop: '1rem', display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                <button type="button" className="btn btn-sm btn-secondary" onClick={() => setAiMode('generate')}>
                  {t('sqlViews.aiGenerate')}
                </button>
                <button type="button" className="btn btn-sm btn-secondary" onClick={() => setAiMode('explain')} disabled={!formData.definition_sql.trim()}>
                  {t('sqlViews.aiExplain')}
                </button>
                <button type="button" className="btn btn-sm btn-secondary" onClick={() => setAiMode('fix')} disabled={!formData.definition_sql.trim()}>
                  {t('sqlViews.aiFix')}
                </button>
              </div>
            ) : (
              <div style={{ marginTop: '1rem', padding: '1rem', background: 'var(--surface-alt)', borderRadius: '6px', border: '1px solid #dee2e6' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
                  <strong>{aiMode === 'generate' ? t('sqlViews.generateHeading') : aiMode === 'explain' ? t('sqlViews.explainHeading') : t('sqlViews.fixHeading')}</strong>
                  <button type="button" className="btn btn-sm btn-secondary" onClick={resetAi}>{t('sqlViews.close')}</button>
                </div>

                {aiMode === 'generate' && (
                  <div className="form-group" style={{ marginBottom: '0.5rem' }}>
                    <textarea
                      className="form-textarea"
                      rows={3}
                      value={aiPrompt}
                      onChange={(e) => setAiPrompt(e.target.value)}
                      placeholder={t('sqlViews.generatePlaceholder')}
                    />
                  </div>
                )}

                {aiMode === 'fix' && (
                  <div className="form-group" style={{ marginBottom: '0.5rem' }}>
                    <textarea
                      className="form-textarea"
                      rows={2}
                      value={aiPrompt}
                      onChange={(e) => setAiPrompt(e.target.value)}
                      placeholder={t('sqlViews.fixPlaceholder')}
                    />
                  </div>
                )}

                <button type="button" className="btn btn-sm btn-primary" onClick={handleAiAction} disabled={aiLoading}>
                  {aiLoading ? t('sqlViews.thinking') : (aiMode === 'generate' ? t('sqlViews.generate') : aiMode === 'explain' ? t('sqlViews.explain') : t('sqlViews.fix'))}
                </button>

                {aiError && <div className="error" style={{ marginTop: '0.5rem', fontSize: '0.85rem' }}>{aiError}</div>}
                {aiResponse && (
                  <div style={{ marginTop: '0.5rem', padding: '0.75rem', background: 'var(--surface)', borderRadius: '4px', border: '1px solid #d4edda', fontSize: '0.85rem' }}>
                    {aiResponse}
                  </div>
                )}
              </div>
            )}

            <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
              <button type="submit" className="btn btn-success" disabled={createMutation.isPending || updateMutation.isPending}>
                {createMutation.isPending || updateMutation.isPending ? t('sqlViews.saving') : (editingId ? t('sqlViews.updateView') : t('sqlViews.createView'))}
              </button>
              <button type="button" className="btn btn-secondary" onClick={handlePreview} disabled={!formData.definition_sql.trim()}>
                {t('sqlViews.previewSql')}
              </button>
              <button type="button" className="btn btn-secondary" onClick={resetForm}>{t('sqlViews.cancel')}</button>
            </div>
          </form>
        </div>
      )}

      {previewSql && (
        <div className="card" style={{ marginBottom: '1.5rem', background: 'var(--surface-alt)' }}>
          <h3 className="card-title">{t('sqlViews.sqlPreview')}</h3>
          <pre style={{ background: 'var(--surface)', padding: '1rem', borderRadius: '4px', overflow: 'auto', fontSize: '0.85rem', fontFamily: 'monospace', border: '1px solid #ddd' }}>
            {previewSql}
          </pre>
          <button className="btn btn-sm btn-secondary" style={{ marginTop: '0.5rem' }} onClick={() => setPreviewSql('')}>{t('sqlViews.closePreview')}</button>
        </div>
      )}

      <div className="card">
        <h3 className="card-title">{t('sqlViews.viewsCount', { count: views?.length || 0 })}</h3>
        {(views?.length || 0) === 0 ? (
          <p style={{ color: '#7f8c8d', padding: '1rem' }}>{t('sqlViews.empty')}</p>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>{t('sqlViews.colName')}</th>
                <th>{t('sqlViews.colDescription')}</th>
                <th>{t('sqlViews.colStatus')}</th>
                <th>{t('sqlViews.colCreated')}</th>
                <th>{t('sqlViews.colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {views?.map((view: SQLView) => (
                <tr key={view.id}>
                  <td><code style={{ background: '#f0f0f0', padding: '0.2rem 0.4rem', borderRadius: '3px' }}>{view.name}</code></td>
                  <td>{view.description || '-'}</td>
                  <td>
                    <span className={`badge ${view.is_active ? 'badge-success' : 'badge-danger'}`}>
                      {view.is_active ? t('sqlViews.active') : t('sqlViews.inactive')}
                    </span>
                  </td>
                  <td>{view.created_at ? new Date(view.created_at).toLocaleDateString() : '-'}</td>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    <button className="btn btn-sm btn-primary" style={{ marginRight: '0.3rem' }} onClick={() => startEdit(view)}>
                      {t('sqlViews.edit')}
                    </button>
                    <button
                      className={`btn btn-sm ${view.is_active ? 'btn-warning' : 'btn-success'}`}
                      style={{ marginRight: '0.3rem' }}
                      onClick={() => toggleActiveMutation.mutate({ id: view.id, is_active: !view.is_active })}
                    >
                      {view.is_active ? t('sqlViews.deactivate') : t('sqlViews.activate')}
                    </button>
                    <button
                      className="btn btn-sm btn-danger"
                      onClick={async () => {
                        if (await confirmDialog(t('sqlViews.deleteConfirm', { name: view.name }))) {
                          deleteMutation.mutate(view.id)
                        }
                      }}
                    >
                      {t('sqlViews.delete')}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  )
}
