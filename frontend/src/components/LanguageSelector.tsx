import React from 'react'
import {
  LOCALE_NATIVE_NAMES,
  SUPPORTED_LOCALES,
  useTranslation,
} from '../i18n'

/**
 * N16: language picker. Shows native language names; the choice is persisted by
 * I18nProvider and applied to <html lang>.
 */
export const LanguageSelector: React.FC<{
  compact?: boolean
  style?: React.CSSProperties
}> = ({ compact, style }) => {
  const { locale, setLocale, t } = useTranslation()
  return (
    <label
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: '0.35rem',
        fontSize: compact ? '0.8rem' : undefined,
        color: 'inherit',
        ...style,
      }}
    >
      {!compact && <span>{t('common.language')}</span>}
      <select
        className="form-input"
        aria-label={t('common.language')}
        title={t('common.language')}
        value={locale}
        onChange={(e) => setLocale(e.target.value as typeof locale)}
        style={{
          width: 'auto',
          minWidth: compact ? '86px' : '110px',
          padding: compact ? '0.25rem 0.4rem' : undefined,
          fontSize: compact ? '0.8rem' : undefined,
          ...style,
        }}
      >
        {SUPPORTED_LOCALES.map((item) => (
          <option key={item.code} value={item.code} style={{ color: '#222' }}>
            {LOCALE_NATIVE_NAMES[item.code]}
          </option>
        ))}
      </select>
    </label>
  )
}

export default LanguageSelector
