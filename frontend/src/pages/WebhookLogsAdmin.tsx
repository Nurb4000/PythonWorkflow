import React, { useEffect, useMemo, useState } from 'react'
import { confirmDialog, alertDialog } from '../components/AppDialogs'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { adminApi } from '../services/api'
import { useTranslation } from '../i18n'

interface WebhookLogRow {
  id: number
  direction: 'incoming' | 'outgoing'
  event_type: string
  status: string
  success: boolean
  workflow_id: number | null
  run_id: number | null
  tenant_id: number | null
  endpoint: string
  method: string
  source_ip: string
  idempotency_key: string
  attempt: number
  max_attempts: number
  will_retry: boolean
  status_code: number | null
  duration_ms: number | null
  detail: string
  response_snippet: string
  discarded?: boolean
  created_at: string
}

interface WebhookLogDetail extends WebhookLogRow {
  request_payload: unknown
}

interface WebhookLogList {
  items: (WebhookLogRow & { dead_letter?: boolean })[]
  total: number
  page: number
  page_size: number
}

interface WebhookLogStats {
  total: number
  incoming: number
  outgoing: number
  success: number
  failed: number
  retries: number
  avg_duration_ms: number | null
  dead_letter?: number
}

interface RetryPolicy {
  max_retries: number
  base_delay: number
  max_delay: number
  timeout: number
}

interface RetryPoliciesResponse {
  defaults: RetryPolicy
  policies: Record<string, RetryPolicy>
}

interface RedactionSettings {
  redact_fields: string[]
  payload_chars: number
  store_payloads: boolean
}

interface RedactionResponse {
  defaults: RedactionSettings
  effective: RedactionSettings
}

interface SecretStatusResponse {
  secret_backend: string
  secret_key_fingerprint: string
  previous_keys_configured: number
  secrets: { key: string; source: string; encryption: string }[]
}

interface InboundWorkflow {
  id: number
  name: string
  description: string
  endpoint: string
  has_workflow_secret?: boolean
  secret_source?: 'workflow' | 'shared' | 'none'
}

interface InboundWebhooksResponse {
  items: InboundWorkflow[]
  total: number
  webhook_secret_configured: boolean
}

const SAMPLE_INBOUND_PAYLOAD = JSON.stringify({
  event: 'test',
  data: { message: 'Hello from the inbound webhook test' },
}, null, 2)

const PAGE_SIZE = 50

const statusClass = (row: WebhookLogRow) => {
  if (row.success) return 'badge-success'
  if (row.status === 'duplicate' || row.status === 'retry') return 'badge-info'
  return 'badge-danger'
}

const formatTime = (iso: string) => (iso ? new Date(iso).toLocaleString() : '-')

const DeadLetterPanel: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [q, setQ] = useState('')
  const [filters, setFilters] = useState({ q: '' })
  const [page, setPage] = useState(1)

  const { data, isLoading } = useQuery({
    queryKey: ['admin-webhook-dead-letter', filters, page],
    queryFn: async () => {
      const response = await adminApi.listDeadLetterWebhooks({
        q: filters.q || undefined,
        page,
        page_size: PAGE_SIZE,
      })
      return response.data as WebhookLogList
    },
  })

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['admin-webhook-dead-letter'] })
    queryClient.invalidateQueries({ queryKey: ['admin-webhook-logs'] })
    queryClient.invalidateQueries({ queryKey: ['admin-webhook-log-stats'] })
  }

  const retryMutation = useMutation({
    mutationFn: (id: number) => adminApi.retryWebhookLog(id),
    onSuccess: (response) => {
      const r = response.data
      void alertDialog(r.success ? t('webhooks.retrySucceeded', { attempt: r.attempt }) : t('webhooks.retryFailed', { detail: r.detail || 'delivery failed' }))
      invalidate()
    },
    onError: (err: any) => void alertDialog(err.response?.data?.detail || t('webhooks.retryFailedShort')),
  })

  const discardMutation = useMutation({
    mutationFn: (id: number) => adminApi.discardWebhookLog(id),
    onSuccess: () => invalidate(),
    onError: (err: any) => void alertDialog(err.response?.data?.detail || t('webhooks.discardFailed')),
  })

  const items = useMemo(() => data?.items || [], [data])
  const totalPages = Math.max(1, Math.ceil((data?.total || 0) / PAGE_SIZE))

  return (
    <div>
      <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>
        {t('webhooks.deadLetterDesc')}
      </p>
      <form
        onSubmit={(e) => { e.preventDefault(); setFilters({ q }); setPage(1) }}
        style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', margin: '1rem 0' }}
      >
        <input
          className="form-input"
          style={{ maxWidth: '300px' }}
          placeholder={t('webhooks.searchPlaceholder')}
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <button type="submit" className="btn btn-primary">{t('webhooks.filter')}</button>
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => { setQ(''); setFilters({ q: '' }); setPage(1) }}
        >
          {t('webhooks.clear')}
        </button>
      </form>

      {isLoading ? <p>{t('common.loading')}</p> : items.length === 0 ? (
        <p className="card">{t('webhooks.noDeadLetter')}</p>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table className="table">
            <thead>
              <tr>
                <th>{t('webhooks.time')}</th>
                <th>{t('webhooks.event')}</th>
                <th>{t('webhooks.endpoint')}</th>
                <th>{t('webhooks.attempts')}</th>
                <th>{t('webhooks.status')}</th>
                <th>Detail</th>
                <th>{t('webhooks.actions')}</th>
              </tr>
            </thead>
            <tbody>
              {items.map((row) => (
                <tr key={row.id}>
                  <td>{formatTime(row.created_at)}</td>
                  <td>{row.event_type}</td>
                  <td style={{ maxWidth: '280px', wordBreak: 'break-all' }}>{row.endpoint}</td>
                  <td>{row.attempt}/{row.max_attempts}</td>
                  <td>{row.status_code ?? '-'}</td>
                  <td style={{ maxWidth: '280px', wordBreak: 'break-word' }}>{row.detail || '-'}</td>
                  <td>
                    <div style={{ display: 'flex', gap: '0.35rem' }}>
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={retryMutation.isPending}
                        onClick={() => retryMutation.mutate(row.id)}
                      >
                        {t('webhooks.retry')}
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-secondary"
                        disabled={discardMutation.isPending}
                        onClick={() => discardMutation.mutate(row.id)}
                      >
                        {t('webhooks.discard')}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '1rem' }}>
        <button type="button" className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</button>
        <span>{t('webhooks.deadLetterPage', { page, total: totalPages, count: data?.total ?? 0 })}</span>
        <button type="button" className="btn btn-secondary" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>{t('common.next')}</button>
      </div>
    </div>
  )
}

const WebhookSettingsPanel: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()

  // Retry policy form
  const [endpoint, setEndpoint] = useState('')
  const [maxRetries, setMaxRetries] = useState('3')
  const [baseDelay, setBaseDelay] = useState('0.5')
  const [maxDelay, setMaxDelay] = useState('30')
  const [timeout, setTimeoutValue] = useState('10')

  // Redaction form
  const [redactFields, setRedactFields] = useState('')
  const [payloadChars, setPayloadChars] = useState('4000')
  const [storePayloads, setStorePayloads] = useState(true)
  const [redactionLoaded, setRedactionLoaded] = useState(false)

  // Rotated secret (shown once)
  const [newSecret, setNewSecret] = useState('')

  const { data: policies } = useQuery({
    queryKey: ['admin-webhook-retry-policies'],
    queryFn: async () => {
      const response = await adminApi.getWebhookRetryPolicies()
      return response.data as RetryPoliciesResponse
    },
  })

  const { data: redaction } = useQuery({
    queryKey: ['admin-webhook-redaction'],
    queryFn: async () => {
      const response = await adminApi.getWebhookRedaction()
      return response.data as RedactionResponse
    },
  })

  const { data: secretStatus } = useQuery({
    queryKey: ['admin-webhook-secret-status'],
    queryFn: async () => {
      const response = await adminApi.getSecretsStatus()
      return response.data as SecretStatusResponse
    },
  })

  useEffect(() => {
    if (redaction && !redactionLoaded) {
      const eff = redaction.effective
      setRedactFields((eff.redact_fields || []).join(', '))
      setPayloadChars(String(eff.payload_chars))
      setStorePayloads(!!eff.store_payloads)
      setRedactionLoaded(true)
    }
  }, [redaction, redactionLoaded])

  const policyMutation = useMutation({
    mutationFn: (data: any) => adminApi.saveWebhookRetryPolicy(data),
    onSuccess: () => {
      void alertDialog(t('webhooks.policySaved'))
      setEndpoint('')
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-retry-policies'] })
    },
    onError: (err: any) => void alertDialog(err.response?.data?.detail || t('webhooks.policySaveFailed')),
  })

  const deletePolicyMutation = useMutation({
    mutationFn: (ep: string) => adminApi.deleteWebhookRetryPolicy(ep),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin-webhook-retry-policies'] }),
    onError: (err: any) => void alertDialog(err.response?.data?.detail || t('webhooks.policyDeleteFailed')),
  })

  const redactionMutation = useMutation({
    mutationFn: (data: any) => adminApi.updateWebhookRedaction(data),
    onSuccess: () => {
      void alertDialog(t('webhooks.redactionSaved'))
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-redaction'] })
    },
    onError: (err: any) => void alertDialog(err.response?.data?.detail || t('webhooks.redactionSaveFailed')),
  })

  const rotateMutation = useMutation({
    mutationFn: () => adminApi.rotateWebhookSecret(),
    onSuccess: (response) => {
      setNewSecret(response.data.value || '')
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-secret-status'] })
    },
    onError: (err: any) => void alertDialog(err.response?.data?.detail || t('webhooks.rotateFailed')),
  })

  const policiesList = Object.entries(policies?.policies || {})
  const webhookSecretState = secretStatus?.secrets?.find((s) => s.key === 'webhook_secret')

  return (
    <div style={{ display: 'grid', gap: '1.25rem' }}>
      <div className="card">
        <h3>{t('webhooks.retryPolicy')}</h3>
        <p style={{ color: '#7f8c8d' }}>
          {policies?.defaults ? t('webhooks.retryDefaults', { attempts: policies.defaults.max_retries, base: policies.defaults.base_delay, max: policies.defaults.max_delay, timeout: policies.defaults.timeout }) : t('common.loading')}
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            policyMutation.mutate({
              endpoint,
              max_retries: Number(maxRetries),
              base_delay: Number(baseDelay),
              max_delay: Number(maxDelay),
              timeout: Number(timeout),
            })
          }}
          style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'flex-end' }}
        >
          <label style={{ flex: '1 1 260px' }}>
            {t('webhooks.endpointUrl')}
            <input
              className="form-input"
              placeholder="https://hooks.example.com/services/..."
              value={endpoint}
              onChange={(e) => setEndpoint(e.target.value)}
              required
            />
          </label>
          <label>
            {t('webhooks.maxAttempts')}
            <input className="form-input" style={{ width: '100px' }} type="number" min={1} max={10} value={maxRetries} onChange={(e) => setMaxRetries(e.target.value)} />
          </label>
          <label>
            {t('webhooks.baseDelay')}
            <input className="form-input" style={{ width: '110px' }} type="number" step="0.1" min={0} max={60} value={baseDelay} onChange={(e) => setBaseDelay(e.target.value)} />
          </label>
          <label>
            {t('webhooks.maxDelay')}
            <input className="form-input" style={{ width: '110px' }} type="number" step="0.1" min={0} max={600} value={maxDelay} onChange={(e) => setMaxDelay(e.target.value)} />
          </label>
          <label>
            {t('webhooks.timeout')}
            <input className="form-input" style={{ width: '110px' }} type="number" step="0.1" min={0.1} max={120} value={timeout} onChange={(e) => setTimeoutValue(e.target.value)} />
          </label>
          <button type="submit" className="btn btn-primary" disabled={policyMutation.isPending || !endpoint.trim()}>
            {t('webhooks.savePolicy')}
          </button>
        </form>

        {policiesList.length === 0 ? (
          <p style={{ marginTop: '0.75rem', color: '#7f8c8d' }}>{t('webhooks.noPolicies')}</p>
        ) : (
          <div style={{ overflowX: 'auto', marginTop: '0.75rem' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>{t('webhooks.endpoint')}</th>
                  <th>{t('webhooks.maxAttempts')}</th>
                  <th>{t('webhooks.baseDelay')}</th>
                  <th>{t('webhooks.maxDelay')}</th>
                  <th>{t('webhooks.timeout')}</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {policiesList.map(([key, policy]) => (
                  <tr key={key}>
                    <td style={{ maxWidth: '320px', wordBreak: 'break-all' }}>{key}</td>
                    <td>{policy.max_retries}</td>
                    <td>{policy.base_delay}s</td>
                    <td>{policy.max_delay}s</td>
                    <td>{policy.timeout}s</td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-sm btn-secondary"
                        disabled={deletePolicyMutation.isPending}
                        onClick={() => deletePolicyMutation.mutate(key)}
                      >
                        {t('webhooks.remove')}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h3>{t('webhooks.redaction')}</h3>
        <p style={{ color: '#7f8c8d' }}>
          {t('webhooks.redactionDesc')}
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            redactionMutation.mutate({
              redact_fields: redactFields,
              payload_chars: Number(payloadChars),
              store_payloads: storePayloads,
            })
          }}
          style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'flex-end' }}
        >
          <label style={{ flex: '1 1 260px' }}>
            {t('webhooks.extraFields')}
            <input
              className="form-input"
              placeholder="ssn, employee_id, iban"
              value={redactFields}
              onChange={(e) => setRedactFields(e.target.value)}
            />
          </label>
          <label>
            {t('webhooks.payloadCap')}
            <input
              className="form-input"
              style={{ width: '140px' }}
              type="number"
              min={256}
              max={50000}
              value={payloadChars}
              onChange={(e) => setPayloadChars(e.target.value)}
            />
          </label>
          <label style={{ display: 'flex', alignItems: 'center', gap: '0.4rem' }}>
            <input
              type="checkbox"
              checked={storePayloads}
              onChange={(e) => setStorePayloads(e.target.checked)}
            />
            {t('webhooks.storePayloads')}
          </label>
          <button type="submit" className="btn btn-primary" disabled={redactionMutation.isPending}>
            {t('webhooks.saveRedaction')}
          </button>
        </form>
      </div>

      <div className="card">
        <h3>{t('webhooks.signingSecret')}</h3>
        <p style={{ color: '#7f8c8d' }}>
          {t('webhooks.signingSecretDesc')}
        </p>
        {webhookSecretState && (
          <p style={{ marginBottom: '0.75rem' }}>
            {t('webhooks.secretSource', { source: webhookSecretState.source, encryption: webhookSecretState.encryption })}
            {secretStatus?.secret_backend && <> {t('webhooks.secretBackend', { backend: secretStatus.secret_backend })}</>}
          </p>
        )}
        <button
          type="button"
          className="btn btn-primary"
          disabled={rotateMutation.isPending || webhookSecretState?.source === 'external'}
          onClick={async () => {
            if (await confirmDialog(t('webhooks.rotateConfirm'))) {
              rotateMutation.mutate()
            }
          }}
        >
          {t('webhooks.rotate')}
        </button>
        {webhookSecretState?.source === 'external' && (
          <p style={{ marginTop: '0.5rem', color: '#7f8c8d' }}>
            {t('webhooks.externalSecret')}
          </p>
        )}
        {newSecret && (
          <div style={{ marginTop: '0.75rem' }}>
            <strong>{t('webhooks.newSecret')}</strong>
            <pre style={{ background: '#f4f6f7', padding: '0.75rem', overflowX: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
              {newSecret}
            </pre>
          </div>
        )}
      </div>
    </div>
  )
}

const InboundWebhookPanel: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [selectedId, setSelectedId] = useState<number | ''>('')
  const [payloadText, setPayloadText] = useState(SAMPLE_INBOUND_PAYLOAD)
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null)
  const [copied, setCopied] = useState(false)
  const [newSecret, setNewSecret] = useState('')
  const [workflowSecretInput, setWorkflowSecretInput] = useState('')
  const [newWorkflowSecret, setNewWorkflowSecret] = useState('')

  const { data, isLoading } = useQuery({
    queryKey: ['admin-inbound-webhooks'],
    queryFn: async () => {
      const response = await adminApi.listInboundWebhooks()
      return response.data as InboundWebhooksResponse
    },
  })

  const { data: secretStatus } = useQuery({
    queryKey: ['admin-webhook-secret-status'],
    queryFn: async () => {
      const response = await adminApi.getSecretsStatus()
      return response.data as SecretStatusResponse
    },
  })

  useEffect(() => {
    if (selectedId === '' && data?.items?.length) {
      setSelectedId(data.items[0].id)
    }
  }, [data, selectedId])

  const selected = data?.items?.find((item) => item.id === selectedId)

  const testMutation = useMutation({
    mutationFn: async () => {
      if (!selected) throw new Error('NO_WORKFLOW')
      let parsed: any
      try {
        parsed = JSON.parse(payloadText)
      } catch {
        throw new Error('INVALID_JSON')
      }
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('INVALID_JSON')
      }
      return adminApi.testInboundWebhook(selected.id, parsed)
    },
    onSuccess: (response) => {
      setTestResult({
        ok: true,
        text: t('webhooks.inboundTestSuccess', {
          runId: response.data?.run_id ?? '?',
          workflowId: response.data?.workflow_id ?? selected?.id,
        }),
      })
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-logs'] })
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-log-stats'] })
    },
    onError: (err: any) => {
      const fallback = err?.message === 'INVALID_JSON'
        ? t('webhooks.inboundInvalidJson')
        : t('webhooks.inboundTestFailed')
      setTestResult({ ok: false, text: err?.response?.data?.detail || fallback })
    },
  })

  const rotateMutation = useMutation({
    mutationFn: () => adminApi.rotateWebhookSecret(),
    onSuccess: (response) => {
      setNewSecret(response.data.value || '')
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-secret-status'] })
      queryClient.invalidateQueries({ queryKey: ['admin-inbound-webhooks'] })
    },
    onError: (err: any) => void alertDialog(err.response?.data?.detail || t('webhooks.rotateFailed')),
  })

  const setWorkflowSecretMutation = useMutation({
    mutationFn: (workflowId: number) =>
      adminApi.setInboundWebhookSecret(workflowId, workflowSecretInput.trim() || undefined),
    onSuccess: (response) => {
      setNewWorkflowSecret(response.data?.secret || '')
      setWorkflowSecretInput('')
      setTestResult(null)
      queryClient.invalidateQueries({ queryKey: ['admin-inbound-webhooks'] })
    },
    onError: (err: any) => void alertDialog(err.response?.data?.detail || t('webhooks.workflowSecretFailed')),
  })

  const clearWorkflowSecretMutation = useMutation({
    mutationFn: (workflowId: number) => adminApi.clearInboundWebhookSecret(workflowId),
    onSuccess: () => {
      setNewWorkflowSecret('')
      setTestResult(null)
      queryClient.invalidateQueries({ queryKey: ['admin-inbound-webhooks'] })
    },
    onError: (err: any) => void alertDialog(err.response?.data?.detail || t('webhooks.workflowSecretFailed')),
  })

  const webhookSecretState = secretStatus?.secrets?.find((s) => s.key === 'webhook_secret')
  const fullUrl = selected ? `${window.location.origin}${selected.endpoint}` : ''

  const copyUrl = async () => {
    if (!fullUrl) return
    try {
      await navigator.clipboard.writeText(fullUrl)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }

  return (
    <div style={{ display: 'grid', gap: '1.25rem' }}>
      <div className="card">
        <h3>{t('webhooks.inboundTitle')}</h3>
        <p style={{ color: '#7f8c8d' }}>{t('webhooks.inboundDesc')}</p>
        {isLoading ? (
          <p>{t('common.loading')}</p>
        ) : !data?.items?.length ? (
          <p>{t('webhooks.inboundEmpty')}</p>
        ) : (
          <div style={{ display: 'grid', gap: '0.9rem' }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('webhooks.inboundWorkflow')}</span>
              <select
                className="form-input"
                aria-label={t('webhooks.inboundWorkflow')}
                value={selectedId}
                onChange={(e) => {
                  setSelectedId(e.target.value ? Number(e.target.value) : '')
                  setTestResult(null)
                  setCopied(false)
                  setNewWorkflowSecret('')
                  setWorkflowSecretInput('')
                }}
              >
                {data.items.map((item) => (
                  <option key={item.id} value={item.id}>{item.name} (#{item.id})</option>
                ))}
              </select>
            </label>

            {selected && (
              <>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
                  <strong>{t('webhooks.inboundUrl')}</strong>
                  <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'center' }}>
                    <code style={{ background: '#f4f6f7', padding: '0.35rem 0.5rem', borderRadius: '4px', wordBreak: 'break-all' }}>
                      {fullUrl}
                    </code>
                    <button type="button" className="btn btn-sm btn-secondary" onClick={() => { void copyUrl() }}>
                      {t('webhooks.inboundCopy')}
                    </button>
                    {copied && <span style={{ color: '#155724' }}>{t('webhooks.inboundCopied')}</span>}
                  </div>
                  <small style={{ color: '#7f8c8d' }}>{t('webhooks.inboundAuthHint')}</small>
                </div>

                {(selected.secret_source || (data.webhook_secret_configured ? 'shared' : 'none')) === 'none' && (
                  <p style={{ color: '#856404', background: '#fff3cd', padding: '0.6rem', borderRadius: '4px', margin: 0 }}>
                    {t('webhooks.inboundNoSecret')}
                  </p>
                )}

                <div style={{ borderTop: '1px solid var(--border, #ddd)', paddingTop: '0.75rem', display: 'grid', gap: '0.5rem' }}>
                  <strong>{t('webhooks.workflowSecretTitle')}</strong>
                  <small style={{ color: '#7f8c8d' }}>
                    {t('webhooks.workflowSecretSource', { source: selected.secret_source || (data.webhook_secret_configured ? 'shared' : 'none') })}
                  </small>
                  <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
                    <span>{t('webhooks.workflowSecretInput')}</span>
                    <input
                      type="text"
                      className="form-input"
                      aria-label={t('webhooks.workflowSecretInput')}
                      value={workflowSecretInput}
                      onChange={(e) => setWorkflowSecretInput(e.target.value)}
                    />
                  </label>
                  <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      disabled={setWorkflowSecretMutation.isPending}
                      onClick={() => { setNewWorkflowSecret(''); setWorkflowSecretMutation.mutate(selected.id) }}
                    >
                      {selected.has_workflow_secret ? t('webhooks.workflowSecretRotate') : t('webhooks.workflowSecretSet')}
                    </button>
                    {selected.has_workflow_secret && (
                      <button
                        type="button"
                        className="btn btn-sm btn-warning"
                        disabled={clearWorkflowSecretMutation.isPending}
                        onClick={async () => {
                          if (await confirmDialog(t('webhooks.workflowSecretClearConfirm', { name: selected.name }))) {
                            clearWorkflowSecretMutation.mutate(selected.id)
                          }
                        }}
                      >
                        {t('webhooks.workflowSecretClear')}
                      </button>
                    )}
                  </div>
                  {newWorkflowSecret && (
                    <div>
                      <strong>{t('webhooks.workflowSecretSaved')}</strong>
                      <pre style={{ background: '#f4f6f7', padding: '0.75rem', overflowX: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
                        {newWorkflowSecret}
                      </pre>
                    </div>
                  )}
                </div>

                <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
                  <span>{t('webhooks.inboundPayload')}</span>
                  <textarea
                    className="form-input"
                    aria-label={t('webhooks.inboundPayload')}
                    rows={8}
                    value={payloadText}
                    onChange={(e) => setPayloadText(e.target.value)}
                    style={{ fontFamily: 'monospace', resize: 'vertical' }}
                  />
                </label>

                <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', alignItems: 'center' }}>
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={testMutation.isPending || selected.secret_source === 'none' || (!data.webhook_secret_configured && !selected.has_workflow_secret)}
                    onClick={() => { setTestResult(null); testMutation.mutate() }}
                  >
                    {testMutation.isPending ? t('webhooks.inboundSending') : t('webhooks.inboundSendTest')}
                  </button>
                </div>

                {testResult && (
                  <p
                    role="status"
                    style={{
                      margin: 0,
                      color: testResult.ok ? '#155724' : '#721c24',
                      background: testResult.ok ? '#d4edda' : '#f8d7da',
                      padding: '0.6rem',
                      borderRadius: '4px',
                    }}
                  >
                    {testResult.text}
                  </p>
                )}
              </>
            )}
          </div>
        )}
      </div>

      <div className="card">
        <h3>{t('webhooks.signingSecret')}</h3>
        <p style={{ color: '#7f8c8d' }}>{t('webhooks.signingSecretDesc')}</p>
        {webhookSecretState && (
          <p style={{ marginBottom: '0.75rem' }}>
            {t('webhooks.secretSource', { source: webhookSecretState.source, encryption: webhookSecretState.encryption })}
            {secretStatus?.secret_backend && <> {t('webhooks.secretBackend', { backend: secretStatus.secret_backend })}</>}
          </p>
        )}
        <button
          type="button"
          className="btn btn-primary"
          disabled={rotateMutation.isPending || webhookSecretState?.source === 'external'}
          onClick={async () => {
            if (await confirmDialog(t('webhooks.rotateConfirm'))) {
              rotateMutation.mutate()
            }
          }}
        >
          {t('webhooks.rotate')}
        </button>
        {webhookSecretState?.source === 'external' && (
          <p style={{ marginTop: '0.5rem', color: '#7f8c8d' }}>{t('webhooks.externalSecret')}</p>
        )}
        {newSecret && (
          <div style={{ marginTop: '0.75rem' }}>
            <strong>{t('webhooks.newSecret')}</strong>
            <pre style={{ background: '#f4f6f7', padding: '0.75rem', overflowX: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
              {newSecret}
            </pre>
          </div>
        )}
      </div>
    </div>
  )
}

export const WebhookLogsAdmin: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<'events' | 'inbound' | 'dead_letter' | 'settings'>('events')
  const [direction, setDirection] = useState('')
  const [status, setStatus] = useState('')
  const [q, setQ] = useState('')
  const [filters, setFilters] = useState({ direction: '', status: '', q: '' })
  const [page, setPage] = useState(1)
  const [selectedId, setSelectedId] = useState<number | null>(null)

  const { data: logs, isLoading } = useQuery({
    queryKey: ['admin-webhook-logs', filters, page],
    queryFn: async () => {
      const response = await adminApi.listWebhookLogs({
        direction: filters.direction || undefined,
        status: filters.status || undefined,
        q: filters.q || undefined,
        page,
        page_size: PAGE_SIZE,
      })
      return response.data as WebhookLogList
    },
  })

  const { data: stats } = useQuery({
    queryKey: ['admin-webhook-log-stats'],
    queryFn: async () => {
      const response = await adminApi.getWebhookLogStats(24)
      return response.data as WebhookLogStats
    },
    refetchInterval: 30000,
  })

  const { data: detail, isLoading: detailLoading } = useQuery({
    queryKey: ['admin-webhook-log-detail', selectedId],
    queryFn: async () => {
      const response = await adminApi.getWebhookLog(selectedId as number)
      return response.data as WebhookLogDetail
    },
    enabled: selectedId !== null,
  })

  const cleanupMutation = useMutation({
    mutationFn: (days: number) => adminApi.cleanupWebhookLogs(days),
    onSuccess: (response) => {
      void alertDialog(t('webhooks.cleanupDone', { count: response.data.deleted }))
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-logs'] })
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-log-stats'] })
    },
    onError: (err: any) => void alertDialog(err.response?.data?.detail || t('webhooks.cleanupFailed')),
  })

  const items = useMemo(() => logs?.items || [], [logs])
  const totalPages = Math.max(1, Math.ceil((logs?.total || 0) / PAGE_SIZE))

  const applyFilters = (e: React.FormEvent) => {
    e.preventDefault()
    setFilters({ direction, status, q })
    setPage(1)
  }

  const tabStyle = (active: boolean): React.CSSProperties => ({
    padding: '0.5rem 0.9rem',
    borderRadius: '6px',
    border: '1px solid #d5d8dc',
    cursor: 'pointer',
    background: active ? '#2c3e50' : '#fff',
    color: active ? '#fff' : '#2c3e50',
    fontWeight: active ? 600 : 400,
  })

  return (
    <div className="page-container">
      <h2>{t('webhooks.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>
        {t('webhooks.subtitle')}
      </p>

      <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', margin: '1rem 0' }}>
        <button type="button" style={tabStyle(tab === 'events')} onClick={() => setTab('events')}>{t('webhooks.tabEvents')}</button>
        <button type="button" style={tabStyle(tab === 'inbound')} onClick={() => setTab('inbound')}>{t('webhooks.tabInbound')}</button>
        <button type="button" style={tabStyle(tab === 'dead_letter')} onClick={() => setTab('dead_letter')}>
          {t('webhooks.tabDeadLetter')}{stats?.dead_letter ? ` (${stats.dead_letter})` : ''}
        </button>
        <button type="button" style={tabStyle(tab === 'settings')} onClick={() => setTab('settings')}>
          {t('webhooks.tabSettings')}
        </button>
      </div>

      {tab === 'events' && (
        <>
          <div style={{ display: 'flex', gap: '1rem', flexWrap: 'wrap', margin: '1rem 0' }}>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.total ?? '-'}</strong><div>{t('webhooks.events24h')}</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.incoming ?? '-'}</strong><div>{t('webhooks.incoming')}</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.outgoing ?? '-'}</strong><div>{t('webhooks.outgoing')}</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.failed ?? '-'}</strong><div>{t('webhooks.failed')}</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.dead_letter ?? '-'}</strong><div>{t('webhooks.deadLetter')}</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.retries ?? '-'}</strong><div>{t('webhooks.retries')}</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.avg_duration_ms ?? '-'}{stats?.avg_duration_ms != null ? ' ms' : ''}</strong><div>{t('webhooks.avgDuration')}</div></div>
          </div>

          <form onSubmit={applyFilters} style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', marginBottom: '1rem' }}>
            <select className="form-input" style={{ maxWidth: '150px' }} value={direction} onChange={(e) => setDirection(e.target.value)}>
              <option value="">All directions</option>
              <option value="incoming">Incoming</option>
              <option value="outgoing">Outgoing</option>
            </select>
            <select className="form-input" style={{ maxWidth: '150px' }} value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All statuses</option>
              <option value="success">Success</option>
              <option value="failed">Failed</option>
              <option value="rejected">Rejected</option>
              <option value="duplicate">Duplicate</option>
              <option value="retry">Retry</option>
            </select>
            <input
              className="form-input"
              style={{ maxWidth: '300px' }}
              placeholder={t('webhooks.searchPlaceholder')}
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
            <button type="submit" className="btn btn-primary">{t('webhooks.filter')}</button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                setDirection(''); setStatus(''); setQ('')
                setFilters({ direction: '', status: '', q: '' }); setPage(1)
              }}
            >
              {t('webhooks.clear')}
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ marginLeft: 'auto' }}
              onClick={async () => {
                if (await confirmDialog(t('webhooks.cleanupConfirm'))) {
                  cleanupMutation.mutate(30)
                }
              }}
              disabled={cleanupMutation.isPending}
            >
              {t('webhooks.cleanup')}
            </button>
          </form>

          {isLoading ? (
            <p>{t('common.loading')}</p>
          ) : items.length === 0 ? (
            <p className="card">{t('webhooks.noEvents')}</p>
          ) : (
            <div style={{ overflowX: 'auto' }}>
              <table className="table">
                <thead>
                  <tr>
                    <th>{t('webhooks.time')}</th>
                    <th>{t('webhooks.direction')}</th>
                    <th>{t('webhooks.event')}</th>
                    <th>{t('webhooks.status')}</th>
                    <th>{t('webhooks.endpoint')}</th>
                    <th>{t('webhooks.attempts')}</th>
                    <th>{t('webhooks.code')}</th>
                    <th>{t('webhooks.duration')}</th>
                    <th>{t('webhooks.run')}</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((row) => (
                    <tr key={row.id}>
                      <td>{formatTime(row.created_at)}</td>
                      <td>{row.direction}</td>
                      <td>{row.event_type}</td>
                      <td><span className={`badge ${statusClass(row)}`}>{row.status || (row.success ? 'success' : 'failed')}</span></td>
                      <td style={{ maxWidth: '240px', wordBreak: 'break-all' }}>{row.endpoint}</td>
                      <td>{row.attempt}/{row.max_attempts}</td>
                      <td>{row.status_code ?? '-'}</td>
                      <td>{row.duration_ms != null ? `${row.duration_ms} ms` : '-'}</td>
                      <td>{row.run_id != null ? <a href={`/runs/${row.run_id}`}>#{row.run_id}</a> : '-'}</td>
                      <td><button type="button" className="btn btn-sm btn-primary" onClick={() => setSelectedId(row.id)}>{t('webhooks.details')}</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '1rem' }}>
            <button type="button" className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</button>
            <span>{t('webhooks.eventsPage', { page, total: totalPages, count: logs?.total ?? 0 })}</span>
            <button type="button" className="btn btn-secondary" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>{t('common.next')}</button>
          </div>

          {selectedId !== null && (
            <div className="card" style={{ marginTop: '1.5rem' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <h3>Event #{selectedId}</h3>
                <button type="button" className="btn btn-sm btn-secondary" onClick={() => setSelectedId(null)}>{t('common.close')}</button>
              </div>
              {detailLoading ? <p>Loading...</p> : detail && (
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: '0.75rem' }}>
                  <div><strong>Source IP:</strong> {detail.source_ip || '-'}</div>
                  <div><strong>Idempotency key:</strong> {detail.idempotency_key || '-'}</div>
                  <div><strong>Workflow:</strong> {detail.workflow_id ?? '-'}</div>
                  <div><strong>Tenant:</strong> {detail.tenant_id ?? 'system'}</div>
                  <div><strong>Discarded:</strong> {detail.discarded ? 'yes' : 'no'}</div>
                  <div style={{ gridColumn: '1 / -1' }}><strong>Detail:</strong> {detail.detail || '-'}</div>
                  {detail.response_snippet && <div style={{ gridColumn: '1 / -1' }}><strong>Response:</strong> {detail.response_snippet}</div>}
                  <div style={{ gridColumn: '1 / -1' }}>
                    <strong>Request payload (redacted):</strong>
                    <pre style={{ background: '#f4f6f7', padding: '0.75rem', overflowX: 'auto' }}>
                      {JSON.stringify(detail.request_payload, null, 2)}
                    </pre>
                  </div>
                </div>
              )}
            </div>
          )}
        </>
      )}

      {tab === 'inbound' && <InboundWebhookPanel />}
      {tab === 'dead_letter' && <DeadLetterPanel />}
      {tab === 'settings' && <WebhookSettingsPanel />}
    </div>
  )
}
