import React, { useState } from 'react'
import { runApi } from '../services/api'
import { useTranslation } from '../i18n'

interface ValueChange {
  path: string
  kind: 'added' | 'removed' | 'changed'
  before: any
  after: any
}

interface StepDiff {
  only_in: 'a' | 'b' | null
  step_id: number | null
  title: string
  step_type: string
  position: number
  status_a: string | null
  status_b: string | null
  status_changed?: boolean
  duration_a: number | null
  duration_b: number | null
  route_a: any[]
  route_b: any[]
  route_changed?: boolean
  error_a: string | null
  error_b: string | null
  error_changed?: boolean
  input_changes: ValueChange[]
  output_changes: ValueChange[]
  changed: boolean
}

interface RunSide {
  id: number
  workflow_name: string
  status: string
  duration_seconds: number | null
  error_message: string
}

interface RunDiff {
  same_workflow: boolean
  run_a: RunSide
  run_b: RunSide
  input_changes: ValueChange[]
  output_changes: ValueChange[]
  error_changed: boolean
  steps: StepDiff[]
  summary: {
    identical: boolean
    status_changed: boolean
    input_changed: boolean
    output_changed: boolean
    error_changed: boolean
    steps_total: number
    steps_changed: number
    steps_unchanged: number
    steps_only_a: number
    steps_only_b: number
  }
}

function formatValue(value: any): string {
  if (typeof value === 'string') return value
  if (value === undefined) return '—'
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

function formatDuration(value: number | null | undefined): string {
  return value == null ? '—' : `${value}s`
}

export function RunDiffPanel({ runId }: { runId: number }) {
  const { t } = useTranslation()
  const [otherId, setOtherId] = useState('')
  const [diff, setDiff] = useState<RunDiff | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const compare = async () => {
    const parsed = parseInt(otherId, 10)
    if (!parsed || parsed <= 0) {
      setError(t('runMonitor.diffInvalidId'))
      return
    }
    setLoading(true)
    setError(null)
    try {
      const res = await runApi.diff(runId, parsed)
      setDiff(res.data)
    } catch (err: any) {
      setDiff(null)
      setError(err?.response?.data?.detail || t('runMonitor.diffFailed'))
    } finally {
      setLoading(false)
    }
  }

  const renderChanges = (changes: ValueChange[]) => (
    <table className="table" style={{ marginTop: '0.5rem' }}>
      <thead>
        <tr>
          <th>{t('runMonitor.diffColPath')}</th>
          <th>{t('runMonitor.diffColBefore')}</th>
          <th>{t('runMonitor.diffColAfter')}</th>
        </tr>
      </thead>
      <tbody>
        {changes.map((change) => (
          <tr key={`${change.kind}-${change.path}`}>
            <td>
              <code>{change.path}</code>
              <div style={{ fontSize: '0.7rem', color: '#7f8c8d' }}>{t(`runMonitor.diffKind.${change.kind}`)}</div>
            </td>
            <td><code style={{ whiteSpace: 'pre-wrap' }}>{formatValue(change.before)}</code></td>
            <td><code style={{ whiteSpace: 'pre-wrap' }}>{formatValue(change.after)}</code></td>
          </tr>
        ))}
      </tbody>
    </table>
  )

  return (
    <div className="card" style={{ marginBottom: '1rem' }}>
      <h3 style={{ marginTop: 0 }}>{t('runMonitor.diffTitle')}</h3>
      <p style={{ fontSize: '0.85rem', color: '#7f8c8d', marginTop: 0 }}>
        {t('runMonitor.diffHint')}
      </p>
      <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
        <label htmlFor="run-diff-other-id" style={{ fontSize: '0.875rem' }}>
          {t('runMonitor.diffOtherRun')}
        </label>
        <input
          id="run-diff-other-id"
          className="input"
          type="number"
          min={1}
          value={otherId}
          onChange={(e) => setOtherId(e.target.value)}
          style={{ width: '9rem' }}
        />
        <button
          type="button"
          className="btn btn-primary"
          onClick={compare}
          disabled={loading || !otherId.trim()}
        >
          {loading ? t('runMonitor.diffLoading') : t('runMonitor.diffCompare')}
        </button>
      </div>

      {error && (
        <div className="error" style={{ marginTop: '0.75rem' }}>{error}</div>
      )}

      {diff && (
        <div style={{ marginTop: '1rem' }}>
          <div style={{ marginBottom: '0.5rem', fontWeight: 600 }}>
            {diff.summary.identical
              ? t('runMonitor.diffIdentical')
              : t('runMonitor.diffSummary', {
                  changed: diff.summary.steps_changed,
                  total: diff.summary.steps_total,
                })}
          </div>

          <table className="table">
            <thead>
              <tr>
                <th>{t('runMonitor.diffRun')}</th>
                <th>{t('runMonitor.diffStatus')}</th>
                <th>{t('runMonitor.diffDuration')}</th>
                <th>{t('runMonitor.diffError')}</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>#{diff.run_a.id}</td>
                <td>{diff.run_a.status}</td>
                <td>{formatDuration(diff.run_a.duration_seconds)}</td>
                <td>{diff.run_a.error_message || '—'}</td>
              </tr>
              <tr>
                <td>#{diff.run_b.id}</td>
                <td>{diff.run_b.status}</td>
                <td>{formatDuration(diff.run_b.duration_seconds)}</td>
                <td>{diff.run_b.error_message || '—'}</td>
              </tr>
            </tbody>
          </table>

          <div style={{ marginTop: '0.75rem' }}>
            <strong>{t('runMonitor.diffInput')}</strong>
            {diff.input_changes.length === 0
              ? <div style={{ fontSize: '0.85rem', color: '#7f8c8d' }}>{t('runMonitor.diffNoChanges')}</div>
              : renderChanges(diff.input_changes)}
          </div>

          <div style={{ marginTop: '0.75rem' }}>
            <strong>{t('runMonitor.diffOutput')}</strong>
            {diff.output_changes.length === 0
              ? <div style={{ fontSize: '0.85rem', color: '#7f8c8d' }}>{t('runMonitor.diffNoChanges')}</div>
              : renderChanges(diff.output_changes)}
          </div>

          <div style={{ marginTop: '0.75rem' }}>
            <strong>{t('runMonitor.diffSteps')}</strong>
            <table className="table" style={{ marginTop: '0.5rem' }}>
              <thead>
                <tr>
                  <th>{t('runMonitor.diffStep')}</th>
                  <th>{t('runMonitor.diffStatus')}</th>
                  <th>{t('runMonitor.diffDuration')}</th>
                  <th>{t('runMonitor.diffRoute')}</th>
                  <th>{t('runMonitor.diffDetails')}</th>
                </tr>
              </thead>
              <tbody>
                {diff.steps.map((step) => (
                  <tr key={`${step.step_id ?? 'pos'}-${step.position}`} style={{ opacity: step.changed ? 1 : 0.65 }}>
                    <td>
                      {step.title || step.step_type || `#${step.position}`}
                      <div style={{ fontSize: '0.7rem', color: '#7f8c8d' }}>
                        {step.step_type}
                        {step.only_in === 'a' && ` · ${t('runMonitor.diffOnlyA')}`}
                        {step.only_in === 'b' && ` · ${t('runMonitor.diffOnlyB')}`}
                      </div>
                    </td>
                    <td>
                      {step.status_a ?? '—'} → {step.status_b ?? '—'}
                    </td>
                    <td>
                      {formatDuration(step.duration_a)} → {formatDuration(step.duration_b)}
                    </td>
                    <td>
                      {formatValue(step.route_a)} → {formatValue(step.route_b)}
                    </td>
                    <td>
                      {!step.changed && '—'}
                      {step.changed && (
                        <div style={{ fontSize: '0.8rem' }}>
                          {step.output_changes.length > 0 && (
                            <div>{t('runMonitor.diffOutputChanges', { count: step.output_changes.length })}</div>
                          )}
                          {step.input_changes.length > 0 && (
                            <div>{t('runMonitor.diffInputChanges', { count: step.input_changes.length })}</div>
                          )}
                          {step.route_changed && <div>{t('runMonitor.diffRouteChanged')}</div>}
                          {step.error_changed && (
                            <div>{t('runMonitor.diffErrorChanged')}: {step.error_b || '—'}</div>
                          )}
                        </div>
                      )}
                      {step.output_changes.length > 0 && renderChanges(step.output_changes)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
