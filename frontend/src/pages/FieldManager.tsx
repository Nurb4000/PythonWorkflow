import React, { useState, useEffect, useRef } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { dataFieldApi, workflowApi, dataQueryApi } from '../services/api'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface CustomField {
  id: number
  field_key: string
  label: string
  field_type: string
  target_table: string
  scope: string
  scope_id: number | null
  config: any
  is_required: boolean
  is_active: boolean
  created_by: number
  created_at: string
  updated_at: string
}

interface FieldFormData {
  field_key: string
  label: string
  field_type: string
  target_table: string
  scope: string
  scope_id: number | null
  config: any
  is_required: boolean
}

const FIELD_TYPES = [
  { value: 'string', labelKey: 'fields.typeString' },
  { value: 'text', labelKey: 'fields.typeText' },
  { value: 'number', labelKey: 'fields.typeNumber' },
  { value: 'boolean', labelKey: 'fields.typeBoolean' },
  { value: 'date', labelKey: 'fields.typeDate' },
  { value: 'datetime', labelKey: 'fields.typeDatetime' },
  { value: 'select', labelKey: 'fields.typeSelect' },
  { value: 'email', labelKey: 'fields.typeEmail' },
  { value: 'url', labelKey: 'fields.typeUrl' },
  { value: 'currency', labelKey: 'fields.typeCurrency' },
  { value: 'relationship', labelKey: 'fields.typeRelationship' },
]

const TARGET_TABLES = [
  { value: 'tasks', labelKey: 'fields.tableTasks' },
  { value: 'workflow_runs', labelKey: 'fields.tableWorkflowRuns' },
  { value: 'step_instances', labelKey: 'fields.tableStepInstances' },
  { value: 'users', labelKey: 'fields.tableUsers' },
  { value: 'groups', labelKey: 'fields.tableGroups' },
  { value: 'form_submissions', labelKey: 'fields.tableFormSubmissions' },
  { value: 'workflows', labelKey: 'fields.tableWorkflows' },
  { value: 'workflow_steps', labelKey: 'fields.tableWorkflowSteps' },
  { value: 'forms', labelKey: 'fields.tableForms' },
  { value: 'schedules', labelKey: 'fields.tableSchedules' },
]

const emptyForm: FieldFormData = {
  field_key: '',
  label: '',
  field_type: 'string',
  target_table: 'tasks',
  scope: 'global',
  scope_id: null,
  config: {},
  is_required: false,
}

export const FieldManager: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [selectedTable, setSelectedTable] = useState<string>('all')
  const [showForm, setShowForm] = useState(false)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [formData, setFormData] = useState<FieldFormData>(emptyForm)
  const [error, setError] = useState('')
  const [selectOptions, setSelectOptions] = useState<{value: string, label: string}[]>([])
  const [relTargetTable, setRelTargetTable] = useState('tasks')
  const [relTargetColumn, setRelTargetColumn] = useState('id')
  const [relDisplayColumn, setRelDisplayColumn] = useState('name')
  const [tableSearch, setTableSearch] = useState('')
  const [showTableDropdown, setShowTableDropdown] = useState(false)
  const tableSearchRef = useRef<HTMLDivElement>(null)

  // Close dropdown on outside click
  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      if (tableSearchRef.current && !tableSearchRef.current.contains(e.target as Node)) {
        setShowTableDropdown(false)
      }
    }
    document.addEventListener('mousedown', handleClick)
    return () => document.removeEventListener('mousedown', handleClick)
  }, [])

  const { data: fields, isLoading } = useQuery({
    queryKey: ['custom-fields', selectedTable],
    queryFn: async () => {
      const params: any = {}
      if (selectedTable !== 'all') params.target_table = selectedTable
      const res = await dataFieldApi.list(params)
      return listItems<CustomField>(res.data)
    },
  })

  const { data: workflows } = useQuery({
    queryKey: ['workflows'],
    queryFn: async () => {
      const res = await workflowApi.list()
      return listItems(res.data)
    },
    enabled: formData.scope === 'workflow',
  })

  // Fetch table schemas for the currently selected target table in the form
  const { data: tableSchemas, isLoading: schemasLoading } = useQuery({
    queryKey: ['data-tables'],
    queryFn: async () => {
      const res = await dataQueryApi.listTables()
      return (res.data.tables || res.data) as Array<{ table: string; display_name: string; native_columns: Array<{ name: string; type: string }>; custom_fields: Array<{ field_key: string; label: string }> }>
    },
    enabled: showForm,
  })

  const currentTableSchema = tableSchemas?.find(t => t.table === formData.target_table)

  useEffect(() => {
    if (formData.field_type === 'select' && !formData.config?.options?.length) {
      setFormData(prev => ({ ...prev, config: { options: [{ value: '', label: '' }] } }))
    }
    if (formData.field_type === 'relationship' && !formData.config) {
      setFormData(prev => ({
        ...prev,
        config: { target_table: relTargetTable, target_column: relTargetColumn, display_column: relDisplayColumn },
      }))
    }
  }, [formData.field_type])

  const createMutation = useMutation({
    mutationFn: (data: FieldFormData) => dataFieldApi.create(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['custom-fields'] })
      resetForm()
      setError('')
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('fields.createFailed'))
    },
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: FieldFormData }) => dataFieldApi.update(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['custom-fields'] })
      resetForm()
      setError('')
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('fields.updateFailed'))
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (id: number) => dataFieldApi.delete(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['custom-fields'] })
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('fields.deleteFailed'))
    },
  })

  const resetForm = () => {
    setShowForm(false)
    setEditingId(null)
    setFormData(emptyForm)
    setSelectOptions([])
    setRelTargetTable('tasks')
    setRelTargetColumn('id')
    setRelDisplayColumn('name')
  }

  const startEdit = (field: CustomField) => {
    setFormData({
      field_key: field.field_key,
      label: field.label,
      field_type: field.field_type,
      target_table: field.target_table,
      scope: field.scope,
      scope_id: field.scope_id,
      config: field.config || {},
      is_required: field.is_required,
    })
    setEditingId(field.id)
    setShowForm(true)
    if (field.field_type === 'select') {
      setSelectOptions(field.config?.options || [{ value: '', label: '' }])
    }
    if (field.field_type === 'relationship') {
      setRelTargetTable(field.config?.target_table || 'tasks')
      setRelTargetColumn(field.config?.target_column || 'id')
      setRelDisplayColumn(field.config?.display_column || 'name')
    }
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    setError('')

    const config = { ...formData.config }
    if (formData.field_type === 'select') {
      config.options = selectOptions.filter(o => o.value)
    } else if (formData.field_type === 'relationship') {
      config.target_table = relTargetTable
      config.target_column = relTargetColumn
      config.display_column = relDisplayColumn
    }

    const data = { ...formData, config }

    if (editingId) {
      updateMutation.mutate({ id: editingId, data })
    } else {
      createMutation.mutate(data)
    }
  }

  const addSelectOption = () => {
    setSelectOptions([...selectOptions, { value: '', label: '' }])
  }

  const removeSelectOption = (idx: number) => {
    setSelectOptions(selectOptions.filter((_, i) => i !== idx))
  }

  const updateSelectOption = (idx: number, key: 'value' | 'label', val: string) => {
    const updated = [...selectOptions]
    updated[idx] = { ...updated[idx], [key]: val }
    setSelectOptions(updated)
  }

  const handleFieldTypeChange = (type: string) => {
    let config = {}
    if (type === 'select') config = { options: [{ value: '', label: '' }] }
    if (type === 'relationship') config = { target_table: relTargetTable, target_column: relTargetColumn, display_column: relDisplayColumn }
    setFormData({ ...formData, field_type: type, config })
  }

  const autoKey = () => {
    const key = formData.label.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '')
    setFormData({ ...formData, field_key: key })
  }

  // Check for naming conflicts
  const nativeColumnNames = currentTableSchema?.native_columns.map(c => c.name) || []
  const customFieldKeys = currentTableSchema?.custom_fields.map(cf => cf.field_key) || []
  const hasNativeConflict = !!(formData.field_key && nativeColumnNames.includes(formData.field_key))
  const hasCustomConflict = !!(formData.field_key && !editingId && customFieldKeys.includes(formData.field_key))

  if (isLoading) return <div className="loading">{t('fields.loading')}</div>

  return (
    <div>
      <div className="card-header">
        <h2>{t('fields.title')}</h2>
        <p style={{ color: '#7f8c8d', fontSize: '0.9rem', margin: '0.25rem 0 1rem' }}>
          {t('fields.subtitle')}
        </p>
        <button className="btn btn-primary" onClick={() => { resetForm(); setShowForm(true); }}>
          {t('fields.newField')}
        </button>
      </div>

      {error && <div className="error">{error}</div>}

      <div className="card">
        <div style={{ marginBottom: '1rem' }}>
          <label className="form-label">{t('fields.filterByTable')}</label>
          <select
            className="form-select"
            value={selectedTable}
            onChange={(e) => setSelectedTable(e.target.value)}
            style={{ maxWidth: '300px' }}
          >
            <option value="all">{t('fields.allTables')}</option>
            {TARGET_TABLES.map(tbl => (
              <option key={tbl.value} value={tbl.value}>{t(tbl.labelKey)}</option>
            ))}
          </select>
        </div>

        {(fields?.length || 0) === 0 ? (
          <p style={{ color: '#7f8c8d', padding: '1rem' }}>{t('fields.noFields')}</p>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>{t('fields.colFieldKey')}</th>
                <th>{t('fields.colLabel')}</th>
                <th>{t('fields.colType')}</th>
                <th>{t('fields.colTable')}</th>
                <th>{t('fields.colScope')}</th>
                <th>{t('fields.colRequired')}</th>
                <th>{t('fields.colStatus')}</th>
                <th>{t('fields.colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {fields?.map((field: CustomField) => (
                <tr key={field.id}>
                  <td style={{ fontFamily: 'monospace' }}>{field.field_key}</td>
                  <td>{field.label}</td>
                  <td><span className="badge badge-info">{field.field_type}</span></td>
                  <td>{TARGET_TABLES.find(tbl => tbl.value === field.target_table) ? t(TARGET_TABLES.find(tbl => tbl.value === field.target_table)!.labelKey) : field.target_table}</td>
                  <td>
                    {field.scope === 'global' ? (
                      <span className="badge badge-success">{t('fields.global')}</span>
                    ) : (
                      <span className="badge badge-warning">{t('fields.workflowHash', { id: field.scope_id ?? '' })}</span>
                    )}
                  </td>
                  <td>{field.is_required ? t('fields.yes') : t('fields.no')}</td>
                  <td>
                    <span className={`badge ${field.is_active ? 'badge-success' : 'badge-danger'}`}>
                      {field.is_active ? t('fields.active') : t('fields.inactive')}
                    </span>
                  </td>
                  <td>
                    <button className="btn btn-sm btn-primary" style={{ marginRight: '0.5rem' }} onClick={() => startEdit(field)}>
                      {t('fields.edit')}
                    </button>
                    <button
                      className={`btn btn-sm ${field.is_active ? 'btn-warning' : 'btn-success'}`}
                      onClick={() => updateMutation.mutate({
                        id: field.id,
                        data: { is_active: !field.is_active } as any
                      })}
                    >
                      {field.is_active ? t('fields.deactivate') : t('fields.activate')}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {showForm && (
        <div className="card" style={{ borderTop: '3px solid #3498db' }}>
          <h3 className="card-title">{editingId ? t('fields.editField') : t('fields.createNewField')}</h3>
          <form onSubmit={handleSubmit}>
            <div className="grid grid-2">
              <div ref={tableSearchRef} className="form-group" style={{ position: 'relative' }}>
                <label className="form-label">{t('fields.targetTable')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={tableSearch || (currentTableSchema?.display_name || formData.target_table)}
                  placeholder={t('fields.searchTablesPlaceholder')}
                  onChange={(e) => { setTableSearch(e.target.value); setShowTableDropdown(true) }}
                  onFocus={() => setShowTableDropdown(true)}
                  required
                />
                {showTableDropdown && tableSchemas && (
                  <div style={{ position: 'absolute', top: '100%', left: 0, right: 0, zIndex: 10, maxHeight: '200px', overflow: 'auto', background: 'var(--surface)', border: '1px solid #ddd', borderRadius: '4px', boxShadow: '0 2px 8px rgba(0,0,0,0.1)' }}>
                    {tableSchemas
                      .filter(tbl => !tableSearch || tbl.display_name.toLowerCase().includes(tableSearch.toLowerCase()) || tbl.table.toLowerCase().includes(tableSearch.toLowerCase()))
                      .map(tbl => (
                        <div
                          key={tbl.table}
                          onClick={() => { setFormData({ ...formData, target_table: tbl.table }); setTableSearch(''); setShowTableDropdown(false) }}
                          style={{ padding: '0.5rem', cursor: 'pointer', borderBottom: '1px solid #eee' }}
                          onMouseEnter={(e) => (e.currentTarget.style.background = '#f0f0f0')}
                          onMouseLeave={(e) => (e.currentTarget.style.background = 'white')}
                        >
                          <strong>{tbl.display_name}</strong>
                          <span style={{ color: '#999', marginLeft: '0.5rem', fontSize: '0.8rem' }}>{tbl.table}</span>
                        </div>
                      ))}
                    {tableSearch && tableSchemas.filter(tbl => tbl.display_name.toLowerCase().includes(tableSearch.toLowerCase()) || tbl.table.toLowerCase().includes(tableSearch.toLowerCase())).length === 0 && (
                      <div style={{ padding: '0.5rem', color: '#999' }}>{t('fields.noTablesFound')}</div>
                    )}
                  </div>
                )}
              </div>

              {/* Table Schema Reference */}
              {schemasLoading && (
                <div className="form-group" style={{ gridColumn: '1 / -1' }}>
                  <small style={{ color: '#7f8c8d' }}>{t('fields.loadingSchema')}</small>
                </div>
              )}
              {!schemasLoading && currentTableSchema && (
                <div className="form-group" style={{ gridColumn: '1 / -1' }}>
                  <label className="form-label">{t('fields.existingColumns', { name: currentTableSchema.display_name })}</label>
                  <div style={{ background: 'var(--surface-alt)', border: '1px solid #ddd', borderRadius: '4px', padding: '0.75rem', maxHeight: '200px', overflow: 'auto' }}>
                    <div style={{ marginBottom: '0.5rem' }}>
                      <strong style={{ fontSize: '0.8rem', color: 'var(--text)' }}>{t('fields.nativeColumns')}</strong>
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.25rem', marginTop: '0.25rem' }}>
                        {currentTableSchema.native_columns.map(c => (
                          <code key={c.name} style={{ background: '#e9ecef', padding: '0.15rem 0.4rem', borderRadius: '3px', fontSize: '0.75rem' }}>
                            {c.name}<span style={{ color: '#888' }}>: {c.type}</span>
                          </code>
                        ))}
                      </div>
                    </div>
                    {(currentTableSchema.custom_fields?.length || 0) > 0 && (
                      <div>
                        <strong style={{ fontSize: '0.8rem', color: 'var(--text)' }}>{t('fields.customFields')}</strong>
                        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.25rem', marginTop: '0.25rem' }}>
                          {currentTableSchema.custom_fields.map(cf => (
                            <code key={cf.field_key} style={{ background: '#d1ecf1', padding: '0.15rem 0.4rem', borderRadius: '3px', fontSize: '0.75rem' }}>
                              {cf.field_key}<span style={{ color: '#888' }}>: {cf.label}</span>
                            </code>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                  <small style={{ color: '#7f8c8d' }}>{t('fields.schemaHint')}</small>
                </div>
              )}

              <div className="form-group">
                <label className="form-label">{t('fields.scope')}</label>
                <select
                  className="form-select"
                  value={formData.scope}
                  onChange={(e) => setFormData({ ...formData, scope: e.target.value, scope_id: null })}
                  required
                >
                  <option value="global">{t('fields.scopeGlobal')}</option>
                  <option value="workflow">{t('fields.scopeWorkflow')}</option>
                </select>
              </div>

              {formData.scope === 'workflow' && (
                <div className="form-group">
                  <label className="form-label">{t('fields.workflow')}</label>
                  <select
                    className="form-select"
                    value={formData.scope_id || ''}
                    onChange={(e) => setFormData({ ...formData, scope_id: parseInt(e.target.value) || null })}
                    required
                  >
                    <option value="">{t('fields.selectWorkflow')}</option>
                    {(workflows || []).map((w: any) => (
                      <option key={w.id} value={w.id}>{w.name}</option>
                    ))}
                  </select>
                </div>
              )}

              <div className="form-group">
                <label className="form-label">{t('fields.label')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={formData.label}
                  onChange={(e) => setFormData({ ...formData, label: e.target.value })}
                  placeholder={t('fields.labelPlaceholder')}
                  required
                  onBlur={autoKey}
                />
              </div>

              <div className="form-group">
                <label className="form-label">{t('fields.fieldKey')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={formData.field_key}
                  onChange={(e) => setFormData({ ...formData, field_key: e.target.value.toLowerCase().replace(/[^a-z0-9_]/g, '_') })}
                  placeholder={t('fields.keyPlaceholder')}
                  required
                  style={{ fontFamily: 'monospace', borderColor: hasNativeConflict || hasCustomConflict ? '#e74c3c' : undefined }}
                />
                {hasNativeConflict && (
                  <div className="error" style={{ marginTop: '0.25rem', padding: '0.4rem 0.6rem', fontSize: '0.8rem' }}>
                    {t('fields.nativeConflict', { key: formData.field_key })}
                  </div>
                )}
                {hasCustomConflict && (
                  <div style={{ marginTop: '0.25rem', padding: '0.4rem 0.6rem', fontSize: '0.8rem', background: '#fff3cd', color: '#856404', borderRadius: '4px' }}>
                    {t('fields.customConflict', { key: formData.field_key })}
                  </div>
                )}
                {!hasNativeConflict && !hasCustomConflict && (
                  <small style={{ color: '#7f8c8d' }}>{t('fields.keyHint')}</small>
                )}
              </div>

              <div className="form-group">
                <label className="form-label">{t('fields.fieldType')}</label>
                <select
                  className="form-select"
                  value={formData.field_type}
                  onChange={(e) => handleFieldTypeChange(e.target.value)}
                  required
                >
                  {FIELD_TYPES.map(ft => (
                    <option key={ft.value} value={ft.value}>{t(ft.labelKey)}</option>
                  ))}
                </select>
              </div>

              <div className="form-group">
                <label className="form-label">
                  <input type="checkbox" checked={formData.is_required} onChange={(e) => setFormData({ ...formData, is_required: e.target.checked })} />
                  {' '}{t('fields.requiredField')}
                </label>
              </div>
            </div>

            {formData.field_type === 'select' && (
              <div className="form-group" style={{ marginTop: '1rem' }}>
                <label className="form-label">{t('fields.dropdownOptions')}</label>
                {selectOptions.map((opt, idx) => (
                  <div key={idx} style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.5rem', alignItems: 'center' }}>
                    <input
                      type="text"
                      className="form-input"
                      placeholder={t('fields.optionValue')}
                      value={opt.value}
                      onChange={(e) => updateSelectOption(idx, 'value', e.target.value)}
                      style={{ flex: 1 }}
                    />
                    <input
                      type="text"
                      className="form-input"
                      placeholder={t('fields.optionLabel')}
                      value={opt.label}
                      onChange={(e) => updateSelectOption(idx, 'label', e.target.value)}
                      style={{ flex: 1 }}
                    />
                    {selectOptions.length > 1 && (
                      <button type="button" className="btn btn-sm btn-danger" onClick={() => removeSelectOption(idx)}>X</button>
                    )}
                  </div>
                ))}
                <button type="button" className="btn btn-sm btn-secondary" onClick={addSelectOption}>{t('fields.addOption')}</button>
              </div>
            )}

            {formData.field_type === 'relationship' && (
              <div className="form-group" style={{ marginTop: '1rem' }}>
                <label className="form-label">{t('fields.relationshipConfig')}</label>
                <div className="grid grid-4">
                  <div>
                    <small style={{ display: 'block', marginBottom: '0.25rem' }}>{t('fields.relTargetTable')}</small>
                    <select
                      className="form-select"
                      value={relTargetTable}
                      onChange={(e) => setRelTargetTable(e.target.value)}
                    >
                      {TARGET_TABLES.filter(tbl => tbl.value !== formData.target_table).map(tbl => (
                        <option key={tbl.value} value={tbl.value}>{t(tbl.labelKey)}</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <small style={{ display: 'block', marginBottom: '0.25rem' }}>{t('fields.targetColumn')}</small>
                    <input
                      type="text"
                      className="form-input"
                      value={relTargetColumn}
                      onChange={(e) => setRelTargetColumn(e.target.value)}
                      placeholder="id"
                    />
                  </div>
                  <div>
                    <small style={{ display: 'block', marginBottom: '0.25rem' }}>{t('fields.displayColumn')}</small>
                    <input
                      type="text"
                      className="form-input"
                      value={relDisplayColumn}
                      onChange={(e) => setRelDisplayColumn(e.target.value)}
                      placeholder="name"
                    />
                  </div>
                </div>
              </div>
            )}

            <div style={{ marginTop: '1.5rem', display: 'flex', gap: '0.5rem' }}>
              <button type="submit" className="btn btn-success" disabled={createMutation.isPending || updateMutation.isPending || hasNativeConflict}>
                {createMutation.isPending || updateMutation.isPending ? t('fields.saving') : (editingId ? t('fields.updateField') : t('fields.createField'))}
              </button>
              <button type="button" className="btn btn-secondary" onClick={resetForm}>{t('fields.cancel')}</button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
