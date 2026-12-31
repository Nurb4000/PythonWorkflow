import React, { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { confirmDialog } from '../components/AppDialogs'
import { credentialApi } from '../services/api'
import { useTranslation } from '../i18n'

interface CredentialRow {
  id: number
  name: string
  description: string
  auth_type: string
  username: string
  header_name: string
  token_url?: string
  client_id?: string
  scope?: string
  has_secret: boolean
  created_at: string | null
  updated_at: string | null
  last_rotated_at: string | null
}

const EMPTY_FORM = {
  name: '',
  description: '',
  auth_type: 'bearer',
  username: '',
  header_name: '',
  token_url: '',
  client_id: '',
  scope: '',
  secret: '',
}

type CredentialForm = typeof EMPTY_FORM

const errorText = (err: any, fallback: string) =>
  err?.response?.data?.detail || fallback

export const CredentialsPage: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [form, setForm] = useState<CredentialForm>(EMPTY_FORM)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [rotateTarget, setRotateTarget] = useState<CredentialRow | null>(null)
  const [rotateSecret, setRotateSecret] = useState('')
  const [notice, setNotice] = useState('')
  const [isError, setIsError] = useState(false)

  const showMessage = (text: string, error = false) => {
    setIsError(error)
    setNotice(text)
  }

  const { data: credentials, isLoading } = useQuery({
    queryKey: ['credentials'],
    queryFn: async () => {
      const res = await credentialApi.list()
      return (res.data.items || []) as CredentialRow[]
    },
  })

  const saveMutation = useMutation({
    mutationFn: (data: any) => (
      editingId === null
        ? credentialApi.create(data)
        : credentialApi.update(editingId, data)
    ),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['credentials'] })
      showMessage(res.data?.message || t('credentials.saved'))
      setForm(EMPTY_FORM)
      setEditingId(null)
    },
    onError: (err: any) => showMessage(errorText(err, t('credentials.saveFailed')), true),
  })

  const rotateMutation = useMutation({
    mutationFn: () => credentialApi.rotate(rotateTarget!.id, rotateSecret),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['credentials'] })
      showMessage(res.data?.message || t('credentials.rotated'))
      setRotateTarget(null)
      setRotateSecret('')
    },
    onError: (err: any) => showMessage(errorText(err, t('credentials.rotateFailed')), true),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: number) => credentialApi.delete(id),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ['credentials'] })
      showMessage(res.data?.message || t('credentials.deleted'))
    },
    onError: (err: any) => showMessage(errorText(err, t('credentials.deleteFailed')), true),
  })

  const update = (key: keyof CredentialForm, value: string) =>
    setForm((prev) => ({ ...prev, [key]: value }))

  const startEdit = (cred: CredentialRow) => {
    setEditingId(cred.id)
    setForm({
      name: cred.name,
      description: cred.description || '',
      auth_type: cred.auth_type || 'bearer',
      username: cred.username || '',
      header_name: cred.header_name || '',
      token_url: cred.token_url || '',
      client_id: cred.client_id || '',
      scope: cred.scope || '',
      secret: '',
    })
    setRotateTarget(null)
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const payload: Record<string, any> = {
      name: form.name,
      description: form.description,
      auth_type: form.auth_type,
    }
    if (form.auth_type === 'basic') payload.username = form.username
    if (form.auth_type === 'api_key') payload.header_name = form.header_name
    if (form.auth_type === 'oauth2') {
      payload.token_url = form.token_url
      payload.client_id = form.client_id
      payload.scope = form.scope
    }
    if (form.secret !== '') payload.secret = form.secret
    saveMutation.mutate(payload)
  }

  const handleRotate = async () => {
    if (!rotateTarget) return
    if (rotateSecret.trim() === '') {
      showMessage(t('credentials.rotateSecretRequired'), true)
      return
    }
    const ok = await confirmDialog(t('credentials.rotateConfirm', { name: rotateTarget.name }))
    if (ok) rotateMutation.mutate()
  }

  const handleDelete = async (cred: CredentialRow) => {
    const ok = await confirmDialog(t('credentials.deleteConfirm', { name: cred.name }))
    if (ok) deleteMutation.mutate(cred.id)
  }

  const secretLabel = form.auth_type === 'oauth2'
    ? (editingId === null ? t('credentials.clientSecret') : t('credentials.newClientSecretOptional'))
    : (editingId === null ? t('credentials.secret') : t('credentials.newSecretOptional'))

  return (
    <div style={{ padding: '1.5rem' }}>
      <h2 style={{ marginBottom: '0.5rem' }}>{t('credentials.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: 0 }}>{t('credentials.intro')}</p>

      {notice && (
        <div style={{
          padding: '0.75rem', borderRadius: '4px', marginBottom: '1rem',
          backgroundColor: isError ? '#f8d7da' : '#d4edda',
          color: isError ? '#721c24' : '#155724',
        }}>
          {notice}
        </div>
      )}

      <div className="card" style={{ marginBottom: '1rem' }}>
        <h3 className="card-title">
          {editingId === null ? t('credentials.createTitle') : t('credentials.editTitle')}
        </h3>
        <form onSubmit={handleSubmit}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '0.75rem' }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('credentials.name')}</span>
              <input
                type="text" className="form-input" aria-label={t('credentials.name')}
                value={form.name} onChange={(e) => update('name', e.target.value)}
                placeholder="billing-api"
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('credentials.authType')}</span>
              <select
                className="form-select" aria-label={t('credentials.authType')}
                value={form.auth_type} onChange={(e) => update('auth_type', e.target.value)}
              >
                <option value="bearer">{t('credentials.typeBearer')}</option>
                <option value="basic">{t('credentials.typeBasic')}</option>
                <option value="api_key">{t('credentials.typeApiKey')}</option>
                <option value="oauth2">{t('credentials.typeOAuth2')}</option>
              </select>
            </label>
            {form.auth_type === 'basic' && (
              <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
                <span>{t('credentials.username')}</span>
                <input
                  type="text" className="form-input" aria-label={t('credentials.username')}
                  value={form.username} onChange={(e) => update('username', e.target.value)}
                />
              </label>
            )}
            {form.auth_type === 'api_key' && (
              <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
                <span>{t('credentials.headerName')}</span>
                <input
                  type="text" className="form-input" aria-label={t('credentials.headerName')}
                  placeholder="X-API-Key"
                  value={form.header_name} onChange={(e) => update('header_name', e.target.value)}
                />
              </label>
            )}
            {form.auth_type === 'oauth2' && (
              <>
                <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
                  <span>{t('credentials.tokenUrl')}</span>
                  <input
                    type="url" className="form-input" aria-label={t('credentials.tokenUrl')}
                    placeholder="https://auth.example.com/oauth/token"
                    value={form.token_url} onChange={(e) => update('token_url', e.target.value)}
                  />
                </label>
                <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
                  <span>{t('credentials.clientId')}</span>
                  <input
                    type="text" className="form-input" aria-label={t('credentials.clientId')}
                    value={form.client_id} onChange={(e) => update('client_id', e.target.value)}
                  />
                </label>
                <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
                  <span>{t('credentials.scope')}</span>
                  <input
                    type="text" className="form-input" aria-label={t('credentials.scope')}
                    placeholder="read:orders"
                    value={form.scope} onChange={(e) => update('scope', e.target.value)}
                  />
                </label>
              </>
            )}
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('credentials.description')}</span>
              <input
                type="text" className="form-input" aria-label={t('credentials.description')}
                value={form.description} onChange={(e) => update('description', e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{secretLabel}</span>
              <input
                type="password" className="form-input"
                aria-label={secretLabel}
                value={form.secret} onChange={(e) => update('secret', e.target.value)}
                autoComplete="new-password"
              />
            </label>
          </div>
          <div style={{ marginTop: '0.75rem', display: 'flex', gap: '0.5rem' }}>
            <button type="submit" className="btn btn-primary" disabled={saveMutation.isPending}>
              {saveMutation.isPending ? t('credentials.saving') : t('credentials.save')}
            </button>
            <button
              type="button" className="btn btn-secondary"
              onClick={() => { setForm(EMPTY_FORM); setEditingId(null) }}
            >
              {t('credentials.reset')}
            </button>
          </div>
        </form>
      </div>

      {rotateTarget && (
        <div className="card" style={{ marginBottom: '1rem' }}>
          <h3 className="card-title">{t('credentials.rotateTitle', { name: rotateTarget.name })}</h3>
          <div style={{ display: 'flex', gap: '0.75rem', alignItems: 'flex-end', flexWrap: 'wrap' }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('credentials.newSecret')}</span>
              <input
                type="password" className="form-input" aria-label={t('credentials.newSecret')}
                value={rotateSecret} onChange={(e) => setRotateSecret(e.target.value)}
                autoComplete="new-password"
              />
            </label>
            <button
              type="button" className="btn btn-primary"
              onClick={() => { void handleRotate() }} disabled={rotateMutation.isPending}
            >
              {rotateMutation.isPending ? t('credentials.rotating') : t('credentials.confirmRotation')}
            </button>
            <button
              type="button" className="btn btn-secondary"
              onClick={() => { setRotateTarget(null); setRotateSecret('') }}
            >
              {t('credentials.cancel')}
            </button>
          </div>
        </div>
      )}

      <div className="card">
        <h3 className="card-title">{t('credentials.listTitle')}</h3>
        {isLoading ? (
          <p>{t('credentials.loading')}</p>
        ) : !credentials || credentials.length === 0 ? (
          <p style={{ color: '#7f8c8d' }}>{t('credentials.empty')}</p>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>{t('credentials.colName')}</th>
                  <th>{t('credentials.colAuth')}</th>
                  <th>{t('credentials.colDetails')}</th>
                  <th>{t('credentials.colDescription')}</th>
                  <th>{t('credentials.colLastRotated')}</th>
                  <th>{t('credentials.colUpdated')}</th>
                  <th>{t('credentials.colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {credentials.map((cred) => (
                  <tr key={cred.id}>
                    <td><code>{cred.name}</code></td>
                    <td>{cred.auth_type}</td>
                    <td>
                      {cred.auth_type === 'basic' && (cred.username || '-')}
                      {cred.auth_type === 'api_key' && (cred.header_name || 'X-API-Key')}
                      {cred.auth_type === 'bearer' && '—'}
                      {cred.auth_type === 'oauth2' && (
                        cred.client_id ? `${cred.client_id} → ${cred.token_url || ''}` : '—'
                      )}
                    </td>
                    <td>{cred.description || '-'}</td>
                    <td>{cred.last_rotated_at ? new Date(cred.last_rotated_at).toLocaleString() : t('credentials.never')}</td>
                    <td>{cred.updated_at ? new Date(cred.updated_at).toLocaleString() : '-'}</td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      <button
                        type="button" className="btn btn-sm btn-secondary"
                        onClick={() => startEdit(cred)}
                      >
                        {t('credentials.edit')}
                      </button>
                      <button
                        type="button" className="btn btn-sm btn-secondary" style={{ marginLeft: '0.25rem' }}
                        onClick={() => { setRotateTarget(cred); setRotateSecret('') }}
                      >
                        {t('credentials.rotate')}
                      </button>
                      <button
                        type="button" className="btn btn-sm btn-danger" style={{ marginLeft: '0.25rem' }}
                        onClick={() => { void handleDelete(cred) }}
                      >
                        {t('credentials.delete')}
                      </button>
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
