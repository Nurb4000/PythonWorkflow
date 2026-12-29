import React from 'react'
import { LANGUAGE_STORAGE_KEY, detectLocale, translate, useTranslation } from '../i18n'

// INCIDENT_CHANGE_PLAN Phase 4.2 — task date badge.
// Targets resolve at the run level (calc steps create them without a task_id),
// so consumers map a task's workflow_run_id to its run's targets.

export interface DateTargetInfo {
  id: number
  workflow_run_id: number
  step_id: number | null
  task_id: number | null
  target_key: string
  target_datetime: string
  status: string
}

const APPROACHING_HOURS = 24

type Urgency = 'met' | 'breached' | 'approaching' | 'on_track'

export const targetUrgency = (t: DateTargetInfo): Urgency => {
  if (t.status === 'met') return 'met'
  const remainingMs = new Date(t.target_datetime).getTime() - Date.now()
  if (t.status === 'breached' || remainingMs <= 0) return 'breached'
  return remainingMs < APPROACHING_HOURS * 3600000 ? 'approaching' : 'on_track'
}

const URGENCY_KEYS: Record<Urgency, string> = {
  met: 'dateTarget.met',
  breached: 'dateTarget.breached',
  approaching: 'dateTarget.approaching',
  on_track: 'dateTarget.onTrack',
}

const storedLocale = () =>
  detectLocale(
    undefined,
    typeof localStorage !== 'undefined' ? localStorage.getItem(LANGUAGE_STORAGE_KEY) : null,
  )

// Short human label used by both the badge and CSV export (follows the saved UI language)
export const describeTarget = (t?: DateTargetInfo): string => {
  if (!t) return ''
  return translate(storedLocale(), URGENCY_KEYS[targetUrgency(t)])
}

// Pick the most relevant target when a run has several:
// breached first, then pending by earliest deadline, met last.
export const pickRunTarget = (targets?: DateTargetInfo[]): DateTargetInfo | undefined => {
  if (!targets || targets.length === 0) return undefined
  const rank = (t: DateTargetInfo) => {
    switch (targetUrgency(t)) {
      case 'breached': return 0
      case 'approaching': return 1
      case 'on_track': return 2
      default: return 3
    }
  }
  return [...targets].sort((a, b) =>
    rank(a) - rank(b) ||
    new Date(a.target_datetime).getTime() - new Date(b.target_datetime).getTime()
  )[0]
}

interface DateTargetBadgeProps {
  target?: DateTargetInfo
}

export const DateTargetBadge: React.FC<DateTargetBadgeProps> = ({ target }) => {
  const { t } = useTranslation()
  if (!target) return <>-</>

  const urgency = targetUrgency(target)
  const due = new Date(target.target_datetime)
  const title = t('dateTarget.title', { key: target.target_key, date: due.toLocaleString() })

  let badgeClass = 'badge-success'
  if (urgency === 'breached') badgeClass = 'badge-danger'
  else if (urgency === 'approaching') badgeClass = 'badge-warning'

  return (
    <span className={`badge ${badgeClass}`} title={title}>
      {t(URGENCY_KEYS[urgency])}
    </span>
  )
}
