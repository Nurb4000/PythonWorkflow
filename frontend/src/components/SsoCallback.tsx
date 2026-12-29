/**
 * T3.4: OIDC single sign-on callback page.
 *
 * The backend redirects here with either a short-lived one-time exchange code
 * or an error message. The code is traded for normal tokens via
 * POST /auth/oidc/exchange, then the user is sent to their default page.
 */
import React, { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import axios from 'axios'
import { useAuth, roleDefaultPath } from './Auth'
import { useTranslation } from '../i18n'

const API_URL = '/api'

export const SsoCallback: React.FC = () => {
  const { t } = useTranslation()
  const { loginWithTokens } = useAuth()
  const navigate = useNavigate()
  const [error, setError] = useState('')
  const started = useRef(false)

  useEffect(() => {
    if (started.current) return
    started.current = true
    const params = new URLSearchParams(window.location.search)
    const err = params.get('error')
    if (err) {
      setError(err)
      return
    }
    const code = params.get('code')
    if (!code) {
      setError(t('sso.missingCode'))
      return
    }
    ;(async () => {
      try {
        const res = await axios.post(`${API_URL}/auth/oidc/exchange`, { code })
        const { access_token, refresh_token, user } = res.data
        const result = await loginWithTokens(access_token, refresh_token)
        const signedIn = result.user || user
        navigate(signedIn ? roleDefaultPath(signedIn.role) : '/workflows', { replace: true })
      } catch (e: any) {
        setError(e.response?.data?.detail || t('sso.failed'))
      }
    })()
  }, [])

  return (
    <div style={{ maxWidth: '460px', margin: '3rem auto' }}>
      <div className="card">
        <h2 className="card-title">{t('sso.title')}</h2>
        {error ? (
          <>
            <div className="error" role="alert">{error}</div>
            <a href="/login" className="btn btn-primary" style={{ display: 'inline-block' }}>
              {t('sso.backToLogin')}
            </a>
          </>
        ) : (
          <div className="loading">{t('sso.signingIn')}</div>
        )}
      </div>
    </div>
  )
}
