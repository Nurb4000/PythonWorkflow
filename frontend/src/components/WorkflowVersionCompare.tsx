import React, { useEffect, useState } from 'react'
import { workflowApi } from '../services/api'
import { useTranslation } from '../i18n'

export interface VersionOption {
  id: number
  version_number: number
  label?: string
}

interface ValueChange {
  path: string
  kind: 'added' | 'removed' | 'changed'
  before: any
  after: any
}

interface StepRow {
  index: number
  status: 'added' | 'removed' | 'changed' | 'unchanged'
  title: string
  step_type: string
  changes: ValueChange[]
}

interface VersionCompare {
  workflow_id: number
  from_version: { id: number; version_number: number; label: string }
  to_version: { id: number; version_number: number; label: string }
  field_changes: ValueChange[]
  steps: StepRow[]
  summary: {
    identical: boolean
    fields_changed: number
    steps_added: number
    steps_removed: number
    steps_changed: number
    steps_unchanged: number
    steps_total: number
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

export function WorkflowVersionCompare({
  workflowId,
  versions,
}: {
  workflowId: number
  versions: VersionOption[]
}) {
  const { t } = useTranslation()
  const [fromId, setFromId] = useState('')
  const [toId, setToId] = useState('')
  const [result, setResult] = useState<VersionCompare | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (versions.length === 0) return
    const sorted = [...versions].sort((a, b) => a.version_number - b.version_number)
    const oldest = String(sorted[0].id)
    const newest = String(sorted[sorted.length - 1].id)
    setFromId((prev) => (versions.some((v) => String(v.id) === prev) ? prev : oldest))
    setToId((prev) => (versions.some((v) => String(v.id) === prev) ? prev : newest))
  }, [versions])

  const compare = async () => {
    const from = parseInt(fromId, 10)
    const to = parseInt(toId, 10)
    if (!from || !to) return
    setLoading(true)
    setError(null)
    try {
      const res = await workflowApi.compareVersions(workflowId, from, to)
      setResult(res.data)
    } catch (err: any) {
      setResult(null)
      setError(err?.response?.data?.detail || t('workflowVersions.compareFailed'))
    } finally {
      setLoading(false)
    }
  }

  const renderChanges = (changes: ValueChange[]) => (
    <table className="table" style={{ marginTop: '0.5rem' }}>
      <thead>
        <tr>
          <th>{t('workflowVersions.comparePath')}</th>
          <th>{t('workflowVersions.compareBefore')}</th>
          <th>{t('workflowVersions.compareAfter')}</th>
        </tr>
      </thead>
      <tbody>
        {changes.map((change) => (
          <tr key={`${change.kind}-${change.path}`}>
            <td>
              <code>{change.path}</code>
              <div style={{ fontSize: '0.7rem', color: '#7f8c8d' }}>
                {t(`runMonitor.diffKind.${change.kind}`)}
              </div>
            </td>
            <td><code style={{ whiteSpace: 'pre-wrap' }}>{formatValue(change.before)}</code></td>
            <td><code style={{ whiteSpace: 'pre-wrap' }}>{formatValue(change.after)}</code></td>
          </tr>
        ))}
      </tbody>
    </table>
  )

  const versionOptionLabel = (v: VersionOption) =>
    `v${v.version_number}${v.label ? ` — ${v.label}` : ''}`

  return (
    <div className="card" style={{ marginTop: '1rem' }}>
      <h4 style={{ marginTop: 0 }}>{t('workflowVersions.compareTitle')}</h4>
      <div style={{ display: 'flex', gap: '0.75rem', alignItems: 'center', flexWrap: 'wrap' }}>
        <label htmlFor="version-compare-from" style={{ fontSize: '0.875rem' }}>
          {t('workflowVersions.compareFrom')}
        </label>
        <select
          id="version-compare-from"
          className="input"
          value={fromId}
          onChange={(e) => setFromId(e.target.value)}
        >
          {[...versions].sort((a, b) => a.version_number - b.version_number).map((v) => (
            <option key={v.id} value={v.id}>{versionOptionLabel(v)}</option>
          ))}
        </select>
        <label htmlFor="version-compare-to" style={{ fontSize: '0.875rem' }}>
          {t('workflowVersions.compareTo')}
        </label>
        <select
          id="version-compare-to"
          className="input"
          value={toId}
          onChange={(e) => setToId(e.target.value)}
        >
          {[...versions].sort((a, b) => a.version_number - b.version_number).map((v) => (
            <option key={v.id} value={v.id}>{versionOptionLabel(v)}</option>
          ))}
        </select>
        <button
          type="button"
          className="btn btn-sm btn-primary"
          onClick={compare}
          disabled={loading || !fromId || !toId}
        >
          {loading ? t('workflowVersions.comparing') : t('workflowVersions.compare')}
        </button>
      </div>

      {error && <div className="error" style={{ marginTop: '0.75rem' }}>{error}</div>}

      {result && (
        <div style={{ marginTop: '1rem' }}>
          <div style={{ marginBottom: '0.5rem', fontWeight: 600 }}>
            {result.summary.identical
              ? t('workflowVersions.compareIdentical')
              : t('workflowVersions.compareSummary', {
                  fields: result.summary.fields_changed,
                  changed: result.summary.steps_changed,
                  added: result.summary.steps_added,
                  removed: result.summary.steps_removed,
                })}
          </div>

          <div>
            <strong>{t('workflowVersions.compareFields')}</strong>
            {result.field_changes.length === 0 ? (
              <div style={{ fontSize: '0.85rem', color: '#7f8c8d' }}>
                {t('workflowVersions.compareNoChanges')}
              </div>
            ) : renderChanges(result.field_changes)}
          </div>

          <div style={{ marginTop: '0.75rem' }}>
            <strong>{t('workflowVersions.compareSteps')}</strong>
            <table className="table" style={{ marginTop: '0.5rem' }}>
              <thead>
                <tr>
                  <th>#</th>
                  <th>{t('workflowVersions.compareStep')}</th>
                  <th>{t('workflowVersions.compareStatus')}</th>
                  <th>{t('workflowVersions.compareDetails')}</th>
                </tr>
              </thead>
              <tbody>
                {result.steps.map((step) => (
                  <tr key={step.index} style={{ opacity: step.status === 'unchanged' ? 0.65 : 1 }}>
                    <td>{step.index + 1}</td>
                    <td>
                      {step.title || step.step_type || '—'}
                      <div style={{ fontSize: '0.7rem', color: '#7f8c8d' }}>{step.step_type}</div>
                    </td>
                    <td>{t(`workflowVersions.compareStepStatus.${step.status}`)}</td>
                    <td>
                      {step.changes.length === 0
                        ? '—'
                        : renderChanges(step.changes)}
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
