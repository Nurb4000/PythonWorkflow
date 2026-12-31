import React, { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { whereUsedApi } from '../services/api'
import { useTranslation } from '../i18n'

interface FieldOption {
  id: number
  key: string
  label: string
}

interface RefItem {
  id: number
  name: string
  field_name?: string
  field_key?: string
  reference_type?: string
}

interface FieldRefs {
  field_id: number
  forms: RefItem[]
  ci_types: RefItem[]
  total_references: number
}

interface FormCandidate {
  field_name: string
  type: string
  count: number
  forms: Array<{ form_id: number; form_name: string }>
}

interface CiCandidate {
  field_key: string
  type: string
  count: number
  ci_types: Array<{ ci_type_id: number; ci_type_name: string }>
}

interface MigrationPlan {
  forms: { total_forms_scanned: number; candidates: FormCandidate[] }
  ci_types: { total_ci_types_scanned: number; candidates: CiCandidate[] }
  summary: { total_candidates: number; recommendation: string }
}

type ScanMode = 'forms' | 'ci' | 'plan'

interface ScanResult {
  mode: ScanMode
  data: any
}

const errorText = (err: any, fallback: string) =>
  err?.response?.data?.detail || fallback

export const WhereUsedPage: React.FC = () => {
  const { t } = useTranslation()
  const [fieldId, setFieldId] = useState('')
  const [minUses, setMinUses] = useState('2')
  const [scanResult, setScanResult] = useState<ScanResult | null>(null)

  const { data: fields, isLoading: fieldsLoading, isError: fieldsError } = useQuery({
    queryKey: ['where-used-fields'],
    queryFn: async () => {
      const res = await whereUsedApi.listFields()
      return (res.data.items || []) as FieldOption[]
    },
  })

  const { data: refs, isLoading: refsLoading, isError: refsError } = useQuery({
    queryKey: ['where-used-field', fieldId],
    queryFn: async () => {
      const res = await whereUsedApi.fieldReferences(Number(fieldId))
      return res.data as FieldRefs
    },
    enabled: fieldId !== '',
  })

  const scanMutation = useMutation({
    mutationFn: async ({ mode, uses }: { mode: ScanMode; uses: number }): Promise<ScanResult> => {
      if (mode === 'forms') {
        const res = await whereUsedApi.scanForms(uses)
        return { mode, data: res.data }
      }
      if (mode === 'ci') {
        const res = await whereUsedApi.scanCiTypes(uses)
        return { mode, data: res.data }
      }
      const res = await whereUsedApi.migrationPlan()
      return { mode, data: res.data }
    },
    onSuccess: (result) => setScanResult(result),
  })

  const parsedMinUses = Math.min(10, Math.max(1, Number(minUses) || 2))
  const runScan = (mode: ScanMode) => scanMutation.mutate({ mode, uses: parsedMinUses })

  const formsCandidates: FormCandidate[] | null = scanResult
    ? (scanResult.mode === 'forms'
      ? scanResult.data.candidates
      : scanResult.mode === 'plan'
        ? (scanResult.data as MigrationPlan).forms.candidates
        : null)
    : null
  const ciCandidates: CiCandidate[] | null = scanResult
    ? (scanResult.mode === 'ci'
      ? scanResult.data.candidates
      : scanResult.mode === 'plan'
        ? (scanResult.data as MigrationPlan).ci_types.candidates
        : null)
    : null
  const plan: MigrationPlan | null = scanResult?.mode === 'plan'
    ? scanResult.data as MigrationPlan
    : null

  const renderFormsTable = (rows: FormCandidate[]) => (
    rows.length === 0 ? (
      <p style={{ color: '#7f8c8d' }}>{t('whereUsed.noCandidates')}</p>
    ) : (
      <div style={{ overflowX: 'auto' }}>
        <table className="table">
          <thead>
            <tr>
              <th>{t('whereUsed.colField')}</th>
              <th>{t('whereUsed.colType')}</th>
              <th>{t('whereUsed.colCount')}</th>
              <th>{t('whereUsed.colUsedIn')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={`${c.field_name}:${c.type}`}>
                <td><code>{c.field_name}</code></td>
                <td>{c.type}</td>
                <td>{c.count}</td>
                <td>{c.forms.map((f) => f.form_name).join(', ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  )

  const renderCiTable = (rows: CiCandidate[]) => (
    rows.length === 0 ? (
      <p style={{ color: '#7f8c8d' }}>{t('whereUsed.noCandidates')}</p>
    ) : (
      <div style={{ overflowX: 'auto' }}>
        <table className="table">
          <thead>
            <tr>
              <th>{t('whereUsed.colField')}</th>
              <th>{t('whereUsed.colType')}</th>
              <th>{t('whereUsed.colCount')}</th>
              <th>{t('whereUsed.colUsedIn')}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={`${c.field_key}:${c.type}`}>
                <td><code>{c.field_key}</code></td>
                <td>{c.type}</td>
                <td>{c.count}</td>
                <td>{c.ci_types.map((ci) => ci.ci_type_name).join(', ')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    )
  )

  return (
    <div style={{ padding: '1.5rem' }}>
      <h2 style={{ marginBottom: '0.5rem' }}>{t('whereUsed.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: 0 }}>{t('whereUsed.intro')}</p>

      <div className="card" style={{ marginBottom: '1rem' }}>
        <h3 className="card-title">{t('whereUsed.referencesTitle')}</h3>
        <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem', maxWidth: '420px' }}>
          <span>{t('whereUsed.fieldLabel')}</span>
          <select
            className="form-select"
            aria-label={t('whereUsed.fieldLabel')}
            value={fieldId}
            onChange={(e) => setFieldId(e.target.value)}
          >
            <option value="">{t('whereUsed.selectField')}</option>
            {(fields || []).map((f) => (
              <option key={f.id} value={f.id}>{f.label} ({f.key})</option>
            ))}
          </select>
        </label>
        {fieldsLoading && <p>{t('whereUsed.loadingFields')}</p>}
        {fieldsError && <p style={{ color: '#c0392b' }}>{t('whereUsed.fieldsFailed')}</p>}
        {fieldId !== '' && refsLoading && <p style={{ marginTop: '0.75rem' }}>{t('whereUsed.loadingReferences')}</p>}
        {fieldId !== '' && refsError && (
          <p style={{ color: '#c0392b', marginTop: '0.75rem' }}>{t('whereUsed.referencesFailed')}</p>
        )}
        {refs && (
          <div style={{ marginTop: '1rem' }}>
            <p style={{ fontWeight: 600 }}>
              {t('whereUsed.totalReferences', { count: refs.total_references })}
            </p>
            <h4>{t('whereUsed.formsHeading')}</h4>
            {refs.forms.length === 0 ? (
              <p style={{ color: '#7f8c8d' }}>{t('whereUsed.noReferences')}</p>
            ) : (
              <div style={{ overflowX: 'auto' }}>
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t('whereUsed.colName')}</th>
                      <th>{t('whereUsed.colField')}</th>
                      <th>{t('whereUsed.colReferenceType')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {refs.forms.map((r) => (
                      <tr key={`form-${r.id}-${r.field_name || ''}`}>
                        <td>{r.name}</td>
                        <td><code>{r.field_name || '-'}</code></td>
                        <td>{r.reference_type || '-'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <h4>{t('whereUsed.ciHeading')}</h4>
            {refs.ci_types.length === 0 ? (
              <p style={{ color: '#7f8c8d' }}>{t('whereUsed.noReferences')}</p>
            ) : (
              <div style={{ overflowX: 'auto' }}>
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t('whereUsed.colName')}</th>
                      <th>{t('whereUsed.colField')}</th>
                      <th>{t('whereUsed.colReferenceType')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {refs.ci_types.map((r) => (
                      <tr key={`ci-${r.id}-${r.field_key || ''}`}>
                        <td>{r.name}</td>
                        <td><code>{r.field_key || '-'}</code></td>
                        <td>{r.reference_type || '-'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>

      <div className="card">
        <h3 className="card-title">{t('whereUsed.scansTitle')}</h3>
        <p style={{ color: '#7f8c8d' }}>{t('whereUsed.scansIntro')}</p>
        <div style={{ display: 'flex', gap: '0.75rem', alignItems: 'flex-end', flexWrap: 'wrap' }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: '0.25rem', width: '160px' }}>
            <span>{t('whereUsed.minUses')}</span>
            <input
              type="number"
              min={1}
              max={10}
              className="form-input"
              aria-label={t('whereUsed.minUses')}
              value={minUses}
              onChange={(e) => setMinUses(e.target.value)}
            />
          </label>
          <button
            type="button" className="btn btn-primary"
            onClick={() => runScan('forms')} disabled={scanMutation.isPending}
          >
            {t('whereUsed.scanForms')}
          </button>
          <button
            type="button" className="btn btn-primary"
            onClick={() => runScan('ci')} disabled={scanMutation.isPending}
          >
            {t('whereUsed.scanCiTypes')}
          </button>
          <button
            type="button" className="btn btn-secondary"
            onClick={() => runScan('plan')} disabled={scanMutation.isPending}
          >
            {t('whereUsed.migrationPlan')}
          </button>
        </div>
        {scanMutation.isPending && <p style={{ marginTop: '0.75rem' }}>{t('whereUsed.scanning')}</p>}
        {scanMutation.isError && (
          <p style={{ color: '#c0392b', marginTop: '0.75rem' }}>
            {errorText(scanMutation.error, t('whereUsed.scanFailed'))}
          </p>
        )}
        {scanResult && !scanMutation.isPending && (
          <div style={{ marginTop: '1rem' }}>
            {plan && (
              <div style={{ marginBottom: '1rem' }}>
                <p style={{ fontWeight: 600 }}>
                  {t('whereUsed.planSummary', { count: plan.summary.total_candidates })}
                </p>
                <p style={{ color: '#7f8c8d' }}>{plan.summary.recommendation}</p>
              </div>
            )}
            {formsCandidates && (
              <>
                <h4>{t('whereUsed.formsCandidates')}</h4>
                {renderFormsTable(formsCandidates)}
              </>
            )}
            {ciCandidates && (
              <>
                <h4>{t('whereUsed.ciCandidates')}</h4>
                {renderCiTable(ciCandidates)}
              </>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
