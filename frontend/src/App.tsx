import React, { useEffect, useRef, useState } from 'react'
import { Routes, Route, Navigate, Link, useNavigate, useLocation } from 'react-router-dom'
import axios from 'axios'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { notificationApi } from './services/api'
import { AuthProvider, useAuth, LoginForm, RegisterForm, roleDefaultPath } from './components/Auth'
import { BrandingProvider, useBranding } from './components/Branding'
import { TenantSwitcher } from './components/TenantSwitcher'
import { SessionsPanel } from './components/SessionsPanel'
import { ThemeToggle } from './components/ThemeToggle'
import { WorkflowList } from './pages/WorkflowList'
import { WorkflowDetail } from './pages/WorkflowDetail'
import { WorkflowDesigner } from './pages/WorkflowDesigner'
import { RunMonitor } from './pages/RunMonitor'
import { AdminDashboard } from './pages/AdminDashboard'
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
import { ServiceManager } from './pages/ServiceManager'
import { ServiceCatalog } from './pages/ServiceCatalog'
import { KBArticleViewer } from './pages/KBArticleViewer'
import { KBManagement } from './pages/KBManagement'
import { KBBrowse } from './pages/KBBrowse'

const API_URL = '/api'

const ProtectedRoute: React.FC<{children: React.ReactNode}> = ({ children }) => {
  const { isAuthenticated } = useAuth()
  if (!isAuthenticated) {
    return <Navigate to="/login" replace />
  }
  return <>{children}</>
}

const RoleRoute: React.FC<{roles: string[]; children: React.ReactNode}> = ({ roles, children }) => {
  const { user } = useAuth()
  if (!user || !roles.includes(user.role)) {
    return <Navigate to={user ? roleDefaultPath(user.role) : '/login'} replace />
  }
  return <>{children}</>
}

const PublicRoute: React.FC<{children: React.ReactNode}> = ({ children }) => {
  const { isAuthenticated, user } = useAuth()
  if (isAuthenticated) {
    return <Navigate to={user ? roleDefaultPath(user.role) : '/workflows'} replace />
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
      const token = localStorage.getItem('token')
      if (token) {
        setLoading(false)
        return
      }
      
      const response = await axios.get(`${API_URL}/auth/setup-required`)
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

  const isPowerUser = user.role === 'admin' || user.role === 'developer'
  const canSeeTasks = user.role === 'admin' || user.role === 'developer' || user.role === 'staff'
  const canAccessCmdb = user.role === 'admin' || user.role === 'developer' || user.role === 'cmdb_manager'

  return (
    <>
      {/* ── Core links (always visible) ── */}
      {user.role === 'admin' && <Link to="/admin">Dashboard</Link>}
      {canSeeTasks && <Link to="/tasks">Tasks</Link>}
      <Link to="/catalog">Catalog</Link>
      <Link to="/offerings">Offerings</Link>
      <Link to="/my-submissions">My Submissions</Link>
      <Link to="/kb-browse">Knowledge Base</Link>

      {/* ── Admin dropdown ── */}
      {user.role === 'admin' && (
        <Dropdown label="Admin">
          <Link to="/admin/runs" onClick={() => navigate('/admin/runs')}>Runs</Link>
          <Link to="/admin/uploads" onClick={() => navigate('/admin/uploads')}>Uploads</Link>
          <Link to="/admin/webhook-logs" onClick={() => navigate('/admin/webhook-logs')}>Webhook Logs</Link>
          <Link to="/admin/users" onClick={() => navigate('/admin/users')}>Users</Link>
          <Link to="/admin/groups" onClick={() => navigate('/admin/groups')}>Groups</Link>
          <Link to="/admin/services" onClick={() => navigate('/admin/services')}>Services</Link>
          <Link to="/admin/kb" onClick={() => navigate('/admin/kb')}>Knowledge Base</Link>
          <Link to="/settings" onClick={() => navigate('/settings')}>Settings</Link>
          <Link to="/admin/fields" onClick={() => navigate('/admin/fields')}>Field Manager</Link>
          <Link to="/admin/dictionary" onClick={() => navigate('/admin/dictionary')}>Data Dictionary</Link>
          <Link to="/admin/roles" onClick={() => navigate('/admin/roles')}>Roles</Link>
          <Link to="/admin/user-roles" onClick={() => navigate('/admin/user-roles')}>User Roles</Link>
          <Link to="/admin/role-permissions" onClick={() => navigate('/admin/role-permissions')}>Role Permissions</Link>
          <Link to="/admin/tenants" onClick={() => navigate('/admin/tenants')}>Tenants</Link>
          <Link to="/admin/bulk-operations" onClick={() => navigate('/admin/bulk-operations')}>Bulk Operations</Link>
          <Link to="/admin/reports" onClick={() => navigate('/admin/reports')}>Reports</Link>
          <Link to="/admin/data-maintenance" onClick={() => navigate('/admin/data-maintenance')}>Data Maintenance</Link>
        </Dropdown>
      )}

      {/* ── Develop dropdown ── */}
      {isPowerUser && (
        <Dropdown label="Develop">
          <Link to="/workflows" onClick={() => navigate('/workflows')}>Workflows</Link>
          <a href="/forms" onClick={handleFormsClick} style={{ color: 'inherit', textDecoration: 'none' }}>Forms</a>
          <Link to="/marketplace" onClick={() => navigate('/marketplace')}>Marketplace</Link>
          <Link to="/admin/data" onClick={() => navigate('/admin/data')}>Data Explorer</Link>
          <Link to="/admin/views" onClick={() => navigate('/admin/views')}>SQL Views</Link>
        </Dropdown>
      )}

      {/* ── CMDB dropdown ── */}
      {canAccessCmdb && (
        <Dropdown label="CMDB">
          <Link to="/cmdb/types" onClick={() => navigate('/cmdb/types')}>Types</Link>
          <Link to="/cmdb/items" onClick={() => navigate('/cmdb/items')}>Items</Link>
        </Dropdown>
      )}

      {/* ── My Tasks (user role only) ── */}
      {user.role === 'user' && <Link to="/my-tasks">My Tasks</Link>}
    </>
  )
}

// Click-based dropdown component
const Dropdown: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  const menuId = `nav-dropdown-${label.toLowerCase().replace(/\s+/g, '-')}`

  useEffect(() => {
    if (!open) return
    const handler = (e: Event) => {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', handler)
    document.addEventListener('touchstart', handler)
    return () => {
      document.removeEventListener('mousedown', handler)
      document.removeEventListener('touchstart', handler)
    }
  }, [open])

  return (
    <div ref={ref} style={{ position: 'relative' }}>
      <button
        type="button"
        className="nav-dropdown-trigger"
        aria-haspopup="true"
        aria-expanded={open}
        aria-controls={menuId}
        onClick={() => setOpen(!open)}
        onKeyDown={(e) => { if (e.key === 'Escape') setOpen(false) }}
        style={{ fontWeight: open ? 700 : 500, background: open ? '#3d566e' : 'transparent' }}
      >
        {label}
        <span style={{ fontSize: '0.6rem' }}>{open ? '\u25b2' : '\u25bc'}</span>
      </button>
      {open && (
        <div id={menuId} style={{
          position: 'absolute', top: '100%', left: 0, marginTop: '0.25rem',
          background: '#34495e', borderRadius: '6px', padding: '0.25rem 0', minWidth: '160px',
          boxShadow: '0 4px 12px rgba(0,0,0,0.3)', zIndex: 100,
        }}>
          {React.Children.map(children, child => {
            if (!React.isValidElement(child)) return null
            return (
              <div style={{ padding: '0.25rem 0' }}>
                {React.cloneElement(child, {
                  style: { display: 'block', padding: '0.4rem 1rem', color: 'white', textDecoration: 'none', fontSize: '0.9rem' },
                  onMouseEnter: (e: any) => { e.currentTarget.style.background = '#3d566e' },
                  onMouseLeave: (e: any) => { e.currentTarget.style.background = 'transparent' },
                })}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

const RoleDefault: React.FC = () => {
  const { user } = useAuth()
  const navigate = useNavigate()
  
  useEffect(() => {
    if (!user) return
    
    const target = roleDefaultPath(user.role)
    
    if (window.location.pathname === '/') {
      navigate(target, { replace: true })
    }
  }, [user, navigate])
  
  return null
}

const Navbar: React.FC = () => {
  const { branding } = useBranding()
  const { user, logout, tenants } = useAuth()
  const navigate = useNavigate()
  const [navSearch, setNavSearch] = useState('')
  const [showPwdModal, setShowPwdModal] = useState(false)
  const [showSessionsModal, setShowSessionsModal] = useState(false)
  const [mobileNavOpen, setMobileNavOpen] = useState(false)
  const [pwdForm, setPwdForm] = useState({ old_password: '', new_password: '', confirm_password: '' })
  const [pwdMsg, setPwdMsg] = useState('')
  const [pwdLoading, setPwdLoading] = useState(false)

  const handlePasswordChange = async (e: React.FormEvent) => {
    e.preventDefault()
    setPwdMsg('')
    if (pwdForm.new_password !== pwdForm.confirm_password) {
      setPwdMsg('New passwords do not match')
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
      setPwdMsg('Password changed successfully')
      setPwdForm({ old_password: '', new_password: '', confirm_password: '' })
      setTimeout(() => setShowPwdModal(false), 1500)
    } catch (err: any) {
      setPwdMsg(err.message || 'Failed to change password')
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
            placeholder="Search…"
            aria-label="Search workflows, forms and CMDB"
            value={navSearch}
            onChange={(e) => setNavSearch(e.target.value)}
          />
        </form>
      )}
      <button
        type="button"
        className="nav-toggle"
        aria-expanded={mobileNavOpen}
        aria-controls="main-nav"
        onClick={() => setMobileNavOpen((open) => !open)}
      >
        {mobileNavOpen ? 'Close menu' : 'Menu'}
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
          <span style={{ opacity: 0.8, fontSize: '0.9rem' }}>
            {user.full_name || user.username} ({user.role})
          </span>
          <button onClick={() => setShowPwdModal(true)} className="btn btn-sm btn-secondary" style={{ marginLeft: '0.25rem' }}>
            Change Password
          </button>
          <button onClick={() => setShowSessionsModal(true)} className="btn btn-sm btn-secondary" style={{ marginLeft: '0.25rem' }}>
            Sessions
          </button>
          <span style={{ marginLeft: '0.25rem' }}>
            <ThemeToggle compact />
          </span>
          <button onClick={logout} className="btn btn-sm btn-secondary">
            Logout
          </button>
        </div>
      )}

      {showPwdModal && (
        <div style={{
          position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
          background: 'rgba(0,0,0,0.5)', display: 'flex',
          alignItems: 'center', justifyContent: 'center', zIndex: 1000
        }} onClick={() => setShowPwdModal(false)}>
          <div className="card modal-card" onClick={e => e.stopPropagation()}>
            <h3 className="card-title">Change Password</h3>
            {pwdMsg && (
              <div style={{ marginBottom: '1rem', padding: '0.5rem', borderRadius: '4px', backgroundColor: pwdMsg.includes('successfully') ? '#d4edda' : '#f8d7da', color: pwdMsg.includes('successfully') ? '#155724' : '#721c24' }}>
                {pwdMsg}
              </div>
            )}
            <form onSubmit={handlePasswordChange}>
              <div className="form-group">
                <label className="form-label">Current Password</label>
                <input
                  type="password"
                  className="form-input"
                  value={pwdForm.old_password}
                  onChange={e => setPwdForm({ ...pwdForm, old_password: e.target.value })}
                  required
                />
              </div>
              <div className="form-group">
                <label className="form-label">New Password</label>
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
                <label className="form-label">Confirm New Password</label>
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
                  {pwdLoading ? 'Changing...' : 'Change Password'}
                </button>
                <button type="button" className="btn btn-secondary" onClick={() => setShowPwdModal(false)}>Cancel</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {showSessionsModal && (
        <div style={{
          position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
          background: 'rgba(0,0,0,0.5)', display: 'flex',
          alignItems: 'center', justifyContent: 'center', zIndex: 1000
        }} onClick={() => setShowSessionsModal(false)}>
          <div className="card modal-card" style={{ maxWidth: '640px', width: '90%' }} onClick={e => e.stopPropagation()}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
              <h3 className="card-title" style={{ margin: 0 }}>Active Sessions</h3>
              <button type="button" className="btn btn-sm btn-secondary" onClick={() => setShowSessionsModal(false)}>Close</button>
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
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { data } = useQuery({
    queryKey: ['notification-unread-global'],
    queryFn: async () => (await notificationApi.unreadCount()).data as { unread: number },
    refetchInterval: 20000,
  })
  const unread = data?.unread ?? 0

  return (
    <Link
      to="/notifications"
      className="nav-link bell"
      style={{ position: 'relative', display: 'flex', alignItems: 'center', color: 'white', textDecoration: 'none', fontSize: '1.1rem' }}
      title="Notifications"
    >
      🔔
      {unread > 0 && (
        <span
          style={{
            position: 'absolute', top: '-8px', right: '-10px',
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

  if (initializing) {
    return <div className="loading">Loading...</div>
  }

  if (!isAuthenticated || !user) {
    return (
      <Routes>
        <Route path="/login" element={<PublicRoute><LoginForm /></PublicRoute>} />
        <Route path="/register" element={<SetupCheck><RegisterForm /></SetupCheck>} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    )
  }

  return (
    <div className="app">
      <Navbar />
      
      <main className="main-content">
        <Routes>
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
          <Route path="/forms" element={<ProtectedRoute><FormDesigner /></ProtectedRoute>} />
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
          <Route path="/admin/data-maintenance" element={<RoleRoute roles={['admin']}><DataMaintenanceConsole /></RoleRoute>} />
          <Route path="/marketplace" element={<RoleRoute roles={['admin', 'developer']}><Marketplace /></RoleRoute>} />
          <Route path="/cmdb/types" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CITypeManager /></RoleRoute>} />
          <Route path="/cmdb/items" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CItemList /></RoleRoute>} />
          <Route path="/cmdb/items/:id" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CItemList /></RoleRoute>} />
          <Route path="/cmdb/items/:id/relationships" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CIRelationships /></RoleRoute>} />
          <Route path="/cmdb/items/:id/graph" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CIDependencyGraphPage /></RoleRoute>} />
          <Route path="/cmdb/items/bulk-import/:typeKey" element={<RoleRoute roles={['admin', 'developer', 'cmdb_manager']}><CIBulkImport /></RoleRoute>} />
          <Route path="/login" element={<Navigate to={roleDefaultPath(user.role)} replace />} />
          <Route path="*" element={<Navigate to={roleDefaultPath(user.role)} replace />} />
        </Routes>
      </main>
    </div>
  )
}

const App: React.FC = () => {
  return (
    <BrandingProvider>
      <AuthProvider>
        <AppContent />
      </AuthProvider>
    </BrandingProvider>
  )
}

export default App
