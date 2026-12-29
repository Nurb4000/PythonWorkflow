/**
 * T3.3: Multi-factor authentication (TOTP) setup and disable modal.
 */
import React, { useEffect, useState } from 'react'
import axios from 'axios'
import { useTranslation } from '../i18n'

const API_URL = '/api'

const authHeaders = () => ({
  Authorization: `Bearer ${localStorage.getItem('token')}`,
})

const errorMessage = (error: unknown, fallback: string): string => {
  if (axios.isAxiosError(error)) {
    const detail = (error.response?.data as { detail?: string } | undefined)?.detail
    return detail || error.message
  }
  return fallback
}

interface SetupData {
  secret: string
  otpauth_url: string
  issuer: string
  digits: number
  period: number
}

export const MfaModal: React.FC<{ onClose: () => void }> = ({ onClose }) => {
  const { t } = useTranslation()
  const [loading, setLoading] = useState(true)
  const [enabled, setEnabled] = useState(false)
  const [setupData, setSetupData] = useState<SetupData | null>(null)
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  useEffect(() => {
    let active = true
    const load = async () => {
      try {
        const res = await axios.get(`${API_URL}/auth/mfa/status`, { headers: authHeaders() })
        if (active) setEnabled(Boolean(res.data?.mfa_enabled))
      } catch (err) {
        if (active) setError(errorMessage(err, t('mfa.statusFailed')))
      } finally {
        if (active) setLoading(false)
      }
    }
    load()
    return () => { active = false }
  }, [])

  const startSetup = async () => {
    setError('')
    setMessage('')
    setBusy(true)
    try {
      const res = await axios.post(`${API_URL}/auth/mfa/setup`, {}, { headers: authHeaders() })
      setSetupData(res.data as SetupData)
      setCode('')
    } catch (err) {
      setError(errorMessage(err, t('mfa.setupFailed')))
    } finally {
      setBusy(false)
    }
  }

  const handleEnable = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setMessage('')
    setBusy(true)
    try {
      await axios.post(`${API_URL}/auth/mfa/enable`, { code }, { headers: authHeaders() })
      setEnabled(true)
      setSetupData(null)
      setCode('')
      setMessage(t('mfa.enabledMsg'))
    } catch (err) {
      setError(errorMessage(err, t('mfa.enableFailed')))
    } finally {
      setBusy(false)
    }
  }

  const handleDisable = async (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setMessage('')
    setBusy(true)
    try {
      await axios.post(`${API_URL}/auth/mfa/disable`, { password, code }, { headers: authHeaders() })
      setEnabled(false)
      setPassword('')
      setCode('')
      setMessage(t('mfa.disabledMsg'))
    } catch (err) {
      setError(errorMessage(err, t('mfa.disableFailed')))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div style={{
      position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
      background: 'rgba(0,0,0,0.5)', display: 'flex',
      alignItems: 'center', justifyContent: 'center', zIndex: 1000,
    }} onClick={onClose}>
      <div className="card modal-card" style={{ maxWidth: '520px', width: '90%' }} onClick={e => e.stopPropagation()}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
          <h3 className="card-title" style={{ margin: 0 }}>{t('mfa.title')}</h3>
          <button type="button" className="btn btn-sm btn-secondary" onClick={onClose}>
            {t('mfa.close')}
          </button>
        </div>

        {loading && <div className="loading">{t('mfa.loading')}</div>}
        {error && <div className="error" role="alert">{error}</div>}
        {message && <div className="success" role="status">{message}</div>}

        {!loading && (
          <>
            <p style={{ marginTop: 0 }}>
              {enabled ? t('mfa.statusEnabled') : t('mfa.statusDisabled')}
            </p>

            {enabled && (
              <form onSubmit={handleDisable}>
                <h4>{t('mfa.disableTitle')}</h4>
                <p style={{ fontSize: '0.9rem', color: 'var(--text-muted)' }}>{t('mfa.disableHint')}</p>
                <div className="form-group">
                  <label className="form-label">{t('mfa.passwordLabel')}</label>
                  <input
                    type="password"
                    className="form-input"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                  />
                </div>
                <div className="form-group">
                  <label className="form-label">{t('mfa.codeLabel')}</label>
                  <input
                    type="text"
                    className="form-input"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    placeholder={t('mfa.codePlaceholder')}
                    required
                  />
                </div>
                <button type="submit" className="btn btn-danger" disabled={busy}>
                  {busy ? t('mfa.disabling') : t('mfa.disableButton')}
                </button>
              </form>
            )}

            {!enabled && !setupData && (
              <button type="button" className="btn btn-primary" onClick={startSetup} disabled={busy}>
                {busy ? t('mfa.starting') : t('mfa.setupButton')}
              </button>
            )}

            {!enabled && setupData && (
              <form onSubmit={handleEnable}>
                <ol style={{ paddingLeft: '1.25rem', fontSize: '0.9rem' }}>
                  <li>{t('mfa.setupStep1')}</li>
                  <li>{t('mfa.setupStep2', { issuer: setupData.issuer })}</li>
                  <li>{t('mfa.setupStep3')}</li>
                </ol>
                <div className="form-group">
                  <label className="form-label">{t('mfa.secretLabel')}</label>
                  <input
                    type="text"
                    className="form-input"
                    readOnly
                    value={setupData.secret}
                    onFocus={(e) => e.target.select()}
                    style={{ fontFamily: 'monospace', letterSpacing: '0.05em' }}
                  />
                </div>
                <div className="form-group">
                  <label className="form-label">{t('mfa.otpauthLabel')}</label>
                  <input
                    type="text"
                    className="form-input"
                    readOnly
                    value={setupData.otpauth_url}
                    onFocus={(e) => e.target.select()}
                    style={{ fontFamily: 'monospace', fontSize: '0.75rem' }}
                  />
                </div>
                <div className="form-group">
                  <label className="form-label">{t('mfa.codeLabel')}</label>
                  <input
                    type="text"
                    className="form-input"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    placeholder={t('mfa.codePlaceholder')}
                    required
                  />
                </div>
                <div style={{ display: 'flex', gap: '0.5rem' }}>
                  <button type="submit" className="btn btn-success" disabled={busy}>
                    {busy ? t('mfa.enabling') : t('mfa.enableButton')}
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => { setSetupData(null); setCode('') }}
                  >
                    {t('mfa.cancel')}
                  </button>
                </div>
              </form>
            )}
          </>
        )}
      </div>
    </div>
  )
}
