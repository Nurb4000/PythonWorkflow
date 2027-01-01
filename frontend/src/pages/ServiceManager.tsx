import React, { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { servicesApi, authApi } from '../services/api'
import { useAuth } from '../components/Auth'
import { hasRole } from '../utils/roles'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface ServiceItem {
  id: number
  name: string
  key: string
  description: string
  icon: string
  category_id: number | null
  owner_id: number | null
  support_group_id: number | null
  is_active: boolean
  sort_order: number
  custom_data: Record<string, any>
  workflow_count: number
  owner?: { id: number; username: string; full_name: string }
  support_group?: { id: number; name: string }
  category?: { id: number; name: string; key: string; icon: string }
  created_at: string
  updated_at: string
}

interface CategoryItem {
  id: number
  name: string
  key: string
  icon: string
  description: string
  sort_order: number
  is_active: boolean
  service_count: number
}

export const ServiceManager: React.FC = () => {
  const queryClient = useQueryClient()
  const { user } = useAuth()
  const { t } = useTranslation()
  const isAdmin = hasRole(user, 'admin')

  // Tab state: services, categories, or kb-articles
  const [activeTab, setActiveTab] = useState<'services' | 'categories' | 'kb-articles'>('services')

  // --- Services state ---
  const [svcShowForm, setSvcShowForm] = useState(false)
  const [svcEditingId, setSvcEditingId] = useState<number | null>(null)
  const [svcFormData, setSvcFormData] = useState({
    name: '',
    key: '',
    description: '',
    icon: '',
    category_id: '',
    owner_id: '',
    support_group_id: '',
    sort_order: 0,
  })
  const [svcError, setSvcError] = useState('')
  const [svcSuccess, setSvcSuccess] = useState('')
  const [svcStatusFilter, setSvcStatusFilter] = useState<string>('active')
  const [svcSearch, setSvcSearch] = useState('')

  // SLA editor state (Phase 3)
  const [slaEnabled, setSlaEnabled] = useState(false)
  const [slaResponseDefault, setSlaResponseDefault] = useState('')
  const [slaResolutionDefault, setSlaResolutionDefault] = useState('')
  const [slaResponseHours, setSlaResponseHours] = useState({ '1': '', '2': '', '3': '', '4': '' })
  const [slaResolutionHours, setSlaResolutionHours] = useState({ '1': '', '2': '', '3': '', '4': '' })

  // --- Categories state ---
  const [catShowForm, setCatShowForm] = useState(false)
  const [catEditingId, setCatEditingId] = useState<number | null>(null)
  const [catFormData, setCatFormData] = useState({
    name: '',
    key: '',
    description: '',
    icon: '',
    sort_order: 0,
  })
  const [catError, setCatError] = useState('')
  const [catSuccess, setCatSuccess] = useState('')

  // --- Users & Groups for pickers ---
  const { data: users } = useQuery({
    queryKey: ['users'],
    queryFn: () => authApi.listUsers().then(r => listItems(r.data)),
    enabled: isAdmin && svcShowForm,
  })

  const { data: groups } = useQuery({
    queryKey: ['groups'],
    queryFn: () => authApi.listGroups().then(r => listItems(r.data)),
    enabled: isAdmin && svcShowForm,
  })

  // --- Services queries/mutations ---
  const { data: services, isLoading: svcLoading } = useQuery<ServiceItem[]>({
    queryKey: ['services', svcStatusFilter],
    queryFn: () =>
      servicesApi.listServices({ include_inactive: !svcStatusFilter || svcStatusFilter === 'inactive' }).then(r => {
        const d = r.data as any
        return (d.items || d) as ServiceItem[]
      }),
    enabled: activeTab === 'services' || activeTab === 'kb-articles',
  })

  const svcCreateMutation = useMutation({
    mutationFn: (data: any) => servicesApi.createService(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['services'] })
      setSvcShowForm(false)
      resetSvcForm()
      setSvcSuccess(t('services.created'))
      setTimeout(() => setSvcSuccess(''), 3000)
    },
    onError: (err: any) => {
      setSvcError(err.response?.data?.detail || t('services.createFailed'))
      setTimeout(() => setSvcError(''), 5000)
    },
  })

  const svcUpdateMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: any }) => servicesApi.updateService(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['services'] })
      setSvcShowForm(false)
      setSvcEditingId(null)
      resetSvcForm()
      setSvcSuccess(t('services.updated'))
      setTimeout(() => setSvcSuccess(''), 3000)
    },
    onError: (err: any) => {
      setSvcError(err.response?.data?.detail || t('services.updateFailed'))
      setTimeout(() => setSvcError(''), 5000)
    },
  })

  const svcDeleteMutation = useMutation({
    mutationFn: (id: number) => servicesApi.deleteService(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['services'] })
      setSvcSuccess(t('services.deactivated'))
      setTimeout(() => setSvcSuccess(''), 3000)
    },
    onError: (err: any) => {
      setSvcError(err.response?.data?.detail || t('services.deactivateFailed'))
      setTimeout(() => setSvcError(''), 5000)
    },
  })

  // --- Categories queries/mutations ---
  const { data: categories, isLoading: catLoading } = useQuery({
    queryKey: ['categories'],
    queryFn: () => servicesApi.listCategories().then(r => listItems<CategoryItem>(r.data)),
    enabled: activeTab === 'categories',
  })

  const catCreateMutation = useMutation({
    mutationFn: (data: any) => servicesApi.createCategory(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['categories'] })
      queryClient.invalidateQueries({ queryKey: ['services'] })
      setCatShowForm(false)
      resetCatForm()
      setCatSuccess(t('services.catCreated'))
      setTimeout(() => setCatSuccess(''), 3000)
    },
    onError: (err: any) => {
      setCatError(err.response?.data?.detail || t('services.catCreateFailed'))
      setTimeout(() => setCatError(''), 5000)
    },
  })

  const catUpdateMutation = useMutation({
    mutationFn: ({ id, data }: { id: number; data: any }) => servicesApi.updateCategory(id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['categories'] })
      queryClient.invalidateQueries({ queryKey: ['services'] })
      setCatShowForm(false)
      setCatEditingId(null)
      resetCatForm()
      setCatSuccess(t('services.catUpdated'))
      setTimeout(() => setCatSuccess(''), 3000)
    },
    onError: (err: any) => {
      setCatError(err.response?.data?.detail || t('services.catUpdateFailed'))
      setTimeout(() => setCatError(''), 5000)
    },
  })

  const catDeleteMutation = useMutation({
    mutationFn: (id: number) => servicesApi.deleteCategory(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['categories'] })
      setCatSuccess(t('services.catDeactivated'))
      setTimeout(() => setCatSuccess(''), 3000)
    },
    onError: (err: any) => {
      setCatError(err.response?.data?.detail || t('services.catDeactivateFailed'))
      setTimeout(() => setCatError(''), 5000)
    },
  })

  // --- Services handlers ---
  const resetSvcForm = () => {
    setSvcFormData({ name: '', key: '', description: '', icon: '', category_id: '', owner_id: '', support_group_id: '', sort_order: 0 })
    setSlaEnabled(false)
    setSlaResponseDefault('')
    setSlaResolutionDefault('')
    setSlaResponseHours({ '1': '', '2': '', '3': '', '4': '' })
    setSlaResolutionHours({ '1': '', '2': '', '3': '', '4': '' })
  }

  const handleSvcSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const payload: any = {
      name: svcFormData.name,
      description: svcFormData.description,
      icon: svcFormData.icon,
      sort_order: svcFormData.sort_order,
    }
    if (svcFormData.key) payload.key = svcFormData.key
    if (svcFormData.category_id) payload.category_id = parseInt(svcFormData.category_id)
    if (svcFormData.owner_id) payload.owner_id = parseInt(svcFormData.owner_id)
    if (svcFormData.support_group_id) payload.support_group_id = parseInt(svcFormData.support_group_id)

    // Build custom_data with SLA targets (Phase 3)
    const customData: any = {}
    if (slaEnabled) {
      customData.sla_targets = {
        response_hours: {
          default: slaResponseDefault ? parseInt(slaResponseDefault) : null,
          '1': slaResponseHours['1'] ? parseInt(slaResponseHours['1']) : undefined,
          '2': slaResponseHours['2'] ? parseInt(slaResponseHours['2']) : undefined,
          '3': slaResponseHours['3'] ? parseInt(slaResponseHours['3']) : undefined,
          '4': slaResponseHours['4'] ? parseInt(slaResponseHours['4']) : undefined,
        },
        resolution_hours: {
          default: slaResolutionDefault ? parseInt(slaResolutionDefault) : null,
          '1': slaResolutionHours['1'] ? parseInt(slaResolutionHours['1']) : undefined,
          '2': slaResolutionHours['2'] ? parseInt(slaResolutionHours['2']) : undefined,
          '3': slaResolutionHours['3'] ? parseInt(slaResolutionHours['3']) : undefined,
          '4': slaResolutionHours['4'] ? parseInt(slaResolutionHours['4']) : undefined,
        },
      }
    }
    payload.custom_data = customData

    if (svcEditingId) {
      svcUpdateMutation.mutate({ id: svcEditingId, data: payload })
    } else {
      svcCreateMutation.mutate(payload)
    }
  }

  const editService = (svc: ServiceItem) => {
    setSvcEditingId(svc.id)
    setSvcFormData({
      name: svc.name,
      key: svc.key,
      description: svc.description,
      icon: svc.icon,
      category_id: svc.category_id?.toString() || '',
      owner_id: svc.owner_id?.toString() || '',
      support_group_id: svc.support_group_id?.toString() || '',
      sort_order: svc.sort_order,
    })
    const sla = (svc.custom_data || {}).sla_targets
    if (sla) {
      setSlaEnabled(true)
      setSlaResponseDefault(sla.response_hours?.default ?? '')
      setSlaResolutionDefault(sla.resolution_hours?.default ?? '')
      setSlaResponseHours({
        '1': sla.response_hours?.['1'] ?? '',
        '2': sla.response_hours?.['2'] ?? '',
        '3': sla.response_hours?.['3'] ?? '',
        '4': sla.response_hours?.['4'] ?? '',
      })
      setSlaResolutionHours({
        '1': sla.resolution_hours?.['1'] ?? '',
        '2': sla.resolution_hours?.['2'] ?? '',
        '3': sla.resolution_hours?.['3'] ?? '',
        '4': sla.resolution_hours?.['4'] ?? '',
      })
    } else {
      setSlaEnabled(false)
      setSlaResponseDefault('')
      setSlaResolutionDefault('')
      setSlaResponseHours({ '1': '', '2': '', '3': '', '4': '' })
      setSlaResolutionHours({ '1': '', '2': '', '3': '', '4': '' })
    }
    setSvcShowForm(true)
  }

  const toggleServiceActive = (svc: ServiceItem) => {
    if (!isAdmin) return
    const newActive = !svc.is_active
    if (newActive) {
      svcUpdateMutation.mutate({ id: svc.id, data: { is_active: true } })
    } else {
      svcDeleteMutation.mutate(svc.id)
    }
  }

  // --- Categories handlers ---
  const resetCatForm = () => {
    setCatFormData({ name: '', key: '', description: '', icon: '', sort_order: 0 })
  }

  const handleCatSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const payload: any = {
      name: catFormData.name,
      description: catFormData.description,
      icon: catFormData.icon,
      sort_order: catFormData.sort_order,
    }
    if (catFormData.key) payload.key = catFormData.key

    if (catEditingId) {
      catUpdateMutation.mutate({ id: catEditingId, data: payload })
    } else {
      catCreateMutation.mutate(payload)
    }
  }

  const editCategory = (cat: CategoryItem) => {
    setCatEditingId(cat.id)
    setCatFormData({
      name: cat.name,
      key: cat.key,
      description: cat.description,
      icon: cat.icon,
      sort_order: cat.sort_order,
    })
    setCatShowForm(true)
  }

  const toggleCategoryActive = (cat: CategoryItem) => {
    if (!isAdmin) return
    if (!cat.is_active) {
      catUpdateMutation.mutate({ id: cat.id, data: { is_active: true } })
    } else {
      catDeleteMutation.mutate(cat.id)
    }
  }

  // --- Render ---
  if (!isAdmin) {
    return <div className="error">{t('services.accessDenied')}</div>
  }

  return (
    <div>
      <div className="card-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '1rem' }}>
        <h2>{t('services.title')}</h2>
      </div>

      {/* Tabs */}
      <div style={{ display: 'flex', gap: '0', marginBottom: '1.5rem', borderBottom: '2px solid #dee2e6' }}>
        <button
          className="btn"
          style={{
            borderBottom: activeTab === 'services' ? '2px solid #3498db' : '2px solid transparent',
            color: activeTab === 'services' ? '#3498db' : '#6c757d',
            backgroundColor: 'transparent',
            marginBottom: '-2px',
            fontWeight: activeTab === 'services' ? 700 : 400,
          }}
          onClick={() => setActiveTab('services')}
        >
          {t('services.tabServices', { count: services?.length || 0 })}
        </button>
        <button
          className="btn"
          style={{
            borderBottom: activeTab === 'categories' ? '2px solid #3498db' : '2px solid transparent',
            color: activeTab === 'categories' ? '#3498db' : '#6c757d',
            backgroundColor: 'transparent',
            marginBottom: '-2px',
            fontWeight: activeTab === 'categories' ? 700 : 400,
          }}
          onClick={() => setActiveTab('categories')}
        >
          {t('services.tabCategories', { count: categories?.length || 0 })}
        </button>
      </div>

      {svcError && <div className="error">{svcError}</div>}
      {svcSuccess && <div className="success">{svcSuccess}</div>}
      {catError && <div className="error">{catError}</div>}
      {catSuccess && <div className="success">{catSuccess}</div>}

      {/* ==================== SERVICES TAB ==================== */}
      {activeTab === 'services' && (
        <>
          <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '1rem' }}>
            <button
              className="btn btn-primary"
              onClick={() => { resetSvcForm(); setSvcEditingId(null); setSvcShowForm(!svcShowForm) }}
            >
              {svcShowForm ? t('services.cancel') : t('services.newService')}
            </button>
          </div>

          {/* Services Search and Filter */}
          <div className="card" style={{ marginBottom: '1rem', padding: '1rem' }}>
            <div style={{ display: 'flex', gap: '1rem', alignItems: 'flex-end', flexWrap: 'wrap' }}>
              <div className="form-group" style={{ flex: 1, minWidth: '200px', marginBottom: 0 }}>
                <label className="form-label">{t('services.search')}</label>
                <input
                  type="text"
                  className="form-input"
                  placeholder={t('services.searchPlaceholder')}
                  value={svcSearch}
                  onChange={e => setSvcSearch(e.target.value)}
                />
              </div>
              <div className="form-group" style={{ marginBottom: 0, minWidth: '130px' }}>
                <label className="form-label">{t('services.status')}</label>
                <select
                  className="form-select"
                  value={svcStatusFilter}
                  onChange={e => setSvcStatusFilter(e.target.value)}
                >
                  <option value="active">{t('services.active')}</option>
                  <option value="inactive">{t('services.inactive')}</option>
                  <option value="">{t('services.all')}</option>
                </select>
              </div>
              {(svcSearch || svcStatusFilter !== 'active') && (
                <button
                  className="btn btn-sm btn-secondary"
                  onClick={() => { setSvcSearch(''); setSvcStatusFilter('active') }}
                  style={{ marginBottom: 0 }}
                >
                  {t('services.clear')}
                </button>
              )}
            </div>
          </div>

          {/* Service Create/Edit Form */}
          {svcShowForm && (
            <div className="card" style={{ marginBottom: '1.5rem' }}>
              <h3 className="card-title">{svcEditingId ? t('services.editService') : t('services.newService')}</h3>
              <form onSubmit={handleSvcSubmit}>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(250px, 1fr))', gap: '1rem' }}>
                  <div className="form-group">
                    <label className="form-label">{t('services.nameLabel')}</label>
                    <input
                      type="text"
                      className="form-input"
                      value={svcFormData.name}
                      onChange={e => setSvcFormData({ ...svcFormData, name: e.target.value })}
                      required
                    />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('services.keyLabel')}</label>
                    <input
                      type="text"
                      className="form-input"
                      value={svcFormData.key}
                      onChange={e => setSvcFormData({ ...svcFormData, key: e.target.value })}
                      placeholder={t('services.keyPlaceholderService')}
                    />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('services.iconLabel')}</label>
                    <input
                      type="text"
                      className="form-input"
                      value={svcFormData.icon}
                      onChange={e => setSvcFormData({ ...svcFormData, icon: e.target.value })}
                      placeholder={t('services.iconPlaceholderService')}
                      maxLength={10}
                    />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('services.sortOrder')}</label>
                    <input
                      type="number"
                      className="form-input"
                      value={svcFormData.sort_order}
                      onChange={e => setSvcFormData({ ...svcFormData, sort_order: parseInt(e.target.value) || 0 })}
                    />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('services.category')}</label>
                    <select
                      className="form-select"
                      value={svcFormData.category_id}
                      onChange={e => setSvcFormData({ ...svcFormData, category_id: e.target.value })}
                    >
                      <option value="">{t('services.none')}</option>
                      {(categories || []).map(cat => (
                        <option key={cat.id} value={cat.id}>{cat.icon} {cat.name}</option>
                      ))}
                    </select>
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('services.owner')}</label>
                    <select
                      className="form-select"
                      value={svcFormData.owner_id}
                      onChange={e => setSvcFormData({ ...svcFormData, owner_id: e.target.value })}
                    >
                      <option value="">{t('services.none')}</option>
                      {(users || []).map(u => (
                        <option key={u.id} value={u.id}>{u.full_name || u.username}</option>
                      ))}
                    </select>
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('services.supportGroup')}</label>
                    <select
                      className="form-select"
                      value={svcFormData.support_group_id}
                      onChange={e => setSvcFormData({ ...svcFormData, support_group_id: e.target.value })}
                    >
                      <option value="">{t('services.none')}</option>
                      {(groups || []).map(g => (
                        <option key={g.id} value={g.id}>{g.name}</option>
                      ))}
                    </select>
                  </div>
                </div>
                <div className="form-group" style={{ marginTop: '1rem' }}>
                  <label className="form-label">{t('services.description')}</label>
                  <textarea
                    className="form-textarea"
                    value={svcFormData.description}
                    onChange={e => setSvcFormData({ ...svcFormData, description: e.target.value })}
                    rows={3}
                  />
                </div>

                {/* SLA Targets Editor (Phase 3) */}
                <div style={{ marginTop: '1.5rem', padding: '1rem', border: '1px solid #dee2e6', borderRadius: '6px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '0.75rem' }}>
                    <h4 style={{ margin: 0, fontSize: '1rem' }}>{t('services.slaTargets')}</h4>
                    <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem', cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={slaEnabled}
                        onChange={e => setSlaEnabled(e.target.checked)}
                      />
                      {t('services.enableSla')}
                    </label>
                  </div>
                  {slaEnabled && (
                    <div>
                      <p style={{ fontSize: '0.85rem', color: '#6c757d', margin: '0 0 0.75rem' }}>
                        {t('services.slaHint')}
                      </p>
                      <table className="table" style={{ marginBottom: '0.75rem' }}>
                        <thead>
                          <tr>
                            <th>{t('services.target')}</th>
                            <th>{t('services.defaultHours')}</th>
                          </tr>
                        </thead>
                        <tbody>
                          <tr>
                            <td>{t('services.response')}</td>
                            <td>
                              <input
                                type="number"
                                className="form-input"
                                style={{ width: '100px' }}
                                value={slaResponseDefault}
                                onChange={e => setSlaResponseDefault(e.target.value)}
                                placeholder="—"
                                min="0"
                              />
                            </td>
                          </tr>
                          <tr>
                            <td>{t('services.resolution')}</td>
                            <td>
                              <input
                                type="number"
                                className="form-input"
                                style={{ width: '100px' }}
                                value={slaResolutionDefault}
                                onChange={e => setSlaResolutionDefault(e.target.value)}
                                placeholder="—"
                                min="0"
                              />
                            </td>
                          </tr>
                        </tbody>
                      </table>
                      <details>
                        <summary style={{ cursor: 'pointer', fontSize: '0.85rem', color: '#6c757d' }}>{t('services.perPriorityOverrides')}</summary>
                        <table className="table" style={{ marginTop: '0.5rem', marginBottom: 0 }}>
                          <thead>
                            <tr>
                              <th>{t('services.priority')}</th>
                              <th>{t('services.responseHours')}</th>
                              <th>{t('services.resolutionHours')}</th>
                            </tr>
                          </thead>
                          <tbody>
                             {([
                               { id: '1', name: t('services.critical'), color: '#dc3545' },
                               { id: '2', name: t('services.high'), color: '#fd7e14' },
                               { id: '3', name: t('services.medium'), color: '#ffc107' },
                               { id: '4', name: t('services.low'), color: '#28a745' },
                             ] as const).map((lvl) => (
                              <tr key={lvl.id}>
                                <td>
                                  <span style={{
                                    display: 'inline-block', width: '10px', height: '10px',
                                    borderRadius: '50%', backgroundColor: lvl.color, marginRight: '6px'
                                  }} />
                                  {lvl.name}
                                </td>
                                <td>
                                  <input
                                    type="number"
                                    className="form-input"
                                    style={{ width: '100px' }}
                                    value={slaResponseHours[lvl.id]}
                                    onChange={e => setSlaResponseHours({ ...slaResponseHours, [lvl.id]: e.target.value })}
                                    placeholder={t('services.useDefault')}
                                    min="0"
                                  />
                                </td>
                                <td>
                                  <input
                                    type="number"
                                    className="form-input"
                                    style={{ width: '100px' }}
                                    value={slaResolutionHours[lvl.id]}
                                    onChange={e => setSlaResolutionHours({ ...slaResolutionHours, [lvl.id]: e.target.value })}
                                    placeholder={t('services.useDefault')}
                                    min="0"
                                  />
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </details>
                    </div>
                  )}
                </div>

                <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
                  <button type="submit" className="btn btn-success" disabled={svcCreateMutation.isPending || svcUpdateMutation.isPending}>
                    {svcEditingId ? t('services.updateService') : t('services.createService')}
                  </button>
                  <button type="button" className="btn btn-secondary" onClick={() => { setSvcShowForm(false); resetSvcForm(); setSvcEditingId(null) }}>
                    {t('services.cancel')}
                  </button>
                </div>
              </form>
            </div>
          )}

          {/* Services Table — hidden when editing */}
          {!svcShowForm && (
            <div className="card">
              {svcLoading ? <div className="loading">{t('services.loadingServices')}</div> : (() => {
                const filtered = (services || []).filter(svc => {
                  if (svcStatusFilter === 'active' && !svc.is_active) return false
                  if (svcStatusFilter === 'inactive' && svc.is_active) return false
                  if (svcSearch) {
                    const q = svcSearch.toLowerCase()
                    return (
                      svc.name.toLowerCase().includes(q) ||
                      svc.key.toLowerCase().includes(q) ||
                      (svc.description || '').toLowerCase().includes(q)
                    )
                  }
                  return true
                })
                return (
                  <>
                    <h3 className="card-title">{t('services.tabServices', { count: filtered.length })}</h3>
                    <table className="table">
                      <thead>
                        <tr>
                          <th>{t('services.colIcon')}</th>
                          <th>{t('services.colName')}</th>
                          <th>{t('services.colKey')}</th>
                          <th>{t('services.colCategory')}</th>
                          <th>{t('services.colOwner')}</th>
                          <th>{t('services.colSupportGroup')}</th>
                          <th>{t('services.colSortOrder')}</th>
                          <th>{t('services.colWorkflows')}</th>
                          <th>{t('services.colStatus')}</th>
                          <th>{t('services.colActions')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {filtered.length === 0 && (
                          <tr><td colSpan={10} style={{ textAlign: 'center', padding: '2rem', color: '#6c757d' }}>{t('services.noServicesMatch')}</td></tr>
                        )}
                        {filtered.map(svc => (
                          <tr key={svc.id}>
                            <td style={{ fontSize: '1.3rem' }}>{svc.icon || '📋'}</td>
                            <td><strong>{svc.name}</strong></td>
                            <td><code>{svc.key}</code></td>
                            <td>{svc.category?.name || '—'}</td>
                            <td>{svc.owner?.full_name || svc.owner?.username || '—'}</td>
                            <td>{svc.support_group?.name || '—'}</td>
                            <td>{svc.sort_order}</td>
                            <td><span className="badge badge-info">{svc.workflow_count}</span></td>
                            <td>
                              <span className={`badge ${svc.is_active ? 'badge-success' : 'badge-danger'}`}>
                                {svc.is_active ? t('services.active') : t('services.inactive')}
                              </span>
                            </td>
                            <td>
                              <div style={{ display: 'flex', gap: '0.3rem' }}>
                                <button className="btn btn-sm btn-primary" onClick={() => editService(svc)}>{t('services.edit')}</button>
                                <button
                                  className={`btn btn-sm ${svc.is_active ? 'btn-danger' : 'btn-success'}`}
                                  onClick={() => toggleServiceActive(svc)}
                                >
                                  {svc.is_active ? t('services.deactivate') : t('services.reactivate')}
                                </button>
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </>
                )
              })()}
            </div>
          )}
        </>
      )}

      {/* ==================== CATEGORIES TAB ==================== */}
      {activeTab === 'categories' && (
        <>
          <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '1rem' }}>
            <button
              className="btn btn-primary"
              onClick={() => { resetCatForm(); setCatEditingId(null); setCatShowForm(!catShowForm) }}
            >
              {catShowForm ? t('services.cancel') : t('services.newCategory')}
            </button>
          </div>

          {/* Category Create/Edit Form */}
          {catShowForm && (
            <div className="card" style={{ marginBottom: '1.5rem' }}>
              <h3 className="card-title">{catEditingId ? t('services.editCategory') : t('services.newCategory')}</h3>
              <form onSubmit={handleCatSubmit}>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(250px, 1fr))', gap: '1rem' }}>
                  <div className="form-group">
                    <label className="form-label">{t('services.nameLabel')}</label>
                    <input
                      type="text"
                      className="form-input"
                      value={catFormData.name}
                      onChange={e => setCatFormData({ ...catFormData, name: e.target.value })}
                      required
                    />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('services.keyLabel')}</label>
                    <input
                      type="text"
                      className="form-input"
                      value={catFormData.key}
                      onChange={e => setCatFormData({ ...catFormData, key: e.target.value })}
                      placeholder={t('services.keyPlaceholderCategory')}
                    />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('services.iconLabel')}</label>
                    <input
                      type="text"
                      className="form-input"
                      value={catFormData.icon}
                      onChange={e => setCatFormData({ ...catFormData, icon: e.target.value })}
                      placeholder={t('services.iconPlaceholderCategory')}
                      maxLength={10}
                    />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('services.sortOrder')}</label>
                    <input
                      type="number"
                      className="form-input"
                      value={catFormData.sort_order}
                      onChange={e => setCatFormData({ ...catFormData, sort_order: parseInt(e.target.value) || 0 })}
                    />
                  </div>
                </div>
                <div className="form-group" style={{ marginTop: '1rem' }}>
                  <label className="form-label">{t('services.description')}</label>
                  <textarea
                    className="form-textarea"
                    value={catFormData.description}
                    onChange={e => setCatFormData({ ...catFormData, description: e.target.value })}
                    rows={2}
                  />
                </div>
                <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
                  <button type="submit" className="btn btn-success" disabled={catCreateMutation.isPending || catUpdateMutation.isPending}>
                    {catEditingId ? t('services.updateCategory') : t('services.createCategory')}
                  </button>
                  <button type="button" className="btn btn-secondary" onClick={() => { setCatShowForm(false); resetCatForm(); setCatEditingId(null) }}>
                    {t('services.cancel')}
                  </button>
                </div>
              </form>
            </div>
          )}

          {/* Categories Table */}
          <div className="card">
            <h3 className="card-title">{t('services.tabCategories', { count: categories?.length || 0 })}</h3>
            {catLoading ? <div className="loading">{t('services.loadingCategories')}</div> : (
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('services.colIcon')}</th>
                    <th>{t('services.colName')}</th>
                    <th>{t('services.colKey')}</th>
                    <th>{t('services.colServices')}</th>
                    <th>{t('services.colStatus')}</th>
                    <th>{t('services.colActions')}</th>
                  </tr>
                </thead>
                <tbody>
                  {(!categories || categories.length === 0) && (
                    <tr><td colSpan={6} style={{ textAlign: 'center', padding: '2rem', color: '#6c757d' }}>{t('services.noCategories')}</td></tr>
                  )}
                  {categories?.map(cat => (
                    <tr key={cat.id}>
                      <td style={{ fontSize: '1.3rem' }}>{cat.icon || '📁'}</td>
                      <td><strong>{cat.name}</strong></td>
                      <td><code>{cat.key}</code></td>
                      <td><span className="badge badge-info">{cat.service_count}</span></td>
                      <td>
                        <span className={`badge ${cat.is_active ? 'badge-success' : 'badge-danger'}`}>
                          {cat.is_active ? t('services.active') : t('services.inactive')}
                        </span>
                      </td>
                      <td>
                        <div style={{ display: 'flex', gap: '0.3rem' }}>
                          <button className="btn btn-sm btn-primary" onClick={() => editCategory(cat)}>{t('services.edit')}</button>
                          <button
                            className={`btn btn-sm ${cat.is_active ? 'btn-danger' : 'btn-success'}`}
                            onClick={() => toggleCategoryActive(cat)}
                          >
                            {cat.is_active ? t('services.deactivate') : t('services.reactivate')}
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}

    </div>
  )
}
