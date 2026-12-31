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

const StackedDemo = () => {
  const [outer, setOuter] = useState(false)
  const [inner, setInner] = useState(false)
  const outerRef = useDialogA11y(() => setOuter(false))
  const innerRef = useDialogA11y(() => setInner(false))
  return (
    <div>
      <button onClick={() => setOuter(true)}>Open outer</button>
      {outer && (
        <div ref={outerRef}>
          <h3>Outer title</h3>
          <button onClick={() => setInner(true)}>Open inner</button>
        </div>
      )}
      {inner && (
        <div ref={innerRef}>
          <h3>Inner title</h3>
          <button>Inner action</button>
        </div>
      )}
    </div>
  )
}

describe('useDialogA11y stacking', () => {
  it('Escape closes only the top dialog and leaves the lower dialog open', async () => {
    render(<StackedDemo />)
    fireEvent.click(screen.getByText('Open outer'))
    await screen.findByText('Outer title')
    fireEvent.click(screen.getByText('Open inner'))
    await screen.findByText('Inner title')
    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByText('Inner title')).toBeNull())
    expect(screen.queryByText('Outer title')).not.toBeNull()
  })
})
