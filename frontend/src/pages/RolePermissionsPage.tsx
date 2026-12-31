/**
 * Admin Role Permissions — manage table/field access per custom role (N7).
 * Backend: /admin/role-permissions (CRUD, admin only).
 */
import React, { useState } from 'react'
import { confirmDialog } from '../components/AppDialogs'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { roleApi, rolePermissionApi } from '../services/api'
import { useTranslation } from '../i18n'

interface Role {
  id: number
  name: string
  description: string
  is_active: boolean
}

interface Permission {
  id: number
  role_id: number
  table_name: string
  can_view: boolean
  can_edit: boolean
  can_delete: boolean
  visible_fields: string[]
  editable_fields: string[]
  is_active: boolean
}

interface PermissionForm {
  role_id: number | ''
  table_name: string
  can_view: boolean
  can_edit: boolean
  can_delete: boolean
  visible_fields: string
  editable_fields: string
  is_active: boolean
}

const emptyForm: PermissionForm = {
  role_id: '',
  table_name: '',
  can_view: true,
  can_edit: false,
  can_delete: false,
  visible_fields: '',
  editable_fields: '',
  is_active: true,
}

const parseFields = (value: string) =>
  value.split(',').map((f) => f.trim()).filter(Boolean)

export const RolePermissionsPage: React.FC = () => {
  const queryClient = useQueryClient()
  const { t } = useTranslation()
  const [roleFilter, setRoleFilter] = useState<string>('')
  const [tableFilter, setTableFilter] = useState('')
  const [appliedTable, setAppliedTable] = useState('')
  const [page, setPage] = useState(1)
  const [showForm, setShowForm] = useState(false)
  const [editing, setEditing] = useState<Permission | null>(null)
  const [form, setForm] = useState<PermissionForm>(emptyForm)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')

  const flash = (setter: React.Dispatch<React.SetStateAction<string>>, message: string) => {
    setter(message)
    setTimeout(() => setter(''), 4000)
  }

  const { data: rolesData } = useQuery({
    queryKey: ['role-permissions-roles'],
    queryFn: async () => (await roleApi.list({ page_size: 200 })).data as { items: Role[]; total: number },
  })
  const roles = rolesData?.items || []
  const roleName = (id: number) => roles.find((r) => r.id === id)?.name || t('rolePermissions.roleFallback', { id })

  const { data: permissionsData, isLoading } = useQuery({
    queryKey: ['role-permissions', roleFilter, appliedTable, page],
    queryFn: async () => {
      const res = await rolePermissionApi.list({
        role_id: roleFilter ? Number(roleFilter) : undefined,
        table_name: appliedTable || undefined,
        page,
        page_size: 50,
      })
      return res.data as { items: Permission[]; total: number; page: number; pages: number }
    },
  })

  const saveMutation = useMutation({
    mutationFn: async (data: PermissionForm) => {
      const payload = {
        role_id: Number(data.role_id),
        table_name: data.table_name.trim(),
        can_view: data.can_view,
        can_edit: data.can_edit,
        can_delete: data.can_delete,
        visible_fields: parseFields(data.visible_fields),
        editable_fields: parseFields(data.editable_fields),
        is_active: data.is_active,
      }
      if (editing) return rolePermissionApi.update(editing.id, payload)
      return rolePermissionApi.create(payload)
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['role-permissions'] })
      setShowForm(false)
      setEditing(null)
      setForm(emptyForm)
      flash(setSuccess, t('rolePermissions.saved'))
    },
    onError: (err: any) => flash(setError, err.response?.data?.detail || t('rolePermissions.saveFailed')),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: number) => rolePermissionApi.remove(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['role-permissions'] })
      flash(setSuccess, t('rolePermissions.deleted'))
    },
    onError: (err: any) => flash(setError, err.response?.data?.detail || t('rolePermissions.deleteFailed')),
  })

  const openCreate = () => {
    setEditing(null)
    setForm({ ...emptyForm, role_id: roleFilter ? Number(roleFilter) : '' })
    setShowForm(true)
  }

  const openEdit = (perm: Permission) => {
    setEditing(perm)
    setForm({
      role_id: perm.role_id,
      table_name: perm.table_name,
      can_view: perm.can_view,
      can_edit: perm.can_edit,
      can_delete: perm.can_delete,
      visible_fields: (perm.visible_fields || []).join(', '),
      editable_fields: (perm.editable_fields || []).join(', '),
      is_active: perm.is_active,
    })
    setShowForm(true)
  }

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!form.role_id || !form.table_name.trim()) {
      flash(setError, t('rolePermissions.roleRequired'))
      return
    }
    saveMutation.mutate(form)
  }

  const permissions = permissionsData?.items || []
  const pages = permissionsData?.pages || 0

  return (
    <div>
      <div className="card-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '1rem', flexWrap: 'wrap' }}>
        <div>
          <h2>{t('rolePermissions.title')}</h2>
          <p style={{ margin: 0, color: 'var(--text-muted)' }}>
            {t('rolePermissions.subtitle')}
          </p>
        </div>
        <button className="btn btn-primary" onClick={openCreate} disabled={roles.length === 0}>
          {t('rolePermissions.addPermission')}
        </button>
      </div>

      {roles.length === 0 && (
        <div className="card" style={{ marginBottom: '1rem' }}>
          {t('rolePermissions.noRolesHint')}
        </div>
      )}

      {error && <div className="alert alert-error" style={{ marginBottom: '1rem' }}>{error}</div>}
      {success && <div className="alert alert-success" style={{ marginBottom: '1rem' }}>{success}</div>}

      <div className="card" style={{ marginBottom: '1rem' }}>
        <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'flex-end' }}>
          <div className="form-group" style={{ minWidth: '180px' }}>
            <label htmlFor="rp-role-filter">{t('rolePermissions.role')}</label>
            <select
              id="rp-role-filter"
              className="form-input"
              value={roleFilter}
              onChange={(e) => { setRoleFilter(e.target.value); setPage(1) }}
            >
              <option value="">{t('rolePermissions.allRoles')}</option>
              {roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
            </select>
          </div>
          <div className="form-group" style={{ minWidth: '220px' }}>
            <label htmlFor="rp-table-filter">{t('rolePermissions.tableName')}</label>
            <input
              id="rp-table-filter"
              className="form-input"
              placeholder={t('rolePermissions.tablePlaceholder')}
              value={tableFilter}
              onChange={(e) => setTableFilter(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') { setAppliedTable(tableFilter.trim()); setPage(1) } }}
            />
          </div>
          <button className="btn btn-secondary" onClick={() => { setAppliedTable(tableFilter.trim()); setPage(1) }}>
            {t('rolePermissions.filter')}
          </button>
        </div>
      </div>

      {showForm && (
        <div className="card" style={{ marginBottom: '1rem' }}>
          <h3>{editing ? t('rolePermissions.editTitle') : t('rolePermissions.newTitle')}</h3>
          <form onSubmit={submit}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: '1rem' }}>
              <div className="form-group">
                <label htmlFor="rp-role">{t('rolePermissions.roleRequiredLabel')}</label>
                <select
                  id="rp-role"
                  className="form-input"
                  value={form.role_id}
                  onChange={(e) => setForm({ ...form, role_id: e.target.value ? Number(e.target.value) : '' })}
                  required
                >
                  <option value="">{t('rolePermissions.selectRole')}</option>
                  {roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                </select>
              </div>
              <div className="form-group">
                <label htmlFor="rp-table">{t('rolePermissions.tableNameRequired')}</label>
                <input
                  id="rp-table"
                  className="form-input"
                  placeholder={t('rolePermissions.tablePlaceholderLong')}
                  value={form.table_name}
                  onChange={(e) => setForm({ ...form, table_name: e.target.value })}
                  required
                />
              </div>
              <div className="form-group">
                <label htmlFor="rp-visible">{t('rolePermissions.visibleFields')}</label>
                <input
                  id="rp-visible"
                  className="form-input"
                  placeholder={t('rolePermissions.visiblePlaceholder')}
                  value={form.visible_fields}
                  onChange={(e) => setForm({ ...form, visible_fields: e.target.value })}
                />
              </div>
              <div className="form-group">
                <label htmlFor="rp-editable">{t('rolePermissions.editableFields')}</label>
                <input
                  id="rp-editable"
                  className="form-input"
                  placeholder={t('rolePermissions.editablePlaceholder')}
                  value={form.editable_fields}
                  onChange={(e) => setForm({ ...form, editable_fields: e.target.value })}
                />
              </div>
            </div>
            <div style={{ display: 'flex', gap: '1.25rem', flexWrap: 'wrap', margin: '0.75rem 0' }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                <input type="checkbox" checked={form.can_view} onChange={(e) => setForm({ ...form, can_view: e.target.checked })} />
                {t('rolePermissions.canView')}
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                <input type="checkbox" checked={form.can_edit} onChange={(e) => setForm({ ...form, can_edit: e.target.checked })} />
                {t('rolePermissions.canEdit')}
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                <input type="checkbox" checked={form.can_delete} onChange={(e) => setForm({ ...form, can_delete: e.target.checked })} />
                {t('rolePermissions.canDelete')}
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
                <input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} />
                {t('rolePermissions.active')}
              </label>
            </div>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button type="submit" className="btn btn-primary" disabled={saveMutation.isPending}>
                {saveMutation.isPending ? t('rolePermissions.saving') : t('rolePermissions.save')}
              </button>
              <button type="button" className="btn btn-secondary" onClick={() => { setShowForm(false); setEditing(null) }}>
                {t('rolePermissions.cancel')}
              </button>
            </div>
          </form>
        </div>
      )}

      {isLoading ? (
        <div className="loading">{t('rolePermissions.loading')}</div>
      ) : permissions.length === 0 ? (
        <div className="card" style={{ textAlign: 'center', color: 'var(--text-muted)' }}>
          {t('rolePermissions.empty')}
        </div>
      ) : (
        <div className="card" style={{ overflowX: 'auto' }}>
          <table className="table">
            <thead>
              <tr>
                <th>{t('rolePermissions.role')}</th>
                <th>{t('rolePermissions.colTable')}</th>
                <th>{t('rolePermissions.colAccess')}</th>
                <th>{t('rolePermissions.colVisibleFields')}</th>
                <th>{t('rolePermissions.colEditableFields')}</th>
                <th>{t('rolePermissions.colStatus')}</th>
                <th>{t('rolePermissions.colActions')}</th>
              </tr>
            </thead>
            <tbody>
              {permissions.map((perm) => (
                <tr key={perm.id}>
                  <td>{roleName(perm.role_id)}</td>
                  <td><code>{perm.table_name}</code></td>
                  <td>
                    {perm.can_view && <span className="badge badge-info" style={{ marginRight: '0.25rem' }}>{t('rolePermissions.badgeView')}</span>}
                    {perm.can_edit && <span className="badge badge-success" style={{ marginRight: '0.25rem' }}>{t('rolePermissions.badgeEdit')}</span>}
                    {perm.can_delete && <span className="badge badge-danger">{t('rolePermissions.badgeDelete')}</span>}
                    {!perm.can_view && !perm.can_edit && !perm.can_delete && <span className="badge badge-neutral">{t('rolePermissions.badgeNone')}</span>}
                  </td>
                  <td>{(perm.visible_fields || []).join(', ') || '-'}</td>
                  <td>{(perm.editable_fields || []).join(', ') || '-'}</td>
                  <td>
                    <span className={`badge ${perm.is_active ? 'badge-success' : 'badge-neutral'}`}>
                      {perm.is_active ? t('rolePermissions.activeLower') : t('rolePermissions.inactiveLower')}
                    </span>
                  </td>
                  <td>
                    <div style={{ display: 'flex', gap: '0.5rem' }}>
                      <button className="btn btn-sm btn-secondary" onClick={() => openEdit(perm)}>{t('rolePermissions.edit')}</button>
                      <button
                        className="btn btn-sm btn-danger"
                        onClick={async () => {
                          if (await confirmDialog(t('rolePermissions.deleteConfirm', { role: roleName(perm.role_id), table: perm.table_name }))) {
                            deleteMutation.mutate(perm.id)
                          }
                        }}
                      >
                        {t('rolePermissions.delete')}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {pages > 1 && (
            <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '0.75rem' }}>
              <button className="btn btn-sm btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>{t('rolePermissions.previous')}</button>
              <span>{t('rolePermissions.pageOf', { page, pages })}</span>
              <button className="btn btn-sm btn-secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>{t('rolePermissions.next')}</button>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
