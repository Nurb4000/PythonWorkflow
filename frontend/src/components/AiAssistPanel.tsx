import React, { useState } from 'react'

export const unwrapAiAssistResponse = (data: any): any => {
  const outer = data?.result ?? data ?? {}
  return outer?.result ?? outer
}

interface AiAssistPanelProps {
  testId: string
  label: string
  placeholder: string
  buttonLabel: string
  loadingLabel: string
  errorFallback: string
  onAssist: (description: string) => Promise<string | void>
}

export const AiAssistPanel: React.FC<AiAssistPanelProps> = ({
  testId,
  label,
  placeholder,
  buttonLabel,
  loadingLabel,
  errorFallback,
  onAssist,
}) => {
  const [prompt, setPrompt] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const handleAssist = async () => {
    const description = prompt.trim()
    if (!description || loading) return
    setLoading(true)
    setError('')
    setNotice('')
    try {
      const message = await onAssist(description)
      setNotice(message || '')
      setPrompt('')
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || errorFallback)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div style={{ marginBottom: '1rem', padding: '0.75rem', background: '#fef9e7', borderRadius: '6px', border: '1px solid #f9e79f' }}>
      <label className="form-label">{label}</label>
      <div style={{ display: 'flex', gap: '0.5rem' }}>
        <input
          type="text"
          className="form-input"
          data-testid={`${testId}-prompt`}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder={placeholder}
          style={{ flex: 1 }}
        />
        <button
          type="button"
          className="btn btn-warning"
          data-testid={testId}
          onClick={handleAssist}
          disabled={loading || !prompt.trim()}
        >
          {loading ? loadingLabel : buttonLabel}
        </button>
      </div>
      {error && <div role="alert" style={{ color: '#c0392b', marginTop: '0.5rem' }}>{error}</div>}
      {notice && <div role="status" style={{ color: '#1e8449', marginTop: '0.5rem' }}>{notice}</div>}
    </div>
  )
}
