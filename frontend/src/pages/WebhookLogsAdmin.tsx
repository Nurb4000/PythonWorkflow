import React, { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { adminApi } from '../services/api'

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

const PAGE_SIZE = 50

const statusClass = (row: WebhookLogRow) => {
  if (row.success) return 'badge-success'
  if (row.status === 'duplicate' || row.status === 'retry') return 'badge-info'
  return 'badge-danger'
}

const formatTime = (iso: string) => (iso ? new Date(iso).toLocaleString() : '-')

const DeadLetterPanel: React.FC = () => {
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
      alert(r.success ? `Retry succeeded (attempt ${r.attempt}).` : `Retry failed: ${r.detail || 'delivery failed'}`)
      invalidate()
    },
    onError: (err: any) => alert(err.response?.data?.detail || 'Retry failed'),
  })

  const discardMutation = useMutation({
    mutationFn: (id: number) => adminApi.discardWebhookLog(id),
    onSuccess: () => invalidate(),
    onError: (err: any) => alert(err.response?.data?.detail || 'Discard failed'),
  })

  const items = useMemo(() => data?.items || [], [data])
  const totalPages = Math.max(1, Math.ceil((data?.total || 0) / PAGE_SIZE))

  return (
    <div>
      <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>
        Failed outgoing deliveries whose latest attempt did not succeed. Entries leave this
        view after a successful retry or when discarded.
      </p>
      <form
        onSubmit={(e) => { e.preventDefault(); setFilters({ q }); setPage(1) }}
        style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', margin: '1rem 0' }}
      >
        <input
          className="form-input"
          style={{ maxWidth: '300px' }}
          placeholder="Search endpoint / detail / key..."
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <button type="submit" className="btn btn-primary">Filter</button>
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => { setQ(''); setFilters({ q: '' }); setPage(1) }}
        >
          Clear
        </button>
      </form>

      {isLoading ? <p>Loading...</p> : items.length === 0 ? (
        <p className="card">No dead-letter deliveries.</p>
      ) : (
        <div style={{ overflowX: 'auto' }}>
          <table className="table">
            <thead>
              <tr>
                <th>Time</th>
                <th>Event</th>
                <th>Endpoint</th>
                <th>Attempts</th>
                <th>Status</th>
                <th>Detail</th>
                <th>Actions</th>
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
                        Retry
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-secondary"
                        disabled={discardMutation.isPending}
                        onClick={() => discardMutation.mutate(row.id)}
                      >
                        Discard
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
        <button type="button" className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
        <span>Page {page} of {totalPages} — {data?.total ?? 0} dead-letter deliveries</span>
        <button type="button" className="btn btn-secondary" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>Next</button>
      </div>
    </div>
  )
}

const WebhookSettingsPanel: React.FC = () => {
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
      alert('Retry policy saved.')
      setEndpoint('')
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-retry-policies'] })
    },
    onError: (err: any) => alert(err.response?.data?.detail || 'Could not save retry policy'),
  })

  const deletePolicyMutation = useMutation({
    mutationFn: (ep: string) => adminApi.deleteWebhookRetryPolicy(ep),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['admin-webhook-retry-policies'] }),
    onError: (err: any) => alert(err.response?.data?.detail || 'Could not delete retry policy'),
  })

  const redactionMutation = useMutation({
    mutationFn: (data: any) => adminApi.updateWebhookRedaction(data),
    onSuccess: () => {
      alert('Redaction settings updated.')
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-redaction'] })
    },
    onError: (err: any) => alert(err.response?.data?.detail || 'Could not update redaction settings'),
  })

  const rotateMutation = useMutation({
    mutationFn: () => adminApi.rotateWebhookSecret(),
    onSuccess: (response) => {
      setNewSecret(response.data.value || '')
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-secret-status'] })
    },
    onError: (err: any) => alert(err.response?.data?.detail || 'Could not rotate signing secret'),
  })

  const policiesList = Object.entries(policies?.policies || {})
  const webhookSecretState = secretStatus?.secrets?.find((s) => s.key === 'webhook_secret')

  return (
    <div style={{ display: 'grid', gap: '1.25rem' }}>
      <div className="card">
        <h3>Per-endpoint retry policy</h3>
        <p style={{ color: '#7f8c8d' }}>
          Defaults: {policies?.defaults ? `${policies.defaults.max_retries} attempts, base delay ${policies.defaults.base_delay}s, max delay ${policies.defaults.max_delay}s, timeout ${policies.defaults.timeout}s` : 'loading...'}.
          Policies are stored under the endpoint URL with tokens and query strings removed.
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
            Endpoint URL
            <input
              className="form-input"
              placeholder="https://hooks.example.com/services/..."
              value={endpoint}
              onChange={(e) => setEndpoint(e.target.value)}
              required
            />
          </label>
          <label>
            Max attempts
            <input className="form-input" style={{ width: '100px' }} type="number" min={1} max={10} value={maxRetries} onChange={(e) => setMaxRetries(e.target.value)} />
          </label>
          <label>
            Base delay (s)
            <input className="form-input" style={{ width: '110px' }} type="number" step="0.1" min={0} max={60} value={baseDelay} onChange={(e) => setBaseDelay(e.target.value)} />
          </label>
          <label>
            Max delay (s)
            <input className="form-input" style={{ width: '110px' }} type="number" step="0.1" min={0} max={600} value={maxDelay} onChange={(e) => setMaxDelay(e.target.value)} />
          </label>
          <label>
            Timeout (s)
            <input className="form-input" style={{ width: '110px' }} type="number" step="0.1" min={0.1} max={120} value={timeout} onChange={(e) => setTimeoutValue(e.target.value)} />
          </label>
          <button type="submit" className="btn btn-primary" disabled={policyMutation.isPending || !endpoint.trim()}>
            Save policy
          </button>
        </form>

        {policiesList.length === 0 ? (
          <p style={{ marginTop: '0.75rem', color: '#7f8c8d' }}>No endpoint policies yet. All endpoints use the defaults.</p>
        ) : (
          <div style={{ overflowX: 'auto', marginTop: '0.75rem' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Endpoint</th>
                  <th>Max attempts</th>
                  <th>Base delay</th>
                  <th>Max delay</th>
                  <th>Timeout</th>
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
                        Remove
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
        <h3>Payload redaction</h3>
        <p style={{ color: '#7f8c8d' }}>
          Passwords, secrets, tokens, API keys and signatures are always masked. Add extra sensitive field names here.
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
            Extra sensitive fields (comma-separated)
            <input
              className="form-input"
              placeholder="ssn, employee_id, iban"
              value={redactFields}
              onChange={(e) => setRedactFields(e.target.value)}
            />
          </label>
          <label>
            Payload size cap (characters)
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
            Store payloads (off disables replay)
          </label>
          <button type="submit" className="btn btn-primary" disabled={redactionMutation.isPending}>
            Save redaction settings
          </button>
        </form>
      </div>

      <div className="card">
        <h3>Signing secret</h3>
        <p style={{ color: '#7f8c8d' }}>
          Signs outgoing deliveries and verifies inbound webhooks (X-Signature). Rotate when the secret may have leaked.
        </p>
        {webhookSecretState && (
          <p style={{ marginBottom: '0.75rem' }}>
            Source: <strong>{webhookSecretState.source}</strong> | Encryption: <strong>{webhookSecretState.encryption}</strong>
            {secretStatus?.secret_backend && <> | Secret backend: <strong>{secretStatus.secret_backend}</strong></>}
          </p>
        )}
        <button
          type="button"
          className="btn btn-primary"
          disabled={rotateMutation.isPending || webhookSecretState?.source === 'external'}
          onClick={() => {
            if (window.confirm('Rotate the shared webhook signing secret? Existing clients must be updated with the new secret.')) {
              rotateMutation.mutate()
            }
          }}
        >
          Rotate signing secret
        </button>
        {webhookSecretState?.source === 'external' && (
          <p style={{ marginTop: '0.5rem', color: '#7f8c8d' }}>
            The secret comes from the external secret backend. Rotate it there instead.
          </p>
        )}
        {newSecret && (
          <div style={{ marginTop: '0.75rem' }}>
            <strong>New signing secret (shown once):</strong>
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
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<'events' | 'dead_letter' | 'settings'>('events')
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
      alert(`Deleted ${response.data.deleted} old log entries.`)
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-logs'] })
      queryClient.invalidateQueries({ queryKey: ['admin-webhook-log-stats'] })
    },
    onError: (err: any) => alert(err.response?.data?.detail || 'Cleanup failed'),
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
      <h2>Webhook Execution Log</h2>
      <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>
        Inbound invocations and outbound delivery attempts, including retries and idempotency keys.
        Payloads are redacted and size-capped before storage.
      </p>

      <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', margin: '1rem 0' }}>
        <button type="button" style={tabStyle(tab === 'events')} onClick={() => setTab('events')}>Events</button>
        <button type="button" style={tabStyle(tab === 'dead_letter')} onClick={() => setTab('dead_letter')}>
          Dead-letter{stats?.dead_letter ? ` (${stats.dead_letter})` : ''}
        </button>
        <button type="button" style={tabStyle(tab === 'settings')} onClick={() => setTab('settings')}>
          Settings &amp; policies
        </button>
      </div>

      {tab === 'events' && (
        <>
          <div style={{ display: 'flex', gap: '1rem', flexWrap: 'wrap', margin: '1rem 0' }}>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.total ?? '-'}</strong><div>Events (24h)</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.incoming ?? '-'}</strong><div>Incoming</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.outgoing ?? '-'}</strong><div>Outgoing</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.failed ?? '-'}</strong><div>Failed</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.dead_letter ?? '-'}</strong><div>Dead-letter</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.retries ?? '-'}</strong><div>Retries</div></div>
            <div className="card" style={{ minWidth: '130px' }}><strong>{stats?.avg_duration_ms ?? '-'}{stats?.avg_duration_ms != null ? ' ms' : ''}</strong><div>Avg duration</div></div>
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
              placeholder="Search endpoint / detail / key..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
            <button type="submit" className="btn btn-primary">Filter</button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                setDirection(''); setStatus(''); setQ('')
                setFilters({ direction: '', status: '', q: '' }); setPage(1)
              }}
            >
              Clear
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              style={{ marginLeft: 'auto' }}
              onClick={() => {
                if (window.confirm('Delete webhook log entries older than 30 days?')) {
                  cleanupMutation.mutate(30)
                }
              }}
              disabled={cleanupMutation.isPending}
            >
              Cleanup older than 30 days
            </button>
          </form>

          {isLoading ? (
            <p>Loading...</p>
          ) : items.length === 0 ? (
            <p className="card">No webhook events found.</p>
          ) : (
            <div style={{ overflowX: 'auto' }}>
              <table className="table">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Direction</th>
                    <th>Event</th>
                    <th>Status</th>
                    <th>Endpoint</th>
                    <th>Attempts</th>
                    <th>Code</th>
                    <th>Duration</th>
                    <th>Run</th>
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
                      <td><button type="button" className="btn btn-sm btn-primary" onClick={() => setSelectedId(row.id)}>Details</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '1rem' }}>
            <button type="button" className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
            <span>Page {page} of {totalPages} — {logs?.total ?? 0} events</span>
            <button type="button" className="btn btn-secondary" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>Next</button>
          </div>

          {selectedId !== null && (
            <div className="card" style={{ marginTop: '1.5rem' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <h3>Event #{selectedId}</h3>
                <button type="button" className="btn btn-sm btn-secondary" onClick={() => setSelectedId(null)}>Close</button>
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

      {tab === 'dead_letter' && <DeadLetterPanel />}
      {tab === 'settings' && <WebhookSettingsPanel />}
    </div>
  )
}
