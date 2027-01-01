import React, { useState } from 'react'
import { aiApi } from '../../services/api'
import { useTranslation } from '../../i18n'

interface AiWorkflowGeneratorProps {
  onGenerated: (steps: any[]) => void | Promise<void>
}

export const AiWorkflowGenerator: React.FC<AiWorkflowGeneratorProps> = ({ onGenerated }) => {
  const { t } = useTranslation()
  const [prompt, setPrompt] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const handleGenerate = async () => {
    const description = prompt.trim()
    if (!description || loading) return
    setLoading(true)
    setError('')
    setNotice('')
    try {
      const res = await aiApi.generateWorkflow(description)
      const steps = Array.isArray(res.data?.steps) ? res.data.steps : []
      if (!steps.length) {
        setError(t('workflowDesigner.aiEmptyWorkflow'))
        return
      }
      await onGenerated(steps)
      setNotice(t('workflowDesigner.aiWorkflowGenerated', { count: steps.length }))
      setPrompt('')
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || t('workflowDesigner.aiGenerationFailed'))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div style={{ marginBottom: '1rem', padding: '0.75rem', background: '#fef9e7', borderRadius: '6px', border: '1px solid #f9e79f' }}>
      <label className="form-label">{t('workflowDesigner.aiWorkflowGenerator')}</label>
      <div style={{ display: 'flex', gap: '0.5rem' }}>
        <input
          type="text"
          className="form-input"
          data-testid="workflow-ai-prompt"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder={t('workflowDesigner.aiWorkflowPlaceholder')}
          style={{ flex: 1 }}
        />
        <button
          type="button"
          className="btn btn-warning"
          data-testid="workflow-ai-generate"
          onClick={handleGenerate}
          disabled={loading || !prompt.trim()}
        >
          {loading ? t('workflowDesigner.generating') : t('workflowDesigner.aiWorkflowButton')}
        </button>
      </div>
      {error && <div role="alert" style={{ color: '#c0392b', marginTop: '0.5rem' }}>{error}</div>}
      {notice && <div role="status" style={{ color: '#1e8449', marginTop: '0.5rem' }}>{notice}</div>}
    </div>
  )
}
