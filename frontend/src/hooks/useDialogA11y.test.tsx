import { describe, it, expect } from 'vitest'
import { render, fireEvent, screen, waitFor } from '@testing-library/react'
import React, { useState } from 'react'
import { useDialogA11y } from './useDialogA11y'

const Demo = () => {
  const [open, setOpen] = useState(false)
  const dialogRef = useDialogA11y(() => setOpen(false))
  return (
    <div>
      <button onClick={() => setOpen(true)}>Open dialog</button>
      {open && (
        <div ref={dialogRef}>
          <h3>Demo title</h3>
          <input aria-label="Name" />
          <button>Last action</button>
        </div>
      )}
    </div>
  )
}

describe('useDialogA11y', () => {
  it('marks the dialog, labels it from its heading and focuses the first control', async () => {
    render(<Demo />)
    const opener = screen.getByText('Open dialog')
    opener.focus()
    fireEvent.click(opener)
    const dialog = await screen.findByRole('dialog')
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    expect(dialog.getAttribute('aria-labelledby')).toBe(screen.getByText('Demo title').id)
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText('Name')))
  })

  it('traps Tab and Shift+Tab inside the dialog and closes on Escape', async () => {
    render(<Demo />)
    const opener = screen.getByText('Open dialog')
    opener.focus()
    fireEvent.click(opener)
    const dialog = await screen.findByRole('dialog')
    const first = screen.getByLabelText('Name')
    const last = screen.getByText('Last action')
    await waitFor(() => expect(document.activeElement).toBe(first))

    last.focus()
    fireEvent.keyDown(document, { key: 'Tab' })
    expect(document.activeElement).toBe(first)

    first.focus()
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(last)

    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(document.activeElement).toBe(opener)
    expect(dialog.isConnected).toBe(false)
  })
})
