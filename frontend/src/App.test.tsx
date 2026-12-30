import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import React from 'react'
import { ErrorBoundary } from './components/ErrorBoundary'

describe('ErrorBoundary', () => {
  it('renders children when no error occurs', () => {
    render(
      <ErrorBoundary>
        <div data-testid="child">Hello</div>
      </ErrorBoundary>
    )
    expect(screen.getByTestId('child')).toBeTruthy()
  })

  it('shows fallback UI when child throws', () => {
    const ThrowingComponent = () => {
      throw new Error('Test error')
    }

    // Suppress console.error noise
    vi.spyOn(console, 'error').mockReturnValue(undefined)

    render(
      <ErrorBoundary>
        <ThrowingComponent />
      </ErrorBoundary>
    )

    expect(screen.getByText('Something went wrong')).toBeTruthy()
    expect(screen.getByText('Test error')).toBeTruthy()
  })

  it('shows custom fallback when provided', () => {
    const ThrowingComponent = () => {
      throw new Error('Custom error')
    }

    render(
      <ErrorBoundary fallback={<div data-testid="custom">Custom Fallback</div>}>
        <ThrowingComponent />
      </ErrorBoundary>
    )

    expect(screen.getByTestId('custom')).toBeTruthy()
  })

  it('calls onReset (or reloads) when "Try Again" is clicked', async () => {
    // UX finding: the button used to clear state without changing the failing
    // subtree, so it re-crashed immediately. It now reloads the page by default
    // or calls an onReset hook.
    const ThrowingComponent = () => {
      throw new Error('Try again error')
    }
    const onReset = vi.fn()
    vi.spyOn(console, 'error').mockReturnValue(undefined)

    render(
      <ErrorBoundary onReset={onReset}>
        <ThrowingComponent />
      </ErrorBoundary>
    )

    fireEvent.click(screen.getByText('Try again'))
    expect(onReset).toHaveBeenCalledTimes(1)
  })
})
