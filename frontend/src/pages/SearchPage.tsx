/**
 * Unified Search — results across workflows, runs, tasks, forms, field
 * definitions, CI types and CI items. Backend: GET /search/?q=...
 */
import React, { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { searchApi } from '../services/api'
import { useAuth } from '../components/Auth'
import { hasRole } from '../utils/roles'
import { useTranslation } from '../i18n'

interface SearchResults {
  query: string
  results: {
    workflows: Array<{ id: number; name: string; description?: string }>
    runs: Array<{
      id: number
      workflow_id?: number | null
      workflow_name?: string
      status?: string
      triggered_by?: string
      error_message?: string
    }>
    tasks: Array<{
      id: number
      workflow_run_id?: number | null
      title: string
      description?: string
      status?: string
    }>
    forms: Array<{ id: number; name: string; description?: string }>
    field_definitions: Array<{ id: number; key: string; label: string; field_type: string }>
    ci_types: Array<{ id: number; name: string; description?: string }>
    ci_items: Array<{ id: number; name: string }>
  }
  totals: Record<string, number>
}

export const SearchPage: React.FC = () => {
  const { t } = useTranslation()
  const { user } = useAuth()
  const [searchParams, setSearchParams] = useSearchParams()
  const appliedQuery = searchParams.get('q') || ''
  const [term, setTerm] = useState(appliedQuery)
  const isPowerUser = hasRole(user, 'admin', 'developer')

  useEffect(() => {
    setTerm(appliedQuery)
  }, [appliedQuery])

  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['unified-search', appliedQuery],
    queryFn: async () => (await searchApi.search(appliedQuery)).data as SearchResults,
    enabled: appliedQuery.trim().length > 0,
  })

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    const q = term.trim()
    if (q) setSearchParams({ q })
  }

  const r = data?.results
  const totalCount = r
    ? Object.values(r).reduce((sum, list) => sum + (list?.length || 0), 0)
    : 0

  const empty =
    !isLoading && !isError && r && totalCount === 0

  return (
    <div>
      <div className="card-header">
        <h2>{t('search.title')}</h2>
        <p style={{ margin: 0, color: 'var(--text-muted)' }}>
          {t('search.subtitle')}
        </p>
      </div>

      <form onSubmit={submit} className="card" style={{ display: 'flex', gap: '0.75rem', marginBottom: '1rem', flexWrap: 'wrap' }}>
        <input
          className="form-input"
          style={{ flex: 1, minWidth: '220px' }}
          placeholder={t('search.placeholder')}
          value={term}
          onChange={(e) => setTerm(e.target.value)}
          aria-label={t('search.queryLabel')}
        />
        <button type="submit" className="btn btn-primary">{t('search.button')}</button>
      </form>

      {!appliedQuery && (
        <div className="card" style={{ color: 'var(--text-muted)' }}>
          {t('search.enterTerm')}
        </div>
      )}

      {isLoading && <div className="loading">{t('search.searching')}</div>}
      {isError && (
        <div className="alert alert-error">
          {t('search.failed')}: {(error as any)?.response?.data?.detail || (error as any)?.message}
        </div>
      )}
      {empty && (
        <div className="card" style={{ color: 'var(--text-muted)' }}>
          {t('search.none', { query: appliedQuery })}
        </div>
      )}

      {r && totalCount > 0 && (
        <div style={{ display: 'grid', gap: '1rem' }}>
          {r.runs?.length > 0 && (
            <div className="card">
              <h3>{t('search.runs')} ({data?.totals?.workflow_runs ?? r.runs.length})</h3>
              <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
                {r.runs.map((run) => (
                  <li key={run.id} style={{ padding: '0.4rem 0', borderBottom: '1px solid var(--border)' }}>
                    <Link to={`/runs/${run.id}`}>
                      #{run.id} {run.workflow_name || t('search.unnamedRun')}
                    </Link>
                    {run.status && <span style={{ color: 'var(--text-muted)', marginLeft: '0.5rem' }}>({run.status})</span>}
                    {run.error_message && <div style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>{run.error_message}</div>}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {r.tasks?.length > 0 && (
            <div className="card">
              <h3>{t('search.tasks')} ({data?.totals?.tasks ?? r.tasks.length})</h3>
              <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
                {r.tasks.map((task) => (
                  <li key={task.id} style={{ padding: '0.4rem 0', borderBottom: '1px solid var(--border)' }}>
                    <Link to={`/tasks/${task.id}`}>{task.title}</Link>
                    {task.status && <span style={{ color: 'var(--text-muted)', marginLeft: '0.5rem' }}>({task.status})</span>}
                    {task.description && <div style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>{task.description}</div>}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {r.workflows.length > 0 && (
            <div className="card">
              <h3>{t('search.workflows')} ({data?.totals?.workflows ?? r.workflows.length})</h3>
              <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
                {r.workflows.map((w) => (
                  <li key={w.id} style={{ padding: '0.4rem 0', borderBottom: '1px solid var(--border)' }}>
                    <Link to={`/workflows/${w.id}`}>{w.name}</Link>
                    {w.description && <div style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>{w.description}</div>}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {r.forms.length > 0 && (
            <div className="card">
              <h3>{t('search.forms')} ({data?.totals?.forms ?? r.forms.length})</h3>
              <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
                {r.forms.map((f) => (
                  <li key={f.id} style={{ padding: '0.4rem 0', borderBottom: '1px solid var(--border)' }}>
                    <Link to={`/forms?editing=1&id=${f.id}`}>{f.name}</Link>
                    {f.description && <div style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>{f.description}</div>}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {r.field_definitions.length > 0 && (
            <div className="card">
              <h3>{t('search.fieldDefinitions')} ({data?.totals?.field_definitions ?? r.field_definitions.length})</h3>
              <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
                {r.field_definitions.map((f) => (
                  <li key={f.id} style={{ padding: '0.4rem 0', borderBottom: '1px solid var(--border)' }}>
                    {isPowerUser ? <Link to="/admin/dictionary">{f.label}</Link> : <strong>{f.label}</strong>}
                    <span style={{ color: 'var(--text-muted)', marginLeft: '0.5rem' }}>({f.key}, {f.field_type})</span>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {r.ci_types.length > 0 && (
            <div className="card">
              <h3>{t('search.ciTypes')} ({data?.totals?.ci_types ?? r.ci_types.length})</h3>
              <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
                {r.ci_types.map((c) => (
                  <li key={c.id} style={{ padding: '0.4rem 0', borderBottom: '1px solid var(--border)' }}>
                    <Link to="/cmdb/types">{c.name}</Link>
                    {c.description && <div style={{ color: 'var(--text-muted)', fontSize: '0.85rem' }}>{c.description}</div>}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {r.ci_items.length > 0 && (
            <div className="card">
              <h3>{t('search.ciItems')} ({data?.totals?.ci_items ?? r.ci_items.length})</h3>
              <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
                {r.ci_items.map((c) => (
                  <li key={c.id} style={{ padding: '0.4rem 0', borderBottom: '1px solid var(--border)' }}>
                    <Link to="/cmdb/items">{c.name}</Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
