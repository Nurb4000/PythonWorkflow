import React, { useEffect, useState } from 'react'
import { useTranslation } from '../i18n'

type Theme = 'light' | 'dark'

function readInitialTheme(): Theme {
  const stored = localStorage.getItem('theme')
  if (stored === 'light' || stored === 'dark') return stored
  return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

function applyTheme(theme: Theme) {
  document.documentElement.setAttribute('data-theme', theme)
  document.documentElement.style.colorScheme = theme
}

/** T5.6: light/dark theme toggle. Persists the choice in localStorage. */
export const ThemeToggle: React.FC<{ compact?: boolean }> = ({ compact }) => {
  const { t } = useTranslation()
  const [theme, setTheme] = useState<Theme>(() => {
    const attr = document.documentElement.getAttribute('data-theme')
    if (attr === 'light' || attr === 'dark') return attr
    return readInitialTheme()
  })

  useEffect(() => {
    applyTheme(theme)
  }, [theme])

  const toggle = () => {
    const next: Theme = theme === 'dark' ? 'light' : 'dark'
    setTheme(next)
    localStorage.setItem('theme', next)
    applyTheme(next)
  }

  return (
    <button
      type="button"
      className={compact ? 'btn btn-sm btn-secondary' : 'btn btn-sm btn-secondary'}
      onClick={toggle}
      title={theme === 'dark' ? t('common.switchToLight') : t('common.switchToDark')}
      aria-label={t('common.toggleDarkMode')}
    >
      {theme === 'dark' ? `☀️ ${t('common.light')}` : `🌙 ${t('common.dark')}`}
    </button>
  )
}
