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

export type TranslateVars = Record<string, string | number | Date>

export function pluralCategory(locale: Locale, count: number): Intl.LDMLPluralRule {
  try {
    return new Intl.PluralRules(locale).select(count)
  } catch {
    return count === 1 ? 'one' : 'other'
  }
}

export function formatNumber(
  locale: Locale,
  value: number,
  options?: Intl.NumberFormatOptions,
): string {
  try {
    return new Intl.NumberFormat(locale, options).format(value)
  } catch {
    return String(value)
  }
}

function toDate(value: string | number | Date): Date | null {
  const date = value instanceof Date ? value : new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

export function formatDate(
  locale: Locale,
  value: string | number | Date,
  options?: Intl.DateTimeFormatOptions,
): string {
  const date = toDate(value)
  if (!date) return typeof value === 'string' ? value : ''
  try {
    return new Intl.DateTimeFormat(locale, options ?? { dateStyle: 'medium' }).format(date)
  } catch {
    return date.toLocaleDateString()
  }
}

export function formatDateTime(
  locale: Locale,
  value: string | number | Date,
  options?: Intl.DateTimeFormatOptions,
): string {
  const date = toDate(value)
  if (!date) return typeof value === 'string' ? value : ''
  try {
    return new Intl.DateTimeFormat(
      locale,
      options ?? { dateStyle: 'medium', timeStyle: 'short' },
    ).format(date)
  } catch {
    return date.toLocaleString()
  }
}

function lookupTemplate(locale: Locale, key: string): string | undefined {
  return DICTIONARIES[locale]?.[key] ?? DICTIONARIES[DEFAULT_LOCALE][key]
}

function resolveTemplate(locale: Locale, key: string, vars?: TranslateVars): string {
  const count = vars && typeof vars.count === 'number' ? vars.count : undefined
  if (count !== undefined) {
    const category = pluralCategory(locale, count)
    // Prefer a full plural form in the active locale, then its generic `_other`
    // form, then the plain key, and only then fall back to English.
    const localized =
      DICTIONARIES[locale]?.[`${key}_${category}`] ??
      DICTIONARIES[locale]?.[`${key}_other`] ??
      DICTIONARIES[locale]?.[key]
    if (localized !== undefined) return localized
    const fallback =
      DICTIONARIES[DEFAULT_LOCALE][`${key}_${category}`] ??
      DICTIONARIES[DEFAULT_LOCALE][`${key}_other`] ??
      DICTIONARIES[DEFAULT_LOCALE][key]
    if (fallback !== undefined) return fallback
    return key
  }
  return lookupTemplate(locale, key) ?? key
}

export function translate(
  locale: Locale,
  key: string,
  vars?: TranslateVars,
): string {
  const template = resolveTemplate(locale, key, vars)
  if (!vars) return template
  return template.replace(/\{(\w+)\}/g, (match, name: string) => {
    if (!Object.prototype.hasOwnProperty.call(vars, name)) return match
    const value = vars[name]
    if (typeof value === 'number') return formatNumber(locale, value)
    if (value instanceof Date) return formatDate(locale, value)
    return value
  })
}

export function applyDocumentLanguage(locale: Locale): void {
  if (typeof document !== 'undefined') {
    document.documentElement.lang = locale
  }
}

export interface I18nValue {
  locale: Locale
  setLocale: (locale: Locale) => void
  t: (key: string, vars?: TranslateVars) => string
  formatNumber: (value: number, options?: Intl.NumberFormatOptions) => string
  formatDate: (value: string | number | Date, options?: Intl.DateTimeFormatOptions) => string
  formatDateTime: (value: string | number | Date, options?: Intl.DateTimeFormatOptions) => string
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
      formatNumber: (value, options) => formatNumber(locale, value, options),
      formatDate: (value, options) => formatDate(locale, value, options),
      formatDateTime: (value, options) => formatDateTime(locale, value, options),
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
      formatNumber: (value, options) => formatNumber(DEFAULT_LOCALE, value, options),
      formatDate: (value, options) => formatDate(DEFAULT_LOCALE, value, options),
      formatDateTime: (value, options) => formatDateTime(DEFAULT_LOCALE, value, options),
    }
  }
  return ctx
}
