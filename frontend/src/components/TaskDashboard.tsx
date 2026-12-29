import React, { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from '../i18n'

export interface TaskColumnDef {
  key: string
  label: string
  render?: (row: any) => React.ReactNode
  csv?: (row: any) => string
  hideable?: boolean
}

interface TaskDashboardProps {
  rows: any[]
  columns: TaskColumnDef[]
  storageKey: string
  actions?: (row: any) => React.ReactNode
  emptyMessage?: string
  statusFilter?: string
  onStatusChange?: (status: string | null) => void
}

export const TaskDashboard: React.FC<TaskDashboardProps> = ({
  rows,
  columns,
  storageKey,
  actions,
  emptyMessage,
  statusFilter,
  onStatusChange
}) => {
  const { t } = useTranslation()
  const [search, setSearch] = useState('')
  const [showColMenu, setShowColMenu] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)

  const defaultVisible = columns.filter(c => c.hideable !== false).map(c => c.key)
  const [visible, setVisible] = useState<string[]>(() => {
    try {
      const saved = localStorage.getItem(`columns:${storageKey}`)
      if (saved) {
        const parsed = JSON.parse(saved)
        if (Array.isArray(parsed)) return parsed
      }
    } catch {
      // ignore corrupt cache
    }
    return defaultVisible
  })

  useEffect(() => {
    localStorage.setItem(`columns:${storageKey}`, JSON.stringify(visible))
  }, [visible, storageKey])

  useEffect(() => {
    const onClickOutside = (e: Event) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setShowColMenu(false)
      }
    }
    document.addEventListener('mousedown', onClickOutside)
    document.addEventListener('touchstart', onClickOutside)
    return () => {
      document.removeEventListener('mousedown', onClickOutside)
      document.removeEventListener('touchstart', onClickOutside)
    }
  }, [])

  const cellValue = (row: any, col: TaskColumnDef): string => {
    if (col.csv) return col.csv(row)
    if (col.render) {
      const rendered = col.render(row)
      if (rendered === null || rendered === undefined) return ''
      return String(rendered)
    }
    const raw = row[col.key]
    return raw === null || raw === undefined ? '' : String(raw)
  }

  const filtered = useMemo(() => {
    let list = rows
    if (statusFilter) {
      list = list.filter(r => r.status === statusFilter)
    }
    const q = search.trim().toLowerCase()
    if (!q) return list
    return list.filter(row =>
      columns.some(col => cellValue(row, col).toLowerCase().includes(q))
    )
  }, [rows, search, columns, statusFilter])

  const toggleColumn = (key: string) => {
    setVisible(prev =>
      prev.includes(key) ? prev.filter(k => k !== key) : [...prev, key]
    )
  }

  const exportCsv = () => {
    const visCols = columns.filter(c => visible.includes(c.key))
    const header = visCols.map(c => `"${c.label.replace(/"/g, '""')}"`).join(',')
    const lines = filtered.map(row =>
      visCols.map(c => `"${cellValue(row, c).replace(/"/g, '""')}"`).join(',')
    )
    const blob = new Blob([[header, ...lines].join('\n')], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${storageKey}_${new Date().toISOString().slice(0, 10)}.csv`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }

  const visibleColumns = columns.filter(c => visible.includes(c.key))
  const colSpan = visibleColumns.length + (actions ? 1 : 0)

  return (
    <div>
      <div className="card-header" style={{ flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
          <input
            type="text"
            className="form-input table-toolbar-search"
            placeholder={t('taskDashboard.searchPlaceholder')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {onStatusChange && (
            <select
              className="form-select table-toolbar-select"
              value={statusFilter || ''}
              onChange={(e) => onStatusChange(e.target.value || null)}
            >
              <option value="">{t('taskDashboard.allStatuses')}</option>
              <option value="open">{t('taskDashboard.open')}</option>
              <option value="review">{t('taskDashboard.review')}</option>
              <option value="owned">{t('taskDashboard.owned')}</option>
              <option value="completed">{t('taskDashboard.completed')}</option>
              <option value="closed">{t('taskDashboard.closed')}</option>
            </select>
          )}
          <div style={{ position: 'relative' }} ref={menuRef}>
            <button
              className="btn btn-sm btn-secondary"
              onClick={() => setShowColMenu(!showColMenu)}
            >
              {t('taskDashboard.columns')}
            </button>
            {showColMenu && (
              <div className="column-popover">
                {columns.map(c => (
                  <label key={c.key} className="column-option">
                    <input
                      type="checkbox"
                      checked={visible.includes(c.key)}
                      onChange={() => toggleColumn(c.key)}
                    />
                    {c.label}
                  </label>
                ))}
              </div>
            )}
          </div>
          <button className="btn btn-sm btn-primary" onClick={exportCsv}>
            {t('taskDashboard.exportCsv')}
          </button>
          <span style={{ opacity: 0.7, fontSize: '0.85rem', marginLeft: '0.5rem' }}>
            {rows.length === 1
              ? t('taskDashboard.taskCountOne', { filtered: filtered.length, total: rows.length })
              : t('taskDashboard.taskCount', { filtered: filtered.length, total: rows.length })}
          </span>
        </div>
      </div>

      <div className="table-responsive">
        <table className="table">
          <thead>
            <tr>
              {visibleColumns.map(c => <th key={c.key}>{c.label}</th>)}
              {actions && <th>{t('taskDashboard.actions')}</th>}
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={colSpan} style={{ textAlign: 'center', padding: '2rem', opacity: 0.6 }}>
                  {emptyMessage ?? t('taskDashboard.empty')}
                </td>
              </tr>
            ) : (
              filtered.map((row, i) => (
                <tr key={row.id ?? i}>
                  {visibleColumns.map(c => (
                    <td key={c.key}>{c.render ? c.render(row) : row[c.key] ?? '-'}</td>
                  ))}
                  {actions && <td>{actions(row)}</td>}
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
