import React, { useEffect, useRef, useState } from 'react'
import { Routes, Route, Navigate, Link, useNavigate, useLocation } from 'react-router-dom'
import api, { hasStoredToken } from './services/api'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { notificationApi } from './services/api'
import { AuthProvider, useAuth, LoginForm, RegisterForm, ForgotPasswordForm, ResetPasswordForm, roleDefaultPath } from './components/Auth'
import { hasRole, userRoles } from './utils/roles'
import { BrandingProvider, useBranding } from './components/Branding'
import { TenantSwitcher } from './components/TenantSwitcher'
import { SessionsPanel } from './components/SessionsPanel'
import { MfaModal } from './components/MfaModal'
import { SsoCallback } from './components/SsoCallback'
import { ThemeToggle } from './components/ThemeToggle'
import { NavDropdown } from './components/NavDropdown'
import { AppDialogHost } from './components/AppDialogs'
import { CommandPalette, buildAppCommands } from './components/CommandPalette'
import { useDialogA11y } from './hooks/useDialogA11y'
import { LanguageSelector } from './components/LanguageSelector'
import { I18nProvider, useTranslation } from './i18n'
import { WorkflowList } from './pages/WorkflowList'
import { WorkflowDetail } from './pages/WorkflowDetail'
import { WorkflowDesigner } from './pages/WorkflowDesigner'
import { RunMonitor } from './pages/RunMonitor'
import { AdminDashboard } from './pages/AdminDashboard'
import { AuditTrailPage } from './pages/AuditTrailPage'
import { ScheduledReportsPage } from './pages/ScheduledReportsPage'
import { EscalationRulesPage } from './pages/EscalationRulesPage'
import { WhereUsedPage } from './pages/WhereUsedPage'
import { LookupDirectoryPage } from './pages/LookupDirectoryPage'
import { CredentialsPage } from './pages/CredentialsPage'
import { WorkflowRunsAdmin } from './pages/WorkflowRunsAdmin'
import { UploadsAdmin } from './pages/UploadsAdmin'
import { WebhookLogsAdmin } from './pages/WebhookLogsAdmin'
import { NotificationsPage } from './pages/NotificationsPage'
import { AdminTaskDashboard } from './pages/AdminTaskDashboard'
import { RoleTaskDashboard } from './pages/RoleTaskDashboard'
import { TaskDetail } from './pages/TaskDetail'
import { Portal } from './pages/Portal'
import { UsersPage } from './pages/UsersPage'
import { GroupsPage } from './pages/GroupsPage'
import { FormDesigner } from './pages/FormDesigner'
import { SettingsPage } from './pages/SettingsPage'
import { FieldManager } from './pages/FieldManager'
import { FieldDictionary } from './pages/FieldDictionary'
import { RoleManager } from './pages/RoleManager'
import { UserRoleManager } from './pages/UserRoleManager'
import { RolePermissionsPage } from './pages/RolePermissionsPage'
import { TenantAdminPage } from './pages/TenantAdminPage'
import { BulkOperationsPage } from './pages/BulkOperationsPage'
import { SearchPage } from './pages/SearchPage'
import { ReportBuilder } from './pages/ReportBuilder'
import { ReportDashboards } from './pages/ReportDashboards'
import { DataMaintenanceConsole } from './pages/DataMaintenanceConsole'
import { DataExplorer } from './pages/DataExplorer'
import { WorkflowImportExport } from './pages/WorkflowImportExport'
import { SQLViewManager } from './pages/SQLViewManager'
import { Marketplace } from './pages/Marketplace'
import { CITypeManager } from './pages/CITypeManager'
import { CIRelationships } from './pages/CIRelationships'
import { CIDependencyGraphPage } from './pages/CIDependencyGraphPage'
import { CIBulkImport } from './pages/CIBulkImport'
import { CItemList } from './pages/CItemList'
import { MySubmissions } from './pages/MySubmissions'
import { FailedRunsPage } from './pages/FailedRunsPage'
import { ServiceManager } from './pages/ServiceManager'
import { ServiceCatalog } from './pages/ServiceCatalog'
import { KBArticleViewer } from './pages/KBArticleViewer'
import { KBManagement } from './pages/KBManagement'
import { KBBrowse } from './pages/KBBrowse'
import { PortfolioPage } from './pages/PortfolioPage'
import { CalendarPage } from './pages/CalendarPage'
import { EmailTemplatesPage } from './pages/EmailTemplatesPage'


const ProtectedRoute: React.FC<{children: React.ReactNode}> = ({ children }) => {
  const { isAuthenticated } = useAuth()
  if (!isAuthenticated) {
    return <Navigate to="/login" replace />
  }
  return <>{children}</>
}

const RoleRoute: React.FC<{roles: string[]; children: React.ReactNode}> = ({ roles, children }) => {
  const { user } = useAuth()
  if (!user || !hasRole(user, ...roles)) {
    return <Navigate to={user ? roleDefaultPath(user) : '/login'} replace />
  }
  return <>{children}</>
}

const PublicRoute: React.FC<{children: React.ReactNode}> = ({ children }) => {
  const { isAuthenticated, user } = useAuth()
  if (isAuthenticated) {
    return <Navigate to={user ? roleDefaultPath(user) : '/workflows'} replace />
  }
  return <>{children}</>
}

const SetupCheck: React.FC<{children: React.ReactNode}> = ({ children }) => {
  const [setupRequired, setSetupRequired] = useState(false)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    checkSetup()
  }, [])

  const checkSetup = async () => {
    try {
      if (hasStoredToken()) {
        setLoading(false)
        return
      }
      
      const response = await api.get(`/auth/setup-required`)
      setSetupRequired(response.data.setup_required)
    } catch (error) {
      console.error('Failed to check setup status:', error)
    } finally {
      setLoading(false)
    }
  }

  if (loading) {
    return <div className="loading">Checking setup...</div>
  }

  if (setupRequired) {
    return <RegisterForm />
  }

  return <>{children}</>
}

const RoleAwareNav: React.FC = () => {
  const { user } = useAuth()
  const { t } = useTranslation()
  const navigate = useNavigate()
  const location = useLocation()
  if (!user) return null

  const handleFormsClick = (e: React.MouseEvent) => {
    e.preventDefault()
    if (location.pathname === '/forms') {
      navigate('/forms', { replace: true })
    } else {
      navigate('/forms')
    }
  }

  const isPowerUser = hasRole(user, 'admin', 'developer')
  const canSeeTasks = hasRole(user, 'admin', 'developer', 'staff')
  const canAccessCmdb = hasRole(user, 'admin', 'developer', 'cmdb_manager')

  return (
    <>
      {/* ── Core links (always visible) ── */}
      {hasRole(user, 'admin') && <Link to="/admin">{t('nav.dashboard')}</Link>}
      {canSeeTasks && <Link to="/tasks">{t('nav.tasks')}</Link>}
      {canSeeTasks && <Link to="/lookup">{t('nav.lookupDirectory')}</Link>}
      <Link to="/portfolio">{t('nav.portfolio')}</Link>
      <Link to="/calendar">{t('nav.calendar')}</Link>
      <Link to="/catalog">{t('nav.catalog')}</Link>
      <Link to="/offerings">{t('nav.offerings')}</Link>
      <Link to="/my-submissions">{t('nav.mySubmissions')}</Link>
      <Link to="/my-failures">{t('nav.myFailures')}</Link>
      <Link to="/kb-browse">{t('nav.knowledgeBase')}</Link>

      {/* ── Admin dropdown ── */}
      {hasRole(user, 'admin') && (
        <NavDropdown label={t('nav.admin')}>
          <Link to="/admin/runs" onClick={() => navigate('/admin/runs')}>{t('nav.runs')}</Link>
          <Link to="/admin/uploads" onClick={() => navigate('/admin/uploads')}>{t('nav.uploads')}</Link>
          <Link to="/admin/webhook-logs" onClick={() => navigate('/admin/webhook-logs')}>{t('nav.webhookLogs')}</Link>
          <Link to="/admin/audit" onClick={() => navigate('/admin/audit')}>{t('nav.auditTrail')}</Link>
          <Link to="/admin/scheduled-reports" onClick={() => navigate('/admin/scheduled-reports')}>{t('nav.scheduledReports')}</Link>
          <Link to="/admin/escalation-rules" onClick={() => navigate('/admin/escalation-rules')}>{t('nav.escalationRules')}</Link>
          <Link to="/admin/where-used" onClick={() => navigate('/admin/where-used')}>{t('nav.whereUsed')}</Link>
          <Link to="/admin/users" onClick={() => navigate('/admin/users')}>{t('nav.users')}</Link>
          <Link to="/admin/groups" onClick={() => navigate('/admin/groups')}>{t('nav.groups')}</Link>
          <Link to="/admin/services" onClick={() => navigate('/admin/services')}>{t('nav.services')}</Link>
          <Link to="/admin/kb" onClick={() => navigate('/admin/kb')}>{t('nav.knowledgeBase')}</Link>
          <Link to="/settings" onClick={() => navigate('/settings')}>{t('nav.settings')}</Link>
          <Link to="/admin/fields" onClick={() => navigate('/admin/fields')}>{t('nav.fieldManager')}</Link>
          <Link to="/admin/dictionary" onClick={() => navigate('/admin/dictionary')}>{t('nav.dataDictionary')}</Link>
          <Link to="/admin/roles" onClick={() => navigate('/admin/roles')}>{t('nav.roles')}</Link>
          <Link to="/admin/user-roles" onClick={() => navigate('/admin/user-roles')}>{t('nav.userRoles')}</Link>
          <Link to="/admin/role-permissions" onClick={() => navigate('/admin/role-permissions')}>{t('nav.rolePermissions')}</Link>
          <Link to="/admin/tenants" onClick={() => navigate('/admin/tenants')}>{t('nav.tenants')}</Link>
          <Link to="/admin/bulk-operations" onClick={() => navigate('/admin/bulk-operations')}>{t('nav.bulkOperations')}</Link>
          <Link to="/admin/reports" onClick={() => navigate('/admin/reports')}>{t('nav.reports')}</Link>
          <Link to="/admin/dashboards" onClick={() => navigate('/admin/dashboards')}>{t('nav.dashboards')}</Link>
          <Link to="/admin/data-maintenance" onClick={() => navigate('/admin/data-maintenance')}>{t('nav.dataMaintenance')}</Link>
          <Link to="/admin/email-templates" onClick={() => navigate('/admin/email-templates')}>{t('nav.emailTemplates')}</Link>
        </NavDropdown>
      )}

      {/* ── Develop dropdown ── */}
      {isPowerUser && (
        <NavDropdown label={t('nav.develop')}>
          <Link to="/workflows" onClick={() => navigate('/workflows')}>{t('nav.workflows')}</Link>
          <a href="/forms" onClick={handleFormsClick} style={{ color: 'inherit', textDecoration: 'none' }}>{t('nav.forms')}</a>
          <Link to="/marketplace" onClick={() => navigate('/marketplace')}>{t('nav.marketplace')}</Link>
          <Link to="/admin/data" onClick={() => navigate('/admin/data')}>{t('nav.dataExplorer')}</Link>
          <Link to="/admin/views" onClick={() => navigate('/admin/views')}>{t('nav.sqlViews')}</Link>
          <Link to="/credentials" onClick={() => navigate('/credentials')}>{t('nav.credentials')}</Link>
          <Link to="/admin/email-templates" onClick={() => navigate('/admin/email-templates')}>{t('nav.emailTemplates')}</Link>
        </NavDropdown>
      )}

      {/* ── CMDB dropdown ── */}
      {canAccessCmdb && (
        <NavDropdown label={t('nav.cmdb')}>
          <Link to="/cmdb/types" onClick={() => navigate('/cmdb/types')}>{t('nav.types')}</Link>
          <Link to="/cmdb/items" onClick={() => navigate('/cmdb/items')}>{t('nav.items')}</Link>
        </NavDropdown>
      )}

      {/* ── My Tasks (user role only) ── */}
      {hasRole(user, 'user') && <Link to="/my-tasks">{t('nav.myTasks')}</Link>}
    </>
  )
}

const RoleDefault: React.FC = () => {
  const { user } = useAuth()
  const navigate = useNavigate()
  
  useEffect(() => {
    if (!user) return
    
    const target = roleDefaultPath(user)
    
    if (window.location.pathname === '/') {
      navigate(target, { replace: true })
    }
  }, [user, navigate])
  
  return null
}

const Navbar: React.FC = () => {
  const { branding } = useBranding()
  const { t } = useTranslation()
  const { user, logout, tenants } = useAuth()
  const navigate = useNavigate()
  const [navSearch, setNavSearch] = useState('')
  const [showPwdModal, setShowPwdModal] = useState(false)
  const [showSessionsModal, setShowSessionsModal] = useState(false)
  const [showMfaModal, setShowMfaModal] = useState(false)
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [userMenuOpen, setUserMenuOpen] = useState(false)
  const userMenuRef = useRef<HTMLDivElement>(null)
  const [pwdForm, setPwdForm] = useState({ old_password: '', new_password: '', confirm_password: '' })
  const [pwdMsg, setPwdMsg] = useState('')
  // UX finding: styling was chosen with pwdMsg.includes('successfully'), which
  // treats the German success text as an error. Track the outcome explicitly.
  const [pwdSuccess, setPwdSuccess] = useState(false)
  const [pwdLoading, setPwdLoading] = useState(false)
  const pwdDialogRef = useDialogA11y(() => setShowPwdModal(false))
  const sessionsDialogRef = useDialogA11y(() => setShowSessionsModal(false))

  const userMenuTriggerRef = useRef<HTMLButtonElement>(null)
  const userMenuItems = () =>
    Array.from(userMenuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])
  const focusUserMenuItem = (index: number) => {
    const items = userMenuItems()
    if (items.length === 0) return
    items[(index + items.length) % items.length].focus()
  }
  const openUserMenuAt = (index: number) => {
    setUserMenuOpen(true)
    setTimeout(() => focusUserMenuItem(index), 0)
  }

  // Close the user menu on outside click, touch, or Escape.
  useEffect(() => {
    if (!userMenuOpen) return
    const handler = (e: Event) => {
      if (userMenuRef.current && !userMenuRef.current.contains(e.target as Node)) {
        setUserMenuOpen(false)
      }
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setUserMenuOpen(false)
        userMenuTriggerRef.current?.focus()
      }
    }
    document.addEventListener('mousedown', handler)
    document.addEventListener('touchstart', handler)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', handler)
      document.removeEventListener('touchstart', handler)
      document.removeEventListener('keydown', onKey)
    }
  }, [userMenuOpen])

  const handlePasswordChange = async (e: React.FormEvent) => {
    e.preventDefault()
    setPwdMsg('')
    setPwdSuccess(false)
    if (pwdForm.new_password !== pwdForm.confirm_password) {
      setPwdMsg(t('password.mismatch'))
      return
    }
    setPwdLoading(true)
    try {
      const { authApi } = await import('./services/api')
      const res = await authApi.changePassword({
        old_password: pwdForm.old_password,
        new_password: pwdForm.new_password,
      })
      if (!res.data) throw new Error('Failed to change password')
      setPwdSuccess(true)
      setPwdMsg(t('password.success'))
      setPwdForm({ old_password: '', new_password: '', confirm_password: '' })
      setTimeout(() => setShowPwdModal(false), 1500)
    } catch (err: any) {
      setPwdMsg(err.message || t('password.failed'))
    } finally {
      setPwdLoading(false)
    }
  }

  return (
    <nav className="navbar">
      <div className="nav-brand">
        <Link to="/" style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', color: 'white', textDecoration: 'none' }}>
          {branding.logo_url && (
            <img src={branding.logo_url} alt="logo" className="brand-logo" style={{ height: '32px' }} />
          )}
          <h1>{branding.system_name || 'Instant Workflow'}</h1>
        </Link>
      </div>
      {user && (
        <form
          className="nav-search"
          onSubmit={(e) => {
            e.preventDefault()
            const q = navSearch.trim()
            if (q) {
              navigate(`/search?q=${encodeURIComponent(q)}`)
              setNavSearch('')
              setMobileNavOpen(false)
            }
          }}
        >
          <input
            type="search"
            className="nav-search-input"
            placeholder={t('nav.searchPlaceholder')}
            aria-label={t('nav.searchLabel')}
            value={navSearch}
            onChange={(e) => setNavSearch(e.target.value)}
          />
        </form>
      )}
      {user && (
        <button
          type="button"
          className="btn btn-sm btn-secondary nav-palette-button"
          title={t('commandPalette.open')}
          aria-label={t('commandPalette.open')}
          onClick={() => window.dispatchEvent(new Event('pw:open-command-palette'))}
          style={{ marginRight: '0.5rem' }}
        >
          {t('commandPalette.button')} <kbd style={{ marginLeft: '0.25rem' }}>Ctrl K</kbd>
        </button>
      )}
      <button
        type="button"
        className="nav-toggle"
        aria-expanded={mobileNavOpen}
        aria-controls="main-nav"
        onClick={() => setMobileNavOpen((open) => !open)}
      >
        {mobileNavOpen ? t('nav.closeMenu') : t('nav.menu')}
      </button>
      <div id="main-nav" className={`nav-links${mobileNavOpen ? ' open' : ''}`}>
        {user && (
          <>
            <RoleAwareNav />
          </>
        )}
      </div>
      {/* Right side: user controls */}
      {user && (
        <div className="nav-user-controls">
          <NotificationBell />
          <TenantSwitcher />
          <div className="nav-user-menu" ref={userMenuRef}>
            <button
              ref={userMenuTriggerRef}
              type="button"
              className="nav-dropdown-trigger"
              aria-haspopup="menu"
              aria-expanded={userMenuOpen}
              aria-controls="user-menu"
              onClick={() => setUserMenuOpen((open) => !open)}
              onKeyDown={(e) => {
                if (e.key === 'ArrowDown') {
                  e.preventDefault()
                  if (userMenuOpen) focusUserMenuItem(0)
                  else openUserMenuAt(0)
                } else if (e.key === 'ArrowUp') {
                  e.preventDefault()
                  if (userMenuOpen) focusUserMenuItem(-1)
                  else openUserMenuAt(-1)
                }
              }}
            >
              {user.full_name || user.username} ({userRoles(user).join(', ')})
              <span style={{ fontSize: '0.6rem' }}>{userMenuOpen ? '\u25b2' : '\u25bc'}</span>
            </button>
            {userMenuOpen && (
              <div
                id="user-menu"
                className="nav-user-menu-panel"
                role="menu"
                onKeyDown={(e) => {
                  const items = userMenuItems()
                  const current = items.indexOf(document.activeElement as HTMLElement)
                  if (e.key === 'ArrowDown') {
                    e.preventDefault()
                    focusUserMenuItem(current + 1)
                  } else if (e.key === 'ArrowUp') {
                    e.preventDefault()
                    focusUserMenuItem(current - 1)
                  } else if (e.key === 'Home') {
                    e.preventDefault()
                    focusUserMenuItem(0)
                  } else if (e.key === 'End') {
                    e.preventDefault()
                    focusUserMenuItem(-1)
                  } else if (e.key === 'Tab') {
                    setUserMenuOpen(false)
                  }
                }}
              >
                <button
                  type="button"
                  role="menuitem"
                  className="nav-user-menu-item"
                  onClick={() => { setUserMenuOpen(false); setShowPwdModal(true) }}
                >
                  {t('nav.changePassword')}
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="nav-user-menu-item"
                  onClick={() => { setUserMenuOpen(false); setShowMfaModal(true) }}
                >
                  {t('mfa.button')}
                </button>
                <button
                  type="button"
                  role="menuitem"
                  className="nav-user-menu-item"
                  onClick={() => { setUserMenuOpen(false); setShowSessionsModal(true) }}
                >
                  {t('nav.sessions')}
                </button>
                <div className="nav-user-menu-divider" />
                <div className="nav-user-menu-row">
                  <LanguageSelector compact />
                </div>
                <div className="nav-user-menu-row">
                  <ThemeToggle compact />
                </div>
                <div className="nav-user-menu-divider" />
                <button
                  type="button"
                  role="menuitem"
                  className="nav-user-menu-item"
                  onClick={() => { setUserMenuOpen(false); logout() }}
                >
                  {t('nav.logout')}
                </button>
              </div>
            )}
          </div>
        </div>
      )}

      {showPwdModal && (
        <div style={{
          position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
          background: 'rgba(0,0,0,0.5)', display: 'flex',
          alignItems: 'center', justifyContent: 'center', zIndex: 1000
        }} onClick={() => setShowPwdModal(false)}>
          <div ref={pwdDialogRef} className="card modal-card" onClick={e => e.stopPropagation()}>
            <h3 className="card-title">{t('password.title')}</h3>
            {pwdMsg && (
              <div style={{ marginBottom: '1rem', padding: '0.5rem', borderRadius: '4px', backgroundColor: pwdSuccess ? '#d4edda' : '#f8d7da', color: pwdSuccess ? '#155724' : '#721c24' }}>
                {pwdMsg}
              </div>
            )}
            <form onSubmit={handlePasswordChange}>
              <div className="form-group">
                <label className="form-label">{t('password.current')}</label>
                <input
                  type="password"
                  className="form-input"
                  value={pwdForm.old_password}
                  onChange={e => setPwdForm({ ...pwdForm, old_password: e.target.value })}
                  required
                />
              </div>
              <div className="form-group">
                <label className="form-label">{t('password.new')}</label>
                <input
                  type="password"
                  className="form-input"
                  value={pwdForm.new_password}
                  onChange={e => setPwdForm({ ...pwdForm, new_password: e.target.value })}
                  required
                  minLength={4}
                />
              </div>
              <div className="form-group">
                <label className="form-label">{t('password.confirm')}</label>
                <input
                  type="password"
                  className="form-input"
                  value={pwdForm.confirm_password}
                  onChange={e => setPwdForm({ ...pwdForm, confirm_password: e.target.value })}
                  required
                  minLength={4}
                />
              </div>
              <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
                <button type="submit" className="btn btn-primary" disabled={pwdLoading}>
                  {pwdLoading ? t('password.changing') : t('password.change')}
                </button>
                <button type="button" className="btn btn-secondary" onClick={() => setShowPwdModal(false)}>{t('common.cancel')}</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {showMfaModal && <MfaModal onClose={() => setShowMfaModal(false)} />}

      {showSessionsModal && (
        <div style={{
          position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
          background: 'rgba(0,0,0,0.5)', display: 'flex',
          alignItems: 'center', justifyContent: 'center', zIndex: 1000
        }} onClick={() => setShowSessionsModal(false)}>
          <div ref={sessionsDialogRef} className="card modal-card" style={{ maxWidth: '640px', width: '90%' }} onClick={e => e.stopPropagation()}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
              <h3 className="card-title" style={{ margin: 0 }}>{t('sessions.title')}</h3>
              <button type="button" className="btn btn-sm btn-secondary" onClick={() => setShowSessionsModal(false)}>{t('common.close')}</button>
            </div>
            <SessionsPanel
              onSignOutAll={() => {
                setShowSessionsModal(false)
                logout()
              }}
            />
          </div>
        </div>
      )}
    </nav>
  )
}

const NotificationBell: React.FC = () => {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { data } = useQuery({
    queryKey: ['notification-unread-global'],
    queryFn: async () => (await notificationApi.unreadCount()).data as { unread: number },
    refetchInterval: 20000,
  })
  const unread = data?.unread ?? 0
  const previousUnread = useRef<number | null>(null)

  // Browser notification for new bell items (failed runs, due tasks). The
  // permission prompt is owned by the browser; when already granted, show the
  // latest unread item as a native notification and focus the inbox on click.
  useEffect(() => {
    const previous = previousUnread.current
    previousUnread.current = unread
    if (previous === null || unread <= previous) return
    if (typeof Notification === 'undefined' || Notification.permission !== 'granted') return
    void notificationApi.list({ page: 1, page_size: 1, unread: true }).then((res) => {
      const item = res.data?.items?.[0]
      if (!item) return
      const popup = new Notification(item.title || t('notifications.title'), {
        body: item.message || '',
        tag: `iw-notification-${item.id}`,
      })
      popup.onclick = () => {
        window.focus()
        navigate('/notifications')
        popup.close()
      }
    }).catch(() => {})
  }, [unread, navigate, t])

  return (
    <Link
      to="/notifications"
      className="nav-link bell"
      style={{ position: 'relative', display: 'flex', alignItems: 'center', color: 'white', textDecoration: 'none', fontSize: '1.1rem' }}
      title={t('notifications.title')}
      aria-label={t('notifications.title')}
    >
      <svg
        width="20"
        height="20"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
        <path d="M13.73 21a2 2 0 0 1-3.46 0" />
      </svg>
      {unread > 0 && (
        <span
          style={{
            position: 'absolute', top: '-6px', right: '-8px',
            background: '#e74c3c', color: 'white', borderRadius: '10px',
            fontSize: '0.65rem', fontWeight: '700', minWidth: '16px', height: '16px',
            display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '0 4px',
          }}
        >
          {unread > 99 ? '99+' : unread}
        </span>
      )}
    </Link>
  )
}

const AppContent: React.FC = () => {
  const { user, isAuthenticated, initializing } = useAuth()
  const { t } = useTranslation()
  const navigate = useNavigate()

  if (initializing) {
    return <div className="loading">{t('common.loading')}</div>
  }

  if (!isAuthenticated || !user) {
    return (
      <Routes>
        <Route path="/login" element={<PublicRoute><LoginForm /></PublicRoute>} />
        <Route path="/sso-callback" element={<SsoCallback />} />
        <Route path="/register" element={<SetupCheck><RegisterForm /></SetupCheck>} />
        <Route path="/forgot-password" element={<ForgotPasswordForm />} />
        <Route path="/reset-password" element={<ResetPasswordForm />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    )
  }

  return (
    <div className="app">
      <Navbar />
      
      <main className="main-content">
        <Routes>
          <Route path="/forgot-password" element={<ForgotPasswordForm />} />
          <Route path="/reset-password" element={<ResetPasswordForm />} />
          <Route path="/" element={<ProtectedRoute><RoleDefault /></ProtectedRoute>} />
          <Route path="/workflows" element={<ProtectedRoute><WorkflowList /></ProtectedRoute>} />
          <Route path="/workflows/:id" element={<ProtectedRoute><WorkflowDetail /></ProtectedRoute>} />
          <Route path="/workflows/:id/design" element={<RoleRoute roles={['admin', 'developer']}><WorkflowDesigner /></RoleRoute>} />
          <Route path="/workflows/import" element={<RoleRoute roles={['admin', 'developer']}><WorkflowImportExport /></RoleRoute>} />
          <Route path="/runs/:runId" element={<ProtectedRoute><RunMonitor /></ProtectedRoute>} />
          <Route path="/admin" element={<RoleRoute roles={['admin']}><AdminDashboard /></RoleRoute>} />
          <Route path="/admin/users" element={<RoleRoute roles={['admin']}><UsersPage /></RoleRoute>} />
          <Route path="/admin/groups" element={<RoleRoute roles={['admin']}><GroupsPage /></RoleRoute>} />
          <Route path="/admin/runs" element={<RoleRoute roles={['admin']}><WorkflowRunsAdmin /></RoleRoute>} />
          <Route path="/admin/uploads" element={<RoleRoute roles={['admin']}><UploadsAdmin /></RoleRoute>} />
          <Route path="/admin/webhook-logs" element={<RoleRoute roles={['admin']}><WebhookLogsAdmin /></RoleRoute>} />
          <Route path="/admin/audit" element={<RoleRoute roles={['admin']}><AuditTrailPage /></RoleRoute>} />
          <Route path="/admin/scheduled-reports" element={<RoleRoute roles={['admin']}><ScheduledReportsPage /></RoleRoute>} />
          <Route path="/admin/escalation-rules" element={<RoleRoute roles={['admin']}><EscalationRulesPage /></RoleRoute>} />
          <Route path="/admin/where-used" element={<RoleRoute roles={['admin']}><WhereUsedPage /></RoleRoute>} />
          <Route path="/lookup" element={<RoleRoute roles={['admin', 'developer', 'staff']}><LookupDirectoryPage /></RoleRoute>} />
          <Route path="/credentials" element={<RoleRoute roles={['admin', 'developer']}><CredentialsPage /></RoleRoute>} />
          <Route path="/notifications" element={<ProtectedRoute><NotificationsPage /></ProtectedRoute>} />
          <Route path="/admin/tasks" element={<RoleRoute roles={['admin']}><AdminTaskDashboard /></RoleRoute>} />
          <Route path="/admin/services" element={<RoleRoute roles={['admin']}><ServiceManager /></RoleRoute>} />
          <Route path="/admin/kb" element={<RoleRoute roles={['admin']}><KBManagement /></RoleRoute>} />
          <Route path="/tasks" element={<RoleRoute roles={['admin', 'developer', 'staff']}><RoleTaskDashboard role="developer" title="Tasks" /></RoleRoute>} />
          <Route path="/my-tasks" element={<ProtectedRoute><RoleTaskDashboard role="user" title="My Tasks" /></ProtectedRoute>} />
          <Route path="/tasks/:id" element={<ProtectedRoute><TaskDetail /></ProtectedRoute>} />
          <Route path="/catalog" element={<ProtectedRoute><ServiceCatalog /></ProtectedRoute>} />
          <Route path="/kb-browse" element={<ProtectedRoute><KBBrowse /></ProtectedRoute>} />
          <Route path="/kb/:slug" element={<ProtectedRoute><KBArticleViewer /></ProtectedRoute>} />
          <Route path="/offerings" element={<ProtectedRoute><Portal /></ProtectedRoute>} />
          <Route path="/my-submissions" element={<ProtectedRoute><MySubmissions /></ProtectedRoute>} />
          <Route path="/my-failures" element={<ProtectedRoute><FailedRunsPage /></ProtectedRoute>} />
          <Route path="/forms" element={<ProtectedRoute><FormDesigner /></ProtectedRoute>} />
          <Route path="/portfolio" element={<ProtectedRoute><PortfolioPage /></ProtectedRoute>} />
          <Route path="/calendar" element={<ProtectedRoute><CalendarPage /></ProtectedRoute>} />
          <Route path="/admin/email-templates" element={<RoleRoute roles={['admin', 'developer']}><EmailTemplatesPage /></RoleRoute>} />
          <Route path="/settings" element={<RoleRoute roles={['admin']}><SettingsPage /></RoleRoute>} />
<Route path="/admin/data" element={<RoleRoute roles={['admin', 'developer']}><DataExplorer /></RoleRoute>} />
          <Route path="/admin/views" element={<RoleRoute roles={['admin', 'developer']}><SQLViewManager /></RoleRoute>} />
<Route path="/admin/fields" element={<RoleRoute roles={['admin']}><FieldManager /></RoleRoute>} />
          <Route path="/admin/dictionary" element={<RoleRoute roles={['admin', 'developer']}><FieldDictionary /></RoleRoute>} />
          <Route path="/admin/roles" element={<RoleRoute roles={['admin']}><RoleManager /></RoleRoute>} />
          <Route path="/admin/user-roles" element={<RoleRoute roles={['admin']}><UserRoleManager /></RoleRoute>} />
          <Route path="/admin/role-permissions" element={<RoleRoute roles={['admin']}><RolePermissionsPage /></RoleRoute>} />
          <Route path="/admin/tenants" element={<RoleRoute roles={['admin']}><TenantAdminPage /></RoleRoute>} />
          <Route path="/admin/bulk-operations" element={<RoleRoute roles={['admin']}><BulkOperationsPage /></RoleRoute>} />
          <Route path="/search" element={<ProtectedRoute><SearchPage /></ProtectedRoute>} />
          <Route path="/admin/reports" element={<RoleRoute roles={['admin', 'developer']}><ReportBuilder /></RoleRoute>} />
          <Route path="/admin/dashboards" element={<RoleRoute roles={['admin', 'developer']}><ReportDashboards /></RoleRoute>} />
          <Route path="/admin/data-maintenance" element={<RoleRoute roles={['admin']}><DataMaintenanceConsole /></RoleRoute>} />
          <Route path="/marketplace" element={<RoleRoute roles={['admin', 'developer']}><Marketplace /></RoleRoute>} />
          <Route path="/cmdb/types" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CITypeManager /></RoleRoute>} />
          <Route path="/cmdb/items" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CItemList /></RoleRoute>} />
          <Route path="/cmdb/items/:id" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CItemList /></RoleRoute>} />
          <Route path="/cmdb/items/:id/relationships" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CIRelationships /></RoleRoute>} />
          <Route path="/cmdb/items/:id/graph" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CIDependencyGraphPage /></RoleRoute>} />
          <Route path="/cmdb/items/bulk-import/:typeKey" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CIBulkImport /></RoleRoute>} />
          <Route path="/login" element={<Navigate to={roleDefaultPath(user)} replace />} />
          <Route path="*" element={<Navigate to={roleDefaultPath(user)} replace />} />
        </Routes>
      </main>
      {user && (
        <CommandPalette
          commands={buildAppCommands(user, t)}
          onNavigate={(path) => navigate(path)}
        />
      )}
    </div>
  )
}

const App: React.FC = () => {
  return (
    <I18nProvider>
      <BrandingProvider>
        <AuthProvider>
          <AppContent />
        </AuthProvider>
      </BrandingProvider>
      <AppDialogHost />
    </I18nProvider>
  )
}

export default App
