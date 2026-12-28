import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, act } from '@testing-library/react'
import React from 'react'
import {
  I18nProvider,
  LANGUAGE_STORAGE_KEY,
  LOCALE_NATIVE_NAMES,
  SUPPORTED_LOCALES,
  detectLocale,
  translate,
  useTranslation,
} from './index'
import en from './locales/en'
import de from './locales/de'
import { LanguageSelector } from '../components/LanguageSelector'

function Demo() {
  const { t, locale } = useTranslation()
  return (
    <div>
      <span data-testid="locale">{locale}</span>
      <span data-testid="nav">{t('nav.dashboard')}</span>
      <span data-testid="tabs">{t('webhooks.tabDeadLetter')}</span>
      <span data-testid="unread">{t('notifications.unread', { count: 3 })}</span>
      <span data-testid="missing">{t('does.not.exist')}</span>
    </div>
  )
}

describe('i18n dictionary', () => {
  it('English is the source dictionary and has no blank strings', () => {
    const entries = Object.entries(en)
    expect(entries.length).toBeGreaterThan(100)
    for (const [key, value] of entries) {
      expect(value, key).toBeTruthy()
    }
  })

  it('German translates the core strings and every German key exists in English', () => {
    for (const key of Object.keys(de)) {
      expect(en, `en missing key ${key}`).toHaveProperty(key)
    }
    for (const key of [
      'nav.dashboard',
      'auth.login',
      'notifications.title',
      'search.title',
      'settings.appearance',
      'webhooks.tabDeadLetter',
    ]) {
      expect(de[key], `de missing ${key}`).toBeTruthy()
    }
    // Deliberately identical strings are fine (e.g. Dashboard, Status).
    expect(de['nav.tasks']).not.toBe(en['nav.tasks'])
  })

  it('falls back to English for a key missing in the locale, then to the key', () => {
    expect(translate('de', 'nav.dashboard')).toBe('Dashboard')
    expect(translate('de', 'nope.nope')).toBe('nope.nope')
    expect(translate('en', 'notifications.unread', { count: 5 })).toBe('You have 5 unread.')
    expect(translate('de', 'notifications.unread', { count: 5 })).toBe('Sie haben 5 ungelesene.')
  })

  it('detects locale from stored value, browser language, then English', () => {
    expect(detectLocale('de-DE', null)).toBe('de')
    expect(detectLocale('fr-FR', null)).toBe('en')
    expect(detectLocale('en-US', 'de')).toBe('de')
    expect(detectLocale('', 'xx')).toBe('en')
    expect(detectLocale(undefined, null)).toBeTypeOf('string')
  })

  it('exposes a native-name label for every supported locale', () => {
    expect(SUPPORTED_LOCALES.map((l) => l.code)).toEqual(Object.keys(LOCALE_NATIVE_NAMES))
  })
})

describe('I18nProvider and LanguageSelector', () => {
  beforeEach(() => {
    localStorage.clear()
    document.documentElement.lang = 'en'
  })
  afterEach(() => {
    localStorage.clear()
  })

  it('renders English by default and sets <html lang>', () => {
    render(
      <I18nProvider initialLocale="en">
        <Demo />
      </I18nProvider>,
    )
    expect(screen.getByTestId('locale').textContent).toContain('en')
    expect(screen.getByTestId('nav').textContent).toContain('Dashboard')
    expect(screen.getByTestId('unread').textContent).toContain('You have 3 unread.')
    expect(screen.getByTestId('missing').textContent).toContain('does.not.exist')
    expect(document.documentElement.lang).toBe('en')
  })

  it('switches locale via LanguageSelector, updates lang and persists it', () => {
    render(
      <I18nProvider initialLocale="en">
        <LanguageSelector />
        <Demo />
      </I18nProvider>,
    )
    act(() => {
      fireEvent.change(screen.getByLabelText('Language'), { target: { value: 'de' } })
    })
    expect(screen.getByTestId('locale').textContent).toContain('de')
    expect(screen.getByTestId('nav').textContent).toContain('Dashboard')
    expect(screen.getByTestId('tabs').textContent).toContain('Fehlerbriefkasten')
    expect(screen.getByTestId('unread').textContent).toContain('Sie haben 3 ungelesene.')
    expect(document.documentElement.lang).toBe('de')
    expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe('de')
  })

  it('reads the stored locale on mount', () => {
    localStorage.setItem(LANGUAGE_STORAGE_KEY, 'de')
    render(
      <I18nProvider>
        <Demo />
      </I18nProvider>,
    )
    expect(screen.getByTestId('locale').textContent).toContain('de')
    expect(screen.getByTestId('nav').textContent).toContain('Dashboard')
  })
})
