import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { useNavigate } from 'react-router-dom'
import { servicesApi, portalApi, priorityApi, kbApi } from '../services/api'
import { listItems } from '../utils/listItems'
import { FormRenderer } from '../components/FormRenderer'
import { PortalIcon } from '../components/PortalIcon'
import { useAuth } from '../components/Auth'
import { useTranslation } from '../i18n'

interface CatalogService {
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
  workflow_count: number
  owner?: { id: number; username: string; full_name: string }
  support_group?: { id: number; name: string }
  category?: { id: number; name: string; key: string; icon: string }
}

interface ServiceDetail extends CatalogService {
  workflows: CatalogWorkflow[]
  custom_data: Record<string, any>
  kb_articles?: KbArticle[]
}

interface CatalogWorkflow {
  id: number
  name: string
  description: string
  portal_icon: string
  steps_count: number
  runs_count: number
  entry_form_id?: number | null
}

interface KbArticle {
  id: number
  title: string
  slug: string
  content: string
  service?: { id: number; name: string }
}

export const ServiceCatalog: React.FC = () => {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const { user } = useAuth()
  const [services, setServices] = useState<CatalogService[]>([])
  const [loading, setLoading] = useState(true)
  const [searchTerm, setSearchTerm] = useState('')
  const [selectedCategory, setSelectedCategory] = useState<string>('all')

  // Detail view state
  const [detail, setDetail] = useState<ServiceDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)

  // Workflow launch state
  const [running, setRunning] = useState<number | null>(null)
  const [toast, setToast] = useState<string | null>(null)
  const [entryFormWorkflow, setEntryFormWorkflow] = useState<CatalogWorkflow | null>(null)

  // Priority selection (Phase 3)
  const [priorityLevels, setPriorityLevels] = useState<any[]>([])
  const [selectedPriority, setSelectedPriority] = useState<number | null>(null)
  const [showPriorityModal, setShowPriorityModal] = useState<CatalogWorkflow | null>(null)
  const entryFormDialogRef = useDialogA11y(() => setEntryFormWorkflow(null))
  const priorityDialogRef = useDialogA11y(() => setShowPriorityModal(null))

  // KB search results (Phase 6)
  const [kbSearchResults, setKbSearchResults] = useState<KbArticle[]>([])
  const [kbSearching, setKbSearching] = useState(false)
  const [kbSearchTerm, setKbSearchTerm] = useState('')

  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(null), 4000)
    return () => clearTimeout(timer)
  }, [toast])

  const loadServices = useCallback(async () => {
    try {
      const res = await servicesApi.listServices()
      const d = res.data as any
      setServices((d.items || d) as CatalogService[])
    } catch (error) {
      console.error('Failed to load services:', error)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadServices()
  }, [loadServices])

  // Load priority matrix (Phase 3)
  useEffect(() => {
    priorityApi.getPortalMatrix().then(res => {
      setPriorityLevels(res.data.levels || [])
    }).catch(() => {})
  }, [])

  // KB search on catalog query (Phase 6)
  useEffect(() => {
    if (!kbSearchTerm.trim() || kbSearchTerm.length < 2) {
      setKbSearchResults([])
      return
    }
    const timer = setTimeout(async () => {
      setKbSearching(true)
      try {
        const res = await kbApi.listArticles({ search: kbSearchTerm })
        setKbSearchResults(listItems<KbArticle>(res.data).slice(0, 5))
      } catch {
        setKbSearchResults([])
      } finally {
        setKbSearching(false)
      }
    }, 300)
    return () => clearTimeout(timer)
  }, [kbSearchTerm])

  const loadServiceDetail = async (serviceId: number) => {
    setDetailLoading(true)
    try {
      const res = await servicesApi.getService(serviceId)
      setDetail(res.data as ServiceDetail)
    } catch (error) {
      console.error('Failed to load service detail:', error)
      setToast(t('catalog.loadDetailFailed'))
    } finally {
      setDetailLoading(false)
    }
  }

  const selectService = (svc: CatalogService) => {
    setSearchTerm('')
    setSelectedCategory('all')
    loadServiceDetail(svc.id)
  }

  const backToCatalog = () => {
    setDetail(null)
  }

  const runWorkflow = async (wf: CatalogWorkflow, priority?: number | null) => {
    if (wf.entry_form_id) {
      setEntryFormWorkflow(wf)
      return
    }

    setRunning(wf.id)
    try {
      const response = await portalApi.runWorkflow(wf.id, {}, priority)
      setToast(t('catalog.started', { name: wf.name, id: response.data.run_id }))
    } catch (error: any) {
      setToast(error?.response?.data?.detail || t('catalog.startFailed'))
    } finally {
      setRunning(null)
    }
  }

  const initiateWorkflow = (wf: CatalogWorkflow) => {
    const hasSla = detail && detail.custom_data?.sla_targets
    if (hasSla) {
      setSelectedPriority(null)
      setShowPriorityModal(wf)
    } else {
      runWorkflow(wf)
    }
  }

  const submitEntryForm = async (data: Record<string, any>) => {
    if (!entryFormWorkflow) return
    try {
      const response = await portalApi.runWorkflow(entryFormWorkflow.id, data)
      setToast(t('catalog.started', { name: entryFormWorkflow.name, id: response.data.run_id }))
      setEntryFormWorkflow(null)
    } catch (error: any) {
      setToast(error?.response?.data?.detail || t('catalog.startFailed'))
    }
  }

  // Derive categories from services
  const categories = useMemo(() => {
    const catMap = new Map<string, { label: string; icon: string }>()
    catMap.set('all', { label: t('catalog.all'), icon: '' })
    services.forEach(svc => {
      if (svc.category) {
        catMap.set(svc.category.key, { label: svc.category.name, icon: svc.category.icon })
      }
    })
    // Uncategorized
    const hasUncategorized = services.some(s => !s.category_id)
    if (hasUncategorized) {
      catMap.set('uncategorized', { label: t('catalog.general'), icon: '📋' })
    }
    return Array.from(catMap.entries())
  }, [services, t])

  const filteredServices = useMemo(() => {
    let result = services
    if (selectedCategory !== 'all') {
      if (selectedCategory === 'uncategorized') {
        result = result.filter(s => !s.category_id)
      } else {
        result = result.filter(s => s.category?.key === selectedCategory)
      }
    }
    if (searchTerm.trim()) {
      const q = searchTerm.toLowerCase()
      result = result.filter(s =>
        s.name.toLowerCase().includes(q) ||
        (s.description || '').toLowerCase().includes(q) ||
        s.key.toLowerCase().includes(q)
      )
    }
    return result
  }, [services, selectedCategory, searchTerm])

  // Group by category for display
  const groupedServices = useMemo(() => {
    const groups: Record<string, CatalogService[]> = {}
    filteredServices.forEach(svc => {
      const catKey = svc.category?.key || 'uncategorized'
      if (!groups[catKey]) groups[catKey] = []
      groups[catKey].push(svc)
    })
    return groups
  }, [filteredServices])

  if (loading) {
    return <div className="loading">{t('catalog.loading')}</div>
  }

  // ==================== DETAIL VIEW ====================
  if (detail) {
    return (
      <div>
        {toast && (
          <div className="toast" style={{
            position: 'fixed', top: '1rem', right: '1rem', zIndex: 100,
            background: '#2c3e50', color: 'white', padding: '0.75rem 1.25rem',
            borderRadius: '6px', boxShadow: '0 2px 10px rgba(0,0,0,0.25)'
          }}>
            {toast}
          </div>
        )}

        {/* Entry form modal */}
        {entryFormWorkflow && (
          <div style={{
            position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
            background: 'rgba(0,0,0,0.5)', display: 'flex',
            alignItems: 'center', justifyContent: 'center', zIndex: 1000
          }} onClick={() => setEntryFormWorkflow(null)}>
            <div ref={entryFormDialogRef} className="card" style={{ maxWidth: '1200px', width: '94%', maxHeight: '90vh', overflow: 'auto' }} onClick={e => e.stopPropagation()}>
              {entryFormWorkflow.entry_form_id && (
                <FormRenderer
                  formId={entryFormWorkflow.entry_form_id}
                  submitLabel={t('catalog.startWorkflow')}
                  onSubmitData={submitEntryForm}
                />
              )}
              <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
                <button className="btn btn-secondary" onClick={() => setEntryFormWorkflow(null)}>{t('catalog.cancel')}</button>
              </div>
            </div>
          </div>
        )}

        {/* Priority selection modal (Phase 3) */}
        {showPriorityModal && (
          <div style={{
            position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
            background: 'rgba(0,0,0,0.5)', display: 'flex',
            alignItems: 'center', justifyContent: 'center', zIndex: 1000
          }} onClick={() => setShowPriorityModal(null)}>
            <div ref={priorityDialogRef} className="card" style={{ maxWidth: '420px', width: '94%' }} onClick={e => e.stopPropagation()}>
              <h3 className="card-title">{t('catalog.selectPriority')}</h3>
              <p style={{ fontSize: '0.9rem', opacity: 0.7, marginBottom: '1rem' }}>
                {t('catalog.forWorkflow', { name: showPriorityModal.name })}
              </p>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
                {priorityLevels.map((lvl: any) => (
                  <button
                    key={lvl.id}
                    className="btn"
                    style={{
                      justifyContent: 'flex-start',
                      borderLeft: `4px solid ${lvl.color || '#3498db'}`,
                      backgroundColor: selectedPriority === lvl.id ? '#e8f4fd' : 'transparent',
                      textAlign: 'left',
                      padding: '0.75rem 1rem',
                    }}
                    onClick={() => setSelectedPriority(lvl.id)}
                  >
                    <span style={{
                      display: 'inline-block', width: '12px', height: '12px',
                      borderRadius: '50%', backgroundColor: lvl.color || '#3498db',
                      marginRight: '0.75rem'
                    }} />
                    <strong>{lvl.name}</strong>
                  </button>
                ))}
              </div>
              <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1.25rem' }}>
                <button
                  className="btn btn-primary"
                  disabled={selectedPriority === null}
                  onClick={() => {
                    const wf = showPriorityModal
                    setShowPriorityModal(null)
                    runWorkflow(wf, selectedPriority)
                  }}
                >
                  {t('catalog.submitRequest')}
                </button>
                <button className="btn btn-secondary" onClick={() => setShowPriorityModal(null)}>
                  {t('catalog.cancel')}
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Detail header */}
        <div className="card" style={{ marginBottom: '1.5rem' }}>
          <button className="btn btn-sm btn-secondary" onClick={backToCatalog} style={{ marginBottom: '1rem' }}>
            {t('catalog.backToCatalog')}
          </button>
          <div style={{ display: 'flex', alignItems: 'flex-start', gap: '1rem' }}>
            <span style={{ fontSize: '3rem', lineHeight: 1 }}>{detail.icon || '📋'}</span>
            <div style={{ flex: 1 }}>
              <h2 style={{ margin: 0 }}>{detail.name}</h2>
              <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.3rem', flexWrap: 'wrap' }}>
                <span className="badge badge-success">{t('catalog.active')}</span>
                {detail.category && (
                  <span className="badge badge-info">{detail.category.icon} {detail.category.name}</span>
                )}
              </div>
              {detail.description && (
                <p style={{ margin: '0.75rem 0 0', opacity: 0.8 }}>{detail.description}</p>
              )}
              <div style={{ display: 'flex', gap: '1.5rem', marginTop: '0.5rem', fontSize: '0.85rem', opacity: 0.7 }}>
                {detail.owner && <span>{t('catalog.owner', { name: detail.owner.full_name || detail.owner.username })}</span>}
                {detail.support_group && <span>{t('catalog.support', { name: detail.support_group.name })}</span>}
              </div>
            </div>
          </div>
        </div>

        {/* SLA Targets display (Phase 3) */}
        {detail.custom_data?.sla_targets && (
          <div className="card" style={{ marginBottom: '1.5rem' }}>
            <h3 className="card-title">{t('catalog.slaTargets')}</h3>
            <table className="table">
              <thead>
                <tr>
                  <th>{t('catalog.priority')}</th>
                  <th>{t('catalog.responseTarget')}</th>
                  <th>{t('catalog.resolutionTarget')}</th>
                </tr>
              </thead>
              <tbody>
                {(() => {
                  const sla = detail.custom_data.sla_targets
                  const getTarget = (targetKey: string, priorityId: string) => {
                    const targets = sla[targetKey] || {}
                    return targets[priorityId] != null ? targets[priorityId] : (targets.default != null ? targets.default : null)
                  }
                  return priorityLevels.map((lvl: any) => (
                    <tr key={lvl.id}>
                      <td>
                        <span style={{
                          display: 'inline-block', width: '10px', height: '10px',
                          borderRadius: '50%', backgroundColor: lvl.color || '#3498db',
                          marginRight: '6px'
                        }} />
                        {lvl.name}
                      </td>
                      <td>{getTarget('response_hours', String(lvl.id)) != null ? `${getTarget('response_hours', String(lvl.id))}h` : '—'}</td>
                      <td>{getTarget('resolution_hours', String(lvl.id)) != null ? `${getTarget('resolution_hours', String(lvl.id))}h` : '—'}</td>
                    </tr>
                  ))
                })()}
              </tbody>
            </table>
          </div>
        )}

        {/* KB Articles — Self-Help Resources (Phase 6) */}
        {detail.kb_articles && detail.kb_articles.length > 0 && (
          <div className="card" style={{ marginBottom: '1.5rem' }}>
            <h3 className="card-title">{t('catalog.helpfulArticlesCount', { count: detail.kb_articles.length })}</h3>
            <div style={{ display: 'flex', flexDirection: 'column', gap: '0.75rem', marginTop: '0.75rem' }}>
              {detail.kb_articles.map(article => (
                <div key={article.id} style={{
                  padding: '0.75rem 1rem',
                  border: '1px solid #dee2e6',
                  borderRadius: '6px',
                  backgroundColor: 'var(--surface-alt)',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                    <span style={{ fontSize: '1.1rem' }}>📖</span>
                    <strong style={{ cursor: 'pointer', color: '#3498db' }}
                      onClick={() => navigate(`/kb/${article.slug}`)}
                    >
                      {article.title}
                    </strong>
                  </div>
                  <p style={{ margin: '0.4rem 0 0 1.8rem', fontSize: '0.85rem', opacity: 0.7 }}>
                    {article.content.length > 200
                      ? article.content.substring(0, 200).replace(/[#*`]/g, '') + '...'
                      : article.content.replace(/[#*`]/g, '')}
                  </p>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Available Workflows */}
        <div className="card">
          <h3 className="card-title">{t('catalog.availableRequests', { count: detail.workflows?.length || 0 })}</h3>
          {detailLoading ? (
            <div className="loading">{t('catalog.loadingShort')}</div>
          ) : detail.workflows && detail.workflows.length > 0 ? (
            <div style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))',
              gap: '1rem',
              marginTop: '1rem',
            }}>
              {detail.workflows.map(wf => (
                <div
                  key={wf.id}
                  className="stat-card"
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'flex-start',
                    gap: '0.6rem',
                    minHeight: '130px',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', width: '100%' }}>
                    <PortalIcon icon={wf.portal_icon} size={32} />
                    <h3 className="card-title" style={{ margin: 0, flex: 1 }}>{wf.name}</h3>
                  </div>
                  <p style={{ margin: 0, opacity: 0.75, fontSize: '0.9rem', flex: 1 }}>
                    {wf.description || t('catalog.noDescription')}
                  </p>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', width: '100%' }}>
                    <button
                      className="btn btn-sm btn-primary"
                      style={{ marginLeft: 'auto' }}
                      onClick={() => initiateWorkflow(wf)}
                      disabled={running !== null}
                    >
                      {running === wf.id ? t('catalog.submitting') : t('catalog.submit')}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <div style={{ textAlign: 'center', padding: '2rem', opacity: 0.7 }}>
              {t('catalog.noRequests')}
            </div>
          )}
        </div>


      </div>
    )
  }

  // ==================== CATALOG LIST VIEW ====================
  return (
    <div>
      {/* Search */}
      <div style={{ marginBottom: '1rem' }}>
        <div style={{ display: 'flex', gap: '1rem' }}>
          <input
            className="form-input"
            type="text"
            placeholder={t('catalog.searchServices')}
            value={searchTerm}
            onChange={e => setSearchTerm(e.target.value)}
            style={{ flex: 1, minWidth: 0 }}
          />
          <input
            className="form-input"
            type="text"
            placeholder={t('catalog.searchKbPlaceholder')}
            value={kbSearchTerm}
            onChange={e => setKbSearchTerm(e.target.value)}
            style={{ flex: 1, minWidth: 0 }}
          />
        </div>
      </div>

      {/* Category filter pills */}
      {categories.length > 1 && (
        <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '1.5rem', flexWrap: 'wrap' }}>
          {categories.map(([key, cat]) => (
            <button
              key={key}
              className="btn btn-sm"
              style={{
                backgroundColor: selectedCategory === key ? '#3498db' : '#ecf0f1',
                color: selectedCategory === key ? 'white' : '#2c3e50',
                border: 'none',
              }}
              onClick={() => setSelectedCategory(key)}
            >
              {cat.icon} {cat.label}
            </button>
          ))}
        </div>
      )}

      {/* Helpful Articles from KB search (Phase 6) */}
      {kbSearchTerm.trim().length >= 2 && kbSearchResults.length > 0 && (
        <div className="card" style={{ marginBottom: '1.5rem' }}>
          <h3 className="card-title">{t('catalog.helpfulArticles')}</h3>
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem', marginTop: '0.5rem' }}>
            {kbSearchResults.map(article => (
              <div key={article.id} style={{
                display: 'flex', alignItems: 'center', gap: '0.6rem',
                padding: '0.5rem 0.75rem', borderRadius: '4px',
                backgroundColor: 'var(--surface-alt)', cursor: 'pointer',
              }} onClick={() => navigate(`/kb/${article.slug}`)}>
                <span>📖</span>
                <div style={{ flex: 1 }}>
                  <strong style={{ fontSize: '0.9rem' }}>{article.title}</strong>
                  {article.service && (
                    <span className="badge badge-info" style={{ marginLeft: '0.5rem', fontSize: '0.7rem' }}>
                      {article.service.name}
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Services grouped by category */}
      {services.length === 0 ? (
        <div className="card" style={{ textAlign: 'center', padding: '3rem', opacity: 0.7 }}>
          {t('catalog.noServices')}
        </div>
      ) : filteredServices.length === 0 && searchTerm.trim() ? (
        <div className="card" style={{ textAlign: 'center', padding: '2rem', opacity: 0.7 }}>
          {t('catalog.noServicesMatch', { query: searchTerm })}
        </div>
      ) : (
        Object.entries(groupedServices).map(([catKey, catServices]) => {
          const catInfo = categories.find(([k]) => k === catKey)?.[1]
          return (
            <div key={catKey} style={{ marginBottom: '2rem' }}>
              {catKey !== 'all' && catInfo && (
                <h3 style={{ marginBottom: '0.75rem', fontSize: '1.1rem', color: 'var(--text)' }}>
                  {catInfo.icon} {catInfo.label}
                </h3>
              )}
              <div style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))',
                gap: '1rem',
              }}>
                {catServices.map(svc => (
                  <div
                    key={svc.id}
                    className="stat-card service-tile"
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'flex-start',
                      gap: '0.5rem',
                      minHeight: '120px',
                      cursor: 'pointer',
                      transition: 'transform 0.15s, box-shadow 0.15s',
                    }}
                    onClick={() => selectService(svc)}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem', width: '100%' }}>
                      <span style={{ fontSize: '2rem', lineHeight: 1 }}>{svc.icon || '📋'}</span>
                      <h3 className="card-title" style={{ margin: 0, flex: 1 }}>{svc.name}</h3>
                    </div>
                    <p style={{ margin: 0, opacity: 0.75, fontSize: '0.9rem', flex: 1 }}>
                      {svc.description || t('catalog.noDescription')}
                    </p>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', width: '100%' }}>
                      <span className="badge badge-info" style={{ marginLeft: 'auto' }}>
                        {svc.workflow_count === 1 ? t('catalog.requestOne') : t('catalog.requestMany', { count: svc.workflow_count })}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )
        })
      )}
    </div>
  )
}
