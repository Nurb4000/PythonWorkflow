import React from 'react'
import { translate, detectLocale } from '../i18n'

interface Props {
  children: React.ReactNode
  fallback?: React.ReactNode
}

interface State {
  hasError: boolean
  error: Error | null
}

/**
 * E4: React Error Boundary — catches render errors in child components
 * and displays a fallback UI instead of crashing the entire app.
 */
export class ErrorBoundary extends React.Component<Props, State> {
  constructor(props: Props) {
    super(props)
    this.state = { hasError: false, error: null }
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error }
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error('ErrorBoundary caught:', error, info)
  }

  render() {
    if (this.state.hasError) {
      // Class component cannot use hooks; read the stored locale directly.
      let stored: string | null = null
      try { stored = localStorage.getItem('language') } catch { /* ignore */ }
      const tr = (key: string) => translate(detectLocale(undefined, stored), key)
      return (
        this.props.fallback || (
          <div style={{ padding: '2rem', textAlign: 'center' }}>
            <h2>{tr('error.title')}</h2>
            <p style={{ color: '#666' }}>{this.state.error?.message}</p>
            <button
              onClick={() => this.setState({ hasError: false, error: null })}
              style={{
                padding: '0.5rem 1rem',
                marginTop: '1rem',
                cursor: 'pointer',
              }}
            >
              {tr('error.tryAgain')}
            </button>
          </div>
        )
      )
    }
    return this.props.children
  }
}
