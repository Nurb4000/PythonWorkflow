import React, { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { lookupApi } from '../services/api'
import { useTranslation } from '../i18n'

interface UserResult {
  id: number
  username: string
  email: string
  full_name: string | null
  role: string
}

interface CiResult {
  id: number
  name: string
  type_id: number
  ci_data: Record<string, any>
}

type Tab = 'users' | 'ci' | 'perform'

const errorText = (err: any, fallback: string) =>
  err?.response?.data?.detail || fallback

export const LookupDirectoryPage: React.FC = () => {
  const { t } = useTranslation()
  const [tab, setTab] = useState<Tab>('users')

  const [userQuery, setUserQuery] = useState('')
  const [userField, setUserField] = useState('username')
  const [limit, setLimit] = useState('10')

  const [ciQuery, setCiQuery] = useState('')
  const [ciTypeKey, setCiTypeKey] = useState('')
  const [ciField, setCiField] = useState('name')
  const [ciLimit, setCiLimit] = useState('10')

  const [targetType, setTargetType] = useState('users')
  const [searchField, setSearchField] = useState('username')
  const [ciTypeKeyPerform, setCiTypeKeyPerform] = useState('')
  const [resultFields, setResultFields] = useState('')
  const [searchValue, setSearchValue] = useState('')

  const clampLimit = (value: string) => Math.min(50, Math.max(1, Number(value) || 10))

  const usersMutation = useMutation({
    mutationFn: async () => {
      const res = await lookupApi.searchUsers({
        q: userQuery,
        field: userField,
        limit: clampLimit(limit),
      })
      return (res.data.results || []) as UserResult[]
    },
  })

  const ciMutation = useMutation({
    mutationFn: async () => {
      const res = await lookupApi.searchCiItems({
        q: ciQuery,
        type_key: ciTypeKey,
        field: ciField,
        limit: clampLimit(ciLimit),
      })
      return (res.data.results || []) as CiResult[]
    },
  })

  const performMutation = useMutation({
    mutationFn: async () => {
      const lookup_config: Record<string, any> = {
        target_type: targetType,
        search_field: searchField,
      }
      if (targetType === 'ci_items') lookup_config.ci_type_key = ciTypeKeyPerform
      const fields = resultFields.split(',').map((f) => f.trim()).filter(Boolean)
      if (fields.length > 0) lookup_config.result_fields = fields
      const res = await lookupApi.perform(lookup_config, searchValue)
      return res.data as Record<string, any>
    },
  })

  const formatCiData = (data: Record<string, any>) =>
    Object.entries(data || {})
      .map(([key, value]) => `${key}: ${typeof value === 'object' ? JSON.stringify(value) : String(value)}`)
      .join(', ')

  return (
    <div style={{ padding: '1.5rem' }}>
      <h2 style={{ marginBottom: '0.5rem' }}>{t('lookupDirectory.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: 0 }}>{t('lookupDirectory.intro')}</p>

      <div role="tablist" style={{ display: 'flex', gap: '0.5rem', marginBottom: '1rem' }}>
        <button
          type="button" role="tab" aria-selected={tab === 'users'}
          className={`btn ${tab === 'users' ? 'btn-primary' : 'btn-secondary'}`}
          onClick={() => setTab('users')}
        >
          {t('lookupDirectory.tabUsers')}
        </button>
        <button
          type="button" role="tab" aria-selected={tab === 'ci'}
          className={`btn ${tab === 'ci' ? 'btn-primary' : 'btn-secondary'}`}
          onClick={() => setTab('ci')}
        >
          {t('lookupDirectory.tabCi')}
        </button>
        <button
          type="button" role="tab" aria-selected={tab === 'perform'}
          className={`btn ${tab === 'perform' ? 'btn-primary' : 'btn-secondary'}`}
          onClick={() => setTab('perform')}
        >
          {t('lookupDirectory.tabPerform')}
        </button>
      </div>

      {tab === 'users' && (
        <div className="card">
          <form
            onSubmit={(e) => { e.preventDefault(); usersMutation.mutate() }}
            style={{ display: 'flex', gap: '0.75rem', alignItems: 'flex-end', flexWrap: 'wrap' }}
          >
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('lookupDirectory.searchField')}</span>
              <select
                className="form-select" aria-label={t('lookupDirectory.searchField')}
                value={userField} onChange={(e) => setUserField(e.target.value)}
              >
                <option value="username">username</option>
                <option value="email">email</option>
                <option value="full_name">full_name</option>
                <option value="id">id</option>
              </select>
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('lookupDirectory.searchQuery')}</span>
              <input
                type="text" className="form-input" aria-label={t('lookupDirectory.searchQuery')}
                value={userQuery} onChange={(e) => setUserQuery(e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem', width: '110px' }}>
              <span>{t('lookupDirectory.limit')}</span>
              <input
                type="number" min={1} max={50} className="form-input" aria-label={t('lookupDirectory.limit')}
                value={limit} onChange={(e) => setLimit(e.target.value)}
              />
            </label>
            <button type="submit" className="btn btn-primary" disabled={usersMutation.isPending}>
              {usersMutation.isPending ? t('lookupDirectory.searching') : t('lookupDirectory.searchUsers')}
            </button>
          </form>
          {usersMutation.isError && (
            <p style={{ color: '#c0392b' }}>{errorText(usersMutation.error, t('lookupDirectory.searchFailed'))}</p>
          )}
          {usersMutation.isSuccess && (
            usersMutation.data.length === 0 ? (
              <p style={{ color: '#7f8c8d' }}>{t('lookupDirectory.noResults')}</p>
            ) : (
              <div style={{ overflowX: 'auto', marginTop: '1rem' }}>
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t('lookupDirectory.colId')}</th>
                      <th>{t('lookupDirectory.colUsername')}</th>
                      <th>{t('lookupDirectory.colFullName')}</th>
                      <th>{t('lookupDirectory.colEmail')}</th>
                      <th>{t('lookupDirectory.colRole')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {usersMutation.data.map((u) => (
                      <tr key={u.id}>
                        <td>{u.id}</td>
                        <td>{u.username}</td>
                        <td>{u.full_name || '-'}</td>
                        <td>{u.email}</td>
                        <td>{u.role}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          )}
        </div>
      )}

      {tab === 'ci' && (
        <div className="card">
          <form
            onSubmit={(e) => { e.preventDefault(); ciMutation.mutate() }}
            style={{ display: 'flex', gap: '0.75rem', alignItems: 'flex-end', flexWrap: 'wrap' }}
          >
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('lookupDirectory.ciTypeKey')}</span>
              <input
                type="text" className="form-input" aria-label={t('lookupDirectory.ciTypeKey')}
                placeholder="server"
                value={ciTypeKey} onChange={(e) => setCiTypeKey(e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('lookupDirectory.ciField')}</span>
              <input
                type="text" className="form-input" aria-label={t('lookupDirectory.ciField')}
                placeholder="name"
                value={ciField} onChange={(e) => setCiField(e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('lookupDirectory.searchQuery')}</span>
              <input
                type="text" className="form-input" aria-label={t('lookupDirectory.searchQuery')}
                value={ciQuery} onChange={(e) => setCiQuery(e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem', width: '110px' }}>
              <span>{t('lookupDirectory.limit')}</span>
              <input
                type="number" min={1} max={50} className="form-input" aria-label={t('lookupDirectory.limit')}
                value={ciLimit} onChange={(e) => setCiLimit(e.target.value)}
              />
            </label>
            <button type="submit" className="btn btn-primary" disabled={ciMutation.isPending}>
              {ciMutation.isPending ? t('lookupDirectory.searching') : t('lookupDirectory.searchCi')}
            </button>
          </form>
          {ciMutation.isError && (
            <p style={{ color: '#c0392b' }}>{errorText(ciMutation.error, t('lookupDirectory.searchFailed'))}</p>
          )}
          {ciMutation.isSuccess && (
            ciMutation.data.length === 0 ? (
              <p style={{ color: '#7f8c8d' }}>{t('lookupDirectory.noResults')}</p>
            ) : (
              <div style={{ overflowX: 'auto', marginTop: '1rem' }}>
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t('lookupDirectory.colId')}</th>
                      <th>{t('lookupDirectory.colName')}</th>
                      <th>{t('lookupDirectory.colTypeId')}</th>
                      <th>{t('lookupDirectory.colCiData')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ciMutation.data.map((item) => (
                      <tr key={item.id}>
                        <td>{item.id}</td>
                        <td>{item.name}</td>
                        <td>{item.type_id}</td>
                        <td>{formatCiData(item.ci_data)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          )}
        </div>
      )}

      {tab === 'perform' && (
        <div className="card">
          <p style={{ color: '#7f8c8d', marginTop: 0 }}>{t('lookupDirectory.performIntro')}</p>
          <form
            onSubmit={(e) => { e.preventDefault(); performMutation.mutate() }}
            style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '0.75rem' }}
          >
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('lookupDirectory.targetType')}</span>
              <select
                className="form-select" aria-label={t('lookupDirectory.targetType')}
                value={targetType} onChange={(e) => setTargetType(e.target.value)}
              >
                <option value="users">{t('lookupDirectory.tabUsers')}</option>
                <option value="ci_items">{t('lookupDirectory.tabCi')}</option>
              </select>
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('lookupDirectory.searchField')}</span>
              <input
                type="text" className="form-input" aria-label={t('lookupDirectory.performSearchField')}
                value={searchField} onChange={(e) => setSearchField(e.target.value)}
              />
            </label>
            {targetType === 'ci_items' && (
              <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
                <span>{t('lookupDirectory.ciTypeKey')}</span>
                <input
                  type="text" className="form-input" aria-label={t('lookupDirectory.ciTypeKey')}
                  value={ciTypeKeyPerform} onChange={(e) => setCiTypeKeyPerform(e.target.value)}
                />
              </label>
            )}
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('lookupDirectory.resultFields')}</span>
              <input
                type="text" className="form-input" aria-label={t('lookupDirectory.resultFields')}
                placeholder="email, full_name"
                value={resultFields} onChange={(e) => setResultFields(e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
              <span>{t('lookupDirectory.searchValue')}</span>
              <input
                type="text" className="form-input" aria-label={t('lookupDirectory.searchValue')}
                value={searchValue} onChange={(e) => setSearchValue(e.target.value)}
              />
            </label>
          </form>
          <div style={{ marginTop: '0.75rem' }}>
            <button
              type="button" className="btn btn-primary"
              onClick={() => performMutation.mutate()} disabled={performMutation.isPending}
            >
              {performMutation.isPending ? t('lookupDirectory.searching') : t('lookupDirectory.perform')}
            </button>
          </div>
          {performMutation.isError && (
            <p style={{ color: '#c0392b' }}>
              {errorText(performMutation.error, t('lookupDirectory.performFailed'))}
            </p>
          )}
          {performMutation.isSuccess && (
            <div style={{ marginTop: '1rem' }}>
              <h4>{t('lookupDirectory.performResult')}</h4>
              <pre style={{ background: '#f8f9fa', padding: '0.75rem', borderRadius: '4px', overflowX: 'auto' }}>
                {JSON.stringify(performMutation.data, null, 2)}
              </pre>
              {performMutation.data.extracted_fields && (
                <p>
                  {t('lookupDirectory.extractedFields')}:{' '}
                  {Object.entries(performMutation.data.extracted_fields)
                    .map(([key, value]) => `${key}=${String(value)}`)
                    .join(', ')}
                </p>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
