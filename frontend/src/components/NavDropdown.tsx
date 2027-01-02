import React, { useEffect, useId, useRef, useState } from 'react'

export const NavDropdown: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const pendingFocus = useRef<number | null>(null)
  const triggerId = useId()
  const menuId = `nav-dropdown-${label.toLowerCase().replace(/\s+/g, '-')}`

  const menuItems = () =>
    Array.from(menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])

  const focusItem = (index: number) => {
    const items = menuItems()
    if (items.length === 0) return
    items[(index + items.length) % items.length].focus()
  }

  const openAt = (index: number) => {
    pendingFocus.current = index
    setOpen(true)
  }

  useEffect(() => {
    if (open && pendingFocus.current !== null) {
      focusItem(pendingFocus.current)
      pendingFocus.current = null
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- focus the pending item only when the menu opens
  }, [open])

  useEffect(() => {
    if (!open) return
    const handler = (e: Event) => {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    const keyHandler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        setOpen(false)
        triggerRef.current?.focus()
      }
    }
    document.addEventListener('mousedown', handler)
    document.addEventListener('touchstart', handler)
    document.addEventListener('keydown', keyHandler)
    return () => {
      document.removeEventListener('mousedown', handler)
      document.removeEventListener('touchstart', handler)
      document.removeEventListener('keydown', keyHandler)
    }
  }, [open])

  const onMenuKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    const items = menuItems()
    const current = items.indexOf(document.activeElement as HTMLElement)
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      focusItem(current + 1)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      focusItem(current - 1)
    } else if (e.key === 'Home') {
      e.preventDefault()
      focusItem(0)
    } else if (e.key === 'End') {
      e.preventDefault()
      focusItem(-1)
    } else if (e.key === 'Tab') {
      setOpen(false)
    }
  }

  return (
    <div ref={ref} style={{ position: 'relative' }}>
      <button
        ref={triggerRef}
        id={triggerId}
        type="button"
        className="nav-dropdown-trigger"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={menuId}
        onClick={() => setOpen(!open)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown') {
            e.preventDefault()
            if (open) focusItem(0)
            else openAt(0)
          } else if (e.key === 'ArrowUp') {
            e.preventDefault()
            if (open) focusItem(-1)
            else openAt(-1)
          }
        }}
        style={{ fontWeight: open ? 700 : 500, background: open ? '#3d566e' : 'transparent' }}
      >
        {label}
        <span style={{ fontSize: '0.6rem' }}>{open ? '\u25b2' : '\u25bc'}</span>
      </button>
      {open && (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-labelledby={triggerId}
          onKeyDown={onMenuKeyDown}
          onClick={() => setOpen(false)}
          style={{
            position: 'absolute', top: '100%', left: 0, marginTop: '0.25rem',
            background: '#34495e', borderRadius: '6px', padding: '0.25rem 0', minWidth: '160px',
            boxShadow: '0 4px 12px rgba(0,0,0,0.3)', zIndex: 100,
          }}
        >
          {React.Children.map(children, child => {
            if (!React.isValidElement(child)) return null
            const childProps = child.props as { onClick?: (e: React.MouseEvent) => void }
            return (
              <div role="none" style={{ padding: '0.25rem 0' }}>
                {React.cloneElement(child as React.ReactElement<any>, {
                  role: 'menuitem',
                  tabIndex: -1,
                  style: { display: 'block', padding: '0.4rem 1rem', color: 'white', textDecoration: 'none', fontSize: '0.9rem' },
                  onMouseEnter: (e: React.MouseEvent<HTMLElement>) => { e.currentTarget.style.background = '#3d566e' },
                  onMouseLeave: (e: React.MouseEvent<HTMLElement>) => { e.currentTarget.style.background = 'transparent' },
                  onClick: (e: React.MouseEvent) => {
                    childProps.onClick?.(e)
                    setOpen(false)
                  },
                })}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
