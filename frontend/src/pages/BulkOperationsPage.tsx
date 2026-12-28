/**
 * Admin Bulk Operations — deprecate/reactivate workflows, forms and CI types,
 * and reassign workflow owners in bulk (N7). Backend: /bulk/*.
 */
import React, { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { authApi, bulkApi, cmdbApi, formsApi, workflowApi } from '../services/api'

type BulkTab = 'workflows' | 'forms' | 'ci-types'

interface BulkItem {
  id: number
  name: string
  is_active?: boolean
  is_published?: boolean
  is_deprecated?: boolean
}

interface UserOption {
  id: number
  username: string
  full_name: string
  role: string
}

export const BulkOperationsPage: React.FC = () => {
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<BulkTab>('workflows')
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [search, setSearch] = useState('')
  const [newOwnerId, setNewOwnerId] = useState<string>('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const flash = (setter: React.Dispatch<React.SetStateAction<string>>, text: string) => {
    setter(text)
    setTimeout(() => setter(''), 5000)
  }

  const { data: workflowData, isLoading: workflowsLoading } = useQuery({
    queryKey: ['bulk-workflows'],
    queryFn: async () => {
      const res = await workflowApi.list({ include_inactive: 'true', page_size: '200' })
      const d = res.data as any
      return (d.items || d || []) as BulkItem[]
    },
    enabled: tab === 'workflows',
  })

  const { data: formData, isLoading: formsLoading } = useQuery({
    queryKey: ['bulk-forms'],
    queryFn: async () => {
      const res = await formsApi.list({ include_inactive: true, page_size: 200 })
      const d = res.data as any
      return (d.items || d || []) as BulkItem[]
    },
    enabled: tab === 'forms',
  })

  const { data: ciTypeData, isLoading: ciTypesLoading } = useQuery({
    queryKey: ['bulk-ci-types'],
    queryFn: async () => {
      const res = await cmdbApi.listTypes({ include_inactive: true, page_size: 200 })
      const d = res.data as any
      return (d.items || d || []) as BulkItem[]
    },
    enabled: tab === 'ci-types',
  })

  const { data: usersData } = useQuery({
    queryKey: ['bulk-users'],
    queryFn: async () => (await authApi.listUsers(false)).data as UserOption[],
    enabled: tab === 'workflows',
  })
  const users = usersData || []

  const items: BulkItem[] = useMemo(() => {
    if (tab === 'workflows') return workflowData || []
    if (tab === 'forms') return formData || []
    return ciTypeData || []
  }, [tab, workflowData, formData, ciTypeData])

  const loading = tab === 'workflows' ? workflowsLoading : tab === 'forms' ? formsLoading : ciTypesLoading

  const filtered = items.filter((item) =>
    !search.trim() || item.name.toLowerCase().includes(search.trim().toLowerCase())
  )

  const switchTab = (next: BulkTab) => {
    setTab(next)
    setSelectedIds([])
    setSearch('')
  }

  const toggle = (id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }

  const toggleAll = () => {
    const visibleIds = filtered.map((i) => i.id)
    const allSelected = visibleIds.every((id) => selectedIds.includes(id))
    if (allSelected) {
      setSelectedIds((prev) => prev.filter((id) => !visibleIds.includes(id)))
    } else {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...visibleIds])))
    }
  }

  const runAction = useMutation({
    mutationFn: async (action: string) => {
      if (selectedIds.length === 0) throw new Error('Select at least one item')
      if (action === 'deprecate-workflows') return bulkApi.deprecateWorkflows(selectedIds)
      if (action === 'reactivate-workflows') return bulkApi.reactivateWorkflows(selectedIds)
      if (action === 'reassign-owner') {
        if (!newOwnerId) throw new Error('Choose a new owner first')
        return bulkApi.reassignWorkflowOwner(selectedIds, Number(newOwnerId))
      }
      if (action === 'deprecate-forms') return bulkApi.deprecateForms(selectedIds)
      if (action === 'reactivate-forms') return bulkApi.reactivateForms(selectedIds)
      if (action === 'deactivate-ci-types') return bulkApi.deactivateCiTypes(selectedIds)
      if (action === 'reactivate-ci-types') return bulkApi.reactivateCiTypes(selectedIds)
      throw new Error('Unknown action')
    },
    onSuccess: (_res, action) => {
      flash(setError, '')
      flash(setMessage, `Done: ${action.replace(/-/g, ' ')} (${selectedIds.length} item${selectedIds.length === 1 ? '' : 's'})`)
      setSelectedIds([])
      queryClient.invalidateQueries({ queryKey: ['bulk-workflows'] })
      queryClient.invalidateQueries({ queryKey: ['bulk-forms'] })
      queryClient.invalidateQueries({ queryKey: ['bulk-ci-types'] })
    },
    onError: (err: any) =>
      flash(setError, err.response?.data?.detail || err.message || 'Bulk action failed'),
  })

  const allVisibleSelected =
    filtered.length > 0 && filtered.every((i) => selectedIds.includes(i.id))

  return (
    <div>
      <div className="card-header">
        <h2>Bulk Operations</h2>
        <p style={{ margin: 0, color: 'var(--text-muted)' }}>
          Select multiple workflows, forms or CI types and apply an action at once.
        </p>
      </div>

      {message && <div className="alert alert-success" style={{ marginBottom: '1rem' }}>{message}</div>}
      {error && <div className="alert alert-error" style={{ marginBottom: '1rem' }}>{error}</div>}

      <div className="card" style={{ marginBottom: '1rem' }}>
        <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.75rem', flexWrap: 'wrap' }}>
          <button className={`btn ${tab === 'workflows' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => switchTab('workflows')}>Workflows</button>
          <button className={`btn ${tab === 'forms' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => switchTab('forms')}>Forms</button>
          <button className={`btn ${tab === 'ci-types' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => switchTab('ci-types')}>CI Types</button>
        </div>
        <div style={{ display: 'flex', gap: '0.75rem', alignItems: 'center', flexWrap: 'wrap' }}>
          <input
            className="form-input"
            style={{ maxWidth: '280px' }}
            placeholder="Filter by name..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Filter items"
          />
          <span style={{ color: 'var(--text-muted)' }}>{selectedIds.length} selected</span>
        </div>
      </div>

      <div className="card" style={{ marginBottom: '1rem' }}>
        <h3 style={{ marginTop: 0 }}>Actions</h3>
        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'flex-end' }}>
          {tab === 'workflows' && (
            <>
              <button className="btn btn-warning" disabled={selectedIds.length === 0 || runAction.isPending} onClick={() => runAction.mutate('deprecate-workflows')}>Deprecate selected</button>
              <button className="btn btn-success" disabled={selectedIds.length === 0 || runAction.isPending} onClick={() => runAction.mutate('reactivate-workflows')}>Reactivate selected</button>
              <div className="form-group" style={{ marginBottom: 0, minWidth: '200px' }}>
                <label htmlFor="bulk-new-owner">New owner</label>
                <select id="bulk-new-owner" className="form-input" value={newOwnerId} onChange={(e) => setNewOwnerId(e.target.value)}>
                  <option value="">Select a user</option>
                  {users.map((u) => (
                    <option key={u.id} value={u.id}>{u.username}{u.full_name ? ` (${u.full_name})` : ''}</option>
                  ))}
                </select>
              </div>
              <button className="btn btn-primary" disabled={selectedIds.length === 0 || !newOwnerId || runAction.isPending} onClick={() => runAction.mutate('reassign-owner')}>Reassign owner</button>
            </>
          )}
          {tab === 'forms' && (
            <>
              <button className="btn btn-warning" disabled={selectedIds.length === 0 || runAction.isPending} onClick={() => runAction.mutate('deprecate-forms')}>Deprecate selected</button>
              <button className="btn btn-success" disabled={selectedIds.length === 0 || runAction.isPending} onClick={() => runAction.mutate('reactivate-forms')}>Reactivate selected</button>
            </>
          )}
          {tab === 'ci-types' && (
            <>
              <button className="btn btn-warning" disabled={selectedIds.length === 0 || runAction.isPending} onClick={() => runAction.mutate('deactivate-ci-types')}>Deactivate selected</button>
              <button className="btn btn-success" disabled={selectedIds.length === 0 || runAction.isPending} onClick={() => runAction.mutate('reactivate-ci-types')}>Reactivate selected</button>
            </>
          )}
        </div>
      </div>

      {loading ? (
        <div className="loading">Loading items...</div>
      ) : filtered.length === 0 ? (
        <div className="card" style={{ color: 'var(--text-muted)' }}>No items found.</div>
      ) : (
        <div className="card" style={{ overflowX: 'auto' }}>
          <table className="table">
            <thead>
              <tr>
                <th>
                  <input
                    type="checkbox"
                    checked={allVisibleSelected}
                    onChange={toggleAll}
                    aria-label="Select all visible items"
                  />
                </th>
                <th>Name</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((item) => (
                <tr key={item.id}>
                  <td>
                    <input
                      type="checkbox"
                      checked={selectedIds.includes(item.id)}
                      onChange={() => toggle(item.id)}
                      aria-label={`Select ${item.name}`}
                    />
                  </td>
                  <td>{item.name}</td>
                  <td>
                    {item.is_deprecated ? (
                      <span className="badge badge-warning">deprecated</span>
                    ) : item.is_active === false ? (
                      <span className="badge badge-neutral">inactive</span>
                    ) : (
                      <span className="badge badge-success">active</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
