import React, { useState, useEffect } from 'react'
import axios from 'axios'
import { useBranding } from '../components/Branding'
import { ThemeToggle } from '../components/ThemeToggle'
import { LanguageSelector } from '../components/LanguageSelector'
import { useTranslation } from '../i18n'

const API_URL = '/api'

function CollapsibleCard({ title, defaultOpen = false, children }: {
  title: string
  defaultOpen?: boolean
  children: React.ReactNode
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="card" style={{ marginTop: '1rem' }}>
      <div className="card-header">
        <h3 className="card-title">{title}</h3>
        <button className={`btn btn-sm ${open ? 'btn-secondary' : 'btn-primary'}`} onClick={() => setOpen(!open)}>
          {open ? t('common.hide') : t('common.show')}
        </button>
      </div>
      {open && children}
    </div>
  )
}

interface Settings {
  llama_cpp_url: string
  llama_cpp_model: string
  openai_api_key: string
  openai_model: string
  openai_base_url: string
  anthropic_api_key: string
  anthropic_model: string
  anthropic_base_url: string
  ai_provider: string
  ai_fallback_providers: string
  ldap_server_url: string
  ldap_base_dn: string
  ldap_bind_dn: string
  ldap_bind_password: string
  ldap_user_filter: string
  ldap_username_attribute: string
  ldap_email_attribute: string
  ldap_fullname_attribute: string
  ldap_sync_enabled: boolean
  ldap_sync_interval_hours: number
  smtp_host: string
  smtp_port: number
  smtp_username: string
  smtp_tls: boolean
  smtp_from: string
}

interface ImapSettings {
  imap_monitor_enabled: boolean
  imap_host: string
  imap_port: number
  imap_username: string
  imap_poll_interval: number
  imap_folder: string
  imap_trash_folder: string
  imap_default_workflow_id: string
}

export const SettingsPage: React.FC = () => {
  const { t } = useTranslation()
  const [settings, setSettings] = useState<Settings>({
    llama_cpp_url: '',
    llama_cpp_model: 'default',
    openai_api_key: '',
    openai_model: 'gpt-4o',
    openai_base_url: 'https://api.openai.com/v1',
    anthropic_api_key: '',
    anthropic_model: 'claude-sonnet-5-5',
    anthropic_base_url: 'https://api.anthropic.com/v1',
    ai_provider: 'llama_cpp',
    ai_fallback_providers: '',
    ldap_server_url: '',
    ldap_base_dn: '',
    ldap_bind_dn: '',
    ldap_bind_password: '',
    ldap_user_filter: '(objectClass=person)',
    ldap_username_attribute: 'uid',
    ldap_email_attribute: 'mail',
    ldap_fullname_attribute: 'cn',
    ldap_sync_enabled: false,
    ldap_sync_interval_hours: 24,
    smtp_host: '',
    smtp_port: 587,
    smtp_username: '',
    smtp_tls: true,
    smtp_from: ''
  })
  const [emailPassword, setEmailPassword] = useState('')
  const [testEmailTo, setTestEmailTo] = useState('')
  const [testEmail, setTestEmail] = useState<{
    loading: boolean
    result: any
    error: string
  }>({ loading: false, result: null, error: '' })
  
  const [ldapTestResult, setLdapTestResult] = useState<string>('')
  const [ldapTestSuccess, setLdapTestSuccess] = useState<boolean>(false)
  const [ldapSyncResult, setLdapSyncResult] = useState<string>('')
  const [ldapSyncSuccess, setLdapSyncSuccess] = useState<boolean>(false)
  const [ldapSyncing, setLdapSyncing] = useState<boolean>(false)
  const [imapSettings, setImapSettings] = useState<ImapSettings>({
    imap_monitor_enabled: false,
    imap_host: '',
    imap_port: 993,
    imap_username: '',
    imap_poll_interval: 300,
    imap_folder: 'INBOX',
    imap_trash_folder: 'Trash',
    imap_default_workflow_id: ''
  })
  const [imapPassword, setImapPassword] = useState('')
  const [oidc, setOidc] = useState({
    oidc_enabled: false,
    oidc_issuer_url: '',
    oidc_client_id: '',
    oidc_client_secret: '',
    has_client_secret: false,
    oidc_scopes: 'openid email profile',
    oidc_allowed_domains: '',
    oidc_auto_provision: true,
    oidc_default_role: 'user',
    oidc_redirect_uri: '',
    oidc_frontend_url: '',
    oidc_provider_name: 'Single Sign-On',
    configured: false,
  })
  const [oidcTest, setOidcTest] = useState<{ ok: boolean; message: string } | null>(null)
  const [saml, setSaml] = useState({
    saml_enabled: false,
    saml_idp_entity_id: '',
    saml_idp_sso_url: '',
    saml_idp_x509_cert: '',
    saml_sp_entity_id: '',
    saml_acs_url: '',
    saml_frontend_url: '',
    saml_allowed_domains: '',
    saml_auto_provision: true,
    saml_default_role: 'user',
    saml_provider_name: 'Single Sign-On (SAML)',
    has_x509_cert: false,
    configured: false,
    effective_sp_entity_id: '',
    acs_path: '/auth/saml/acs',
  })
  const [samlTest, setSamlTest] = useState<{ ok: boolean; message: string } | null>(null)
  const [loading, setLoading] = useState(true)
  const [message, setMessage] = useState('')
  const [messageType, setMessageType] = useState<'success' | 'error'>('success')
  const { branding, refresh: refreshBranding, ready: brandingReady } = useBranding()
  const [brandingForm, setBrandingForm] = useState({ system_name: '' })
  const [seedingDemo, setSeedingDemo] = useState(false)
  const [seedResult, setSeedResult] = useState<any>(null)
  const [seedError, setSeedError] = useState('')

  const handleSeedDemoData = async () => {
    setSeedingDemo(true)
    setSeedResult(null)
    setSeedError('')
    try {
      const token = localStorage.getItem('token')
      const res = await axios.post(`${API_URL}/admin/seed-demo-data`, {}, {
        headers: { Authorization: `Bearer ${token}` },
      })
      setSeedResult(res.data.details)
    } catch (err: any) {
      setSeedError(err.response?.data?.detail || err.message || t('settings.demoSeedFailed'))
    } finally {
      setSeedingDemo(false)
    }
  }
  const [logoPreview, setLogoPreview] = useState<string | null>(null)
  const [imapTestResult, setImapTestResult] = useState<any>(null)
  const [imapTesting, setImapTesting] = useState(false)
  const [imapPolling, setImapPolling] = useState(false)
  const [bannerForm, setBannerForm] = useState({
    banner_enabled: false,
    banner_title: '',
    banner_message: '',
    banner_color: '#f39c12',
  })

  // Priority Matrix state (Phase 3)
  const [priorityMatrix, setPriorityMatrix] = useState<any>({
    levels: [
      { id: 1, name: 'Critical', color: '#dc3545' },
      { id: 2, name: 'High', color: '#fd7e14' },
      { id: 3, name: 'Medium', color: '#ffc107' },
      { id: 4, name: 'Low', color: '#28a745' },
    ],
    auto_calculate: true,
    factors: ['urgency', 'impact'],
  })
  const [marketplaceCategories, setMarketplaceCategories] = useState<string[]>([])
  const [newCategory, setNewCategory] = useState('')

  useEffect(() => {
    loadSettings()
    loadImapSettings()
    loadBannerSettings()
    loadMarketplaceCategories()
    loadPriorityMatrix()
    loadOidcConfig()
    loadSamlConfig()
  }, [])

  useEffect(() => {
    setBrandingForm({ system_name: branding.system_name || '' })
    setLogoPreview(branding.logo_url)
  }, [branding])

  const loadSettings = async () => {
    try {
      const token = localStorage.getItem('token')
      const response = await axios.get(`${API_URL}/settings`, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setSettings(response.data)
    } catch (error) {
      console.error('Failed to load settings:', error)
    } finally {
      setLoading(false)
    }
  }

  const loadImapSettings = async () => {
    try {
      const token = localStorage.getItem('token')
      const response = await axios.get(`${API_URL}/settings/imap`, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setImapSettings(response.data)
    } catch (error) {
      console.error('Failed to load IMAP settings:', error)
    }
  }

  const loadBannerSettings = async () => {
    try {
      const token = localStorage.getItem('token')
      const response = await axios.get(`${API_URL}/settings/banner`, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setBannerForm(response.data)
    } catch (error) {
      console.error('Failed to load banner settings:', error)
    }
  }

  const handleBannerSave = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const token = localStorage.getItem('token')
      await axios.put(
        `${API_URL}/settings/banner`,
        null,
        {
          params: {
            banner_enabled: bannerForm.banner_enabled,
            banner_title: bannerForm.banner_title,
            banner_message: bannerForm.banner_message,
            banner_color: bannerForm.banner_color,
          },
          headers: { Authorization: `Bearer ${token}` }
        }
      )
      setMessage(t('settings.bannerSaved'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.bannerSaveFailed'))
      setMessageType('error')
    }
  }

  const loadMarketplaceCategories = async () => {
    try {
      const token = localStorage.getItem('token')
      const response = await axios.get(`${API_URL}/marketplace/categories`, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setMarketplaceCategories(response.data.allCategories || [])
    } catch (error) {
      console.error('Failed to load marketplace categories:', error)
    }
  }

  const handleAddCategory = async (e: React.FormEvent) => {
    e.preventDefault()
    const trimmed = newCategory.trim()
    if (!trimmed || marketplaceCategories.includes(trimmed)) return
    const updated = [...marketplaceCategories, trimmed]
    try {
      const token = localStorage.getItem('token')
      await axios.put(`${API_URL}/marketplace/categories`, { categories: updated }, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setMarketplaceCategories(updated)
      setNewCategory('')
      setMessage(t('settings.categoryAdded'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.categoryAddFailed'))
      setMessageType('error')
    }
  }

  const handleRemoveCategory = async (cat: string) => {
    const updated = marketplaceCategories.filter(c => c !== cat)
    try {
      const token = localStorage.getItem('token')
      await axios.put(`${API_URL}/marketplace/categories`, { categories: updated }, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setMarketplaceCategories(updated)
      setMessage(t('settings.categoryRemoved'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.categoryRemoveFailed'))
      setMessageType('error')
    }
  }

  // Priority Matrix handlers (Phase 3)
  const loadPriorityMatrix = async () => {
    try {
      const token = localStorage.getItem('token')
      const response = await axios.get(`${API_URL}/settings/priority-matrix`, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setPriorityMatrix(response.data)
    } catch (error) {
      console.error('Failed to load priority matrix:', error)
    }
  }

  const handlePrioritySave = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const token = localStorage.getItem('token')
      await axios.put(`${API_URL}/settings/priority-matrix`, priorityMatrix, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setMessage(t('settings.prioritySaved'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.prioritySaveFailed'))
      setMessageType('error')
    }
  }

  const updatePriorityLevel = (id: number, field: string, value: string) => {
    setPriorityMatrix({
      ...priorityMatrix,
      levels: priorityMatrix.levels.map((lvl: any) =>
        lvl.id === id ? { ...lvl, [field]: value } : lvl
      ),
    })
  }

  const addPriorityLevel = () => {
    const maxId = priorityMatrix.levels.reduce((max: number, lvl: any) => Math.max(max, lvl.id || 0), 0)
    setPriorityMatrix({
      ...priorityMatrix,
      levels: [...priorityMatrix.levels, { id: maxId + 1, name: '', color: '#6c757d' }],
    })
  }

  const removePriorityLevel = (id: number) => {
    setPriorityMatrix({
      ...priorityMatrix,
      levels: priorityMatrix.levels.filter((lvl: any) => lvl.id !== id),
    })
  }

  const handleLLMUpdate = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const token = localStorage.getItem('token')
      
      // Always persist the selected provider + M8 fallback chain. Never send the
      // masked key placeholder back to the server (it would replace the real key).
      await axios.put(
        `${API_URL}/settings/ai`,
        null,
        {
          params: {
            ai_provider: settings.ai_provider,
            ai_fallback_providers: settings.ai_fallback_providers || '',
            openai_api_key: settings.openai_api_key && settings.openai_api_key !== '***'
              ? settings.openai_api_key : '',
            openai_model: settings.openai_model,
            openai_base_url: settings.openai_base_url,
            anthropic_api_key: settings.anthropic_api_key && settings.anthropic_api_key !== '***'
              ? settings.anthropic_api_key : '',
            anthropic_model: settings.anthropic_model,
            anthropic_base_url: settings.anthropic_base_url
          },
          headers: { Authorization: `Bearer ${token}` }
        }
      )
      if (settings.ai_provider === 'llama_cpp') {
        // Save llama.cpp connection details as well
        await axios.put(
          `${API_URL}/settings/llm`,
          null,
          {
            params: {
              llama_cpp_url: settings.llama_cpp_url,
              llama_cpp_model: settings.llama_cpp_model
            },
            headers: { Authorization: `Bearer ${token}` }
          }
        )
      }
      
      setMessage(t('settings.aiSaved'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.aiSaveFailed'))
      setMessageType('error')
    }
  }

  const loadOidcConfig = async () => {
    try {
      const token = localStorage.getItem('token')
      const res = await axios.get(`${API_URL}/admin/oidc/config`, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setOidc({ ...res.data, oidc_client_secret: '' })
    } catch (error) {
      console.error('Failed to load OIDC settings:', error)
    }
  }

  const handleOidcUpdate = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const token = localStorage.getItem('token')
      const res = await axios.put(`${API_URL}/admin/oidc/config`, oidc, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setOidc({ ...res.data, oidc_client_secret: '' })
      setMessage(t('sso.saved'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('sso.saveFailed'))
      setMessageType('error')
    }
  }

  const handleTestOidc = async () => {
    setOidcTest(null)
    try {
      const token = localStorage.getItem('token')
      const res = await axios.post(
        `${API_URL}/admin/oidc/test`,
        { issuer_url: oidc.oidc_issuer_url },
        { headers: { Authorization: `Bearer ${token}` } }
      )
      setOidcTest({ ok: true, message: t('sso.testOk', { issuer: res.data.issuer || '' }) })
    } catch (error: any) {
      setOidcTest({ ok: false, message: error.response?.data?.detail || t('sso.testFailed') })
    }
  }

  const loadSamlConfig = async () => {
    try {
      const token = localStorage.getItem('token')
      const res = await axios.get(`${API_URL}/admin/saml/config`, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setSaml({ ...res.data, saml_idp_x509_cert: '' })
    } catch (error) {
      console.error('Failed to load SAML settings:', error)
    }
  }

  const handleSamlSave = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const token = localStorage.getItem('token')
      const res = await axios.put(`${API_URL}/admin/saml/config`, saml, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setSaml({ ...res.data, saml_idp_x509_cert: '' })
      setMessage(t('sso.samlSaved'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('sso.samlSaveFailed'))
      setMessageType('error')
    }
  }

  const handleTestSaml = async () => {
    setSamlTest(null)
    try {
      const token = localStorage.getItem('token')
      const res = await axios.post(`${API_URL}/admin/saml/test`, null, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setSamlTest({ ok: true, message: t('sso.samlTestOk', { sp: res.data.sp_entity_id || '' }) })
    } catch (error: any) {
      setSamlTest({ ok: false, message: error.response?.data?.detail || t('sso.samlTestFailed') })
    }
  }

  const handleLDAPUpdate = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const token = localStorage.getItem('token')
      await axios.put(
        `${API_URL}/admin/ldap/config`,
        null,
        {
          params: {
            ldap_server_url: settings.ldap_server_url,
            ldap_base_dn: settings.ldap_base_dn,
            ldap_bind_dn: settings.ldap_bind_dn,
            ldap_bind_password: settings.ldap_bind_password,
            ldap_user_filter: settings.ldap_user_filter,
            ldap_username_attribute: settings.ldap_username_attribute,
            ldap_email_attribute: settings.ldap_email_attribute,
            ldap_fullname_attribute: settings.ldap_fullname_attribute,
            ldap_sync_enabled: settings.ldap_sync_enabled,
            ldap_sync_interval_hours: settings.ldap_sync_interval_hours
          },
          headers: { Authorization: `Bearer ${token}` }
        }
      )
      setMessage(t('settings.ldapSaved'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.ldapSaveFailed'))
      setMessageType('error')
    }
  }

  const handleTestLDAP = async () => {
    try {
      const token = localStorage.getItem('token')
      const res = await axios.post(
        `${API_URL}/admin/ldap/test-connection`,
        null,
        {
          params: {
            ldap_server_url: settings.ldap_server_url,
            ldap_base_dn: settings.ldap_base_dn,
            ldap_bind_dn: settings.ldap_bind_dn,
            ldap_bind_password: settings.ldap_bind_password
          },
          headers: { Authorization: `Bearer ${token}` }
        }
      )
      setLdapTestSuccess(true)
      setLdapTestResult(res.data.message || t('settings.ldapTestOk'))
    } catch (error: any) {
      setLdapTestSuccess(false)
      setLdapTestResult(error.response?.data?.detail || t('settings.ldapTestFailed'))
    }
  }

  const handleSyncLDAP = async () => {
    setLdapSyncing(true)
    try {
      const token = localStorage.getItem('token')
      const res = await axios.post(
        `${API_URL}/admin/ldap/sync`,
        null,
        { headers: { Authorization: `Bearer ${token}` } }
      )
      setLdapSyncSuccess(true)
      setLdapSyncResult(t('settings.ldapSyncResult', { created: res.data.created, updated: res.data.updated }))
    } catch (error: any) {
      setLdapSyncSuccess(false)
      setLdapSyncResult(error.response?.data?.detail || t('settings.ldapSyncFailed'))
    } finally {
      setLdapSyncing(false)
    }
  }

  const handleEmailUpdate = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const token = localStorage.getItem('token')
      await axios.put(
        `${API_URL}/settings/email`,
        null,
        {
          params: {
            smtp_host: settings.smtp_host,
            smtp_port: settings.smtp_port,
            username: settings.smtp_username,
            password: emailPassword,
            from_address: settings.smtp_from,
            smtp_tls: settings.smtp_tls
          },
          headers: { Authorization: `Bearer ${token}` }
        }
      )
      setMessage(t('settings.emailSaved'))
      setMessageType('success')
      setEmailPassword('')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.emailSaveFailed'))
      setMessageType('error')
    }
  }

  const handleTestEmail = async () => {
    setTestEmail({ loading: true, result: null, error: '' })
    try {
      const token = localStorage.getItem('token')
      const response = await axios.post(
        `${API_URL}/settings/test-email`,
        null,
        { params: { to_email: testEmailTo }, headers: { Authorization: `Bearer ${token}` } }
      )
      setTestEmail({ loading: false, result: response.data, error: '' })
    } catch (error: any) {
      setTestEmail({ loading: false, result: null, error: error.response?.data?.detail || t('settings.emailTestFailed') })
    }
  }

  const handleBrandingSave = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const token = localStorage.getItem('token')
      await axios.put(
        `${API_URL}/settings/branding`,
        null,
        {
          params: { system_name: brandingForm.system_name },
          headers: { Authorization: `Bearer ${token}` }
        }
      )
      // Refresh branding context
      await refreshBranding()
      setMessage(t('settings.brandingSaved'))
    } catch (error: any) {
      console.error('Save error:', error.response?.data || error.message)
      setMessage(error.response?.data?.detail || t('settings.brandingSaveFailed'))
      setMessageType('error')
    }
  }

  const handleLogoUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return
    try {
      const token = localStorage.getItem('token')
      const fd = new FormData()
      fd.append('file', file)
      const res = await axios.post(`${API_URL}/settings/branding/logo`, fd, {
        headers: { Authorization: `Bearer ${token}` }
      })
      await refreshBranding()
      setMessage(t('settings.logoUploaded'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.logoUploadFailed'))
      setMessageType('error')
    }
  }

  const handleLogoRemove = async () => {
    try {
      const token = localStorage.getItem('token')
      await axios.delete(`${API_URL}/settings/branding/logo`, {
        headers: { Authorization: `Bearer ${token}` }
      })
      await refreshBranding()
      setMessage(t('settings.logoRemoved'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.logoRemoveFailed'))
      setMessageType('error')
    }
  }

  const handleImapUpdate = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const token = localStorage.getItem('token')
      await axios.put(
        `${API_URL}/settings/imap`,
        null,
        {
          params: {
            imap_monitor_enabled: imapSettings.imap_monitor_enabled,
            imap_host: imapSettings.imap_host,
            imap_port: imapSettings.imap_port,
            imap_username: imapSettings.imap_username,
            imap_password: imapPassword,
            imap_poll_interval: imapSettings.imap_poll_interval,
            imap_folder: imapSettings.imap_folder,
            imap_trash_folder: imapSettings.imap_trash_folder,
            imap_default_workflow_id: imapSettings.imap_default_workflow_id
          },
          headers: { Authorization: `Bearer ${token}` }
        }
      )
      setMessage(t('settings.imapSaved'))
      setMessageType('success')
      setImapPassword('')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.imapSaveFailed'))
      setMessageType('error')
    }
  }

  const handleImapTest = async () => {
    setImapTesting(true)
    setImapTestResult(null)
    try {
      const token = localStorage.getItem('token')
      const response = await axios.post(
        `${API_URL}/settings/imap/test`,
        null,
        { headers: { Authorization: `Bearer ${token}` } }
      )
      setImapTestResult(response.data)
    } catch (error: any) {
      setImapTestResult({ connected: false, error: error.response?.data?.detail || t('settings.imapTestFailed') })
    } finally {
      setImapTesting(false)
    }
  }

  const handleImapPollNow = async () => {
    setImapPolling(true)
    try {
      const token = localStorage.getItem('token')
      await axios.post(
        `${API_URL}/settings/imap/poll-now`,
        null,
        { headers: { Authorization: `Bearer ${token}` } }
      )
      setMessage(t('settings.imapPollSuccess'))
      setMessageType('success')
    } catch (error: any) {
      setMessage(error.response?.data?.detail || t('settings.imapPollFailed'))
      setMessageType('error')
    } finally {
      setImapPolling(false)
    }
  }

  if (loading || !brandingReady) {
    return <div className="loading">{t('settings.loading')}</div>
  }

  return (
    <div>
      <div className="card-header">
        <h2>{t('settings.title')}</h2>
      </div>

      {message && <div className={messageType === 'error' ? 'error' : 'success'} style={{ marginBottom: '1rem' }}>{message}</div>}

      <CollapsibleCard title={t('settings.appearance')} defaultOpen={false}>
        <p style={{ color: 'var(--text-muted)', marginBottom: '0.75rem' }}>
          {t('settings.appearanceDesc')}
        </p>
        <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'center' }}>
          <ThemeToggle />
          <LanguageSelector />
        </div>
        <p style={{ color: 'var(--text-muted)', marginTop: '0.75rem', marginBottom: 0 }}>
          {t('settings.languageDesc')}
        </p>
      </CollapsibleCard>

      <CollapsibleCard title={t('settings.llmTitle')} defaultOpen={false}>
        <form onSubmit={handleLLMUpdate}>
          <div className="form-group">
            <label className="form-label">{t('settings.aiProvider')}</label>
            <select
              className="form-input"
              value={settings.ai_provider}
              onChange={(e) => setSettings({...settings, ai_provider: e.target.value})}
            >
              <option value="llama_cpp">{t('settings.aiProviderLlama')}</option>
              <option value="openai">{t('settings.aiProviderOpenai')}</option>
              <option value="anthropic">{t('settings.aiProviderAnthropic')}</option>
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">{t('settings.aiFallbackProviders')}</label>
            <input
              type="text"
              className="form-input"
              value={settings.ai_fallback_providers || ''}
              onChange={(e) => setSettings({...settings, ai_fallback_providers: e.target.value})}
              placeholder="openai,anthropic,llama_cpp"
            />
            <small style={{ color: '#7f8c8d' }}>
              {t('settings.aiFallbackHint')}
            </small>
          </div>

          {settings.ai_provider === 'llama_cpp' && (
            <>
              <div className="form-group">
                <label className="form-label">{t('settings.llamaUrl')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={settings.llama_cpp_url}
                  onChange={(e) => setSettings({...settings, llama_cpp_url: e.target.value})}
                  placeholder="http://localhost:8081"
                />
              </div>
              <div className="form-group">
                <label className="form-label">{t('settings.modelName')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={settings.llama_cpp_model}
                  onChange={(e) => setSettings({...settings, llama_cpp_model: e.target.value})}
                  placeholder="default"
                />
              </div>
            </>
          )}

          {settings.ai_provider === 'openai' && (
            <>
              <div className="form-group">
                <label className="form-label">{t('settings.openaiApiKey')}</label>
                <input
                  type="password"
                  className="form-input"
                  value={settings.openai_api_key}
                  onChange={(e) => setSettings({...settings, openai_api_key: e.target.value})}
                  placeholder="sk-..."
                />
              </div>
              <div className="form-group">
                <label className="form-label">{t('settings.openaiModel')}</label>
                <input
                  type="text"
                  className="form-input"
                  list="openai-model-presets"
                  value={settings.openai_model}
                  onChange={(e) => setSettings({...settings, openai_model: e.target.value})}
                  placeholder="gpt-4o"
                />
                <datalist id="openai-model-presets">
                  <option value="gpt-4o" />
                  <option value="gpt-4.1" />
                  <option value="gpt-4-turbo" />
                  <option value="gpt-3.5-turbo" />
                </datalist>
                <small style={{ color: '#7f8c8d' }}>
                  {t('settings.openaiModelHint')}
                </small>
              </div>
              <div className="form-group">
                <label className="form-label">{t('settings.baseUrl')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={settings.openai_base_url}
                  onChange={(e) => setSettings({...settings, openai_base_url: e.target.value})}
                  placeholder="https://api.openai.com/v1"
                />
              </div>
            </>
          )}

          {settings.ai_provider === 'anthropic' && (
            <>
              <div className="form-group">
                <label className="form-label">{t('settings.anthropicApiKey')}</label>
                <input
                  type="password"
                  className="form-input"
                  value={settings.anthropic_api_key}
                  onChange={(e) => setSettings({...settings, anthropic_api_key: e.target.value})}
                  placeholder="sk-ant-..."
                />
              </div>
              <div className="form-group">
                <label className="form-label">{t('settings.anthropicModel')}</label>
                <input
                  type="text"
                  className="form-input"
                  list="anthropic-model-presets"
                  value={settings.anthropic_model}
                  onChange={(e) => setSettings({...settings, anthropic_model: e.target.value})}
                  placeholder="claude-sonnet-5-5"
                />
                <datalist id="anthropic-model-presets">
                  <option value="claude-sonnet-5-5" />
                  <option value="claude-opus-5-5" />
                  <option value="claude-haiku-5-5" />
                </datalist>
              </div>
              <div className="form-group">
                <label className="form-label">{t('settings.baseUrl')}</label>
                <input
                  type="text"
                  className="form-input"
                  value={settings.anthropic_base_url}
                  onChange={(e) => setSettings({...settings, anthropic_base_url: e.target.value})}
                  placeholder="https://api.anthropic.com/v1"
                />
              </div>
            </>
          )}

          <button type="submit" className="btn btn-success">{t('settings.saveAi')}</button>
        </form>
      </CollapsibleCard>

      <CollapsibleCard title={t('settings.ldapTitle')} defaultOpen={false}>
        <form onSubmit={handleLDAPUpdate}>
          <div className="form-group">
            <label className="form-label">{t('settings.ldapServerUrl')}</label>
            <input
              type="text"
              className="form-input"
              value={settings.ldap_server_url}
              onChange={(e) => setSettings({...settings, ldap_server_url: e.target.value})}
              placeholder="ldap://ldap.example.com:389"
            />
          </div>
          
          <div className="form-group">
            <label className="form-label">{t('settings.ldapBaseDn')}</label>
            <input
              type="text"
              className="form-input"
              value={settings.ldap_base_dn}
              onChange={(e) => setSettings({...settings, ldap_base_dn: e.target.value})}
              placeholder="dc=example,dc=com"
            />
          </div>
          
          <div className="form-group">
            <label className="form-label">{t('settings.ldapBindDn')}</label>
            <input
              type="text"
              className="form-input"
              value={settings.ldap_bind_dn}
              onChange={(e) => setSettings({...settings, ldap_bind_dn: e.target.value})}
              placeholder="cn=admin,dc=example,dc=com"
            />
          </div>
          
          <div className="form-group">
            <label className="form-label">{t('settings.ldapBindPassword')}</label>
            <input
              type="password"
              className="form-input"
              value={settings.ldap_bind_password || ''}
              onChange={(e) => setSettings({...settings, ldap_bind_password: e.target.value})}
              placeholder={t('settings.ldapBindPasswordPlaceholder')}
            />
          </div>
          
          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('settings.ldapUsernameAttr')}</label>
              <input
                type="text"
                className="form-input"
                value={settings.ldap_username_attribute}
                onChange={(e) => setSettings({...settings, ldap_username_attribute: e.target.value})}
                placeholder="uid"
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('settings.ldapEmailAttr')}</label>
              <input
                type="text"
                className="form-input"
                value={settings.ldap_email_attribute}
                onChange={(e) => setSettings({...settings, ldap_email_attribute: e.target.value})}
                placeholder="mail"
              />
            </div>
          </div>
          
          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('settings.ldapFullnameAttr')}</label>
              <input
                type="text"
                className="form-input"
                value={settings.ldap_fullname_attribute}
                onChange={(e) => setSettings({...settings, ldap_fullname_attribute: e.target.value})}
                placeholder="cn"
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('settings.ldapUserFilter')}</label>
              <input
                type="text"
                className="form-input"
                value={settings.ldap_user_filter}
                onChange={(e) => setSettings({...settings, ldap_user_filter: e.target.value})}
                placeholder="(objectClass=person)"
              />
            </div>
          </div>
          
          <div className="form-group">
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
              <input
                type="checkbox"
                checked={settings.ldap_sync_enabled}
                onChange={(e) => setSettings({...settings, ldap_sync_enabled: e.target.checked})}
              />
              {t('settings.ldapSyncEnabled')}
            </label>
          </div>
          
          {settings.ldap_sync_enabled && (
            <div className="form-group">
              <label className="form-label">{t('settings.ldapSyncInterval')}</label>
              <input
                type="number"
                className="form-input"
                value={settings.ldap_sync_interval_hours}
                onChange={(e) => setSettings({...settings, ldap_sync_interval_hours: parseInt(e.target.value) || 24})}
                min={1}
                max={168}
              />
            </div>
          )}
          
          <div style={{ display: 'flex', gap: '0.5rem' }}>
            <button type="submit" className="btn btn-success">{t('settings.saveLdap')}</button>
            <button type="button" className="btn btn-secondary" onClick={handleTestLDAP}>
              {t('settings.ldapTest')}
            </button>
            <button type="button" className="btn btn-primary" onClick={handleSyncLDAP} disabled={ldapSyncing}>
              {ldapSyncing ? t('settings.ldapSyncing') : t('settings.ldapSyncNow')}
            </button>
          </div>
          
          {ldapTestResult && (
            <div style={{ marginTop: '1rem', padding: '0.75rem', borderRadius: '4px', backgroundColor: ldapTestSuccess ? '#d4edda' : '#f8d7da', color: ldapTestSuccess ? '#155724' : '#721c24' }}>
              {ldapTestResult}
            </div>
          )}
          
          {ldapSyncResult && (
            <div style={{ marginTop: '1rem', padding: '0.75rem', borderRadius: '4px', backgroundColor: ldapSyncSuccess ? '#d4edda' : '#f8d7da', color: ldapSyncSuccess ? '#155724' : '#721c24' }}>
              <strong>{t('settings.ldapSyncResultLabel')}</strong> {ldapSyncResult}
            </div>
          )}
        </form>
      </CollapsibleCard>

      <CollapsibleCard title={t('sso.settingsTitle')} defaultOpen={false}>
        <form onSubmit={handleOidcUpdate}>
          <div className="form-group">
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
              <input
                type="checkbox"
                checked={oidc.oidc_enabled}
                onChange={(e) => setOidc({ ...oidc, oidc_enabled: e.target.checked })}
              />
              {t('sso.enabled')}
            </label>
          </div>

          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('sso.issuerUrl')}</label>
              <input
                type="text"
                className="form-input"
                value={oidc.oidc_issuer_url}
                onChange={(e) => setOidc({ ...oidc, oidc_issuer_url: e.target.value })}
                placeholder="https://idp.example.com"
              />
              <small style={{ color: '#7f8c8d' }}>{t('sso.issuerHint')}</small>
            </div>
            <div className="form-group">
              <label className="form-label">{t('sso.providerName')}</label>
              <input
                type="text"
                className="form-input"
                value={oidc.oidc_provider_name}
                onChange={(e) => setOidc({ ...oidc, oidc_provider_name: e.target.value })}
                placeholder="Single Sign-On"
              />
            </div>
          </div>

          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('sso.clientId')}</label>
              <input
                type="text"
                className="form-input"
                value={oidc.oidc_client_id}
                onChange={(e) => setOidc({ ...oidc, oidc_client_id: e.target.value })}
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('sso.clientSecret')}</label>
              <input
                type="password"
                className="form-input"
                value={oidc.oidc_client_secret}
                onChange={(e) => setOidc({ ...oidc, oidc_client_secret: e.target.value })}
                placeholder={t('sso.clientSecretPlaceholder')}
              />
              {oidc.has_client_secret && (
                <small style={{ color: '#7f8c8d' }}>{t('sso.secretStored')}</small>
              )}
            </div>
          </div>

          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('sso.scopes')}</label>
              <input
                type="text"
                className="form-input"
                value={oidc.oidc_scopes}
                onChange={(e) => setOidc({ ...oidc, oidc_scopes: e.target.value })}
                placeholder="openid email profile"
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('sso.allowedDomains')}</label>
              <input
                type="text"
                className="form-input"
                value={oidc.oidc_allowed_domains}
                onChange={(e) => setOidc({ ...oidc, oidc_allowed_domains: e.target.value })}
                placeholder="example.com,corp.example.com"
              />
              <small style={{ color: '#7f8c8d' }}>{t('sso.allowedDomainsHint')}</small>
            </div>
          </div>

          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('sso.redirectUri')}</label>
              <input
                type="text"
                className="form-input"
                value={oidc.oidc_redirect_uri}
                onChange={(e) => setOidc({ ...oidc, oidc_redirect_uri: e.target.value })}
                placeholder="https://workflow.example.com/auth/oidc/callback"
              />
              <small style={{ color: '#7f8c8d' }}>{t('sso.redirectUriHint')}</small>
            </div>
            <div className="form-group">
              <label className="form-label">{t('sso.frontendUrl')}</label>
              <input
                type="text"
                className="form-input"
                value={oidc.oidc_frontend_url}
                onChange={(e) => setOidc({ ...oidc, oidc_frontend_url: e.target.value })}
                placeholder="https://workflow.example.com"
              />
              <small style={{ color: '#7f8c8d' }}>{t('sso.frontendUrlHint')}</small>
            </div>
          </div>

          <div className="grid grid-2">
            <div className="form-group">
              <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                <input
                  type="checkbox"
                  checked={oidc.oidc_auto_provision}
                  onChange={(e) => setOidc({ ...oidc, oidc_auto_provision: e.target.checked })}
                />
                {t('sso.autoProvision')}
              </label>
            </div>
            <div className="form-group">
              <label className="form-label">{t('sso.defaultRole')}</label>
              <select
                className="form-input"
                value={oidc.oidc_default_role}
                onChange={(e) => setOidc({ ...oidc, oidc_default_role: e.target.value })}
              >
                <option value="user">user</option>
                <option value="staff">staff</option>
                <option value="developer">developer</option>
                <option value="cmdb_manager">cmdb_manager</option>
              </select>
            </div>
          </div>

          <div style={{ display: 'flex', gap: '0.5rem' }}>
            <button type="submit" className="btn btn-success">{t('sso.save')}</button>
            <button type="button" className="btn btn-secondary" onClick={handleTestOidc}>
              {t('sso.test')}
            </button>
          </div>

          {oidcTest && (
            <div
              role="status"
              style={{
                marginTop: '1rem', padding: '0.75rem', borderRadius: '4px',
                backgroundColor: oidcTest.ok ? '#d4edda' : '#f8d7da',
                color: oidcTest.ok ? '#155724' : '#721c24',
              }}
            >
              {oidcTest.message}
            </div>
          )}
        </form>
      </CollapsibleCard>

      <CollapsibleCard title={t('sso.samlTitle')} defaultOpen={false}>
        <form onSubmit={handleSamlSave}>
          <div className="grid grid-2">
            <div className="form-group">
              <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                <input
                  type="checkbox"
                  checked={saml.saml_enabled}
                  onChange={(e) => setSaml({ ...saml, saml_enabled: e.target.checked })}
                />
                {t('sso.samlEnabled')}
              </label>
            </div>
            <div className="form-group">
              <label className="form-label">{t('sso.providerName')}</label>
              <input
                type="text"
                className="form-input"
                value={saml.saml_provider_name}
                onChange={(e) => setSaml({ ...saml, saml_provider_name: e.target.value })}
              />
            </div>
          </div>

          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('sso.samlIdpEntityId')}</label>
              <input
                type="text"
                className="form-input"
                value={saml.saml_idp_entity_id}
                onChange={(e) => setSaml({ ...saml, saml_idp_entity_id: e.target.value })}
                placeholder="https://idp.example.com/metadata"
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('sso.samlIdpSsoUrl')}</label>
              <input
                type="text"
                className="form-input"
                value={saml.saml_idp_sso_url}
                onChange={(e) => setSaml({ ...saml, saml_idp_sso_url: e.target.value })}
                placeholder="https://idp.example.com/sso/saml"
              />
            </div>
          </div>

          <div className="form-group">
            <label className="form-label">{t('sso.samlIdpCert')}</label>
            <textarea
              className="form-input"
              rows={4}
              value={saml.saml_idp_x509_cert}
              onChange={(e) => setSaml({ ...saml, saml_idp_x509_cert: e.target.value })}
              placeholder={t('sso.samlIdpCertPlaceholder')}
            />
            {saml.has_x509_cert && (
              <small style={{ color: '#27ae60', display: 'block', marginTop: '0.25rem' }}>
                {t('sso.samlCertStored')}
              </small>
            )}
            <small style={{ color: '#7f8c8d' }}>{t('sso.samlIdpCertHint')}</small>
          </div>

          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('sso.samlSpEntityId')}</label>
              <input
                type="text"
                className="form-input"
                value={saml.saml_sp_entity_id}
                onChange={(e) => setSaml({ ...saml, saml_sp_entity_id: e.target.value })}
              />
              <small style={{ color: '#7f8c8d' }}>
                {t('sso.samlSpEntityIdHint', { sp: saml.effective_sp_entity_id || 'instant-workflow' })}
              </small>
            </div>
            <div className="form-group">
              <label className="form-label">{t('sso.samlAcsUrl')}</label>
              <input
                type="text"
                className="form-input"
                value={saml.saml_acs_url}
                onChange={(e) => setSaml({ ...saml, saml_acs_url: e.target.value })}
              />
              <small style={{ color: '#7f8c8d' }}>
                {t('sso.samlAcsUrlHint', { path: saml.acs_path || '/auth/saml/acs' })}
              </small>
            </div>
          </div>

          <div className="form-group">
            <label className="form-label">{t('sso.frontendUrl')}</label>
            <input
              type="text"
              className="form-input"
              value={saml.saml_frontend_url}
              onChange={(e) => setSaml({ ...saml, saml_frontend_url: e.target.value })}
              placeholder="https://workflow.example.com"
            />
            <small style={{ color: '#7f8c8d' }}>{t('sso.frontendUrlHint')}</small>
          </div>

          <div className="form-group">
            <label className="form-label">{t('sso.allowedDomains')}</label>
            <input
              type="text"
              className="form-input"
              value={saml.saml_allowed_domains}
              onChange={(e) => setSaml({ ...saml, saml_allowed_domains: e.target.value })}
              placeholder="example.com,corp.example.com"
            />
            <small style={{ color: '#7f8c8d' }}>{t('sso.allowedDomainsHint')}</small>
          </div>

          <div className="grid grid-2">
            <div className="form-group">
              <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                <input
                  type="checkbox"
                  checked={saml.saml_auto_provision}
                  onChange={(e) => setSaml({ ...saml, saml_auto_provision: e.target.checked })}
                />
                {t('sso.autoProvision')}
              </label>
            </div>
            <div className="form-group">
              <label className="form-label">{t('sso.defaultRole')}</label>
              <select
                className="form-input"
                value={saml.saml_default_role}
                onChange={(e) => setSaml({ ...saml, saml_default_role: e.target.value })}
              >
                <option value="user">user</option>
                <option value="staff">staff</option>
                <option value="developer">developer</option>
                <option value="cmdb_manager">cmdb_manager</option>
              </select>
            </div>
          </div>

          <div style={{ display: 'flex', gap: '0.5rem' }}>
            <button type="submit" className="btn btn-success">{t('sso.samlSave')}</button>
            <button type="button" className="btn btn-secondary" onClick={handleTestSaml}>
              {t('sso.samlTest')}
            </button>
          </div>

          {samlTest && (
            <div
              role="status"
              style={{
                marginTop: '1rem', padding: '0.75rem', borderRadius: '4px',
                backgroundColor: samlTest.ok ? '#d4edda' : '#f8d7da',
                color: samlTest.ok ? '#155724' : '#721c24',
              }}
            >
              {samlTest.message}
            </div>
          )}
        </form>
      </CollapsibleCard>

<CollapsibleCard title={t('settings.emailTitle')} defaultOpen={false}>
        <form onSubmit={handleEmailUpdate}>
          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('settings.smtpHost')}</label>
              <input
                type="text"
                className="form-input"
                value={settings.smtp_host}
                onChange={(e) => setSettings({...settings, smtp_host: e.target.value})}
                placeholder="smtp.example.com"
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('settings.smtpPort')}</label>
              <input
                type="number"
                className="form-input"
                value={settings.smtp_port}
                onChange={(e) => setSettings({...settings, smtp_port: parseInt(e.target.value) || 587})}
              />
            </div>
          </div>
          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('settings.username')}</label>
              <input
                type="text"
                className="form-input"
                value={settings.smtp_username}
                onChange={(e) => setSettings({...settings, smtp_username: e.target.value})}
                placeholder={t('settings.smtpUsernamePlaceholder')}
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('settings.password')} {settings.smtp_username ? '' : t('settings.smtpPasswordUnused')}</label>
              <input
                type="password"
                className="form-input"
                value={emailPassword}
                onChange={(e) => setEmailPassword(e.target.value)}
                placeholder={settings.smtp_username ? t('settings.smtpPasswordPlaceholder') : ''}
              />
            </div>
          </div>
          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('settings.fromAddress')}</label>
              <input
                type="email"
                className="form-input"
                value={settings.smtp_from}
                onChange={(e) => setSettings({...settings, smtp_from: e.target.value})}
                placeholder="noreply@example.com"
              />
            </div>
            <div className="form-group" style={{ display: 'flex', alignItems: 'end' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: '6px', paddingBottom: '8px' }}>
                <input
                  type="checkbox"
                  checked={settings.smtp_tls}
                  onChange={(e) => setSettings({...settings, smtp_tls: e.target.checked})}
                />
                {t('settings.useStarttls')}
              </label>
            </div>
          </div>
          <button type="submit" className="btn btn-success">{t('settings.saveEmail')}</button>
        </form>

        <div style={{ marginTop: '1.25rem', borderTop: '1px solid #dee2e6', paddingTop: '1rem' }}>
          <h4 style={{ margin: '0 0 0.5rem 0' }}>{t('settings.emailTestTitle')}</h4>
          <p style={{ color: '#6c757d', fontSize: '0.85rem', margin: '0 0 0.75rem 0' }}>
            {t('settings.emailTestHint')}
          </p>
          <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
            <input
              type="email"
              className="form-input"
              value={testEmailTo}
              onChange={(e) => setTestEmailTo(e.target.value)}
              placeholder="you@example.com"
              style={{ maxWidth: '300px' }}
            />
            <button
              className="btn btn-primary"
              onClick={handleTestEmail}
              disabled={testEmail.loading || !testEmailTo.trim()}
            >
              {testEmail.loading ? t('settings.emailTestSending') : t('settings.emailTestSend')}
            </button>
          </div>
          {testEmail.error && (
            <div className="error" style={{ marginTop: '0.5rem' }}>{testEmail.error}</div>
          )}
          {testEmail.result && (
            <div style={{
              marginTop: '0.75rem', padding: '0.75rem', borderRadius: '4px',
              backgroundColor: testEmail.result.ok ? '#d4edda' : '#f8d7da',
              color: testEmail.result.ok ? '#155724' : '#721c24',
              fontSize: '0.9rem'
            }}>
              {testEmail.result.ok ? (
                <strong>{t('settings.emailDeliveredTo', { to: testEmail.result.to, host: testEmail.result.host, port: testEmail.result.port, tls: testEmail.result.tls ? ' (STARTTLS)' : '' })}</strong>
              ) : (
                <>
                  <strong>{t('settings.emailFailedStage', { stage: testEmail.result.stage })}</strong>
                  <div style={{ marginTop: '0.25rem', fontFamily: 'monospace', wordBreak: 'break-word' }}>
                    {testEmail.result.error}
                  </div>
                </>
              )}
              <div style={{ marginTop: '0.5rem', fontSize: '0.8rem', opacity: 0.8 }}>
                {t('settings.emailConfigInUse', {
                  host: testEmail.result.host || t('settings.emailNone'),
                  port: testEmail.result.port,
                  tls: testEmail.result.tls ? t('settings.emailOn') : t('settings.emailOff'),
                  from: testEmail.result.from_addr || t('settings.emailNone'),
                  auth: testEmail.result.username_configured ? t('settings.emailYes') : t('settings.emailNo'),
                })}
              </div>
            </div>
          )}
        </div>
</CollapsibleCard>

<CollapsibleCard title={t('settings.brandingTitle')} defaultOpen={false}>
        <form onSubmit={handleBrandingSave}>
          <div className="form-group">
            <label className="form-label">{t('settings.systemName')}</label>
            <input
              type="text"
              className="form-input"
              value={brandingForm.system_name}
              onChange={(e) => setBrandingForm({...brandingForm, system_name: e.target.value})}
              placeholder="Instant Workflow"
            />
          </div>
          <button type="submit" className="btn btn-success">{t('settings.saveBranding')}</button>
        </form>

        <div style={{ marginTop: '1rem' }}>
          <label className="form-label">{t('settings.logo')}</label>
          {logoPreview && (
            <div style={{ marginBottom: '0.5rem', display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
              <img src={logoPreview} alt={t('settings.logoPreview')} className="brand-logo" style={{ height: '48px' }} />
              <button type="button" className="btn btn-sm btn-danger" onClick={handleLogoRemove}>{t('settings.remove')}</button>
            </div>
          )}
          <input type="file" accept="image/*" className="form-input" onChange={handleLogoUpload} />
          <small style={{ color: '#7f8c8d' }}>{t('settings.logoHint')}</small>
        </div>
</CollapsibleCard>

<CollapsibleCard title={t('settings.offeringsTitle')} defaultOpen={false}>
        <p style={{ color: '#7f8c8d', marginBottom: '1rem', fontSize: '0.9rem' }}>
          {t('settings.offeringsHint')}
        </p>
        <form onSubmit={handleBannerSave}>
          <div className="form-group" style={{ marginBottom: '0.75rem' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={bannerForm.banner_enabled}
                onChange={(e) => setBannerForm({ ...bannerForm, banner_enabled: e.target.checked })}
                style={{ width: '18px', height: '18px' }}
              />
              <span className="form-label" style={{ margin: 0 }}>{t('settings.bannerShow')}</span>
              {bannerForm.banner_enabled && (
                <span className="badge badge-success" style={{ marginLeft: '0.5rem' }}>{t('settings.bannerVisible')}</span>
              )}
            </label>
          </div>

          <div className="form-group">
            <label className="form-label">{t('settings.bannerTitle')}</label>
            <input
              type="text"
              className="form-input"
              value={bannerForm.banner_title}
              onChange={(e) => setBannerForm({ ...bannerForm, banner_title: e.target.value })}
              placeholder={t('settings.bannerTitlePlaceholder')}
              disabled={!bannerForm.banner_enabled}
            />
          </div>

          <div className="form-group">
            <label className="form-label">{t('settings.bannerMessage')}</label>
            <textarea
              className="form-textarea"
              value={bannerForm.banner_message}
              onChange={(e) => setBannerForm({ ...bannerForm, banner_message: e.target.value })}
              placeholder={t('settings.bannerMessagePlaceholder')}
              rows={3}
              disabled={!bannerForm.banner_enabled}
            />
          </div>

          <div className="form-group">
            <label className="form-label">{t('settings.bannerColor')}</label>
            <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
              <input
                type="color"
                value={bannerForm.banner_color}
                onChange={(e) => setBannerForm({ ...bannerForm, banner_color: e.target.value })}
                disabled={!bannerForm.banner_enabled}
                style={{ width: '48px', height: '36px', border: 'none', cursor: 'pointer' }}
              />
              <input
                type="text"
                className="form-input"
                value={bannerForm.banner_color}
                onChange={(e) => setBannerForm({ ...bannerForm, banner_color: e.target.value })}
                disabled={!bannerForm.banner_enabled}
                style={{ maxWidth: '120px' }}
              />
              <div style={{ width: '100%', height: '4px', backgroundColor: bannerForm.banner_color, borderRadius: '2px' }} />
            </div>
          </div>

          <button type="submit" className="btn btn-success">{t('settings.saveBanner')}</button>
        </form>
</CollapsibleCard>

<CollapsibleCard title={t('settings.marketplaceCategoriesTitle')} defaultOpen={false}>
        <p style={{ color: '#7f8c8d', marginBottom: '1rem', fontSize: '0.9rem' }}>
          {t('settings.marketplaceCategoriesHint')}
        </p>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', marginBottom: '1rem' }}>
          {marketplaceCategories.map(cat => (
            <span key={cat} style={{
              display: 'inline-flex', alignItems: 'center', gap: '0.4rem',
              backgroundColor: '#ecf0f1', padding: '0.35rem 0.75rem', borderRadius: '20px',
              fontSize: '0.85rem'
            }}>
              {cat}
              <button
                onClick={() => handleRemoveCategory(cat)}
                style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#e74c3c', fontSize: '1rem', lineHeight: 1, padding: 0 }}
                title={t('settings.removeCategory')}
              >
                ×
              </button>
            </span>
          ))}
        </div>
        <form onSubmit={handleAddCategory} style={{ display: 'flex', gap: '0.5rem' }}>
          <input
            type="text"
            className="form-input"
            value={newCategory}
            onChange={(e) => setNewCategory(e.target.value)}
            placeholder={t('settings.newCategoryPlaceholder')}
            style={{ flex: 1 }}
          />
          <button type="submit" className="btn btn-primary" disabled={!newCategory.trim()}>{t('settings.addCategory')}</button>
        </form>
</CollapsibleCard>

      {/* Priority Matrix Configuration (Phase 3) */}
<CollapsibleCard title={t('settings.priorityTitle')} defaultOpen={false}>
        <p style={{ color: '#7f8c8d', marginBottom: '1rem', fontSize: '0.9rem' }}>
          {t('settings.priorityHint')}
        </p>
        <form onSubmit={handlePrioritySave}>
          <div style={{ marginBottom: '1rem' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={priorityMatrix.auto_calculate}
                onChange={(e) => setPriorityMatrix({ ...priorityMatrix, auto_calculate: e.target.checked })}
                style={{ width: '18px', height: '18px' }}
              />
              <span className="form-label" style={{ margin: 0 }}>{t('settings.priorityAuto')}</span>
            </label>
          </div>

          <table className="table" style={{ marginBottom: '1rem' }}>
            <thead>
              <tr>
                <th>ID</th>
                <th>{t('settings.colName')}</th>
                <th>{t('settings.colColor')}</th>
                <th style={{ width: '80px' }}>{t('settings.colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {priorityMatrix.levels.map((lvl: any) => (
                <tr key={lvl.id}>
                  <td>
                    <input
                      type="number"
                      className="form-input"
                      style={{ width: '60px' }}
                      value={lvl.id}
                      onChange={(e) => updatePriorityLevel(lvl.id, 'id', e.target.value)}
                      min={1}
                    />
                  </td>
                  <td>
                    <input
                      type="text"
                      className="form-input"
                      style={{ width: '140px' }}
                      value={lvl.name}
                      onChange={(e) => updatePriorityLevel(lvl.id, 'name', e.target.value)}
                      placeholder={t('settings.priorityNamePlaceholder')}
                    />
                  </td>
                  <td>
                    <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
                      <input
                        type="color"
                        value={lvl.color}
                        onChange={(e) => updatePriorityLevel(lvl.id, 'color', e.target.value)}
                        style={{ width: '36px', height: '30px', border: 'none', cursor: 'pointer' }}
                      />
                      <input
                        type="text"
                        className="form-input"
                        value={lvl.color}
                        onChange={(e) => updatePriorityLevel(lvl.id, 'color', e.target.value)}
                        style={{ width: '90px' }}
                      />
                    </div>
                  </td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-sm btn-danger"
                      onClick={() => removePriorityLevel(lvl.id)}
                      disabled={priorityMatrix.levels.length <= 1}
                    >
                      {t('settings.priorityRemove')}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <div style={{ display: 'flex', gap: '0.5rem' }}>
            <button type="submit" className="btn btn-success">{t('settings.prioritySave')}</button>
            <button type="button" className="btn btn-secondary" onClick={addPriorityLevel}>{t('settings.priorityAddLevel')}</button>
          </div>
        </form>
</CollapsibleCard>

<CollapsibleCard title={t('settings.imapTitle')} defaultOpen={false}>
        <p style={{ color: '#7f8c8d', marginBottom: '1rem', fontSize: '0.9rem' }}>
          {t('settings.imapHint', { tag: '{Rule####}' })}
        </p>
        <form onSubmit={handleImapUpdate}>
          <div className="form-group" style={{ marginBottom: '0.75rem' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={imapSettings.imap_monitor_enabled}
                onChange={(e) => setImapSettings({ ...imapSettings, imap_monitor_enabled: e.target.checked })}
                style={{ width: '18px', height: '18px' }}
              />
              <span className="form-label" style={{ margin: 0 }}>{t('settings.imapEnable')}</span>
              {imapSettings.imap_monitor_enabled && (
                <span className="badge badge-success" style={{ marginLeft: '0.5rem' }}>{t('settings.imapActive')}</span>
              )}
            </label>
          </div>

          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('settings.imapHost')}</label>
              <input
                type="text"
                className="form-input"
                value={imapSettings.imap_host}
                onChange={(e) => setImapSettings({ ...imapSettings, imap_host: e.target.value })}
                placeholder="imap.gmail.com"
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('settings.imapPort')}</label>
              <input
                type="number"
                className="form-input"
                value={imapSettings.imap_port}
                onChange={(e) => setImapSettings({ ...imapSettings, imap_port: parseInt(e.target.value) || 993 })}
              />
            </div>
          </div>

          <div className="grid grid-2">
            <div className="form-group">
              <label className="form-label">{t('settings.username')}</label>
              <input
                type="text"
                className="form-input"
                value={imapSettings.imap_username}
                onChange={(e) => setImapSettings({ ...imapSettings, imap_username: e.target.value })}
                placeholder="user@example.com"
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('settings.imapPassword')}</label>
              <input
                type="password"
                className="form-input"
                value={imapPassword}
                onChange={(e) => setImapPassword(e.target.value)}
                placeholder={t('settings.imapPasswordPlaceholder')}
              />
            </div>
          </div>

          <div className="grid grid-4">
            <div className="form-group">
              <label className="form-label">{t('settings.imapSourceFolder')}</label>
              <input
                type="text"
                className="form-input"
                value={imapSettings.imap_folder}
                onChange={(e) => setImapSettings({ ...imapSettings, imap_folder: e.target.value })}
                placeholder="INBOX"
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('settings.imapTrashFolder')}</label>
              <input
                type="text"
                className="form-input"
                value={imapSettings.imap_trash_folder}
                onChange={(e) => setImapSettings({ ...imapSettings, imap_trash_folder: e.target.value })}
                placeholder="Trash"
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('settings.imapPollInterval')}</label>
              <input
                type="number"
                className="form-input"
                value={imapSettings.imap_poll_interval}
                onChange={(e) => setImapSettings({ ...imapSettings, imap_poll_interval: parseInt(e.target.value) || 300 })}
                min={30}
              />
            </div>
          </div>

          <div className="form-group">
            <label className="form-label">{t('settings.imapDefaultWorkflow')}</label>
            <input
              type="text"
              className="form-input"
              value={imapSettings.imap_default_workflow_id}
              onChange={(e) => setImapSettings({ ...imapSettings, imap_default_workflow_id: e.target.value })}
              placeholder={t('settings.imapDefaultWorkflowPlaceholder')}
            />
            <small style={{ color: '#7f8c8d' }}>{t('settings.imapDefaultWorkflowHint', { tag: '{Rule####}' })}</small>
          </div>

          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
            <button type="submit" className="btn btn-success">{t('settings.imapSave')}</button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={handleImapTest}
              disabled={imapTesting}
            >
              {imapTesting ? t('settings.imapTesting') : t('settings.imapTest')}
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={handleImapPollNow}
              disabled={imapPolling || !imapSettings.imap_monitor_enabled}
            >
              {imapPolling ? t('settings.imapPolling') : t('settings.imapPollNow')}
            </button>
          </div>
        </form>

        {imapTestResult && (
          <div style={{ marginTop: '1rem', padding: '0.75rem', backgroundColor: imapTestResult.connected ? '#d4edda' : '#f8d7da', borderRadius: '4px' }}>
            <strong>{imapTestResult.connected ? t('settings.imapConnected') : t('settings.imapConnectFailed')}</strong>
            {imapTestResult.error && (
              <div style={{ marginTop: '0.5rem' }}>{imapTestResult.error}</div>
            )}
            {imapTestResult.unseen_count !== undefined && (
              <div style={{ marginTop: '0.5rem' }}>
                {t('settings.imapUnseenLabel', { folder: imapTestResult.folder })} <strong>{imapTestResult.unseen_count}</strong>
              </div>
            )}
            {imapTestResult.preview && imapTestResult.preview.length > 0 && (
              <div style={{ marginTop: '0.5rem' }}>
                <strong>{t('settings.imapPreview')}</strong>
                <table style={{ width: '100%', marginTop: '0.5rem', fontSize: '0.85rem', borderCollapse: 'collapse' }}>
                  <thead>
                    <tr style={{ borderBottom: '1px solid #ccc' }}>
                      <th style={{ textAlign: 'left', padding: '4px' }}>{t('settings.imapFrom')}</th>
                      <th style={{ textAlign: 'left', padding: '4px' }}>{t('settings.imapSubject')}</th>
                      <th style={{ textAlign: 'left', padding: '4px' }}>{t('settings.imapRuleTag')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {imapTestResult.preview.map((item: any, i: number) => (
                      <tr key={i} style={{ borderBottom: '1px solid #eee' }}>
                        <td style={{ padding: '4px' }}>{item.from}</td>
                        <td style={{ padding: '4px' }}>{item.subject}</td>
                        <td style={{ padding: '4px' }}><code>{item.rule_tag}</code></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
</CollapsibleCard>

      {/* Seed Demo Data */}
<CollapsibleCard title={t('settings.demoTitle')} defaultOpen={false}>
        <p style={{ color: '#7f8c8d', marginBottom: '1rem' }}>
          {t('settings.demoHint')}
        </p>
        <button
          className="btn btn-primary"
          onClick={handleSeedDemoData}
          disabled={seedingDemo}
        >
          {seedingDemo ? t('settings.demoSeeding') : t('settings.demoSeed')}
        </button>
        {seedResult && (
          <div style={{ marginTop: '1rem', padding: '0.75rem', backgroundColor: '#d4edda', borderRadius: '4px' }}>
            <strong>{t('settings.demoSeeded')}</strong>
            <div style={{ marginTop: '0.5rem', fontSize: '0.85rem' }}>
              {t('settings.demoCategories')}: {seedResult.categories} | {t('settings.demoServices')}: {seedResult.services} | {t('settings.demoGroups')}: {seedResult.groups} |{' '}
              {t('settings.demoCiTypes')}: {seedResult.ci_types} | {t('settings.demoKbArticles')}: {seedResult.kb_articles_created} |{' '}
              {t('settings.demoFormId')}: {seedResult.demo_form_id || '—'}
            </div>
          </div>
        )}
        {seedError && (
          <div style={{ marginTop: '1rem', padding: '0.75rem', backgroundColor: '#f8d7da', borderRadius: '4px' }}>
            <strong>{t('settings.demoError')}</strong> {seedError}
          </div>
        )}
</CollapsibleCard>
    </div>
  )
}
