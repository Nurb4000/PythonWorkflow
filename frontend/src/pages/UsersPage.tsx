import React, { useState, useEffect, useRef } from 'react'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { authApi } from '../services/api'
import { CustomFieldsEditor } from '../components/CustomFieldsEditor'
import { ApiTokensModal } from '../components/ApiTokensModal'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface User {
  id: number
  username: string
  email: string
  full_name: string
  role: string
  is_active: boolean
  mfa_enabled: boolean
  groups: Array<{id: number, name: string}>
  created_at: string
  last_login: string
  custom_data?: Record<string, any>
}

interface Group {
  id: number
  name: string
  description: string
  group_type: string
  is_active: boolean
  user_count: number
  users: Array<{id: number, username: string}>
  custom_data?: Record<string, any>
}

// Parse a CSV file with a header row into objects. Handles quoted commas and
// doubled quotes; header names are lower-cased with spaces turned into "_".
const parseCsv = (text: string): Array<Record<string, string>> => {
  const lines: string[][] = []
  let field = ''
  let row: string[] = []
  let inQuotes = false
  const input = text.replace(/^\uFEFF/, '')
  for (let i = 0; i < input.length; i++) {
    const ch = input[i]
    if (inQuotes) {
      if (ch === '"') {
        if (input[i + 1] === '"') { field += '"'; i++ } else { inQuotes = false }
      } else {
        field += ch
      }
    } else if (ch === '"') {
      inQuotes = true
    } else if (ch === ',') {
      row.push(field); field = ''
    } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && input[i + 1] === '\n') i++
      row.push(field); field = ''
      if (row.some(c => c.trim() !== '')) lines.push(row)
      row = []
    } else {
      field += ch
    }
  }
  row.push(field)
  if (row.some(c => c.trim() !== '')) lines.push(row)
  if (lines.length < 2) return []
  const headers = lines[0].map(h => h.trim().toLowerCase().replace(/\s+/g, '_'))
  return lines.slice(1).map(cols => {
    const obj: Record<string, string> = {}
    headers.forEach((h, i) => { obj[h] = (cols[i] ?? '').trim() })
    return obj
  })
}

export const UsersPage: React.FC = () => {
  const { t } = useTranslation()
  const [showCreateUser, setShowCreateUser] = useState(false)
  const [newUser, setNewUser] = useState({ username: '', email: '', password: '', role: 'user', full_name: '' })
  const [newUserCustomData, setNewUserCustomData] = useState<Record<string, any>>({})
  const [editingUser, setEditingUser] = useState<User | null>(null)
  const [editForm, setEditForm] = useState({ full_name: '', email: '', role: '', password: '', is_active: true })
  const [editCustomData, setEditCustomData] = useState<Record<string, any>>({})
  const [selectedGroupIds, setSelectedGroupIds] = useState<number[]>([])
  const [error, setError] = useState('')
  const [showUserModal, setShowUserModal] = useState(false)
  const editUserDialogRef = useDialogA11y(() => closeEditUser())
  const [tokenUser, setTokenUser] = useState<User | null>(null)
  const [notice, setNotice] = useState('')
  // CSV import state
  const [showImport, setShowImport] = useState(false)
  const [importRows, setImportRows] = useState<Array<Record<string, string>>>([])
  const [importFileName, setImportFileName] = useState('')
  const [importError, setImportError] = useState('')
  const [importResult, setImportResult] = useState<{ created: any[]; skipped: any[]; total: number } | null>(null)
  const [importing, setImporting] = useState(false)

  // Filter state
  const [searchInput, setSearchInput] = useState('')
  const [searchTerm, setSearchTerm] = useState('')
  const [roleFilter, setRoleFilter] = useState<string>('')
  const [statusFilter, setStatusFilter] = useState<string>('active')
  const [groupFilter, setGroupFilter] = useState<string>('')
  const searchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    if (searchTimerRef.current) clearTimeout(searchTimerRef.current)
    searchTimerRef.current = setTimeout(() => setSearchTerm(searchInput), 300)
    return () => { if (searchTimerRef.current) clearTimeout(searchTimerRef.current) }
  }, [searchInput])

  const queryClient = useQueryClient()

  const { data: users, isLoading: usersLoading } = useQuery({
    queryKey: ['users', statusFilter],
    queryFn: async () => {
      const includeInactive = !statusFilter || statusFilter === 'inactive'
      const response = await authApi.listUsers(includeInactive)
      return listItems<User>(response.data)
    }
  })

  const { data: groups } = useQuery({
    queryKey: ['groups', false],
    queryFn: async () => {
      const response = await authApi.listGroups(false)
      return listItems<Group>(response.data)
    }
  })

  const createUserMutation = useMutation({
    mutationFn: (data: any) => authApi.createUser ? authApi.createUser(data) : Promise.reject('no-op'),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['users'], refetchType: 'all' })
      setShowCreateUser(false)
      setNewUser({ username: '', email: '', password: '', role: 'user', full_name: '' })
      setError('')
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('users.failedCreate'))
    }
  })

  const updateUserMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: any }) =>
      authApi.updateUser(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['users'], refetchType: 'all' })
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('users.failedUpdate'))
    }
  })

  const setUserGroupsMutation = useMutation({
    mutationFn: ({ id, groupIds }: { id: number; groupIds: number[] }) =>
      authApi.setUserGroups(id, groupIds),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['users'], refetchType: 'all' })
      queryClient.invalidateQueries({ queryKey: ['groups'], refetchType: 'all' })
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('users.failedGroups'))
    }
  })

  const deleteUserMutation = useMutation({
    mutationFn: (id: number) => authApi.deleteUser(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['users'], refetchType: 'all' })
    },
    onError: (err: any) => {
      setError(err.response?.data?.detail || t('users.failedDeactivate'))
    }
  })

  const inviteMutation = useMutation({
    mutationFn: (user: User) => authApi.sendInvite(user.id),
    onSuccess: (res: any, user: User) => {
      setError('')
      setNotice(res.data?.sent ? t('users.inviteSent', { email: user.email }) : t('users.inviteNotSent'))
    },
    onError: (err: any) => {
      setNotice('')
      setError(err.response?.data?.detail || t('users.inviteFailed'))
    }
  })

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    setImportResult(null)
    setImportError('')
    setImportRows([])
    setImportFileName('')
    if (!file) return
    setImportFileName(file.name)
    try {
      const rows = parseCsv(await file.text())
      if (rows.length === 0) {
        setImportError(t('users.importEmpty'))
        return
      }
      setImportRows(rows)
    } catch {
      setImportError(t('users.importFailed'))
    }
  }

  const handleImport = async () => {
    if (importRows.length === 0) return
    setImporting(true)
    setImportError('')
    setNotice('')
    try {
      const res = await authApi.importUsers(importRows)
      setImportResult(res.data)
      setImportRows([])
      queryClient.invalidateQueries({ queryKey: ['users'], refetchType: 'all' })
    } catch (err: any) {
      setImportError(err.response?.data?.detail || t('users.importFailed'))
    } finally {
      setImporting(false)
    }
  }

  if (usersLoading) {
    return <div className="loading">{t('users.loading')}</div>
  }

  const toggleGroup = (groupId: number) => {
    setSelectedGroupIds(prev =>
      prev.includes(groupId) ? prev.filter(id => id !== groupId) : [...prev, groupId]
    )
  }

  const openEditUser = (user: User) => {
    setEditingUser(user)
    setEditForm({ full_name: user.full_name, email: user.email, role: user.role, password: '', is_active: user.is_active })
    setSelectedGroupIds(user.groups.map((g: any) => g.id))
    setEditCustomData(user.custom_data || {})
    setShowUserModal(true)
  }

  const closeEditUser = () => {
    setShowUserModal(false)
    setEditingUser(null)
  }

  const filteredUsers = (users || []).filter((user: User) => {
    if (statusFilter === 'active' && !user.is_active) return false
    if (statusFilter === 'inactive' && user.is_active) return false
    if (roleFilter && user.role !== roleFilter) return false
    if (groupFilter && !user.groups.some((g: any) => g.id === parseInt(groupFilter))) return false
    if (searchTerm) {
      const q = searchTerm.toLowerCase()
      return (
        user.username.toLowerCase().includes(q) ||
        user.email.toLowerCase().includes(q) ||
        (user.full_name || '').toLowerCase().includes(q)
      )
    }
    return true
  })

  return (
    <div>
      {error && <div className="error" style={{ marginBottom: '1rem' }}>{error}</div>}
      {notice && <div className="success" style={{ marginBottom: '1rem' }}>{notice}</div>}
      <div className="card-header">
        <h2>{t('users.title')}</h2>
        <div style={{ display: 'flex', gap: '0.5rem' }}>
          <button
            className="btn btn-secondary"
            onClick={() => { setShowImport(!showImport); setImportError(''); setImportResult(null) }}
          >
            {showImport ? t('users.cancel') : t('users.importCsv')}
          </button>
          <button className="btn btn-primary" onClick={() => setShowCreateUser(!showCreateUser)}>
            {showCreateUser ? t('users.cancel') : t('users.newUser')}
          </button>
        </div>
      </div>

      {showCreateUser && (
        <div className="card">
          <h3 className="card-title">{t('users.createTitle')}</h3>
          <form onSubmit={(e) => {
            e.preventDefault()
            createUserMutation.mutate({ ...newUser, custom_data: newUserCustomData })
          }}>
            <div className="grid grid-2">
              <div className="form-group">
                <label className="form-label">{t('users.fullName')}</label>
                <input type="text" className="form-input" value={newUser.full_name} onChange={(e) => setNewUser({...newUser, full_name: e.target.value})} />
              </div>
              <div className="form-group">
                <label className="form-label">{t('users.username')}</label>
                <input type="text" className="form-input" value={newUser.username} onChange={(e) => setNewUser({...newUser, username: e.target.value})} required />
              </div>
              <div className="form-group">
                <label className="form-label">{t('users.email')}</label>
                <input type="email" className="form-input" value={newUser.email} onChange={(e) => setNewUser({...newUser, email: e.target.value})} required />
              </div>
              <div className="form-group">
                <label className="form-label">{t('users.password')}</label>
                <input type="password" className="form-input" value={newUser.password} onChange={(e) => setNewUser({...newUser, password: e.target.value})} required />
              </div>
            </div>
            <div className="form-group">
              <label className="form-label">{t('users.role')}</label>
              <select className="form-select" value={newUser.role} onChange={(e) => setNewUser({...newUser, role: e.target.value})}>
                <option value="user">{t('users.roleUser')}</option>
                <option value="staff">{t('users.roleStaff')}</option>
                <option value="developer">{t('users.roleDeveloper')}</option>
                <option value="admin">{t('users.roleAdmin')}</option>
              </select>
            </div>
            <CustomFieldsEditor
              targetTable="users"
              existingData={newUserCustomData}
              onChange={setNewUserCustomData}
            />
            <button type="submit" className="btn btn-success" disabled={createUserMutation.isPending}>
              {createUserMutation.isPending ? t('users.creating') : t('users.create')}
            </button>
          </form>
        </div>
      )}

      {showImport && (
        <div className="card">
          <h3 className="card-title">{t('users.importTitle')}</h3>
          <p style={{ color: 'var(--text-muted)', fontSize: '0.9rem' }}>{t('users.importHint')}</p>
          {importError && <div className="error">{importError}</div>}
          <div style={{ display: 'flex', gap: '0.75rem', alignItems: 'center', flexWrap: 'wrap' }}>
            <input type="file" accept=".csv,text/csv" onChange={handleImportFile} />
            {importRows.length > 0 && <span>{t('users.importRowsReady', { count: importRows.length })}</span>}
            <button className="btn btn-success" onClick={handleImport} disabled={importRows.length === 0 || importing}>
              {importing ? t('users.importing') : t('users.importSubmit')}
            </button>
          </div>
          {importFileName && <small style={{ color: 'var(--text-muted)' }}>{importFileName}</small>}
          {importResult && (
            <div style={{ marginTop: '1rem' }}>
              <p>{t('users.importDone', { created: importResult.created.length, skipped: importResult.skipped.length })}</p>
              {importResult.skipped.length > 0 && (
                <>
                  <h4 style={{ margin: '0.5rem 0' }}>{t('users.importSkippedTitle')}</h4>
                  <table className="table">
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>{t('users.username')}</th>
                        <th>{t('users.importReason')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {importResult.skipped.map((s: any) => (
                        <tr key={s.row}>
                          <td>{s.row}</td>
                          <td>{s.username || '-'}</td>
                          <td>{s.reason}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
            </div>
          )}
        </div>
      )}

      {/* Search and Filter controls */}
      <div className="card" style={{ marginBottom: '1rem', padding: '1rem' }}>
        <div style={{ display: 'flex', gap: '1rem', alignItems: 'flex-end', flexWrap: 'wrap' }}>
          <div className="form-group" style={{ flex: 1, minWidth: '200px', marginBottom: 0 }}>
            <label className="form-label">{t('users.search')}</label>
            <input
              type="text"
              className="form-input"
              placeholder={t('users.searchPlaceholder')}
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
          </div>
          <div className="form-group" style={{ marginBottom: 0, minWidth: '130px' }}>
            <label className="form-label">{t('users.status')}</label>
            <select
              className="form-select"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="active">{t('users.active')}</option>
              <option value="inactive">{t('users.inactive')}</option>
              <option value="">{t('users.all')}</option>
            </select>
          </div>
          <div className="form-group" style={{ marginBottom: 0, minWidth: '130px' }}>
            <label className="form-label">{t('users.role')}</label>
            <select
              className="form-select"
              value={roleFilter}
              onChange={(e) => setRoleFilter(e.target.value)}
            >
              <option value="">{t('users.allRoles')}</option>
              <option value="user">{t('users.roleUser')}</option>
              <option value="staff">{t('users.roleStaff')}</option>
              <option value="developer">{t('users.roleDeveloper')}</option>
              <option value="admin">{t('users.roleAdmin')}</option>
            </select>
          </div>
          <div className="form-group" style={{ marginBottom: 0, minWidth: '150px' }}>
            <label className="form-label">{t('users.group')}</label>
            <select
              className="form-select"
              value={groupFilter}
              onChange={(e) => setGroupFilter(e.target.value)}
            >
              <option value="">{t('users.allGroups')}</option>
              {(groups || []).map((g: Group) => (
                <option key={g.id} value={g.id}>{g.name}</option>
              ))}
            </select>
          </div>
          {(searchInput || statusFilter !== 'active' || roleFilter || groupFilter) && (
            <button
              className="btn btn-sm btn-secondary"
              onClick={() => { setSearchInput(''); setSearchTerm(''); setStatusFilter('active'); setRoleFilter(''); setGroupFilter('') }}
              style={{ marginBottom: 0 }}
            >
              {t('users.clear')}
            </button>
          )}
        </div>
      </div>

      {/* Users Table */}
      <div className="card">
        <h3 className="card-title" style={{ margin: 0 }}>{t('users.usersCount', { count: filteredUsers.length })}</h3>
        <table className="table">
          <thead>
            <tr>
              <th>{t('users.colName')}</th>
              <th>{t('users.colUsername')}</th>
              <th>{t('users.colEmail')}</th>
              <th>{t('users.colRole')}</th>
              <th>{t('users.colGroups')}</th>
              <th>{t('users.colStatus')}</th>
              <th>{t('users.colLastLogin')}</th>
              <th>{t('users.colActions')}</th>
            </tr>
          </thead>
          <tbody>
            {filteredUsers.map((user: User) => (
              <tr key={user.id}>
                <td>{user.full_name}</td>
                <td>{user.username}</td>
                <td>{user.email}</td>
                <td>{user.role}</td>
                <td>
                  {user.groups.map((g: any) => (
                    <span key={g.id} className="badge badge-info" style={{ marginRight: '0.25rem' }}>{g.name}</span>
                  ))}
                </td>
                <td>
                  <span className={`badge ${user.is_active ? 'badge-success' : 'badge-danger'}`}>
                    {user.is_active ? t('users.active') : t('users.inactive')}
                  </span>
                </td>
                <td>{user.last_login ? new Date(user.last_login).toLocaleString() : t('users.never')}</td>
                <td style={{ whiteSpace: 'nowrap' }}>
                  <button
                    className="btn btn-sm btn-info"
                    style={{ marginRight: '0.3rem' }}
                    onClick={() => inviteMutation.mutate(user)}
                    disabled={inviteMutation.isPending}
                  >
                    {t('users.sendInvite')}
                  </button>
                  <button
                    className="btn btn-sm btn-secondary"
                    style={{ marginRight: '0.3rem' }}
                    onClick={() => setTokenUser(user)}
                  >
                    {t('apiTokens.button')}
                  </button>
                  <button 
                    className="btn btn-sm btn-primary" 
                    style={{ marginRight: '0.3rem' }}
                    onClick={() => openEditUser(user)}
                  >
                    {t('users.edit')}
                  </button>
                  <button 
                    className="btn btn-sm btn-warning"
                    onClick={() => deleteUserMutation.mutate(user.id)}
                  >
                    {t('users.deactivate')}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {filteredUsers.length === 0 && (
          <div style={{ textAlign: 'center', padding: '2rem', color: '#7f8c8d' }}>
            {t('users.noMatch')}
          </div>
        )}
      </div>

      {/* Edit User Modal */}
      {showUserModal && editingUser && (
        <div style={{
          position: 'fixed',
          top: 0,
          left: 0,
          right: 0,
          bottom: 0,
          background: 'rgba(0,0,0,0.5)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          zIndex: 1000
        }}>
          <div ref={editUserDialogRef} style={{
            background: 'var(--surface)',
            borderRadius: '8px',
            padding: '2rem',
            maxWidth: '600px',
            width: '90%',
            maxHeight: '90vh',
            overflow: 'auto'
          }}>
            <h3 style={{ marginTop: 0 }}>{t('users.editTitle', { username: editingUser.username })}</h3>
            <form onSubmit={(e) => {
              e.preventDefault()
              const data: any = { full_name: editForm.full_name, email: editForm.email, role: editForm.role, is_active: editForm.is_active, custom_data: editCustomData }
              if (editForm.password) data.password = editForm.password
              updateUserMutation.mutate({ id: editingUser.id, data })
              setUserGroupsMutation.mutate({ id: editingUser.id, groupIds: selectedGroupIds })
              closeEditUser()
            }}>
              <div className="grid grid-2" style={{ marginBottom: '1rem' }}>
                <div className="form-group">
                  <label className="form-label">{t('users.fullName')}</label>
                  <input type="text" className="form-input" value={editForm.full_name} onChange={(e) => setEditForm({...editForm, full_name: e.target.value})} required />
                </div>
                <div className="form-group">
                  <label className="form-label">{t('users.email')}</label>
                  <input type="email" className="form-input" value={editForm.email} onChange={(e) => setEditForm({...editForm, email: e.target.value})} required />
                </div>
              </div>
              <div className="form-group" style={{ marginBottom: '1rem' }}>
                <label className="form-label">{t('users.newPassword')}</label>
                <input type="password" className="form-input" value={editForm.password} onChange={(e) => setEditForm({...editForm, password: e.target.value})} />
              </div>
              <div className="form-group" style={{ marginBottom: '1rem' }}>
                <label className="form-label">{t('users.role')}</label>
                <select className="form-select" value={editForm.role} onChange={(e) => setEditForm({...editForm, role: e.target.value})}>
                  <option value="user">{t('users.roleUser')}</option>
                  <option value="staff">{t('users.roleStaff')}</option>
                  <option value="developer">{t('users.roleDeveloper')}</option>
                  <option value="admin">{t('users.roleAdmin')}</option>
                </select>
              </div>
              <div className="form-group" style={{ marginBottom: '1rem' }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', cursor: 'pointer' }}>
                  <input type="checkbox" checked={editForm.is_active} onChange={(e) => setEditForm({...editForm, is_active: e.target.checked})} />
                  {t('users.accountActive')}
                </label>
              </div>
              <div className="form-group" style={{ marginBottom: '1.5rem' }}>
                <label className="form-label">{t('users.groups')}</label>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.5rem' }}>
                  {(groups || []).map((g: any) => (
                    <label key={g.id} style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '0.25rem',
                      padding: '0.25rem 0.5rem',
                      border: '1px solid #ddd',
                      borderRadius: '4px',
                      cursor: 'pointer',
                      fontSize: '0.85rem'
                    }}>
                      <input
                        type="checkbox"
                        checked={selectedGroupIds.includes(g.id)}
                        onChange={() => toggleGroup(g.id)}
                      />
                      {g.name}
                    </label>
                  ))}
                  {(!groups || groups.length === 0) && (
                    <small style={{ color: '#7f8c8d' }}>{t('users.noGroups')}</small>
                  )}
                </div>
              </div>
              <CustomFieldsEditor
                targetTable="users"
                existingData={editCustomData}
                onChange={setEditCustomData}
              />
              <div style={{ display: 'flex', gap: '0.5rem', justifyContent: 'flex-end' }}>
                <button type="submit" className="btn btn-primary" disabled={updateUserMutation.isPending || setUserGroupsMutation.isPending}>
                  {updateUserMutation.isPending || setUserGroupsMutation.isPending ? t('users.saving') : t('users.save')}
                </button>
                <button type="button" className="btn btn-secondary" onClick={closeEditUser}>{t('users.cancel')}</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* API Tokens Modal */}
      {tokenUser && (
        <ApiTokensModal
          userId={tokenUser.id}
          username={tokenUser.username}
          onClose={() => { setTokenUser(null); setError('') }}
        />
      )}
    </div>
  )
}
