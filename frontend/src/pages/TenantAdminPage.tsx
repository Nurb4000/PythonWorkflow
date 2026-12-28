/**
 * Admin Tenant Management — create/edit tenants, activate/deactivate them, and
 * manage tenant membership (N7). Backend: /tenants (admin only).
 */
import React, { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { authApi, tenantApi } from '../services/api'

interface Tenant {
  id: number
  name: string
  slug: string
  is_active: boolean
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
  const [includeInactive, setIncludeInactive] = useState(true)
  const [selectedTenantId, setSelectedTenantId] = useState<number | null>(null)
  const [newName, setNewName] = useState('')
  const [newSlug, setNewSlug] = useState('')
  const [editingTenant, setEditingTenant] = useState<Tenant | null>(null)
  const [editName, setEditName] = useState('')
  const [selectedUserId, setSelectedUserId] = useState<string>('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')

  const flash = (setter: React.Dispatch<React.SetStateAction<string>>, message: string) => {
    setter(message)
    setTimeout(() => setter(''), 4000)
  }

  const { data: tenantsData, isLoading } = useQuery({
    queryKey: ['admin-tenants', includeInactive],
    queryFn: async () => (await tenantApi.list(includeInactive)).data as Tenant[],
  })
  const tenants = tenantsData || []

  const { data: usersData } = useQuery({
    queryKey: ['tenant-admin-users'],
    queryFn: async () => (await authApi.listUsers(false)).data as UserOption[],
  })
  const users = usersData || []

  const { data: membersData, isLoading: membersLoading } = useQuery({
    queryKey: ['tenant-members', selectedTenantId],
    queryFn: async () => (await tenantApi.listMembers(selectedTenantId as number)).data as Member[],
    enabled: selectedTenantId !== null,
  })
  const members = membersData || []

  const createMutation = useMutation({
    mutationFn: (data: { name: string; slug?: string }) => tenantApi.create(data),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['admin-tenants'] })
      setNewName('')
      setNewSlug('')
      flash(setSuccess, 'Tenant created')
      if (res.data?.id) setSelectedTenantId(res.data.id)
    },
    onError: (err: any) => flash(setError, err.response?.data?.detail || 'Failed to create tenant'),
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: { name?: string; is_active?: boolean } }) =>
      tenantApi.update(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['admin-tenants'] })
      setEditingTenant(null)
      setEditName('')
      flash(setSuccess, 'Tenant updated')
    },
    onError: (err: any) => flash(setError, err.response?.data?.detail || 'Failed to update tenant'),
  })

  const addMemberMutation = useMutation({
    mutationFn: ({ tenantId, userId }: { tenantId: number; userId: number }) =>
      tenantApi.addMember(tenantId, userId),
    onSuccess: (_res, vars) => {
      queryClient.invalidateQueries({ queryKey: ['tenant-members', vars.tenantId] })
      setSelectedUserId('')
      flash(setSuccess, 'Member added')
    },
    onError: (err: any) => flash(setError, err.response?.data?.detail || 'Failed to add member'),
  })

  const removeMemberMutation = useMutation({
    mutationFn: ({ tenantId, userId }: { tenantId: number; userId: number }) =>
      tenantApi.removeMember(tenantId, userId),
    onSuccess: (_res, vars) => {
      queryClient.invalidateQueries({ queryKey: ['tenant-members', vars.tenantId] })
      flash(setSuccess, 'Member removed')
    },
    onError: (err: any) => flash(setError, err.response?.data?.detail || 'Failed to remove member'),
  })

  const submitCreate = (e: React.FormEvent) => {
    e.preventDefault()
    if (!newName.trim()) {
      flash(setError, 'Tenant name is required')
      return
    }
    createMutation.mutate({ name: newName.trim(), slug: newSlug.trim() || undefined })
  }

  const submitEdit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!editingTenant || !editName.trim()) return
    updateMutation.mutate({ id: editingTenant.id, data: { name: editName.trim() } })
  }

  return (
    <div>
      <div className="card-header">
        <h2>Tenants</h2>
        <p style={{ margin: 0, color: 'var(--text-muted)' }}>
          Create organizations, deactivate them, and manage which users belong to each tenant.
        </p>
      </div>

      {error && <div className="alert alert-error" style={{ marginBottom: '1rem' }}>{error}</div>}
      {success && <div className="alert alert-success" style={{ marginBottom: '1rem' }}>{success}</div>}

      <div className="card" style={{ marginBottom: '1rem' }}>
        <h3>New Tenant</h3>
        <form onSubmit={submitCreate} style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div className="form-group" style={{ minWidth: '220px' }}>
            <label htmlFor="tenant-name">Name *</label>
            <input
              id="tenant-name"
              className="form-input"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="Acme Corp"
              required
            />
          </div>
          <div className="form-group" style={{ minWidth: '220px' }}>
            <label htmlFor="tenant-slug">Slug (optional)</label>
            <input
              id="tenant-slug"
              className="form-input"
              value={newSlug}
              onChange={(e) => setNewSlug(e.target.value)}
              placeholder="auto-generated from name"
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={createMutation.isPending}>
            {createMutation.isPending ? 'Creating...' : 'Create Tenant'}
          </button>
        </form>
      </div>

      <div className="card" style={{ marginBottom: '1rem' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.75rem' }}>
          <h3 style={{ margin: 0 }}>Tenants</h3>
          <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
            <input type="checkbox" checked={includeInactive} onChange={(e) => setIncludeInactive(e.target.checked)} />
            Show inactive
          </label>
        </div>
        {isLoading ? (
          <div className="loading">Loading tenants...</div>
        ) : tenants.length === 0 ? (
          <div style={{ color: 'var(--text-muted)' }}>No tenants found.</div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Slug</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {tenants.map((t) => (
                  <tr key={t.id}>
                    <td>
                      <button
                        className="btn btn-sm btn-secondary"
                        onClick={() => setSelectedTenantId(t.id)}
                        style={{ marginRight: '0.5rem' }}
                      >
                        {selectedTenantId === t.id ? 'Selected' : 'Members'}
                      </button>
                      {t.name}
                    </td>
                    <td><code>{t.slug}</code></td>
                    <td>
                      <span className={`badge ${t.is_active ? 'badge-success' : 'badge-neutral'}`}>
                        {t.is_active ? 'active' : 'inactive'}
                      </span>
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                        <button
                          className="btn btn-sm btn-secondary"
                          onClick={() => { setEditingTenant(t); setEditName(t.name) }}
                        >
                          Rename
                        </button>
                        <button
                          className="btn btn-sm btn-warning"
                          disabled={updateMutation.isPending}
                          onClick={() => updateMutation.mutate({ id: t.id, data: { is_active: !t.is_active } })}
                        >
                          {t.is_active ? 'Deactivate' : 'Activate'}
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
          <h3>Rename Tenant: {editingTenant.name}</h3>
          <form onSubmit={submitEdit} style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'flex-end' }}>
            <div className="form-group" style={{ minWidth: '240px' }}>
              <label htmlFor="tenant-edit-name">New name</label>
              <input
                id="tenant-edit-name"
                className="form-input"
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
                required
              />
            </div>
            <button type="submit" className="btn btn-primary" disabled={updateMutation.isPending}>Save</button>
            <button type="button" className="btn btn-secondary" onClick={() => setEditingTenant(null)}>Cancel</button>
          </form>
        </div>
      )}

      {selectedTenantId !== null && (
        <div className="card">
          <h3>
            Members of {tenants.find((t) => t.id === selectedTenantId)?.name || `Tenant #${selectedTenantId}`}
          </h3>
          <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'flex-end', marginBottom: '1rem' }}>
            <div className="form-group" style={{ minWidth: '240px' }}>
              <label htmlFor="tenant-add-user">Add user</label>
              <select
                id="tenant-add-user"
                className="form-input"
                value={selectedUserId}
                onChange={(e) => setSelectedUserId(e.target.value)}
              >
                <option value="">Select a user</option>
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
              Add Member
            </button>
          </div>
          <p style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>
            Removing a user only drops an extra membership. A user's default tenant is still set on
            the user record and is not changed here.
          </p>
          {membersLoading ? (
            <div className="loading">Loading members...</div>
          ) : members.length === 0 ? (
            <div style={{ color: 'var(--text-muted)' }}>No members yet.</div>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Username</th>
                  <th>Full name</th>
                  <th>Role</th>
                  <th>Status</th>
                  <th>Actions</th>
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
                        {m.is_active ? 'active' : 'inactive'}
                      </span>
                    </td>
                    <td>
                      <button
                        className="btn btn-sm btn-danger"
                        disabled={removeMemberMutation.isPending}
                        onClick={() => {
                          if (confirm(`Remove ${m.username} from this tenant?`)) {
                            removeMemberMutation.mutate({ tenantId: selectedTenantId, userId: m.id })
                          }
                        }}
                      >
                        Remove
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
