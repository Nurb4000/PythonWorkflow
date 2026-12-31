import React, { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { confirmDialog } from '../components/AppDialogs'
import { authApi, escalationRuleApi, workflowApi } from '../services/api'
import { useTranslation } from '../i18n'

interface RuleRow {
  id: number
  workflow_id: number | null
  name: string
  description: string
  enabled: boolean
  trigger_type: string
  offset_minutes: number
  fallback_hours: number | null
  action: string
  target_user_id: number | null
  target_group_id: number | null
  message: string
}

interface Option {
  id: number
  name?: string
  username?: string
  full_name?: string
}

const EMPTY_FORM = {
  name: '',
  description: '',
  workflow_id: '',
  trigger_type: 'before_due',
  offset_minutes: '0',
  fallback_hours: '',
  action: 'remind',
  target_user_id: '',
  target_group_id: '',
  message: '',
  enabled: true,
}

type RuleForm = typeof EMPTY_FORM

const errorText = (err: any, fallback: string) =>
  err?.response?.data?.detail || fallback

export const EscalationRulesPage: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [form, setForm] = useState<RuleForm>(EMPTY_FORM)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [notice, setNotice] = useState('')
  const [isError, setIsError] = useState(false)

  const showMessage = (text: string, error = false) => {
    setIsError(error)
    setNotice(text)
  }

  const { data: rules = [], isLoading } = useQuery({
    queryKey: ['escalation-rules'],
    queryFn: async () => (await escalationRuleApi.list()).data.items || [],
  })
  const { data: users = [] } = useQuery({
    queryKey: ['escalation-rules-users'],
    queryFn: async () => {
      const data = (await authApi.listUsers()).data
      return data.items || data.users || []
    },
  })
  const { data: groups = [] } = useQuery({
    queryKey: ['escalation-rules-groups'],
    queryFn: async () => {
      const data = (await authApi.listGroups()).data
      return data.items || data.groups || []
    },
  })
  const { data: workflows = [] } = useQuery({
    queryKey: ['escalation-rules-workflows'],
    queryFn: async () => {
      const data = (await workflowApi.list()).data
      return data.items || data.workflows || (Array.isArray(data) ? data : [])
    },
  })

  const workflowName = (id: number | null) =>
    id ? (workflows.find((w: Option) => w.id === id)?.name || `#${id}`) : t('escalationRules.allWorkflows')
  const userName = (id: number | null) =>
    id
      ? (users.find((u: Option) => u.id === id)?.full_name || users.find((u: Option) => u.id === id)?.username || `#${id}`)
      : ''
  const groupName = (id: number | null) =>
    id ? (groups.find((g: Option) => g.id === id)?.name || `#${id}`) : ''

  const triggerLabel = (rule: RuleRow) => {
    const base = rule.trigger_type === 'before_due'
      ? t('escalationRules.beforeDue')
      : rule.trigger_type === 'after_due'
        ? t('escalationRules.afterDue')
        : t('escalationRules.onDue')
    return rule.offset_minutes ? `${base} (±${rule.offset_minutes} ${t('escalationRules.offsetSuffix')})` : base
  }
  const actionLabel = (action: string) => {
    if (action === 'reassign') return t('escalationRules.actReassign')
    if (action === 'escalate_manager') return t('escalationRules.actEscalate')
    if (action === 'auto_approve') return t('escalationRules.actApprove')
    if (action === 'auto_deny') return t('escalationRules.actDeny')
    return t('escalationRules.actRemind')
  }

  const resetForm = () => {
    setEditingId(null)
    setForm(EMPTY_FORM)
  }

  const editRule = (rule: RuleRow) => {
    setEditingId(rule.id)
    setNotice('')
    setForm({
      name: rule.name || '',
      description: rule.description || '',
      workflow_id: rule.workflow_id ? String(rule.workflow_id) : '',
      trigger_type: rule.trigger_type || 'before_due',
      offset_minutes: String(rule.offset_minutes ?? 0),
      fallback_hours: rule.fallback_hours ? String(rule.fallback_hours) : '',
      action: rule.action || 'remind',
      target_user_id: rule.target_user_id ? String(rule.target_user_id) : '',
      target_group_id: rule.target_group_id ? String(rule.target_group_id) : '',
      message: rule.message || '',
      enabled: rule.enabled !== false,
    })
  }

  const saveRule = async () => {
    setNotice('')
    if (!form.name.trim()) {
      showMessage(t('escalationRules.name') + '?', true)
      return
    }
    const payload = {
      name: form.name.trim(),
      description: form.description,
      workflow_id: form.workflow_id ? Number(form.workflow_id) : null,
      trigger_type: form.trigger_type,
      offset_minutes: Number(form.offset_minutes || 0),
      fallback_hours: form.fallback_hours ? Number(form.fallback_hours) : null,
      action: form.action,
      target_user_id: form.target_user_id ? Number(form.target_user_id) : null,
      target_group_id: form.target_group_id ? Number(form.target_group_id) : null,
      message: form.message,
      enabled: form.enabled,
    }
    try {
      if (editingId !== null) {
        await escalationRuleApi.update(editingId, payload)
      } else {
        await escalationRuleApi.create(payload)
      }
      showMessage(t('escalationRules.created'))
      resetForm()
      await queryClient.invalidateQueries({ queryKey: ['escalation-rules'] })
    } catch (err: any) {
      showMessage(errorText(err, t('escalationRules.saveFailed')), true)
    }
  }

  const deleteRule = async (rule: RuleRow) => {
    const ok = await confirmDialog(t('escalationRules.deleteConfirm', { name: rule.name }))
    if (!ok) return
    try {
      await escalationRuleApi.delete(rule.id)
      if (editingId === rule.id) resetForm()
      showMessage(t('escalationRules.deleted'))
      await queryClient.invalidateQueries({ queryKey: ['escalation-rules'] })
    } catch (err: any) {
      showMessage(errorText(err, t('escalationRules.saveFailed')), true)
    }
  }

  const needsUserTarget = form.action === 'reassign' || form.action === 'escalate_manager'
  const needsGroupTarget = form.action === 'reassign'

  return (
    <div>
      <div className="card-header">
        <div>
          <h2>{t('escalationRules.title')}</h2>
          <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>{t('escalationRules.intro')}</p>
        </div>
      </div>

      {notice && <div className={isError ? 'error' : 'success'} style={{ marginBottom: '0.75rem' }}>{notice}</div>}

      <div className="card" style={{ marginBottom: '1rem' }}>
        <h3 className="card-title">{editingId !== null ? t('escalationRules.editTitle') : t('escalationRules.formTitle')}</h3>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.75rem' }}>
          <div className="form-group">
            <label className="form-label">{t('escalationRules.name')}</label>
            <input aria-label={t('escalationRules.name')} className="form-input" type="text"
              value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          </div>
          <div className="form-group">
            <label className="form-label">{t('escalationRules.workflow')}</label>
            <select aria-label={t('escalationRules.workflow')} className="form-select"
              value={form.workflow_id} onChange={(e) => setForm({ ...form, workflow_id: e.target.value })}>
              <option value="">{t('escalationRules.allWorkflows')}</option>
              {workflows.map((w: Option) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </select>
          </div>
          <div className="form-group">
            <label className="form-label">{t('escalationRules.trigger')}</label>
            <select aria-label={t('escalationRules.trigger')} className="form-select"
              value={form.trigger_type} onChange={(e) => setForm({ ...form, trigger_type: e.target.value })}>
              <option value="before_due">{t('escalationRules.beforeDue')}</option>
              <option value="on_due">{t('escalationRules.onDue')}</option>
              <option value="after_due">{t('escalationRules.afterDue')}</option>
            </select>
          </div>
          <div className="form-group">
            <label className="form-label">{t('escalationRules.offsetMinutes')}</label>
            <input aria-label={t('escalationRules.offsetMinutes')} className="form-input" type="number" min={0}
              value={form.offset_minutes} onChange={(e) => setForm({ ...form, offset_minutes: e.target.value })} />
          </div>
          <div className="form-group">
            <label className="form-label">{t('escalationRules.action')}</label>
            <select aria-label={t('escalationRules.action')} className="form-select"
              value={form.action} onChange={(e) => setForm({ ...form, action: e.target.value })}>
              <option value="remind">{t('escalationRules.actRemind')}</option>
              <option value="reassign">{t('escalationRules.actReassign')}</option>
              <option value="escalate_manager">{t('escalationRules.actEscalate')}</option>
              <option value="auto_approve">{t('escalationRules.actApprove')}</option>
              <option value="auto_deny">{t('escalationRules.actDeny')}</option>
            </select>
          </div>
          <div className="form-group">
            <label className="form-label">{t('escalationRules.fallbackHours')}</label>
            <input aria-label={t('escalationRules.fallbackHours')} className="form-input" type="number" min={1}
              value={form.fallback_hours} onChange={(e) => setForm({ ...form, fallback_hours: e.target.value })} />
            <small style={{ color: '#7f8c8d' }}>{t('escalationRules.fallbackHint')}</small>
          </div>
          {needsUserTarget && (
            <div className="form-group">
              <label className="form-label">{t('escalationRules.targetUser')}</label>
              <select aria-label={t('escalationRules.targetUser')} className="form-select"
                value={form.target_user_id} onChange={(e) => setForm({ ...form, target_user_id: e.target.value })}>
                <option value="">{t('escalationRules.noTarget')}</option>
                {users.map((u: Option) => (
                  <option key={u.id} value={u.id}>{u.full_name || u.username || `#${u.id}`}</option>
                ))}
              </select>
            </div>
          )}
          {needsGroupTarget && (
            <div className="form-group">
              <label className="form-label">{t('escalationRules.targetGroup')}</label>
              <select aria-label={t('escalationRules.targetGroup')} className="form-select"
                value={form.target_group_id} onChange={(e) => setForm({ ...form, target_group_id: e.target.value })}>
                <option value="">{t('escalationRules.noTarget')}</option>
                {groups.map((g: Option) => <option key={g.id} value={g.id}>{g.name}</option>)}
              </select>
            </div>
          )}
        </div>
        <div className="form-group">
          <label className="form-label">{t('escalationRules.message')}</label>
          <textarea aria-label={t('escalationRules.message')} className="form-textarea" rows={2}
            value={form.message} onChange={(e) => setForm({ ...form, message: e.target.value })} />
        </div>
        <div className="form-group">
          <label className="form-label">{t('escalationRules.description')}</label>
          <input aria-label={t('escalationRules.description')} className="form-input" type="text"
            value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        </div>
        <label style={{ display: 'block', marginBottom: '0.75rem' }}>
          <input type="checkbox" checked={form.enabled}
            onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> {t('escalationRules.enabled')}
        </label>
        <div style={{ display: 'flex', gap: '0.5rem' }}>
          <button className="btn btn-success" onClick={saveRule}>{t('escalationRules.save')}</button>
          {editingId !== null && (
            <button className="btn btn-secondary" onClick={resetForm}>{t('escalationRules.cancel')}</button>
          )}
        </div>
      </div>

      <div className="card">
        {isLoading && <p>{t('common.loading')}</p>}
        {!isLoading && rules.length === 0 && <p style={{ color: '#666' }}>{t('escalationRules.noRules')}</p>}
        {rules.length > 0 && (
          <div style={{ overflowX: 'auto' }}>
          <table className="table">
            <thead>
              <tr>
                <th>{t('escalationRules.colName')}</th>
                <th>{t('escalationRules.colScope')}</th>
                <th>{t('escalationRules.colTrigger')}</th>
                <th>{t('escalationRules.colAction')}</th>
                <th>{t('escalationRules.colStatus')}</th>
                <th>{t('escalationRules.colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {rules.map((rule: RuleRow) => (
                <tr key={rule.id}>
                  <td>
                    <strong>{rule.name}</strong>
                    {rule.description && <div style={{ color: '#666', fontSize: '0.85rem' }}>{rule.description}</div>}
                  </td>
                  <td>{workflowName(rule.workflow_id)}</td>
                  <td>
                    {triggerLabel(rule)}
                    {rule.fallback_hours ? ` · ${rule.fallback_hours}h` : ''}
                  </td>
                  <td>
                    {actionLabel(rule.action)}
                    {(rule.target_user_id || rule.target_group_id) && (
                      <div style={{ color: '#666', fontSize: '0.85rem' }}>
                        {t('escalationRules.target')}: {[userName(rule.target_user_id), groupName(rule.target_group_id)].filter(Boolean).join(', ')}
                      </div>
                    )}
                  </td>
                  <td>
                    <span className={`badge ${rule.enabled ? 'badge-success' : 'badge-secondary'}`}>
                      {rule.enabled ? t('escalationRules.active') : t('escalationRules.inactive')}
                    </span>
                  </td>
                  <td>
                    <button className="btn btn-sm btn-secondary" onClick={() => editRule(rule)}>{t('escalationRules.edit')}</button>{' '}
                    <button className="btn btn-sm btn-danger" onClick={() => deleteRule(rule)}>{t('escalationRules.delete')}</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
      </div>
    </div>
  )
}
