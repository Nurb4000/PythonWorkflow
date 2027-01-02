import React, { useState } from 'react'
import api from '../services/api'
import { useTranslation } from '../i18n'


// Stored upload names look like `<uuid>_<original name>`; show just the original.
const originalUploadName = (storedName: string) => {
  const idx = storedName.indexOf('_')
  return idx >= 0 ? storedName.slice(idx + 1) : storedName
}

type ConditionOperator = 'equals' | 'not_equals' | 'in' | 'not_in' | 'contains' | 'gt' | 'gte' | 'lt' | 'lte' | 'truthy' | 'falsy'

interface FieldCondition {
  field: string
  operator: ConditionOperator
  value?: any
}

interface FormField {
  name: string
  type: string
  title: string
  description?: string
  required: boolean
  currency?: string
  visible_if?: FieldCondition | null
  required_if?: FieldCondition | null
  options?: string[]
  source?: string
  ref_table?: string
  ref_column?: string
  column?: number
  display_size?: string
  content?: string
  text_align?: string
  lookup_config?: {
    target_type?: string
    search_field?: string
    display_field?: string
    ci_type_key?: string
    auto_fill?: boolean
    result_fields?: string[]
  }
}

interface LookupOption {
  id: number | string
  label: string
  value: string
}

const LookupFieldInput: React.FC<{
  formId: number
  fieldName: string
  value: any
  onChange: (value: string) => void
  disabled?: boolean
  required?: boolean
}> = ({ formId, fieldName, value, onChange, disabled, required }) => {
  const { t } = useTranslation()
  const [query, setQuery] = useState(value ? String(value) : '')
  const [options, setOptions] = useState<LookupOption[]>([])
  const [loading, setLoading] = useState(false)
  const [open, setOpen] = useState(false)
  // Text of the chosen option, so picking it does not start a new search.
  const chosenLabel = React.useRef<string | null>(null)

  React.useEffect(() => {
    if (value && !query) setQuery(String(value))
  }, [value, query])

  React.useEffect(() => {
    const q = query.trim()
    if (disabled || q.length < 2 || q === chosenLabel.current) return
    let cancelled = false
    const handle = setTimeout(async () => {
      setLoading(true)
      try {
        const res = await api.get(`/forms/${formId}/lookup-options`, {
          params: { field: fieldName, q },
        })
        if (cancelled) return
        setOptions(res.data?.results || [])
        setOpen(true)
      } catch {
        if (!cancelled) {
          setOptions([])
          setOpen(false)
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    }, 300)
    return () => {
      cancelled = true
      clearTimeout(handle)
    }
  }, [query, disabled, formId, fieldName])

  const choose = (opt: LookupOption) => {
    chosenLabel.current = opt.label
    setQuery(opt.label)
    setOpen(false)
    setOptions([])
    onChange(opt.value)
  }

  return (
    <div style={{ position: 'relative' }}>
      <input
        type="text"
        className="form-input"
        value={query}
        onChange={(e) => {
          const v = e.target.value
          chosenLabel.current = null
          setQuery(v)
          onChange(v)
          if (v.trim().length < 2) {
            setOptions([])
            setOpen(false)
          }
        }}
        onFocus={() => { if (options.length) setOpen(true) }}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        placeholder={t('formRenderer.lookupPlaceholder')}
        disabled={disabled}
        required={required}
        autoComplete="off"
      />
      {loading && <small style={{ color: 'var(--text-muted)' }}>{t('formRenderer.lookupSearching')}</small>}
      {open && (
        <div
          role="listbox"
          style={{
            position: 'absolute', top: '100%', left: 0, right: 0, zIndex: 20,
            background: 'var(--surface)', border: '1px solid var(--border)',
            borderRadius: '6px', marginTop: '2px', maxHeight: '220px', overflowY: 'auto',
            boxShadow: '0 4px 12px rgba(0,0,0,0.15)'
          }}
        >
          {options.length === 0 ? (
            <div style={{ padding: '0.5rem 0.75rem', color: 'var(--text-muted)', fontSize: '0.85rem' }}>
              {t('formRenderer.lookupNoMatches')}
            </div>
          ) : options.map(opt => (
            <button
              key={`${opt.id}-${opt.value}`}
              type="button"
              role="option"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => choose(opt)}
              style={{
                display: 'block', width: '100%', textAlign: 'left', padding: '0.5rem 0.75rem',
                background: 'transparent', border: 'none', color: 'var(--text)', cursor: 'pointer'
              }}
            >
              {opt.label}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}


const valuesEqual = (actual: any, expected: any): boolean => {
  if (actual === expected) return true
  if (typeof actual === 'boolean' || typeof expected === 'boolean') return false
  if (actual === '' || actual === null || actual === undefined || expected === '' || expected === null || expected === undefined) {
    return false
  }
  const left = Number(actual)
  const right = Number(expected)
  return Number.isFinite(left) && Number.isFinite(right) && left === right
}

export const matchFieldCondition = (condition: FieldCondition | null | undefined, data: Record<string, any>): boolean => {
  if (!condition || typeof condition !== 'object' || typeof condition.field !== 'string') return false
  const operator = condition.operator
  const expected = condition.value
  const raw = data[condition.field]
  const actual = raw === undefined || raw === null ? '' : raw
  switch (operator) {
    case 'equals':
      return valuesEqual(actual, expected)
    case 'not_equals':
      return !valuesEqual(actual, expected)
    case 'in':
    case 'not_in': {
      if (!Array.isArray(expected)) return false
      const found = expected.some(item => valuesEqual(actual, item))
      return operator === 'in' ? found : !found
    }
    case 'contains':
      if (typeof actual === 'string') return actual.includes(String(expected ?? ''))
      if (Array.isArray(actual)) return actual.some(item => valuesEqual(item, expected))
      if (actual && typeof actual === 'object') return Object.prototype.hasOwnProperty.call(actual, expected)
      return false
    case 'gt':
    case 'gte':
    case 'lt':
    case 'lte': {
      if (actual === '' || expected === '' || expected === null || expected === undefined) return false
      const left = Number(actual)
      const right = Number(expected)
      if (!Number.isFinite(left) || !Number.isFinite(right)) return false
      if (operator === 'gt') return left > right
      if (operator === 'gte') return left >= right
      if (operator === 'lt') return left < right
      return left <= right
    }
    case 'truthy':
      return Boolean(actual)
    case 'falsy':
      return !actual
    default:
      return false
  }
}

export const isFieldVisible = (field: FormField, data: Record<string, any>): boolean => {
  if (!field.visible_if) return true
  return matchFieldCondition(field.visible_if, data)
}

export const isFieldRequired = (field: FormField, data: Record<string, any>): boolean => {
  if (field.required) return true
  if (!field.required_if) return false
  return matchFieldCondition(field.required_if, data)
}

interface FormSchema {
  type: string
  properties: Record<string, FormField>
  required: string[]
  columns?: number
}

interface FormRendererProps {
  formId: number
  onSubmit?: (submissionId: number) => void
  readOnly?: boolean
  initialData?: Record<string, any>
  onSubmitData?: (data: Record<string, any>) => void
  submitLabel?: string
}

export const FormRenderer: React.FC<FormRendererProps> = ({
  formId,
  onSubmit,
  readOnly = false,
  initialData,
  onSubmitData,
  submitLabel
}) => {
  const { t } = useTranslation()
  const [schema, setSchema] = useState<FormSchema | null>(null)
  const [formName, setFormName] = useState('')
  const [formData, setFormData] = useState<Record<string, any>>({})
  const [referenceOptions, setReferenceOptions] = useState<Record<string, string[]>>({})
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState(false)
  const appliedInitialRef = React.useRef<string | null>(null)

  const buildInitialData = (props: Record<string, FormField>, prefill?: Record<string, any>) => {
    const initialData: Record<string, any> = {}
    Object.keys(props).forEach(key => {
      const field = props[key]
      if (field.type === 'info') return
      const value = prefill && prefill[key] !== undefined ? prefill[key] : undefined
      if (value !== undefined) {
        initialData[key] = value
      } else if (field.type === 'boolean') {
        initialData[key] = false
      } else {
        initialData[key] = ''
      }
    })
    return initialData
  }

  React.useEffect(() => {
    loadForm()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reload only when the form id changes
  }, [formId])

  const loadForm = async () => {
    try {
      const response = await api.get(`/forms/${formId}`)
      setSchema(response.data.schema)
      setFormName(response.data.name || '')
      setFormData(buildInitialData(response.data.schema.properties || {}, initialData))
      appliedInitialRef.current = JSON.stringify(initialData || {})
      setLoading(false)
      await loadReferenceOptions(response.data.schema.properties || {})
    } catch (err) {
      setError(t('formRenderer.loadFailed'))
      setLoading(false)
    }
  }

  const loadReferenceOptions = async (props: Record<string, FormField>) => {
    const hasReference = Object.values(props || {}).some(
      f => f && f.source === 'reference' && f.ref_table && f.ref_column
    )
    if (!hasReference) {
      setReferenceOptions({})
      return
    }
    try {
      const res = await api.get(`/forms/${formId}/reference-options`)
      setReferenceOptions(res.data?.options || {})
    } catch {
      // Options are optional: keep the field usable with its authored options.
      setReferenceOptions({})
    }
  }

  React.useEffect(() => {
    if (!schema) return
    const serialized = JSON.stringify(initialData || {})
    if (serialized === appliedInitialRef.current) return
    appliedInitialRef.current = serialized
    setFormData(buildInitialData(schema.properties || {}, initialData))
  }, [initialData, schema])

  const handleInputChange = (fieldName: string, value: any) => {
    setFormData({ ...formData, [fieldName]: value })
  }

  const handleFileChange = async (fieldName: string, e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    setError('')
    try {
      const fd = new FormData()
      fd.append('file', file)
      const res = await api.post(`/forms/upload`, fd)
      setFormData({ ...formData, [fieldName]: res.data.filename })
    } catch (err: any) {
      setError(err.response?.data?.detail || t('formRenderer.uploadFailed'))
    }
  }

  const downloadFile = async (filename: string) => {
    try {
      const res = await api.get(`/forms/download/${encodeURIComponent(filename)}`, {
        responseType: 'blob'
      })
      const url = window.URL.createObjectURL(new Blob([res.data]))
      const a = document.createElement('a')
      a.href = url
      a.download = originalUploadName(filename)
      document.body.appendChild(a)
      a.click()
      a.remove()
      window.URL.revokeObjectURL(url)
    } catch (err: any) {
      setError(err.response?.data?.detail || t('formRenderer.downloadFailed'))
    }
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    if (!readOnly && schema) {
      const missing = Object.entries(schema.properties || {}).find(([key, field]) => {
        if (field.type === 'info' || !isFieldVisible(field, formData) || !isFieldRequired(field, formData)) return false
        const value = formData[key]
        return value === undefined || value === null || (typeof value === 'string' && value.trim() === '')
      })
      if (missing) {
        setError(t('formRenderer.requiredFieldsMissing', { field: missing[1].title || missing[0] }))
        return
      }
    }
    setSubmitting(true)

    try {
      if (onSubmitData) {
        // Custom submit handler (e.g. complete a task with the form data)
        await onSubmitData(formData)
        setSuccess(true)
        if (onSubmit) {
          onSubmit(0)
        }
      } else {
        const response = await api.post(
          `/forms/${formId}/submit`,
          formData
        )

        setSuccess(true)
        if (onSubmit) {
          onSubmit(response.data.id)
        }
      }
    } catch (err: any) {
      setError(err.response?.data?.detail || err.message || t('formRenderer.submissionFailed'))
    }
    setSubmitting(false)
  }

  if (loading) {
    return <div className="loading">{t('formRenderer.loading')}</div>
  }

  if (!schema) {
    return <div className="error">{t('formRenderer.notFound')}</div>
  }

  if (success) {
    return (
      <div className="card">
        <h3 className="card-title">{t('formRenderer.thankYou')}</h3>
        <p>{t('formRenderer.received')}</p>
      </div>
    )
  }

  const renderField = (key: string, field: FormField) => {
    if (field.type === 'info') {
      return (
        <div style={{
          textAlign: (field.text_align || 'left') as any,
          padding: '1rem',
          background: 'var(--surface-alt)',
          borderRadius: '6px',
          border: '1px solid #e9ecef',
          color: '#495057',
          fontSize: '0.95rem',
          lineHeight: 1.6
        }}>
          {field.content || field.title || t('formRenderer.infoFallback')}
        </div>
      )
    }

    const refValues = field.source === 'reference' && field.ref_table && field.ref_column
      ? (referenceOptions[key] || [])
      : []
    const selectOptions = Array.from(new Set([...(field.options || []), ...refValues]))
    const required = isFieldRequired(field, formData)

    return (
      <div className="form-group">
        <label className="form-label">
          {field.title}
          {required && <span style={{ color: 'red' }}> *</span>}
        </label>

        {field.type === 'lookup' ? (
          <LookupFieldInput
            formId={formId}
            fieldName={key}
            value={formData[key]}
            onChange={(v) => handleInputChange(key, v)}
            disabled={readOnly}
            required={required}
          />
        ) : field.type === 'textarea' ? (
          <textarea
            className="form-textarea"
            value={formData[key] || ''}
            onChange={(e) => handleInputChange(key, e.target.value)}
            disabled={readOnly}
            rows={4}
            required={required}
          />
        ) : field.type === 'boolean' ? (
          <input
            type="checkbox"
            checked={!!formData[key]}
            onChange={(e) => handleInputChange(key, e.target.checked)}
            disabled={readOnly}
            required={required}
          />
        ) : field.type === 'select' && (field.options?.length || field.source === 'reference') ? (
          <select
            className="form-select"
            value={formData[key] || ''}
            onChange={(e) => handleInputChange(key, e.target.value)}
            disabled={readOnly}
            required={required}
          >
            <option value="">{t('formRenderer.select')}</option>
            {selectOptions.map(opt => (
              <option key={opt} value={opt}>{opt}</option>
            ))}
          </select>
        ) : field.type === 'date' ? (
          <input
            type="date"
            className="form-input"
            value={formData[key] || ''}
            onChange={(e) => handleInputChange(key, e.target.value)}
            disabled={readOnly}
            required={required}
          />
        ) : field.type === 'date-time' ? (
          <input
            type="datetime-local"
            className="form-input"
            value={formData[key] || ''}
            onChange={(e) => handleInputChange(key, e.target.value)}
            disabled={readOnly}
            required={required}
          />
        ) : field.type === 'file' ? (
          readOnly ? (
            formData[key] ? (
              <button type="button" className="btn btn-sm btn-primary" onClick={() => downloadFile(formData[key])}>
                ⬇ {t('formRenderer.download', { name: originalUploadName(formData[key]) })}
              </button>
            ) : (
              <small style={{ color: '#999' }}>{t('formRenderer.noFile')}</small>
            )
          ) : (
            <input
              type="file"
              className="form-input"
              onChange={(e) => handleFileChange(key, e)}
            />
          )
        ) : field.type === 'currency' ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
            <span style={{ fontWeight: 600, color: 'var(--text-muted)' }}>{field.currency || 'USD'}</span>
            <input
              type="number"
              step="0.01"
              className="form-input"
              value={formData[key] ?? ''}
              onChange={(e) => handleInputChange(key, e.target.value === '' ? '' : Number(e.target.value))}
              disabled={readOnly}
              required={required}
            />
          </div>
        ) : (
          <input
            type={field.type === 'email' ? 'email' : field.type === 'number' || field.type === 'integer' ? 'number' : 'text'}
            className="form-input"
            value={formData[key] || ''}
            onChange={(e) => handleInputChange(
              key,
              field.type === 'number' || field.type === 'integer'
                ? (e.target.value === '' ? '' : Number(e.target.value))
                : e.target.value
            )}
            disabled={readOnly}
            required={required}
          />
        )}

        {field.description && (
          <small style={{ color: '#7f8c8d' }}>{field.description}</small>
        )}
      </div>
    )
  }

  const renderFieldBlocks = (blocks: [string, FormField][]) => {
    return blocks.map(([key, field]) => (
      <div key={key} style={{ marginBottom: '1rem' }}>{renderField(key, field)}</div>
    ))
  }

  const getColSpan = (field: FormField) => {
    const ds = field.display_size
    if (!ds || ds === 'quarter') return 1
    if (ds === 'half') return Math.max(1, Math.floor(colCount / 2))
    if (ds === 'third') return Math.max(1, Math.ceil(colCount / 3))
    if (ds === 'full') return colCount
    return 1
  }

  const renderColumnGroup = (group: [string, FormField][]) => {
    // Sort by column index so fields appear in designer order
    const sorted = [...group].sort((a, b) => (a[1].column ?? 0) - (b[1].column ?? 0))

    return (
      <div className="form-columns" style={{
        display: 'grid',
        gridTemplateColumns: `repeat(${colCount}, 1fr)`,
        gap: '1rem',
        marginBottom: '1rem',
      }}>
        {sorted.map(([key, field]) => (
          <div
            key={key}
            style={{
              gridColumn: `span ${Math.min(getColSpan(field), colCount)}`,
            }}
          >
            {renderField(key, field)}
          </div>
        ))}
      </div>
    )
  }

  const renderLayout = () => {
    const entries = Object.entries(schema.properties || {}).filter(([, field]) => isFieldVisible(field, formData))
    if (colCount === 1) return renderFieldBlocks(entries)

    const groups: [string, FormField][][] = []
    let current: [string, FormField][] = []
    entries.forEach(([key, field]) => {
      const isFull = field.type === 'info' || field.display_size === 'full'
      if (isFull && current.length > 0) {
        groups.push(current)
        current = []
      }
      if (isFull) {
        groups.push([[key, field]])
      } else {
        current.push([key, field])
      }
    })
    if (current.length > 0) groups.push(current)

    return groups.map((g, gi) =>
      g.length === 1 && (g[0][1].type === 'info' || g[0][1].display_size === 'full')
        ? <div key={gi} style={{ marginBottom: '1rem' }}>{renderField(g[0][0], g[0][1])}</div>
        : <div key={gi}>{renderColumnGroup(g)}</div>
    )
  }

  const colCount = schema.columns && schema.columns > 1 ? Math.min(schema.columns, 4) : 1

  return (
    <div className="card">
      <h3 className="card-title">{formName || t('formRenderer.formFallback')}</h3>
      {error && <div className="error">{error}</div>}

      <form onSubmit={handleSubmit}>
        {renderLayout()}

        {!readOnly && (
          <button type="submit" className="btn btn-success" disabled={submitting}>
            {submitting ? t('formRenderer.submitting') : (submitLabel ?? t('formRenderer.submit'))}
          </button>
        )}
      </form>
    </div>
  )
}
