import React, { useState, useEffect } from 'react'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import api from '../services/api'
import { useAuth } from '../components/Auth'
import { hasRole } from '../utils/roles'
import { dataQueryApi, formsApi, promotionApi } from '../services/api'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'


interface FormField {
  name: string
  type: 'string' | 'number' | 'integer' | 'boolean' | 'email' | 'textarea' | 'select' | 'info' | 'date' | 'date-time' | 'file' | 'lookup' | 'currency'
  title: string
  description?: string
  required: boolean
  currency?: string
  visible_if?: { field: string; operator: string; value?: any } | null
  required_if?: { field: string; operator: string; value?: any } | null
  options?: string[]
  content?: string
  text_align?: 'left' | 'center' | 'right'
  column?: number
  data_size?: 'short' | 'medium' | 'long'
  display_size?: 'full' | 'half' | 'third' | 'quarter'
  validation?: {
    minLength?: number
    maxLength?: number
    pattern?: string
  }
  source?: 'form' | 'reference' | 'library'
  field_def_id?: number
  ref_table?: string
  ref_column?: string
  // Lookup configuration
  lookup_config?: {
    target_type?: 'users' | 'ci_items' | 'custom'
    ci_type_key?: string  // required for ci_items target, e.g. 'server'
    search_field?: string  // e.g., 'username', 'name', 'custom_field'
    display_field?: string  // e.g., 'full_name', 'name'
    result_fields?: string[]  // Fields to pull into form (e.g., ['email', 'phone'])
    auto_fill?: boolean  // Auto-fill related fields when lookup succeeds
  }
  ref_record_id?: number | string
}

const DATA_SIZES = [
  { value: 'short', labelKey: 'formDesigner.sizeShort', max: 50 },
  { value: 'medium', labelKey: 'formDesigner.sizeMedium', max: 255 },
  { value: 'long', labelKey: 'formDesigner.sizeLong', max: 1000 },
]

const DISPLAY_SIZES = [
  { value: 'full', labelKey: 'formDesigner.sizeFull' },
  { value: 'half', labelKey: 'formDesigner.sizeHalf' },
  { value: 'third', labelKey: 'formDesigner.sizeThird' },
  { value: 'quarter', labelKey: 'formDesigner.sizeQuarter' },
]

interface FormSchema {
  type: 'object'
  properties: Record<string, FormField>
  required: string[]
  columns?: number
}

interface LibraryField {
  id: number
  key: string
  label: string
  field_type: string
  options: any[]
  validation_rules: Record<string, any>
  help_text: string
}

interface FormTemplate {
  id: number
  name: string
  description?: string
  category?: string
  schema: any
}

interface Form {
  id: number
  name: string
  description: string
  schema: FormSchema
  version: number
  environment: string
  is_published: boolean
  is_active: boolean
}

const FIELD_TYPES = [
  { value: 'string', labelKey: 'formDesigner.typeString' },
  { value: 'number', labelKey: 'formDesigner.typeNumber' },
  { value: 'currency', labelKey: 'formDesigner.typeCurrency' },
  { value: 'integer', labelKey: 'formDesigner.typeInteger' },
  { value: 'boolean', labelKey: 'formDesigner.typeBoolean' },
  { value: 'email', labelKey: 'formDesigner.typeEmail' },
  { value: 'date', labelKey: 'formDesigner.typeDate' },
  { value: 'date-time', labelKey: 'formDesigner.typeDateTime' },
  { value: 'textarea', labelKey: 'formDesigner.typeTextarea' },
  { value: 'select', labelKey: 'formDesigner.typeSelect' },
  { value: 'file', labelKey: 'formDesigner.typeFile' },
  { value: 'lookup', labelKey: 'formDesigner.typeLookup' },
  { value: 'info', labelKey: 'formDesigner.typeInfo' },
]

const ConditionJsonEditor: React.FC<{
  label: string
  placeholder: string
  invalidText: string
  value: { field: string; operator: string; value?: any } | null | undefined
  onChange: (value: { field: string; operator: string; value?: any } | undefined) => void
}> = ({ label, placeholder, invalidText, value, onChange }) => {
  const [draft, setDraft] = useState(value ? JSON.stringify(value) : '')
  const [invalid, setInvalid] = useState(false)

  useEffect(() => {
    setDraft(value ? JSON.stringify(value) : '')
    setInvalid(false)
  }, [value])

  const handleChange = (text: string) => {
    setDraft(text)
    if (!text.trim()) {
      setInvalid(false)
      onChange(undefined)
      return
    }
    try {
      const parsed = JSON.parse(text)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed) && typeof parsed.field === 'string' && typeof parsed.operator === 'string') {
        setInvalid(false)
        onChange(parsed)
      } else {
        setInvalid(true)
      }
    } catch {
      setInvalid(true)
    }
  }

  return (
    <div className="form-group" style={{ marginBottom: 0 }}>
      <label className="form-label" style={{ fontSize: '0.75rem' }}>{label}</label>
      <textarea
        className="form-textarea"
        rows={2}
        value={draft}
        placeholder={placeholder}
        onChange={(e) => handleChange(e.target.value)}
        style={{ fontFamily: 'monospace', fontSize: '0.75rem' }}
      />
      {invalid && <small style={{ color: '#e74c3c', fontSize: '0.7rem' }}>{invalidText}</small>}
    </div>
  )
}

export const FormDesigner: React.FC = () => {
  const { user } = useAuth()
  const { t } = useTranslation()
  const canDevelop = hasRole(user, 'admin', 'developer')
  const [searchParams, setSearchParams] = useSearchParams()
  const [forms, setForms] = useState<Form[]>([])
  const [selectedForm, setSelectedForm] = useState<Form | null>(null)
  const showEditor = searchParams.has('editing')
  const [view, setView] = useState<'editor' | 'preview'>('editor')
  const [newForm, setNewForm] = useState({ name: '', description: '' })
  const [fields, setFields] = useState<FormField[]>([])
  const [, setSchema] = useState<FormSchema>({ type: 'object', properties: {}, required: [], columns: 1 })
  const [error, setError] = useState('')
  const [successMessage, setSuccessMessage] = useState('')
  const [showAiDialog, setShowAiDialog] = useState(false)
  const [aiDescription, setAiDescription] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  // AI field suggestions for existing form
  const [showAiSuggest, setShowAiSuggest] = useState(false)
  const [aiSuggestPrompt, setAiSuggestPrompt] = useState('')
  const [aiSuggestedFields, setAiSuggestedFields] = useState<FormField[]>([])
  const [aiSuggestLoading, setAiSuggestLoading] = useState(false)
  const [dragIndex, setDragIndex] = useState<number | null>(null)
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null)
  const [formColumns, setFormColumns] = useState<1 | 2 | 3 | 4>(1)
  const [formSearch, setFormSearch] = useState('')
  const [formStatusFilter, setFormStatusFilter] = useState('active')
  const [showLibraryPicker, setShowLibraryPicker] = useState(false)
  const [libraryFields, setLibraryFields] = useState<LibraryField[]>([])
  const [librarySearch, setLibrarySearch] = useState('')
  const [templates, setTemplates] = useState<FormTemplate[]>([])
  const [showSaveTemplate, setShowSaveTemplate] = useState(false)
  const [templateName, setTemplateName] = useState('')
  const [templateCategory, setTemplateCategory] = useState('general')
  const [formPromoteEnv, setFormPromoteEnv] = useState('production')
  const [formPromoteMessage, setFormPromoteMessage] = useState('')
  const queryClient = useQueryClient()
  const saveTemplateDialogRef = useDialogA11y(() => setShowSaveTemplate(false))
  const libraryPickerDialogRef = useDialogA11y(() => setShowLibraryPicker(false))

  const { data: formsData } = useQuery({
    queryKey: ['forms', formStatusFilter],
    queryFn: async () => {
      const params: any = {}
      if (formStatusFilter === '' || formStatusFilter === 'deactivated') {
        params.include_inactive = true
      }
      const response = await api.get(`/forms`, {
        params,
      })
      const d = response.data as any
      return (d.items || d) as Form[]
    }
  })

  useEffect(() => {
    if (formsData) {
      setForms(formsData)
    }
  }, [formsData])

  const { data: templatesData } = useQuery({
    queryKey: ['form-templates'],
    queryFn: async () => listItems<FormTemplate>((await formsApi.listTemplates()).data),
  })

  useEffect(() => {
    if (templatesData) setTemplates(templatesData)
  }, [templatesData])

  const saveTemplateMutation = useMutation({
    mutationFn: async () => {
      if (!selectedForm) throw new Error(t('formDesigner.saveBeforeTemplate'))
      return formsApi.saveTemplate(selectedForm.id, templateName.trim(), templateCategory.trim() || 'general')
    },
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['form-templates'] })
      setShowSaveTemplate(false)
      setTemplateName('')
      setSuccessMessage(t('formDesigner.savedTemplate', { name: res.data?.name || templateName }))
      setError('')
    },
    onError: (err: any) => setError(err.response?.data?.detail || err.message || t('formDesigner.saveTemplateFailed')),
  })

  const promoteFormMutation = useMutation({
    mutationFn: (targetEnv: string) => promotionApi.promoteForm(selectedForm!.id, targetEnv),
    onSuccess: (res) => {
      const d = res.data
      if (d.success) {
        setFormPromoteMessage(d.message || t('formDesigner.promotedTo', { env: d.environment || formPromoteEnv }))
        queryClient.invalidateQueries({ queryKey: ['forms'] })
      } else {
        const issues = d.issues || [d.error || t('formDesigner.promotionBlockedFallback')]
        setFormPromoteMessage(t('formDesigner.promotionBlocked', { issues: issues.join('; ') }))
      }
    },
    onError: (err: any) => setFormPromoteMessage(t('formDesigner.promotionFailed', { detail: err.response?.data?.detail || err.message })),
  })

  const applyTemplate = (template: FormTemplate) => {
    resetEditor()
    const tplSchema = template.schema || { type: 'object', properties: {}, required: [] }
    const props = tplSchema.properties || {}
    const loadedFields: FormField[] = Object.entries(props).map(([key, field]) => ({
      ...(field as any),
      name: key,
      data_size: (field as any).data_size || 'medium',
      display_size: (field as any).display_size || 'full',
      column: (field as any).column ?? 0,
      source: (field as any).source || 'form',
    }))
    setNewForm({ name: t('formDesigner.templateCopyName', { name: template.name }), description: template.description || '' })
    setFields(loadedFields)
    setSchema(tplSchema)
    setFormColumns((tplSchema.columns ?? 1) as 1 | 2 | 3 | 4)
    setSearchParams({ editing: '1' })
    setSuccessMessage(t('formDesigner.templateLoaded', { name: template.name }))
  }

  useEffect(() => {
    if (!showEditor) {
      resetEditor()
    }
  }, [showEditor])

  // Auto-load form from URL params (?editing=1&id=N or ?preview=N)
  useEffect(() => {
    const editId = searchParams.get('id')
    const previewId = searchParams.get('preview')
    if (!forms.length || !editId && !previewId) return

    const targetId = previewId ? parseInt(previewId) : editId ? parseInt(editId) : NaN
    if (isNaN(targetId)) return

    const form = forms.find(f => f.id === targetId)
    if (!form) return

    if (previewId) {
      // Preview mode: load form, show preview view
      setSelectedForm(form)
      setNewForm({ name: form.name, description: form.description })
      setSearchParams({ editing: '1', id: String(targetId) })
      const props = form.schema?.properties || {}
      const loadedFields: FormField[] = Object.entries(props).map(([key, field]) => ({
        ...field as FormField,
        name: key,
        data_size: (field as any).data_size || 'medium',
        display_size: (field as any).display_size || 'full',
        column: (field as any).column ?? 0,
        source: (field as any).source || 'form',
      }))
      setFields(loadedFields)
      setSchema(form.schema || { type: 'object', properties: {}, required: [] })
      setFormColumns((form.schema?.columns ?? 1) as 1 | 2 | 3 | 4)
      setView('preview')
    } else if (editId && showEditor) {
      // Edit mode: load form for editing
      loadFormForEdit(form)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- run once when forms finish loading
  }, [forms.length])

  const { data: tableSchemas } = useQuery({
    queryKey: ['data-tables'],
    queryFn: async () => {
      const res = await dataQueryApi.listTables()
      return (res.data.tables || res.data) as Array<{ table: string; display_name: string; native_columns: Array<{ name: string; type: string }> }>
    }
  })

  const createFormMutation = useMutation({
    mutationFn: async (data: { name: string; description: string; schema: FormSchema }) => {
      return api.post(`/forms`, null, {
        params: {
          name: data.name,
          description: data.description,
          schema: JSON.stringify(data.schema)
        },
      })
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['forms'] })
      setSearchParams({})
      setNewForm({ name: '', description: '' })
      resetEditor()
      setError('')
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('formDesigner.createFormFailed'))
    }
  })

  const updateFormMutation = useMutation({
    mutationFn: async ({ id, data }: { id: number; data: any }) => {
      return api.put(`/forms/${id}`, null, {
        params: data,
      })
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['forms'] })
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('formDesigner.updateFormFailed'))
    }
  })

  const deleteFormMutation = useMutation({
    mutationFn: async (id: number) => {
      return api.delete(`/forms/${id}`)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['forms'] })
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('formDesigner.deactivateFormFailed'))
    }
  })

  const resetEditor = () => {
    setFields([])
    setSchema({ type: 'object', properties: {}, required: [], columns: 1 })
    setNewForm({ name: '', description: '' })
    setSelectedForm(null)
    setView('editor')
    setFormColumns(1)
    setError('')
    setSuccessMessage('')
  }

  const loadFormForEdit = async (form: Form) => {
    setSelectedForm(form)
    setNewForm({ name: form.name, description: form.description })
    setSearchParams({ editing: '1', id: String(form.id) })
    setError('')
    setSuccessMessage('')
    try {
      const response = await api.get(`/forms/${form.id}`)
      const fullForm: Form = response.data
      const props = fullForm.schema?.properties || {}
      const loadedFields: FormField[] = Object.entries(props).map(([key, field]) => ({
        ...field as FormField,
        name: key,
        data_size: (field as any).data_size || 'medium',
        display_size: (field as any).display_size || 'full',
        column: (field as any).column ?? 0,
        source: (field as any).source || 'form',
        ref_table: (field as any).ref_table || '',
        ref_column: (field as any).ref_column || ''
      }))
      setFields(loadedFields)
      setSchema(fullForm.schema || { type: 'object', properties: {}, required: [] })
      setFormColumns((fullForm.schema?.columns ?? 1) as 1 | 2 | 3 | 4)
    } catch (err: any) {
      setError(t('formDesigner.loadFormFailed', { detail: err.response?.data?.detail || err.message }))
    }
  }

  const handleAiGenerate = async () => {
    if (!aiDescription.trim()) return
    setAiLoading(true)
    try {
      const response = await api.post(`/ai/generate-form`, null, {
        params: { description: aiDescription },
      })
      const result = response.data
      if (result.success && result.schema?.properties) {
        const props = result.schema.properties as Record<string, FormField>
        const newFields: FormField[] = Object.entries(props).map(([key, field]) => ({
          ...field as FormField,
          name: key,
          data_size: (field as any).data_size || 'medium',
          display_size: (field as any).display_size || 'full',
          column: (field as any).column ?? 0
        }))
        setFields(newFields)
        setSchema(result.schema)
        setError('')
      } else {
        setError(t('formDesigner.aiEmptySchema'))
      }
      setShowAiDialog(false)
      setAiDescription('')
    } catch (err: any) {
      setError(err.response?.data?.detail || t('formDesigner.aiGenerateFailed'))
    } finally {
      setAiLoading(false)
    }
  }

  const handleAiSuggestFields = async () => {
    if (!aiSuggestPrompt.trim()) return
    setAiSuggestLoading(true)
    try {
      const response = await api.post(`/ai/assist-form`, {
        action: 'suggest_fields',
        description: aiSuggestPrompt,
      })
      const result = response.data.result
      if (result?.fields) {
        setAiSuggestedFields(result.fields)
      } else if (result?.properties) {
        const props = result.properties as Record<string, FormField>
        const newFields: FormField[] = Object.entries(props).map(([key, field]) => ({
          ...field as FormField,
          name: key,
          data_size: (field as any).data_size || 'medium',
          display_size: (field as any).display_size || 'full',
          column: (field as any).column ?? 0,
        }))
        setAiSuggestedFields(newFields)
      }
    } catch (err: any) {
      setError(err.response?.data?.detail || t('formDesigner.aiSuggestFailed'))
    } finally {
      setAiSuggestLoading(false)
    }
  }

  const handleAddField = () => {
    const newField: FormField = {
      name: `field_${fields.length + 1}`,
      type: 'string',
      title: t('formDesigner.defaultFieldTitle', { number: fields.length + 1 }),
      required: false,
      data_size: 'medium',
      display_size: 'full',
      column: 0,
      source: 'form'
    }
    setFields([...fields, newField])
  }

  // C3: Library field picker
  const fetchLibraryFields = async () => {
    try {
      const response = await api.get(`/field-library/`, {
        params: { is_active: true }
      })
      const data = response.data
      setLibraryFields(data.items || data)
    } catch (err) {
      console.error('Failed to fetch library fields:', err)
    }
  }

  const handleAddFromLibrary = (libField: LibraryField) => {
    const newField: FormField = {
      name: libField.key,
      type: libField.field_type as any,
      title: libField.label,
      required: false,
      data_size: 'medium',
      display_size: 'full',
      column: 0,
      source: 'library',
      field_def_id: libField.id,
      validation: libField.validation_rules || {}
    }
    if (libField.options && libField.options.length > 0) {
      newField.options = libField.options.map((opt: any) => typeof opt === 'string' ? opt : opt.value || opt.label || String(opt))
    }
    setFields([...fields, newField])
    setShowLibraryPicker(false)
    setLibrarySearch('')
  }

  useEffect(() => {
    if (showLibraryPicker) {
      fetchLibraryFields()
    }
  }, [showLibraryPicker])

  const handleUpdateField = (index: number, updates: Partial<FormField>) => {
    const updated = [...fields]
    updated[index] = { ...updated[index], ...updates }
    setFields(updated)
  }

  const handleRemoveField = (index: number) => {
    setFields(fields.filter((_, i) => i !== index))
  }

  const updateFieldOption = (index: number, optIndex: number, value: string) => {
    const updated = [...fields]
    const options = [...(updated[index].options || [])]
    options[optIndex] = value
    updated[index] = { ...updated[index], options }
    setFields(updated)
  }

  const addFieldOption = (index: number) => {
    const updated = [...fields]
    const options = [...(updated[index].options || []), t('formDesigner.defaultOption', { number: (updated[index].options || []).length + 1 })]
    updated[index] = { ...updated[index], options }
    setFields(updated)
  }

  const removeFieldOption = (index: number, optIndex: number) => {
    const updated = [...fields]
    const options = (updated[index].options || []).filter((_, oi) => oi !== optIndex)
    updated[index] = { ...updated[index], options }
    setFields(updated)
  }

  const handleMoveField = (from: number, to: number) => {
    if (to < 0 || to >= fields.length) return
    const updated = [...fields]
    const [moved] = updated.splice(from, 1)
    updated.splice(to, 0, moved)
    setFields(updated)
  }

  const handleSaveSchema = () => {
    const properties: Record<string, FormField> = {}
    const required: string[] = []
    fields.forEach(field => {
      properties[field.name] = field
      if (field.required) {
        required.push(field.name)
      }
    })
    setSchema({ type: 'object', properties, required, columns: formColumns })
  }

  const buildSchema = (): FormSchema => {
    const properties: Record<string, FormField> = {}
    const required: string[] = []
    fields.forEach(field => {
      properties[field.name] = field
      if (field.required) {
        required.push(field.name)
      }
    })
    return { type: 'object', properties, required, columns: formColumns }
  }

  const handlePublish = async () => {
    if (!selectedForm) return
    try {
      await updateFormMutation.mutateAsync({
        id: selectedForm.id,
        data: { is_published: true }
      })
      setSelectedForm({ ...selectedForm, is_published: true })
      setSuccessMessage(t('formDesigner.formPublished'))
      setError('')
    } catch {
      // error message handled by mutation
    }
  }

  const handleUnpublish = async () => {
    if (!selectedForm) return
    try {
      await updateFormMutation.mutateAsync({
        id: selectedForm.id,
        data: { is_published: false }
      })
      setSelectedForm({ ...selectedForm, is_published: false })
      setSuccessMessage(t('formDesigner.formUnpublished'))
      setError('')
    } catch {
      // error message handled by mutation
    }
  }

  const handleSave = () => {
    const finalSchema = buildSchema()
    if (selectedForm) {
      updateFormMutation.mutate(
        { id: selectedForm.id, data: { name: newForm.name, description: newForm.description, schema: JSON.stringify(finalSchema) } },
        {
          onSuccess: () => {
            queryClient.invalidateQueries({ queryKey: ['forms'] })
            setSuccessMessage(t('formDesigner.changesSaved'))
            setError('')
          }
        }
      )
    } else {
      createFormMutation.mutate({
        name: newForm.name,
        description: newForm.description,
        schema: finalSchema
      })
    }
  }

  const renderPreview = () => {
    const renderField = (field: FormField) => (
      <div className="form-group" style={{ marginBottom: '1rem' }}>
        {field.type === 'info' ? (
          <div style={{
            textAlign: field.text_align || 'left',
            padding: '1rem',
            background: 'var(--surface-alt)',
            borderRadius: '6px',
            border: '1px solid #e9ecef',
            color: '#495057',
            fontSize: '0.95rem',
            lineHeight: 1.6
          }}>
            {field.content || field.title || t('formDesigner.infoTextFallback')}
          </div>
        ) : (
          <>
        <label className="form-label">
          {field.title || field.name}
          {field.required && <span style={{ color: '#e74c3c', marginLeft: '0.25rem' }}>*</span>}
        </label>
        {field.type === 'textarea' ? (
          <textarea className="form-textarea" placeholder={field.title} rows={3} />
        ) : field.type === 'boolean' ? (
          <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <input type="checkbox" /> {field.title}
          </label>
        ) : field.type === 'select' ? (
          <select className="form-select">
            <option value="">{t('formDesigner.selectPlaceholder')}</option>
            {(field.options || []).map((opt, j) => (
              <option key={j} value={opt}>{opt}</option>
            ))}
          </select>
        ) : field.type === 'currency' ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <span style={{ fontWeight: 600 }}>{field.currency || 'USD'}</span>
            <input type="number" step="0.01" className="form-input" placeholder={field.title} />
          </div>
        ) : field.type === 'number' || field.type === 'integer' ? (
          <input type="number" className="form-input" placeholder={field.title} />
        ) : field.type === 'email' ? (
          <input type="email" className="form-input" placeholder={field.title} />
        ) : field.type === 'date' ? (
          <input type="date" className="form-input" />
        ) : field.type === 'date-time' ? (
          <input type="datetime-local" className="form-input" />
        ) : field.type === 'file' ? (
          <input type="file" className="form-input" />
        ) : (
          <input type="text" className="form-input" placeholder={field.title} />
        )}
        {field.description && (
          <small style={{ color: '#666' }}>{field.description}</small>
        )}
          </>
        )}
      </div>
    )

    const getPreviewColSpan = (field: FormField) => {
      const ds = field.display_size
      if (!ds || ds === 'quarter') return 1
      if (ds === 'half') return Math.max(1, Math.floor(formColumns / 2))
      if (ds === 'third') return Math.max(1, Math.ceil(formColumns / 3))
      if (ds === 'full') return formColumns
      return 1
    }

    const renderColumnGroup = (groupFields: FormField[], startIdx: number) => {
      // Sort by column index for display order
      const sorted = [...groupFields].sort((a, b) => (a.column ?? 0) - (b.column ?? 0))
      return (
        <div key={startIdx} style={{
          display: 'grid',
          gridTemplateColumns: `repeat(${formColumns}, 1fr)`,
          gap: '1rem',
          marginBottom: '1rem',
        }}>
          {sorted.map((f) => {
            const gi = fields.indexOf(f)
            return (
              <div key={gi} style={{ gridColumn: `span ${Math.min(getPreviewColSpan(f), formColumns)}` }}>
                {renderField(f)}
              </div>
            )
          })}
        </div>
      )
    }

    const renderColumnLayout = () => {
      const groups: { fields: FormField[]; startIdx: number }[] = []
      let currentGroup: FormField[] = []
      let startIdx = 0
      fields.forEach((f, i) => {
        const isFull = f.type === 'info' || f.display_size === 'full'
        if (isFull && currentGroup.length > 0) {
          groups.push({ fields: currentGroup, startIdx })
          currentGroup = []
        }
        if (isFull) {
          groups.push({ fields: [f], startIdx: i })
        } else {
          if (currentGroup.length === 0) startIdx = i
          currentGroup.push(f)
        }
      })
      if (currentGroup.length > 0) groups.push({ fields: currentGroup, startIdx })
      return groups.map(g =>
        g.fields.length === 1 && (g.fields[0].type === 'info' || g.fields[0].display_size === 'full')
          ? <div key={g.startIdx}>{renderField(g.fields[0])}</div>
          : renderColumnGroup(g.fields, g.startIdx)
      )
    }

    return (
      <div className="card">
        <h3 className="card-title">{t('formDesigner.previewTitle', { name: newForm.name || t('formDesigner.unnamed') })}</h3>
        {fields.length === 0 ? (
          <p style={{ color: '#999' }}>{t('formDesigner.noFieldsYet')}</p>
        ) : formColumns === 1 ? (
          fields.map((field, i) => <div key={i}>{renderField(field)}</div>)
        ) : (
          renderColumnLayout()
        )}
        {fields.length > 0 && (
          <div style={{ padding: '0.5rem 0' }}>
            <button className="btn btn-primary" disabled>{t('formDesigner.submitPreview')}</button>
          </div>
        )}
      </div>
    )
  }

  return (
    <div>
      {error && <div className="error" style={{ marginBottom: '1rem' }}>{error}</div>}
      {successMessage && <div className="success" style={{ marginBottom: '1rem' }}>{successMessage}</div>}

      {showAiDialog && (
        <div className="card" style={{ marginBottom: '1rem', border: '2px solid #9b59b6' }}>
          <h3 className="card-title">{t('formDesigner.aiFormGenerator')}</h3>
          <p style={{ color: '#666', marginBottom: '0.5rem' }}>
            {t('formDesigner.aiFormHint')}
          </p>
          <textarea
            className="form-textarea"
            value={aiDescription}
            onChange={(e) => setAiDescription(e.target.value)}
            placeholder={t('formDesigner.aiFormPlaceholder')}
            rows={3}
          />
          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.5rem' }}>
            <button className="btn btn-primary" onClick={handleAiGenerate} disabled={aiLoading || !aiDescription.trim()}>
              {aiLoading ? t('formDesigner.generating') : t('formDesigner.generateFields')}
            </button>
            <button className="btn btn-secondary" onClick={() => { setShowAiDialog(false); setAiDescription('') }}>
              {t('formDesigner.cancel')}
            </button>
          </div>
        </div>
      )}

      <div className="card-header">
        <h2>{t('formDesigner.title')}</h2>
        <p style={{ color: '#7f8c8d', fontSize: '0.9rem', margin: '0.25rem 0 1rem' }}>
          {t('formDesigner.subtitle')}
        </p>
        {canDevelop && (
          <div style={{ display: 'flex', gap: '0.5rem' }}>
            <button className="btn btn-secondary" onClick={() => { setShowAiDialog(true) }}>
              {t('formDesigner.aiAssist')}
            </button>
            <button className="btn btn-primary" onClick={() => { if (showEditor) { setSearchParams({}) } else { setSearchParams({ editing: '1' }); resetEditor() } }}>
              {showEditor ? t('formDesigner.cancel') : t('formDesigner.newForm')}
            </button>
          </div>
        )}
      </div>

      {showEditor && (
        <div className="card" style={{ border: selectedForm ? '3px solid #27ae60' : '3px solid #3498db' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
            <h3 className="card-title" style={{ margin: 0 }}>
              {selectedForm ? t('formDesigner.editForm', { name: selectedForm.name }) : t('formDesigner.createNewForm')}
              {selectedForm && (
                <span className={`badge ${selectedForm.is_published ? 'badge-success' : 'badge-warning'}`} style={{ marginLeft: '0.75rem' }}>
                  {selectedForm.is_published ? t('formDesigner.published') : t('formDesigner.draft')}
                </span>
              )}
            </h3>
            <div className="btn-group" style={{ display: 'flex', gap: '0.25rem' }}>
              <button
                className={`btn btn-sm ${view === 'editor' ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setView('editor')}
              >
                {t('formDesigner.editor')}
              </button>
              <button
                className={`btn btn-sm ${view === 'preview' ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setView('preview')}
              >
                {t('formDesigner.preview')}
              </button>
              <span style={{ width: 1, background: '#ddd', margin: '0 0.25rem' }} />
              <button
                className={`btn btn-sm ${formColumns === 1 ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setFormColumns(1)}
                title={t('formDesigner.col1Title')}
              >
                {t('formDesigner.col1')}
              </button>
              <button
                className={`btn btn-sm ${formColumns === 2 ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setFormColumns(2)}
                title={t('formDesigner.col2Title')}
              >
                {t('formDesigner.col2')}
              </button>
              <button
                className={`btn btn-sm ${formColumns === 3 ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setFormColumns(3)}
                title={t('formDesigner.col3Title')}
              >
                {t('formDesigner.col3')}
              </button>
              <button
                className={`btn btn-sm ${formColumns === 4 ? 'btn-primary' : 'btn-secondary'}`}
                onClick={() => setFormColumns(4)}
                title={t('formDesigner.col4Title')}
              >
                {t('formDesigner.col4')}
              </button>
            </div>
          </div>

          {view === 'preview' ? (
            renderPreview()
          ) : (
            <>
              <div className="form-group">
                <label className="form-label">{t('formDesigner.formName')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={newForm.name}
                  onChange={(e) => setNewForm({...newForm, name: e.target.value})}
                  required
                />
              </div>
              <div className="form-group">
                <label className="form-label">{t('formDesigner.description')}</label>
                <textarea
                  className="form-textarea"
                  value={newForm.description}
                  onChange={(e) => setNewForm({...newForm, description: e.target.value})}
                />
              </div>

              <h4 style={{ marginTop: '1.5rem', marginBottom: '1rem' }}>
                {t('formDesigner.fieldsCount', { count: fields.length })}
              </h4>

              {/* AI Suggest Fields Panel */}
              {canDevelop && (
                <div style={{ marginBottom: '1rem' }}>
                  {!showAiSuggest ? (
                    <button className="btn btn-sm btn-secondary" onClick={() => setShowAiSuggest(true)}>
                      {t('formDesigner.aiSuggestFields')}
                    </button>
                  ) : (
                    <div style={{ padding: '0.75rem', background: '#fef9e7', borderRadius: '6px', border: '1px solid #f9e79f' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
                        <strong>{t('formDesigner.aiSuggestFields')}</strong>
                        <button className="btn btn-sm btn-secondary" onClick={() => { setShowAiSuggest(false); setAiSuggestedFields([]) }}>✕</button>
                      </div>
                      <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.5rem' }}>
                        <input
                          className="form-input"
                          type="text"
                          value={aiSuggestPrompt}
                          onChange={(e) => setAiSuggestPrompt(e.target.value)}
                          placeholder={t('formDesigner.aiSuggestPlaceholder')}
                          style={{ flex: 1 }}
                        />
                        <button
                          className="btn btn-warning btn-sm"
                          onClick={handleAiSuggestFields}
                          disabled={aiSuggestLoading || !aiSuggestPrompt.trim()}
                        >
                          {aiSuggestLoading ? '...' : t('formDesigner.suggest')}
                        </button>
                      </div>
                      {aiSuggestedFields.length > 0 && (
                        <div>
                          <p style={{ fontSize: '0.85rem', color: '#666', marginBottom: '0.5rem' }}>{t('formDesigner.suggestedFields')}</p>
                          {aiSuggestedFields.map((f, i) => (
                            <div key={i} style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', padding: '0.35rem 0', borderBottom: '1px solid #eee' }}>
                              <button className="btn btn-sm btn-success" onClick={() => { setFields([...fields, { ...f, name: f.name + '_' + (Date.now()) }]); setAiSuggestedFields(aiSuggestedFields.filter((_, idx) => idx !== i)) }}>+</button>
                              <span style={{ flex: 1, fontSize: '0.85rem' }}><strong>{f.title || f.name}</strong> ({f.type}){f.required ? ' *' : ''}</span>
                              {f.description && <span style={{ fontSize: '0.75rem', color: '#999' }}>{f.description}</span>}
                              <button className="btn btn-sm btn-danger" onClick={() => setAiSuggestedFields(aiSuggestedFields.filter((_, idx) => idx !== i))}>✕</button>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}

              {fields.map((field, index) => (
                <div
                    key={index}
                    className="card"
                    style={{
                      marginBottom: '0.5rem',
                      opacity: dragIndex === index ? 0.4 : 1,
                      border: field.source === 'reference' ? '2px solid #9b59b6' : (dragOverIndex === index && dragIndex !== null && dragOverIndex !== dragIndex ? '2px dashed #3498db' : '1px solid #ddd')
                    }}
                  draggable
                  onDragStart={(e) => { e.dataTransfer.setData('text/plain', String(index)); setDragIndex(index) }}
                  onDragOver={(e) => { e.preventDefault(); setDragOverIndex(index) }}
                  onDrop={(e) => { const from = Number(e.dataTransfer.getData('text/plain')); if (!isNaN(from)) { handleMoveField(from, index) }; setDragIndex(null); setDragOverIndex(null) }}
                  onDragEnd={() => { setDragIndex(null); setDragOverIndex(null) }}
                  >
                    <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'flex-end', marginBottom: '0.5rem' }}>
                      <span style={{ cursor: 'grab', color: '#999', fontSize: '1.2rem', paddingBottom: '0.5rem' }} title={t('formDesigner.dragToReorder')}>⋮⋮</span>
                      <div style={{ flex: 1 }}>
                        <label className="form-label" style={{ fontSize: '0.75rem' }}>{t('formDesigner.fieldName')}</label>
                        <input
                          type="text"
                          className="form-input"
                          value={field.name}
                          onChange={(e) => handleUpdateField(index, { name: e.target.value })}
                        />
                      </div>
                      <div style={{ flex: 2 }}>
                        <label className="form-label" style={{ fontSize: '0.75rem' }}>{t('formDesigner.displayTitle')}</label>
                        <input
                          type="text"
                          className="form-input"
                          value={field.title}
                          onChange={(e) => handleUpdateField(index, { title: e.target.value })}
                        />
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                      <select
                        className="form-select"
                        value={field.source || 'form'}
                        onChange={(e) => handleUpdateField(index, { source: e.target.value as 'form' | 'reference', ref_table: '', ref_column: '' })}
                        style={{ flex: 1 }}
                      >
                        <option value="form">{t('formDesigner.newField')}</option>
                        <option value="reference">{t('formDesigner.referenceExisting')}</option>
                      </select>
                      {field.source === 'reference' && (
                        <>
                          <select
                            className="form-select"
                            value={field.ref_table || ''}
                            onChange={(e) => handleUpdateField(index, { ref_table: e.target.value, ref_column: '' })}
                            style={{ flex: 1 }}
                          >
                            <option value="">{t('formDesigner.selectTable')}</option>
                            {tableSchemas?.map(t => (
                              <option key={t.table} value={t.table}>{t.display_name}</option>
                            ))}
                          </select>
                          <select
                            className="form-select"
                            value={field.ref_column || ''}
                            onChange={(e) => handleUpdateField(index, { ref_column: e.target.value })}
                            style={{ flex: 1 }}
                            disabled={!field.ref_table}
                          >
                            <option value="">{t('formDesigner.selectColumn')}</option>
                            {field.ref_table && tableSchemas?.find(t => t.table === field.ref_table)?.native_columns.map(c => (
                              <option key={c.name} value={c.name}>{c.name} ({c.type})</option>
                            ))}
                          </select>
                          <small style={{ display: 'block', color: '#7f8c8d', fontSize: '0.7rem', marginTop: '0.25rem' }}>
                            {t('formDesigner.recordIdHint')}
                          </small>
                        </>
                      )}
                      {field.source === 'form' && (
                        <select
                          className="form-select"
                          value={field.type}
                          onChange={(e) => {
                            const newType = e.target.value as any
                            const updates: Partial<FormField> = { type: newType }
                            if (newType === 'lookup' && !field.lookup_config) {
                              updates.lookup_config = {
                                target_type: 'users',
                                search_field: 'username',
                                display_field: 'full_name',
                                auto_fill: false,
                                result_fields: []
                              }
                            }
                            handleUpdateField(index, updates)
                          }}
                          style={{ flex: 1 }}
                        >
                          {FIELD_TYPES.map(ft => <option key={ft.value} value={ft.value}>{t(ft.labelKey)}</option>)}
                        </select>
                      )}
                      
                      {field.type === 'currency' && (
                        <div style={{ marginTop: '0.5rem', flex: 1 }}>
                          <label className="form-label" style={{ fontSize: '0.75rem' }}>{t('formDesigner.currencyCode')}</label>
                          <input
                            type="text"
                            className="form-input"
                            value={field.currency || ''}
                            onChange={(e) => handleUpdateField(index, { currency: e.target.value.toUpperCase() })}
                            placeholder={t('formDesigner.currencyCodePlaceholder')}
                          />
                        </div>
                      )}

                      {/* Lookup configuration */}
                      {field.type === 'lookup' && field.lookup_config && (
                        <div style={{ marginTop: '0.5rem', padding: '0.75rem', backgroundColor: 'var(--surface-alt)', borderRadius: '4px', gridColumn: '1 / -1' }}>
                          <h5 style={{ margin: '0 0 0.5rem', fontSize: '0.9rem' }}>{t('formDesigner.lookupConfig')}</h5>

                          {field.lookup_config.target_type === 'ci_items' && (
                            <div className="form-group" style={{ marginBottom: '0.5rem' }}>
                              <label className="form-label" style={{ fontSize: '0.75rem' }}>{t('formDesigner.ciTypeKey')}</label>
                              <input
                                type="text"
                                className="form-input"
                                value={field.lookup_config.ci_type_key || ''}
                                onChange={(e) => handleUpdateField(index, {
                                  lookup_config: { ...field.lookup_config, ci_type_key: e.target.value }
                                })}
                                placeholder={t('formDesigner.ciTypeKeyPlaceholder')}
                              />
                            </div>
                          )}
                          
                          <div className="grid grid-2" style={{ marginBottom: '0.5rem' }}>
                            <div className="form-group" style={{ marginBottom: 0 }}>
                              <label className="form-label" style={{ fontSize: '0.75rem' }}>{t('formDesigner.searchTarget')}</label>
                              <select
                                className="form-input"
                                value={field.lookup_config.target_type}
                                onChange={(e) => handleUpdateField(index, { 
                                  lookup_config: { ...field.lookup_config, target_type: e.target.value as any }
                                })}
                              >
                                <option value="users">{t('formDesigner.targetUsers')}</option>
                                <option value="ci_items">{t('formDesigner.targetCiItems')}</option>
                                <option value="custom">{t('formDesigner.targetCustom')}</option>
                              </select>
                            </div>
                            
                            <div className="form-group" style={{ marginBottom: 0 }}>
                              <label className="form-label" style={{ fontSize: '0.75rem' }}>{t('formDesigner.searchField')}</label>
                              <input
                                type="text"
                                className="form-input"
                                value={field.lookup_config.search_field}
                                onChange={(e) => handleUpdateField(index, { 
                                  lookup_config: { ...field.lookup_config, search_field: e.target.value }
                                })}
                                placeholder={t('formDesigner.searchFieldPlaceholder')}
                              />
                            </div>
                          </div>
                          
                          <div className="grid grid-2" style={{ marginBottom: '0.5rem' }}>
                            <div className="form-group" style={{ marginBottom: 0 }}>
                              <label className="form-label" style={{ fontSize: '0.75rem' }}>{t('formDesigner.displayField')}</label>
                              <input
                                type="text"
                                className="form-input"
                                value={field.lookup_config.display_field}
                                onChange={(e) => handleUpdateField(index, { 
                                  lookup_config: { ...field.lookup_config, display_field: e.target.value }
                                })}
                                placeholder={t('formDesigner.displayFieldPlaceholder')}
                              />
                            </div>
                            
                            <div className="form-group" style={{ marginBottom: 0 }}>
                              <label style={{ display: 'flex', alignItems: 'center', gap: '0.25rem', fontSize: '0.75rem' }}>
                                <input
                                  type="checkbox"
                                  checked={field.lookup_config.auto_fill || false}
                                  onChange={(e) => handleUpdateField(index, { 
                                    lookup_config: { ...field.lookup_config, auto_fill: e.target.checked }
                                  })}
                                />
                                {t('formDesigner.autoFill')}
                              </label>
                            </div>
                          </div>
                          
                          <div className="form-group" style={{ marginBottom: 0 }}>
                            <label className="form-label" style={{ fontSize: '0.75rem' }}>{t('formDesigner.resultFields')}</label>
                            <input
                              type="text"
                              className="form-input"
                              value={(field.lookup_config.result_fields || []).join(', ')}
                              onChange={(e) => handleUpdateField(index, { 
                                lookup_config: { ...field.lookup_config, result_fields: e.target.value.split(',').map(s => s.trim()).filter(Boolean) }
                              })}
                              placeholder={t('formDesigner.resultFieldsPlaceholder')}
                            />
                            <small style={{ fontSize: '0.7rem', color: '#666' }}>{t('formDesigner.resultFieldsHint')}</small>
                          </div>
                        </div>
                      )}
                    
                    {field.type !== 'info' && (
                      <label style={{ display: 'flex', alignItems: 'center', gap: '0.25rem', whiteSpace: 'nowrap' }}>
                        <input
                          type="checkbox"
                          checked={field.required}
                          onChange={(e) => handleUpdateField(index, { required: e.target.checked })}
                          disabled={field.source === 'reference'}
                        />
                        {t('formDesigner.required')}
                      </label>
                    )}
                    {field.type !== 'info' && (
                      <div style={{ flex: 2 }}>
                        <label className="form-label" style={{ fontSize: '0.75rem' }}>{t('formDesigner.description')}</label>
                        <input
                          type="text"
                          className="form-input"
                          value={field.description || ''}
                          onChange={(e) => handleUpdateField(index, { description: e.target.value })}
                        />
                      </div>
                    )}
                    {field.type !== 'info' && (
                      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.5rem', marginTop: '0.5rem' }}>
                        <ConditionJsonEditor
                          label={t('formDesigner.visibleIf')}
                          placeholder='{"field":"tier","operator":"equals","value":"Tier 3 — Strategic"}'
                          invalidText={t('formDesigner.conditionInvalid')}
                          value={field.visible_if}
                          onChange={(v) => handleUpdateField(index, { visible_if: v || null })}
                        />
                        <ConditionJsonEditor
                          label={t('formDesigner.requiredIf')}
                          placeholder='{"field":"tier","operator":"equals","value":"Tier 3 — Strategic"}'
                          invalidText={t('formDesigner.conditionInvalid')}
                          value={field.required_if}
                          onChange={(v) => handleUpdateField(index, { required_if: v || null })}
                        />
                      </div>
                    )}
                    {field.type === 'select' && (
                      <span className="badge badge-info" style={{ flex: 1, textAlign: 'center' }}>
                        {t('formDesigner.optionsCount', { count: field.options?.length || 0 })}
                      </span>
                    )}
                  {field.type === 'info' && (
                      <select
                        className="form-select"
                        value={field.text_align || 'left'}
                        onChange={(e) => handleUpdateField(index, { text_align: e.target.value as any })}
                        style={{ flex: 1 }}
                      >
                        <option value="left">{t('formDesigner.alignLeft')}</option>
                        <option value="center">{t('formDesigner.alignCenter')}</option>
                        <option value="right">{t('formDesigner.alignRight')}</option>
                      </select>
                    )}
                    <select
                      className="form-select"
                      value={field.display_size || 'full'}
                      onChange={(e) => handleUpdateField(index, { display_size: e.target.value as any })}
                      style={{ flex: 1 }}
                    >
                      {DISPLAY_SIZES.map(s => <option key={s.value} value={s.value}>{t(s.labelKey)}</option>)}
                    </select>
                  </div>
                  {field.type === 'select' && (
                    <div style={{ marginTop: '0.5rem', padding: '0.5rem', background: 'var(--surface-alt)', borderRadius: '6px' }}>
                      <label className="form-label">{t('formDesigner.options')}</label>
                      {(field.options || []).map((opt, oi) => (
                        <div key={oi} style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.35rem', alignItems: 'center' }}>
                          <input
                            type="text"
                            className="form-input"
                            value={opt}
                            onChange={(e) => updateFieldOption(index, oi, e.target.value)}
                            style={{ flex: 1 }}
                          />
                          <button type="button" className="btn btn-sm btn-danger" onClick={() => removeFieldOption(index, oi)} title={t('formDesigner.removeOption')}>✕</button>
                        </div>
                      ))}
                      <button type="button" className="btn btn-sm btn-secondary" onClick={() => addFieldOption(index)}>
                        {t('formDesigner.addOption')}
                      </button>
                    </div>
                  )}
                  {field.type === 'info' && (
                    <div style={{ marginTop: '0.5rem' }}>
                      <textarea
                        className="form-textarea"
                        placeholder={t('formDesigner.infoPlaceholder')}
                        value={field.content || ''}
                        onChange={(e) => handleUpdateField(index, { content: e.target.value })}
                        rows={3}
                        style={{ width: '100%', boxSizing: 'border-box' }}
                      />
                    </div>
                  )}
                  <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '0.25rem' }}>
                    {field.type !== 'info' && (
                      <select
                        className="form-select"
                        value={field.data_size || 'medium'}
                        onChange={(e) => handleUpdateField(index, { data_size: e.target.value as any })}
                        style={{ flex: 1 }}
                      >
                        {DATA_SIZES.map(s => <option key={s.value} value={s.value}>{t(s.labelKey)}</option>)}
                      </select>
                    )}
                    {field.type !== 'info' && formColumns > 1 && (
                      <select
                        className="form-select"
                        value={field.column ?? 0}
                        onChange={(e) => handleUpdateField(index, { column: Number(e.target.value) })}
                        style={{ flex: 1 }}
                      >
                        {Array.from({ length: formColumns }, (_, i) => (
                          <option key={i} value={i}>{t('formDesigner.columnN', { number: i + 1 })}</option>
                        ))}
                      </select>
                    )}
                    {field.type !== 'info' && <div style={{ flex: formColumns > 1 ? 0 : 1 }} />}
                    <button className="btn btn-sm btn-danger" onClick={() => handleRemoveField(index)}>
                      {t('formDesigner.remove')}
                    </button>
                  </div>
                </div>
              ))}

              <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
                <button className="btn btn-secondary" onClick={handleAddField}>
                  {t('formDesigner.addField')}
                </button>
                <button className="btn btn-primary" onClick={() => setShowLibraryPicker(true)}>
                  {t('formDesigner.addFromLibrary')}
                </button>
                <button className="btn btn-primary" onClick={handleSaveSchema}>
                  {t('formDesigner.saveSchema')}
                </button>
              </div>
            </>
          )}

          <div style={{ marginTop: '1.5rem', display: 'flex', gap: '1rem' }}>
            <button className="btn btn-success" onClick={handleSave} disabled={!newForm.name}>
              {selectedForm ? t('formDesigner.saveChanges') : t('formDesigner.createForm')}
            </button>
            {selectedForm && (
              <button
                className={`btn ${selectedForm.is_published ? 'btn-warning' : 'btn-success'}`}
                onClick={selectedForm.is_published ? handleUnpublish : handlePublish}
              >
                {selectedForm.is_published ? t('formDesigner.unpublish') : t('formDesigner.publish')}
              </button>
            )}
            {selectedForm && canDevelop && (
              <button
                className="btn btn-secondary"
                onClick={() => {
                  setTemplateName(t('formDesigner.templateDefaultName', { name: selectedForm.name }))
                  setShowSaveTemplate(true)
                }}
              >
                {t('formDesigner.saveAsTemplate')}
              </button>
            )}
            {selectedForm && hasRole(user, 'admin') && (
              <>
                <select
                  className="form-input"
                  style={{ width: 'auto' }}
                  value={formPromoteEnv}
                  onChange={(e) => setFormPromoteEnv(e.target.value)}
                  aria-label={t('formDesigner.promoteEnvLabel')}
                  title={t('formDesigner.promoteEnvTitle')}
                >
                  <option value="test">test</option>
                  <option value="staging">staging</option>
                  <option value="production">production</option>
                </select>
                <button
                  className="btn btn-secondary"
                  onClick={() => { setFormPromoteMessage(''); promoteFormMutation.mutate(formPromoteEnv) }}
                  disabled={promoteFormMutation.isPending}
                >
                  {promoteFormMutation.isPending ? t('formDesigner.promoting') : t('formDesigner.promote')}
                </button>
              </>
            )}
          </div>
          {formPromoteMessage && (
            <div className="alert alert-info" style={{ marginTop: '0.75rem' }}>{formPromoteMessage}</div>
          )}
          {selectedForm && (
            <small style={{ color: '#666', display: 'block', marginTop: '0.5rem' }}>
              {t('formDesigner.savePublishHint')}
            </small>
          )}
        </div>
      )}

      {!showEditor && (
        <>
          <div className="card" style={{ marginBottom: '1rem', padding: '1rem' }}>
            <div style={{ display: 'flex', gap: '1rem', alignItems: 'flex-end', flexWrap: 'wrap' }}>
              <div className="form-group" style={{ flex: 1, minWidth: '200px', marginBottom: 0 }}>
                <label className="form-label">{t('formDesigner.search')}</label>
                <input
                  type="text"
                  className="form-input"
                  placeholder={t('formDesigner.searchPlaceholder')}
                  value={formSearch}
                  onChange={(e) => setFormSearch(e.target.value)}
                />
              </div>
              <div className="form-group" style={{ marginBottom: 0 }}>
                <label className="form-label">{t('formDesigner.status')}</label>
                <select
                  className="form-select"
                  value={formStatusFilter}
                  onChange={(e) => setFormStatusFilter(e.target.value)}
                  style={{ minWidth: '150px' }}
                >
                  <option value="active">{t('formDesigner.statusActive')}</option>
                  <option value="deactivated">{t('formDesigner.statusDeactivated')}</option>
                  <option value="published">{t('formDesigner.statusPublished')}</option>
                  <option value="draft">{t('formDesigner.statusDraft')}</option>
                  <option value="">{t('formDesigner.statusAll')}</option>
                </select>
              </div>
              {(formSearch || formStatusFilter !== 'active') && (
                <button
                  className="btn btn-sm btn-secondary"
                  onClick={() => { setFormSearch(''); setFormStatusFilter('active') }}
                  style={{ marginBottom: 0 }}
                >
                  {t('formDesigner.clear')}
                </button>
              )}
            </div>
          </div>

          {canDevelop && templates.length > 0 && (
            <div className="card" style={{ marginBottom: '1rem' }}>
              <h3 style={{ marginTop: 0 }}>{t('formDesigner.formTemplates')}</h3>
              <p style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>
                {t('formDesigner.templatesHint')}
              </p>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(240px, 1fr))', gap: '0.75rem' }}>
                {templates.map((tpl) => (
                  <div key={tpl.id} style={{ border: '1px solid var(--border)', borderRadius: '6px', padding: '0.75rem' }}>
                    <strong>{tpl.name}</strong>{' '}
                    {tpl.category && <span className="badge badge-info">{tpl.category}</span>}
                    {tpl.description && (
                      <div style={{ color: 'var(--text-muted)', fontSize: '0.85rem', margin: '0.35rem 0' }}>{tpl.description}</div>
                    )}
                    <button className="btn btn-sm btn-primary" onClick={() => applyTemplate(tpl)}>
                      {t('formDesigner.useTemplate')}
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="card">
            <table className="table">
              <thead>
                <tr>
                  <th>{t('formDesigner.colName')}</th>
                  <th>{t('formDesigner.colDescription')}</th>
                  <th>{t('formDesigner.colVersion')}</th>
                  <th>{t('formDesigner.colEnvironment')}</th>
                  <th>{t('formDesigner.colStatus')}</th>
                  <th>{t('formDesigner.colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {forms
                  .filter(form => {
                    if (formStatusFilter === 'active' && !form.is_active) return false
                    if (formStatusFilter === 'deactivated' && form.is_active) return false
                    if (formStatusFilter === 'published' && (!form.is_published || !form.is_active)) return false
                    if (formStatusFilter === 'draft' && (form.is_published || !form.is_active)) return false
                    if (formSearch) {
                      const q = formSearch.toLowerCase()
                      return form.name.toLowerCase().includes(q) || (form.description || '').toLowerCase().includes(q)
                    }
                    return true
                  })
                  .map((form) => (
                    <tr key={form.id}>
                      <td><strong>{form.name}</strong></td>
                      <td>{form.description}</td>
                      <td>v{form.version}</td>
                      <td>
                        <span className={`badge ${form.environment === 'production' ? 'badge-success' : 'badge-info'}`}>
                          {form.environment}
                        </span>
                      </td>
                      <td>
                        <span className={`badge ${form.is_published ? 'badge-success' : 'badge-warning'}`}>
                          {form.is_published ? t('formDesigner.published') : t('formDesigner.draft')}
                        </span>
                      </td>
                      <td>
                        {canDevelop && (
                          <>
                            <button
                              className="btn btn-sm btn-primary"
                              onClick={() => loadFormForEdit(form)}
                              style={{ marginRight: '0.5rem' }}
                            >
                              {t('formDesigner.edit')}
                            </button>
                            <button
                              className="btn btn-sm btn-warning"
                              onClick={() => deleteFormMutation.mutate(form.id)}
                            >
                              {t('formDesigner.deactivate')}
                            </button>
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
            {forms.filter(form => {
              if (formStatusFilter === 'active' && !form.is_active) return false
              if (formStatusFilter === 'deactivated' && form.is_active) return false
              if (formStatusFilter === 'published' && (!form.is_published || !form.is_active)) return false
              if (formStatusFilter === 'draft' && (form.is_published || !form.is_active)) return false
              if (formSearch) {
                const q = formSearch.toLowerCase()
                return form.name.toLowerCase().includes(q) || (form.description || '').toLowerCase().includes(q)
              }
              return true
            }).length === 0 && (
              <div style={{ textAlign: 'center', padding: '2rem', color: '#7f8c8d' }}>
                {t('formDesigner.noFormsMatch')}
              </div>
            )}
          </div>
        </>
      )}

      {/* N7: Save as Template modal */}
      {showSaveTemplate && selectedForm && (
        <div style={{
          position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
          backgroundColor: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000
        }} onClick={() => setShowSaveTemplate(false)}>
          <div ref={saveTemplateDialogRef} className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 className="card-title">{t('formDesigner.saveTemplateTitle')}</h3>
            <form
              onSubmit={(e) => {
                e.preventDefault()
                if (templateName.trim()) saveTemplateMutation.mutate()
              }}
            >
              <div className="form-group">
                <label htmlFor="tpl-name">{t('formDesigner.templateNameLabel')}</label>
                <input
                  id="tpl-name"
                  className="form-input"
                  value={templateName}
                  onChange={(e) => setTemplateName(e.target.value)}
                  required
                />
              </div>
              <div className="form-group">
                <label htmlFor="tpl-category">{t('formDesigner.categoryLabel')}</label>
                <input
                  id="tpl-category"
                  className="form-input"
                  value={templateCategory}
                  onChange={(e) => setTemplateCategory(e.target.value)}
                  placeholder="general"
                />
              </div>
              <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
                <button type="submit" className="btn btn-primary" disabled={saveTemplateMutation.isPending || !templateName.trim()}>
                  {saveTemplateMutation.isPending ? t('formDesigner.saving') : t('formDesigner.saveTemplate')}
                </button>
                <button type="button" className="btn btn-secondary" onClick={() => setShowSaveTemplate(false)}>
                  {t('formDesigner.cancel')}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* C3: Library Picker Modal */}
      {showLibraryPicker && (
        <div style={{
          position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
          backgroundColor: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000
        }}>
          <div ref={libraryPickerDialogRef} style={{ backgroundColor: 'var(--surface)', borderRadius: '8px', padding: '2rem', maxWidth: '600px', width: '90%', maxHeight: '80vh', overflow: 'auto' }}>
            <h3 style={{ marginTop: 0 }}>{t('formDesigner.addFieldFromLibrary')}</h3>
            <input
              type="text"
              placeholder={t('formDesigner.searchLibrary')}
              value={librarySearch}
              onChange={(e) => setLibrarySearch(e.target.value)}
              style={{ width: '100%', padding: '0.5rem', marginBottom: '1rem', boxSizing: 'border-box' }}
            />
            <div style={{ maxHeight: '400px', overflow: 'auto' }}>
              {libraryFields
                .filter(f => !librarySearch || f.label.toLowerCase().includes(librarySearch.toLowerCase()) || f.key.toLowerCase().includes(librarySearch.toLowerCase()))
                .map(field => (
                  <div key={field.id} style={{
                    padding: '0.75rem', border: '1px solid #ddd', borderRadius: '4px', marginBottom: '0.5rem',
                    cursor: 'pointer', display: 'flex', justifyContent: 'space-between', alignItems: 'center'
                  }}
                  onClick={() => handleAddFromLibrary(field)}>
                    <div>
                      <strong>{field.label}</strong>
                      <small style={{ marginLeft: '0.5rem', color: '#666' }}>({field.key})</small>
                      <div style={{ fontSize: '0.85rem', color: '#888' }}>{field.field_type}</div>
                    </div>
                    <button className="btn btn-sm btn-primary">{t('formDesigner.add')}</button>
                  </div>
                ))
              }
            </div>
            {libraryFields.length === 0 && (
              <p style={{ color: '#666', textAlign: 'center' }}>{t('formDesigner.libraryEmpty')}</p>
            )}
            <div style={{ marginTop: '1rem', textAlign: 'right' }}>
              <button className="btn btn-secondary" onClick={() => setShowLibraryPicker(false)}>{t('formDesigner.cancel')}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
