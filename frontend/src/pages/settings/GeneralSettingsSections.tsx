import React from 'react'
import { CollapsibleCard } from './CollapsibleCard'

export const SettingsDemoSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    handleSeedDemoData,
    seedError,
    seedResult,
    seedingDemo,
    t,
  } = ctx
  return (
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
  )
}

export const SettingsIMAPSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    handleImapPollNow,
    handleImapSimulate,
    handleImapTest,
    handleImapUpdate,
    imapPassword,
    imapPolling,
    imapSettings,
    imapSimulateForm,
    imapSimulateResult,
    imapSimulating,
    imapTestResult,
    imapTesting,
    setImapPassword,
    setImapSettings,
    setImapSimulateForm,
    t,
  } = ctx
  return (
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

        <div style={{ marginTop: '1.25rem', paddingTop: '1rem', borderTop: '1px solid #ddd' }}>
          <h4 style={{ margin: '0 0 0.5rem' }}>{t('settings.imapSimulateTitle')}</h4>
          <p style={{ color: '#7f8c8d', marginBottom: '0.75rem', fontSize: '0.9rem' }}>
            {t('settings.imapSimulateHint', { tag: '{Rule####}' })}
          </p>
          <div className="form-group">
            <label className="form-label" htmlFor="imap-simulate-from">{t('settings.imapSimulateFrom')}</label>
            <input
              id="imap-simulate-from"
              type="text"
              className="form-input"
              value={imapSimulateForm.email_from}
              onChange={(e) => setImapSimulateForm({ ...imapSimulateForm, email_from: e.target.value })}
            />
          </div>
          <div className="form-group">
            <label className="form-label" htmlFor="imap-simulate-subject">{t('settings.imapSimulateSubject')}</label>
            <input
              id="imap-simulate-subject"
              type="text"
              className="form-input"
              value={imapSimulateForm.subject}
              onChange={(e) => setImapSimulateForm({ ...imapSimulateForm, subject: e.target.value })}
              placeholder={t('settings.imapSimulateSubjectPlaceholder')}
            />
          </div>
          <div className="form-group">
            <label className="form-label" htmlFor="imap-simulate-body">{t('settings.imapSimulateBody')}</label>
            <textarea
              id="imap-simulate-body"
              className="form-input"
              rows={3}
              value={imapSimulateForm.body}
              onChange={(e) => setImapSimulateForm({ ...imapSimulateForm, body: e.target.value })}
            />
          </div>
          <button
            type="button"
            className="btn btn-primary"
            onClick={handleImapSimulate}
            disabled={imapSimulating}
          >
            {imapSimulating ? t('settings.imapSimulating') : t('settings.imapSimulateButton')}
          </button>
          {imapSimulateResult && (
            <div style={{ marginTop: '0.75rem', padding: '0.75rem', backgroundColor: imapSimulateResult.success ? '#d4edda' : '#f8d7da', borderRadius: '4px' }}>
              {imapSimulateResult.success ? (
                <>
                  <strong>
                    {t('settings.imapSimulateSuccess', { workflow: imapSimulateResult.workflow_id, run: imapSimulateResult.run_id })}
                  </strong>
                  <div style={{ marginTop: '0.5rem', fontSize: '0.85rem' }}>
                    {t('settings.imapSimulateRuleTag')}: <code>{imapSimulateResult.rule_tag || t('settings.imapSimulateNoTag')}</code> |{' '}
                    {t('settings.imapSimulateMatchedBy')}: <code>{imapSimulateResult.matched_by}</code>
                  </div>
                </>
              ) : (
                <strong>{imapSimulateResult.error}</strong>
              )}
            </div>
          )}
        </div>
</CollapsibleCard>
  )
}

export const SettingsPriorityMatrixSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    addPriorityLevel,
    handlePrioritySave,
    priorityMatrix,
    removePriorityLevel,
    setPriorityMatrix,
    t,
    updatePriorityLevel,
  } = ctx
  return (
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
  )
}

export const SettingsMarketplaceCategoriesSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    handleAddCategory,
    handleRemoveCategory,
    marketplaceCategories,
    newCategory,
    setNewCategory,
    t,
  } = ctx
  return (
<CollapsibleCard title={t('settings.marketplaceCategoriesTitle')} defaultOpen={false}>
        <p style={{ color: '#7f8c8d', marginBottom: '1rem', fontSize: '0.9rem' }}>
          {t('settings.marketplaceCategoriesHint')}
        </p>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem', marginBottom: '1rem' }}>
          {marketplaceCategories.map((cat: any) => (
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
  )
}

export const SettingsOfferingsBannerSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    bannerForm,
    handleBannerSave,
    setBannerForm,
    t,
  } = ctx
  return (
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
  )
}

export const SettingsBrandingSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    brandingForm,
    handleBrandingSave,
    handleLogoRemove,
    handleLogoUpload,
    logoPreview,
    setBrandingForm,
    t,
  } = ctx
  return (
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
  )
}

export const SettingsEmailSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    emailPassword,
    handleEmailUpdate,
    handleTestEmail,
    setEmailPassword,
    setSettings,
    setTestEmailTo,
    settings,
    t,
    testEmail,
    testEmailTo,
  } = ctx
  return (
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
  )
}

export const SettingsAppearanceSection: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    LanguageSelector,
    ThemeToggle,
    t,
  } = ctx
  return (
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
  )
}
