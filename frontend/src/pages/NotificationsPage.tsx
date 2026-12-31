import React, { useMemo, useState } from 'react'
import { confirmDialog, alertDialog } from '../components/AppDialogs'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useAuth } from '../components/Auth'
import { hasRole } from '../utils/roles'
import { notificationApi } from '../services/api'
import { useTranslation } from '../i18n'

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
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const { user } = useAuth()
  const isAdminOrDev = hasRole(user, 'admin', 'developer')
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
      void alertDialog(t('notifications.markedRead', { count: res.data?.marked_read ?? 0 }))
      invalidate()
    },
  })

  const items = useMemo(() => data?.notifications || [], [data])
  const totalPages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE))
  const unreadOnPage = items.filter((n) => !n.is_read).length

  return (
    <div className="page-container">
      <h2>{t('notifications.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>
        {t('notifications.subtitle')}
        {unreadData != null && (
          <span> {t('notifications.unread', { count: unreadData.unread })}</span>
        )}
      </p>

      <div className="nav-tabs" style={{ marginBottom: '1rem' }}>
        <button
          className={`nav-tab ${tab === 'notifications' ? 'active' : ''}`}
          onClick={() => setTab('notifications')}
        >
          {t('notifications.tabNotifications')}
        </button>
        <button
          className={`nav-tab ${tab === 'channels' ? 'active' : ''}`}
          onClick={() => setTab('channels')}
          disabled={!isAdminOrDev}
          title={isAdminOrDev ? '' : t('common.adminOnly')}
        >
          {t('notifications.tabChannels')}
        </button>
      </div>

      {tab === 'notifications' && (
        <>
          <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', alignItems: 'center', marginBottom: '1rem' }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
              <input type="checkbox" checked={onlyUnread} onChange={(e) => { setOnlyUnread(e.target.checked); setPage(1) }} />
              {t('notifications.onlyUnread')}
            </label>
            <input
              className="form-input"
              style={{ maxWidth: '220px' }}
              placeholder={t('notifications.filterPlaceholder')}
              value={typeFilter}
              onChange={(e) => { setTypeFilter(e.target.value); setPage(1) }}
            />
            <button
              type="button"
              className="btn btn-secondary"
              disabled={markAllMutation.isPending}
              onClick={() => markAllMutation.mutate()}
            >
              {t('notifications.markAllRead')}
            </button>
          </div>

          {isLoading ? (
            <p>{t('notifications.loading')}</p>
          ) : items.length === 0 ? (
            <p style={{ color: '#7f8c8d' }}>{onlyUnread ? t('notifications.empty') : t('notifications.empty')}</p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>{t('notifications.titleColumn')}</th>
                  <th>{t('notifications.type')}</th>
                  <th>{t('notifications.related')}</th>
                  <th>{t('notifications.time')}</th>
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
                          {t('notifications.markRead')}
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        style={{ marginLeft: '0.5rem' }}
                        onClick={async () => {
                          if (await confirmDialog(t('notifications.deleteConfirm'))) deleteMutation.mutate(n.id)
                        }}
                      >
                        {t('notifications.delete')}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', marginTop: '1rem' }}>
            <button type="button" className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>{t('common.previous')}</button>
            <span>{t('notifications.pageSummary', { page, total: totalPages, count: data?.total ?? 0, unread: unreadOnPage })}</span>
            <button type="button" className="btn btn-secondary" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>{t('common.next')}</button>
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
  const { t } = useTranslation()
  const qc = useQueryClient()
  const [slack, setSlack] = useState('')
  const [teams, setTeams] = useState('')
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
        teams_webhook_url: teams || null,
        webhook_url: webhook || null,
        webhook_secret: secret || null,
        routing: Object.keys(routing).length ? routing : null,
      })
    },
    onSuccess: () => {
      void alertDialog(t('notifications.channelSaved'))
      qc.invalidateQueries({ queryKey: ['notification-channels'] })
    },
    onError: (err: any) => void alertDialog(err.response?.data?.detail || err.message || t('notifications.saveFailed')),
  })

  const runTest = async (channel: string) => {
    setTesting(channel)
    try {
      const res = await testChannel(channel)
      void alertDialog(t('notifications.testSent', { channel, results: JSON.stringify(res.data?.results, null, 2) }))
    } catch (e: any) {
      void alertDialog(t('notifications.testFailed', { detail: e.response?.data?.detail || e.message }))
    } finally {
      setTesting(null)
    }
  }

  const channels = data?.channels || []

  return (
    <div>
      <h3>{t('notifications.channelsTitle')}</h3>
      <p style={{ color: '#7f8c8d' }}>
        {t('notifications.channelsDesc')}
      </p>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '0.75rem', marginBottom: '1rem' }}>
        {channels.map((c) => (
          <div key={c.type} className="card">
            <strong>{c.name || c.type}</strong>
            <div>
              <span className={`badge ${c.configured ? 'badge-success' : 'badge-danger'}`}>
                {c.configured ? t('notifications.configured') : t('notifications.notConfigured')}
              </span>
            </div>
            <button
              type="button"
              className="btn btn-sm btn-secondary"
              style={{ marginTop: '0.5rem' }}
              disabled={testing !== null}
              onClick={() => runTest(c.type)}
            >
              {testing === c.type ? t('notifications.testing') : t('notifications.test')}
            </button>
          </div>
        ))}
      </div>

      <div className="card" style={{ maxWidth: '640px' }}>
        <h4>{t('notifications.configuration')}</h4>
        <div style={{ display: 'grid', gap: '0.5rem', marginBottom: '0.75rem' }}>
          <input aria-label={t('notifications.slackPlaceholder')} className="form-input" placeholder={t('notifications.slackPlaceholder')} value={slack} onChange={(e) => setSlack(e.target.value)} />
          <input aria-label={t('notifications.teamsPlaceholder')} className="form-input" placeholder={t('notifications.teamsPlaceholder')} value={teams} onChange={(e) => setTeams(e.target.value)} />
          <input aria-label={t('notifications.webhookPlaceholder')} className="form-input" placeholder={t('notifications.webhookPlaceholder')} value={webhook} onChange={(e) => setWebhook(e.target.value)} />
          <input className="form-input" type="password" placeholder={t('notifications.secretPlaceholder')} value={secret} onChange={(e) => setSecret(e.target.value)} />
        </div>
        <label style={{ display: 'block', fontWeight: '600', marginBottom: '0.25rem' }}>
          {t('notifications.routing')}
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
          {saveMutation.isPending ? t('notifications.saving') : t('notifications.saveChannel')}
        </button>
      </div>
    </div>
  )
}
