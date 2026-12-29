import React, { useState, useCallback } from 'react'
import { useTranslation } from '../i18n'

export interface TableInfo {
  table: string
  display_name: string
  native_columns: Array<{ name: string; type: string; is_pk?: boolean }>
  relationship_columns: Array<{
    fk_column: string
    target_table: string
    target_display: string
    available_columns: Array<{ name: string; type: string; is_pk?: boolean }>
  }>
  custom_fields: Array<{
    id: number
    field_key: string
    label: string
    field_type: string
    scope: string
    scope_id: number | null
    config: any
  }>
  error?: string
}

export interface FilterRow {
  id: number
  mode: 'native' | 'custom' | 'relationship'
  column: string
  rel_chain: Array<{ target_table: string; fk_column: string }>
  operator: string
  value: string
}

export interface VisualQuery {
  table: string
  filters: FilterRow[]
  logic: 'AND' | 'OR'
  sortBy: string
  sortOrder: 'asc' | 'desc'
  limit: number
}

export const OPERATORS = [
  { value: '=', labelKey: 'queryBuilder.opEquals' },
  { value: '!=', labelKey: 'queryBuilder.opNotEquals' },
  { value: '>', labelKey: 'queryBuilder.opGreater' },
  { value: '<', labelKey: 'queryBuilder.opLess' },
  { value: '>=', labelKey: 'queryBuilder.opGreaterEqual' },
  { value: '<=', labelKey: 'queryBuilder.opLessEqual' },
  { value: 'contains', labelKey: 'queryBuilder.opContains' },
  { value: 'starts_with', labelKey: 'queryBuilder.opStartsWith' },
  { value: 'ends_with', labelKey: 'queryBuilder.opEndsWith' },
  { value: 'is_null', labelKey: 'queryBuilder.opIsNull' },
  { value: 'in', labelKey: 'queryBuilder.opIn' },
]

interface QueryBuilderProps {
  tables: TableInfo[]
  value: VisualQuery
  onChange: (query: VisualQuery) => void
  onRun?: () => void
  showRunButton?: boolean
}

export const QueryBuilder: React.FC<QueryBuilderProps> = ({
  tables,
  value,
  onChange,
  onRun,
  showRunButton = false,
}) => {
  const { t } = useTranslation()
  const currentTable = tables?.find(tbl => tbl.table === value.table)

  const update = useCallback((updates: Partial<VisualQuery>) => {
    onChange({ ...value, ...updates })
  }, [value, onChange])

  const addFilter = useCallback(() => {
    update({
      filters: [...value.filters, { id: Date.now(), mode: 'native', column: '', rel_chain: [], operator: '=', value: '' }],
    })
  }, [value, update])

  const removeFilter = useCallback((id: number) => {
    update({ filters: value.filters.filter(f => f.id !== id) })
  }, [value, update])

  const updateFilter = useCallback((id: number, patch: Partial<FilterRow>) => {
    update({
      filters: value.filters.map(f => f.id === id ? { ...f, ...patch } : f),
    })
  }, [value, update])

  if (!value.table) {
    return (
      <div className="card">
        <div className="grid grid-2" style={{ marginBottom: '1rem' }}>
          <div className="form-group">
            <label className="form-label">{t('queryBuilder.tableRequired')}</label>
            <select
              className="form-select"
              value={value.table}
              onChange={(e) => update({ table: e.target.value, sortBy: '', sortOrder: 'desc', limit: 100 })}
            >
              <option value="">{t('queryBuilder.selectTable')}</option>
              {(tables || []).map(tbl => (
                <option key={tbl.table} value={tbl.table}>{tbl.display_name}</option>
              ))}
            </select>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="card">
      {currentTable?.error && (
        <div className="error" style={{ marginBottom: '0.5rem' }}>
          {t('queryBuilder.loadError', { name: currentTable.display_name, error: currentTable.error })}
        </div>
      )}

      {!currentTable?.error && currentTable && currentTable.native_columns.length === 0 && (
        <div style={{ marginBottom: '0.5rem', padding: '0.5rem', background: '#fff3cd', borderRadius: '4px', fontSize: '0.875rem' }}>
          {t('queryBuilder.noColumns', { name: currentTable.display_name })}
        </div>
      )}

      <div className="grid grid-2" style={{ marginBottom: '1rem' }}>
        <div className="form-group">
          <label className="form-label">{t('queryBuilder.table')}</label>
          <select
            className="form-select"
            value={value.table}
            onChange={(e) => update({ table: e.target.value, sortBy: '', sortOrder: 'desc', limit: 100 })}
          >
            {(tables || []).map(tbl => (
              <option key={tbl.table} value={tbl.table}>{tbl.display_name}</option>
            ))}
          </select>
        </div>

        <div className="form-group">
          <label className="form-label">{t('queryBuilder.sortBy')}</label>
          <select
            className="form-select"
            value={value.sortBy}
            onChange={(e) => update({ sortBy: e.target.value })}
          >
            <option value="">{t('queryBuilder.noSort')}</option>
            {(currentTable?.native_columns || []).map(c => (
              <option key={c.name} value={c.name}>{c.name}</option>
            ))}
            {(currentTable?.custom_fields || []).map(c => (
              <option key={c.field_key} value={c.field_key}>{t('queryBuilder.customSuffix', { label: c.label })}</option>
            ))}
          </select>
        </div>

        <div className="form-group">
          <label className="form-label">{t('queryBuilder.sortOrder')}</label>
          <select className="form-select" value={value.sortOrder} onChange={(e) => update({ sortOrder: e.target.value as 'asc' | 'desc' })}>
            <option value="asc">{t('queryBuilder.ascending')}</option>
            <option value="desc">{t('queryBuilder.descending')}</option>
          </select>
        </div>

        <div className="form-group">
          <label className="form-label">{t('queryBuilder.limit')}</label>
          <input
            type="number"
            className="form-input"
            value={value.limit}
            onChange={(e) => update({ limit: parseInt(e.target.value) || 100 })}
            min={1}
            max={10000}
          />
        </div>
      </div>

      <div style={{ marginBottom: '0.5rem', display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
        <strong>{t('queryBuilder.filters')}</strong>
        <button className="btn btn-sm btn-secondary" onClick={() => update({ logic: value.logic === 'AND' ? 'OR' : 'AND' })}>
          {t('queryBuilder.logic', { logic: value.logic })}
        </button>
        <button className="btn btn-sm btn-primary" onClick={addFilter}>{t('queryBuilder.addFilter')}</button>
      </div>

      {value.filters.map((f) => (
        <div key={f.id} style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
          <select
            className="form-select"
            value={f.mode}
            onChange={(e) => updateFilter(f.id, { mode: e.target.value as any, column: '', rel_chain: [] })}
            style={{ width: '140px', flexShrink: 0 }}
          >
            <option value="native">{t('queryBuilder.column')}</option>
            <option value="custom">{t('queryBuilder.customField')}</option>
            {currentTable?.relationship_columns.length ? <option value="relationship">{t('queryBuilder.related')}</option> : null}
          </select>

          {f.mode === 'native' && (
            <select
              className="form-select"
              value={f.column}
              onChange={(e) => updateFilter(f.id, { column: e.target.value })}
              style={{ flex: 1, minWidth: '150px' }}
            >
              <option value="">{t('queryBuilder.selectColumn')}</option>
              {(currentTable?.native_columns || []).map(c => (
                <option key={c.name} value={c.name}>{c.name}</option>
              ))}
            </select>
          )}

          {f.mode === 'custom' && (
            <select
              className="form-select"
              value={f.column}
              onChange={(e) => updateFilter(f.id, { column: e.target.value })}
              style={{ flex: 1, minWidth: '150px' }}
            >
              <option value="">{t('queryBuilder.selectCustomField')}</option>
              {(currentTable?.custom_fields || []).map(c => (
                <option key={c.field_key} value={c.field_key}>{c.label}</option>
              ))}
            </select>
          )}

          {f.mode === 'relationship' && (
            <select
              className="form-select"
              value={f.column}
              onChange={(e) => updateFilter(f.id, { column: e.target.value, rel_chain: f.rel_chain.length ? f.rel_chain : [{ target_table: '', fk_column: '' }] })}
              style={{ flex: 1, minWidth: '150px' }}
            >
              <option value="">{t('queryBuilder.selectRelatedColumn')}</option>
              {(currentTable?.relationship_columns || []).map(rc =>
                rc.available_columns.map(ac => (
                  <option key={`${rc.target_table}.${ac.name}`} value={`${rc.target_table}.${ac.name}`}>
                    {rc.target_display} &gt; {ac.name}
                  </option>
                ))
              )}
            </select>
          )}

          <select
            className="form-select"
            value={f.operator}
            onChange={(e) => updateFilter(f.id, { operator: e.target.value })}
            style={{ width: '150px', flexShrink: 0 }}
          >
            {OPERATORS.map(op => (
              <option key={op.value} value={op.value}>{t(op.labelKey)}</option>
            ))}
          </select>

          {!f.operator.includes('null') && (
            <input
              type="text"
              className="form-input"
              value={f.value}
              onChange={(e) => updateFilter(f.id, { value: e.target.value })}
              placeholder={t('queryBuilder.value')}
              style={{ flex: 1, minWidth: '120px' }}
            />
          )}

          {f.operator === 'is_null' && (
            <select
              className="form-select"
              value={f.value}
              onChange={(e) => updateFilter(f.id, { value: e.target.value })}
              style={{ width: '120px', flexShrink: 0 }}
            >
              <option value="">{t('queryBuilder.isNull')}</option>
              <option value="true">{t('queryBuilder.isNotNull')}</option>
            </select>
          )}

          {value.filters.length > 1 && (
            <button className="btn btn-sm btn-danger" onClick={() => removeFilter(f.id)}>X</button>
          )}
        </div>
      ))}

      {showRunButton && onRun && (
        <button className="btn btn-primary" style={{ marginTop: '1rem' }} onClick={onRun}>
          {t('queryBuilder.runQuery')}
        </button>
      )}
    </div>
  )
}
