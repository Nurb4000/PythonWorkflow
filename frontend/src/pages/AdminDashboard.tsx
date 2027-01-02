import React, { useState, useEffect, useRef } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import api from '../services/api'
import { adminApi, cmdbApi, dateTargetsApi, servicesApi } from '../services/api'
import { ScheduleManager } from '../components/ScheduleManager'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

interface Stats {
  total_runs: number
  completed_runs: number
  failed_runs: number
  average_duration_seconds: number
  last_run_at: string
}

interface Run {
  id: number
  workflow_id: number | null
  workflow_name?: string
  status: string
  triggered_by: string
  started_at: string
  completed_at: string
  created_at: string
  error_message: string
}

export const AdminDashboard: React.FC = () => {
  const { t } = useTranslation()
  const [days, setDays] = useState(30)
  const [statusFilter, setStatusFilter] = useState<string>('')
  const [showSchedules, setShowSchedules] = useState(false)
  const [showRecentRuns, setShowRecentRuns] = useState(false)

  const { data: stats, isLoading: statsLoading } = useQuery({
    queryKey: ['admin-stats', days],
    queryFn: async () => {
      const response = await adminApi.getStats(undefined, days)
      return response.data as Stats
    }
  })

  const { data: runs, isLoading: runsLoading } = useQuery({
    queryKey: ['admin-runs', statusFilter, days],
    queryFn: async () => {
      const response = await adminApi.listRuns({ 
        status: statusFilter || undefined,
        page: 1,
        page_size: 100,
      })
      return listItems<Run>(response.data)
    }
  })

  const getStatusBadgeClass = (status: string) => {
    switch(status) {
      case 'completed': return 'badge-success'
      case 'failed': return 'badge-danger'
      case 'running': return 'badge-info'
      default: return 'badge-warning'
    }
  }

  const calculateDuration = (startedAt: string, completedAt: string) => {
    if (!startedAt || !completedAt) return '-'
    const start = new Date(startedAt).getTime()
    const end = new Date(completedAt).getTime()
    const seconds = Math.round((end - start) / 1000)
    
    if (seconds < 60) return `${seconds}s`
    if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`
    return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`
  }

  if (statsLoading || runsLoading) {
    return <div className="loading">{t('adminDashboard.loadingDashboard')}</div>
  }

  return (
    <div>
      <div className="card-header">
        <h2>{t('adminDashboard.title')}</h2>
        <div style={{ display: 'flex', gap: '1rem', alignItems: 'center' }}>
          <label>{t('adminDashboard.timeRange')}</label>
          <select 
            className="form-select" 
            style={{ width: 'auto' }}
            value={days}
            onChange={(e) => setDays(parseInt(e.target.value))}
          >
            <option value={7}>{t('adminDashboard.last7')}</option>
            <option value={30}>{t('adminDashboard.last30')}</option>
            <option value={90}>{t('adminDashboard.last90')}</option>
          </select>
        </div>
      </div>

      <div className="stats-grid">
        <div className="stat-card">
          <div className="stat-value">{stats?.total_runs || 0}</div>
          <div className="stat-label">{t('adminDashboard.totalRuns')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value" style={{ color: '#27ae60' }}>{stats?.completed_runs || 0}</div>
          <div className="stat-label">{t('adminDashboard.completed')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value" style={{ color: '#e74c3c' }}>{stats?.failed_runs || 0}</div>
          <div className="stat-label">{t('adminDashboard.failed')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value" style={{ fontSize: '1.5rem' }}>
            {stats?.average_duration_seconds ? `${(stats.average_duration_seconds / 60).toFixed(1)}m` : '-'}
          </div>
          <div className="stat-label">{t('adminDashboard.avgDuration')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value" style={{ fontSize: '1rem' }}>
            {stats?.last_run_at ? new Date(stats.last_run_at).toLocaleString() : t('adminDashboard.na')}
          </div>
          <div className="stat-label">{t('adminDashboard.lastRun')}</div>
        </div>
      </div>

      <div className="card" style={{ marginTop: '2rem' }}>
        <div className="card-header">
          <h3 className="card-title">{t('adminDashboard.schedules')}</h3>
          <button
            className={`btn btn-sm ${showSchedules ? 'btn-secondary' : 'btn-primary'}`}
            onClick={() => setShowSchedules(!showSchedules)}
          >
            {showSchedules ? t('adminDashboard.hideSchedules') : t('adminDashboard.viewSchedules')}
          </button>
        </div>

        {showSchedules && <ScheduleManager />}
      </div>

      <div className="card" style={{ marginTop: '2rem' }}>
        <div className="card-header">
          <h3 className="card-title">{t('adminDashboard.recentRuns')}</h3>
          <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
            <button
              className={`btn btn-sm ${showRecentRuns ? 'btn-secondary' : 'btn-primary'}`}
              onClick={() => setShowRecentRuns(!showRecentRuns)}
            >
              {showRecentRuns ? t('adminDashboard.hideRuns') : t('adminDashboard.viewRuns')}
            </button>
            {showRecentRuns && (
              <>
                <button 
                  className={`btn btn-sm ${!statusFilter ? 'btn-primary' : 'btn-secondary'}`}
                  onClick={() => setStatusFilter('')}
                >
                  {t('adminDashboard.all')}
                </button>
                <button 
                  className={`btn btn-sm ${statusFilter === 'completed' ? 'btn-success' : 'btn-secondary'}`}
                  onClick={() => setStatusFilter('completed')}
                >
                  {t('adminDashboard.completed')}
                </button>
                <button 
                  className={`btn btn-sm ${statusFilter === 'failed' ? 'btn-danger' : 'btn-secondary'}`}
                  onClick={() => setStatusFilter('failed')}
                >
                  {t('adminDashboard.failed')}
                </button>
                <button 
                  className={`btn btn-sm ${statusFilter === 'running' ? 'btn-info' : 'btn-secondary'}`}
                  onClick={() => setStatusFilter('running')}
                >
                  {t('adminDashboard.running')}
                </button>
              </>
            )}
          </div>
        </div>

        {showRecentRuns && (
          <table className="table">
            <thead>
              <tr>
                 <th>{t('adminDashboard.colId')}</th>
                 <th>{t('adminDashboard.colWorkflow')}</th>
                 <th>{t('adminDashboard.colStatus')}</th>
                 <th>{t('adminDashboard.colTriggeredBy')}</th>
                 <th>{t('adminDashboard.colStarted')}</th>
                 <th>{t('adminDashboard.completed')}</th>
                 <th>{t('adminDashboard.colDuration')}</th>
                 <th>{t('adminDashboard.colError')}</th>
                 <th>{t('adminDashboard.colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {runs?.map((run: Run) => (
                  <tr key={run.id}>
                    <td><Link to={`/runs/${run.id}`}>#{run.id}</Link></td>
                    <td>{run.workflow_name || (run.workflow_id != null ? `#${run.workflow_id}` : t('adminDashboard.unknown'))}</td>
                    <td>
                      <span className={`badge ${getStatusBadgeClass(run.status)}`}>
                        {run.status}
                      </span>
                    </td>
                    <td>{run.triggered_by}</td>
                    <td>{run.started_at ? new Date(run.started_at).toLocaleString() : '-'}</td>
                    <td>{run.completed_at ? new Date(run.completed_at).toLocaleString() : '-'}</td>
                    <td>{calculateDuration(run.started_at, run.completed_at)}</td>
                    <td style={{ 
                      color: run.error_message ? '#e74c3c' : 'inherit',
                      maxWidth: '200px',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap'
                    }}>
                      {run.error_message || '-'}
                    </td>
                    <td>
                      <Link to={`/runs/${run.id}`} className="btn btn-sm btn-primary">{t('adminDashboard.view')}</Link>
                    </td>
                  </tr>
                ))}
             </tbody>
          </table>
        )}
      </div>

      {/* System Logs */}
      <SystemLogsViewer />

      {/* CMDB Dashboard */}
      <CMDBDashboardWidget />

      {/* SLA Monitoring Dashboard (Phase 5) */}
      <SLADashboardWidget daysProp={days} />

      {/* OLA Monitoring Dashboard (Task-level) */}
      <OLADashboardWidget daysProp={days} />

      {/* Date Target Monitoring (INCIDENT_CHANGE_PLAN Phase 4.1) */}
      <DateTargetWidget daysProp={days} />

      {/* D4: Data Hygiene Report */}
      <HygieneReportWidget />
    </div>
  )
}

const SystemLogsViewer: React.FC = () => {
  const { t } = useTranslation()
  const [showLogs, setShowLogs] = useState(false)
  const [logs, setLogs] = useState<string[]>([])
  const [loading, setLoading] = useState(false)
  const [searchTerm, setSearchTerm] = useState('')
  const [levelFilter, setLevelFilter] = useState('')
  const [lines, setLines] = useState(500)
  const logContainerRef = useRef<HTMLDivElement>(null)

  const fetchLogs = async () => {
    setLoading(true)
    try {
      const params: any = { lines }
      if (searchTerm) params.search = searchTerm
      if (levelFilter) params.level = levelFilter
      const res = await adminApi.getLogs(params)
      setLogs(listItems<string>(res.data))
    } catch {
      setLogs([])
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (showLogs) fetchLogs()
    // eslint-disable-next-line react-hooks/exhaustive-deps -- filters apply on refresh, not on each keystroke
  }, [showLogs, lines])

  const handleExport = async () => {
    try {
      const params: any = { lines: Math.min(lines * 10, 5000) }
      if (searchTerm) params.search = searchTerm
      if (levelFilter) params.level = levelFilter
      const res = await adminApi.exportLogs(params)
      const url = window.URL.createObjectURL(new Blob([res.data]))
      const a = document.createElement('a')
      a.href = url
      a.download = `system-logs-${new Date().toISOString().slice(0, 10)}.txt`
      a.click()
      window.URL.revokeObjectURL(url)
    } catch {
      // Silently fail
    }
  }

  const filteredLogs = logs.filter(line => {
    if (searchTerm && !line.toLowerCase().includes(searchTerm.toLowerCase())) return false
    if (levelFilter && !line.includes(`[${levelFilter.toUpperCase()}]`)) return false
    return true
  })

  return (
    <div className="card" style={{ marginTop: '2rem' }}>
      <div className="card-header">
        <h3 className="card-title">{t('adminDashboard.systemLogs')}</h3>
        <button
          className={`btn btn-sm ${showLogs ? 'btn-secondary' : 'btn-primary'}`}
          onClick={() => setShowLogs(!showLogs)}
        >
          {showLogs ? t('adminDashboard.hideLogs') : t('adminDashboard.viewLogs')}
        </button>
      </div>

      {showLogs && (
        <>
          <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '1rem', flexWrap: 'wrap', alignItems: 'center' }}>
            <input
              type="text"
              className="form-input"
              placeholder={t('adminDashboard.searchLogsPlaceholder')}
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              style={{ maxWidth: '250px' }}
            />
            <select
              className="form-select"
              value={levelFilter}
              onChange={(e) => setLevelFilter(e.target.value)}
              style={{ maxWidth: '150px' }}
            >
              <option value="">{t('adminDashboard.allLevels')}</option>
              <option value="debug">{t('adminDashboard.levelDebug')}</option>
              <option value="info">{t('adminDashboard.levelInfo')}</option>
              <option value="warning">{t('adminDashboard.levelWarning')}</option>
              <option value="error">{t('adminDashboard.levelError')}</option>
              <option value="critical">{t('adminDashboard.levelCritical')}</option>
            </select>
            <select
              className="form-select"
              value={lines}
              onChange={(e) => setLines(Number(e.target.value))}
              style={{ maxWidth: '120px' }}
            >
              <option value={100}>{t('adminDashboard.lines100')}</option>
              <option value={500}>{t('adminDashboard.lines500')}</option>
              <option value={1000}>{t('adminDashboard.lines1000')}</option>
              <option value={5000}>{t('adminDashboard.lines5000')}</option>
            </select>
            <button className="btn btn-sm btn-primary" onClick={fetchLogs} disabled={loading}>
              {loading ? t('adminDashboard.loading') : t('adminDashboard.refresh')}
            </button>
            <button className="btn btn-sm btn-secondary" onClick={handleExport}>
              {t('adminDashboard.export')}
            </button>
          </div>

          <div
            ref={logContainerRef}
            style={{
              background: '#1a1a2e',
              color: '#e0e0e0',
              fontFamily: 'monospace',
              fontSize: '0.8rem',
              padding: '1rem',
              borderRadius: '4px',
              maxHeight: '500px',
              overflow: 'auto',
              whiteSpace: 'pre-wrap',
              wordBreak: 'break-all',
            }}
          >
            {filteredLogs.length === 0 && !loading ? (
              <span style={{ color: '#888' }}>{t('adminDashboard.noLogs')}</span>
            ) : (
              filteredLogs.map((line, i) => {
                let color = '#e0e0e0'
                if (line.includes('[ERROR]') || line.includes('[CRITICAL]')) color = '#ff6b6b'
                else if (line.includes('[WARNING]')) color = '#ffd93d'
                else if (line.includes('[INFO]')) color = '#6bcb77'
                else if (line.includes('[DEBUG]')) color = '#888'
                return (
                  <div key={i} style={{ color }}>
                    {line}
                  </div>
                )
              })
            )}
          </div>
        </>
      )}
    </div>
  )
}

interface CMDBStats {
  total_types: number
  total_items: number
  items_by_status: Record<string, number>
  items_by_type: Array<{type_id: number; type_name: string; icon: string; count: number}>
  recent_changes: number
}

const CMDBDashboardWidget: React.FC = () => {
  const { t } = useTranslation()
  const [showCMDB, setShowCMDB] = useState(false)
  const [days, setDays] = useState(30)

  const { data: stats, isLoading } = useQuery({
    queryKey: ['cmdb-stats', days],
    queryFn: async () => {
      const res = await cmdbApi.getStats(days)
      return res.data as CMDBStats
    },
    enabled: showCMDB,
  })

  return (
    <div className="card" style={{ marginTop: '2rem' }}>
      <div className="card-header">
        <h3 className="card-title">{t('adminDashboard.cmdbOverview')}</h3>
        <button
          className={`btn btn-sm ${showCMDB ? 'btn-secondary' : 'btn-primary'}`}
          onClick={() => setShowCMDB(!showCMDB)}
        >
          {showCMDB ? t('adminDashboard.hideCmdb') : t('adminDashboard.viewCmdb')}
        </button>
      </div>

      {showCMDB && (
        <>
          <div style={{ display: 'flex', gap: '1rem', alignItems: 'center', marginBottom: '1rem' }}>
            <label>{t('adminDashboard.changesInLast')}</label>
            <select
              className="form-select"
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
              style={{ width: 'auto' }}
            >
              <option value={7}>{t('adminDashboard.days7')}</option>
              <option value={30}>{t('adminDashboard.days30')}</option>
              <option value={90}>{t('adminDashboard.days90')}</option>
            </select>
          </div>

          {isLoading ? (
            <div className="loading">{t('adminDashboard.loadingCmdbStats')}</div>
          ) : stats ? (
            <>
              <div className="stats-grid">
                <div className="stat-card">
                  <div className="stat-value">{stats.total_types}</div>
                  <div className="stat-label">{t('adminDashboard.ciTypes')}</div>
                </div>
                <div className="stat-card">
                  <div className="stat-value">{stats.total_items}</div>
                  <div className="stat-label">{t('adminDashboard.totalItems')}</div>
                </div>
                <div className="stat-card">
                  <div className="stat-value" style={{ color: '#17a2b8' }}>{stats.recent_changes}</div>
                  <div className="stat-label">{t('adminDashboard.recentChanges')}</div>
                </div>
              </div>

              {Object.keys(stats.items_by_status).length > 0 && (
                <div className="card" style={{ marginTop: '1rem', padding: '1rem' }}>
                  <h4 style={{ margin: '0 0 0.75rem 0', fontSize: '0.95rem' }}>{t('adminDashboard.itemsByStatus')}</h4>
                  <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap' }}>
                    {Object.entries(stats.items_by_status).map(([status, count]) => {
                      const colors: Record<string, string> = {
                        active: '#28a745',
                        maintenance: '#ffc107',
                        retired: '#6c757d',
                        decommissioned: '#dc3545',
                      }
                      return (
                        <div key={status} style={{
                          display: 'flex', alignItems: 'center', gap: '0.4rem',
                          padding: '4px 12px', borderRadius: '16px',
                          backgroundColor: (colors[status] || '#6c757d') + '22',
                          border: `1px solid ${colors[status] || '#6c757d'}`,
                        }}>
                          <span style={{ fontWeight: 'bold', color: colors[status] || '#6c757d' }}>{count}</span>
                          <span style={{ fontSize: '0.85rem', textTransform: 'capitalize' }}>{status}</span>
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}

              {stats.items_by_type.length > 0 && (
                <div className="card" style={{ marginTop: '1rem', padding: '1rem' }}>
                  <h4 style={{ margin: '0 0 0.75rem 0', fontSize: '0.95rem' }}>{t('adminDashboard.itemsByType')}</h4>
                  <table className="table" style={{ fontSize: '0.85rem' }}>
                    <thead>
                      <tr>
                        <th>{t('adminDashboard.colType')}</th>
                        <th style={{ textAlign: 'right' }}>{t('adminDashboard.colItems')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {stats.items_by_type.map((item) => (
                        <tr key={item.type_id}>
                          <td>{item.icon ? item.icon + ' ' : ''}{item.type_name}</td>
                          <td style={{ textAlign: 'right', fontWeight: 'bold' }}>{item.count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          ) : null}
        </>
      )}
    </div>
  )
}

// SLA Monitoring Dashboard Widget (Phase 5)
interface SLAStats {
  total_runs_with_sla: number
  response_met_count: number
  response_breached_count: number
  response_pending_count: number
  resolution_met_count: number
  resolution_breached_count: number
  resolution_pending_count: number
  response_compliance_pct: number
  resolution_compliance_pct: number
  top_breach_services: Array<{ service_id: number; service_name: string; breach_count: number }>
}

const SLADashboardWidget: React.FC<{ daysProp: number }> = ({ daysProp }) => {
  const { t } = useTranslation()
  const [showSLA, setShowSLA] = useState(false)

  const { data: slaStats, isLoading } = useQuery({
    queryKey: ['sla-stats', daysProp],
    queryFn: async () => {
      const res = await servicesApi.getSlaStats(daysProp)
      return res.data as SLAStats
    },
    enabled: showSLA,
  })

  const complianceColor = (pct: number) => {
    if (pct >= 90) return '#28a745'
    if (pct >= 70) return '#ffc107'
    return '#dc3545'
  }

  return (
    <div className="card" style={{ marginTop: '2rem' }}>
      <div className="card-header">
        <h3 className="card-title">{t('adminDashboard.slaMonitoring')}</h3>
        <button
          className={`btn btn-sm ${showSLA ? 'btn-secondary' : 'btn-primary'}`}
          onClick={() => setShowSLA(!showSLA)}
        >
          {showSLA ? t('adminDashboard.hideSla') : t('adminDashboard.viewSla')}
        </button>
      </div>

      {showSLA && (
        <>
          {isLoading ? (
            <div className="loading">{t('adminDashboard.loadingSlaStats')}</div>
          ) : slaStats ? (
            <>
              {slaStats.total_runs_with_sla === 0 ? (
                <div style={{ textAlign: 'center', padding: '2rem', opacity: 0.7 }}>
                  {t('adminDashboard.noSlaRuns')}
                </div>
              ) : (
                <>
                  <div className="stats-grid">
                    <div className="stat-card">
                      <div className="stat-value">{slaStats.total_runs_with_sla}</div>
                      <div className="stat-label">{t('adminDashboard.runsWithSla')}</div>
                    </div>
                    <div className="stat-card">
                      <div className="stat-value" style={{ color: complianceColor(slaStats.response_compliance_pct), fontSize: '1.8rem' }}>
                        {slaStats.response_compliance_pct}%
                      </div>
                      <div className="stat-label">{t('adminDashboard.responseCompliance')}</div>
                    </div>
                    <div className="stat-card">
                      <div className="stat-value" style={{ color: complianceColor(slaStats.resolution_compliance_pct), fontSize: '1.8rem' }}>
                        {slaStats.resolution_compliance_pct}%
                      </div>
                      <div className="stat-label">{t('adminDashboard.resolutionCompliance')}</div>
                    </div>
                  </div>

                  <div className="grid grid-2" style={{ marginTop: '1rem' }}>
                    {/* Response breakdown */}
                    <div className="card" style={{ padding: '1rem' }}>
                      <h4 style={{ margin: '0 0 0.75rem 0', fontSize: '0.95rem' }}>{t('adminDashboard.responseSla')}</h4>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.met')}</span>
                          <strong style={{ color: '#28a745' }}>{slaStats.response_met_count}</strong>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.breached')}</span>
                          <strong style={{ color: '#dc3545' }}>{slaStats.response_breached_count}</strong>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.pending')}</span>
                          <strong style={{ color: '#ffc107' }}>{slaStats.response_pending_count}</strong>
                        </div>
                      </div>
                    </div>

                    {/* Resolution breakdown */}
                    <div className="card" style={{ padding: '1rem' }}>
                      <h4 style={{ margin: '0 0 0.75rem 0', fontSize: '0.95rem' }}>{t('adminDashboard.resolutionSla')}</h4>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.met')}</span>
                          <strong style={{ color: '#28a745' }}>{slaStats.resolution_met_count}</strong>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.breached')}</span>
                          <strong style={{ color: '#dc3545' }}>{slaStats.resolution_breached_count}</strong>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.pending')}</span>
                          <strong style={{ color: '#ffc107' }}>{slaStats.resolution_pending_count}</strong>
                        </div>
                      </div>
                    </div>
                  </div>

                  {/* Top breach services */}
                  {slaStats.top_breach_services.length > 0 && (
                    <div className="card" style={{ marginTop: '1rem', padding: '1rem' }}>
                      <h4 style={{ margin: '0 0 0.75rem 0', fontSize: '0.95rem' }}>{t('adminDashboard.topServicesByBreach')}</h4>
                      <table className="table" style={{ fontSize: '0.85rem', marginBottom: 0 }}>
                        <thead>
                          <tr>
                            <th>{t('adminDashboard.colService')}</th>
                            <th style={{ textAlign: 'right' }}>{t('adminDashboard.colBreaches')}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {slaStats.top_breach_services.map((s) => (
                            <tr key={s.service_id}>
                              <td>{s.service_name}</td>
                              <td style={{ textAlign: 'right', fontWeight: 'bold', color: '#dc3545' }}>{s.breach_count}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </>
              )}
            </>
          ) : null}
        </>
      )}
    </div>
  )
}

// OLA Monitoring Dashboard Widget (Task-level)
interface OLAStats {
  total_tasks_with_ola: number
  pickup_met_count: number
  pickup_breached_count: number
  pickup_pending_count: number
  closure_met_count: number
  closure_breached_count: number
  closure_pending_count: number
  pickup_compliance_pct: number
  closure_compliance_pct: number
  top_breach_groups: Array<{ group_id: number; group_name: string; breach_count: number }>
}

const OLADashboardWidget: React.FC<{ daysProp: number }> = ({ daysProp }) => {
  const { t } = useTranslation()
  const [showOLA, setShowOLA] = useState(false)

  const { data: olaStats, isLoading } = useQuery({
    queryKey: ['ola-stats', daysProp],
    queryFn: async () => {
      const res = await servicesApi.getOlaStats(daysProp)
      return res.data as OLAStats
    },
    enabled: showOLA,
  })

  const complianceColor = (pct: number) => {
    if (pct >= 90) return '#28a745'
    if (pct >= 70) return '#ffc107'
    return '#dc3545'
  }

  return (
    <div className="card" style={{ marginTop: '2rem' }}>
      <div className="card-header">
        <h3 className="card-title">{t('adminDashboard.olaMonitoring')}</h3>
        <button
          className={`btn btn-sm ${showOLA ? 'btn-secondary' : 'btn-primary'}`}
          onClick={() => setShowOLA(!showOLA)}
        >
          {showOLA ? t('adminDashboard.hideOla') : t('adminDashboard.viewOla')}
        </button>
      </div>

      {showOLA && (
        <>
          {isLoading ? (
            <div className="loading">{t('adminDashboard.loadingOlaStats')}</div>
          ) : olaStats ? (
            <>
              {olaStats.total_tasks_with_ola === 0 ? (
                <div style={{ textAlign: 'center', padding: '2rem', opacity: 0.7 }}>
                  {t('adminDashboard.noOlaTasks')}
                </div>
              ) : (
                <>
                  <div className="stats-grid">
                    <div className="stat-card">
                      <div className="stat-value">{olaStats.total_tasks_with_ola}</div>
                      <div className="stat-label">{t('adminDashboard.tasksWithOla')}</div>
                    </div>
                    <div className="stat-card">
                      <div className="stat-value" style={{ color: complianceColor(olaStats.pickup_compliance_pct), fontSize: '1.8rem' }}>
                        {olaStats.pickup_compliance_pct}%
                      </div>
                      <div className="stat-label">{t('adminDashboard.pickupCompliance')}</div>
                    </div>
                    <div className="stat-card">
                      <div className="stat-value" style={{ color: complianceColor(olaStats.closure_compliance_pct), fontSize: '1.8rem' }}>
                        {olaStats.closure_compliance_pct}%
                      </div>
                      <div className="stat-label">{t('adminDashboard.closureCompliance')}</div>
                    </div>
                  </div>

                  <div className="grid grid-2" style={{ marginTop: '1rem' }}>
                    <div className="card" style={{ padding: '1rem' }}>
                      <h4 style={{ margin: '0 0 0.75rem 0', fontSize: '0.95rem' }}>{t('adminDashboard.pickupOla')}</h4>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.met')}</span>
                          <strong style={{ color: '#28a745' }}>{olaStats.pickup_met_count}</strong>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.breached')}</span>
                          <strong style={{ color: '#dc3545' }}>{olaStats.pickup_breached_count}</strong>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.pending')}</span>
                          <strong style={{ color: '#ffc107' }}>{olaStats.pickup_pending_count}</strong>
                        </div>
                      </div>
                    </div>

                    <div className="card" style={{ padding: '1rem' }}>
                      <h4 style={{ margin: '0 0 0.75rem 0', fontSize: '0.95rem' }}>{t('adminDashboard.closureOla')}</h4>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '0.4rem' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.met')}</span>
                          <strong style={{ color: '#28a745' }}>{olaStats.closure_met_count}</strong>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.breached')}</span>
                          <strong style={{ color: '#dc3545' }}>{olaStats.closure_breached_count}</strong>
                        </div>
                        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                          <span>{t('adminDashboard.pending')}</span>
                          <strong style={{ color: '#ffc107' }}>{olaStats.closure_pending_count}</strong>
                        </div>
                      </div>
                    </div>
                  </div>

                  {olaStats.top_breach_groups.length > 0 && (
                    <div className="card" style={{ marginTop: '1rem', padding: '1rem' }}>
                      <h4 style={{ margin: '0 0 0.75rem 0', fontSize: '0.95rem' }}>{t('adminDashboard.topGroupsByBreach')}</h4>
                      <table className="table" style={{ fontSize: '0.85rem', marginBottom: 0 }}>
                        <thead>
                          <tr>
                            <th>{t('adminDashboard.colGroup')}</th>
                            <th style={{ textAlign: 'right' }}>{t('adminDashboard.colBreaches')}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {olaStats.top_breach_groups.map((g) => (
                            <tr key={g.group_id}>
                              <td>{g.group_name}</td>
                              <td style={{ textAlign: 'right', fontWeight: 'bold', color: '#dc3545' }}>{g.breach_count}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </>
              )}
            </>
          ) : null}
        </>
      )}
    </div>
  )
}

// Date Target Monitoring Widget (INCIDENT_CHANGE_PLAN Phase 4.1)
interface DateTargetStats {
  total: number
  met: number
  breached: number
  pending: number
  compliance_pct: number | null
  period_days: number
}

interface DateTarget {
  id: number
  workflow_run_id: number
  target_key: string
  target_datetime: string | null
  status: string
}

const DateTargetWidget: React.FC<{ daysProp: number }> = ({ daysProp }) => {
  const { t } = useTranslation()
  const [showTargets, setShowTargets] = useState(false)

  const complianceColor = (pct: number) => {
    if (pct >= 90) return '#28a745'
    if (pct >= 70) return '#ffc107'
    return '#dc3545'
  }

  const { data: stats, isLoading } = useQuery({
    queryKey: ['date-target-stats', daysProp],
    queryFn: async () => {
      const res = await dateTargetsApi.getStats(daysProp)
      return res.data as DateTargetStats
    },
    enabled: showTargets,
  })

  const { data: breached } = useQuery({
    queryKey: ['date-targets-breached'],
    queryFn: async () => {
      const res = await dateTargetsApi.list({ status: 'breached' })
      return listItems<DateTarget>(res.data)
    },
    enabled: showTargets,
  })

  return (
    <div className="card" style={{ marginTop: '2rem' }}>
      <div className="card-header">
        <h3 className="card-title">{t('adminDashboard.dateTargets')}</h3>
        <button
          className={`btn btn-sm ${showTargets ? 'btn-secondary' : 'btn-primary'}`}
          onClick={() => setShowTargets(!showTargets)}
        >
          {showTargets ? t('adminDashboard.hide') : t('adminDashboard.view')}
        </button>
      </div>

      {showTargets && (
        <>
          {isLoading ? (
            <div className="loading">{t('adminDashboard.loadingDateTargetStats')}</div>
          ) : stats ? (
            <>
              {stats.total === 0 ? (
                <div style={{ textAlign: 'center', padding: '2rem', opacity: 0.7 }}>
                  {t('adminDashboard.noDateTargets')}
                </div>
              ) : (
                <>
                  <div className="stats-grid">
                    <div className="stat-card">
                      <div className="stat-value">{stats.total}</div>
                      <div className="stat-label">{t('adminDashboard.totalPeriod', { days: stats.period_days })}</div>
                    </div>
                    <div className="stat-card">
                      <div className="stat-value" style={{ color: '#28a745' }}>{stats.met}</div>
                      <div className="stat-label">{t('adminDashboard.met')}</div>
                    </div>
                    <div className="stat-card">
                      <div className="stat-value" style={{ color: '#dc3545' }}>{stats.breached}</div>
                      <div className="stat-label">{t('adminDashboard.breached')}</div>
                    </div>
                    <div className="stat-card">
                      <div className="stat-value">{stats.pending}</div>
                      <div className="stat-label">{t('adminDashboard.pending')}</div>
                    </div>
                    <div className="stat-card">
                      <div className="stat-value" style={{
                        color: stats.compliance_pct == null ? undefined : complianceColor(stats.compliance_pct),
                        fontSize: '1.8rem'
                      }}>
                        {stats.compliance_pct == null ? '—' : `${stats.compliance_pct}%`}
                      </div>
                      <div className="stat-label">{t('adminDashboard.compliance')}</div>
                    </div>
                  </div>

                  {breached && breached.length > 0 && (
                    <div className="card" style={{ marginTop: '1rem', padding: '1rem' }}>
                      <h4 style={{ margin: '0 0 0.75rem 0', fontSize: '0.95rem' }}>{t('adminDashboard.breachedTargetsAllTime')}</h4>
                      <table className="table" style={{ fontSize: '0.85rem', marginBottom: 0 }}>
                        <thead>
                          <tr>
                            <th>{t('adminDashboard.colTargetKey')}</th>
                            <th>{t('adminDashboard.colDue')}</th>
                            <th style={{ textAlign: 'right' }}>{t('adminDashboard.colRun')}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {breached.map((item) => (
                            <tr key={item.id}>
                              <td>{item.target_key}</td>
                              <td>{item.target_datetime ? new Date(item.target_datetime).toLocaleString() : '—'}</td>
                              <td style={{ textAlign: 'right' }}>
                                <Link to={`/runs/${item.workflow_run_id}`}>{t('adminDashboard.viewRun', { id: item.workflow_run_id })}</Link>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </>
              )}
            </>
          ) : null}
        </>
      )}
    </div>
  )
}

// D4: Hygiene Report Widget
const HygieneReportWidget: React.FC = () => {
  const { t } = useTranslation()
  const [show, setShow] = useState(false)
  
  const { data, isLoading } = useQuery({
    queryKey: ['hygiene-report'],
    queryFn: async () => {
      const res = await api.get('/admin/hygiene-report')
      return res.data as any
    },
    enabled: show,
  })

  if (!data) return null
  
  const { near_duplicates = [], unreferenced_forms = [], broken_references = [] } = data

  return (
    <div className="card" style={{ marginTop: '1rem' }}>
      <div className="card-header">
        <h3 className="card-title">{t('adminDashboard.dataHygieneReport')}</h3>
        <button
          className={`btn btn-sm ${show ? 'btn-secondary' : 'btn-primary'}`}
          onClick={() => setShow(!show)}
        >
          {show ? t('adminDashboard.hide') : t('adminDashboard.view')}
        </button>
      </div>

      {show && (
        <>
          {isLoading ? (
            <div className="loading">{t('adminDashboard.loadingHygiene')}</div>
          ) : (
            <div style={{ padding: '1rem' }}>
              {near_duplicates.length > 0 && (
                <div style={{ marginBottom: '1rem' }}>
                  <h4 style={{ color: '#e74c3c', margin: '0 0 0.5rem' }}>{t('adminDashboard.nearDuplicateNames', { count: near_duplicates.length })}</h4>
                  <ul style={{ margin: 0, paddingLeft: '1.5rem' }}>
                    {near_duplicates.map((dup: any, i: number) => (
                      <li key={i} style={{ marginBottom: '0.25rem' }}>
                        "{dup.item1.name}" ↔ "{dup.item2.name}" ({dup.reason})
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {unreferenced_forms.length > 0 && (
                <div style={{ marginBottom: '1rem' }}>
                  <h4 style={{ color: '#f39c12', margin: '0 0 0.5rem' }}>{t('adminDashboard.unreferencedForms', { count: unreferenced_forms.length })}</h4>
                  <ul style={{ margin: 0, paddingLeft: '1.5rem' }}>
                    {unreferenced_forms.map((form: any, i: number) => (
                      <li key={i} style={{ marginBottom: '0.25rem' }}>
                        "{form.name}" — {form.reason}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {broken_references.length > 0 && (
                <div style={{ marginBottom: '1rem' }}>
                  <h4 style={{ color: '#e74c3c', margin: '0 0 0.5rem' }}>{t('adminDashboard.brokenReferences', { count: broken_references.length })}</h4>
                  <ul style={{ margin: 0, paddingLeft: '1.5rem' }}>
                    {broken_references.map((issue: any, i: number) => (
                      <li key={i} style={{ marginBottom: '0.25rem' }}>
                        {issue.type} "{issue.name}": {issue.issue}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {near_duplicates.length === 0 && unreferenced_forms.length === 0 && broken_references.length === 0 && (
                <div style={{ padding: '1rem', backgroundColor: '#d4edda', borderRadius: '4px' }}>
                  {t('adminDashboard.noHygieneIssues')}
                </div>
              )}
            </div>
          )}
        </>
      )}
    </div>
  )
}
