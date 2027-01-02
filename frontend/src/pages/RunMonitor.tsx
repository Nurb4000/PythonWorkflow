import React, { useState, useCallback, useMemo, useEffect } from 'react'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { usePlainKeyShortcut } from '../hooks/useShortcuts'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, Link, useNavigate, useSearchParams } from 'react-router-dom'
import { runApi, aiApi, dateTargetsApi } from '../services/api'
import { useAuth } from '../components/Auth'
import { hasRole } from '../utils/roles'
import { WorkflowDesigner } from './WorkflowDesigner'
import { DateTargetBadge, DateTargetInfo } from '../components/DateTargetBadge'
import { RunDiffPanel } from '../components/RunDiffPanel'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'

export const RunMonitor: React.FC = () => {
  const { t } = useTranslation()
  const { runId } = useParams<{ runId: string }>()
  const runIdNum = parseInt(runId!)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { user } = useAuth()
  const canManage = hasRole(user, 'admin', 'developer')
  const [searchParams] = useSearchParams()
  const focusStepId = searchParams.get('focus') ? parseInt(searchParams.get('focus')!) : undefined

  // Determine if run is still active (for polling)
  const isActiveStatus = (status: string) => ['running', 'waiting', 'pending'].includes(status)
  const [wsLive, setWsLive] = useState(false)

  // Fetch inspector data — single call for everything
  const { data: inspector, isLoading } = useQuery({
    queryKey: ['run-inspector', runIdNum],
    queryFn: async () => {
      const response = await runApi.getInspector(runIdNum)
      return response.data
    },
    enabled: !!runId,
    refetchInterval: (query) => {
      // WebSocket pushes changes; keep a slow poll as a fallback when it is down.
      const data = query.state.data
      if (data && isActiveStatus(data.run?.status)) {
        return wsLive ? 15000 : 3000
      }
      return false
    },
  })

  const run = inspector?.run
  const steps = useMemo(() => inspector?.steps || [], [inspector?.steps])

  // Live updates: subscribe to the run WebSocket while the run is active.
  // Any change message invalidates the inspector query (polling stays as fallback).
  useEffect(() => {
    if (!runIdNum || !run || !isActiveStatus(run.status)) {
      setWsLive(false)
      return
    }
    const token = localStorage.getItem('token')
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
    const url = `${proto}://${window.location.host}/api/v1/ws/runs/${runIdNum}${token ? `?token=${encodeURIComponent(token)}` : ''}`
    let closed = false
    let ws: WebSocket | null = null
    try {
      ws = new WebSocket(url)
    } catch {
      setWsLive(false)
      return
    }
    ws.onopen = () => {
      if (!closed) setWsLive(true)
    }
    ws.onmessage = (event) => {
      if (closed) return
      try {
        const msg = JSON.parse(event.data)
        if (msg.type === 'snapshot' || msg.type === 'run_update' || msg.type === 'run_deleted') {
          queryClient.invalidateQueries({ queryKey: ['run-inspector', runIdNum] })
          queryClient.invalidateQueries({ queryKey: ['run-date-targets', runIdNum] })
          queryClient.invalidateQueries({ queryKey: ['admin-runs'] })
        }
      } catch {
        // Ignore malformed messages.
      }
    }
    ws.onerror = () => {
      if (!closed) setWsLive(false)
    }
    ws.onclose = () => {
      if (!closed) setWsLive(false)
    }
    return () => {
      closed = true
      try {
        ws?.close()
      } catch {
        // Socket already closed.
      }
      setWsLive(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runIdNum, run?.status, queryClient])

  // Phase 4.3: date targets for this run (calendar deadlines from calc steps)
  const { data: dateTargets } = useQuery({
    queryKey: ['run-date-targets', runIdNum],
    queryFn: async () => {
      const response = await dateTargetsApi.list({ run_id: runIdNum })
      return listItems<DateTargetInfo>(response.data)
    },
    enabled: !!runId,
  })

  // Stats
  const completedSteps = steps.filter((s: any) => s.status === 'completed')
  const failedSteps = steps.filter((s: any) => s.status === 'failed')
  const firstFailedStepId = failedSteps[0]?.step_id

  // Cancel mutation
  const cancelMutation = useMutation({
    mutationFn: () => runApi.cancelGlobal(runIdNum),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['run-inspector', runIdNum] })
      queryClient.invalidateQueries({ queryKey: ['admin-runs'] })
    },
  })

  // Re-run mutation
  const rerunMutation = useMutation({
    mutationFn: () => runApi.rerun(runIdNum),
    onSuccess: (data) => {
      const newRunId = data.data.id
      queryClient.invalidateQueries({ queryKey: ['admin-runs'] })
      navigate(`/runs/${newRunId}`)
    },
  })

  // T4.1 partial replay mutation — retry the failed step and continue
  const replayMutation = useMutation({
    mutationFn: (stepId?: number) => runApi.replay(runIdNum, stepId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['run-inspector', runIdNum] })
      queryClient.invalidateQueries({ queryKey: ['admin-runs'] })
    },
  })

  // T4.2 run-level manual intervention: pause / resume / skip / force-complete
  const invalidateRun = () => {
    queryClient.invalidateQueries({ queryKey: ['run-inspector', runIdNum] })
    queryClient.invalidateQueries({ queryKey: ['admin-runs'] })
  }
  const refreshRun = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ['run-inspector', runIdNum] })
    queryClient.invalidateQueries({ queryKey: ['run-date-targets', runIdNum] })
    queryClient.invalidateQueries({ queryKey: ['admin-runs'] })
  }, [queryClient, runIdNum])

  // Run monitor shortcuts: R refreshes the run, F jumps to the first failure.
  usePlainKeyShortcut('r', true, refreshRun)
  usePlainKeyShortcut('f', firstFailedStepId != null && !focusStepId, () => {
    if (firstFailedStepId != null) navigate(`/runs/${runIdNum}?focus=${firstFailedStepId}`)
  })
  const pauseMutation = useMutation({
    mutationFn: () => runApi.pause(runIdNum),
    onSuccess: invalidateRun,
  })
  const resumeMutation = useMutation({
    mutationFn: () => runApi.resume(runIdNum),
    onSuccess: invalidateRun,
  })
  const skipMutation = useMutation({
    mutationFn: (stepId: number) => runApi.skipStep(runIdNum, stepId),
    onSuccess: invalidateRun,
  })
  const forceCompleteMutation = useMutation({
    mutationFn: ({ stepId, outputData }: { stepId: number; outputData: Record<string, any> }) =>
      runApi.forceCompleteStep(runIdNum, stepId, outputData),
    onSuccess: () => {
      setForceStep(null)
      setForceOutput('{}')
      setForceError('')
      invalidateRun()
    },
  })
  const [forceStep, setForceStep] = useState<any>(null)
  const forceCompleteDialogRef = useDialogA11y(() => setForceStep(null))
  const [forceOutput, setForceOutput] = useState('{}')
  const [forceError, setForceError] = useState('')
  const interventionErrorText = (m: any) =>
    (m?.error as any)?.response?.data?.detail || t('runMonitor.interventionFailed')

  // AI error diagnosis for the run-level error
  const [runAiDiagnosing, setRunAiDiagnosing] = useState(false)
  const [runAiDiagnosis, setRunAiDiagnosis] = useState<any>(null)
  const [runAiError, setRunAiError] = useState('')

  const handleAiDiagnoseRun = useCallback(async () => {
    if (!run?.error_message) return
    setRunAiDiagnosing(true)
    setRunAiError('')
    setRunAiDiagnosis(null)
    try {
      const failedStep = steps.find((s: any) => s.status === 'failed')
      const res = await aiApi.explainError({
        step_type: failedStep?.step_type || 'unknown',
        step_config: failedStep?.custom_data || run.input_data || {},
        error_message: run.error_message,
        input_data_sample: run.input_data,
      })
      setRunAiDiagnosis(res.data.result)
    } catch (err: any) {
      setRunAiError(err.response?.data?.detail || t('runMonitor.aiDiagnosisFailed'))
    } finally {
      setRunAiDiagnosing(false)
    }
  }, [run, steps, t])

  // Helpers
  const getStatusBadgeClass = (status: string) => {
    switch (status) {
      case 'completed': return 'badge-success'
      case 'failed': return 'badge-danger'
      case 'running': return 'badge-info'
      case 'waiting': return 'badge-warning'
      case 'cancelled': return 'badge-secondary'
      default: return 'badge-warning'
    }
  }

  const calculateDuration = (startedAt?: string, completedAt?: string) => {
    if (!startedAt || !completedAt) return '-'
    const start = new Date(startedAt).getTime()
    const end = new Date(completedAt).getTime()
    const seconds = Math.round((end - start) / 1000)
    if (seconds < 60) return `${seconds}s`
    if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${seconds % 60}s`
    return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`
  }

  if (isLoading) {
    return <div className="loading">{t('runMonitor.loading')}</div>
  }

  if (!run) {
    return <div className="error">{t('runMonitor.notFound')}</div>
  }

  return (
    <div>
      {/* Stats cards */}
      <div className="stats-grid">
        <div className="stat-card">
          <div className="stat-value">
            <span className={`badge ${getStatusBadgeClass(run.status)}`}>
              {run.status}
            </span>
            {isActiveStatus(run.status) && (
              <span style={{ marginLeft: '0.5rem', fontSize: '0.7rem', color: '#2980b9' }}>
                {t('runMonitor.polling')}
              </span>
            )}
          </div>
          <div className="stat-label">{t('runMonitor.status')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value">
            {calculateDuration(run.started_at, run.completed_at)}
          </div>
          <div className="stat-label">{t('runMonitor.duration')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value" style={{ fontSize: '1rem' }}>
            {new Date(run.created_at).toLocaleString()}
          </div>
          <div className="stat-label">{t('runMonitor.created')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value" style={{ fontSize: '1.2rem' }}>
            {completedSteps.length}
          </div>
          <div className="stat-label">{t('runMonitor.completed')}</div>
        </div>
        <div className="stat-card">
          <div className="stat-value" style={{ fontSize: '1.2rem', color: failedSteps.length > 0 ? '#e74c3c' : 'inherit' }}>
            {failedSteps.length}
          </div>
          <div className="stat-label">{t('runMonitor.failed')}</div>
        </div>
      </div>

      {/* Run-level error */}
      {run.error_message && (
        <div className="error" style={{ padding: '1rem', marginBottom: '1rem' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
            <strong style={{ fontSize: '1.1rem' }}>{t('runMonitor.runFailed')}</strong>
            <button
              className="btn btn-sm btn-warning"
              onClick={handleAiDiagnoseRun}
              disabled={runAiDiagnosing}
            >
              {runAiDiagnosing ? t('runMonitor.diagnosing') : t('runMonitor.aiDiagnose')}
            </button>
          </div>
          <pre style={{ marginTop: '0.5rem', background: 'var(--surface)', padding: '0.75rem', borderRadius: '4px', border: '1px solid #e74c3c' }}>
            {run.error_message}
          </pre>
          {runAiError && <div style={{ marginTop: '0.5rem', color: '#e74c3c' }}>{runAiError}</div>}
          {runAiDiagnosis && (
            <div style={{ marginTop: '0.75rem', padding: '0.75rem', background: '#fef9e7', borderRadius: '4px', border: '1px solid #f9e79f' }}>
              <strong>{t('runMonitor.aiDiagnosis')}</strong>
              {runAiDiagnosis.explanation && <p>{runAiDiagnosis.explanation}</p>}
              {runAiDiagnosis.root_cause && <p><strong>{t('runMonitor.rootCause')}</strong> {runAiDiagnosis.root_cause}</p>}
              {runAiDiagnosis.suggested_fix && <p><strong>{t('runMonitor.suggestedFix')}</strong> {runAiDiagnosis.suggested_fix}</p>}
            </div>
          )}
        </div>
      )}

      {/* Action buttons */}
      <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '1rem' }}>
        {canManage && (run.status === 'running' || run.status === 'pending') && (
          <button
            className="btn btn-danger"
            onClick={() => cancelMutation.mutate()}
            disabled={cancelMutation.isPending}
          >
            {cancelMutation.isPending ? t('runMonitor.cancelling') : t('runMonitor.cancelRun')}
          </button>
        )}
        {canManage && run.workflow_id != null && (
          <button
            className="btn btn-info"
            onClick={() => rerunMutation.mutate()}
            disabled={rerunMutation.isPending}
          >
            {rerunMutation.isPending ? t('runMonitor.rerunning') : t('runMonitor.rerun')}
          </button>
        )}
        {canManage && (run.status === 'running' || run.status === 'pending') && (
          <button
            className="btn btn-warning"
            onClick={() => pauseMutation.mutate()}
            disabled={pauseMutation.isPending}
          >
            {pauseMutation.isPending ? t('runMonitor.pausing') : t('runMonitor.pauseRun')}
          </button>
        )}
        {canManage && run.status === 'paused' && (
          <button
            className="btn btn-success"
            onClick={() => resumeMutation.mutate()}
            disabled={resumeMutation.isPending}
          >
            {resumeMutation.isPending ? t('runMonitor.resuming') : t('runMonitor.resumeRun')}
          </button>
        )}
        {canManage && run.status === 'failed' && firstFailedStepId != null && (
          <button
            className="btn btn-warning"
            onClick={() => replayMutation.mutate(firstFailedStepId)}
            disabled={replayMutation.isPending}
          >
            {replayMutation.isPending ? t('runMonitor.retryingStep') : t('runMonitor.retryFailedStep')}
          </button>
        )}
        {canManage && run.workflow_id != null && (
          <Link to={`/workflows/${run.workflow_id}`} className="btn btn-secondary">
            {t('runMonitor.backToWorkflow')}
          </Link>
        )}
        {firstFailedStepId && !focusStepId && (
          <Link to={`/runs/${run.id}?focus=${firstFailedStepId}`} className="btn btn-warning" title={t('runMonitor.jumpFailureShortcut')}>
            {t('runMonitor.jumpToFailure')}
          </Link>
        )}
        <button
          type="button"
          className="btn btn-secondary"
          onClick={refreshRun}
          title={t('runMonitor.refreshShortcut')}
        >
          {t('runMonitor.refresh')}
        </button>
      </div>
      <div style={{ fontSize: '0.75rem', color: '#7f8c8d', marginBottom: '1rem' }}>
        {t('runMonitor.shortcutsHint')}
      </div>

      <RunDiffPanel runId={runIdNum} />

      {replayMutation.isError && (
        <div className="error" style={{ marginBottom: '1rem' }}>
          {(replayMutation.error as any)?.response?.data?.detail || t('runMonitor.replayFailed')}
        </div>
      )}

      {[pauseMutation, resumeMutation, skipMutation].some((m) => m.isError) && (
        <div className="error" style={{ marginBottom: '1rem' }}>
          {interventionErrorText([pauseMutation, resumeMutation, skipMutation].find((m) => m.isError))}
        </div>
      )}

      {/* Date targets (Phase 4.3) — calendar deadlines alongside SLA/OLA tracking */}
      {dateTargets && dateTargets.length > 0 && (
        <div className="card" style={{ marginBottom: '1rem', padding: '1rem' }}>
          <h3 className="card-title" style={{ marginBottom: '0.5rem' }}>{t('runMonitor.dateTargets', { count: dateTargets.length })}</h3>
          <table className="table" style={{ fontSize: '0.85rem', marginBottom: 0 }}>
            <thead>
              <tr>
                <th>{t('runMonitor.colKey')}</th>
                <th>{t('runMonitor.status')}</th>
                <th>{t('runMonitor.colDue')}</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {dateTargets.map(target => (
                <tr key={target.id}>
                  <td><code>{target.target_key}</code></td>
                  <td><DateTargetBadge target={target} /></td>
                  <td>{new Date(target.target_datetime).toLocaleString()}</td>
                  <td style={{ textAlign: 'right' }}>
                    {target.step_id != null && (
                      <Link to={`/runs/${runIdNum}?focus=${target.step_id}`}>{t('runMonitor.goToStep')}</Link>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Graph view — WorkflowDesigner in readOnly mode */}
      {inspector && (
        <WorkflowDesigner
          readOnly
          inspectorData={inspector}
          focusStepId={focusStepId || firstFailedStepId}
          dateTargets={dateTargets}
        />
      )}

      {/* Collapsible raw details fallback */}
      <details style={{ marginTop: '1rem' }}>
        <summary style={{ cursor: 'pointer', fontWeight: 'bold', padding: '0.5rem 0' }}>
          {t('runMonitor.rawDetails')}
        </summary>

        <div className="card" style={{ marginTop: '0.5rem' }}>
          <h3 className="card-title">{t('runMonitor.inputData')}</h3>
          <pre style={{ background: 'var(--surface-alt)', padding: '1rem', borderRadius: '4px', overflow: 'auto', maxHeight: '300px', fontSize: '0.85rem' }}>
            {JSON.stringify(run.input_data, null, 2)}
          </pre>
        </div>

        <div className="card" style={{ marginTop: '0.5rem' }}>
          <h3 className="card-title">{t('runMonitor.outputData')}</h3>
          <pre style={{ background: 'var(--surface-alt)', padding: '1rem', borderRadius: '4px', overflow: 'auto', maxHeight: '300px', fontSize: '0.85rem' }}>
            {JSON.stringify(run.output_data, null, 2)}
          </pre>
        </div>

        <div className="card" style={{ marginTop: '0.5rem' }}>
          <h3 className="card-title">{t('runMonitor.stepInstances', { count: steps.length })}</h3>
          {steps.length > 0 ? (
            <table className="table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>{t('runMonitor.status')}</th>
                  <th>{t('runMonitor.colType')}</th>
                  <th>{t('runMonitor.colTitle')}</th>
                  <th>{t('runMonitor.duration')}</th>
                  <th>{t('runMonitor.colDateTarget')}</th>
                  <th>{t('runMonitor.colError')}</th>
                  <th>{t('runMonitor.colActions')}</th>
                </tr>
              </thead>
              <tbody>
                {steps.map((step: any) => {
                  const target = (dateTargets || []).find(
                    (t: DateTargetInfo) => t.step_id != null && Number(t.step_id) === Number(step.step_id)
                  )
                  return (
                    <tr key={step.id}>
                      <td>{step.position}</td>
                      <td><span className={`badge ${getStatusBadgeClass(step.status)}`}>{step.status}</span></td>
                      <td>{step.step_type}</td>
                      <td>{step.title || '-'}</td>
                      <td>{step.duration_seconds != null ? `${step.duration_seconds.toFixed(3)}s` : '-'}</td>
                      <td>{target ? <DateTargetBadge target={target} /> : '-'}</td>
                      <td style={{ maxWidth: '240px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {step.error_message || '-'}
                        {canManage && run.status === 'failed' && step.status === 'failed' && step.step_id != null && (
                          <button
                            className="btn btn-sm btn-warning"
                            style={{ marginLeft: '0.5rem' }}
                            onClick={() => replayMutation.mutate(step.step_id)}
                            disabled={replayMutation.isPending}
                          >
                            {t('runMonitor.retryStep')}
                          </button>
                        )}
                      </td>
                      <td style={{ whiteSpace: 'nowrap' }}>
                        {canManage && step.step_id != null && (
                          <>
                            {run.status === 'paused' && step.status === 'pending' && (
                              <button
                                className="btn btn-sm btn-secondary"
                                style={{ marginRight: '0.25rem' }}
                                onClick={() => skipMutation.mutate(step.step_id)}
                                disabled={skipMutation.isPending}
                              >
                                {skipMutation.isPending ? t('runMonitor.skipping') : t('runMonitor.skipStep')}
                              </button>
                            )}
                            {(run.status === 'paused' || run.status === 'failed') &&
                              (step.status === 'pending' || step.status === 'failed') && (
                                <button
                                  className="btn btn-sm btn-warning"
                                  onClick={() => {
                                    setForceStep(step)
                                    setForceOutput('{}')
                                    setForceError('')
                                    forceCompleteMutation.reset()
                                  }}
                                >
                                  {t('runMonitor.forceComplete')}
                                </button>
                              )}
                          </>
                        )}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          ) : (
            <p style={{ color: '#7f8c8d', padding: '1rem' }}>{t('runMonitor.noSteps')}</p>
          )}
        </div>
      </details>

      {/* T4.2 force-complete modal */}
      {forceStep && (
        <div
          style={{
            position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.4)',
            display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000,
          }}
          onClick={() => setForceStep(null)}
        >
          <div
            ref={forceCompleteDialogRef}
            className="card"
            style={{ maxWidth: '480px', width: '90%', padding: '1.25rem' }}
            onClick={(e) => e.stopPropagation()}
          >
            <h3 className="card-title" style={{ marginBottom: '0.5rem' }}>
              {t('runMonitor.forceCompleteTitle')}
            </h3>
            <p style={{ fontSize: '0.85rem', marginBottom: '0.75rem' }}>
              {forceStep.title || forceStep.step_type}: {t('runMonitor.forceCompleteHint')}
            </p>
            <label style={{ display: 'block', fontSize: '0.85rem', marginBottom: '0.25rem' }}>
              {t('runMonitor.forceCompleteOutput')}
            </label>
            <textarea
              value={forceOutput}
              onChange={(e) => setForceOutput(e.target.value)}
              rows={6}
              style={{ width: '100%', fontFamily: 'monospace', marginBottom: '0.5rem', padding: '0.5rem' }}
            />
            {(forceError || forceCompleteMutation.isError) && (
              <div className="error" style={{ marginBottom: '0.5rem' }}>
                {forceError || interventionErrorText(forceCompleteMutation)}
              </div>
            )}
            <div style={{ display: 'flex', gap: '0.5rem', justifyContent: 'flex-end' }}>
              <button className="btn btn-secondary" onClick={() => setForceStep(null)}>
                {t('common.cancel')}
              </button>
              <button
                className="btn btn-warning"
                disabled={forceCompleteMutation.isPending}
                onClick={() => {
                  let parsed: any
                  try {
                    parsed = forceOutput.trim() ? JSON.parse(forceOutput) : {}
                  } catch {
                    setForceError(t('runMonitor.invalidJson'))
                    return
                  }
                  if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
                    setForceError(t('runMonitor.invalidJson'))
                    return
                  }
                  setForceError('')
                  forceCompleteMutation.mutate({ stepId: forceStep.step_id, outputData: parsed })
                }}
              >
                {forceCompleteMutation.isPending ? t('runMonitor.forceCompleting') : t('runMonitor.forceCompleteConfirm')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
