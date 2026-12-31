/**
 * User Role Manager — Assign roles to users via admin interface.
 */
import React, { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import api, { privacyApi } from '../services/api'
import { confirmDialog } from '../components/AppDialogs'
import { useTranslation } from '../i18n'


interface User {
  id: number
  username: string
  email: string
  full_name: string
  roles: string[]
  is_active: boolean
}

interface Role {
  id: number
  name: string
  description: string
}

export const UserRoleManager: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [selectedUserId, setSelectedUserId] = useState<number | null>(null)
  const [selectedRoles, setSelectedRoles] = useState<string[]>([])
  const [message, setMessage] = useState('')
  const [isError, setIsError] = useState(false)

  const { data: usersData } = useQuery({
    queryKey: ['users'],
    queryFn: async () => {
      const res = await api.get(`/auth/users`)
      return res.data as User[]
    }
  })

  const { data: rolesData } = useQuery({
    queryKey: ['roles'],
    queryFn: async () => {
      const res = await api.get(`/admin/roles/`)
      return res.data.items as Role[]
    }
  })

  const updateRolesMutation = useMutation({
    mutationFn: async ({ userId, roles }: { userId: number; roles: string[] }) => {
      return await api.put(
        `/auth/users/${userId}`,
        null,
        {
          params: { roles: JSON.stringify(roles) },
        }
      )
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['users'] })
      setIsError(false)
      setMessage(t('userRoles.updated'))
      setTimeout(() => setMessage(''), 3000)
    },
    onError: (err: any) => {
      setIsError(true)
      setMessage(err.response?.data?.detail || t('userRoles.updateFailed'))
      setTimeout(() => setMessage(''), 5000)
    }
  })

  const handleRoleToggle = (role: string) => {
    if (selectedRoles.includes(role)) {
      setSelectedRoles(selectedRoles.filter(r => r !== role))
    } else {
      setSelectedRoles([...selectedRoles, role])
    }
  }

  const handleSave = () => {
    if (!selectedUserId || selectedRoles.length === 0) return
    updateRolesMutation.mutate({ userId: selectedUserId, roles: selectedRoles })
  }

  const showError = (err: any, fallback: string) => {
    setIsError(true)
    setMessage(err?.response?.data?.detail || fallback)
    setTimeout(() => setMessage(''), 5000)
  }

  const exportMutation = useMutation({
    mutationFn: (userId: number) => privacyApi.exportUserData(userId),
    onSuccess: (res, userId) => {
      const url = window.URL.createObjectURL(new Blob([res.data]))
      const a = document.createElement('a')
      a.href = url
      a.download = `user_${userId}_gdpr_export.json`
      document.body.appendChild(a)
      a.click()
      a.remove()
      window.URL.revokeObjectURL(url)
      setIsError(false)
      setMessage(t('userRoles.privacyExportSuccess'))
      setTimeout(() => setMessage(''), 3000)
    },
    onError: (err: any) => showError(err, t('userRoles.privacyExportFailed')),
  })

  const eraseMutation = useMutation({
    mutationFn: (userId: number) => privacyApi.eraseUserData(userId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['users'] })
      setSelectedUserId(null)
      setSelectedRoles([])
      setIsError(false)
      setMessage(t('userRoles.privacyEraseSuccess'))
      setTimeout(() => setMessage(''), 3000)
    },
    onError: (err: any) => showError(err, t('userRoles.privacyEraseFailed')),
  })

  const selectedUser = usersData?.find(user => user.id === selectedUserId)

  const handleErase = async () => {
    if (!selectedUser) return
    const ok = await confirmDialog(t('userRoles.privacyEraseConfirm', { username: selectedUser.username }))
    if (ok) eraseMutation.mutate(selectedUser.id)
  }

  const allRoles = ['admin', 'developer', 'staff', 'user', 'cmdb_manager']

  return (
    <div style={{ padding: '1.5rem' }}>
      <h2 style={{ marginBottom: '1.5rem' }}>{t('userRoles.title')}</h2>

      {message && (
        <div style={{
          padding: '0.75rem',
          borderRadius: '4px',
          marginBottom: '1rem',
          backgroundColor: isError ? '#f8d7da' : '#d4edda',
          color: isError ? '#721c24' : '#155724'
        }}>
          {message}
        </div>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '2rem' }}>
        {/* User List */}
        <div>
          <h3 style={{ marginBottom: '1rem' }}>{t('userRoles.users')}</h3>
          <div style={{ maxHeight: '500px', overflow: 'auto' }}>
            {usersData?.map(user => (
              <div
                key={user.id}
                style={{
                  padding: '0.75rem',
                  marginBottom: '0.5rem',
                  backgroundColor: selectedUserId === user.id ? '#e3f2fd' : '#fff',
                  border: '1px solid #ddd',
                  borderRadius: '4px',
                  cursor: 'pointer'
                }}
                onClick={() => {
                  setSelectedUserId(user.id)
                  setSelectedRoles(user.roles || [])
                }}
              >
                <div style={{ fontWeight: 600 }}>{user.full_name || user.username}</div>
                <div style={{ fontSize: '0.85rem', color: '#666' }}>{user.email}</div>
                <div style={{ fontSize: '0.75rem', color: '#999' }}>
                  {t('userRoles.rolesLabel', { roles: (user.roles || []).join(', ') || t('userRoles.none') })}
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Role Assignment */}
        <div>
          <h3 style={{ marginBottom: '1rem' }}>
            {selectedUserId ? t('userRoles.assignTo', { id: selectedUserId }) : t('userRoles.selectUser')}
          </h3>

          {selectedUserId && (
            <>
              <div style={{ marginBottom: '1rem' }}>
                <label style={{ display: 'block', marginBottom: '0.5rem', fontWeight: 600 }}>
                  {t('userRoles.availableRoles')}
                </label>
                {allRoles.map(role => (
                  <label key={role} style={{ display: 'block', marginBottom: '0.25rem' }}>
                    <input
                      type="checkbox"
                      checked={selectedRoles.includes(role)}
                      onChange={() => handleRoleToggle(role)}
                      style={{ marginRight: '0.5rem' }}
                    />
                    {role}
                  </label>
                ))}
              </div>

              {rolesData && rolesData.length > 0 && (
                <div style={{ marginBottom: '1rem' }}>
                  <label style={{ display: 'block', marginBottom: '0.5rem', fontWeight: 600 }}>
                    {t('userRoles.customRoles')}
                  </label>
                  {rolesData.map(role => (
                    <label key={role.id} style={{ display: 'block', marginBottom: '0.25rem' }}>
                      <input
                        type="checkbox"
                        checked={selectedRoles.includes(role.name)}
                        onChange={() => handleRoleToggle(role.name)}
                        style={{ marginRight: '0.5rem' }}
                      />
                      {role.name} {role.description && <small>({role.description})</small>}
                    </label>
                  ))}
                </div>
              )}

              <button
                className="btn btn-primary"
                onClick={handleSave}
                disabled={updateRolesMutation.isPending || selectedRoles.length === 0}
              >
                {updateRolesMutation.isPending ? t('userRoles.saving') : t('userRoles.save')}
              </button>

              <div className="card" style={{ marginTop: '1.5rem' }}>
                <h4 style={{ marginTop: 0, marginBottom: '0.5rem' }}>{t('userRoles.privacyTitle')}</h4>
                <p style={{ color: '#7f8c8d', marginTop: 0 }}>{t('userRoles.privacyIntro')}</p>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => exportMutation.mutate(selectedUserId)}
                  disabled={exportMutation.isPending || eraseMutation.isPending}
                >
                  {exportMutation.isPending ? t('userRoles.exporting') : t('userRoles.exportData')}
                </button>
                <button
                  type="button"
                  className="btn btn-danger"
                  style={{ marginLeft: '0.5rem' }}
                  onClick={() => { void handleErase() }}
                  disabled={eraseMutation.isPending || exportMutation.isPending}
                >
                  {eraseMutation.isPending ? t('userRoles.erasing') : t('userRoles.eraseUser')}
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  )
}
