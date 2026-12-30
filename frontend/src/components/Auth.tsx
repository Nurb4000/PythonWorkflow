import React, { useState, useEffect, useRef } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import axios from 'axios'
import { BrandingHeader } from './Branding'
import { useTranslation } from '../i18n'
import { LanguageSelector } from './LanguageSelector'

const API_URL = '/api'

export const roleDefaultPath = (role: string): string => {
  switch (role) {
    case 'admin': return '/admin'
    case 'developer': return '/workflows'
    case 'cmdb_manager': return '/cmdb'
    case 'staff': return '/tasks'
    case 'user': return '/offerings'
    default: return '/workflows'
  }
}

interface Tenant {
  id: number
  name: string
  slug?: string
  is_active?: boolean
}

interface User {
  id: number
  username: string
  email: string
  role: string
  full_name: string
  groups: Array<{id: number, name: string}>
  // Multi-tenancy: the user's default/primary tenant, plus every tenant they belong to.
  tenant_id?: number | null
  tenants?: Tenant[]
}

interface AuthState {
  isAuthenticated: boolean
  user: User | null
  token: string | null
  // Opaque, server-side refresh token (never sent as a Bearer). Stored so the access
  // token can be rotated via /auth/refresh before it expires -- see N6.
  refreshToken: string | null
  // Multi-tenancy: all tenants the user can switch between, and the currently active one.
  tenants: Tenant[]
  activeTenantId: number | null
  initializing: boolean
}

interface AuthContextType {
  isAuthenticated: boolean
  user: User | null
  token: string | null
  refreshToken: string | null
  tenants: Tenant[]
  activeTenantId: number | null
  initializing: boolean
  login: (username: string, password: string) => Promise<{ success: boolean; error?: string; user?: User; mfaRequired?: boolean; mfaToken?: string }>
  verifyMfa: (mfaToken: string, code: string) => Promise<{ success: boolean; error?: string; user?: User }>
  loginWithTokens: (accessToken: string, refreshToken?: string | null) => Promise<{ success: boolean; user?: User | null }>
  register: (username: string, email: string, password: string, full_name?: string) => Promise<{ success: boolean; error?: string }>
  logout: () => Promise<void>
  // Switch the active tenant for the session. Persisted so every subsequent request is
  // scoped to it via the X-Tenant-Id header; a reload re-scopes all open pages.
  setActiveTenant: (tenantId: number) => void
}

const AuthContext = React.createContext<AuthContextType | null>(null)

export const useAuth = () => {
  const context = React.useContext(AuthContext)
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider')
  }
  return context
}

const decodeJwtExp = (token: string): number | null => {
  try {
    const parts = token.split('.')
    if (parts.length !== 3) return null
    const payload = JSON.parse(atob(parts[1]))
    return payload.exp ? payload.exp * 1000 : null
  } catch {
    return null
  }
}

export const AuthProvider: React.FC<{children: React.ReactNode}> = ({ children }) => {
  // Multi-tenancy: restore the previously selected active tenant (if any) so the first
  // /auth/me request already carries the correct X-Tenant-Id header.
  const [authState, setAuthState] = useState<AuthState>({
    isAuthenticated: false,
    user: null,
    token: null,
    refreshToken: null,
    tenants: [],
    activeTenantId: (() => {
      const saved = localStorage.getItem('activeTenantId')
      return saved ? Number(saved) : null
    })(),
    initializing: true
  })
  const [initializing, setInitializing] = useState(() => !!localStorage.getItem('token'))
  const refreshTimerRef = useRef<number | null>(null)
  // The response interceptor is registered once but must always call the *latest*
  // logout() / token, so we mirror those into refs that update every render.
  const logoutRef = useRef<() => Promise<void>>(async () => {})
  const tokenRef = useRef<string | null>(authState.token)
  tokenRef.current = authState.token

  // N6: transparent access-token rotation. On an unexpected 401 (access token expired
  // or revoked server-side) exchange the stored refresh token for a fresh pair, update
  // the header, and retry the original request once. Without this a single expired JWT
  // would log the user out mid-session. Registered once; ejected on unmount.
  useEffect(() => {
    const interceptorId = axios.interceptors.response.use(
      (response) => response,
      async (error: any) => {
        const config: any = error?.config
        if (!config) return Promise.reject(error)
        const unauthorized = error?.response?.status === 401
        // Skip the refresh endpoint itself (avoid re-entering) and non-401 errors.
        if (!unauthorized || /\/auth\/refresh/.test(config.url || '')) {
          return Promise.reject(error)
        }
        if (config._retry) {
          // A refresh already happened and this request still 401'd: give up and log out.
          logoutRef.current()
          return Promise.reject(error)
        }
        const refreshToken = localStorage.getItem('refreshToken')
        if (!refreshToken) {
          logoutRef.current()
          return Promise.reject(error)
        }
        config._retry = true
        try {
          const resp: any = await axios.post(`${API_URL}/auth/refresh`, { refresh_token: refreshToken })
          const { access_token, refresh_token: newRefresh } = resp.data
          localStorage.setItem('token', access_token)
          if (newRefresh) localStorage.setItem('refreshToken', newRefresh)
          tokenRef.current = access_token
          axios.defaults.headers.common['Authorization'] = `Bearer ${access_token}`
          config.headers = config.headers || {}
          config.headers.Authorization = `Bearer ${access_token}`
          return axios(config)
        } catch (refreshError) {
          localStorage.removeItem('token')
          localStorage.removeItem('refreshToken')
          logoutRef.current()
          return Promise.reject(refreshError)
        }
      }
    )
    return () => {
      axios.interceptors.response.eject(interceptorId)
    }
  }, [])

  useEffect(() => {
    // Check for existing token
    const token = localStorage.getItem('token')
    if (token) {
      setInitializing(true)
      axios.defaults.headers.common['Authorization'] = `Bearer ${token}`
      fetchCurrentUser(token).finally(() => setInitializing(false))
    }
  }, [])

  // Proactive token rotation: exchange the refresh token for a fresh access (+
  // rotated) refresh token before the access token expires, so an active session
  // never hits the ~24h wall and forces a re-login (N6). Replaces the old /auth/me
  // ping, which only validated the *same* expiring token.
  useEffect(() => {
    if (refreshTimerRef.current) {
      clearTimeout(refreshTimerRef.current)
      refreshTimerRef.current = null
    }
    if (!authState.token) return

    const exp = decodeJwtExp(authState.token)
    if (!exp) return

    const now = Date.now()
    const timeUntilExpiry = exp - now
    // Rotate 10 minutes before expiry, or immediately if < 10 min left
    const refreshIn = Math.max(0, timeUntilExpiry - 10 * 60 * 1000)

    if (refreshIn > 0) {
      refreshTimerRef.current = window.setTimeout(async () => {
        const refreshToken = localStorage.getItem('refreshToken')
        if (!refreshToken) return
        try {
          const resp: any = await axios.post(`${API_URL}/auth/refresh`, { refresh_token: refreshToken })
          const { access_token, refresh_token: newRefresh } = resp.data
          localStorage.setItem('token', access_token)
          if (newRefresh) localStorage.setItem('refreshToken', newRefresh)
          tokenRef.current = access_token
          axios.defaults.headers.common['Authorization'] = `Bearer ${access_token}`
          // Update the stored token so this effect reschedules against the new expiry.
          setAuthState(prev => ({ ...prev, token: access_token }))
        } catch {
          // Rotation failed (refresh token expired/revoked): log out cleanly.
          logout()
        }
      }, refreshIn)
    }
  }, [authState.token])

  // Cleanup timer on unmount
  useEffect(() => {
    return () => {
      if (refreshTimerRef.current) {
        clearTimeout(refreshTimerRef.current)
      }
    }
  }, [])

  const fetchCurrentUser = async (token: string): Promise<User | null> => {
    try {
      // Multi-tenancy: carry the active tenant so /auth/me reports the right scope.
      const tenantId = localStorage.getItem('activeTenantId')
      const headers: Record<string, string> = { Authorization: `Bearer ${token}` }
      if (tenantId) headers['X-Tenant-Id'] = tenantId

      const response: any = await axios.get(`${API_URL}/auth/me`, { headers })
      const data = response.data
      const tenants: Tenant[] = Array.isArray(data.tenants) ? data.tenants : []
      // Prefer the server-resolved active tenant; fall back to the user's default tenant,
      // then to the first listed tenant, so there is always a sensible active selection.
      const activeTenantId: number | null =
        (typeof data.active_tenant_id === 'number' && data.active_tenant_id) ||
        (typeof data.tenant_id === 'number' && data.tenant_id) ||
        (tenants.length ? tenants[0].id : null)

      const user: User = { ...data, tenants }
      setAuthState({
        isAuthenticated: true,
        user,
        token,
        refreshToken: localStorage.getItem('refreshToken'),
        tenants,
        activeTenantId,
        initializing: false
      })
      return user
    } catch (error) {
      logout()
      return null
    }
  }

  // Multi-tenancy: persist the selected tenant and reload so every open page re-fetches
  // scoped to the newly active tenant (the api interceptor reads localStorage per request).
  const setActiveTenant = (tenantId: number) => {
    if (typeof tenantId !== 'number' || tenantId === authState.activeTenantId) return
    localStorage.setItem('activeTenantId', String(tenantId))
    window.location.reload()
  }

  const login = async (username: string, password: string) => {
    try {
      const formData = new URLSearchParams()
      formData.append('username', username)
      formData.append('password', password)

      const response = await axios.post(`${API_URL}/auth/login`, formData, {
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' }
      })

      // T3.3: an MFA-enabled account gets a short-lived challenge token instead
      // of access tokens; the login form then asks for the 6-digit TOTP code.
      if (response.data?.mfa_required) {
        return { success: false, mfaRequired: true, mfaToken: response.data.mfa_token }
      }

      const { access_token, refresh_token, user } = response.data

      localStorage.setItem('token', access_token)
      // N6: persist the refresh token so the access token can be rotated before expiry
      // and so logout() can revoke it server-side. The backend returns both at login.
      if (refresh_token) localStorage.setItem('refreshToken', refresh_token)
      axios.defaults.headers.common['Authorization'] = `Bearer ${access_token}`

      // Enrich the profile with the user's tenants + active tenant (not returned by login),
      // so the tenant switcher has data immediately after sign-in.
      const fullUser = await fetchCurrentUser(access_token)

      return { success: true, user: fullUser ?? user }
    } catch (error: any) {
      return { 
        success: false, 
        error: error.response?.data?.detail || 'Login failed' 
      }
    }
  }

  const verifyMfa = async (mfaToken: string, code: string) => {
    try {
      const response = await axios.post(`${API_URL}/auth/mfa/verify`, {
        mfa_token: mfaToken,
        code,
      })
      const { access_token, refresh_token, user } = response.data
      localStorage.setItem('token', access_token)
      if (refresh_token) localStorage.setItem('refreshToken', refresh_token)
      axios.defaults.headers.common['Authorization'] = `Bearer ${access_token}`
      const fullUser = await fetchCurrentUser(access_token)
      return { success: true, user: fullUser ?? user }
    } catch (error: any) {
      return {
        success: false,
        error: error.response?.data?.detail || 'Invalid authentication code.',
      }
    }
  }

  // T3.4: adopt tokens issued by an external flow (OIDC SSO callback / exchange).
  const loginWithTokens = async (accessToken: string, refreshToken?: string | null) => {
    localStorage.setItem('token', accessToken)
    if (refreshToken) localStorage.setItem('refreshToken', refreshToken)
    axios.defaults.headers.common['Authorization'] = `Bearer ${accessToken}`
    const fullUser = await fetchCurrentUser(accessToken)
    return { success: true, user: fullUser }
  }

  const register = async (username: string, email: string, password: string, full_name?: string) => {
    try {
      // Send credentials in the JSON body, never in URL query params (they end
      // up in access logs and browser history).
      const response = await axios.post(`${API_URL}/auth/register`, {
        username, email, password, full_name
      })
      return { success: true, user: response.data.user }
    } catch (error: any) {
      return { 
        success: false, 
        error: error.response?.data?.detail || 'Registration failed' 
      }
    }
  }

  const logout = async () => {
    const token = localStorage.getItem('token')
    const refreshToken = localStorage.getItem('refreshToken')
    // N6: revoke server-side BEFORE clearing local state, so a stolen JWT is
    // blacklisted and the refresh token retired even if the network call is slow or
    // fails. Best-effort: never block the UI on these calls.
    Promise.allSettled([
      token
        ? axios.post(`${API_URL}/auth/logout`, {}, { headers: { Authorization: `Bearer ${token}` } })
        : Promise.resolve(),
      refreshToken
        ? axios.post(`${API_URL}/auth/logout-refresh`, { refresh_token: refreshToken })
        : Promise.resolve(),
    ]).catch(() => {})
    localStorage.removeItem('token')
    localStorage.removeItem('refreshToken')
    localStorage.removeItem('activeTenantId')
    delete axios.defaults.headers.common['Authorization']
    setAuthState({
      isAuthenticated: false,
      user: null,
      token: null,
      refreshToken: null,
      tenants: [],
      activeTenantId: null,
      initializing: false
    })
  }

  // Keep the interceptor's logout reference in sync with the latest closure.
  logoutRef.current = logout

  return (
    <AuthContext.Provider value={{
      ...authState,
      initializing,
      login,
      verifyMfa,
      loginWithTokens,
      register,
      logout,
      setActiveTenant
    }}>
      {children}
    </AuthContext.Provider>
  )
}

export const LoginForm: React.FC = () => {
  const { t } = useTranslation()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [mfaToken, setMfaToken] = useState('')
  const [mfaCode, setMfaCode] = useState('')
  const [ssoProviders, setSsoProviders] = useState<Array<{ id: string; label: string }>>([])
  const { login, verifyMfa } = useAuth()
  const navigate = useNavigate()

  useEffect(() => {
    axios.get(`${API_URL}/auth/sso/providers`)
      .then((res) => setSsoProviders(Array.isArray(res.data?.providers) ? res.data.providers : []))
      .catch(() => setSsoProviders([]))
  }, [])

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setLoading(true)

    const result = await login(username, password)
    
    if (result.mfaRequired && result.mfaToken) {
      setMfaToken(result.mfaToken)
      setMfaCode('')
    } else if (result.success) {
      navigate(result.user ? roleDefaultPath(result.user.role) : '/workflows')
    } else {
      setError(result.error || t('auth.loginFailed'))
    }
    setLoading(false)
  }

  const handleMfaSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    const result = await verifyMfa(mfaToken, mfaCode)
    if (result.success) {
      navigate(result.user ? roleDefaultPath(result.user.role) : '/workflows')
    } else {
      setError(result.error || t('mfa.invalidCode'))
    }
    setLoading(false)
  }

  return (
    <div style={{ maxWidth: '400px', margin: '2rem auto' }}>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: '0.5rem' }}>
        <LanguageSelector compact />
      </div>
      <BrandingHeader subtitle={t('auth.signInSubtitle')} />
      <div className="card">
        <h2 className="card-title">{t('auth.login')}</h2>
        {error && <div className="error">{error}</div>}
        {mfaToken ? (
          <form onSubmit={handleMfaSubmit}>
            <p style={{ marginTop: 0 }}>{t('mfa.loginHint')}</p>
            <div className="form-group">
              <label className="form-label">{t('mfa.codeLabel')}</label>
              <input
                type="text"
                className="form-input"
                inputMode="numeric"
                autoComplete="one-time-code"
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value)}
                placeholder={t('mfa.codePlaceholder')}
                autoFocus
                required
              />
            </div>
            <button type="submit" className="btn btn-primary" style={{ width: '100%' }} disabled={loading}>
              {loading ? t('mfa.verifying') : t('mfa.verifyButton')}
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ width: '100%', marginTop: '0.5rem' }}
              onClick={() => { setMfaToken(''); setMfaCode(''); setError('') }}
            >
              {t('mfa.backToLogin')}
            </button>
          </form>
        ) : (
        <form onSubmit={handleSubmit}>
            <div className="form-group">
              <label className="form-label">{t('auth.username')}</label>
              <input
                type="text"
                className="form-input"
                value={username || ''}
                onChange={(e) => setUsername(e.target.value)}
                required
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('auth.password')}</label>
              <input
                type="password"
                className="form-input"
                value={password || ''}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>
            <div style={{ textAlign: 'right', marginBottom: '0.75rem' }}>
              <Link to="/forgot-password" style={{ fontSize: '0.85rem' }}>{t('auth.forgotPassword')}</Link>
            </div>
          <button type="submit" className="btn btn-primary" style={{ width: '100%' }} disabled={loading}>
            {loading ? t('auth.loggingIn') : t('auth.login')}
          </button>
        </form>
        )}
        {!mfaToken && ssoProviders.length > 0 && (
          <div style={{ marginTop: '1rem' }}>
            <div style={{ textAlign: 'center', color: 'var(--text-muted)', margin: '0.5rem 0' }}>
              {t('sso.or')}
            </div>
            {ssoProviders.map((provider) => (
              <button
                key={provider.id}
                type="button"
                className="btn btn-secondary"
                style={{ width: '100%', marginBottom: '0.5rem' }}
                onClick={() => { window.location.href = `${API_URL}/auth/${provider.id}/login` }}
              >
                {t('sso.signInWith', { provider: provider.label })}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export const RegisterForm: React.FC = () => {
  const { t } = useTranslation()
  const [formData, setFormData] = useState({
    username: '',
    email: '',
    password: '',
    full_name: ''
  })
  const [error, setError] = useState('')
  const [success, setSuccess] = useState(false)
  const { register } = useAuth()

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    
    const result = await register(formData.username, formData.email, formData.password, formData.full_name)
    
    if (result.success) {
      setSuccess(true)
    } else {
      setError(result.error || t('auth.registerFailed'))
    }
  }

  if (success) {
    return (
      <div style={{ maxWidth: '400px', margin: '2rem auto' }}>
        <BrandingHeader />
        <div className="card">
          <h2 className="card-title">{t('auth.registrationSuccessTitle')}</h2>
          <p>{t('auth.registrationSuccessBody')}</p>
        </div>
      </div>
    )
  }

  return (
    <div style={{ maxWidth: '400px', margin: '2rem auto' }}>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: '0.5rem' }}>
        <LanguageSelector compact />
      </div>
      <BrandingHeader subtitle={t('auth.createAccountSubtitle')} />
      <div className="card">
        <h2 className="card-title">{t('auth.register')}</h2>
        {error && <div className="error">{error}</div>}
        <form onSubmit={handleSubmit}>
          <div className="form-group">
            <label className="form-label">{t('auth.fullName')}</label>
            <input
              type="text"
              className="form-input"
              value={formData.full_name}
              onChange={(e) => setFormData({...formData, full_name: e.target.value})}
            />
          </div>
          <div className="form-group">
            <label className="form-label">{t('auth.username')}</label>
            <input
              type="text"
              className="form-input"
              value={formData.username}
              onChange={(e) => setFormData({...formData, username: e.target.value})}
              required
            />
          </div>
          <div className="form-group">
            <label className="form-label">{t('auth.email')}</label>
            <input
              type="email"
              className="form-input"
              value={formData.email}
              onChange={(e) => setFormData({...formData, email: e.target.value})}
              required
            />
          </div>
          <div className="form-group">
            <label className="form-label">{t('auth.password')}</label>
            <input
              type="password"
              className="form-input"
              value={formData.password}
              onChange={(e) => setFormData({...formData, password: e.target.value})}
              required
            />
          </div>
          <button type="submit" className="btn btn-success" style={{ width: '100%' }}>
            {t('auth.register')}
          </button>
        </form>
      </div>
    </div>
  )
}

export const ForgotPasswordForm: React.FC = () => {
  const { t } = useTranslation()
  const [email, setEmail] = useState('')
  const [sent, setSent] = useState(false)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      await axios.post(`${API_URL}/auth/forgot-password`, { email })
      setSent(true)
    } catch {
      setError(t('auth.forgotFailed'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div style={{ maxWidth: '400px', margin: '2rem auto' }}>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: '0.5rem' }}>
        <LanguageSelector compact />
      </div>
      <BrandingHeader subtitle={t('auth.forgotTitle')} />
      <div className="card">
        <h2 className="card-title">{t('auth.forgotTitle')}</h2>
        {error && <div className="error">{error}</div>}
        {sent ? (
          <>
            <p>{t('auth.forgotSent')}</p>
            <Link to="/login" className="btn btn-secondary" style={{ width: '100%' }}>{t('auth.backToLogin')}</Link>
          </>
        ) : (
          <form onSubmit={handleSubmit}>
            <p style={{ marginTop: 0 }}>{t('auth.forgotHint')}</p>
            <div className="form-group">
              <label className="form-label">{t('auth.email')}</label>
              <input
                type="email"
                className="form-input"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete="email"
                required
              />
            </div>
            <button type="submit" className="btn btn-primary" style={{ width: '100%' }} disabled={loading}>
              {loading ? t('auth.forgotSending') : t('auth.forgotSubmit')}
            </button>
            <Link to="/login" style={{ display: 'block', textAlign: 'center', marginTop: '0.75rem', fontSize: '0.85rem' }}>
              {t('auth.backToLogin')}
            </Link>
          </form>
        )}
      </div>
    </div>
  )
}

export const ResetPasswordForm: React.FC = () => {
  const { t } = useTranslation()
  const [searchParams] = useSearchParams()
  const token = searchParams.get('token') || ''
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState(false)
  const [loading, setLoading] = useState(false)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    if (newPassword !== confirmPassword) {
      setError(t('auth.resetMismatch'))
      return
    }
    setLoading(true)
    try {
      await axios.post(`${API_URL}/auth/reset-password`, { token, new_password: newPassword })
      setSuccess(true)
    } catch (err: any) {
      const detail = err?.response?.data?.detail
      setError(typeof detail === 'string' && detail ? detail : t('auth.resetFailed'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div style={{ maxWidth: '400px', margin: '2rem auto' }}>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: '0.5rem' }}>
        <LanguageSelector compact />
      </div>
      <BrandingHeader subtitle={t('auth.resetTitle')} />
      <div className="card">
        <h2 className="card-title">{t('auth.resetTitle')}</h2>
        {error && <div className="error">{error}</div>}
        {success ? (
          <>
            <p>{t('auth.resetSuccess')}</p>
            <Link to="/login" className="btn btn-primary" style={{ width: '100%' }}>{t('auth.backToLogin')}</Link>
          </>
        ) : !token ? (
          <>
            <p>{t('auth.resetMissingToken')}</p>
            <Link to="/login" className="btn btn-secondary" style={{ width: '100%' }}>{t('auth.backToLogin')}</Link>
          </>
        ) : (
          <form onSubmit={handleSubmit}>
            <div className="form-group">
              <label className="form-label">{t('auth.resetNewPassword')}</label>
              <input
                type="password"
                className="form-input"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                autoComplete="new-password"
                required
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('auth.resetConfirmPassword')}</label>
              <input
                type="password"
                className="form-input"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                autoComplete="new-password"
                required
              />
            </div>
            <button type="submit" className="btn btn-primary" style={{ width: '100%' }} disabled={loading}>
              {loading ? t('auth.resetSubmitting') : t('auth.resetSubmit')}
            </button>
          </form>
        )}
      </div>
    </div>
  )
}
