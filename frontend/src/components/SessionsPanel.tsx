import React, { useState, useEffect } from 'react'
import axios from 'axios'
import { useTranslation } from '../i18n'

const API_URL = '/api'

interface Session {
  id: number
  created_at: string
  last_used_at: string
  expires_at: string
  is_successor: boolean
}

interface SessionsPanelProps {
  // Called after any change (revoke / sign-out-everywhere) so callers can refresh.
  onActivity?: () => void
  // Called after "Sign out everywhere" succeeds, so the caller can clear auth state.
  onSignOutAll?: () => void
}

/**
 * Active Sessions management (N6). Lists the current user's live refresh-token
 * sessions and lets them sign out an individual device (DELETE /auth/sessions/{id})
 * or sign out everywhere (POST /auth/logout-all). Backed entirely by the existing
 * server-side refresh-token store, so revoking a session blacklists it immediately.
 */
export const SessionsPanel: React.FC<SessionsPanelProps> = ({ onActivity, onSignOutAll }) => {
  const { t } = useTranslation()
  const [sessions, setSessions] = useState<Session[]>([])
  const [loading, setLoading] = useState(true)
  const [revokingId, setRevokingId] = useState<number | null>(null)
  const [signingOutAll, setSigningOutAll] = useState(false)
  const [message, setMessage] = useState<{ text: string; type: 'success' | 'error' } | null>(null)

  const loadSessions = async () => {
    setLoading(true)
    setMessage(null)
    try {
      const token = localStorage.getItem('token')
      const resp = await axios.get(`${API_URL}/auth/sessions`, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setSessions(Array.isArray(resp.data.sessions) ? resp.data.sessions : [])
    } catch (err: any) {
      setMessage({ text: err.response?.data?.detail || t('sessions.failedLoad'), type: 'error' })
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadSessions()
  }, [])

  const format = (iso?: string) => {
    if (!iso) return '—'
    const d = new Date(iso)
    return Number.isNaN(d.getTime()) ? String(iso) : d.toLocaleString()
  }

  const handleRevoke = async (id: number) => {
    setRevokingId(id)
    try {
      const token = localStorage.getItem('token')
      await axios.delete(`${API_URL}/auth/sessions/${id}`, {
        headers: { Authorization: `Bearer ${token}` }
      })
      setSessions(prev => prev.filter(s => s.id !== id))
      setMessage({ text: t('sessions.signedOutOne'), type: 'success' })
      onActivity?.()
    } catch (err: any) {
      setMessage({ text: err.response?.data?.detail || t('sessions.failedSignOutOne'), type: 'error' })
    } finally {
      setRevokingId(null)
    }
  }

  const handleSignOutAll = async () => {
    setSigningOutAll(true)
    setMessage(null)
    try {
      const token = localStorage.getItem('token')
      const resp: any = await axios.post(`${API_URL}/auth/logout-all`, {}, {
        headers: { Authorization: `Bearer ${token}` }
      })
      // The server revokes every refresh token; drop them locally too so the next
      // request 401s and the interceptor logs the user out cleanly.
      localStorage.removeItem('token')
      localStorage.removeItem('refreshToken')
      delete axios.defaults.headers.common['Authorization']
      setSessions([])
      onActivity?.()
      onSignOutAll?.()
      setMessage({ text: resp.data?.message || t('sessions.signedOutAll'), type: 'success' })
    } catch (err: any) {
      setMessage({ text: err.response?.data?.detail || t('sessions.failedSignOutAll'), type: 'error' })
    } finally {
      setSigningOutAll(false)
    }
  }

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '0.5rem' }}>
        <p style={{ color: '#6c757d', fontSize: '0.85rem', margin: 0 }}>
          {t('sessions.description')}
        </p>
        <button
          className="btn btn-sm btn-danger"
          onClick={handleSignOutAll}
          disabled={signingOutAll || loading}
          title={t('sessions.signOutTitle')}
        >
          {signingOutAll ? t('sessions.signingOut') : t('sessions.signOutEverywhere')}
        </button>
      </div>

      {loading ? (
        <p style={{ color: '#7f8c8d', marginTop: '0.75rem' }}>{t('sessions.loading')}</p>
      ) : sessions.length === 0 ? (
        <p style={{ color: '#7f8c8d', marginTop: '0.75rem' }}>{t('sessions.empty')}</p>
      ) : (
        <table className="table" style={{ marginTop: '0.75rem', fontSize: '0.85rem' }}>
          <thead>
            <tr>
              <th>{t('sessions.signedIn')}</th>
              <th>{t('sessions.lastUsed')}</th>
              <th>{t('sessions.expires')}</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {sessions.map((s) => (
              <tr key={s.id}>
                <td>{format(s.created_at)}</td>
                <td>{format(s.last_used_at)}</td>
                <td>{format(s.expires_at)}</td>
                <td style={{ textAlign: 'right' }}>
                  <button
                    className="btn btn-sm btn-danger"
                    onClick={() => handleRevoke(s.id)}
                    disabled={revokingId === s.id}
                  >
                    {revokingId === s.id ? t('sessions.signingOut') : t('sessions.revoke')}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {message && (
        <div className={message.type === 'success' ? 'badge badge-success' : 'error'} style={{ marginTop: '0.75rem' }}>
          {message.text}
        </div>
      )}
    </div>
  )
}
