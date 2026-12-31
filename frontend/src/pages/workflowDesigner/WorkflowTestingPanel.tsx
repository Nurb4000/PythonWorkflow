import React, { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { confirmDialog } from '../../components/AppDialogs'
import { workflowApi } from '../../services/api'
import { useTranslation } from '../../i18n'

interface TestingStep {
  id: number
  title?: string
  step_type: string
  position?: number
}

interface Props {
  workflowId: number
  steps: TestingStep[]
}

interface CaseForm {
  name: string
  description: string
  input_data: string
  expected_output: string
  enabled: boolean
}

const EMPTY_FORM: CaseForm = {
  name: '',
  description: '',
  input_data: '{}',
  expected_output: '{}',
  enabled: true,
}

const errorText = (err: any, fallback: string) =>
  err?.response?.data?.detail || fallback

export const WorkflowTestingPanel: React.FC<Props> = ({ workflowId, steps }) => {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<'debug' | 'cases'>('debug')

  // Debug state
  const [debugInput, setDebugInput] = useState('{}')
  const [startStepId, setStartStepId] = useState('')
  const [before, setBefore] = useState<number[]>([])
  const [after, setAfter] = useState<number[]>([])
  const [session, setSession] = useState<any | null>(null)
  const [debugError, setDebugError] = useState('')
  const [debugBusy, setDebugBusy] = useState(false)

  // Test case state
  const [form, setForm] = useState<CaseForm>(EMPTY_FORM)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [caseError, setCaseError] = useState('')
  const [caseMessage, setCaseMessage] = useState('')
  const [runSummary, setRunSummary] = useState<any | null>(null)
  const [runResult, setRunResult] = useState<any | null>(null)
  const [caseBusy, setCaseBusy] = useState(false)

  const { data: casesData } = useQuery({
    queryKey: ['workflow-test-cases', workflowId],
    queryFn: async () => (await workflowApi.listTestCases(workflowId)).data,
  })
  const cases: any[] = casesData?.items || []

  const sortedSteps = [...steps].sort((a, b) => (a.position ?? 0) - (b.position ?? 0))
  const stepLabel = (step: TestingStep) => `#${step.id} ${step.title || step.step_type}`

  const toggleBreakpoint = (
    list: number[],
    setList: React.Dispatch<React.SetStateAction<number[]>>,
    id: number,
  ) => {
    setList(list.includes(id) ? list.filter((x) => x !== id) : [...list, id])
  }

  const runDebug = async (fn: () => Promise<any>) => {
    setDebugBusy(true)
    setDebugError('')
    try {
      const res = await fn()
      setSession(res.data)
    } catch (err: any) {
      setDebugError(errorText(err, t('workflowTesting.debugFailed')))
    } finally {
      setDebugBusy(false)
    }
  }

  const startDebug = () => {
    let input: any
    try {
      input = JSON.parse(debugInput || '{}')
    } catch {
      setDebugError(t('workflowTesting.invalidJson'))
      return
    }
    runDebug(() => workflowApi.debugStart(workflowId, {
      input_data: input,
      start_step_id: startStepId ? Number(startStepId) : null,
      breakpoints_before: before,
      breakpoints_after: after,
    }))
  }

  const parseObject = (raw: string): any | null => {
    try {
      const value = JSON.parse(raw || '{}')
      if (value === null || typeof value !== 'object' || Array.isArray(value)) return null
      return value
    } catch {
      return null
    }
  }

  const saveCase = async () => {
    setCaseError('')
    setCaseMessage('')
    if (!form.name.trim()) {
      setCaseError(t('workflowTesting.nameRequired'))
      return
    }
    const inputData = parseObject(form.input_data)
    const expectedOutput = parseObject(form.expected_output)
    if (inputData === null || expectedOutput === null) {
      setCaseError(t('workflowTesting.invalidJson'))
      return
    }
    setCaseBusy(true)
    try {
      const payload = {
        name: form.name.trim(),
        description: form.description,
        input_data: inputData,
        expected_output: expectedOutput,
        enabled: form.enabled,
      }
      if (editingId !== null) {
        await workflowApi.updateTestCase(workflowId, editingId, payload)
      } else {
        await workflowApi.createTestCase(workflowId, payload)
      }
      setForm(EMPTY_FORM)
      setEditingId(null)
      setCaseMessage(t('workflowTesting.caseSaved'))
      await queryClient.invalidateQueries({ queryKey: ['workflow-test-cases', workflowId] })
    } catch (err: any) {
      setCaseError(errorText(err, t('workflowTesting.caseFailed')))
    } finally {
      setCaseBusy(false)
    }
  }

  const editCase = (item: any) => {
    setEditingId(item.id)
    setCaseMessage('')
    setCaseError('')
    setForm({
      name: item.name || '',
      description: item.description || '',
      input_data: JSON.stringify(item.input_data || {}, null, 2),
      expected_output: JSON.stringify(item.expected_output || {}, null, 2),
      enabled: item.enabled !== false,
    })
  }

  const deleteCase = async (item: any) => {
    const ok = await confirmDialog(t('workflowTesting.deleteConfirm', { name: item.name }))
    if (!ok) return
    setCaseError('')
    try {
      await workflowApi.deleteTestCase(workflowId, item.id)
      if (editingId === item.id) {
        setEditingId(null)
        setForm(EMPTY_FORM)
      }
      await queryClient.invalidateQueries({ queryKey: ['workflow-test-cases', workflowId] })
    } catch (err: any) {
      setCaseError(errorText(err, t('workflowTesting.caseFailed')))
    }
  }

  const runCase = async (item: any) => {
    setCaseError('')
    setRunSummary(null)
    setCaseBusy(true)
    try {
      const res = await workflowApi.runTestCase(workflowId, item.id)
      setRunResult(res.data)
      await queryClient.invalidateQueries({ queryKey: ['workflow-test-cases', workflowId] })
    } catch (err: any) {
      setCaseError(errorText(err, t('workflowTesting.caseFailed')))
    } finally {
      setCaseBusy(false)
    }
  }

  const runAllCases = async () => {
    setCaseError('')
    setRunResult(null)
    setCaseBusy(true)
    try {
      const res = await workflowApi.runAllTestCases(workflowId)
      setRunSummary(res.data)
      await queryClient.invalidateQueries({ queryKey: ['workflow-test-cases', workflowId] })
    } catch (err: any) {
      setCaseError(errorText(err, t('workflowTesting.caseFailed')))
    } finally {
      setCaseBusy(false)
    }
  }

  const caseBadge = (item: any) => {
    if (item.enabled === false) return <span className="badge badge-secondary">{t('workflowTesting.disabled')}</span>
    if (item.last_run_passed === true) return <span className="badge badge-success">{t('workflowTesting.passed')}</span>
    if (item.last_run_passed === false) return <span className="badge badge-danger">{t('workflowTesting.failed')}</span>
    return <span className="badge badge-secondary">{t('workflowTesting.notRun')}</span>
  }

  return (
    <div className="card" style={{ marginTop: '1rem' }} data-testid="workflow-testing-panel">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
        <h3 className="card-title" style={{ margin: 0 }}>{t('workflowTesting.title')}</h3>
        <div style={{ display: 'flex', gap: '0.5rem' }}>
          <button className={`btn btn-sm ${tab === 'debug' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => setTab('debug')}>
            {t('workflowTesting.debugTab')}
          </button>
          <button className={`btn btn-sm ${tab === 'cases' ? 'btn-primary' : 'btn-secondary'}`} onClick={() => setTab('cases')}>
            {t('workflowTesting.casesTab')}
          </button>
        </div>
      </div>
      <p style={{ color: '#666', fontSize: '0.85rem', marginBottom: '0.75rem' }}>{t('workflowTesting.hint')}</p>

      {tab === 'debug' && (
        <div>
          <p style={{ color: '#666', fontSize: '0.85rem', marginBottom: '0.75rem' }}>{t('workflowTesting.debugHint')}</p>
          <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: '0.75rem', marginBottom: '0.75rem' }}>
            <div className="form-group" style={{ margin: 0 }}>
              <label className="form-label">{t('workflowTesting.inputJson')}</label>
              <textarea aria-label={t('workflowTesting.inputJson')} className="form-textarea" rows={3} value={debugInput} onChange={(e) => setDebugInput(e.target.value)} />
            </div>
            <div className="form-group" style={{ margin: 0 }}>
              <label className="form-label">{t('workflowTesting.startStep')}</label>
              <select className="form-select" value={startStepId} onChange={(e) => setStartStepId(e.target.value)}>
                <option value="">{t('workflowTesting.startFromBeginning')}</option>
                {sortedSteps.map((step) => (
                  <option key={step.id} value={step.id}>{stepLabel(step)}</option>
                ))}
              </select>
            </div>
          </div>
          {sortedSteps.length > 0 && (
            <div style={{ marginBottom: '0.75rem' }}>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))', gap: '0.4rem' }}>
                {sortedSteps.map((step) => (
                  <div key={step.id} style={{ border: '1px solid #eee', borderRadius: '4px', padding: '0.35rem 0.5rem', fontSize: '0.82rem' }}>
                    <div>{stepLabel(step)}</div>
                    <label style={{ marginRight: '0.6rem' }}>
                      <input type="checkbox" checked={before.includes(step.id)} onChange={() => toggleBreakpoint(before, setBefore, step.id)} /> {t('workflowTesting.breakpointsBefore')}
                    </label>
                    <label>
                      <input type="checkbox" checked={after.includes(step.id)} onChange={() => toggleBreakpoint(after, setAfter, step.id)} /> {t('workflowTesting.breakpointsAfter')}
                    </label>
                  </div>
                ))}
              </div>
            </div>
          )}
          <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.75rem' }}>
            <button className="btn btn-primary" onClick={startDebug} disabled={debugBusy}>{t('workflowTesting.startDebug')}</button>
            <button className="btn btn-secondary" onClick={() => runDebug(() => workflowApi.debugStep(workflowId, session.id))} disabled={debugBusy || !session || session.status !== 'paused'}>{t('workflowTesting.step')}</button>
            <button className="btn btn-secondary" onClick={() => runDebug(() => workflowApi.debugContinue(workflowId, session.id))} disabled={debugBusy || !session || session.status !== 'paused'}>{t('workflowTesting.continue')}</button>
            <button className="btn btn-secondary" onClick={() => runDebug(() => workflowApi.debugStop(workflowId, session.id))} disabled={debugBusy || !session || session.status !== 'paused'}>{t('workflowTesting.stop')}</button>
          </div>
          {debugError && <div className="error" style={{ marginBottom: '0.5rem' }}>{debugError}</div>}
          {session && (
            <div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '1rem', marginBottom: '0.5rem', fontSize: '0.9rem' }}>
                <span><strong>{t('workflowTesting.status')}:</strong> {session.status}</span>
                <span><strong>{t('workflowTesting.nextStep')}:</strong> {session.next_step_title || session.next_step_id || '-'}</span>
                <span><strong>{t('workflowTesting.completedSteps')}:</strong> {session.completed_steps} / {session.total_steps}</span>
              </div>
              {(session.errors || []).length > 0 && (
                <div className="error" style={{ marginBottom: '0.5rem' }}>
                  {session.errors.map((err: string, i: number) => <div key={i}>{err}</div>)}
                </div>
              )}
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.75rem' }}>
                <div>
                  <strong>{t('workflowTesting.context')}</strong>
                  <pre style={{ background: '#f7f7f7', padding: '0.5rem', borderRadius: '4px', maxHeight: '240px', overflow: 'auto', fontSize: '0.8rem' }}>
                    {JSON.stringify(session.context || {}, null, 2)}
                  </pre>
                </div>
                <div>
                  <strong>{t('workflowTesting.stepLog')}</strong>
                  <ul style={{ marginTop: '0.4rem', fontSize: '0.85rem' }}>
                    {(session.steps || []).map((st: any, i: number) => (
                      <li key={i}>
                        {st.title} ({st.step_type}) - {st.status}
                        {(st.route_taken || []).length > 0 && <> → {st.route_taken.join(', ')}</>}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {tab === 'cases' && (
        <div>
          <p style={{ color: '#666', fontSize: '0.85rem', marginBottom: '0.75rem' }}>{t('workflowTesting.casesHint')}</p>
          {caseError && <div className="error" style={{ marginBottom: '0.5rem' }}>{caseError}</div>}
          {caseMessage && <div className="success" style={{ marginBottom: '0.5rem' }}>{caseMessage}</div>}
          <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.75rem' }}>
            <button className="btn btn-primary" onClick={runAllCases} disabled={caseBusy || cases.length === 0}>{t('workflowTesting.runAll')}</button>
          </div>
          {runSummary && (
            <div style={{ marginBottom: '0.75rem' }}>
              <div className="card" style={{ padding: '0.5rem' }}>
                <strong>{t('workflowTesting.runSummary', { passed: runSummary.passed, failed: runSummary.failed, skipped: runSummary.skipped })}</strong>
                {(runSummary.results || []).filter((r: any) => !r.passed).map((r: any) => (
                  <div key={r.test_case_id} style={{ color: '#c0392b', fontSize: '0.85rem', marginTop: '0.25rem' }}>
                    {r.name}: {(r.errors || []).join('; ')}
                  </div>
                ))}
              </div>
            </div>
          )}
          {runResult && (
            <div style={{ marginBottom: '0.75rem' }}>
              <div className={`card ${runResult.passed ? 'success' : 'error'}`} style={{ padding: '0.5rem' }}>
                <strong>{runResult.name}: {runResult.passed ? t('workflowTesting.passed') : t('workflowTesting.failed')}</strong>
                {(runResult.errors || []).length > 0 && (
                  <div style={{ marginTop: '0.25rem' }}>
                    <strong>{t('workflowTesting.errors')}:</strong>
                    <ul>
                      {runResult.errors.map((err: string, i: number) => <li key={i}>{err}</li>)}
                    </ul>
                  </div>
                )}
                <pre style={{ background: '#f7f7f7', padding: '0.5rem', borderRadius: '4px', maxHeight: '180px', overflow: 'auto', fontSize: '0.8rem' }}>
                  {JSON.stringify(runResult.final_context || {}, null, 2)}
                </pre>
              </div>
            </div>
          )}

          {cases.length === 0 && <p style={{ color: '#666' }}>{t('workflowTesting.noCases')}</p>}
          {cases.map((item) => (
            <div key={item.id} style={{ border: '1px solid #eee', borderRadius: '6px', padding: '0.6rem', marginBottom: '0.5rem' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '0.5rem' }}>
                <div>
                  <strong>{item.name}</strong> {caseBadge(item)}
                  {item.description && <div style={{ color: '#666', fontSize: '0.85rem' }}>{item.description}</div>}
                </div>
                <div style={{ display: 'flex', gap: '0.4rem' }}>
                  <button className="btn btn-sm btn-primary" onClick={() => runCase(item)} disabled={caseBusy}>{t('workflowTesting.run')}</button>
                  <button className="btn btn-sm btn-secondary" onClick={() => editCase(item)}>{t('workflowTesting.edit')}</button>
                  <button className="btn btn-sm btn-danger" onClick={() => deleteCase(item)}>{t('workflowTesting.delete')}</button>
                </div>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.5rem', marginTop: '0.4rem', fontSize: '0.8rem' }}>
                <div><strong>{t('workflowTesting.inputData')}:</strong> <code>{JSON.stringify(item.input_data || {})}</code></div>
                <div><strong>{t('workflowTesting.expectedOutput')}:</strong> <code>{JSON.stringify(item.expected_output || {})}</code></div>
              </div>
            </div>
          ))}

          <div className="card" style={{ padding: '0.75rem', marginTop: '0.75rem' }}>
            <h4 style={{ marginTop: 0 }}>{editingId !== null ? t('workflowTesting.editCase') : t('workflowTesting.newCase')}</h4>
            <div className="form-group">
              <label className="form-label">{t('workflowTesting.name')}</label>
              <input aria-label={t('workflowTesting.name')} className="form-input" type="text" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </div>
            <div className="form-group">
              <label className="form-label">{t('workflowTesting.description')}</label>
              <input aria-label={t('workflowTesting.description')} className="form-input" type="text" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.75rem' }}>
              <div className="form-group">
                <label className="form-label">{t('workflowTesting.inputData')}</label>
                <textarea aria-label={t('workflowTesting.inputData')} className="form-textarea" rows={4} value={form.input_data} onChange={(e) => setForm({ ...form, input_data: e.target.value })} />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowTesting.expectedOutput')}</label>
                <textarea aria-label={t('workflowTesting.expectedOutput')} className="form-textarea" rows={4} value={form.expected_output} onChange={(e) => setForm({ ...form, expected_output: e.target.value })} />
              </div>
            </div>
            <label style={{ display: 'block', marginBottom: '0.75rem' }}>
              <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> {t('workflowTesting.enabled')}
            </label>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button className="btn btn-success" onClick={saveCase} disabled={caseBusy}>{t('workflowTesting.save')}</button>
              {editingId !== null && (
                <button className="btn btn-secondary" onClick={() => { setEditingId(null); setForm(EMPTY_FORM) }}>{t('workflowTesting.cancel')}</button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
