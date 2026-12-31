import { useCallback, useEffect, useId, useRef, useState } from 'react'

const dialogStack: HTMLDivElement[] = []

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'textarea:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(',')

/**
 * Accessibility wiring for overlay dialogs: dialog role, aria-modal,
 * heading label, initial focus, Tab focus trap, Escape close and focus restore.
 * Returns a callback ref to attach to the dialog card element.
 */
export function useDialogA11y(onClose?: () => void) {
  const [node, setNode] = useState<HTMLDivElement | null>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  const titleId = useId()
  const openerRef = useRef<HTMLElement | null>(null)
  const ref = useCallback((el: HTMLDivElement | null) => setNode(el), [])

  useEffect(() => {
    if (!node) return
    dialogStack.push(node)
    openerRef.current = document.activeElement as HTMLElement | null
    const hadRole = node.getAttribute('role')
    if (!hadRole) node.setAttribute('role', 'dialog')
    node.setAttribute('aria-modal', 'true')

    if (!node.hasAttribute('aria-label') && !node.hasAttribute('aria-labelledby')) {
      const heading = node.querySelector<HTMLElement>('h1,h2,h3,h4,h5,h6')
      if (heading) {
        if (!heading.id) heading.id = `dialog-title-${titleId}`
        node.setAttribute('aria-labelledby', heading.id)
      }
    }

    const getFocusable = () =>
      Array.from(node.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
        (el) => !el.hasAttribute('disabled') && el.getAttribute('aria-hidden') !== 'true'
      )

    const initial = getFocusable()[0] ?? node
    if (!node.hasAttribute('tabindex')) node.setAttribute('tabindex', '-1')
    initial.focus({ preventScroll: true })

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return
      // Only the top-most dialog responds while dialogs are stacked.
      if (dialogStack[dialogStack.length - 1] !== node) return
      if (event.key === 'Escape') {
        if (onCloseRef.current) {
          event.preventDefault()
          event.stopPropagation()
          onCloseRef.current()
        }
        return
      }
      if (event.key !== 'Tab') return
      const items = getFocusable()
      if (items.length === 0) {
        event.preventDefault()
        node.focus()
        return
      }
      const first = items[0]
      const last = items[items.length - 1]
      const active = document.activeElement
      if (event.shiftKey) {
        if (active === first || active === node || !node.contains(active)) {
          event.preventDefault()
          last.focus()
        }
      } else if (active === last || !node.contains(active)) {
        event.preventDefault()
        first.focus()
      }
    }

    document.addEventListener('keydown', onKeyDown, true)
    return () => {
      document.removeEventListener('keydown', onKeyDown, true)
      const stackIndex = dialogStack.indexOf(node)
      if (stackIndex >= 0) dialogStack.splice(stackIndex, 1)
      if (!hadRole) node.removeAttribute('role')
      node.removeAttribute('aria-modal')
      const opener = openerRef.current
      if (opener && document.contains(opener)) opener.focus({ preventScroll: true })
    }
  }, [node, titleId])

  return ref
}
