import React, { useState } from 'react'
import { aiApi } from '../../services/api'
import { CollapsibleCard } from './CollapsibleCard'

export const SettingsSAMLSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    handleSamlSave,
    handleTestSaml,
    saml,
    samlTest,
    setSaml,
    t,
  } = ctx
  return (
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
  )
}

export const SettingsOIDCSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    handleOidcUpdate,
    handleTestOidc,
    oidc,
    oidcTest,
    setOidc,
    t,
  } = ctx
  return (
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
  )
}

export const SettingsLDAPSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    handleLDAPUpdate,
    handleSyncLDAP,
    handleTestLDAP,
    ldapSyncResult,
    ldapSyncSuccess,
    ldapSyncing,
    ldapTestResult,
    ldapTestSuccess,
    setSettings,
    settings,
    t,
  } = ctx
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  const [aiError, setAiError] = useState('')
  const [aiNotice, setAiNotice] = useState('')

  const handleAiFilter = async () => {
    if (!aiPrompt.trim()) return
    setAiLoading(true)
    setAiError('')
    setAiNotice('')
    try {
      const res = await aiApi.assistLdap({ action: 'generate', description: aiPrompt.trim() })
      const result = (res.data?.result || {}) as Record<string, any>
      const filter = result.filter || result.result?.filter
      if (typeof filter === 'string' && filter) {
        setSettings({ ...settings, ldap_user_filter: filter })
        setAiNotice(t('settings.ldapAiApplied'))
      } else {
        setAiError(t('settings.ldapAiFailed'))
      }
    } catch (error: any) {
      setAiError(error.response?.data?.detail || error.message || t('settings.ldapAiFailed'))
    } finally {
      setAiLoading(false)
    }
  }

  return (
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

            <div style={{ marginBottom: '1rem', padding: '0.75rem', background: '#fef9e7', borderRadius: '6px', border: '1px solid #f9e79f' }}>
              <label className="form-label">{t('settings.ldapAiAssistLabel')}</label>
              <div style={{ display: 'flex', gap: '0.5rem' }}>
                <input
                  type="text"
                  className="form-input"
                  data-testid="ldap-ai-prompt"
                  value={aiPrompt}
                  onChange={(e) => setAiPrompt(e.target.value)}
                  placeholder={t('settings.ldapAiAssistPlaceholder')}
                  style={{ flex: 1 }}
                />
                <button
                  type="button"
                  className="btn btn-warning"
                  data-testid="ldap-ai-assist"
                  onClick={handleAiFilter}
                  disabled={aiLoading || !aiPrompt.trim()}
                >
                  {aiLoading ? t('settings.ldapAiGenerating') : t('settings.ldapAiAssistButton')}
                </button>
              </div>
              {aiError && <div role="alert" style={{ color: '#c0392b', marginTop: '0.5rem' }}>{aiError}</div>}
              {aiNotice && <div role="status" style={{ color: '#1e8449', marginTop: '0.5rem' }}>{aiNotice}</div>}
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
  )
}

export const SettingsLLMSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    handleLLMUpdate,
    setSettings,
    settings,
    t,
  } = ctx
  return (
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
  )
}
