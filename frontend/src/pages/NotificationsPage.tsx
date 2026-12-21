import React, { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useAuth } from '../components/Auth'
import { notificationApi } from '../services/api'

interface NotificationRow {
  id: number
  title: string
  message: string
  type: string
  is_read: boolean
  related_entity_type: string | null
  related_entity_id: number | null
  created_at: string
}

interface NotificationList {
  notifications: NotificationRow[]
  total: number
  page: number
  page_size: number
}

interface ChannelStatus {
  type: string
  name: string
  configured: boolean
}

const PAGE_SIZE = 25

const typeBadge = (type: string) => {
  const t = (type || '').toLowerCase()
  if (t.includes('fail') || t.includes('error') || t.includes('breach')) return 'badge-danger'
  if (t.includes('assign') || t.includes('task')) return 'badge-info'
  if (t.includes('export') || t.includes('ready')) return 'badge-success'
  return 'badge-neutral'
}

const relLabel = (n: NotificationRow) => {
  if (!n.related_entity_type) return null
  if (n.related_entity_id == null) return n.related_entity_type
  return `${n.related_entity_type} #${n.related_entity_id}`
}

export const NotificationsPage: React.FC = () => {
  const queryClient = useQueryClient()
  const { user } = useAuth()
  const isAdminOrDev = user?.role === 'admin' || user?.role === 'developer'
  const [page, setPage] = useState(1)
  const [onlyUnread, setOnlyUnread] = useState(false)
  const [typeFilter, setTypeFilter] = useState('')
  const [tab, setTab] = useState<'notifications' | 'channels'>('notifications')

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['notifications'] })
    queryClient.invalidateQueries({ queryKey: ['notification-unread'] })
  }

  const { data, isLoading } = useQuery({
    queryKey: ['notifications', page, onlyUnread, typeFilter],
    queryFn: async () => {
      const res = await notificationApi.list({
        page,
        page_size: PAGE_SIZE,
        unread: onlyUnread || undefined,
        type: typeFilter || undefined,
      })
      return res.data as NotificationList
    },
  })

  const { data: unreadData } = useQuery({
    queryKey: ['notification-unread'],
    queryFn: async () => (await notificationApi.unreadCount()).data as { unread: number },
    refetchInterval: 30000,
  })

  const { data: channelsData } = useQuery({
    queryKey: ['notification-channels'],
    queryFn: async () => (await notificationApi.channels()).data as {
      channels: ChannelStatus[]
      routing: Record<string, string[]>
    },
  })

  const markReadMutation = useMutation({
    mutationFn: (id: number) => notificationApi.markRead(id),
    onSuccess: invalidate,
  })
  const deleteMutation = useMutation({
    mutationFn: (id: number) => notificationApi.delete(id),
    onSuccess: invalidate,
  })
  const markAllMutation = useMutation({
    mutationFn: () => notificationApi.markAllRead(),
    onSuccess: (res: any) => {
      alert(`Marked ${res.data?.marked_read ?? 0} as read.`)
      invalidate()
    },
  })

  const items = useMemo(() => data?.notifications || [], [data])
  const totalPages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE))
  const unreadOnPage = items.filter((n) => !n.is_read).length

  return (
    <div className="page-container">
      <h2>Notifications</h2>
      <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>
        Task assignments, SLA/OLA breaches, export alerts, and webhook failures are surfaced here.
        {unreadData != null && (
          <span> You have <strong>{unreadData.unread}</strong> unread.</span>
        )}
      </p>

      <div className="nav-tabs" style={{ marginBottom: '1rem' }}>
        <button
          className={`nav-tab ${tab === 'notifications' ? 'active' : ''}`}
          onClick={() => setTab('notifications')}
        >
          Notifications
        </button>
        <button
          className={`nav-tab ${tab === 'channels' ? 'active' : ''}`}
          onClick={() => setTab('channels')}
          disabled={!isAdminOrDev}
          title={isAdminOrDev ? '' : 'Admin/developer only'}
        >
          Channels
        </button>
      </div>

      {tab === 'notifications' && (
        <>
          <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'center', marginBottom: '1rem' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
              <input type="checkbox" checked={onlyUnread} onChange={(e) => { setOnlyUnread(e.target.checked); setPage(1) }} />
              Unread only
            </label>
            <input
              className="form-input"
              style={{ maxWidth: '220px' }}
              placeholder="Filter by type…"
              value={typeFilter}
              onChange={(e) => { setTypeFilter(e.target.value); setPage(1) }}
            />
            <button
              type="button"
              className="btn btn-secondary"
              disabled={markAllMutation.isPending}
              onClick={() => markAllMutation.mutate()}
            >
              Mark all as read
            </button>
          </div>

          {isLoading ? (
            <p>Loading notifications…</p>
          ) : items.length === 0 ? (
            <p style={{ color: '#7f8c8d' }}>No notifications{onlyUnread ? ' (unread)' : ''} yet.</p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Type</th>
                  <th>Related</th>
                  <th>Time</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {items.map((n) => (
                  <tr key={n.id} style={{ background: n.is_read ? 'transparent' : '#fffbe6' }}>
                    <td>
                      <div style={{ fontWeight: n.is_read ? 'normal' : '600' }}>
                        {n.title || '(no title)'}
                      </div>
                      {n.message && (
                        <div style={{ color: '#566b75', fontSize: '0.9rem', marginTop: '0.25rem' }}>
                          {n.message}
                        </div>
                      )}
                    </td>
                    <td><span className={`badge ${typeBadge(n.type)}`}>{n.type || 'general'}</span></td>
                    <td style={{ color: '#7f8c8d' }}>{relLabel(n) || '-'}</td>
                    <td style={{ color: '#7f8c8d', whiteSpace: 'nowrap' }}>
                      {new Date(n.created_at).toLocaleString()}
                    </td>
                    <td style={{ whiteSpace: 'nowrap' }}>
                      {!n.is_read && (
                        <button
                          type="button"
                          className="btn btn-sm btn-secondary"
                          onClick={() => markReadMutation.mutate(n.id)}
                        >
                          Mark read
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        style={{ marginLeft: '0.5rem' }}
                        onClick={() => {
                          if (window.confirm('Delete this notification?')) deleteMutation.mutate(n.id)
                        }}
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '1rem' }}>
            <button type="button" className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
            <span>Page {page} of {totalPages} — {data?.total ?? 0} notifications ({unreadOnPage} unread on this page)</span>
            <button type="button" className="btn btn-secondary" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>Next</button>
          </div>
        </>
      )}

      {tab === 'channels' && (
        <ChannelManagement data={channelsData} testChannel={(channel: string) => notificationApi.testChannel(channel)} />
      )}
    </div>
  )
}

interface ChannelMgmtProps {
  data: { channels: ChannelStatus[]; routing: Record<string, string[]> } | undefined
  testChannel: (channel: string) => Promise<any>
}

const ChannelManagement: React.FC<ChannelMgmtProps> = ({ data, testChannel }) => {
  const qc = useQueryClient()
  const [slack, setSlack] = useState('')
  const [webhook, setWebhook] = useState('')
  const [secret, setSecret] = useState('')
  const [routingText, setRoutingText] = useState('{}')
  const [testing, setTesting] = useState<string | null>(null)

  const saveMutation = useMutation({
    mutationFn: () => {
      let routing: Record<string, string[]> = {}
      try {
        routing = JSON.parse(routingText)
      } catch (e) {
        throw new Error(`Routing must be valid JSON, e.g. {"workflow_failed": ["slack", "webhook"]}`)
      }
      return notificationApi.updateChannels({
        slack_webhook_url: slack || null,
        webhook_url: webhook || null,
        webhook_secret: secret || null,
        routing: Object.keys(routing).length ? routing : null,
      })
    },
    onSuccess: () => {
      alert('Channel settings saved.')
      qc.invalidateQueries({ queryKey: ['notification-channels'] })
    },
    onError: (err: any) => alert(err.response?.data?.detail || err.message || 'Save failed'),
  })

  const runTest = async (channel: string) => {
    setTesting(channel)
    try {
      const res = await testChannel(channel)
      alert(`Test sent through ${channel}:\n${JSON.stringify(res.data?.results, null, 2)}`)
    } catch (e: any) {
      alert(`Test failed: ${e.response?.data?.detail || e.message}`)
    } finally {
      setTesting(null)
    }
  }

  const channels = data?.channels || []

  return (
    <div>
      <h3>External channels</h3>
      <p style={{ color: '#7f8c8d' }}>
        Configure where notifications are delivered. Secrets are encrypted at rest.
      </p>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '0.75rem', marginBottom: '1rem' }}>
        {channels.map((c) => (
          <div key={c.type} className="card">
            <strong>{c.name || c.type}</strong>
            <div>
              <span className={`badge ${c.configured ? 'badge-success' : 'badge-danger'}`}>
                {c.configured ? 'configured' : 'not configured'}
              </span>
            </div>
            <button
              type="button"
              className="btn btn-sm btn-secondary"
              style={{ marginTop: '0.5rem' }}
              disabled={testing !== null}
              onClick={() => runTest(c.type)}
            >
              {testing === c.type ? 'Testing…' : 'Test'}
            </button>
          </div>
        ))}
      </div>

      <div className="card" style={{ maxWidth: '640px' }}>
        <h4>Configuration</h4>
        <div style={{ display: 'grid', gap: '0.5rem', marginBottom: '0.75rem' }}>
          <input className="form-input" placeholder="Slack webhook URL" value={slack} onChange={(e) => setSlack(e.target.value)} />
          <input className="form-input" placeholder="Generic outgoing webhook URL" value={webhook} onChange={(e) => setWebhook(e.target.value)} />
          <input className="form-input" type="password" placeholder="Webhook signing secret (leave blank to keep)" value={secret} onChange={(e) => setSecret(e.target.value)} />
        </div>
        <label style={{ display: 'block', fontWeight: '600', marginBottom: '0.25rem' }}>
          Routing ({'{"type": ["channel", ...]}'})
        </label>
        <textarea
          className="form-input"
          rows={3}
          value={routingText}
          onChange={(e) => setRoutingText(e.target.value)}
          style={{ fontFamily: 'monospace' }}
        />
        <button
          type="button"
          className="btn btn-primary"
          style={{ marginTop: '0.75rem' }}
          disabled={saveMutation.isPending}
          onClick={() => saveMutation.mutate()}
        >
          {saveMutation.isPending ? 'Saving…' : 'Save channel settings'}
        </button>
      </div>
    </div>
  )
}
