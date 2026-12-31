import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, act } from '@testing-library/react'
import React from 'react'
import {
  I18nProvider,
  LANGUAGE_STORAGE_KEY,
  LOCALE_NATIVE_NAMES,
  SUPPORTED_LOCALES,
  detectLocale,
  formatDate,
  formatDateTime,
  formatNumber,
  pluralCategory,
  translate,
  useTranslation,
} from './index'
import en from './locales/en'
import de from './locales/de'
import { LanguageSelector } from '../components/LanguageSelector'
import { QueryBuilder } from '../components/QueryBuilder'
import { DateTargetBadge, describeTarget, targetUrgency } from '../components/DateTargetBadge'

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

  it('English and German dictionaries have the same keys', () => {
    // UX finding: en.ts had one more key than de.ts. Keep them in parity so a
    // missing translation is caught in tests, not in the UI.
    expect(Object.keys(de).sort()).toEqual(Object.keys(en).sort())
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

  it('selects plural keys by count and locale with fallback to the base key', () => {
    expect(pluralCategory('en', 1)).toBe('one')
    expect(pluralCategory('en', 2)).toBe('other')
    expect(pluralCategory('de', 1)).toBe('one')
    expect(pluralCategory('de', 2)).toBe('other')

    expect(translate('en', 'failedRuns.retried', { count: 1 })).toBe('Retried 1 run.')
    expect(translate('en', 'failedRuns.retried', { count: 2 })).toBe('Retried 2 runs.')
    expect(translate('de', 'failedRuns.retried', { count: 1 })).toBe('1 Lauf wiederholt.')
    expect(translate('de', 'failedRuns.retried', { count: 2 })).toBe('2 Läufe wiederholt.')
    expect(translate('de', 'failedRuns.failed', { count: 1 })).toBe('1 Lauf konnte nicht wiederholt werden.')
    expect(translate('de', 'failedRuns.failed', { count: 3 })).toBe('3 Läufe konnten nicht wiederholt werden.')
    // A key without plural forms keeps the base string.
    expect(translate('de', 'notifications.unread', { count: 5 })).toBe('Sie haben 5 ungelesene.')
  })

  it('formats numbers with Intl.NumberFormat for the active locale', () => {
    expect(formatNumber('en', 1234)).toBe('1,234')
    expect(formatNumber('de', 1234)).toBe('1.234')
    expect(formatNumber('de', 1234.5, { minimumFractionDigits: 1 })).toBe('1.234,5')
    expect(translate('de', 'notifications.unread', { count: 1234 })).toBe('Sie haben 1.234 ungelesene.')
  })

  it('formats dates and date-times with Intl.DateTimeFormat for the active locale', () => {
    const options = { year: 'numeric', month: '2-digit', day: '2-digit', timeZone: 'UTC' } as const
    expect(formatDate('en', '2026-12-31T10:00:00Z', options)).toBe('12/31/2026')
    expect(formatDate('de', '2026-12-31T10:00:00Z', options)).toBe('31.12.2026')
    expect(formatDateTime('en', '2026-12-31T10:00:00Z', {
      year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', timeZone: 'UTC',
    })).toContain('2026')
    expect(formatDateTime('en', 'not-a-date')).toBe('not-a-date')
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

describe('Shared components and Settings sections i18n (N16)', () => {
  beforeEach(() => {
    localStorage.clear()
  })
  afterEach(() => {
    localStorage.clear()
  })

  it('translates the shared-component and Settings-section dictionaries', () => {
    for (const prefix of ['formRenderer.', 'marketplaceFlow.', 'dateTarget.', 'queryBuilder.', 'branding.', 'ciDependencyGraph.', 'customFieldsEditor.', 'reportCharts.', 'runsTable.', 'scheduleManager.', 'taskDashboard.']) {
      const keys = Object.keys(en).filter((key) => key.startsWith(prefix))
      expect(keys.length, prefix).toBeGreaterThan(0)
      for (const key of keys) {
        expect(de[key], `de missing ${key}`).toBeTruthy()
      }
    }
    expect(translate('de', 'settings.llmTitle')).toBe('LLM-Konfiguration')
    expect(translate('de', 'settings.ldapTitle')).toBe('LDAP-Integration')
    expect(translate('de', 'settings.emailTitle')).toBe('E-Mail-Konfiguration')
    expect(translate('de', 'settings.brandingTitle')).toBe('Branding')
    expect(translate('de', 'settings.offeringsTitle')).toBe('Angebots-Banner')
    expect(translate('de', 'formRenderer.submit')).toBe('Absenden')
    for (const prefix of ['sso.saml', 'settings.marketplaceCategories', 'settings.priority', 'settings.imap', 'settings.demo']) {
      expect(Object.keys(en).filter((key) => key.startsWith(prefix)).length, prefix).toBeGreaterThan(1)
    }
    expect(translate('de', 'sso.samlTitle')).toBe('Single Sign-On (SAML)')
    expect(translate('de', 'settings.imapPreview')).toBe('Vorschau (erste 10):')
  })

  it('renders QueryBuilder labels in German and English', () => {
    const query = {
      table: '', filters: [], logic: 'AND' as const, sortBy: '', sortOrder: 'desc' as const, limit: 100,
    }
    const deView = render(
      <I18nProvider initialLocale="de">
        <QueryBuilder tables={[]} value={query} onChange={() => undefined} />
      </I18nProvider>,
    )
    expect(screen.getByText('Tabelle *')).toBeTruthy()
    expect(screen.getByText('Tabelle auswählen...')).toBeTruthy()
    deView.unmount()

    render(
      <I18nProvider initialLocale="en">
        <QueryBuilder tables={[]} value={query} onChange={() => undefined} />
      </I18nProvider>,
    )
    expect(screen.getByText('Table *')).toBeTruthy()
    expect(screen.getByText('Select a table...')).toBeTruthy()
  })

  it('renders the DateTargetBadge and CSV label in the active locale', () => {
    const future = new Date(Date.now() + 2 * 3600 * 1000).toISOString()
    const target = {
      id: 1, workflow_run_id: 1, step_id: null, task_id: null,
      target_key: 'resolve', target_datetime: future, status: 'pending',
    }
    expect(targetUrgency(target)).toBe('approaching')

    render(
      <I18nProvider initialLocale="de">
        <DateTargetBadge target={target} />
      </I18nProvider>,
    )
    expect(screen.getByText('Fällig bald')).toBeTruthy()

    localStorage.setItem(LANGUAGE_STORAGE_KEY, 'de')
    expect(describeTarget(target)).toBe('Fällig bald')
    localStorage.setItem(LANGUAGE_STORAGE_KEY, 'en')
    expect(describeTarget(target)).toBe('Due soon')
  })
})
