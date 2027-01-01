import { useEffect, useRef } from 'react'

/** True when the event target is a text field where plain keys should type normally. */
export function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null
  if (!el) return false
  const tag = el.tagName?.toLowerCase()
  return tag === 'input' || tag === 'textarea' || tag === 'select' || Boolean(el.isContentEditable)
}

/**
 * Fire `handler` on Ctrl/Cmd + `key` (for example Ctrl+S to save). Works while
 * typing too, because save and the command palette should work from inputs.
 */
export function useModKeyShortcut(key: string, enabled: boolean, handler: () => void): void {
  const handlerRef = useRef(handler)
  handlerRef.current = handler
  useEffect(() => {
    if (!enabled) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey) return
      if (event.key.toLowerCase() !== key.toLowerCase()) return
      if (event.repeat) return
      event.preventDefault()
      handlerRef.current()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [key, enabled])
}

/**
 * Fire `handler` on a plain key press (no Ctrl/Cmd/Alt), only outside text
 * fields. Used for run monitor keys like R (refresh) and F (jump to failure).
 */
export function usePlainKeyShortcut(key: string, enabled: boolean, handler: () => void): void {
  const handlerRef = useRef(handler)
  handlerRef.current = handler
  useEffect(() => {
    if (!enabled) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return
      if (event.key.toLowerCase() !== key.toLowerCase()) return
      if (isTypingTarget(event.target)) return
      event.preventDefault()
      handlerRef.current()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [key, enabled])
}
