import { describe, it, expect } from 'vitest'
import { render, fireEvent, screen, waitFor } from '@testing-library/react'
import React from 'react'
import { NavDropdown } from './NavDropdown'

const renderMenu = () =>
  render(
    <NavDropdown label="Admin">
      <button>Runs</button>
      <button>Settings</button>
    </NavDropdown>
  )

describe('NavDropdown keyboard navigation', () => {
  it('opens with ArrowDown and moves through items with arrows and Home/End', async () => {
    renderMenu()
    const trigger = screen.getByRole('button', { name: /Admin/ })
    trigger.focus()
    fireEvent.keyDown(trigger, { key: 'ArrowDown' })
    const menu = await screen.findByRole('menu')
    expect(trigger.getAttribute('aria-expanded')).toBe('true')
    const runs = screen.getByRole('menuitem', { name: 'Runs' })
    const settings = screen.getByRole('menuitem', { name: 'Settings' })
    await waitFor(() => expect(document.activeElement).toBe(runs))

    fireEvent.keyDown(menu, { key: 'ArrowDown' })
    expect(document.activeElement).toBe(settings)
    fireEvent.keyDown(menu, { key: 'ArrowDown' })
    expect(document.activeElement).toBe(runs)
    fireEvent.keyDown(menu, { key: 'End' })
    expect(document.activeElement).toBe(settings)
    fireEvent.keyDown(menu, { key: 'Home' })
    expect(document.activeElement).toBe(runs)
    fireEvent.keyDown(menu, { key: 'ArrowUp' })
    expect(document.activeElement).toBe(settings)
  })

  it('closes on Escape from the menu and returns focus to the trigger', async () => {
    renderMenu()
    const trigger = screen.getByRole('button', { name: /Admin/ })
    fireEvent.click(trigger)
    await screen.findByRole('menu')
    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('menu')).toBeNull())
    expect(document.activeElement).toBe(trigger)
    expect(trigger.getAttribute('aria-expanded')).toBe('false')
  })

  it('opens at the last item with ArrowUp', async () => {
    renderMenu()
    const trigger = screen.getByRole('button', { name: /Admin/ })
    trigger.focus()
    fireEvent.keyDown(trigger, { key: 'ArrowUp' })
    await screen.findByRole('menu')
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole('menuitem', { name: 'Settings' })))
  })
})
