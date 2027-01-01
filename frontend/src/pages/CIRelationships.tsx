/**
 * CMDB Relationships UI — view/edit relationships between configuration items.
 *
 * Backend endpoints:
 *   GET    /cmdb/items/{id}/relationships
 *   POST   /cmdb/relationships
 *   PUT    /cmdb/relationships/{id}
 *   DELETE /cmdb/relationships/{id}
 */
import React, { useState } from 'react'
import { confirmDialog } from '../components/AppDialogs'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, Link } from 'react-router-dom'
import { cmdbApi } from '../services/api'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface Relationship {
  id: number
  source_ci_id: number
  target_ci_id: number
  relationship_type: string
  description: string
  is_active: boolean
  source_name?: string
  target_name?: string
  source_type_name?: string
  target_type_name?: string
}

interface CIItem {
  id: number
  name: string
  type_name?: string
  type_key?: string
}

const RELATIONSHIP_TYPES = [
  'depends_on',
  'connects_to',
  'manages',
  'monitors',
  'backed_up_by',
  'contained_in',
  'installed_on',
  'version_of',
  'component_of',
  'uses',
  'provides',
  'other'
]

export const CIRelationships: React.FC = () => {
  const { t } = useTranslation()
  const { id } = useParams<{ id: string }>()
  const itemId = parseInt(id!)
  const queryClient = useQueryClient()
  const [showForm, setShowForm] = useState(false)
  const [editingRel, setEditingRel] = useState<Relationship | null>(null)
  const [relType, setRelType] = useState('depends_on')
  const [targetId, setTargetId] = useState('')
  const [description, setDescription] = useState('')
  const [formError, setFormError] = useState('')

  const { data: relationships, isLoading } = useQuery({
    queryKey: ['ci-relationships', itemId],
    queryFn: async () => {
      const res = await cmdbApi.getItemRelationships(itemId)
      return listItems<Relationship>(res.data)
    },
    enabled: !!itemId,
  })

  const { data: ciItems } = useQuery({
    queryKey: ['cmdb-items-options'],
    queryFn: async () => {
      const res = await cmdbApi.listItems({ page: 1, page_size: 200 })
      const d = res.data as any
      return (d.items || d) as CIItem[]
    },
    enabled: !!itemId,
  })

  const closeForm = () => {
    setShowForm(false)
    setEditingRel(null)
    setRelType('depends_on')
    setTargetId('')
    setDescription('')
    setFormError('')
  }

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['ci-relationships', itemId] })
    queryClient.invalidateQueries({ queryKey: ['ci-graph', itemId] })
  }

  const createMutation = useMutation({
    mutationFn: (data: any) => cmdbApi.createRelationship(data),
    onSuccess: () => {
      invalidate()
      closeForm()
    },
    onError: (err: any) => {
      setFormError(err.response?.data?.detail || t('cmdbRelationships.createFailed'))
    },
  })

  const updateMutation = useMutation({
    mutationFn: ({ relId, data }: { relId: number; data: any }) =>
      cmdbApi.updateRelationship(relId, data),
    onSuccess: () => {
      invalidate()
      closeForm()
    },
    onError: (err: any) => {
      setFormError(err.response?.data?.detail || t('cmdbRelationships.updateFailed'))
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (relId: number) => cmdbApi.deleteRelationship(relId),
    onSuccess: () => invalidate(),
    onError: (err: any) => {
      setFormError(err.response?.data?.detail || t('cmdbRelationships.deleteFailed'))
    },
  })

  const openCreateForm = () => {
    closeForm()
    setShowForm(true)
  }

  const openEditForm = (rel: Relationship) => {
    setShowForm(false)
    setEditingRel(rel)
    setRelType(rel.relationship_type)
    setDescription(rel.description || '')
    setFormError('')
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (editingRel) {
      updateMutation.mutate({
        relId: editingRel.id,
        data: { relationship_type: relType, description },
      })
      return
    }
    if (!targetId) return
    if (parseInt(targetId) === itemId) {
      setFormError(t('cmdbRelationships.selfTarget'))
      return
    }
    createMutation.mutate({
      source_ci_id: itemId,
      target_ci_id: parseInt(targetId),
      relationship_type: relType,
      description,
    })
  }

  const itemLabel = (ci: CIItem) =>
    ci.type_name ? `${ci.name} (${ci.type_name})` : ci.name

  if (!itemId) return <div className="error">{t('cmdbRelationships.noItemId')}</div>

  const options = (ciItems || []).filter(ci => ci.id !== itemId)
  const busy = createMutation.isPending || updateMutation.isPending

  return (
    <div style={{ padding: '1.5rem' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1.5rem' }}>
        <div>
          <h2 style={{ margin: 0 }}>{t('cmdbRelationships.title')}</h2>
          <p style={{ color: '#666', margin: '0.25rem 0 0' }}>
            <Link to={`/cmdb/items/${itemId}`}>{t('cmdbRelationships.backToItem')}</Link>
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => (showForm ? closeForm() : openCreateForm())}>
          {showForm ? t('cmdbRelationships.cancel') : t('cmdbRelationships.addRelationship')}
        </button>
      </div>

      {formError && !showForm && !editingRel && (
        <div className="error" style={{ marginBottom: '1rem' }}>{formError}</div>
      )}

      {/* Create form */}
      {showForm && (
        <div className="card" style={{ marginBottom: '1.5rem' }}>
          <div className="card-header">
            <h3 className="card-title">{t('cmdbRelationships.newRelationship')}</h3>
          </div>
          <form style={{ padding: '1rem' }} onSubmit={handleSubmit}>
            {formError && <div className="error" style={{ marginBottom: '1rem' }}>{formError}</div>}
            <div className="form-group">
              <label className="form-label">{t('cmdbRelationships.relationshipType')}</label>
              <select
                className="form-input"
                value={relType}
                onChange={(e) => setRelType(e.target.value)}
              >
                {RELATIONSHIP_TYPES.map(type => (
                  <option key={type} value={type}>{type.replace(/_/g, ' ')}</option>
                ))}
              </select>
            </div>

            <div className="form-group">
              <label className="form-label">{t('cmdbRelationships.targetItem')}</label>
              <select
                className="form-input"
                value={targetId}
                onChange={(e) => setTargetId(e.target.value)}
              >
                <option value="">{t('cmdbRelationships.selectTarget')}</option>
                {options.map(ci => (
                  <option key={ci.id} value={ci.id}>{itemLabel(ci)}</option>
                ))}
              </select>
              {options.length === 0 && (
                <small style={{ color: '#7f8c8d' }}>{t('cmdbRelationships.noTargets')}</small>
              )}
            </div>

            <div className="form-group">
              <label className="form-label">{t('cmdbRelationships.descriptionLabel')}</label>
              <textarea
                className="form-textarea"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder={t('cmdbRelationships.descriptionPlaceholder')}
                rows={2}
              />
            </div>

            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button
                type="submit"
                className="btn btn-primary"
                disabled={busy || (!editingRel && !targetId)}
              >
                {busy ? t('cmdbRelationships.creating') : t('cmdbRelationships.createRelationship')}
              </button>
              <button type="button" className="btn btn-secondary" onClick={closeForm}>
                {t('cmdbRelationships.cancel')}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Edit form */}
      {editingRel && (
        <div className="card" style={{ marginBottom: '1.5rem' }}>
          <div className="card-header">
            <h3 className="card-title">{t('cmdbRelationships.editRelationship')}</h3>
          </div>
          <form style={{ padding: '1rem' }} onSubmit={handleSubmit}>
            {formError && <div className="error" style={{ marginBottom: '1rem' }}>{formError}</div>}
            <p style={{ marginTop: 0, color: '#666' }}>
              {editingRel.source_name || `CI #${editingRel.source_ci_id}`}
              {' → '}
              {editingRel.target_name || `CI #${editingRel.target_ci_id}`}
            </p>
            <div className="form-group">
              <label className="form-label">{t('cmdbRelationships.relationshipType')}</label>
              <select
                className="form-input"
                value={relType}
                onChange={(e) => setRelType(e.target.value)}
              >
                {RELATIONSHIP_TYPES.map(type => (
                  <option key={type} value={type}>{type.replace(/_/g, ' ')}</option>
                ))}
              </select>
            </div>
            <div className="form-group">
              <label className="form-label">{t('cmdbRelationships.descriptionLabel')}</label>
              <textarea
                className="form-textarea"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder={t('cmdbRelationships.descriptionPlaceholder')}
                rows={2}
              />
            </div>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy ? t('cmdbRelationships.saving') : t('cmdbRelationships.save')}
              </button>
              <button type="button" className="btn btn-secondary" onClick={closeForm}>
                {t('cmdbRelationships.cancel')}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Relationships list */}
      {isLoading ? (
        <div className="loading">{t('cmdbRelationships.loading')}</div>
      ) : relationships && relationships.length > 0 ? (
        <div style={{ display: 'grid', gap: '0.75rem' }}>
          {relationships.map(rel => (
            <div key={rel.id} className="card" style={{ borderLeft: `4px solid ${rel.is_active ? '#28a745' : '#dc3545'}` }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.75rem' }}>
                <div>
                  <div style={{ fontWeight: 600, marginBottom: '0.25rem' }}>
                    <span className="badge badge-secondary" style={{ marginRight: '0.5rem' }}>
                      {rel.source_ci_id === itemId ? t('cmdbRelationships.outgoing') : t('cmdbRelationships.incoming')}
                    </span>
                    {rel.source_ci_id === itemId ? (
                      <>
                        {rel.source_name || `CI #${rel.source_ci_id}`}
                        <span style={{ color: '#666', margin: '0 0.5rem' }}>
                          &#8594; {rel.relationship_type.replace(/_/g, ' ')} &#8594;
                        </span>
                        {rel.target_name || `CI #${rel.target_ci_id}`}
                        {rel.target_type_name && (
                          <span style={{ color: '#95a5a6', fontSize: '0.85rem', marginLeft: '0.35rem' }}>
                            ({rel.target_type_name})
                          </span>
                        )}
                      </>
                    ) : (
                      <>
                        <Link to={`/cmdb/items/${rel.source_ci_id}`} style={{ color: '#007bff' }}>
                          {rel.source_name || `CI #${rel.source_ci_id}`}
                        </Link>
                        {rel.source_type_name && (
                          <span style={{ color: '#95a5a6', fontSize: '0.85rem', marginLeft: '0.35rem' }}>
                            ({rel.source_type_name})
                          </span>
                        )}
                        <span style={{ color: '#666', margin: '0 0.5rem' }}>
                          &#8594; {rel.relationship_type.replace(/_/g, ' ')} &#8594;
                        </span>
                        {rel.target_name || `CI #${rel.target_ci_id}`}
                      </>
                    )}
                  </div>
                  {rel.description && (
                    <div style={{ fontSize: '0.85rem', color: '#666' }}>{rel.description}</div>
                  )}
                </div>
                <div style={{ display: 'flex', gap: '0.4rem' }}>
                  <button className="btn btn-sm btn-secondary" onClick={() => openEditForm(rel)}>
                    {t('cmdbRelationships.edit')}
                  </button>
                  <button
                    className="btn btn-sm btn-danger"
                    onClick={async () => {
                      if (await confirmDialog(t('cmdbRelationships.deleteConfirm'))) {
                        deleteMutation.mutate(rel.id)
                      }
                    }}
                    disabled={deleteMutation.isPending}
                  >
                    {t('cmdbRelationships.delete')}
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div style={{ textAlign: 'center', padding: '2rem', color: '#666' }}>
          {t('cmdbRelationships.empty')}
        </div>
      )}
    </div>
  )
}
