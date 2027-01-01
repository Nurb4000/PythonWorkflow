import React, { useState, useEffect } from 'react'
import { confirmDialog, alertDialog } from '../components/AppDialogs'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, Link, useNavigate } from 'react-router-dom'
import api, { workflowApi, runApi, authApi, workflowExportApi, marketplaceApi, formsApi, servicesApi, promotionApi } from '../services/api'
import { WorkflowVersions } from './WorkflowVersions'
import { WorkflowRetryPolicyCard } from '../components/WorkflowRetryPolicyCard'
import { useAuth } from '../components/Auth'
import { hasRole } from '../utils/roles'
import { PortalIcon, PORTAL_ICON_NAMES, resolvePortalIcon } from '../components/PortalIcon'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface Workflow {
  id: number
  name: string
  description: string
  version: number
  is_active: boolean
  is_published: boolean
  environment: string
  portal_icon: string
  portal_order: number
  portal_visible: boolean
  show_in_portal: boolean
  config?: Record<string, any>
  entry_form_id: number | null
  service_id: number | null
  steps: any[]
  allowed_groups: Array<{id: number, name: string}>
}

interface Run {
  id: number
  status: string
  triggered_by: string
  started_at: string
  completed_at: string
  error_message: string
}

interface Group {
  id: number
  name: string
  is_active: boolean
}

export const WorkflowDetail: React.FC = () => {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const { user } = useAuth()
  const { t } = useTranslation()
  const canDevelop = hasRole(user, 'admin', 'developer')
  const queryClient = useQueryClient()
  const workflowId = parseInt(id!)
  const [selectedGroupIds, setSelectedGroupIds] = useState<number[]>([])
  const [permsInitialized, setPermsInitialized] = useState(false)
  const [permsError, setPermsError] = useState('')
  const [portalSettings, setPortalSettings] = useState({ icon: '', order: 0, visible: true, showInPortal: true, linkUrl: '' })
  const [editMode, setEditMode] = useState(false)
  const [editName, setEditName] = useState('')
  const [editDescription, setEditDescription] = useState('')
  const [versionIncremented, setVersionIncremented] = useState(false)
  const [showExportMenu, setShowExportMenu] = useState(false)
  const [dryRunResult, setDryRunResult] = useState<any | null>(null)
  const [dryRunError, setDryRunError] = useState('')
  const [showPublishModal, setShowPublishModal] = useState(false)
  const publishDialogRef = useDialogA11y(() => setShowPublishModal(false))
  const [publishForm, setPublishForm] = useState({
    name: '',
    description: '',
    category: 'General',
    tags: '',
    status: 'published',
  })
  const [publishError, setPublishError] = useState('')
  const [publishSuccess, setPublishSuccess] = useState(false)
  const [promoteEnv, setPromoteEnv] = useState('production')
  const [promoteMessage, setPromoteMessage] = useState('')

  const { data: workflow, isLoading } = useQuery({
    queryKey: ['workflow', workflowId],
    queryFn: async () => {
      const response = await workflowApi.get(workflowId)
      return response.data
    },
    enabled: !!id
  })

  const { data: groups } = useQuery({
    queryKey: ['groups'],
    queryFn: async () => {
      const response = await authApi.listGroups()
      return listItems<Group>(response.data)
    },
    enabled: canDevelop
  })

  const { data: forms } = useQuery<Array<{id: number, name: string, description: string}>>({
    queryKey: ['forms-list'],
    queryFn: async () => {
      const response = await formsApi.list()
      const d = response.data as any
      return (d.items || d) as Array<{id: number, name: string, description: string}>
    },
    enabled: canDevelop
  })

  const [entryFormId, setEntryFormId] = useState<number | null>(null)
  const [selectedServiceId, setSelectedServiceId] = useState<number | null>(null)

  const { data: services } = useQuery<Array<{id: number, name: string, key: string, icon: string, is_active: boolean}>>({
    queryKey: ['services-catalog'],
    queryFn: async () => {
      const response = await servicesApi.listServices()
      const d = response.data as any
      return (d.items || d) as Array<{id: number, name: string, key: string, icon: string, is_active: boolean}>
    },
    enabled: canDevelop,
  })

  useEffect(() => {
    if (workflow && !permsInitialized) {
      setSelectedGroupIds((workflow.allowed_groups || []).map((g: {id: number}) => g.id))
      setPermsInitialized(true)
    }
    if (workflow) {
      setPortalSettings({
        icon: workflow.portal_icon || '',
        order: workflow.portal_order || 0,
        visible: workflow.portal_visible !== false,
        showInPortal: workflow.show_in_portal !== false,
        linkUrl: (workflow.config?.portal_link_url || '')
      })
      setEditName(workflow.name || '')
      setEditDescription(workflow.description || '')
      setEntryFormId(workflow.entry_form_id ?? null)
      setSelectedServiceId(workflow.service_id ?? null)
    }
  }, [workflow, permsInitialized])

  const { data: runs } = useQuery({
    queryKey: ['runs', workflowId],
    queryFn: async () => {
      const response = await runApi.list(workflowId)
      return listItems(response.data)
    },
    enabled: !!id
  })

  const triggerRunMutation = useMutation({
    mutationFn: (inputData: any) => 
      workflowApi.triggerRun(workflowId, { input_data: inputData }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['runs', workflowId] })
    }
  })

  const dryRunMutation = useMutation({
    mutationFn: (inputData: any) => workflowApi.dryRun(workflowId, inputData),
    onSuccess: (resp: any) => {
      setDryRunError('')
      setDryRunResult(resp.data)
    },
    onError: (err: any) => {
      setDryRunError(err.response?.data?.detail || t('workflowDetail.dryRunFailed'))
      setDryRunResult(null)
    },
  })

  const handleDryRun = () => {
    const raw = window.prompt(t('workflowDetail.dryRunPrompt'), '{}')
    if (raw === null) return
    let parsed: any = {}
    try {
      parsed = raw.trim() ? JSON.parse(raw) : {}
    } catch {
      setDryRunError(t('workflowDetail.dryRunInvalidJson'))
      return
    }
    dryRunMutation.mutate(parsed)
  }

  const permissionsMutation = useMutation({
    mutationFn: () => workflowApi.setPermissions(workflowId, selectedGroupIds),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })
      setPermsError('')
    },
    onError: (err: any) => {
      setPermsError(err.response?.data?.detail || t('workflowDetail.permissionsFailed'))
    }
  })

  const publishMutation = useMutation({
    mutationFn: (publish: boolean) =>
      workflowApi.update(workflowId, { is_published: publish }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })
      queryClient.invalidateQueries({ queryKey: ['workflows'] })
    }
  })

  const isActiveMutation = useMutation({
    mutationFn: (active: boolean) =>
      workflowApi.update(workflowId, { is_active: active }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })
      queryClient.invalidateQueries({ queryKey: ['workflows'] })
    }
  })

  const portalMutation = useMutation({
    mutationFn: () =>
      workflowApi.update(workflowId, {
        portal_icon: portalSettings.icon,
        portal_order: portalSettings.order,
        portal_visible: portalSettings.visible,
        show_in_portal: portalSettings.showInPortal,
        portal_link_url: portalSettings.linkUrl || undefined,
        entry_form_id: entryFormId,
        service_id: selectedServiceId
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })
      queryClient.invalidateQueries({ queryKey: ['workflows'] })
    }
  })

  const metadataMutation = useMutation({
    mutationFn: () =>
      workflowApi.update(workflowId, {
        name: editName,
        description: editDescription
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })
      queryClient.invalidateQueries({ queryKey: ['workflows'] })
      setEditMode(false)
    }
  })

  const versionMutation = useMutation({
    mutationFn: () =>
      workflowApi.update(workflowId, { manual_version_increment: true }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })
      queryClient.invalidateQueries({ queryKey: ['workflows'] })
      setVersionIncremented(true)
      setTimeout(() => setVersionIncremented(false), 2000)
    }
  })

  const duplicateMutation = useMutation({
    mutationFn: () => workflowExportApi.duplicate(workflowId),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ['workflows'] })
      window.location.href = `/workflows/${data.data.id}`
    },
    onError: (err: any) => {
      void alertDialog(err.response?.data?.detail || t('workflowDetail.duplicateFailed'))
    }
  })

  const promoteMutation = useMutation({
    mutationFn: (targetEnv: string) => promotionApi.promoteWorkflow(workflowId, targetEnv),
    onSuccess: (res) => {
      const d = res.data
      if (d.success) {
        setPromoteMessage(d.message || t('workflowDetail.promoteMessageSuccess', { environment: d.environment || promoteEnv }))
        queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })
        queryClient.invalidateQueries({ queryKey: ['workflows'] })
      } else {
        const issues = d.issues || [d.error || t('workflowDetail.promotionBlockedDefault')]
        setPromoteMessage(t('workflowDetail.promotionBlocked', { issues: issues.join('; ') }))
      }
    },
    onError: (err: any) => {
      setPromoteMessage(t('workflowDetail.promotionFailed', { message: err.response?.data?.detail || err.message }))
    },
  })

  const publishToMarketplaceMutation = useMutation({
    mutationFn: async () => {
      setPublishError('')
      setPublishSuccess(false)
      // First, export the workflow as JSON through the shared client so it
      // gets auth refresh, tenant scoping and consistent error handling.
      let exportRes
      try {
        exportRes = await api.get(`/workflows/${workflowId}/export?fmt=json`, {
          responseType: 'text',
          transformResponse: [(data) => data],
        })
      } catch (err: any) {
        throw new Error(t('workflowDetail.publishExportFailed', {
          status: err.response?.status,
          body: err.response?.data,
        }))
      }
      const content = String(exportRes.data)

      // Then publish to marketplace
      const tagsArray = publishForm.tags.split(',').map((tag: string) => tag.trim()).filter(Boolean)
      return marketplaceApi.createItem({
        item_type: 'workflow',
        name: publishForm.name || workflow?.name,
        description: publishForm.description || workflow?.description || '',
        category: publishForm.category,
        tags: tagsArray,
        content,
        content_format: 'json',
        status: publishForm.status,
      })
    },
    onSuccess: () => {
      setPublishSuccess(true)
      queryClient.invalidateQueries({ queryKey: ['marketplace-items'] })
    },
    onError: (err: any) => {
      setPublishError(err.response?.data?.detail || err.message || t('workflowDetail.publishFailed'))
    },
  })

  const handleOpenPublishModal = () => {
    setPublishForm({
      name: workflow?.name || '',
      description: workflow?.description || '',
      category: 'General',
      tags: '',
      status: 'published',
    })
    setPublishError('')
    setPublishSuccess(false)
    setShowPublishModal(true)
  }

  const handleExport = (format: string) => {
    api.get(`/workflows/${workflowId}/export?fmt=${format}`, { responseType: 'blob' })
      .then(res => {
        const blob = new Blob([res.data])
        const url = window.URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = `workflow-${workflow.name.toLowerCase().replace(/[^a-z0-9]/g, '-')}-${workflowId}.${format}`
        document.body.appendChild(a)
        a.click()
        window.URL.revokeObjectURL(url)
        document.body.removeChild(a)
      })
      .catch(err => void alertDialog(t('workflowDetail.exportAlertFailed', { message: err.message })))
  }

  const toggleStepMutation = useMutation({
    mutationFn: ({ stepId, enabled }: { stepId: number; enabled: boolean }) =>
      workflowApi.updateStep(workflowId, stepId, { is_enabled: enabled }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })
      queryClient.invalidateQueries({ queryKey: ['workflows'] })
    }
  })

  const toggleStepEnabled = (stepId: number, enabled: boolean) => {
    toggleStepMutation.mutate({ stepId, enabled })
  }

  if (isLoading) {
    return <div className="loading">{t('workflowDetail.loading')}</div>
  }

  if (!workflow) {
    return <div className="error">{t('workflowDetail.notFound')}</div>
  }

  const toggleGroup = (groupId: number) => {
    setSelectedGroupIds(prev =>
      prev.includes(groupId) ? prev.filter(gid => gid !== groupId) : [...prev, groupId]
    )
  }

  return (
    <div>
      <div className="card">
        <div className="card-header">
          <div>
            {editMode ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem', width: '100%' }}>
                <input
                  className="form-input"
                  type="text"
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  placeholder={t('workflowDetail.workflowNamePlaceholder')}
                />
                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  <button className="btn btn-success btn-sm" onClick={() => metadataMutation.mutate()}>
                    {t('workflowDetail.saveChanges')}
                  </button>
                  <button className="btn btn-secondary btn-sm" onClick={() => setEditMode(false)}>
                    {t('workflowDetail.cancel')}
                  </button>
                </div>
              </div>
            ) : (
              <>
                <h2>{workflow.name}</h2>
                <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>{workflow.description}</p>
                <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.5rem', flexWrap: 'wrap' }}>
                  <button className="btn btn-sm btn-secondary" onClick={() => setEditMode(true)}>
                    {t('workflowDetail.editMetadata')}
                  </button>
                  {canDevelop && (
                    <button
                      className="btn btn-sm btn-warning"
                      onClick={() => versionMutation.mutate()}
                      disabled={versionMutation.isPending || versionIncremented}
                    >
                      {versionIncremented ? t('workflowDetail.versionIncremented') : t('workflowDetail.incrementVersion', { version: workflow.version })}
                    </button>
                  )}
                </div>
              </>
            )}
          </div>
          <div style={{ display: 'flex', gap: '1rem', flexShrink: 0 }}>
            {canDevelop && !editMode && (
              <>
                <Link to={`/workflows/${workflowId}/design`} className="btn btn-primary">
                  {t('workflowDetail.editWorkflow')}
                </Link>
                <button
                  className={`btn ${workflow.is_published ? 'btn-warning' : 'btn-success'}`}
                  onClick={() => publishMutation.mutate(!workflow.is_published)}
                  disabled={publishMutation.isPending}
                >
                  {publishMutation.isPending ? t('workflowDetail.saving') : (workflow.is_published ? t('workflowDetail.unpublish') : t('workflowDetail.publish'))}
                </button>
                <label style={{ display: 'flex', alignItems: 'center', gap: '0.35rem', cursor: 'pointer', fontSize: '0.85rem', color: '#666' }}>
                  <input
                    type="checkbox"
                    checked={portalSettings.showInPortal}
                    onChange={async (e) => {
                      if (!e.target.checked && !selectedServiceId) {
                        if (!(await confirmDialog(t('workflowDetail.showOnOfferingsConfirm')))) {
                          return
                        }
                      }
                      setPortalSettings(s => ({ ...s, showInPortal: e.target.checked }))
                    }}
                  />
                  {t('workflowDetail.showOnOfferings')}
                </label>
                <button
                  className={`btn ${workflow.is_active ? 'btn-warning' : 'btn-success'}`}
                  onClick={() => isActiveMutation.mutate(!workflow.is_active)}
                  disabled={isActiveMutation.isPending}
                  title={workflow.is_active ? t('workflowDetail.deactivateTitle') : t('workflowDetail.activateTitle')}
                >
                  {isActiveMutation.isPending ? '...' : (workflow.is_active ? t('workflowDetail.deactivate') : t('workflowDetail.activate'))}
                </button>
                <button
                  className="btn btn-secondary"
                  onClick={() => duplicateMutation.mutate()}
                  disabled={duplicateMutation.isPending}
                  title={t('workflowDetail.duplicateTitle')}
                >
                  {duplicateMutation.isPending ? t('workflowDetail.copying') : t('workflowDetail.duplicate')}
                </button>
                <button
                  className="btn btn-info"
                  onClick={handleOpenPublishModal}
                  title={t('workflowDetail.publishMarketplaceTitle')}
                >
                  {t('workflowDetail.publishMarketplaceButton')}
                </button>
                {hasRole(user, 'admin') && (
                  <>
                    <select
                      className="form-input"
                      style={{ width: 'auto', display: 'inline-block' }}
                      value={promoteEnv}
                      onChange={(e) => setPromoteEnv(e.target.value)}
                      aria-label={t('workflowDetail.promotionTargetLabel')}
                      title={t('workflowDetail.promotionTargetTitle')}
                    >
                      <option value="test">test</option>
                      <option value="staging">staging</option>
                      <option value="production">production</option>
                    </select>
                    <button
                      className="btn btn-secondary"
                      onClick={() => { setPromoteMessage(''); promoteMutation.mutate(promoteEnv) }}
                      disabled={promoteMutation.isPending}
                      title={t('workflowDetail.promoteTitle')}
                    >
                      {promoteMutation.isPending ? t('workflowDetail.promoting') : t('workflowDetail.promote')}
                    </button>
                  </>
                )}
                <div style={{ position: 'relative', display: 'inline-block' }}>
                  <button className="btn btn-secondary" onClick={() => setShowExportMenu(!showExportMenu)} title={t('workflowDetail.exportTitle')}>{t('workflowDetail.export')}</button>
                  {showExportMenu && (
                    <div style={{
                      position: 'absolute', top: '100%', right: 0, marginTop: '0.25rem',
                      background: 'var(--surface)', border: '1px solid #ddd', borderRadius: '4px',
                      boxShadow: '0 2px 8px rgba(0,0,0,0.15)', zIndex: 10, minWidth: '120px'
                    }}>
                      <button className="btn btn-sm btn-secondary" style={{ display: 'block', width: '100%', marginBottom: '0.25rem' }} onClick={() => { handleExport('xml'); setShowExportMenu(false); }}>{t('workflowDetail.exportXml')}</button>
                      <button className="btn btn-sm btn-secondary" style={{ display: 'block', width: '100%', marginBottom: '0.25rem' }} onClick={() => { handleExport('json'); setShowExportMenu(false); }}>{t('workflowDetail.exportJson')}</button>
                      <button className="btn btn-sm btn-secondary" style={{ display: 'block', width: '100%' }} onClick={() => { handleExport('yaml'); setShowExportMenu(false); }}>{t('workflowDetail.exportYaml')}</button>
                    </div>
                  )}
                </div>
              </>
            )}
            <button
              className="btn btn-secondary"
              onClick={handleDryRun}
              disabled={dryRunMutation.isPending}
              title={t('workflowDetail.dryRunTitle')}
            >
              {dryRunMutation.isPending ? t('workflowDetail.simulating') : t('workflowDetail.dryRun')}
            </button>
            <button
              className="btn btn-success"
              onClick={() => triggerRunMutation.mutate({})}
              disabled={triggerRunMutation.isPending}
            >
              {triggerRunMutation.isPending ? t('workflowDetail.running') : t('workflowDetail.runNow')}
            </button>
          </div>
        </div>

        {(dryRunResult || dryRunError) && (
          <div className="card" style={{ marginTop: '1rem' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <h3 className="card-title" style={{ margin: 0 }}>
                {t('workflowDetail.dryRunResultTitle')} {dryRunResult ? (dryRunResult.valid ? t('workflowDetail.valid') : t('workflowDetail.problemsFound')) : ''}
              </h3>
              <button className="btn btn-sm btn-secondary" onClick={() => { setDryRunResult(null); setDryRunError('') }}>
                {t('workflowDetail.close')}
              </button>
            </div>
            {dryRunError && <div className="error" style={{ marginTop: '0.5rem' }}>{dryRunError}</div>}
            {dryRunResult && (
              <>
                {(dryRunResult.errors || []).length > 0 && (
                  <div style={{ marginTop: '0.5rem' }}>
                    <strong>{t('workflowDetail.errors')}</strong>
                    <ul>
                      {dryRunResult.errors.map((e: string, i: number) => (
                        <li key={i} style={{ color: '#c0392b' }}>{e}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {(dryRunResult.warnings || []).length > 0 && (
                  <div style={{ marginTop: '0.5rem' }}>
                    <strong>{t('workflowDetail.warnings')}</strong>
                    <ul>
                      {dryRunResult.warnings.map((w: string, i: number) => (
                        <li key={i} style={{ color: '#b9770e' }}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {(dryRunResult.pause_steps || []).length > 0 && (
                  <div style={{ marginTop: '0.5rem', color: '#b9770e' }}>
                    {t('workflowDetail.dryRunPauseNotice', {
                      steps: dryRunResult.pause_steps
                        .map((p: any) => `${p.title} (#${p.step_id})`)
                        .join(', '),
                    })}
                  </div>
                )}
                <table className="table" style={{ marginTop: '0.5rem', fontSize: '0.85rem' }}>
                  <thead>
                    <tr>
                      <th>{t('workflowDetail.step')}</th>
                      <th>{t('workflowDetail.type')}</th>
                      <th>{t('workflowDetail.status')}</th>
                      <th>{t('workflowDetail.route')}</th>
                      <th>{t('workflowDetail.simulatedOutput')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(dryRunResult.steps || []).map((st: any) => (
                      <tr key={st.step_id}>
                        <td>{st.title} (#{st.step_id})</td>
                        <td>{st.step_type}</td>
                        <td>
                          {st.status}
                          {st.pauses_for_human ? ` — ${t('workflowDetail.pausesForHuman')}` : ''}
                        </td>
                        <td>{(st.route_taken || []).join(', ') || '—'}</td>
                        <td><code>{JSON.stringify(st.simulated_output)}</code></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
          </div>
        )}

        {promoteMessage && (
          <div className="card" style={{ marginTop: '1rem' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <h3 className="card-title" style={{ margin: 0 }}>{t('workflowDetail.promotionResult')}</h3>
              <button className="btn btn-sm btn-secondary" onClick={() => setPromoteMessage('')}>{t('workflowDetail.close')}</button>
            </div>
            <div style={{ marginTop: '0.5rem' }}>{promoteMessage}</div>
          </div>
        )}

        {!portalSettings.showInPortal && !selectedServiceId && canDevelop && (
          <div className="error" style={{ marginTop: '1rem' }}>
            {t('workflowDetail.hiddenWarning')}
          </div>
        )}

        {editMode && (
          <div style={{ padding: '0 1rem 1rem' }}>
            <textarea
              className="form-textarea"
              value={editDescription}
              onChange={(e) => setEditDescription(e.target.value)}
              placeholder={t('workflowDetail.workflowDescriptionPlaceholder')}
              rows={3}
              style={{ width: '100%', boxSizing: 'border-box' }}
            />
          </div>
        )}

        <div className="stats-grid">
        <div className="stat-card">
          <div className="stat-value">{workflow.steps?.length || 0}</div>
          <div className="stat-label">{t('workflowDetail.steps')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value">
            <span className={`badge ${workflow.is_active ? 'badge-success' : 'badge-danger'}`}>
              {workflow.is_active ? t('workflowDetail.active') : t('workflowDetail.inactive')}
            </span>
          </div>
          <div className="stat-label">{t('workflowDetail.status')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value">
            <span className={`badge ${workflow.is_published ? 'badge-success' : 'badge-warning'}`}>
              {workflow.is_published ? t('workflowDetail.published') : t('workflowDetail.draft')}
            </span>
          </div>
          <div className="stat-label">{t('workflowDetail.offeringsVisibility')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value">
            {workflow.allowed_groups?.length > 0
              ? workflow.allowed_groups.map((g: {id: number; name: string}) => (
                  <span key={g.id} className="badge badge-info" style={{ marginRight: '0.25rem' }}>{g.name}</span>
                ))
              : <span className="badge badge-warning">{t('workflowDetail.devsAdmins')}</span>}
          </div>
          <div className="stat-label">{t('workflowDetail.visibleTo')}</div>
        </div>
        </div>
      </div>

      {canDevelop && (
        <div className="card">
          <h3 className="card-title">{t('workflowDetail.groupPermissions')}</h3>
          {permsError && <div className="error" style={{ marginBottom: '0.5rem' }}>{permsError}</div>}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.75rem', marginBottom: '1rem' }}>
            {(groups || []).map(g => (
              <label key={g.id} style={{ display: 'flex', alignItems: 'center', gap: '0.35rem', cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={selectedGroupIds.includes(g.id)}
                  onChange={() => toggleGroup(g.id)}
                />
                {g.name}
              </label>
            ))}
            {(!groups || groups.length === 0) && (
              <small style={{ color: '#7f8c8d' }}>{t('workflowDetail.noGroups')}</small>
            )}
          </div>
          <button
            className="btn btn-primary"
            onClick={() => permissionsMutation.mutate()}
            disabled={permissionsMutation.isPending}
          >
            {permissionsMutation.isPending ? t('workflowDetail.saving') : t('workflowDetail.savePermissions')}
          </button>
        </div>
      )}

      {canDevelop && (
        <div className="card">
          <h3 className="card-title">{t('workflowDetail.offeringsSettings')}</h3>
          <p style={{ color: '#7f8c8d', marginBottom: '1rem' }}>
            {t('workflowDetail.offeringsSettingsHint')}
          </p>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '1rem', alignItems: 'center', marginBottom: '1rem' }}>
            <div>
              <label style={{ display: 'block', fontSize: '0.85rem', marginBottom: '0.25rem' }}>{t('workflowDetail.iconLabel')}</label>
              <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                <PortalIcon icon={portalSettings.icon} size={26} />
                <select
                  className="form-select"
                  aria-label={t('workflowDetail.iconLabel')}
                  value={resolvePortalIcon(portalSettings.icon) || '__custom__'}
                  onChange={(e) => setPortalSettings(s => ({ ...s, icon: e.target.value === '' ? '' : e.target.value }))}
                  style={{ width: '180px' }}
                >
                  <option value="">{t('portalIcon.default')}</option>
                  {PORTAL_ICON_NAMES.map(name => (
                    <option key={name} value={name}>{t(`portalIcon.${name}`)}</option>
                  ))}
                  {!resolvePortalIcon(portalSettings.icon) && (
                    <option value="__custom__">{portalSettings.icon}</option>
                  )}
                </select>
              </div>
            </div>
            <div>
              <label style={{ display: 'block', fontSize: '0.85rem', marginBottom: '0.25rem' }}>{t('workflowDetail.orderLabel')}</label>
              <input
                type="number"
                className="form-input"
                value={portalSettings.order}
                onChange={(e) => setPortalSettings(s => ({ ...s, order: parseInt(e.target.value) || 0 }))}
                style={{ width: '100px' }}
              />
            </div>
          </div>
          <div className="form-group">
            <label className="form-label">{t('workflowDetail.externalLinkUrl')}</label>
            <input
              type="url"
              className="form-input"
              value={portalSettings.linkUrl}
              onChange={(e) => setPortalSettings(s => ({ ...s, linkUrl: e.target.value }))}
              placeholder={t('workflowDetail.externalLinkPlaceholder')}
              style={{ maxWidth: '500px' }}
            />
          </div>
          <div className="form-group">
            <label className="form-label">{t('workflowDetail.entryFormLabel')}</label>
            <select
              className="form-select"
              value={entryFormId || ''}
              onChange={(e) => setEntryFormId(e.target.value ? Number(e.target.value) : null)}
              style={{ maxWidth: '400px' }}
            >
              <option value="">{t('workflowDetail.entryFormNone')}</option>
              {(forms || []).map(f => (
                <option key={f.id} value={f.id}>{f.name}{f.description ? ` — ${f.description}` : ''}</option>
              ))}
            </select>
            {entryFormId && (
              <div style={{ display: 'flex', gap: '0.35rem', marginTop: '0.35rem' }}>
                <button
                  className="btn btn-sm btn-secondary"
                  onClick={() => navigate(`/forms?preview=${entryFormId}`)}
                  title={t('workflowDetail.previewFormTitle')}
                  style={{ padding: '2px 8px', fontSize: '0.75rem' }}
                >
                  {t('workflowDetail.preview')}
                </button>
                <button
                  className="btn btn-sm btn-secondary"
                  onClick={() => navigate(`/forms?editing=1&id=${entryFormId}`)}
                  title={t('workflowDetail.editFormTitle')}
                  style={{ padding: '2px 8px', fontSize: '0.75rem' }}
                >
                  {t('workflowDetail.edit')}
                </button>
                <button
                  className="btn btn-sm btn-primary"
                  onClick={() => navigate('/forms?editing=1')}
                  title={t('workflowDetail.newFormTitle')}
                  style={{ padding: '2px 8px', fontSize: '0.75rem' }}
                >
                  {t('workflowDetail.newForm')}
                </button>
              </div>
            )}
            <small style={{ color: '#7f8c8d' }}>{t('workflowDetail.entryFormHint')}</small>
          </div>
          <div className="form-group">
            <label className="form-label">{t('workflowDetail.serviceLabel')}</label>
            <select
              className="form-select"
              value={selectedServiceId || ''}
              onChange={(e) => setSelectedServiceId(e.target.value ? Number(e.target.value) : null)}
              style={{ maxWidth: '400px' }}
            >
              <option value="">{t('workflowDetail.serviceUnassigned')}</option>
              {(services || []).filter(s => s.is_active).map(s => (
                <option key={s.id} value={s.id}>{s.icon || '📋'} {s.name} ({s.key})</option>
              ))}
            </select>
            <small style={{ color: '#7f8c8d' }}>{t('workflowDetail.serviceHint')}</small>
          </div>
          <div style={{ display: 'flex', gap: '0.5rem' }}>
            <button
              className="btn btn-primary"
              onClick={() => portalMutation.mutate()}
              disabled={portalMutation.isPending}
            >
              {portalMutation.isPending ? t('workflowDetail.saving') : t('workflowDetail.saveOfferingsSettings')}
            </button>
          </div>
        </div>
      )}

      <div className="card">
        <h3 className="card-title">{t('workflowDetail.workflowSteps')}</h3>
        {workflow.steps && workflow.steps.length > 0 ? (
          <table className="table">
            <thead>
              <tr>
                <th>#</th>
                <th>{t('workflowDetail.type')}</th>
                <th>{t('workflowDetail.configuration')}</th>
                <th>{t('workflowDetail.condition')}</th>
                <th>{t('workflowDetail.status')}</th>
              </tr>
            </thead>
            <tbody>
              {workflow.steps.map((step: any) => (
                <tr key={step.id}>
                  <td>{step.position}</td>
                  <td>
                    <span className={`step-type step-type-${step.step_type}`}>
                      {step.step_type}
                    </span>
                  </td>
                  <td style={{ fontFamily: 'monospace', fontSize: '0.875rem' }}>
                    {JSON.stringify(step.definition).substring(0, 100)}...
                  </td>
                  <td>{step.condition_expr || '-'}</td>
                  <td>
                    <span className={`badge ${step.is_enabled ? 'badge-success' : 'badge-danger'}`} style={{ marginRight: '0.5rem' }}>
                      {step.is_enabled ? t('workflowDetail.enabled') : t('workflowDetail.disabled')}
                    </span>
                    {canDevelop && (
                      <button
                        className="btn btn-sm btn-secondary"
                        onClick={() => toggleStepEnabled(step.id, !step.is_enabled)}
                        disabled={toggleStepMutation.isPending}
                        title={step.is_enabled ? t('workflowDetail.disableStepTitle') : t('workflowDetail.enableStepTitle')}
                      >
                        {step.is_enabled ? '⏸' : '▶'}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p style={{ color: '#7f8c8d', padding: '1rem' }}>
            {canDevelop
              ? <>{t('workflowDetail.noSteps')} <Link to={`/workflows/${workflowId}/design`}>{t('workflowDetail.designWorkflow')}</Link></>
              : t('workflowDetail.noSteps')}
          </p>
        )}
      </div>

      <div className="card">
        <h3 className="card-title">{t('workflowDetail.recentRuns')}</h3>
        {runs && runs.length > 0 ? (
          <table className="table">
            <thead>
              <tr>
                <th>{t('workflowDetail.id')}</th>
                <th>{t('workflowDetail.status')}</th>
                <th>{t('workflowDetail.triggeredBy')}</th>
                <th>{t('workflowDetail.started')}</th>
                <th>{t('workflowDetail.completed')}</th>
                <th>{t('workflowDetail.actions')}</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((run: Run) => (
                <tr key={run.id}>
                  <td>#{run.id}</td>
                  <td>
                    <span className={`badge badge-${
                      run.status === 'completed' ? 'success' : 
                      run.status === 'failed' ? 'danger' : 
                      run.status === 'running' ? 'info' : 'warning'
                    }`}>
                      {run.status}
                    </span>
                  </td>
                  <td>{run.triggered_by}</td>
                  <td>{run.started_at ? new Date(run.started_at).toLocaleString() : '-'}</td>
                  <td>{run.completed_at ? new Date(run.completed_at).toLocaleString() : '-'}</td>
                  <td>
                    <Link to={`/runs/${run.id}`} className="btn btn-sm btn-primary">
                      {t('workflowDetail.viewDetails')}
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p style={{ color: '#7f8c8d', padding: '1rem' }}>{t('workflowDetail.noRuns')}</p>
        )}
      </div>

      {/* Automatic run retry policy */}
      {canDevelop && (
        <WorkflowRetryPolicyCard
          workflowId={workflowId}
          config={workflow.config || {}}
          onSaved={() => queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })}
        />
      )}

      {/* T1.2: Workflow version history / restore governance section */}
      {canDevelop && (
        <WorkflowVersions workflowId={workflowId} canDevelop={canDevelop} />
      )}

      {/* Publish to Marketplace Modal */}
      {showPublishModal && (
        <div
          style={{
            position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
            backgroundColor: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center', justifyContent: 'center',
            zIndex: 1000
          }}
          onClick={() => setShowPublishModal(false)}
        >
          <div
            ref={publishDialogRef}
            className="card"
            style={{ maxWidth: '550px', width: '90%', maxHeight: '85vh', overflow: 'auto' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
              <h3 className="card-title" style={{ margin: 0 }}>{t('workflowDetail.publishMarketplaceButton').replace('⊕ ', '')}</h3>
              <button onClick={() => setShowPublishModal(false)} style={{ background: 'none', border: 'none', fontSize: '1.5rem', cursor: 'pointer', color: '#999' }}>&times;</button>
            </div>

            {publishSuccess && (
              <div style={{ padding: '0.75rem', background: '#f0fff4', borderRadius: '6px', marginBottom: '1rem', color: '#27ae60' }}>
                {t('workflowDetail.publishSuccess')}
              </div>
            )}

            {publishError && (
              <div style={{ padding: '0.75rem', background: '#fdf2f2', borderRadius: '6px', marginBottom: '1rem', color: '#e74c3c' }}>
                {publishError}
              </div>
            )}

            {!publishSuccess && (
              <>
                <p style={{ color: '#666', fontSize: '0.9rem', marginBottom: '1rem' }}>
                  {t('workflowDetail.publishIntro')}
                </p>

                <div className="form-group">
                  <label className="form-label">{t('workflowDetail.name')}</label>
                  <input
                    className="form-input"
                    type="text"
                    value={publishForm.name}
                    onChange={(e) => setPublishForm({ ...publishForm, name: e.target.value })}
                    placeholder={t('workflowDetail.publishNamePlaceholder')}
                  />
                </div>

                <div className="form-group">
                  <label className="form-label">{t('workflowDetail.description')}</label>
                  <textarea
                    className="form-textarea"
                    rows={3}
                    value={publishForm.description}
                    onChange={(e) => setPublishForm({ ...publishForm, description: e.target.value })}
                    placeholder={t('workflowDetail.publishDescriptionPlaceholder')}
                  />
                </div>

                <div className="form-group">
                  <label className="form-label">{t('workflowDetail.category')}</label>
                  <select
                    className="form-select"
                    value={publishForm.category}
                    onChange={(e) => setPublishForm({ ...publishForm, category: e.target.value })}
                  >
                    <option value="Data / ETL">{t('workflowDetail.catDataEtl')}</option>
                    <option value="Notifications">{t('workflowDetail.catNotifications')}</option>
                    <option value="Approvals & Tasks">{t('workflowDetail.catApprovals')}</option>
                    <option value="Reporting">{t('workflowDetail.catReporting')}</option>
                    <option value="Integrations">{t('workflowDetail.catIntegrations')}</option>
                    <option value="Schedules & Maintenance">{t('workflowDetail.catSchedules')}</option>
                    <option value="Onboarding">{t('workflowDetail.catOnboarding')}</option>
                    <option value="General">{t('workflowDetail.catGeneral')}</option>
                  </select>
                </div>

                <div className="form-group">
                  <label className="form-label">{t('workflowDetail.tagsLabel')}</label>
                  <input
                    className="form-input"
                    type="text"
                    value={publishForm.tags}
                    onChange={(e) => setPublishForm({ ...publishForm, tags: e.target.value })}
                    placeholder={t('workflowDetail.tagsPlaceholder')}
                  />
                </div>

                <div className="form-group">
                  <label className="form-label">{t('workflowDetail.status')}</label>
                  <select
                    className="form-select"
                    value={publishForm.status}
                    onChange={(e) => setPublishForm({ ...publishForm, status: e.target.value })}
                  >
                    <option value="published">{t('workflowDetail.statusPublished')}</option>
                    <option value="draft">{t('workflowDetail.statusDraft')}</option>
                  </select>
                </div>

                <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1.5rem' }}>
                  <button
                    className="btn btn-success"
                    onClick={() => publishToMarketplaceMutation.mutate()}
                    disabled={publishToMarketplaceMutation.isPending}
                  >
                    {publishToMarketplaceMutation.isPending ? t('workflowDetail.publishing') : t('workflowDetail.publishMarketplaceButton').replace('⊕ ', '')}
                  </button>
                  <button
                    className="btn btn-secondary"
                    onClick={() => setShowPublishModal(false)}
                    disabled={publishToMarketplaceMutation.isPending}
                  >
                    {t('workflowDetail.cancel')}
                  </button>
                </div>
              </>
            )}

            {publishSuccess && (
              <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
                <Link to="/marketplace" className="btn btn-primary">{t('workflowDetail.viewMarketplace')}</Link>
                <button className="btn btn-secondary" onClick={() => setShowPublishModal(false)}>{t('workflowDetail.close')}</button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
