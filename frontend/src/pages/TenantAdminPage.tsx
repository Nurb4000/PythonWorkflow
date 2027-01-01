/**
 * Admin Tenant Management — create/edit tenants, activate/deactivate them, and
 * manage tenant membership (N7). Backend: /tenants (admin only).
 */
import React, { useState } from 'react'
import { confirmDialog } from '../components/AppDialogs'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { authApi, tenantApi } from '../services/api'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface Tenant {
  id: number
  name: string
  slug: string
  is_active: boolean
  max_concurrent_runs: number
  max_run_duration_seconds: number
  max_steps_per_run: number
  max_run_input_bytes: number
  created_at: string
  updated_at: string
}

interface Member {
  id: number
  username: string
  full_name: string
  role: string
  is_active: boolean
}

interface UserOption {
  id: number
  username: string
  full_name: string
  role: string
  is_active: boolean
}

export const TenantAdminPage: React.FC = () => {
  const queryClient = useQueryClient()
  const { t } = useTranslation()
  const [includeInactive, setIncludeInactive] = useState(true)
  const [selectedTenantId, setSelectedTenantId] = useState<number | null>(null)
  const [newName, setNewName] = useState('')
  const [newSlug, setNewSlug] = useState('')
  const [editingTenant, setEditingTenant] = useState<Tenant | null>(null)
  const [editName, setEditName] = useState('')
  const [editMaxConcurrentRuns, setEditMaxConcurrentRuns] = useState('0')
  const [editMaxRunDurationSeconds, setEditMaxRunDurationSeconds] = useState('0')
  const [editMaxStepsPerRun, setEditMaxStepsPerRun] = useState('0')
  const [editMaxRunInputBytes, setEditMaxRunInputBytes] = useState('0')
  const [selectedUserId, setSelectedUserId] = useState<string>('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')

  const flash = (setter: React.Dispatch<React.SetStateAction<string>>, message: string) => {
    setter(message)
    setTimeout(() => setter(''), 4000)
  }

  const { data: tenantsData, isLoading } = useQuery({
    queryKey: ['admin-tenants', includeInactive],
    queryFn: async () => listItems<Tenant>((await tenantApi.list(includeInactive)).data),
  })
  const tenants = tenantsData || []

  const { data: usersData } = useQuery({
    queryKey: ['tenant-admin-users'],
    queryFn: async () => listItems<UserOption>((await authApi.listUsers(false)).data),
  })
  const users = usersData || []

  const { data: membersData, isLoading: membersLoading } = useQuery({
    queryKey: ['tenant-members', selectedTenantId],
    queryFn: async () => listItems<Member>((await tenantApi.listMembers(selectedTenantId as number)).data),
    enabled: selectedTenantId !== null,
  })
  const members = membersData || []

  const createMutation = useMutation({
    mutationFn: (data: { name: string; slug?: string }) => tenantApi.create(data),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['admin-tenants'] })
      setNewName('')
      setNewSlug('')
      flash(setSuccess, t('tenantAdmin.created'))
      if (res.data?.id) setSelectedTenantId(res.data.id)
    },
    onError: (err: any) => flash(setError, err.response?.data?.detail || t('tenantAdmin.createFailed')),
  })

  const updateMutation = useMutation({
    mutationFn: ({
      id,
      data,
    }: {
      id: number
      data: {
        name?: string
        is_active?: boolean
        max_concurrent_runs?: number
        max_run_duration_seconds?: number
        max_steps_per_run?: number
        max_run_input_bytes?: number
      }
    }) => tenantApi.update(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-tenants'] })
      setEditingTenant(null)
      setEditName('')
      flash(setSuccess, t('tenantAdmin.updated'))
    },
    onError: (err: any) => flash(setError, err.response?.data?.detail || t('tenantAdmin.updateFailed')),
  })

  const addMemberMutation = useMutation({
    mutationFn: ({ tenantId, userId }: { tenantId: number; userId: number }) =>
      tenantApi.addMember(tenantId, userId),
    onSuccess: (_res, vars) => {
      queryClient.invalidateQueries({ queryKey: ['tenant-members', vars.tenantId] })
      setSelectedUserId('')
      flash(setSuccess, t('tenantAdmin.memberAdded'))
    },
    onError: (err: any) => flash(setError, err.response?.data?.detail || t('tenantAdmin.addMemberFailed')),
  })

  const removeMemberMutation = useMutation({
    mutationFn: ({ tenantId, userId }: { tenantId: number; userId: number }) =>
      tenantApi.removeMember(tenantId, userId),
    onSuccess: (_res, vars) => {
      queryClient.invalidateQueries({ queryKey: ['tenant-members', vars.tenantId] })
      flash(setSuccess, t('tenantAdmin.memberRemoved'))
    },
    onError: (err: any) => flash(setError, err.response?.data?.detail || t('tenantAdmin.removeMemberFailed')),
  })

  const submitCreate = (e: React.FormEvent) => {
    e.preventDefault()
    if (!newName.trim()) {
      flash(setError, t('tenantAdmin.nameRequired'))
      return
    }
    createMutation.mutate({ name: newName.trim(), slug: newSlug.trim() || undefined })
  }

  const startEdit = (tenant: Tenant) => {
    setEditingTenant(tenant)
    setEditName(tenant.name)
    setEditMaxConcurrentRuns(String(tenant.max_concurrent_runs || 0))
    setEditMaxRunDurationSeconds(String(tenant.max_run_duration_seconds || 0))
    setEditMaxStepsPerRun(String(tenant.max_steps_per_run || 0))
    setEditMaxRunInputBytes(String(tenant.max_run_input_bytes || 0))
  }

  const quotaValue = (value: string) => {
    const parsed = Number.parseInt(value, 10)
    return Number.isFinite(parsed) && parsed > 0 ? parsed : 0
  }

  const submitEdit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!editingTenant || !editName.trim()) return
    updateMutation.mutate({
      id: editingTenant.id,
      data: {
        name: editName.trim(),
        max_concurrent_runs: quotaValue(editMaxConcurrentRuns),
        max_run_duration_seconds: quotaValue(editMaxRunDurationSeconds),
        max_steps_per_run: quotaValue(editMaxStepsPerRun),
        max_run_input_bytes: quotaValue(editMaxRunInputBytes),
      },
    })
  }

  return (
    <div>
      <div className="card-header">
        <h2>{t('tenantAdmin.title')}</h2>
        <p style={{ margin: 0, color: 'var(--text-muted)' }}>
          {t('tenantAdmin.subtitle')}
        </p>
      </div>

      {error && <div className="alert alert-error" style={{ marginBottom: '1rem' }}>{error}</div>}
      {success && <div className="alert alert-success" style={{ marginBottom: '1rem' }}>{success}</div>}

      <div className="card" style={{ marginBottom: '1rem' }}>
        <h3>{t('tenantAdmin.newTenant')}</h3>
        <form onSubmit={submitCreate} style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div className="form-group" style={{ minWidth: '220px' }}>
            <label htmlFor="tenant-name">{t('tenantAdmin.nameLabel')}</label>
            <input
              id="tenant-name"
              className="form-input"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder={t('tenantAdmin.namePlaceholder')}
              required
            />
          </div>
          <div className="form-group" style={{ minWidth: '220px' }}>
            <label htmlFor="tenant-slug">{t('tenantAdmin.slugLabel')}</label>
            <input
              id="tenant-slug"
              className="form-input"
              value={newSlug}
              onChange={(e) => setNewSlug(e.target.value)}
              placeholder={t('tenantAdmin.slugPlaceholder')}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={createMutation.isPending}>
            {createMutation.isPending ? t('tenantAdmin.creating') : t('tenantAdmin.createTenant')}
          </button>
        </form>
      </div>

      <div className="card" style={{ marginBottom: '1rem' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.75rem' }}>
          <h3 style={{ margin: 0 }}>{t('tenantAdmin.title')}</h3>
          <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
            <input type="checkbox" checked={includeInactive} onChange={(e) => setIncludeInactive(e.target.checked)} />
            {t('tenantAdmin.showInactive')}
          </label>
        </div>
        {isLoading ? (
          <div className="loading">{t('tenantAdmin.loading')}</div>
        ) : tenants.length === 0 ? (
          <div style={{ color: 'var(--text-muted)' }}>{t('tenantAdmin.noTenants')}</div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>{t('tenantAdmin.colName')}</th>
                  <th>{t('tenantAdmin.colSlug')}</th>
                  <th>{t('tenantAdmin.colStatus')}</th>
                  <th>{t('tenantAdmin.colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {tenants.map((tenant) => (
                  <tr key={tenant.id}>
                    <td>
                      <button
                        className="btn btn-sm btn-secondary"
                        onClick={() => setSelectedTenantId(tenant.id)}
                        style={{ marginRight: '0.5rem' }}
                      >
                        {selectedTenantId === tenant.id ? t('tenantAdmin.selected') : t('tenantAdmin.members')}
                      </button>
                      {tenant.name}
                    </td>
                    <td><code>{tenant.slug}</code></td>
                    <td>
                      <span className={`badge ${tenant.is_active ? 'badge-success' : 'badge-neutral'}`}>
                        {tenant.is_active ? t('tenantAdmin.active') : t('tenantAdmin.inactive')}
                      </span>
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                        <button
                          className="btn btn-sm btn-secondary"
                          onClick={() => startEdit(tenant)}
                        >
                          {t('tenantAdmin.rename')}
                        </button>
                        <button
                          className="btn btn-sm btn-warning"
                          disabled={updateMutation.isPending}
                          onClick={() => updateMutation.mutate({ id: tenant.id, data: { is_active: !tenant.is_active } })}
                        >
                          {tenant.is_active ? t('tenantAdmin.deactivate') : t('tenantAdmin.activate')}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {editingTenant && (
        <div className="card" style={{ marginBottom: '1rem' }}>
          <h3>{t('tenantAdmin.renameTitle', { name: editingTenant.name })}</h3>
          <form onSubmit={submitEdit}>
            <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'flex-end' }}>
              <div className="form-group" style={{ minWidth: '240px' }}>
                <label htmlFor="tenant-edit-name">{t('tenantAdmin.newName')}</label>
                <input
                  id="tenant-edit-name"
                  className="form-input"
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  required
                />
              </div>
              <div className="form-group" style={{ minWidth: '180px' }}>
                <label htmlFor="tenant-edit-max-concurrent-runs">{t('tenantAdmin.maxConcurrentRuns')}</label>
                <input
                  id="tenant-edit-max-concurrent-runs"
                  type="number"
                  min={0}
                  className="form-input"
                  value={editMaxConcurrentRuns}
                  onChange={(e) => setEditMaxConcurrentRuns(e.target.value)}
                />
              </div>
              <div className="form-group" style={{ minWidth: '180px' }}>
                <label htmlFor="tenant-edit-max-run-duration">{t('tenantAdmin.maxRunDurationSeconds')}</label>
                <input
                  id="tenant-edit-max-run-duration"
                  type="number"
                  min={0}
                  className="form-input"
                  value={editMaxRunDurationSeconds}
                  onChange={(e) => setEditMaxRunDurationSeconds(e.target.value)}
                />
              </div>
              <div className="form-group" style={{ minWidth: '180px' }}>
                <label htmlFor="tenant-edit-max-steps">{t('tenantAdmin.maxStepsPerRun')}</label>
                <input
                  id="tenant-edit-max-steps"
                  type="number"
                  min={0}
                  className="form-input"
                  value={editMaxStepsPerRun}
                  onChange={(e) => setEditMaxStepsPerRun(e.target.value)}
                />
              </div>
              <div className="form-group" style={{ minWidth: '180px' }}>
                <label htmlFor="tenant-edit-max-input-bytes">{t('tenantAdmin.maxRunInputBytes')}</label>
                <input
                  id="tenant-edit-max-input-bytes"
                  type="number"
                  min={0}
                  className="form-input"
                  value={editMaxRunInputBytes}
                  onChange={(e) => setEditMaxRunInputBytes(e.target.value)}
                />
              </div>
            </div>
            <p style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>
              {t('tenantAdmin.quotasHint')}
            </p>
            <div style={{ display: 'flex', gap: '0.75rem' }}>
              <button type="submit" className="btn btn-primary" disabled={updateMutation.isPending}>{t('tenantAdmin.save')}</button>
              <button type="button" className="btn btn-secondary" onClick={() => setEditingTenant(null)}>{t('tenantAdmin.cancel')}</button>
            </div>
          </form>
        </div>
      )}

      {selectedTenantId !== null && (
        <div className="card">
          <h3>
            {t('tenantAdmin.membersOf', { name: tenants.find((tenant) => tenant.id === selectedTenantId)?.name || t('tenantAdmin.tenantFallback', { id: selectedTenantId }) })}
          </h3>
          <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'flex-end', marginBottom: '1rem' }}>
            <div className="form-group" style={{ minWidth: '240px' }}>
              <label htmlFor="tenant-add-user">{t('tenantAdmin.addUser')}</label>
              <select
                id="tenant-add-user"
                className="form-input"
                value={selectedUserId}
                onChange={(e) => setSelectedUserId(e.target.value)}
              >
                <option value="">{t('tenantAdmin.selectUser')}</option>
                {users
                  .filter((u) => !members.some((m) => m.id === u.id))
                  .map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.username}{u.full_name ? ` (${u.full_name})` : ''} — {u.role}
                    </option>
                  ))}
              </select>
            </div>
            <button
              className="btn btn-primary"
              disabled={!selectedUserId || addMemberMutation.isPending}
              onClick={() => addMemberMutation.mutate({ tenantId: selectedTenantId, userId: Number(selectedUserId) })}
            >
              {t('tenantAdmin.addMember')}
            </button>
          </div>
          <p style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>
            {t('tenantAdmin.membersHint')}
          </p>
          {membersLoading ? (
            <div className="loading">{t('tenantAdmin.loadingMembers')}</div>
          ) : members.length === 0 ? (
            <div style={{ color: 'var(--text-muted)' }}>{t('tenantAdmin.noMembers')}</div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>{t('tenantAdmin.colUsername')}</th>
                  <th>{t('tenantAdmin.colFullName')}</th>
                  <th>{t('tenantAdmin.colRole')}</th>
                  <th>{t('tenantAdmin.colStatus')}</th>
                  <th>{t('tenantAdmin.colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {members.map((m) => (
                  <tr key={m.id}>
                    <td>{m.username}</td>
                    <td>{m.full_name || '-'}</td>
                    <td>{m.role}</td>
                    <td>
                      <span className={`badge ${m.is_active ? 'badge-success' : 'badge-neutral'}`}>
                        {m.is_active ? t('tenantAdmin.active') : t('tenantAdmin.inactive')}
                      </span>
                    </td>
                    <td>
                      <button
                        className="btn btn-sm btn-danger"
                        disabled={removeMemberMutation.isPending}
                        onClick={async () => {
                          if (await confirmDialog(t('tenantAdmin.removeConfirm', { username: m.username }))) {
                            removeMemberMutation.mutate({ tenantId: selectedTenantId, userId: m.id })
                          }
                        }}
                      >
                        {t('tenantAdmin.remove')}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </div>
  )
}
