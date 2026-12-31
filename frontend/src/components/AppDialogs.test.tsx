import { describe, it, expect } from 'vitest'
import { act, render, fireEvent, screen, waitFor } from '@testing-library/react'
import React from 'react'
import { I18nProvider } from '../i18n'
import { AppDialogHost, alertDialog, confirmDialog } from './AppDialogs'

const mountHost = () =>
  render(
    <I18nProvider>
      <AppDialogHost />
    </I18nProvider>
  )

describe('AppDialogs', () => {
  it('resolves confirm true and false from the in-app dialog and Escape', async () => {
    mountHost()
    let first: Promise<boolean> = Promise.resolve(false)
    await act(async () => {
      first = confirmDialog('Delete this item?')
    })
    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('Delete this item?')
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    })
    await expect(first).resolves.toBe(true)

    let second: Promise<boolean> = Promise.resolve(true)
    await act(async () => {
      second = confirmDialog('Cancel this?')
    })
    await screen.findByRole('dialog')
    await act(async () => {
      fireEvent.keyDown(document, { key: 'Escape' })
    })
    await expect(second).resolves.toBe(false)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('resolves alertDialog when OK is clicked', async () => {
    mountHost()
    let pending: Promise<void> = Promise.resolve()
    await act(async () => {
      pending = alertDialog('Saved successfully')
    })
    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('Saved successfully')
    expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    })
    await expect(pending).resolves.toBeUndefined()
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })
})
