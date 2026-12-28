/**
 * Lightweight i18n layer (N16).
 *
 * No external library: a React context holds the active locale, `t(key, vars)`
 * resolves flat dotted keys from the locale dictionary and falls back to English
 * (then to the key itself) so a partially translated locale never shows blanks.
 *
 * The selected locale is stored in localStorage under `language`, exposed on
 * `<html lang>` (also set pre-paint in index.html), and defaults to the browser
 * language when it matches a supported locale, else English.
 *
 * Usage:
 *   const { t } = useTranslation()
 *   <h2>{t('nav.dashboard')}</h2>
 *   <p>{t('notifications.unread', { count: 3 })}</p>
 */
import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import en from './locales/en'
import de from './locales/de'

export type Locale = 'en' | 'de'

export const SUPPORTED_LOCALES: { code: Locale; labelKey: string }[] = [
  { code: 'en', labelKey: 'common.languageName' },
  { code: 'de', labelKey: 'common.languageName' },
]

export const LANGUAGE_STORAGE_KEY = 'language'
export const DEFAULT_LOCALE: Locale = 'en'

// Native names are always shown in their own language, independent of the active locale.
export const LOCALE_NATIVE_NAMES: Record<Locale, string> = {
  en: 'English',
  de: 'Deutsch',
}

const DICTIONARIES: Record<Locale, Record<string, string>> = {
  en: en as unknown as Record<string, string>,
  de,
}

export function isSupportedLocale(value: unknown): value is Locale {
  return value === 'en' || value === 'de'
}

export function detectLocale(navLanguage?: string, stored?: string | null): Locale {
  if (isSupportedLocale(stored)) return stored
  let candidate = navLanguage
  if (candidate === undefined && typeof navigator !== 'undefined') {
    candidate = navigator.language
  }
  if (candidate && isSupportedLocale(candidate.slice(0, 2).toLowerCase())) {
    return candidate.slice(0, 2).toLowerCase() as Locale
  }
  return DEFAULT_LOCALE
}

function readStoredLocale(): string | null {
  try {
    return localStorage.getItem(LANGUAGE_STORAGE_KEY)
  } catch {
    return null
  }
}

export function translate(
  locale: Locale,
  key: string,
  vars?: Record<string, string | number>,
): string {
  const template =
    DICTIONARIES[locale]?.[key] ?? DICTIONARIES[DEFAULT_LOCALE][key] ?? key
  if (!vars) return template
  return template.replace(/\{(\w+)\}/g, (match, name: string) =>
    Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : match,
  )
}

export function applyDocumentLanguage(locale: Locale): void {
  if (typeof document !== 'undefined') {
    document.documentElement.lang = locale
  }
}

export interface I18nValue {
  locale: Locale
  setLocale: (locale: Locale) => void
  t: (key: string, vars?: Record<string, string | number>) => string
}

const I18nContext = createContext<I18nValue | null>(null)

export const I18nProvider: React.FC<{
  children: React.ReactNode
  initialLocale?: Locale
}> = ({ children, initialLocale }) => {
  const [locale, setLocaleState] = useState<Locale>(() =>
    initialLocale ?? detectLocale(undefined, readStoredLocale()),
  )

  const setLocale = useCallback((next: Locale) => {
    const safe: Locale = isSupportedLocale(next) ? next : DEFAULT_LOCALE
    setLocaleState(safe)
    try {
      localStorage.setItem(LANGUAGE_STORAGE_KEY, safe)
    } catch {
      // Storage can be unavailable (private mode); the in-memory locale still applies.
    }
  }, [])

  useEffect(() => {
    applyDocumentLanguage(locale)
  }, [locale])

  // Keep tabs/windows in sync when the language changes elsewhere.
  useEffect(() => {
    if (typeof window === 'undefined') return
    const onStorage = (e: StorageEvent) => {
      if (e.key === LANGUAGE_STORAGE_KEY && isSupportedLocale(e.newValue)) {
        setLocaleState(e.newValue)
      }
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [])

  const value = useMemo<I18nValue>(
    () => ({
      locale,
      setLocale,
      t: (key, vars) => translate(locale, key, vars),
    }),
    [locale, setLocale],
  )

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>
}

export function useTranslation(): I18nValue {
  const ctx = useContext(I18nContext)
  if (!ctx) {
    // Outside a provider (e.g. a unit test rendering a component alone), fall
    // back to English rather than crashing the component tree.
    return {
      locale: DEFAULT_LOCALE,
      setLocale: () => undefined,
      t: (key, vars) => translate(DEFAULT_LOCALE, key, vars),
    }
  }
  return ctx
}
