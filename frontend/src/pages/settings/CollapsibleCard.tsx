import React, { useState } from 'react'
import { useTranslation } from '../../i18n'

export function CollapsibleCard({ title, defaultOpen = false, children }: {
  title: string
  defaultOpen?: boolean
  children: React.ReactNode
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className="card" style={{ marginTop: '1rem' }}>
      <div className="card-header">
        <h3 className="card-title">{title}</h3>
        <button className={`btn btn-sm ${open ? 'btn-secondary' : 'btn-primary'}`} onClick={() => setOpen(!open)}>
          {open ? t('common.hide') : t('common.show')}
        </button>
      </div>
      {open && children}
    </div>
  )
}
