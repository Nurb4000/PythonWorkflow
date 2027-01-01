import React, { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import api from '../services/api'
import { confirmDialog } from '../components/AppDialogs'
import { useTranslation } from '../i18n'

interface EmailTemplateRow {
  id: number
  name: string
  description: string
  subject: string
  body: string
  is_active: boolean
}

interface RecipientGroupRow {
  id: number
  name: string
  description: string
  emails: string[]
  is_active: boolean
}

const emptyTemplate = { id: 0, name: '', description: '', subject: '', body: '', is_active: true }
const emptyGroup = { id: 0, name: '', description: '', emails: '', is_active: true }

const errText = (err: any, fallback: string) =>
  err?.response?.data?.detail || err?.message || fallback

export const EmailTemplatesPage: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<'templates' | 'groups'>('templates')
  const [templateForm, setTemplateForm] = useState(emptyTemplate)
  const [groupForm, setGroupForm] = useState(emptyGroup)
  const [notice, setNotice] = useState('')
  const [isError, setIsError] = useState(false)

  const showMessage = (text: string, error = false) => {
    setIsError(error)
    setNotice(text)
  }

  const templatesQuery = useQuery({
    queryKey: ['email-templates'],
    queryFn: async () => {
      const res = await api.get('/email-templates', { params: { page_size: 200 } })
      return (res.data.items || []) as EmailTemplateRow[]
    },
  })

  const groupsQuery = useQuery({
    queryKey: ['recipient-groups'],
    queryFn: async () => {
      const res = await api.get('/recipient-groups', { params: { page_size: 200 } })
      return (res.data.items || []) as RecipientGroupRow[]
    },
  })

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['email-templates'] })
    queryClient.invalidateQueries({ queryKey: ['recipient-groups'] })
  }

  const saveTemplate = useMutation({
    mutationFn: async () => {
      const payload = {
        name: templateForm.name,
        description: templateForm.description,
        subject: templateForm.subject,
        body: templateForm.body,
        is_active: templateForm.is_active,
      }
      if (templateForm.id) return api.put(`/email-templates/${templateForm.id}`, payload)
      return api.post('/email-templates', payload)
    },
    onSuccess: () => {
      setTemplateForm(emptyTemplate)
      invalidate()
      showMessage(t('emailTemplates.saved'))
    },
    onError: (err: any) => showMessage(errText(err, t('emailTemplates.saveFailed')), true),
  })

  const deleteTemplate = useMutation({
    mutationFn: (id: number) => api.delete(`/email-templates/${id}`),
    onSuccess: () => {
      invalidate()
      showMessage(t('emailTemplates.deactivated'))
    },
    onError: (err: any) => showMessage(errText(err, t('emailTemplates.deleteFailed')), true),
  })

  const saveGroup = useMutation({
    mutationFn: async () => {
      const payload = {
        name: groupForm.name,
        description: groupForm.description,
        emails: groupForm.emails,
        is_active: groupForm.is_active,
      }
      if (groupForm.id) return api.put(`/recipient-groups/${groupForm.id}`, payload)
      return api.post('/recipient-groups', payload)
    },
    onSuccess: () => {
      setGroupForm(emptyGroup)
      invalidate()
      showMessage(t('emailTemplates.saved'))
    },
    onError: (err: any) => showMessage(errText(err, t('emailTemplates.saveFailed')), true),
  })

  const deleteGroup = useMutation({
    mutationFn: (id: number) => api.delete(`/recipient-groups/${id}`),
    onSuccess: () => {
      invalidate()
      showMessage(t('emailTemplates.deactivated'))
    },
    onError: (err: any) => showMessage(errText(err, t('emailTemplates.deleteFailed')), true),
  })

  const submitTemplate = (e: React.FormEvent) => {
    e.preventDefault()
    if (!templateForm.name.trim() || !templateForm.subject.trim() || !templateForm.body.trim()) {
      showMessage(t('emailTemplates.requiredFields'), true)
      return
    }
    saveTemplate.mutate()
  }

  const submitGroup = (e: React.FormEvent) => {
    e.preventDefault()
    if (!groupForm.name.trim() || !groupForm.emails.trim()) {
      showMessage(t('emailTemplates.requiredFields'), true)
      return
    }
    saveGroup.mutate()
  }

  const confirmDeleteTemplate = async (row: EmailTemplateRow) => {
    if (await confirmDialog(t('emailTemplates.confirmDeactivate', { name: row.name }))) {
      deleteTemplate.mutate(row.id)
    }
  }

  const confirmDeleteGroup = async (row: RecipientGroupRow) => {
    if (await confirmDialog(t('emailTemplates.confirmDeactivate', { name: row.name }))) {
      deleteGroup.mutate(row.id)
    }
  }

  return (
    <div className="page-container">
      <h2>{t('emailTemplates.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>{t('emailTemplates.subtitle')}</p>

      <div className="nav-tabs" style={{ marginBottom: '1rem' }}>
        <button className={`nav-tab ${tab === 'templates' ? 'active' : ''}`} onClick={() => setTab('templates')}>
          {t('emailTemplates.tabTemplates')}
        </button>
        <button className={`nav-tab ${tab === 'groups' ? 'active' : ''}`} onClick={() => setTab('groups')}>
          {t('emailTemplates.tabGroups')}
        </button>
      </div>

      {notice && <div style={{ marginBottom: '1rem', padding: '0.75rem', borderRadius: '6px', background: isError ? '#fdecea' : '#eafaf1', color: isError ? '#a93226' : '#1e8449' }}>{notice}</div>}

      {tab === 'templates' ? (
        <>
          <div className="card" style={{ marginBottom: '1rem' }}>
            <h3 className="card-title">{templateForm.id ? t('emailTemplates.editTemplate') : t('emailTemplates.newTemplate')}</h3>
            <form onSubmit={submitTemplate}>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: '0.75rem' }}>
                <div className="form-group">
                  <label className="form-label">{t('emailTemplates.name')}</label>
                  <input className="form-input" value={templateForm.name}
                    onChange={(e) => setTemplateForm((p) => ({ ...p, name: e.target.value }))} />
                </div>
                <div className="form-group">
                  <label className="form-label">{t('emailTemplates.description')}</label>
                  <input className="form-input" value={templateForm.description}
                    onChange={(e) => setTemplateForm((p) => ({ ...p, description: e.target.value }))} />
                </div>
              </div>
              <div className="form-group">
                <label className="form-label">{t('emailTemplates.subject')}</label>
                <input className="form-input" value={templateForm.subject}
                  onChange={(e) => setTemplateForm((p) => ({ ...p, subject: e.target.value }))} />
              </div>
              <div className="form-group">
                <label className="form-label">{t('emailTemplates.body')}</label>
                <textarea className="form-textarea" rows={5} value={templateForm.body}
                  onChange={(e) => setTemplateForm((p) => ({ ...p, body: e.target.value }))}
                  placeholder={t('emailTemplates.bodyPlaceholder')} />
              </div>
              <label style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginBottom: '0.75rem' }}>
                <input type="checkbox" checked={templateForm.is_active}
                  onChange={(e) => setTemplateForm((p) => ({ ...p, is_active: e.target.checked }))} />
                {t('emailTemplates.active')}
              </label>
              <div style={{ display: 'flex', gap: '0.5rem' }}>
                <button className="btn btn-primary" type="submit" disabled={saveTemplate.isPending}>
                  {templateForm.id ? t('common.save') : t('emailTemplates.create')}
                </button>
                {templateForm.id > 0 && (
                  <button className="btn btn-secondary" type="button" onClick={() => setTemplateForm(emptyTemplate)}>
                    {t('common.cancel')}
                  </button>
                )}
              </div>
            </form>
          </div>

          <div className="card">
            {templatesQuery.isLoading ? <div className="loading">{t('common.loading')}</div> : (
              <div className="table-responsive">
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t('emailTemplates.name')}</th>
                      <th>{t('emailTemplates.subject')}</th>
                      <th>{t('emailTemplates.description')}</th>
                      <th>{t('common.status')}</th>
                      <th>{t('common.actions')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(templatesQuery.data || []).map((row) => (
                      <tr key={row.id}>
                        <td><strong>{row.name}</strong></td>
                        <td>{row.subject}</td>
                        <td>{row.description || '—'}</td>
                        <td><span className={`badge ${row.is_active ? 'badge-success' : 'badge-neutral'}`}>{row.is_active ? t('emailTemplates.active') : t('emailTemplates.inactive')}</span></td>
                        <td>
                          <div style={{ display: 'flex', gap: '0.4rem' }}>
                            <button className="btn btn-sm btn-secondary" onClick={() => setTemplateForm({ ...row })}>{t('common.edit')}</button>
                            {row.is_active && <button className="btn btn-sm btn-danger" onClick={() => confirmDeleteTemplate(row)}>{t('emailTemplates.deactivate')}</button>}
                          </div>
                        </td>
                      </tr>
                    ))}
                    {(templatesQuery.data || []).length === 0 && (
                      <tr><td colSpan={5}>{t('emailTemplates.emptyTemplates')}</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      ) : (
        <>
          <div className="card" style={{ marginBottom: '1rem' }}>
            <h3 className="card-title">{groupForm.id ? t('emailTemplates.editGroup') : t('emailTemplates.newGroup')}</h3>
            <form onSubmit={submitGroup}>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: '0.75rem' }}>
                <div className="form-group">
                  <label className="form-label">{t('emailTemplates.name')}</label>
                  <input className="form-input" value={groupForm.name}
                    onChange={(e) => setGroupForm((p) => ({ ...p, name: e.target.value }))} />
                </div>
                <div className="form-group">
                  <label className="form-label">{t('emailTemplates.description')}</label>
                  <input className="form-input" value={groupForm.description}
                    onChange={(e) => setGroupForm((p) => ({ ...p, description: e.target.value }))} />
                </div>
              </div>
              <div className="form-group">
                <label className="form-label">{t('emailTemplates.emails')}</label>
                <textarea className="form-textarea" rows={3} value={groupForm.emails}
                  onChange={(e) => setGroupForm((p) => ({ ...p, emails: e.target.value }))}
                  placeholder={t('emailTemplates.emailsPlaceholder')} />
              </div>
              <label style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginBottom: '0.75rem' }}>
                <input type="checkbox" checked={groupForm.is_active}
                  onChange={(e) => setGroupForm((p) => ({ ...p, is_active: e.target.checked }))} />
                {t('emailTemplates.active')}
              </label>
              <div style={{ display: 'flex', gap: '0.5rem' }}>
                <button className="btn btn-primary" type="submit" disabled={saveGroup.isPending}>
                  {groupForm.id ? t('common.save') : t('emailTemplates.create')}
                </button>
                {groupForm.id > 0 && (
                  <button className="btn btn-secondary" type="button" onClick={() => setGroupForm(emptyGroup)}>
                    {t('common.cancel')}
                  </button>
                )}
              </div>
            </form>
          </div>

          <div className="card">
            {groupsQuery.isLoading ? <div className="loading">{t('common.loading')}</div> : (
              <div className="table-responsive">
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t('emailTemplates.name')}</th>
                      <th>{t('emailTemplates.emails')}</th>
                      <th>{t('emailTemplates.description')}</th>
                      <th>{t('common.status')}</th>
                      <th>{t('common.actions')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(groupsQuery.data || []).map((row) => (
                      <tr key={row.id}>
                        <td><strong>{row.name}</strong></td>
                        <td>{row.emails.join(', ')}</td>
                        <td>{row.description || '—'}</td>
                        <td><span className={`badge ${row.is_active ? 'badge-success' : 'badge-neutral'}`}>{row.is_active ? t('emailTemplates.active') : t('emailTemplates.inactive')}</span></td>
                        <td>
                          <div style={{ display: 'flex', gap: '0.4rem' }}>
                            <button className="btn btn-sm btn-secondary" onClick={() => setGroupForm({ ...row, emails: row.emails.join('\n') })}>{t('common.edit')}</button>
                            {row.is_active && <button className="btn btn-sm btn-danger" onClick={() => confirmDeleteGroup(row)}>{t('emailTemplates.deactivate')}</button>}
                          </div>
                        </td>
                      </tr>
                    ))}
                    {(groupsQuery.data || []).length === 0 && (
                      <tr><td colSpan={5}>{t('emailTemplates.emptyGroups')}</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}
