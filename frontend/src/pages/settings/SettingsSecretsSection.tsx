import React, { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { adminApi } from '../../services/api'
import { useTranslation } from '../../i18n'
import { confirmDialog } from '../../components/AppDialogs'
import { CollapsibleCard } from './CollapsibleCard'

interface SecretStatus {
  secret_backend: string
  secret_key_fingerprint: string
  previous_keys_configured: number
  secrets: Array<{ key: string; source: string; encryption: string }>
}

interface ReencryptResult {
  message?: string
  rotated: string[]
  already_current: string[]
  failed: string[]
  total: number
}

const errorText = (err: any, fallback: string) =>
  err?.response?.data?.detail || fallback

export const SettingsSecretsSection: React.FC = () => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [reencryptResult, setReencryptResult] = useState<ReencryptResult | null>(null)
  const [newSecret, setNewSecret] = useState('')
  const [error, setError] = useState('')

  const { data: status, isLoading, isError } = useQuery({
    queryKey: ['settings-secrets-status'],
    queryFn: async () => {
      const res = await adminApi.getSecretsStatus()
      return res.data as SecretStatus
    },
  })

  const reencryptMutation = useMutation({
    mutationFn: () => adminApi.rotateEncryption(),
    onSuccess: (res) => {
      setError('')
      setReencryptResult(res.data as ReencryptResult)
      queryClient.invalidateQueries({ queryKey: ['settings-secrets-status'] })
    },
    onError: (err: any) => setError(errorText(err, t('settings.secretsReencryptFailed'))),
  })

  const rotateWebhookMutation = useMutation({
    mutationFn: () => adminApi.rotateWebhookSecret(),
    onSuccess: (res) => {
      setError('')
      setNewSecret(res.data?.value || '')
      queryClient.invalidateQueries({ queryKey: ['settings-secrets-status'] })
    },
    onError: (err: any) => setError(errorText(err, t('settings.secretsRotateWebhookFailed'))),
  })

  const handleReencrypt = async () => {
    if (await confirmDialog(t('settings.secretsReencryptConfirm'))) {
      reencryptMutation.mutate()
    }
  }

  const handleRotateWebhook = async () => {
    if (await confirmDialog(t('settings.secretsRotateWebhookConfirm'))) {
      rotateWebhookMutation.mutate()
    }
  }

  const webhookState = status?.secrets?.find((s) => s.key === 'webhook_secret')
  const joinKeys = (keys: string[] | undefined) => (keys && keys.length > 0 ? keys.join(', ') : '—')

  return (
    <CollapsibleCard title={t('settings.secretsTitle')} defaultOpen={false}>
      <p style={{ color: '#7f8c8d', marginBottom: '1rem' }}>{t('settings.secretsIntro')}</p>
      {isLoading && <p>{t('settings.secretsLoading')}</p>}
      {isError && <p style={{ color: '#c0392b' }}>{t('settings.secretsLoadFailed')}</p>}
      {error && <p style={{ color: '#c0392b' }}>{error}</p>}
      {status && (
        <>
          <p style={{ fontSize: '0.9rem' }}>
            {t('settings.secretsBackend')}: <code>{status.secret_backend}</code>{' | '}
            {t('settings.secretsFingerprint')}: <code>{status.secret_key_fingerprint}</code>{' | '}
            {t('settings.secretsPreviousConfigured')}: {status.previous_keys_configured > 0 ? t('settings.secretsYes') : t('settings.secretsNo')}
          </p>
          <div style={{ overflowX: 'auto', marginBottom: '1rem' }}>
            <table className="table">
              <thead>
                <tr>
                  <th>{t('settings.secretsColKey')}</th>
                  <th>{t('settings.secretsColSource')}</th>
                  <th>{t('settings.secretsColEncryption')}</th>
                </tr>
              </thead>
              <tbody>
                {(status.secrets || []).map((item) => (
                  <tr key={item.key}>
                    <td><code>{item.key}</code></td>
                    <td>{item.source}</td>
                    <td>{item.encryption}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      <div style={{ display: 'flex', gap: '0.75rem', flexWrap: 'wrap', marginBottom: '1rem' }}>
        <button
          type="button" className="btn btn-primary"
          onClick={() => { void handleReencrypt() }}
          disabled={reencryptMutation.isPending}
        >
          {reencryptMutation.isPending ? t('settings.secretsReencrypting') : t('settings.secretsReencrypt')}
        </button>
        <button
          type="button" className="btn btn-secondary"
          onClick={() => { void handleRotateWebhook() }}
          disabled={rotateWebhookMutation.isPending || webhookState?.source === 'external'}
        >
          {rotateWebhookMutation.isPending ? t('settings.secretsRotatingWebhook') : t('settings.secretsRotateWebhook')}
        </button>
      </div>

      {webhookState?.source === 'external' && (
        <p style={{ color: '#7f8c8d' }}>{t('settings.secretsExternalWebhook')}</p>
      )}

      {reencryptResult && (
        <div style={{ padding: '0.75rem', backgroundColor: '#d4edda', borderRadius: '4px', marginBottom: '0.75rem' }}>
          {t('settings.secretsReencryptResult', {
            total: reencryptResult.total,
            rotated: joinKeys(reencryptResult.rotated),
            already: joinKeys(reencryptResult.already_current),
            failed: joinKeys(reencryptResult.failed),
          })}
        </div>
      )}

      {newSecret && (
        <div style={{ padding: '0.75rem', backgroundColor: '#fff3cd', borderRadius: '4px' }}>
          <strong>{t('settings.secretsNewWebhook')}</strong>
          <pre style={{ margin: '0.5rem 0 0', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>{newSecret}</pre>
        </div>
      )}
    </CollapsibleCard>
  )
}
