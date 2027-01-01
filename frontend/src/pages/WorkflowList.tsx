import React, { useState, useEffect, useRef } from 'react'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { workflowApi, authApi } from '../services/api'
import { useAuth } from '../components/Auth'
import { hasRole } from '../utils/roles'
import { PortalIcon } from '../components/PortalIcon'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface Workflow {
  id: number
  name: string
  description: string
  is_active: boolean
  is_published: boolean
  portal_icon: string
  portal_order: number
  steps_count: number
  runs_count: number
  created_at: string
  allowed_groups: Array<{id: number, name: string}>
}

interface Group {
  id: number
  name: string
  is_active: boolean
}

interface AssociatedForm {
  id: number
  name: string
  description: string
}

export const WorkflowList: React.FC = () => {
  const { t } = useTranslation()
  const { user } = useAuth()
  const canDevelop = hasRole(user, 'admin', 'developer')
  const [showCreate, setShowCreate] = useState(false)
  const [newWorkflow, setNewWorkflow] = useState({ name: '', description: '' })
  const [selectedGroupIds, setSelectedGroupIds] = useState<number[]>([])
  const [deleteConfirm, setDeleteConfirm] = useState<{ workflowId: number; workflowName: string } | null>(null)
  const deleteDialogRef = useDialogA11y(() => setDeleteConfirm(null))
  const queryClient = useQueryClient()

  // Search, filter, sort state
  const [searchInput, setSearchInput] = useState('')
  const [searchTerm, setSearchTerm] = useState('')
  const [statusFilter, setStatusFilter] = useState<string>('active')
  const [sortBy, setSortBy] = useState<string>('name')
  const [sortOrder, setSortOrder] = useState<string>('asc')
  const searchInputRef = useRef<HTMLInputElement>(null)
  const searchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  // Debounce search input -> search term
  useEffect(() => {
    if (searchTimerRef.current) clearTimeout(searchTimerRef.current)
    searchTimerRef.current = setTimeout(() => setSearchTerm(searchInput), 300)
    return () => { if (searchTimerRef.current) clearTimeout(searchTimerRef.current) }
  }, [searchInput])

  const { data: workflows, isLoading, isFetching } = useQuery({
    queryKey: ['workflows', searchTerm, statusFilter, sortBy, sortOrder],
    queryFn: async () => {
      const params: Record<string, string> = {}
      if (searchTerm) params.search = searchTerm
      if (statusFilter) params.status = statusFilter
      if (!statusFilter) params.include_inactive = 'true'
      if (sortBy) params.sort_by = sortBy
      if (sortOrder) params.sort_order = sortOrder
      const response = await workflowApi.list(params)
      const d = response.data as any
      return d.items || d
    },
    placeholderData: (previousData) => previousData,
    refetchOnWindowFocus: false,
  })

  // Restore focus to search input after query refetch
  useEffect(() => {
    if (!isFetching && searchInputRef.current && document.activeElement !== searchInputRef.current) {
      // Only restore if we were recently typing (searchInput is non-empty and matches active content)
      if (searchInput && document.activeElement?.tagName !== 'INPUT') {
        searchInputRef.current.focus()
      }
    }
  }, [isFetching, workflows])

  const { data: groups } = useQuery({
    queryKey: ['groups'],
    queryFn: async () => {
      const response = await authApi.listGroups()
      return listItems<Group>(response.data)
    },
    enabled: canDevelop
  })

  const [error, setError] = useState('')

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) => 
      workflowApi.create({ ...data, allowed_group_ids: selectedGroupIds }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workflows'] })
      setShowCreate(false)
      setNewWorkflow({ name: '', description: '' })
      setSelectedGroupIds([])
      setSearchInput('')
      setSearchTerm('')
      setStatusFilter('active')
      setError('')
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('workflows.createFailed'))
    }
  })

  const deleteMutation = useMutation({
    mutationFn: async (workflowId: number) => {
      return workflowApi.delete(workflowId)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['workflows'] })
      setDeleteConfirm(null)
      setSearchInput('')
      setSearchTerm('')
      setStatusFilter('active')
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('workflows.deactivateFailed'))
    }
  })

  const handleDeleteClick = async (workflowId: number, workflowName: string) => {
    setDeleteConfirm({ workflowId, workflowName })
  }

  if (isLoading) {
    return <div className="loading">{t('workflows.loading')}</div>
  }

  const toggleGroup = (groupId: number) => {
    setSelectedGroupIds(prev =>
      prev.includes(groupId) ? prev.filter(id => id !== groupId) : [...prev, groupId]
    )
  }

  return (
    <div>
      <div className="card-header">
        <h2>{t('nav.workflows')}</h2>
        {canDevelop && (
          <div style={{ display: 'flex', gap: '0.5rem' }}>
            <Link to="/workflows/import" className="btn btn-secondary">{t('workflows.import')}</Link>
            <Link to="/marketplace" className="btn btn-secondary">{t('nav.marketplace')}</Link>
            <button 
              className="btn btn-primary"
              onClick={() => setShowCreate(!showCreate)}
            >
              {showCreate ? t('common.cancel') : t('workflows.newWorkflow')}
            </button>
          </div>
        )}
      </div>

      {canDevelop && showCreate && (
        <div className="card">
          <h3 className="card-title">{t('workflows.createTitle')}</h3>
          <form onSubmit={(e) => {
            e.preventDefault()
            createMutation.mutate(newWorkflow)
          }}>
            <div className="form-group">
              <label className="form-label">{t('workflows.name')}</label>
              <input
                type="text"
                className="form-input"
                value={newWorkflow.name}
                onChange={(e) => setNewWorkflow({...newWorkflow, name: e.target.value})}
                required
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('workflows.description')}</label>
              <textarea
                className="form-textarea"
                value={newWorkflow.description}
                onChange={(e) => setNewWorkflow({...newWorkflow, description: e.target.value})}
              />
            </div>
            <div className="form-group">
              <label className="form-label">{t('workflows.visibleToGroups')}</label>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.75rem' }}>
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
                  <small style={{ color: '#7f8c8d' }}>{t('workflows.noGroups')}</small>
                )}
              </div>
            </div>
            <button type="submit" className="btn btn-success" disabled={createMutation.isPending}>
              {createMutation.isPending ? t('workflows.creating') : t('workflows.create')}
            </button>
          </form>
        </div>
      )}

      {/* Search, Filter, Sort controls */}
      <div className="card" style={{ marginBottom: '1rem', padding: '1rem' }}>
        <div style={{ display: 'flex', gap: '1rem', alignItems: 'flex-end', flexWrap: 'wrap' }}>
          <div className="form-group" style={{ flex: 1, minWidth: '200px', marginBottom: 0 }}>
            <label className="form-label">{t('workflows.search')}</label>
            <input
              ref={searchInputRef}
              type="text"
              className="form-input"
              placeholder={t('workflows.searchPlaceholder')}
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
          </div>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label">{t('workflows.status')}</label>
            <select
              className="form-select"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              style={{ minWidth: '150px' }}
            >
              <option value="active">{t('workflows.statusActive')}</option>
              <option value="inactive">{t('workflows.statusInactive')}</option>
              <option value="published">{t('workflows.statusPublished')}</option>
              <option value="draft">{t('workflows.statusDraft')}</option>
              <option value="">{t('workflows.statusAll')}</option>
            </select>
          </div>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label">{t('workflows.sortBy')}</label>
            <select
              className="form-select"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              style={{ minWidth: '150px' }}
            >
              <option value="name">{t('workflows.name')}</option>
              <option value="created_at">{t('workflows.createdDate')}</option>
              <option value="runs_count">{t('workflows.runCount')}</option>
              <option value="steps_count">{t('workflows.stepCount')}</option>
              <option value="portal_order">{t('workflows.offeringsOrder')}</option>
            </select>
          </div>
          <div className="form-group" style={{ marginBottom: 0 }}>
            <label className="form-label">{t('workflows.direction')}</label>
            <select
              className="form-select"
              value={sortOrder}
              onChange={(e) => setSortOrder(e.target.value)}
              style={{ minWidth: '120px' }}
            >
              <option value="asc">{t('workflows.ascending')}</option>
              <option value="desc">{t('workflows.descending')}</option>
            </select>
          </div>
          {(searchInput || statusFilter !== 'active') && (
            <button
              className="btn btn-sm btn-secondary"
              onClick={() => { setSearchInput(''); setSearchTerm(''); setStatusFilter('active') }}
              style={{ marginBottom: 0 }}
            >
              {t('workflows.clear')}
            </button>
          )}
        </div>
      </div>

      {error && <div className="error" style={{ marginBottom: '1rem' }}>{error}</div>}

      <div className="card">
        <table className="table">
          <thead>
            <tr>
              <th>{t('workflows.colId')}</th>
              <th>{t('workflows.name')}</th>
              <th>{t('workflows.description')}</th>
              <th>{t('workflows.colSteps')}</th>
              <th>{t('workflows.colRuns')}</th>
              <th>{t('workflows.offeringsOrder')}</th>
              <th>{t('workflows.colVisibleTo')}</th>
              <th>{t('workflows.status')}</th>
              <th>{t('workflows.colPublished')}</th>
              <th>{t('workflows.colCreated')}</th>
              {canDevelop && <th>{t('workflows.colActions')}</th>}
            </tr>
          </thead>
          <tbody>
            {workflows?.map((workflow: Workflow) => (
              <tr key={workflow.id}>
                <td style={{ color: '#7f8c8d', fontSize: '0.85rem' }}>#{workflow.id}</td>
                <td>
                  <Link to={`/workflows/${workflow.id}`} style={{ fontWeight: 600, display: 'inline-flex', alignItems: 'center', gap: '0.35rem' }}>
                    {workflow.portal_icon && <PortalIcon icon={workflow.portal_icon} size={16} />}{workflow.name}
                  </Link>
                </td>
                <td>{workflow.description}</td>
                <td>{workflow.steps_count}</td>
                <td>{workflow.runs_count}</td>
                <td style={{ textAlign: 'center' }}>{workflow.portal_order || 0}</td>
                <td>
                  {workflow.allowed_groups.length > 0 ? workflow.allowed_groups.map(g => (
                    <span key={g.id} className="badge badge-info" style={{ marginRight: '0.25rem' }}>{g.name}</span>
                  )) : (
                    <span className="badge badge-warning">{t('workflows.devsAdmins')}</span>
                  )}
                </td>
                <td>
                  <span className={`badge ${workflow.is_active ? 'badge-success' : 'badge-danger'}`}>
                    {workflow.is_active ? t('workflows.statusActive') : t('workflows.statusInactive')}
                  </span>
                </td>
                <td>
                  <span className={`badge ${workflow.is_published ? 'badge-success' : 'badge-warning'}`}>
                    {workflow.is_published ? t('workflows.statusPublished') : t('workflows.statusDraft')}
                  </span>
                </td>
                <td>{new Date(workflow.created_at).toLocaleDateString()}</td>
                {canDevelop && (
                  <td>
                    <Link to={`/workflows/${workflow.id}/design`} className="btn btn-sm btn-primary" style={{marginRight: '0.5rem'}}>
                      {t('workflows.design')}
                    </Link>
                    <button
                      className="btn btn-sm btn-warning"
                      onClick={() => handleDeleteClick(workflow.id, workflow.name)}
                      disabled={deleteMutation.isPending}
                    >
                      {t('workflows.deactivate')}
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {deleteConfirm && (
        <div style={{
          position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
          backgroundColor: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center', justifyContent: 'center',
          zIndex: 1000
        }} onClick={() => setDeleteConfirm(null)}>
          <div ref={deleteDialogRef} className="card" style={{ maxWidth: '500px', width: '90%' }} onClick={e => e.stopPropagation()}>
            <h3 className="card-title">{t('workflows.deactivateTitle')}</h3>
            <p>{t('workflows.deactivateConfirmPrefix')} <strong>{deleteConfirm.workflowName}</strong>{t('workflows.deactivateConfirmSuffix')}</p>

            <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1.5rem', justifyContent: 'flex-end' }}>
              <button
                className="btn btn-secondary"
                onClick={() => setDeleteConfirm(null)}
                disabled={deleteMutation.isPending}
              >
                {t('common.cancel')}
              </button>
              <button
                className="btn btn-warning"
                onClick={() => deleteMutation.mutate(deleteConfirm.workflowId)}
                disabled={deleteMutation.isPending}
              >
                {deleteMutation.isPending ? t('workflows.deactivating') : t('workflows.deactivate')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
