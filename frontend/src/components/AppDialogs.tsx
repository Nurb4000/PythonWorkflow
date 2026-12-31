import React, { useSyncExternalStore } from 'react'
import { useTranslation } from '../i18n'
import { useDialogA11y } from '../hooks/useDialogA11y'

type DialogRequest = {
  id: number
  kind: 'confirm' | 'alert'
  message: string
  resolve: (value: boolean) => void
}

let active: DialogRequest | null = null
let nextId = 0
const queue: DialogRequest[] = []
const listeners = new Set<() => void>()

const notify = () => listeners.forEach((listener) => listener())

function enqueue(kind: DialogRequest['kind'], message: string): Promise<boolean> {
  return new Promise((resolve) => {
    const request: DialogRequest = { id: ++nextId, kind, message, resolve }
    if (active) queue.push(request)
    else {
      active = request
      notify()
    }
  })
}

function finish(value: boolean) {
  if (!active) return
  const request = active
  active = queue.shift() ?? null
  request.resolve(value)
  notify()
}

const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

const getSnapshot = () => active

/** Show an in-app confirmation dialog. Resolves true for confirm, false for cancel/Escape. */
export function confirmDialog(message: string): Promise<boolean> {
  return enqueue('confirm', message)
}

/** Show an in-app notice dialog. Resolves when the user closes it. */
export function alertDialog(message: string): Promise<void> {
  return enqueue('alert', message).then(() => undefined)
}

export const AppDialogHost: React.FC = () => {
  const { t } = useTranslation()
  const item = useSyncExternalStore(subscribe, getSnapshot)
  const close = () => finish(item?.kind === 'confirm' ? false : true)
  const dialogRef = useDialogA11y(item ? close : undefined)

  if (!item) return null

  return (
    <div
      style={{
        position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
        background: 'rgba(0,0,0,0.5)', display: 'flex',
        alignItems: 'center', justifyContent: 'center', zIndex: 2000,
      }}
      onClick={close}
    >
      <div
        ref={dialogRef}
        className="card"
        style={{ maxWidth: '440px', width: '90%', padding: '1.5rem' }}
        onClick={(e) => e.stopPropagation()}
      >
        <h3 className="card-title">
          {item.kind === 'confirm' ? t('common.confirm') : t('common.notice')}
        </h3>
        <p style={{ whiteSpace: 'pre-wrap' }}>{item.message}</p>
        <div style={{ display: 'flex', gap: '0.5rem', justifyContent: 'flex-end', marginTop: '1rem' }}>
          {item.kind === 'confirm' && (
            <button type="button" className="btn btn-secondary" onClick={() => finish(false)}>
              {t('common.cancel')}
            </button>
          )}
          <button type="button" className="btn btn-primary" onClick={() => finish(true)}>
            {item.kind === 'confirm' ? t('common.confirm') : t('common.ok')}
          </button>
        </div>
      </div>
    </div>
  )
}
