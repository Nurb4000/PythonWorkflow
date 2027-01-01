import { describe, it, expect, vi } from 'vitest'
import { renderHook, fireEvent } from '@testing-library/react'
import { useModKeyShortcut, usePlainKeyShortcut, isTypingTarget } from './useShortcuts'

describe('keyboard shortcut hooks', () => {
  it('runs a Ctrl/Cmd shortcut and prevents the browser default', () => {
    const handler = vi.fn()
    renderHook(() => useModKeyShortcut('s', true, handler))

    const event = new KeyboardEvent('keydown', { key: 's', ctrlKey: true, cancelable: true })
    window.dispatchEvent(event)
    expect(handler).toHaveBeenCalledTimes(1)
    expect(event.defaultPrevented).toBe(true)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', metaKey: true }))
    expect(handler).toHaveBeenCalledTimes(2)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 's' }))
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'x', ctrlKey: true }))
    expect(handler).toHaveBeenCalledTimes(2)
  })

  it('does nothing while disabled', () => {
    const handler = vi.fn()
    renderHook(() => useModKeyShortcut('s', false, handler))
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true }))
    expect(handler).not.toHaveBeenCalled()
  })

  it('runs a plain key outside text fields and ignores it inside them', () => {
    const handler = vi.fn()
    renderHook(() => usePlainKeyShortcut('r', true, handler))
    const input = document.createElement('input')
    document.body.appendChild(input)

    fireEvent.keyDown(input, { key: 'r' })
    expect(handler).not.toHaveBeenCalled()

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'r' }))
    expect(handler).toHaveBeenCalledTimes(1)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'r', ctrlKey: true }))
    expect(handler).toHaveBeenCalledTimes(1)

    document.body.removeChild(input)
  })

  it('detects typing targets', () => {
    const input = document.createElement('input')
    const div = document.createElement('div')
    expect(isTypingTarget(input)).toBe(true)
    expect(isTypingTarget(div)).toBe(false)
    expect(isTypingTarget(null)).toBe(false)
  })
})
