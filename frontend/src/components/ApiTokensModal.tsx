import React, { useState } from 'react'
import { confirmDialog } from './AppDialogs'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { authApi } from '../services/api'
import { listItems } from '../utils/listItems'
import { useTranslation } from '../i18n'

interface ApiToken {
  id: number
  user_id: number
  name: string
  permissions: string[]
  workflow_ids: number[]
  is_active: boolean
  is_expired: boolean
  expires_at: string | null
  last_used_at: string | null
  created_at: string | null
}

interface Props {
  userId: number
  username: string
  onClose: () => void
}

const PERMISSIONS = [
  'cmdb_read',
  'cmdb_write',
  'cmdb_all',
  'workflow_trigger',
] as const

const PERMISSION_KEYS: Record<string, string> = {
  cmdb_read: 'apiTokens.permCmdbRead',
  cmdb_write: 'apiTokens.permCmdbWrite',
  cmdb_all: 'apiTokens.permCmdbAll',
  workflow_trigger: 'apiTokens.permWorkflowTrigger',
}

export const ApiTokensModal: React.FC<Props> = ({ userId, username, onClose }) => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [permissions, setPermissions] = useState<string[]>(['cmdb_read'])
  const [workflowIdsInput, setWorkflowIdsInput] = useState('')
  const [createdToken, setCreatedToken] = useState<string | null>(null)
  const [formError, setFormError] = useState('')
  const dialogRef = useDialogA11y(onClose)

  const { data: tokens, isLoading, error: loadError } = useQuery({
    queryKey: ['api-tokens', userId],
    queryFn: async () => {
      const res = await authApi.listApiTokens(userId)
      return listItems<ApiToken>(res.data)
    },
  })

  const parseWorkflowIds = (): number[] => {
    const parts = workflowIdsInput.split(/[\s,]+/).map((p) => p.trim()).filter(Boolean)
    const ids: number[] = []
    for (const part of parts) {
      const value = Number(part)
      if (!Number.isInteger(value) || value <= 0) return []
      ids.push(value)
    }
    return Array.from(new Set(ids))
  }

  const createMutation = useMutation({
    mutationFn: (scope: number[]) => authApi.createApiToken(userId, name.trim(), permissions, scope),
    onSuccess: (res) => {
      setCreatedToken(res.data.token)
      setName('')
      setPermissions(['cmdb_read'])
      setWorkflowIdsInput('')
      setFormError('')
      queryClient.invalidateQueries({ queryKey: ['api-tokens', userId] })
    },
    onError: (err: any) => {
      setFormError(err.response?.data?.detail || t('apiTokens.createFailed'))
    },
  })

  const revokeMutation = useMutation({
    mutationFn: (tokenId: number) => authApi.revokeApiToken(userId, tokenId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['api-tokens', userId] })
    },
    onError: (err: any) => {
      setFormError(err.response?.data?.detail || t('apiTokens.revokeFailed'))
    },
  })

  const togglePermission = (perm: string) => {
    setPermissions(prev =>
      prev.includes(perm) ? prev.filter(p => p !== perm) : [...prev, perm]
    )
  }

  const handleCreate = (e: React.FormEvent) => {
    e.preventDefault()
    if (!name.trim()) {
      setFormError(t('apiTokens.needName'))
      return
    }
    if (permissions.length === 0) {
      setFormError(t('apiTokens.needPermission'))
      return
    }
    if (workflowIdsInput.trim() && parseWorkflowIds().length === 0) {
      setFormError(t('apiTokens.workflowIdsInvalid'))
      return
    }
    createMutation.mutate(parseWorkflowIds())
  }

  const tokenStatus = (tok: ApiToken) => {
    if (!tok.is_active) return <span className="badge badge-danger">{t('apiTokens.revoked')}</span>
    if (tok.is_expired) return <span className="badge badge-warning">{t('apiTokens.expired')}</span>
    return <span className="badge badge-success">{t('apiTokens.active')}</span>
  }

  return (
    <div style={{
      position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
      background: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center',
      justifyContent: 'center', zIndex: 1000,
    }}>
      <div ref={dialogRef} style={{
        background: 'var(--surface)', borderRadius: '8px', padding: '2rem',
        maxWidth: '820px', width: '92%', maxHeight: '90vh', overflow: 'auto',
      }}>
        <h3 style={{ marginTop: 0 }}>{t('apiTokens.title', { username })}</h3>

        {formError && <div className="error" style={{ marginBottom: '1rem' }}>{formError}</div>}

        {isLoading && <div className="loading">{t('apiTokens.loading')}</div>}
        {loadError && <div className="error">{t('apiTokens.loadFailed')}</div>}

        {!isLoading && !loadError && (tokens || []).length === 0 && (
          <p style={{ color: '#7f8c8d' }}>{t('apiTokens.empty')}</p>
        )}

        {!isLoading && !loadError && (tokens || []).length > 0 && (
          <table className="table">
            <thead>
              <tr>
                <th>{t('apiTokens.colName')}</th>
                <th>{t('apiTokens.colPermissions')}</th>
                <th>{t('apiTokens.colWorkflows')}</th>
                <th>{t('apiTokens.colStatus')}</th>
                <th>{t('apiTokens.colCreated')}</th>
                <th>{t('apiTokens.colExpires')}</th>
                <th>{t('apiTokens.colLastUsed')}</th>
                <th>{t('apiTokens.colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {(tokens || []).map(tok => (
                <tr key={tok.id}>
                  <td>{tok.name}</td>
                  <td>
                    {tok.permissions.map(p => (
                      <span key={p} className="badge badge-secondary" style={{ marginRight: '0.25rem' }}>{p}</span>
                    ))}
                  </td>
                  <td>{(tok.workflow_ids || []).length > 0 ? tok.workflow_ids.join(', ') : '—'}</td>
                  <td>{tokenStatus(tok)}</td>
                  <td>{tok.created_at ? new Date(tok.created_at).toLocaleString() : t('apiTokens.never')}</td>
                  <td>{tok.expires_at ? new Date(tok.expires_at).toLocaleString() : t('apiTokens.never')}</td>
                  <td>{tok.last_used_at ? new Date(tok.last_used_at).toLocaleString() : t('apiTokens.never')}</td>
                  <td>
                    {tok.is_active && (
                      <button
                        className="btn btn-sm btn-danger"
                        disabled={revokeMutation.isPending}
                        onClick={async () => {
                          if (await confirmDialog(t('apiTokens.revokeConfirm', { name: tok.name }))) {
                            revokeMutation.mutate(tok.id)
                          }
                        }}
                      >
                        {t('apiTokens.revoke')}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {createdToken && (
          <div style={{
            background: '#fef9e7', border: '1px solid #f39c12', borderRadius: '6px',
            padding: '1rem', marginTop: '1rem',
          }}>
            <strong>{t('apiTokens.newTokenTitle')}</strong>
            <p style={{ margin: '0.5rem 0' }}>{t('apiTokens.newTokenHint')}</p>
            <code style={{ display: 'block', wordBreak: 'break-all', userSelect: 'all' }}>{createdToken}</code>
          </div>
        )}

        <form onSubmit={handleCreate} style={{ marginTop: '1.5rem' }}>
          <h4 style={{ marginTop: 0 }}>{t('apiTokens.createTitle')}</h4>
          <div className="form-group">
            <label className="form-label">{t('apiTokens.nameLabel')}</label>
            <input
              type="text"
              className="form-input"
              value={name}
              placeholder={t('apiTokens.namePlaceholder')}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <div className="form-group">
            <label className="form-label" htmlFor="api-token-workflow-ids">{t('apiTokens.workflowIdsLabel')}</label>
            <input
              id="api-token-workflow-ids"
              type="text"
              className="form-input"
              value={workflowIdsInput}
              placeholder={t('apiTokens.workflowIdsPlaceholder')}
              onChange={(e) => setWorkflowIdsInput(e.target.value)}
            />
            <small style={{ color: '#7f8c8d' }}>{t('apiTokens.workflowIdsHint')}</small>
          </div>
          <div className="form-group">
            <label className="form-label">{t('apiTokens.permissionsLabel')}</label>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.75rem' }}>
              {PERMISSIONS.map(perm => (
                <label key={perm} style={{ display: 'flex', alignItems: 'center', gap: '0.35rem', cursor: 'pointer' }}>
                  <input
                    type="checkbox"
                    checked={permissions.includes(perm)}
                    onChange={() => togglePermission(perm)}
                  />
                  {t(PERMISSION_KEYS[perm])}
                </label>
              ))}
            </div>
          </div>
          <div style={{ display: 'flex', gap: '0.5rem', justifyContent: 'flex-end' }}>
            <button type="submit" className="btn btn-primary" disabled={createMutation.isPending}>
              {createMutation.isPending ? t('apiTokens.creating') : t('apiTokens.create')}
            </button>
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              {t('apiTokens.close')}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
