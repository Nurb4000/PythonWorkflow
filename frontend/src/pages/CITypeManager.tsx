import React, { useState, useMemo } from 'react'
import { confirmDialog } from '../components/AppDialogs'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { cmdbApi, aiApi } from '../services/api'
import { useAuth } from '../components/Auth'
import { hasRole } from '../utils/roles'
import { useTranslation } from '../i18n'

interface FieldSchemaEntry {
  key: string
  label: string
  type: string
  required: boolean
  options: string[]
  validation?: string | null
  help_text?: string | null
}

interface CIType {
  id: number
  name: string
  key: string
  description: string
  icon: string
  field_schema: FieldSchemaEntry[]
  is_active: boolean
  item_count: number
  created_at: string
  updated_at: string
}

const FIELD_TYPES: { value: string; labelKey: string }[] = [
  { value: 'string', labelKey: 'cmdbTypes.typeString' },
  { value: 'text', labelKey: 'cmdbTypes.typeText' },
  { value: 'number', labelKey: 'cmdbTypes.typeNumber' },
  { value: 'boolean', labelKey: 'cmdbTypes.typeBoolean' },
  { value: 'date', labelKey: 'cmdbTypes.typeDate' },
  { value: 'datetime', labelKey: 'cmdbTypes.typeDatetime' },
  { value: 'select', labelKey: 'cmdbTypes.typeSelect' },
  { value: 'email', labelKey: 'cmdbTypes.typeEmail' },
  { value: 'url', labelKey: 'cmdbTypes.typeUrl' },
]

const emptyField: FieldSchemaEntry = {
  key: '',
  label: '',
  type: 'string',
  required: false,
  options: [],
}

export const CITypeManager: React.FC = () => {
  const queryClient = useQueryClient()
  const { t } = useTranslation()
  const { user } = useAuth()
  const isAdmin = hasRole(user, 'admin')
  const [showForm, setShowForm] = useState(false)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [viewingId, setViewingId] = useState<number | null>(null)
  const [formData, setFormData] = useState({
    name: '',
    description: '',
    icon: '',
    field_schema: [] as FieldSchemaEntry[],
  })
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [optionInput, setOptionInput] = useState<Record<number, string>>({})
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  const [aiError, setAiError] = useState('')
  const [aiNotice, setAiNotice] = useState('')
  const [showTemplates, setShowTemplates] = useState(false)
  const [activeFilter, setActiveFilter] = useState<'active' | 'inactive' | 'all'>('active')

  const { data: types, isLoading } = useQuery<CIType[]>({
    queryKey: ['cmdb-types'],
    queryFn: () => cmdbApi.listTypes().then(r => {
      const d = r.data as any
      return (d.items || d) as CIType[]
    }),
  })

  const createMutation = useMutation({
    mutationFn: (data: any) => cmdbApi.createType(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['cmdb-types'] })
      setShowForm(false)
      resetForm()
      setSuccess(t('cmdbTypes.createdSuccess'))
      setTimeout(() => setSuccess(''), 3000)
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('cmdbTypes.createFailed'))
      setTimeout(() => setError(''), 5000)
    },
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: any }) => cmdbApi.updateType(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['cmdb-types'] })
      setShowForm(false)
      setEditingId(null)
      resetForm()
      setSuccess(t('cmdbTypes.updatedSuccess'))
      setTimeout(() => setSuccess(''), 3000)
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('cmdbTypes.updateFailed'))
      setTimeout(() => setError(''), 5000)
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (id: number) => cmdbApi.deleteType(id),
    onSuccess: (data: any, id: number) => {
      queryClient.invalidateQueries({ queryKey: ['cmdb-types'] })
      queryClient.invalidateQueries({ queryKey: ['cmdb-items'] })
      setViewingId(v => (v === id ? null : v))
      const msg = data?.items_deactivated > 0
        ? t('cmdbTypes.deactivatedWithItems', { count: data.items_deactivated })
        : t('cmdbTypes.deactivated')
      setSuccess(msg)
      setTimeout(() => setSuccess(''), 5000)
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('cmdbTypes.deactivateFailed'))
      setTimeout(() => setError(''), 5000)
    },
  })

  const reactivateMutation = useMutation({
    mutationFn: (id: number) => cmdbApi.updateType(id, { is_active: true }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['cmdb-types'] })
      setSuccess(t('cmdbTypes.reactivated'))
      setTimeout(() => setSuccess(''), 3000)
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('cmdbTypes.reactivateFailed'))
      setTimeout(() => setError(''), 5000)
    },
  })

  const { data: templates, isLoading: templatesLoading } = useQuery({
    queryKey: ['cmdb-templates'],
    queryFn: () => cmdbApi.listTemplates().then(r => {
      const d = r.data as any
      return d.items || d
    }),
    enabled: showTemplates,
  })

  const applyTemplateMutation = useMutation({
    mutationFn: (key: string) => cmdbApi.applyTemplate(key),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['cmdb-types'] })
      setSuccess(t('cmdbTypes.templateApplied'))
      setTimeout(() => setSuccess(''), 3000)
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('cmdbTypes.templateFailed'))
      setTimeout(() => setError(''), 5000)
    },
  })

  const resetForm = () => {
    setFormData({ name: '', description: '', icon: '', field_schema: [] })
    setOptionInput({})
    setAiPrompt('')
    setAiError('')
    setAiNotice('')
  }

  const handleAiSchema = async () => {
    if (!aiPrompt.trim()) return
    setAiLoading(true)
    setAiError('')
    setAiNotice('')
    try {
      const res = await aiApi.assistCIType({ action: 'generate', description: aiPrompt.trim() })
      const payload = (res.data?.result || {}) as Record<string, any>
      const generated = (payload.result || payload) as Record<string, any>
      const rawFields = Array.isArray(generated.fields)
        ? generated.fields
        : (Array.isArray(generated.field_schema) ? generated.field_schema : [])
      const allowedTypes = new Set(FIELD_TYPES.map((ft) => ft.value))
      setFormData((prev) => ({
        name: typeof generated.name === 'string' && generated.name ? generated.name : prev.name,
        description: typeof generated.description === 'string' && generated.description ? generated.description : prev.description,
        icon: typeof generated.icon === 'string' ? generated.icon : prev.icon,
        field_schema: rawFields.length > 0
          ? rawFields.map((field: any) => ({
              key: String(field.key || field.name || '').replace(/\s+/g, '_').toLowerCase(),
              label: String(field.label || field.title || field.key || field.name || ''),
              type: allowedTypes.has(field.type) ? field.type : 'string',
              required: Boolean(field.required),
              options: Array.isArray(field.options) ? field.options.map(String) : [],
              validation: field.validation ? (typeof field.validation === 'string' ? field.validation : JSON.stringify(field.validation)) : '',
              help_text: field.help_text || field.description || '',
            }))
          : prev.field_schema,
      }))
      setAiNotice(t('cmdbTypes.aiApplied'))
    } catch (error: any) {
      setAiError(error.response?.data?.detail || error.message || t('cmdbTypes.aiFailed'))
    } finally {
      setAiLoading(false)
    }
  }

  const handleCreate = () => {
    if (!isAdmin) return
    resetForm()
    setEditingId(null)
    setViewingId(null)
    setShowForm(true)
    setError('')
  }

  const handleEdit = (type: CIType) => {
    if (!isAdmin) return
    setFormData({
      name: type.name,
      description: type.description || '',
      icon: type.icon || '',
      field_schema: type.field_schema ? [...type.field_schema] : [],
    })
    setEditingId(type.id)
    setViewingId(null)
    setShowForm(true)
    setError('')
  }

  const handleView = (type: CIType) => {
    setShowForm(false)
    resetForm()
    setEditingId(null)
    setViewingId(type.id)
    setError('')
  }

  const handleSubmit = () => {
    if (!formData.name.trim()) {
      setError(t('cmdbTypes.nameRequired'))
      return
    }
    const payload = {
      name: formData.name.trim(),
      description: formData.description,
      icon: formData.icon,
      field_schema: formData.field_schema.map(f => ({
        key: f.key,
        label: f.label,
        type: f.type,
        required: f.required,
        options: f.options || [],
        validation: f.validation || null,
        help_text: f.help_text || null,
      })),
    }
    if (editingId) {
      updateMutation.mutate({ id: editingId, data: payload })
    } else {
      createMutation.mutate(payload)
    }
  }

  const handleDelete = async (type: CIType) => {
    if (!isAdmin) return
    let msg = t('cmdbTypes.deactivateConfirm', { name: type.name })
    if (type.item_count > 0) {
      msg += '\n\n' + t('cmdbTypes.deactivateConfirmItems', { count: type.item_count })
    }
    if (await confirmDialog(msg)) {
      deleteMutation.mutate(type.id)
    }
  }

  const addField = () => {
    setFormData(prev => ({
      ...prev,
      field_schema: [...prev.field_schema, { ...emptyField }],
    }))
  }

  const removeField = (idx: number) => {
    setFormData(prev => ({
      ...prev,
      field_schema: prev.field_schema.filter((_, i) => i !== idx),
    }))
  }

  const updateField = (idx: number, updates: Partial<FieldSchemaEntry>) => {
    setFormData(prev => ({
      ...prev,
      field_schema: prev.field_schema.map((f, i) => i === idx ? { ...f, ...updates } : f),
    }))
  }

  const addOption = (fieldIdx: number) => {
    const val = optionInput[fieldIdx]?.trim()
    if (!val) return
    setFormData(prev => {
      const schema = [...prev.field_schema]
      const field = { ...schema[fieldIdx] }
      field.options = [...(field.options || []), val]
      schema[fieldIdx] = field
      return { ...prev, field_schema: schema }
    })
    setOptionInput(prev => ({ ...prev, [fieldIdx]: '' }))
  }

  const removeOption = (fieldIdx: number, optIdx: number) => {
    setFormData(prev => {
      const schema = [...prev.field_schema]
      const field = { ...schema[fieldIdx] }
      field.options = field.options.filter((_, i) => i !== optIdx)
      schema[fieldIdx] = field
      return { ...prev, field_schema: schema }
    })
  }

  const filteredTypes = useMemo(() => {
    if (!types) return []
    if (activeFilter === 'active') return types.filter(ty => ty.is_active !== false)
    if (activeFilter === 'inactive') return types.filter(ty => ty.is_active === false)
    return types
  }, [types, activeFilter])

  const viewType = useMemo(() => types?.find(ty => ty.id === viewingId) || null, [types, viewingId])

  if (isLoading) return <div className="loading">{t('cmdbTypes.loadingTypes')}</div>

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1.5rem' }}>
        <div>
          <h2>{t('cmdbTypes.title')}</h2>
          <p style={{ color: '#7f8c8d', fontSize: '0.9rem', margin: '0.25rem 0 0' }}>
            {t('cmdbTypes.subtitle')}
          </p>
        </div>
        {isAdmin && !showForm && !viewingId && (
          <button className="btn btn-primary" onClick={handleCreate}>
            {t('cmdbTypes.newType')}
          </button>
        )}
      </div>

      {/* Active/All filter */}
      <div style={{ marginBottom: '1rem', display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
        <span style={{ fontSize: '0.9rem', color: '#6c757d' }}>{t('cmdbTypes.show')}</span>
        <select
          className="form-select"
          value={activeFilter}
          onChange={e => setActiveFilter(e.target.value as any)}
          style={{ width: 'auto', minWidth: '180px', fontSize: '0.9rem' }}
        >
          <option value="active">{t('cmdbTypes.filterActive', { count: types?.filter(ty => ty.is_active !== false).length || 0 })}</option>
          <option value="inactive">{t('cmdbTypes.filterInactive', { count: types?.filter(ty => ty.is_active === false).length || 0 })}</option>
          <option value="all">{t('cmdbTypes.filterAll', { count: types?.length || 0 })}</option>
        </select>
      </div>

      {error && <div className="error" style={{ marginBottom: '1rem' }}>{error}</div>}
      {success && <div style={{ marginBottom: '1rem', padding: '0.5rem', borderRadius: '4px', backgroundColor: '#d4edda', color: '#155724' }}>{success}</div>}

      {!isAdmin && (
        <div style={{ marginBottom: '1rem', padding: '0.5rem', borderRadius: '4px', backgroundColor: '#fff3cd', color: '#856404', fontSize: '0.9rem' }}>
          {t('cmdbTypes.adminOnly')}
        </div>
      )}

      {showForm && (
        <div className="card" style={{ marginBottom: '1.5rem' }}>
          <h3 className="card-title">{editingId ? t('cmdbTypes.editType') : t('cmdbTypes.newTypeTitle')}</h3>

          <div style={{ marginBottom: '1rem', padding: '0.75rem', background: '#fef9e7', borderRadius: '6px', border: '1px solid #f9e79f' }}>
            <label className="form-label">{t('cmdbTypes.aiAssistLabel')}</label>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <input
                type="text"
                className="form-input"
                data-testid="cmdb-type-ai-prompt"
                value={aiPrompt}
                onChange={(e) => setAiPrompt(e.target.value)}
                placeholder={t('cmdbTypes.aiAssistPlaceholder')}
                style={{ flex: 1 }}
              />
              <button
                type="button"
                className="btn btn-warning"
                data-testid="cmdb-type-ai-assist"
                onClick={handleAiSchema}
                disabled={aiLoading || !aiPrompt.trim()}
              >
                {aiLoading ? t('cmdbTypes.aiGenerating') : t('cmdbTypes.aiAssistButton')}
              </button>
            </div>
            {aiError && <div role="alert" style={{ color: '#c0392b', marginTop: '0.5rem' }}>{aiError}</div>}
            {aiNotice && <div role="status" style={{ color: '#1e8449', marginTop: '0.5rem' }}>{aiNotice}</div>}
          </div>

          <div className="form-group">
            <label className="form-label">{t('cmdbTypes.nameLabel')}</label>
            <input
              type="text"
              className="form-input"
              value={formData.name}
              onChange={e => setFormData(prev => ({ ...prev, name: e.target.value }))}
              placeholder={t('cmdbTypes.namePlaceholder')}
            />
          </div>

          <div className="form-group">
            <label className="form-label">{t('cmdbTypes.descriptionLabel')}</label>
            <textarea
              className="form-input"
              value={formData.description}
              onChange={e => setFormData(prev => ({ ...prev, description: e.target.value }))}
              rows={2}
            />
          </div>

          <div className="form-group">
            <label className="form-label">{t('cmdbTypes.iconLabel')}</label>
            <input
              type="text"
              className="form-input"
              value={formData.icon}
              onChange={e => setFormData(prev => ({ ...prev, icon: e.target.value }))}
              placeholder={t('cmdbTypes.iconPlaceholder')}
              style={{ maxWidth: '200px' }}
            />
          </div>

          <div style={{ marginTop: '1rem' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
              <h4 style={{ margin: 0 }}>{t('cmdbTypes.fieldSchema')}</h4>
              <button className="btn btn-sm btn-secondary" onClick={addField}>{t('cmdbTypes.addField')}</button>
            </div>

            {formData.field_schema.map((field, idx) => (
              <div key={idx} style={{
                border: '1px solid #dee2e6', borderRadius: '6px', padding: '0.75rem', marginBottom: '0.75rem',
                backgroundColor: 'var(--surface-alt)', position: 'relative'
              }}>
                <button
                  className="btn btn-sm"
                  style={{ position: 'absolute', top: '4px', right: '4px', color: '#dc3545' }}
                  onClick={() => removeField(idx)}
                  title={t('cmdbTypes.removeField')}
                >✕</button>

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr auto', gap: '0.5rem', alignItems: 'end' }}>
                  <div className="form-group" style={{ marginBottom: 0 }}>
                    <label className="form-label" style={{ fontSize: '0.8rem' }}>{t('cmdbTypes.keyLabel')}</label>
                    <input
                      type="text"
                      className="form-input"
                      value={field.key}
                      onChange={e => updateField(idx, { key: e.target.value.replace(/\s+/g, '_').toLowerCase() })}
                      placeholder={t('cmdbTypes.keyPlaceholder')}
                      style={{ fontSize: '0.85rem' }}
                    />
                  </div>
                  <div className="form-group" style={{ marginBottom: 0 }}>
                    <label className="form-label" style={{ fontSize: '0.8rem' }}>{t('cmdbTypes.labelLabel')}</label>
                    <input
                      type="text"
                      className="form-input"
                      value={field.label}
                      onChange={e => updateField(idx, { label: e.target.value })}
                      placeholder={t('cmdbTypes.labelPlaceholder')}
                      style={{ fontSize: '0.85rem' }}
                    />
                  </div>
                  <div className="form-group" style={{ marginBottom: 0 }}>
                    <label className="form-label" style={{ fontSize: '0.8rem' }}>{t('cmdbTypes.typeLabel')}</label>
                    <select
                      className="form-input"
                      value={field.type}
                      onChange={e => updateField(idx, { type: e.target.value })}
                      style={{ fontSize: '0.85rem' }}
                    >
                      {FIELD_TYPES.map(ft => (
                        <option key={ft.value} value={ft.value}>{t(ft.labelKey)}</option>
                      ))}
                    </select>
                  </div>
                  <label style={{ fontSize: '0.8rem', display: 'flex', alignItems: 'center', gap: '4px', paddingBottom: '6px' }}>
                    <input
                      type="checkbox"
                      checked={field.required}
                      onChange={e => updateField(idx, { required: e.target.checked })}
                    />
                    {t('cmdbTypes.required')}
                  </label>
                </div>

                {field.type === 'select' && (
                  <div style={{ marginTop: '0.5rem' }}>
                    <label className="form-label" style={{ fontSize: '0.8rem' }}>{t('cmdbTypes.optionsLabel')}</label>
                    <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.25rem' }}>
                      <input
                        type="text"
                        className="form-input"
                        value={optionInput[idx] || ''}
                        onChange={e => setOptionInput(prev => ({ ...prev, [idx]: e.target.value }))}
                        placeholder={t('cmdbTypes.addOptionPlaceholder')}
                        style={{ fontSize: '0.85rem', flex: 1 }}
                        onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); addOption(idx) } }}
                      />
                      <button className="btn btn-sm btn-secondary" onClick={() => addOption(idx)}>{t('cmdbTypes.add')}</button>
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.25rem' }}>
                      {(field.options || []).map((opt, oi) => (
                        <span key={oi} style={{
                          display: 'inline-flex', alignItems: 'center', gap: '4px',
                          padding: '2px 8px', borderRadius: '12px', fontSize: '0.8rem',
                          backgroundColor: '#e9ecef', color: '#495057'
                        }}>
                          {opt}
                          <span style={{ cursor: 'pointer', fontWeight: 'bold' }} onClick={() => removeOption(idx, oi)}>×</span>
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {field.type === 'string' && (
                  <div style={{ marginTop: '0.5rem' }}>
                    <label className="form-label" style={{ fontSize: '0.8rem' }}>{t('cmdbTypes.validationLabel')}</label>
                    <input
                      type="text"
                      className="form-input"
                      value={field.validation || ''}
                      onChange={e => updateField(idx, { validation: e.target.value })}
                      placeholder={t('cmdbTypes.validationPlaceholder')}
                      style={{ fontSize: '0.85rem', maxWidth: '300px' }}
                    />
                  </div>
                )}
              </div>
            ))}

            {formData.field_schema.length === 0 && (
              <p style={{ color: '#6c757d', fontSize: '0.9rem' }}>{t('cmdbTypes.noFieldsHint')}</p>
            )}
          </div>

          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
            <button
              className="btn btn-primary"
              onClick={handleSubmit}
              disabled={createMutation.isPending || updateMutation.isPending}
            >
              {createMutation.isPending || updateMutation.isPending ? t('cmdbTypes.saving') : (editingId ? t('cmdbTypes.update') : t('cmdbTypes.create'))}
            </button>
            <button className="btn btn-secondary" onClick={() => { setShowForm(false); resetForm() }}>{t('cmdbTypes.cancel')}</button>
          </div>
        </div>
      )}

      {/* Read-only view */}
      {!showForm && viewType && (
        <div className="card" style={{ marginBottom: '1.5rem' }}>
          <h3 className="card-title">{t('cmdbTypes.viewType')}</h3>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: '0.5rem', flexWrap: 'wrap' }}>
            {viewType.icon && <span style={{ fontSize: '1.4rem' }}>{viewType.icon}</span>}
            <h4 style={{ margin: 0 }}>{viewType.name}</h4>
            {!viewType.is_active && <span style={{ fontSize: '0.8rem', color: '#dc3545' }}>{t('cmdbTypes.inactive')}</span>}
          </div>
          <p style={{ color: '#6c757d', fontSize: '0.9rem', margin: '0.25rem 0 0.75rem 0' }}>
            {t('cmdbTypes.keyPrefix')} <code>{viewType.key}</code> · {t('cmdbTypes.itemCount', { count: viewType.item_count })}
            {' '}· {t('cmdbTypes.createdOn', { date: new Date(viewType.created_at).toLocaleDateString() })}
            {' '}· {t('cmdbTypes.updatedOn', { date: new Date(viewType.updated_at).toLocaleDateString() })}
          </p>
          {viewType.description && <p style={{ marginTop: 0 }}>{viewType.description}</p>}

          <h4 style={{ marginBottom: '0.5rem' }}>{t('cmdbTypes.fieldSchemaCount', { count: viewType.field_schema?.length || 0 })}</h4>
          {(viewType.field_schema?.length || 0) > 0 ? (
            <table className="table" style={{ fontSize: '0.85rem' }}>
              <thead>
                <tr><th>{t('cmdbTypes.colLabel')}</th><th>{t('cmdbTypes.colKey')}</th><th>{t('cmdbTypes.colType')}</th><th>{t('cmdbTypes.colRequired')}</th><th>{t('cmdbTypes.colOptions')}</th><th>{t('cmdbTypes.colValidation')}</th><th>{t('cmdbTypes.colHelpText')}</th></tr>
              </thead>
              <tbody>
                {viewType.field_schema.map((f, i) => (
                  <tr key={i}>
                    <td>{f.label}</td>
                    <td><code>{f.key}</code></td>
                    <td>{(() => { const ft = FIELD_TYPES.find(x => x.value === f.type); return ft ? t(ft.labelKey) : f.type })()}</td>
                    <td>{f.required ? t('cmdbTypes.yes') : ''}</td>
                    <td>{(f.options || []).join(', ') || '—'}</td>
                    <td>{f.validation || '—'}</td>
                    <td>{f.help_text || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p style={{ color: '#6c757d', fontSize: '0.9rem' }}>{t('cmdbTypes.noFieldsDefined')}</p>
          )}

          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
            {isAdmin && <button className="btn btn-primary" onClick={() => handleEdit(viewType)}>{t('cmdbTypes.edit')}</button>}
            <button className="btn btn-secondary" onClick={() => setViewingId(null)}>{t('cmdbTypes.close')}</button>
          </div>
        </div>
      )}

      {/* Templates section — hidden when form is open */}
      {!showForm && !viewingId && (
        <div className="card" style={{ marginBottom: '1.5rem' }}>
        <div className="card-header">
          <h3 className="card-title">{t('cmdbTypes.prebuiltTemplates')}</h3>
          <button
            className={`btn btn-sm ${showTemplates ? 'btn-secondary' : 'btn-primary'}`}
            onClick={() => setShowTemplates(!showTemplates)}
          >
            {showTemplates ? t('cmdbTypes.hideTemplates') : t('cmdbTypes.showTemplates')}
          </button>
        </div>

        {showTemplates && (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: '0.75rem', marginTop: '0.75rem' }}>
            {templatesLoading ? (
              <div className="loading">{t('cmdbTypes.loadingTemplates')}</div>
            ) : templates?.map((template: any) => {
              const exists = types?.some(ty => ty.key === template.key)
              return (
                <div key={template.key} style={{
                  border: '1px solid #dee2e6', borderRadius: '8px', padding: '1rem',
                  backgroundColor: exists ? '#f8f9fa' : '#fff',
                  opacity: exists ? 0.7 : 1,
                }}>
                  <h4 style={{ margin: '0 0 0.25rem 0', fontSize: '1rem' }}>
                    {template.icon && <span style={{ marginRight: '0.5rem' }}>{template.icon}</span>}
                    {template.name}
                    {exists && <span style={{ marginLeft: '0.5rem', fontSize: '0.75rem', color: '#6c757d' }}>(exists)</span>}
                  </h4>
                  <p style={{ margin: '0 0 0.75rem 0', fontSize: '0.85rem', color: '#6c757d' }}>
                    {template.description} · {t('cmdbTypes.templateFields', { count: template.field_schema?.length || 0 })}
                  </p>
                  {isAdmin && (
                    <button
                      className="btn btn-sm btn-primary"
                      onClick={() => applyTemplateMutation.mutate(template.key)}
                      disabled={exists || applyTemplateMutation.isPending}
                    >
                      {exists ? t('cmdbTypes.alreadyExists') : applyTemplateMutation.isPending ? t('cmdbTypes.applying') : t('cmdbTypes.applyTemplate')}
                    </button>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>
        )}

      {!showForm && !viewingId && (
        <div style={{ display: 'grid', gap: '1rem' }}>
        {filteredTypes.map(type => (
          <div key={type.id} className="card" style={{ position: 'relative', opacity: type.is_active === false ? 0.65 : 1 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
              <div>
                <h3 style={{ margin: '0 0 0.25rem 0' }}>
                  {type.icon && <span style={{ marginRight: '0.5rem' }}>{type.icon}</span>}
                  {type.name}
                  {!type.is_active && <span style={{ marginLeft: '0.5rem', fontSize: '0.8rem', color: '#dc3545' }}>{t('cmdbTypes.inactive')}</span>}
                </h3>
                <p style={{ margin: '0 0 0.5rem 0', color: '#6c757d', fontSize: '0.9rem' }}>
                  {t('cmdbTypes.keyPrefix')} <code>{type.key}</code> · {t('cmdbTypes.itemCount', { count: type.item_count })}
                  {type.description && ` · ${type.description}`}
                </p>
                {type.field_schema && type.field_schema.length > 0 && (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.25rem' }}>
                    {type.field_schema.map((f, i) => (
                      <span key={i} style={{
                        padding: '2px 8px', borderRadius: '12px', fontSize: '0.75rem',
                        backgroundColor: f.required ? '#cce5ff' : '#e9ecef',
                        color: f.required ? '#004085' : '#495057'
                      }}>
                        {f.label} ({f.type}){f.required && ' *'}
                      </span>
                    ))}
                  </div>
                )}
              </div>
              {isAdmin ? (
                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  {type.is_active === false ? (
                    <button
                      className="btn btn-sm btn-success"
                      onClick={async () => {
                        if (await confirmDialog(t('cmdbTypes.reactivateConfirm', { name: type.name }))) {
                          reactivateMutation.mutate(type.id)
                        }
                      }}
                      disabled={reactivateMutation.isPending}
                    >
                      {t('cmdbTypes.reactivate')}
                    </button>
                  ) : (
                    <>
                      <button className="btn btn-sm btn-secondary" onClick={() => handleView(type)}>{t('cmdbTypes.view')}</button>
                      <button className="btn btn-sm btn-secondary" onClick={() => handleEdit(type)}>{t('cmdbTypes.edit')}</button>
                      <button className="btn btn-sm" style={{ color: '#dc3545' }} onClick={() => handleDelete(type)}>{t('cmdbTypes.deactivate')}</button>
                    </>
                  )}
                </div>
              ) : (
                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  <button className="btn btn-sm btn-secondary" onClick={() => handleView(type)}>{t('cmdbTypes.view')}</button>
                </div>
              )}
            </div>
          </div>
        ))}
        </div>
      )}

      {filteredTypes.length === 0 && !showForm && !viewingId && (
        <div style={{ textAlign: 'center', padding: '3rem', color: '#6c757d' }}>
          {activeFilter === 'active' && types && types.length > 0
            ? <p>{t('cmdbTypes.noActiveTypes')}</p>
            : activeFilter === 'inactive' && types && types.length > 0
              ? <p>{t('cmdbTypes.noInactiveTypes')}</p>
              : <>
                  <p>{t('cmdbTypes.noTypes')}</p>
                  {isAdmin && <p>{t('cmdbTypes.noTypesHint')}</p>}
                </>}
        </div>
      )}
    </div>
  )
}
