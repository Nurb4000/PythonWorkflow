import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { I18nProvider } from '../i18n'
import { CommandPalette, buildAppCommands } from './CommandPalette'

const commands = [
  { id: 'workflows', label: 'Workflows', path: '/workflows', group: 'Navigation' },
  { id: 'settings', label: 'Settings', path: '/settings', group: 'Navigation' },
  { id: 'runs', label: 'Runs', path: '/admin/runs', group: 'Navigation' },
]

describe('CommandPalette', () => {
  beforeEach(() => {
    localStorage.setItem('language', 'en')
  })
  afterEach(() => {
    localStorage.removeItem('language')
  })

  const renderPalette = () => {
    const onNavigate = vi.fn()
    render(
      <I18nProvider>
        <CommandPalette commands={commands} onNavigate={onNavigate} />
      </I18nProvider>
    )
    return onNavigate
  }

  it('opens with Ctrl+K, filters commands and navigates with Enter', async () => {
    const onNavigate = renderPalette()
    expect(screen.queryByRole('dialog')).toBeNull()

    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('Command palette')

    const input = screen.getByRole('combobox')
    fireEvent.change(input, { target: { value: 'runs' } })
    const options = screen.getAllByRole('option')
    expect(options).toHaveLength(1)
    expect(options[0].textContent).toContain('Runs')

    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onNavigate).toHaveBeenCalledWith('/admin/runs')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('moves the selection with arrow keys and closes on Escape', async () => {
    const onNavigate = renderPalette()
    fireEvent.keyDown(window, { key: 'k', metaKey: true })
    const input = await screen.findByRole('combobox')

    const options = screen.getAllByRole('option')
    expect(options[0].getAttribute('aria-selected')).toBe('true')

    fireEvent.keyDown(input, { key: 'ArrowDown' })
    expect(screen.getAllByRole('option')[1].getAttribute('aria-selected')).toBe('true')
    fireEvent.keyDown(input, { key: 'ArrowUp' })
    expect(screen.getAllByRole('option')[0].getAttribute('aria-selected')).toBe('true')

    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(onNavigate).not.toHaveBeenCalled()
  })

  it('shows an empty message when nothing matches', async () => {
    renderPalette()
    fireEvent.keyDown(window, { key: 'k', ctrlKey: true })
    const input = await screen.findByRole('combobox')
    fireEvent.change(input, { target: { value: 'zzzz' } })
    expect(screen.getByText('No matching commands')).toBeTruthy()
  })
})

describe('buildAppCommands', () => {
  const t = (key: string) => key

  it('gives admin users the admin pages', () => {
    const items = buildAppCommands({ role: 'admin', roles: [] }, t)
    expect(items.some((item) => item.path === '/settings')).toBe(true)
    expect(items.some((item) => item.path === '/admin/runs')).toBe(true)
    expect(items.some((item) => item.path === '/credentials')).toBe(true)
  })

  it('keeps admin and developer pages out for plain users and keeps their own pages', () => {
    const items = buildAppCommands({ role: 'user', roles: [] }, t)
    const paths = items.map((item) => item.path)
    expect(paths).toContain('/my-tasks')
    expect(paths).toContain('/my-failures')
    expect(paths).not.toContain('/settings')
    expect(paths).not.toContain('/admin/runs')
    expect(paths).not.toContain('/credentials')
  })

  it('uses secondary roles too', () => {
    const items = buildAppCommands({ role: 'user', roles: ['developer'] }, t)
    expect(items.some((item) => item.path === '/forms')).toBe(true)
    expect(items.some((item) => item.path === '/my-tasks')).toBe(true)
  })
})
