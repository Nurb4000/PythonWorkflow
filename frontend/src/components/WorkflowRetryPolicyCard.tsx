import React, { useEffect, useState } from 'react'
import { workflowApi } from '../services/api'
import { useTranslation } from '../i18n'

interface RetryPolicy {
  enabled?: boolean
  max_retries?: number
  delay_seconds?: number
  backoff_multiplier?: number
}

interface WorkflowRetryPolicyCardProps {
  workflowId: number
  config: Record<string, any>
  onSaved?: () => void
}

export function WorkflowRetryPolicyCard({
  workflowId,
  config,
  onSaved,
}: WorkflowRetryPolicyCardProps) {
  const { t } = useTranslation()
  const policy: RetryPolicy = config?.retry_policy || {}
  const [maxRetries, setMaxRetries] = useState(String(policy.max_retries ?? 0))
  const [delaySeconds, setDelaySeconds] = useState(String(policy.delay_seconds ?? 0))
  const [multiplier, setMultiplier] = useState(String(policy.backoff_multiplier ?? 1))
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const next: RetryPolicy = config?.retry_policy || {}
    setMaxRetries(String(next.max_retries ?? 0))
    setDelaySeconds(String(next.delay_seconds ?? 0))
    setMultiplier(String(next.backoff_multiplier ?? 1))
  }, [config])

  const save = async () => {
    const max = parseInt(maxRetries, 10)
    const delay = parseFloat(delaySeconds)
    const mult = parseFloat(multiplier)
    if (Number.isNaN(max) || max < 0 || max > 10) {
      setError(t('workflowRetry.invalidRetries'))
      return
    }
    if (Number.isNaN(delay) || delay < 0 || delay > 86400) {
      setError(t('workflowRetry.invalidDelay'))
      return
    }
    if (Number.isNaN(mult) || mult < 1 || mult > 10) {
      setError(t('workflowRetry.invalidMultiplier'))
      return
    }
    setSaving(true)
    setError(null)
    setSaved(false)
    try {
      const nextConfig = {
        ...(config || {}),
        retry_policy: {
          enabled: max > 0,
          max_retries: max,
          delay_seconds: delay,
          backoff_multiplier: mult,
        },
      }
      await workflowApi.update(workflowId, { config: nextConfig })
      setSaved(true)
      onSaved?.()
    } catch (err: any) {
      setError(err?.response?.data?.detail || t('workflowRetry.saveFailed'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="card" style={{ marginTop: '1rem' }}>
      <h3 className="card-title">{t('workflowRetry.title')}</h3>
      <p style={{ color: '#7f8c8d', marginTop: '-0.5rem', marginBottom: '1rem' }}>
        {t('workflowRetry.intro')}
      </p>
      <div style={{ display: 'flex', gap: '1rem', flexWrap: 'wrap', alignItems: 'flex-end' }}>
        <div>
          <label htmlFor="retry-max" style={{ display: 'block', fontSize: '0.85rem' }}>
            {t('workflowRetry.maxRetries')}
          </label>
          <input
            id="retry-max"
            className="input"
            type="number"
            min={0}
            max={10}
            value={maxRetries}
            onChange={(e) => setMaxRetries(e.target.value)}
            style={{ width: '8rem' }}
          />
        </div>
        <div>
          <label htmlFor="retry-delay" style={{ display: 'block', fontSize: '0.85rem' }}>
            {t('workflowRetry.delaySeconds')}
          </label>
          <input
            id="retry-delay"
            className="input"
            type="number"
            min={0}
            max={86400}
            value={delaySeconds}
            onChange={(e) => setDelaySeconds(e.target.value)}
            style={{ width: '9rem' }}
          />
        </div>
        <div>
          <label htmlFor="retry-multiplier" style={{ display: 'block', fontSize: '0.85rem' }}>
            {t('workflowRetry.backoffMultiplier')}
          </label>
          <input
            id="retry-multiplier"
            className="input"
            type="number"
            min={1}
            max={10}
            step={0.1}
            value={multiplier}
            onChange={(e) => setMultiplier(e.target.value)}
            style={{ width: '8rem' }}
          />
        </div>
        <button type="button" className="btn btn-primary" onClick={save} disabled={saving}>
          {saving ? t('workflowRetry.saving') : t('workflowRetry.save')}
        </button>
      </div>
      {saved && (
        <div style={{ marginTop: '0.75rem', color: '#27ae60' }}>{t('workflowRetry.saved')}</div>
      )}
      {error && <div className="error" style={{ marginTop: '0.75rem' }}>{error}</div>}
    </div>
  )
}
