import React, { useEffect, useMemo, useRef, useState } from 'react'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { useModKeyShortcut } from '../hooks/useShortcuts'
import { useTranslation } from '../i18n'
import { hasRole, RoleUser } from '../utils/roles'

export interface CommandItem {
  id: string
  label: string
  path: string
  group: string
  keywords?: string
}

type Translate = (key: string, vars?: Record<string, string | number | Date>) => string

/**
 * Role-filtered navigation commands for the command palette. Mirrors the
 * navbar links and the route guards in App.tsx.
 */
export function buildAppCommands(user: RoleUser | null | undefined, t: Translate): CommandItem[] {
  if (!user) return []
  const group = t('commandPalette.groupNavigation')
  const items: CommandItem[] = []
  const add = (id: string, labelKey: string, path: string) => {
    items.push({
      id,
      label: t(labelKey),
      path,
      group,
      keywords: `${labelKey} ${path}`.toLowerCase(),
    })
  }

  add('workflows', 'nav.workflows', '/workflows')
  add('my-failures', 'nav.myFailures', '/my-failures')
  add('catalog', 'nav.catalog', '/catalog')
  add('offerings', 'nav.offerings', '/offerings')
  add('my-submissions', 'nav.mySubmissions', '/my-submissions')
  add('knowledge-base', 'nav.knowledgeBase', '/kb-browse')
  add('search', 'commandPalette.search', '/search')
  add('notifications', 'commandPalette.notifications', '/notifications')

  if (hasRole(user, 'user')) add('my-tasks', 'nav.myTasks', '/my-tasks')

  if (hasRole(user, 'admin', 'developer', 'staff')) {
    add('tasks', 'nav.tasks', '/tasks')
    add('lookup', 'nav.lookupDirectory', '/lookup')
  }

  if (hasRole(user, 'admin', 'developer')) {
    add('forms', 'nav.forms', '/forms')
    add('marketplace', 'nav.marketplace', '/marketplace')
    add('credentials', 'nav.credentials', '/credentials')
    add('data-explorer', 'nav.dataExplorer', '/admin/data')
    add('sql-views', 'nav.sqlViews', '/admin/views')
    add('reports', 'nav.reports', '/admin/reports')
    add('dashboards', 'nav.dashboards', '/admin/dashboards')
    add('dictionary', 'nav.dataDictionary', '/admin/dictionary')
  }

  if (hasRole(user, 'admin')) {
    add('dashboard', 'nav.dashboard', '/admin')
    add('runs', 'nav.runs', '/admin/runs')
    add('uploads', 'nav.uploads', '/admin/uploads')
    add('webhook-logs', 'nav.webhookLogs', '/admin/webhook-logs')
    add('audit', 'nav.auditTrail', '/admin/audit')
    add('scheduled-reports', 'nav.scheduledReports', '/admin/scheduled-reports')
    add('escalation-rules', 'nav.escalationRules', '/admin/escalation-rules')
    add('where-used', 'nav.whereUsed', '/admin/where-used')
    add('users', 'nav.users', '/admin/users')
    add('groups', 'nav.groups', '/admin/groups')
    add('services', 'nav.services', '/admin/services')
    add('kb-admin', 'nav.knowledgeBase', '/admin/kb')
    add('settings', 'nav.settings', '/settings')
    add('fields', 'nav.fieldManager', '/admin/fields')
    add('roles', 'nav.roles', '/admin/roles')
    add('user-roles', 'nav.userRoles', '/admin/user-roles')
    add('role-permissions', 'nav.rolePermissions', '/admin/role-permissions')
    add('tenants', 'nav.tenants', '/admin/tenants')
    add('bulk-operations', 'nav.bulkOperations', '/admin/bulk-operations')
    add('data-maintenance', 'nav.dataMaintenance', '/admin/data-maintenance')
  }

  if (hasRole(user, 'admin', 'developer', 'cmdb_manager')) {
    add('cmdb-types', 'nav.types', '/cmdb/types')
    add('cmdb-items', 'nav.items', '/cmdb/items')
  }

  return items
}

export const CommandPalette: React.FC<{
  commands: CommandItem[]
  onNavigate: (path: string) => void
}> = ({ commands, onNavigate }) => {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)

  const close = () => {
    setOpen(false)
    setQuery('')
    setActiveIndex(0)
  }
  const dialogRef = useDialogA11y(open ? close : undefined)

  // Ctrl/Cmd+K toggles the palette from any page.
  useModKeyShortcut('k', true, () => setOpen((prev) => !prev))

  // Navbar button opens it without a keyboard.
  useEffect(() => {
    const openRequest = () => setOpen(true)
    window.addEventListener('pw:open-command-palette', openRequest)
    return () => window.removeEventListener('pw:open-command-palette', openRequest)
  }, [])

  useEffect(() => {
    if (open) {
      setQuery('')
      setActiveIndex(0)
      inputRef.current?.focus()
    }
  }, [open])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return commands
    return commands.filter((item) =>
      `${item.label} ${item.group} ${item.keywords ?? ''} ${item.path}`.toLowerCase().includes(q)
    )
  }, [commands, query])

  useEffect(() => {
    setActiveIndex(0)
  }, [query])

  const choose = (item: CommandItem | undefined) => {
    if (!item) return
    onNavigate(item.path)
    close()
  }

  const handleInputKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (filtered.length === 0) return
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveIndex((index) => (index + 1) % filtered.length)
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex((index) => (index - 1 + filtered.length) % filtered.length)
    } else if (event.key === 'Enter') {
      event.preventDefault()
      choose(filtered[activeIndex])
    }
  }

  if (!open) return null

  return (
    <div
      role="presentation"
      onClick={close}
      style={{
        position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.5)',
        display: 'flex', alignItems: 'flex-start', justifyContent: 'center',
        paddingTop: '10vh', zIndex: 1500,
      }}
    >
      <div
        ref={dialogRef}
        className="card command-palette"
        onClick={(event) => event.stopPropagation()}
        style={{ maxWidth: '560px', width: '92%', padding: '1rem' }}
      >
        <h3 className="card-title" style={{ margin: '0 0 0.5rem' }}>
          {t('commandPalette.title')}
        </h3>
        <input
          ref={inputRef}
          type="text"
          className="form-input"
          role="combobox"
          aria-expanded="true"
          aria-controls="command-palette-list"
          aria-label={t('commandPalette.title')}
          placeholder={t('commandPalette.placeholder')}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={handleInputKeyDown}
        />
        <div
          id="command-palette-list"
          role="listbox"
          aria-label={t('commandPalette.title')}
          style={{ maxHeight: '320px', overflowY: 'auto', marginTop: '0.5rem' }}
        >
          {filtered.length === 0 && (
            <div style={{ padding: '0.75rem', color: '#7f8c8d' }}>{t('commandPalette.noResults')}</div>
          )}
          {filtered.map((item, index) => (
            <button
              key={item.id}
              type="button"
              role="option"
              aria-selected={index === activeIndex}
              onClick={() => choose(item)}
              onMouseEnter={() => setActiveIndex(index)}
              style={{
                display: 'flex', justifyContent: 'space-between', alignItems: 'center',
                width: '100%', textAlign: 'left', padding: '0.5rem 0.75rem',
                border: 'none', borderRadius: '4px', cursor: 'pointer',
                background: index === activeIndex ? 'var(--primary, #3498db)' : 'transparent',
                color: index === activeIndex ? '#fff' : 'inherit',
              }}
            >
              <span>{item.label}</span>
              <span style={{ fontSize: '0.75rem', opacity: 0.7 }}>{item.path}</span>
            </button>
          ))}
        </div>
        <div style={{ marginTop: '0.5rem', fontSize: '0.75rem', color: '#7f8c8d' }}>
          {t('commandPalette.hint')}
        </div>
      </div>
    </div>
  )
}
