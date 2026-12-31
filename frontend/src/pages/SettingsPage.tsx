import React, { useState, useEffect } from 'react'
import api from '../services/api'
import { useBranding } from '../components/Branding'
import { ThemeToggle } from '../components/ThemeToggle'
import { LanguageSelector } from '../components/LanguageSelector'
import { useTranslation } from '../i18n'
import { SettingsAppearanceSection, SettingsEmailSection, SettingsBrandingSection, SettingsOfferingsBannerSection, SettingsMarketplaceCategoriesSection, SettingsPriorityMatrixSection, SettingsIMAPSection, SettingsDemoSection } from './settings/GeneralSettingsSections'
import { SettingsLLMSection, SettingsLDAPSection, SettingsOIDCSection, SettingsSAMLSection } from './settings/AuthSettingsSections'
import { SettingsSecretsSection } from './settings/SettingsSecretsSection'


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
      const res = await api.post(`/admin/seed-demo-data`, {})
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
  const [imapSimulateForm, setImapSimulateForm] = useState({
    email_from: 'customer@example.com',
    subject: 'Test email {Rule1}',
    body: 'Hello from the simulated email test.',
  })
  const [imapSimulating, setImapSimulating] = useState(false)
  const [imapSimulateResult, setImapSimulateResult] = useState<any>(null)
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
      const response = await api.get(`/settings`)
      setSettings(response.data)
    } catch (error) {
      console.error('Failed to load settings:', error)
    } finally {
      setLoading(false)
    }
  }

  const loadImapSettings = async () => {
    try {
      const response = await api.get(`/settings/imap`)
      setImapSettings(response.data)
    } catch (error) {
      console.error('Failed to load IMAP settings:', error)
    }
  }

  const loadBannerSettings = async () => {
    try {
      const response = await api.get(`/settings/banner`)
      setBannerForm(response.data)
    } catch (error) {
      console.error('Failed to load banner settings:', error)
    }
  }

  const handleBannerSave = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await api.put(
        `/settings/banner`,
        null,
        {
          params: {
            banner_enabled: bannerForm.banner_enabled,
            banner_title: bannerForm.banner_title,
            banner_message: bannerForm.banner_message,
            banner_color: bannerForm.banner_color,
          },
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
      const response = await api.get(`/marketplace/categories`)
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
      await api.put(`/marketplace/categories`, { categories: updated })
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
      await api.put(`/marketplace/categories`, { categories: updated })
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
      const response = await api.get(`/settings/priority-matrix`)
      setPriorityMatrix(response.data)
    } catch (error) {
      console.error('Failed to load priority matrix:', error)
    }
  }

  const handlePrioritySave = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await api.put(`/settings/priority-matrix`, priorityMatrix)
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
      
      // Always persist the selected provider + M8 fallback chain. Never send the
      // masked key placeholder back to the server (it would replace the real key).
      await api.put(
        `/settings/ai`,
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
        }
      )
      if (settings.ai_provider === 'llama_cpp') {
        // Save llama.cpp connection details as well
        await api.put(
          `/settings/llm`,
          null,
          {
            params: {
              llama_cpp_url: settings.llama_cpp_url,
              llama_cpp_model: settings.llama_cpp_model
            },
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
      const res = await api.get(`/admin/oidc/config`)
      setOidc({ ...res.data, oidc_client_secret: '' })
    } catch (error) {
      console.error('Failed to load OIDC settings:', error)
    }
  }

  const handleOidcUpdate = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const res = await api.put(`/admin/oidc/config`, oidc)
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
      const res = await api.post(
        `/admin/oidc/test`,
        { issuer_url: oidc.oidc_issuer_url }
      )
      setOidcTest({ ok: true, message: t('sso.testOk', { issuer: res.data.issuer || '' }) })
    } catch (error: any) {
      setOidcTest({ ok: false, message: error.response?.data?.detail || t('sso.testFailed') })
    }
  }

  const loadSamlConfig = async () => {
    try {
      const res = await api.get(`/admin/saml/config`)
      setSaml({ ...res.data, saml_idp_x509_cert: '' })
    } catch (error) {
      console.error('Failed to load SAML settings:', error)
    }
  }

  const handleSamlSave = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      const res = await api.put(`/admin/saml/config`, saml)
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
      const res = await api.post(`/admin/saml/test`, null)
      setSamlTest({ ok: true, message: t('sso.samlTestOk', { sp: res.data.sp_entity_id || '' }) })
    } catch (error: any) {
      setSamlTest({ ok: false, message: error.response?.data?.detail || t('sso.samlTestFailed') })
    }
  }

  const handleLDAPUpdate = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await api.put(
        `/admin/ldap/config`,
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
      const res = await api.post(
        `/admin/ldap/test-connection`,
        null,
        {
          params: {
            ldap_server_url: settings.ldap_server_url,
            ldap_base_dn: settings.ldap_base_dn,
            ldap_bind_dn: settings.ldap_bind_dn,
            ldap_bind_password: settings.ldap_bind_password
          },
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
      const res = await api.post(
        `/admin/ldap/sync`,
        null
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
      await api.put(
        `/settings/email`,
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
      const response = await api.post(
        `/settings/test-email`,
        null,
        { params: { to_email: testEmailTo } }
      )
      setTestEmail({ loading: false, result: response.data, error: '' })
    } catch (error: any) {
      setTestEmail({ loading: false, result: null, error: error.response?.data?.detail || t('settings.emailTestFailed') })
    }
  }

  const handleBrandingSave = async (e: React.FormEvent) => {
    e.preventDefault()
    try {
      await api.put(
        `/settings/branding`,
        null,
        {
          params: { system_name: brandingForm.system_name },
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
      const fd = new FormData()
      fd.append('file', file)
      const res = await api.post(`/settings/branding/logo`, fd)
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
      await api.delete(`/settings/branding/logo`)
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
      await api.put(
        `/settings/imap`,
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
      const response = await api.post(
        `/settings/imap/test`,
        null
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
      await api.post(
        `/settings/imap/poll-now`,
        null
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

  const handleImapSimulate = async () => {
    setImapSimulating(true)
    setImapSimulateResult(null)
    try {
      const response = await api.post(`/settings/imap/simulate`, imapSimulateForm)
      setImapSimulateResult(response.data)
    } catch (error: any) {
      setImapSimulateResult({ success: false, error: error.response?.data?.detail || t('settings.imapSimulateFailed') })
    } finally {
      setImapSimulating(false)
    }
  }

  if (loading || !brandingReady) {
    return <div className="loading">{t('settings.loading')}</div>
  }

  const settingsCtx = {
    LanguageSelector,
    ThemeToggle,
    addPriorityLevel,
    bannerForm,
    brandingForm,
    emailPassword,
    handleAddCategory,
    handleBannerSave,
    handleBrandingSave,
    handleEmailUpdate,
    handleImapPollNow,
    handleImapSimulate,
    handleImapTest,
    handleImapUpdate,
    handleLDAPUpdate,
    handleLLMUpdate,
    handleLogoRemove,
    handleLogoUpload,
    handleOidcUpdate,
    handlePrioritySave,
    handleRemoveCategory,
    handleSamlSave,
    handleSeedDemoData,
    handleSyncLDAP,
    handleTestEmail,
    handleTestLDAP,
    handleTestOidc,
    handleTestSaml,
    imapPassword,
    imapPolling,
    imapSettings,
    imapSimulateForm,
    imapSimulateResult,
    imapSimulating,
    imapTestResult,
    imapTesting,
    ldapSyncResult,
    ldapSyncSuccess,
    ldapSyncing,
    ldapTestResult,
    ldapTestSuccess,
    logoPreview,
    marketplaceCategories,
    newCategory,
    oidc,
    oidcTest,
    priorityMatrix,
    removePriorityLevel,
    saml,
    samlTest,
    seedError,
    seedResult,
    seedingDemo,
    setBannerForm,
    setBrandingForm,
    setEmailPassword,
    setImapPassword,
    setImapSettings,
    setImapSimulateForm,
    setNewCategory,
    setOidc,
    setPriorityMatrix,
    setSaml,
    setSettings,
    setTestEmailTo,
    settings,
    t,
    testEmail,
    testEmailTo,
    updatePriorityLevel,
  }

  return (
    <div>
      <div className="card-header">
        <h2>{t('settings.title')}</h2>
      </div>

      {message && <div className={messageType === 'error' ? 'error' : 'success'} style={{ marginBottom: '1rem' }}>{message}</div>}

      <SettingsAppearanceSection ctx={settingsCtx} />

      <SettingsLLMSection ctx={settingsCtx} />

      <SettingsLDAPSection ctx={settingsCtx} />

      <SettingsOIDCSection ctx={settingsCtx} />

      <SettingsSAMLSection ctx={settingsCtx} />

<SettingsEmailSection ctx={settingsCtx} />

<SettingsBrandingSection ctx={settingsCtx} />

<SettingsOfferingsBannerSection ctx={settingsCtx} />

<SettingsMarketplaceCategoriesSection ctx={settingsCtx} />

      {/* Priority Matrix Configuration (Phase 3) */}
<SettingsPriorityMatrixSection ctx={settingsCtx} />

<SettingsIMAPSection ctx={settingsCtx} />

      <SettingsSecretsSection />

      {/* Seed Demo Data */}
<SettingsDemoSection ctx={settingsCtx} />
    </div>
  )
}
