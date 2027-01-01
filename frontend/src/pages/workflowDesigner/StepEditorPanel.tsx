import React from 'react'
import type { GroupOption, UserOption } from './designerGraph'
import { AiAssistPanel, unwrapAiAssistResponse } from '../../components/AiAssistPanel'
import { aiApi } from '../../services/api'

const findMatchingOptionId = (value: any, options: any[] | undefined, fields: string[]): number | null => {
  if (value === null || value === undefined || value === '') return null
  const text = String(value).trim()
  if (/^\d+$/.test(text)) {
    const id = Number(text)
    if (!options?.length || options.some((option) => option.id === id)) return id
  }
  const needle = text.toLowerCase()
  const hit = (options || []).find((option) =>
    fields.some((field) => String(option?.[field] || '').toLowerCase() === needle)
  )
  return hit ? Number(hit.id) : null
}

// Extracted from WorkflowDesigner.tsx (finding #13) to keep the page component smaller.
// The panel receives the designer state and handlers through a single context object.
export const StepEditorPanel: React.FC<{ ctx: Record<string, any> }> = ({ ctx }) => {
  const {
    END_TARGET,
    QueryBuilder,
    addRoute,
    cmdbTypes,
    dbTables,
    dbVisualMode,
    dbVisualQuery,
    draftSteps,
    editingDef,
    editingDescription,
    editingTitle,
    forms,
    groups,
    handleDeleteStep,
    handleSaveStep,
    handleUpdateStepField,
    nodeAiPanelOpen,
    removeRoute,
    renderFormActions,
    renderNodeAiPanel,
    reportVisualMode,
    reportVisualQuery,
    selectedStep,
    setDbVisualMode,
    setDbVisualQuery,
    setEditingDef,
    setEditingDescription,
    setEditingTitle,
    setNodeAiPanelOpen,
    setReportVisualMode,
    setReportVisualQuery,
    setSaveNodeError,
    setSaveNodeForm,
    setSaveNodeSuccess,
    setSelectedStep,
    setShowSaveNodeModal,
    stepEditDialogRef,
    t,
    updateRoute,
    users,
    workflows,
  } = ctx

    if (!selectedStep) return null

    const st = selectedStep.step_type

    const connectionSection = () => {
      if (st === 'condition' || st === 'start' || st === 'end') return null

      const targets: (number | null)[] = editingDef?.next_step_ids ||
        (editingDef?.next_step_id ? [editingDef.next_step_id] : [])

      const updateTargets = (updated: (number | null)[]) => {
        setEditingDef((prev: any) => {
          const next = { ...prev, next_step_ids: updated }
          delete next.next_step_id
          return next
        })
      }

      return (
        <div className="form-group" style={{ marginBottom: '1rem', padding: '0.75rem', background: '#f0f4f8', borderRadius: '6px' }}>
          <label className="form-label" style={{ fontWeight: 'bold' }}>
            {t('workflowDesigner.outputsLabel')}
          </label>
          {targets.map((targetId, i) => (
            <div key={i} style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.5rem', alignItems: 'center' }}>
              <span style={{ minWidth: '20px', fontSize: '0.8rem', color: '#7f8c8d' }}>{i + 1}.</span>
              <select className="form-select"
                value={targetId || ''}
                onChange={(e) => {
                  const val = e.target.value ? Number(e.target.value) : null
                  const updated = [...targets]
                  updated[i] = val as any
                  updateTargets(updated)
                }}
                style={{ flex: 1 }}>
                <option value="">{t('workflowDesigner.disconnected')}</option>
                <option value={END_TARGET}>{t('workflowDesigner.endStopHere')}</option>
                {draftSteps
                  ?.filter((s: any) => s.id !== selectedStep.id)
                  .map((s: any) => (
                    <option key={s.id} value={s.id}>
                      [{s.id}] {s.title || s.step_type}{s.definition?.name ? ` - ${s.definition.name}` : ''}
                    </option>
                  ))}
              </select>
              <button className="btn btn-sm btn-danger" title={t('workflowDesigner.removeOutput')}
                onClick={() => updateTargets(targets.filter((_, idx) => idx !== i))}>
                ✕
              </button>
            </div>
          ))}
          <button className="btn btn-sm btn-primary" onClick={() => updateTargets([...targets, null])}>
            {t('workflowDesigner.addOutput')}
          </button>

          {/* M6: route a failed step to a handler instead of failing the run */}
          <div style={{ marginTop: '0.75rem', paddingTop: '0.75rem', borderTop: '1px solid #d6dde5' }}>
            <label className="form-label" style={{ fontWeight: 'bold', color: '#b71c1c' }}>
              {t('workflowDesigner.onFailureOptional')}
            </label>
            <small style={{ display: 'block', color: '#666', marginBottom: '0.5rem' }}>
              {t('workflowDesigner.onFailureHint')}
            </small>
            <select className="form-select" value={editingDef?.on_failure_target_step_id ?? ''}
              onChange={(e) => handleUpdateStepField('on_failure_target_step_id', e.target.value ? Number(e.target.value) : null)}>
              <option value="">{t('workflowDesigner.noHandler')}</option>
              {draftSteps
                ?.filter((s: any) => s.id !== selectedStep.id)
                .map((s: any) => (
                  <option key={s.id} value={s.id}>
                    [{s.id}] {s.title || s.step_type}
                  </option>
                ))}
            </select>
            <input className="form-input" type="text" style={{ marginTop: '0.5rem' }}
              value={editingDef?.on_failure_filter || ''}
              onChange={(e) => handleUpdateStepField('on_failure_filter', e.target.value || null)}
              placeholder={t('workflowDesigner.filterPlaceholder')} />
            <small style={{ color: '#7f8c8d' }}>
              {t('workflowDesigner.availableInFilters')} <code>error</code>, <code>error_type</code>, <code>_last_error</code>, <code>_failed_step_id</code>.
            </small>
          </div>
        </div>
      )
    }

    const editorFields = () => {
      switch (st) {
        case 'api_call':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.method')}</label>
                <select className="form-select" value={editingDef.method || 'GET'}
                  onChange={(e) => handleUpdateStepField('method', e.target.value)}>
                  <option value="GET">GET</option>
                  <option value="POST">POST</option>
                  <option value="PUT">PUT</option>
                  <option value="DELETE">DELETE</option>
                  <option value="PATCH">PATCH</option>
                </select>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.url')}</label>
                <input className="form-input" type="text" value={editingDef.url || ''}
                  onChange={(e) => handleUpdateStepField('url', e.target.value)}
                  placeholder="https://api.example.com/endpoint" />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.credentialName')}</label>
                <input className="form-input" type="text" value={editingDef.credential_name || ''}
                  onChange={(e) => handleUpdateStepField('credential_name', e.target.value)}
                  placeholder="billing-api" />
                <small style={{ color: '#666' }}>{t('workflowDesigner.credentialNameHint')}</small>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.headersJson')}</label>
                <textarea className="form-textarea" rows={3}
                  value={typeof editingDef.headers === 'object' ? JSON.stringify(editingDef.headers, null, 2) : editingDef.headers || ''}
                  onChange={(e) => {
                    try { handleUpdateStepField('headers', JSON.parse(e.target.value)) }
                    catch { handleUpdateStepField('headers', e.target.value) }
                  }}
                  placeholder='{"Authorization": "Bearer ..."}' />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.bodyJson')}</label>
                <textarea className="form-textarea" rows={4}
                  value={typeof editingDef.body === 'object' ? JSON.stringify(editingDef.body, null, 2) : editingDef.body || ''}
                  onChange={(e) => {
                    try { handleUpdateStepField('body', JSON.parse(e.target.value)) }
                    catch { handleUpdateStepField('body', e.target.value) }
                  }}
                  placeholder='{"key": "value"}' />
              </div>
            </>
          )
        case 'database_query':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.queryType')}</label>
                <select className="form-select" value={editingDef.query_type || 'select'}
                  onChange={(e) => {
                    handleUpdateStepField('query_type', e.target.value)
                    if (e.target.value !== 'select') {
                      setDbVisualMode(false)
                    }
                  }}>
                  <option value="select">SELECT</option>
                  <option value="insert">INSERT</option>
                  <option value="update">UPDATE</option>
                  <option value="delete">DELETE</option>
                  <option value="upsert">UPSERT</option>
                </select>
              </div>

              {editingDef.query_type === 'select' && (
                <div className="form-group">
                  <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', cursor: 'pointer' }}>
                    <input
                      type="checkbox"
                      checked={dbVisualMode}
                      onChange={(e) => setDbVisualMode(e.target.checked)}
                      style={{ width: '18px', height: '18px' }}
                    />
                    <span className="form-label" style={{ margin: 0 }}>{t('workflowDesigner.useVisualBuilder')}</span>
                  </label>
                </div>
              )}

              {editingDef.query_type === 'select' && dbVisualMode ? (
                <div style={{ maxHeight: '400px', overflow: 'auto' }}>
                  <QueryBuilder
                    tables={dbTables || []}
                    value={dbVisualQuery}
                    onChange={(q: any) => {
                      setDbVisualQuery(q)
                      handleUpdateStepField('table', q.table)
                      handleUpdateStepField('visual_query', q)
                    }}
                  />
                </div>
              ) : (
                <>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.table')}</label>
                    <input className="form-input" type="text" value={editingDef.table || ''}
                      onChange={(e) => handleUpdateStepField('table', e.target.value)}
                      placeholder="users" />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.queryCondition')}</label>
                    <textarea className="form-textarea" rows={3} value={editingDef.query || ''}
                      onChange={(e) => handleUpdateStepField('query', e.target.value)}
                      placeholder="WHERE status = 'active'" />
                  </div>
                </>
              )}

              {(editingDef.query_type === 'insert' || editingDef.query_type === 'update' || editingDef.query_type === 'upsert') && (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.dataJson')}</label>
                  <textarea className="form-textarea" rows={4}
                    value={typeof editingDef.data === 'object' ? JSON.stringify(editingDef.data, null, 2) : editingDef.data || ''}
                    onChange={(e) => {
                      try { handleUpdateStepField('data', JSON.parse(e.target.value)) }
                      catch { handleUpdateStepField('data', e.target.value) }
                    }}
                    placeholder='{"name": "John", "email": "john@example.com"}' />
                </div>
              )}

              {(editingDef.query_type === 'update' || editingDef.query_type === 'delete') && (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.conditionsJson')}</label>
                  <textarea className="form-textarea" rows={3}
                    value={typeof editingDef.conditions === 'object' ? JSON.stringify(editingDef.conditions, null, 2) : editingDef.conditions || ''}
                    onChange={(e) => {
                      try { handleUpdateStepField('conditions', JSON.parse(e.target.value)) }
                      catch { handleUpdateStepField('conditions', e.target.value) }
                    }}
                    placeholder='{"id": 1}' />
                </div>
              )}
            </>
          )
        case 'email':
          return (
            <>
              <AiAssistPanel
                testId="email-step-ai-assist"
                label={t('workflowDesigner.emailAiAssistLabel')}
                placeholder={t('workflowDesigner.emailAiAssistPlaceholder')}
                buttonLabel={t('workflowDesigner.aiSuggest')}
                loadingLabel={t('workflowDesigner.generating')}
                errorFallback={t('workflowDesigner.aiAssistFailed')}
                onAssist={async (description) => {
                  const res = await aiApi.assistEmailTemplate({ action: 'generate', description })
                  const config = unwrapAiAssistResponse(res.data) || {}
                  const updates: Record<string, any> = {}
                  if (config.subject) updates.subject = String(config.subject)
                  const body = config.body_text || config.body || config.body_html
                  if (body) updates.body = String(body)
                  if (!Object.keys(updates).length) throw new Error(t('workflowDesigner.aiNoApplicableFields'))
                  setEditingDef((prev: any) => ({ ...prev, ...updates }))
                  return t('workflowDesigner.aiAppliedReview')
                }}
              />
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.to')}</label>
                <input className="form-input" type="text" value={editingDef.to || ''}
                  onChange={(e) => handleUpdateStepField('to', e.target.value)}
                  placeholder="user@example.com" />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.cc')}</label>
                <input className="form-input" type="text" value={editingDef.cc || ''}
                  onChange={(e) => handleUpdateStepField('cc', e.target.value)}
                  placeholder={t('workflowDesigner.ccPlaceholder')} />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.bcc')}</label>
                <input className="form-input" type="text" value={editingDef.bcc || ''}
                  onChange={(e) => handleUpdateStepField('bcc', e.target.value)}
                  placeholder={t('workflowDesigner.bccPlaceholder')} />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.subject')}</label>
                <input className="form-input" type="text" value={editingDef.subject || ''}
                  onChange={(e) => handleUpdateStepField('subject', e.target.value)}
                  placeholder={t('workflowDesigner.subjectPlaceholder')} />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.body')}</label>
                <textarea className="form-textarea" rows={4} value={editingDef.body || ''}
                  onChange={(e) => handleUpdateStepField('body', e.target.value)}
                  placeholder={t('workflowDesigner.emailBodyPlaceholder')} />
              </div>
              <div style={{ borderTop: '1px solid #d6dde5', marginTop: '0.75rem', paddingTop: '0.75rem' }}>
                <small style={{ display: 'block', color: '#666', marginBottom: '0.5rem' }}>{t('workflowDesigner.emailTemplateHint')}</small>
                <div className="form-row" style={{ display: 'flex', gap: '0.75rem' }}>
                  <div className="form-group" style={{ flex: 1 }}>
                    <label className="form-label">{t('workflowDesigner.emailTemplateId')}</label>
                    <input className="form-input" type="number" value={editingDef.template_id || ''}
                      onChange={(e) => handleUpdateStepField('template_id', e.target.value ? Number(e.target.value) : null)} />
                  </div>
                  <div className="form-group" style={{ flex: 1 }}>
                    <label className="form-label">{t('workflowDesigner.emailTemplateName')}</label>
                    <input className="form-input" type="text" value={editingDef.template_name || ''}
                      onChange={(e) => handleUpdateStepField('template_name', e.target.value)} />
                  </div>
                </div>
                <div className="form-row" style={{ display: 'flex', gap: '0.75rem' }}>
                  <div className="form-group" style={{ flex: 1 }}>
                    <label className="form-label">{t('workflowDesigner.recipientGroupIds')}</label>
                    <input className="form-input" type="text" value={Array.isArray(editingDef.recipient_group_ids) ? editingDef.recipient_group_ids.join(', ') : editingDef.recipient_group_ids || ''}
                      onChange={(e) => handleUpdateStepField('recipient_group_ids', e.target.value.split(',').map((v) => v.trim()).filter(Boolean).map((v) => Number(v)).filter((v) => !Number.isNaN(v)))} />
                  </div>
                  <div className="form-group" style={{ flex: 1 }}>
                    <label className="form-label">{t('workflowDesigner.recipientGroupNames')}</label>
                    <input className="form-input" type="text" value={Array.isArray(editingDef.recipient_group_names) ? editingDef.recipient_group_names.join(', ') : editingDef.recipient_group_names || ''}
                      onChange={(e) => handleUpdateStepField('recipient_group_names', e.target.value.split(',').map((v) => v.trim()).filter(Boolean))} />
                  </div>
                </div>
              </div>
            </>
          )
        case 'condition':
          return (
            <>
              <div className="alert alert-info" style={{ marginBottom: '1rem', padding: '0.75rem', background: '#e3f2fd', borderRadius: '6px', fontSize: '0.85rem' }}>
                {t('workflowDesigner.conditionAlert')}
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.routesLabel')}</label>
                {(editingDef.routes || []).map((route: any, i: number) => (
                  <div key={i} style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.5rem', alignItems: 'center' }}>
                    <span style={{ fontWeight: 'bold', minWidth: '60px', fontSize: '0.8rem' }}>{t('workflowDesigner.routeN', { n: i + 1 })}</span>
                    <input className="form-input" type="text" value={route.expression || ''}
                      onChange={(e) => updateRoute(i, 'expression', e.target.value)}
                      placeholder="e.g., data['amount'] > 100" 
                      style={{ flex: 1, borderColor: !route.expression ? '#e74c3c' : undefined }} />
                    {(!route.expression || route.expression.trim() === '') && (
                      <span style={{ color: '#e74c3c', fontSize: '0.75rem', minWidth: '80px' }}>{t('workflowDesigner.emptyBang')}</span>
                    )}
                    <select className="form-select"
                      value={route.target_step_id || ''}
                      onChange={(e) => updateRoute(i, 'target_step_id', e.target.value ? Number(e.target.value) : null)}
                      style={{ minWidth: '140px' }}>
                      <option value="">{t('workflowDesigner.selectStep')}</option>
                      <option value={END_TARGET}>{t('workflowDesigner.endStopHere')}</option>
                      {draftSteps
                        ?.filter((s: any) => s.id !== selectedStep.id)
                        .map((s: any) => (
                          <option key={s.id} value={s.id}>
                            [{s.id}] {s.title || s.step_type}{s.definition?.name ? ` - ${s.definition.name}` : ''}
                          </option>
                        ))}
                    </select>
                    <button className="btn btn-sm btn-danger" onClick={() => removeRoute(i)}>×</button>
                  </div>
                ))}
                <button className="btn btn-sm btn-primary" onClick={addRoute}>{t('workflowDesigner.addRoute')}</button>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.elseTarget')}</label>
                <select className="form-select"
                  value={editingDef.default_target_step_id || ''}
                  onChange={(e) => handleUpdateStepField('default_target_step_id', e.target.value ? Number(e.target.value) : null)}
                  style={{ width: '100%' }}>
                  <option value="">{t('workflowDesigner.noDefault')}</option>
                  <option value={END_TARGET}>{t('workflowDesigner.endStopHere')}</option>
                  {draftSteps
                    ?.filter((s: any) => s.id !== selectedStep.id)
                    .map((s: any) => (
                      <option key={s.id} value={s.id}>
                        [{s.id}] {s.title || s.step_type}{s.definition?.name ? ` - ${s.definition.name}` : ''}
                      </option>
                    ))}
                </select>
                <small style={{ color: '#666' }}>{t('workflowDesigner.elseHint')}</small>
              </div>
            </>
          )
        case 'form':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.selectFormLabel')}</label>
                <select className="form-select" value={editingDef.form_id || ''}
                  onChange={(e) => {
                    const fid = Number(e.target.value)
                    const f = forms?.find((fm: any) => fm.id === fid)
                    handleUpdateStepField('form_id', fid)
                    handleUpdateStepField('form_name', f?.name || '')
                  }}>
                  <option value="">{t('workflowDesigner.selectFormDash')}</option>
                  {(forms || []).map((f: any) => (
                    <option key={f.id} value={f.id}>{f.name}{f.is_published ? '' : t('workflowDesigner.draftSuffix')}</option>
                  ))}
                </select>
                {renderFormActions(editingDef.form_id)}
              </div>
            </>
          )
        case 'human_task':
        case 'approval':
          return (
            <>
              <AiAssistPanel
                testId="task-ai-assist"
                label={t('workflowDesigner.taskAiAssistLabel')}
                placeholder={t('workflowDesigner.taskAiAssistPlaceholder')}
                buttonLabel={t('workflowDesigner.aiSuggest')}
                loadingLabel={t('workflowDesigner.generating')}
                errorFallback={t('workflowDesigner.aiAssistFailed')}
                onAssist={async (description) => {
                  const res = await aiApi.assistTask({ action: 'suggest', description })
                  const config = unwrapAiAssistResponse(res.data) || {}
                  const updates: Record<string, any> = {}
                  const userId = findMatchingOptionId(
                    config.assigned_to_user_id ?? config.assigned_user_id ?? config.user_id,
                    users,
                    ['username', 'full_name', 'email']
                  )
                  if (userId != null) updates.assigned_to_user_id = userId
                  const groupId = findMatchingOptionId(
                    config.assigned_group_id ?? config.assigned_group ?? config.group_id,
                    groups,
                    ['name']
                  )
                  if (groupId != null) updates.assigned_group_id = groupId
                  if (!Object.keys(updates).length) throw new Error(t('workflowDesigner.aiNoApplicableFields'))
                  setEditingDef((prev: any) => ({ ...prev, ...updates }))
                  return t('workflowDesigner.aiAppliedReview')
                }}
              />
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.assignUser')}</label>
                <select className="form-select" value={editingDef.assigned_to_user_id || ''}
                  onChange={(e) => handleUpdateStepField('assigned_to_user_id', e.target.value ? Number(e.target.value) : null)}>
                  <option value="">{t('workflowDesigner.unassignedOption')}</option>
                  {(users || []).map((u: UserOption) => (
                    <option key={u.id} value={u.id}>{u.full_name || u.username} ({u.email})</option>
                  ))}
                </select>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.assignGroup')}</label>
                <select className="form-select" value={editingDef.assigned_group_id || ''}
                  onChange={(e) => handleUpdateStepField('assigned_group_id', e.target.value ? Number(e.target.value) : null)}>
                  <option value="">{t('workflowDesigner.noGroupOption')}</option>
                  {(groups || []).map((g: GroupOption) => (
                    <option key={g.id} value={g.id}>{g.name}</option>
                  ))}
                </select>
                <small style={{ color: '#666' }}>{t('workflowDesigner.groupHint')}</small>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.assignmentRulesJson')}</label>
                <textarea className="form-textarea" rows={3}
                  value={typeof editingDef.assignment_rules === 'object' ? JSON.stringify(editingDef.assignment_rules, null, 2) : editingDef.assignment_rules || ''}
                  onChange={(e) => {
                    try { handleUpdateStepField('assignment_rules', JSON.parse(e.target.value)) }
                    catch { handleUpdateStepField('assignment_rules', e.target.value) }
                  }}
                  placeholder={`[{"when": "data['estimated_budget'] >= 100000", "assigned_group_id": 5}]`} />
                <small style={{ color: '#666' }}>{t('workflowDesigner.assignmentRulesHint')}</small>
              </div>
              {st === 'approval' && (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.approvalPolicyJson')}</label>
                  <textarea className="form-textarea" rows={3}
                    value={typeof editingDef.approval_policy === 'object' ? JSON.stringify(editingDef.approval_policy, null, 2) : editingDef.approval_policy || ''}
                    onChange={(e) => {
                      try { handleUpdateStepField('approval_policy', JSON.parse(e.target.value)) }
                      catch { handleUpdateStepField('approval_policy', e.target.value) }
                    }}
                    placeholder={`{"mode": "quorum", "required_approvals": 2, "approver_group_ids": [3, 4]}`} />
                  <small style={{ color: '#666' }}>{t('workflowDesigner.approvalPolicyHint')}</small>
                </div>
              )}
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.formOptionalLabel')}</label>
                <select className="form-select" value={editingDef.form_id || ''}
                  onChange={(e) => {
                    const fid = Number(e.target.value)
                    const f = forms?.find((fm: any) => fm.id === fid)
                    handleUpdateStepField('form_id', fid || null)
                    handleUpdateStepField('form_name', f?.name || '')
                  }}>
                  <option value="">{t('workflowDesigner.noFormOption')}</option>
                  {(forms || []).map((f: any) => (
                    <option key={f.id} value={f.id}>{f.name}{f.is_published ? '' : t('workflowDesigner.draftSuffix')}</option>
                  ))}
                </select>
                {renderFormActions(editingDef.form_id)}
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.taskDescription')}</label>
                <textarea className="form-textarea" rows={3} value={editingDef.description || ''}
                  onChange={(e) => handleUpdateStepField('description', e.target.value)}
                  placeholder={t('workflowDesigner.taskDescriptionPlaceholder')} />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.taskDataJson')}</label>
                <textarea className="form-textarea" rows={3}
                  value={typeof editingDef.task_data === 'object' ? JSON.stringify(editingDef.task_data, null, 2) : editingDef.task_data || ''}
                  onChange={(e) => {
                    try { handleUpdateStepField('task_data', JSON.parse(e.target.value)) }
                    catch { handleUpdateStepField('task_data', e.target.value) }
                  }}
                  placeholder='{"context": "some data"}' />
              </div>
            </>
          )
        case 'webhook':
          return (
            <>
              <AiAssistPanel
                testId="webhook-ai-assist"
                label={t('workflowDesigner.webhookAiAssistLabel')}
                placeholder={t('workflowDesigner.webhookAiAssistPlaceholder')}
                buttonLabel={t('workflowDesigner.aiSuggest')}
                loadingLabel={t('workflowDesigner.generating')}
                errorFallback={t('workflowDesigner.aiAssistFailed')}
                onAssist={async (description) => {
                  const res = await aiApi.assistWebhook({ action: 'generate', description })
                  const config = unwrapAiAssistResponse(res.data) || {}
                  const updates: Record<string, any> = {}
                  if (config.url) updates.url = String(config.url)
                  const method = String(config.method || '').toUpperCase()
                  if (['POST', 'GET', 'PUT', 'PATCH'].includes(method)) updates.method = method
                  if (config.timeout != null && Number.isFinite(Number(config.timeout))) updates.timeout = Number(config.timeout)
                  if (config.retry_count != null && Number.isFinite(Number(config.retry_count))) updates.retry_count = Number(config.retry_count)
                  if (config.headers && typeof config.headers === 'object') updates.headers = config.headers
                  if (config.body != null) updates.body = config.body
                  if (config.secret) updates.secret = String(config.secret)
                  if (!Object.keys(updates).length) throw new Error(t('workflowDesigner.aiNoApplicableFields'))
                  setEditingDef((prev: any) => ({ ...prev, ...updates }))
                  return t('workflowDesigner.aiAppliedReview')
                }}
              />
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.webhookUrl')}</label>
                <input className="form-input" type="text" value={editingDef.url || ''}
                  onChange={(e) => handleUpdateStepField('url', e.target.value)}
                  placeholder="https://example.com/webhook" />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.httpMethod')}</label>
                <select className="form-select" value={editingDef.method || 'POST'}
                  onChange={(e) => handleUpdateStepField('method', e.target.value)}>
                  <option value="POST">POST</option>
                  <option value="GET">GET</option>
                  <option value="PUT">PUT</option>
                  <option value="PATCH">PATCH</option>
                </select>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.timeoutSeconds')}</label>
                <input className="form-input" type="number" value={editingDef.timeout || 30}
                  onChange={(e) => handleUpdateStepField('timeout', Number(e.target.value))}
                  min={1} max={300} />
              </div>
            </>
          )
        case 'custom_code':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.pythonCode')}</label>
                <textarea className="form-textarea" rows={10}
                  value={editingDef.code || ''}
                  onChange={(e) => handleUpdateStepField('code', e.target.value)}
                  placeholder="# Access input_data, write to output dict&#10;output['result'] = input_data.get('value', 0) * 2"
                  style={{ fontFamily: 'monospace', fontSize: '0.85rem' }} />
                <small style={{ color: '#666' }}>{t('workflowDesigner.codeSandboxHint')}</small>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.timeoutSeconds')}</label>
                <input className="form-input" type="number" value={editingDef.timeout || 30}
                  onChange={(e) => handleUpdateStepField('timeout', Number(e.target.value))}
                  min={1} max={300} />
              </div>
            </>
          )
        case 'calculation':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.calculationExpression')}</label>
                <input className="form-input" type="text" value={editingDef.expression || ''}
                  onChange={(e) => handleUpdateStepField('expression', e.target.value)}
                  placeholder="e.g., data['amount'] * 1.1" />
                <small style={{ color: '#666' }}>{t('workflowDesigner.calculationHint')}</small>
              </div>
            </>
          )
        case 'loop':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.collectionSource')}</label>
                <select className="form-select" value={editingDef.collection_source || 'explicit'}
                  onChange={(e) => handleUpdateStepField('collection_source', e.target.value)}>
                  <option value="explicit">{t('workflowDesigner.explicitList')}</option>
                  <option value="input">{t('workflowDesigner.fromInputData')}</option>
                  <option value="query">{t('workflowDesigner.databaseQueryOption')}</option>
                </select>
                <small style={{ color: '#666' }}>{t('workflowDesigner.collectionSourceHint')}</small>
              </div>

              {(editingDef.collection_source || 'explicit') === 'explicit' ? (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.collectionJson')}</label>
                  <textarea className="form-textarea" rows={3}
                    value={JSON.stringify(editingDef.collection ?? '', null, 2)}
                    onChange={(e) => {
                      try { handleUpdateStepField('collection', JSON.parse(e.target.value)) } catch { /* keep invalid input */ }
                    }}
                    placeholder='["alice", "bob", "carol"]' />
                  <small style={{ color: '#666' }}>{t('workflowDesigner.collectionJsonHint')}</small>
                </div>
              ) : (editingDef.collection_source || 'explicit') === 'input' ? (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.inputListRef')}</label>
                  <input className="form-input" type="text" value={editingDef.collection || ''}
                    onChange={(e) => handleUpdateStepField('collection', e.target.value)}
                    placeholder="list_key or $input.my_list" />
                  <small style={{ color: '#666' }}>{t('workflowDesigner.inputListRefHint')}</small>
                </div>
              ) : (
                <>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.table')}</label>
                    <input className="form-input" type="text" value={editingDef.query_table || ''}
                      onChange={(e) => handleUpdateStepField('query_table', e.target.value)}
                      placeholder="incidents" />
                  </div>
                  <div className="form-group">
                    <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', cursor: 'pointer' }}>
                      <input type="checkbox" checked={!!editingDef.query_visual}
                        onChange={(e) => handleUpdateStepField('query_visual', e.target.checked)}
                        style={{ width: '18px', height: '18px' }} />
                      <span className="form-label" style={{ margin: 0 }}>{t('workflowDesigner.useVisualBuilder')}</span>
                    </label>
                  </div>
                  {editingDef.query_visual ? (
                    <QueryBuilder tables={dbTables || []} value={editingDef.query_query || null}
                      onChange={(q: any) => { handleUpdateStepField('query_query', q); handleUpdateStepField('query_limit', q.limit) }} />
                  ) : (
                    <div className="form-group">
                      <label className="form-label">{t('workflowDesigner.filterConditionsJson')}</label>
                      <textarea className="form-textarea" rows={3}
                        value={JSON.stringify(editingDef.query_conditions ?? '', null, 2)}
                        onChange={(e) => { try { handleUpdateStepField('query_conditions', JSON.parse(e.target.value)) } catch {} }}
                        placeholder='{"status": "active"}' />
                    </div>
                  )}
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.rowLimit')}</label>
                    <input className="form-input" type="number" value={editingDef.query_limit || 100}
                      onChange={(e) => handleUpdateStepField('query_limit', Number(e.target.value))}
                      min={1} max={10000} />
                  </div>
                </>
              )}

              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.innerStepType')}</label>
                <select className="form-select" value={editingDef.inner_step?.step_type || 'custom_code'}
                  onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), step_type: e.target.value, definition: { ...(prev.inner_step?.definition || {}) } } }))}>
                  <option value="custom_code">{t('workflowDesigner.nodeCustomCode')}</option>
                  <option value="calculation">{t('workflowDesigner.nodeCalculation')}</option>
                  <option value="api_call">{t('workflowDesigner.nodeApiCall')}</option>
                  <option value="email">{t('workflowDesigner.nodeEmail')}</option>
                  <option value="database_query">{t('workflowDesigner.databaseQueryOption')}</option>
                  <option value="webhook">{t('workflowDesigner.nodeWebhook')}</option>
                  <option value="delay">{t('workflowDesigner.nodeDelay')}</option>
                </select>
                <small style={{ color: '#666' }}>{t('workflowDesigner.innerStepHint')}</small>
              </div>

              {editingDef.inner_step?.step_type === 'custom_code' && (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.pythonCode')}</label>
                  <textarea className="form-textarea" rows={8}
                    value={editingDef.inner_step?.definition?.code || ''}
                    onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), code: e.target.value } } }))}
                    placeholder="output['result'] = input_data['item'] * 2"
                    style={{ fontFamily: 'monospace', fontSize: '0.85rem' }} />
                </div>
              )}
              {editingDef.inner_step?.step_type === 'calculation' && (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.expression')}</label>
                  <input className="form-input" type="text" value={editingDef.inner_step?.definition?.expression || ''}
                    onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), expression: e.target.value } } }))}
                    placeholder="e.g., data['item'] * 2" />
                </div>
              )}
              {editingDef.inner_step?.step_type === 'api_call' && (
                <>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.method')}</label>
                    <select className="form-select" value={editingDef.inner_step?.definition?.method || 'GET'}
                      onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), method: e.target.value } } }))}>
                      <option>GET</option><option>POST</option><option>PUT</option><option>PATCH</option><option>DELETE</option>
                    </select>
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.url')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.url || ''}
                      onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), url: e.target.value } } }))}
                      placeholder="https://api.example.com/endpoint" />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.credentialName')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.credential_name || ''}
                      onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), credential_name: e.target.value } } }))}
                      placeholder="billing-api" />
                    <small style={{ color: '#666' }}>{t('workflowDesigner.credentialNameHint')}</small>
                  </div>
                </>
              )}
              {editingDef.inner_step?.step_type === 'email' && (
                <>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.to')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.to || ''}
                      onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), to: e.target.value } } }))}
                      placeholder="recipient@example.com" />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.cc')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.cc || ''}
                      onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), cc: e.target.value } } }))}
                      placeholder={t('workflowDesigner.ccPlaceholder')} />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.bcc')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.bcc || ''}
                      onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), bcc: e.target.value } } }))}
                      placeholder={t('workflowDesigner.bccPlaceholder')} />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.subject')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.subject || ''}
                      onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), subject: e.target.value } } }))} />
                  </div>
                </>
              )}
              {editingDef.inner_step?.step_type === 'database_query' && (
                <>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.table')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.table || ''}
                      onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), table: e.target.value } } }))}
                      placeholder="incidents" />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.queryType')}</label>
                    <select className="form-select" value={editingDef.inner_step?.definition?.type || 'select'}
                      onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), type: e.target.value } } }))}>
                      <option>select</option><option>insert</option><option>update</option><option>delete</option><option>upsert</option>
                    </select>
                  </div>
                </>
              )}
              {editingDef.inner_step?.step_type === 'webhook' && (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.webhookUrl')}</label>
                  <input className="form-input" type="text" value={editingDef.inner_step?.definition?.url || ''}
                    onChange={(e) => setEditingDef((prev: any) => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), url: e.target.value } } }))}
                    placeholder="https://example.com/hook" />
                </div>
              )}

              <div className="form-row" style={{ display: 'flex', gap: '0.75rem' }}>
                <div className="form-group" style={{ flex: 1 }}>
                  <label className="form-label">{t('workflowDesigner.itemKey')}</label>
                  <input className="form-input" type="text" value={editingDef.item_key || 'item'}
                    onChange={(e) => handleUpdateStepField('item_key', e.target.value)} />
                </div>
                <div className="form-group" style={{ flex: 1 }}>
                  <label className="form-label">{t('workflowDesigner.indexKey')}</label>
                  <input className="form-input" type="text" value={editingDef.index_key || 'index'}
                    onChange={(e) => handleUpdateStepField('index_key', e.target.value)} />
                </div>
              </div>

              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.maxItems')}</label>
                <input className="form-input" type="number" value={editingDef.max_items ?? ''}
                  onChange={(e) => handleUpdateStepField('max_items', e.target.value === '' ? null : Number(e.target.value))}
                  min={0} placeholder={t('workflowDesigner.unbounded')} />
              </div>

              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.breakCondition')}</label>
                <input className="form-input" type="text" value={editingDef.break_condition || ''}
                  onChange={(e) => handleUpdateStepField('break_condition', e.target.value)}
                  placeholder="e.g., data['index'] >= 5" />
                <small style={{ color: '#666' }}>{t('workflowDesigner.breakConditionHint')}</small>
              </div>

              <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', cursor: 'pointer', marginBottom: '0.75rem' }}>
                <input type="checkbox" checked={!!editingDef.concurrent}
                  onChange={(e) => handleUpdateStepField('concurrent', e.target.checked)}
                  style={{ width: '18px', height: '18px' }} />
                <span className="form-label" style={{ margin: 0 }}>{t('workflowDesigner.runConcurrently')}</span>
              </label>

              {editingDef.concurrent ? (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.maxWorkers')}</label>
                  <input className="form-input" type="number" value={editingDef.max_workers || 5}
                    onChange={(e) => handleUpdateStepField('max_workers', Number(e.target.value))}
                    min={1} max={50} />
                </div>
              ) : null}

              <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', cursor: 'pointer' }}>
                <input type="checkbox" checked={editingDef.collect !== false}
                  onChange={(e) => handleUpdateStepField('collect', e.target.checked)}
                  style={{ width: '18px', height: '18px' }} />
                <span className="form-label" style={{ margin: 0 }}>{t('workflowDesigner.collectPerItem')}</span>
              </label>
            </>
          )
        case 'report':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.reportTitle')}</label>
                <input className="form-input" type="text" value={editingDef.title || ''}
                  onChange={(e) => handleUpdateStepField('title', e.target.value)}
                  placeholder={t('workflowDesigner.reportTitlePlaceholder')} />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.reportType')}</label>
                <select className="form-select" value={editingDef.report_type || 'table'}
                  onChange={(e) => handleUpdateStepField('report_type', e.target.value)}>
                  <option value="table">{t('workflowDesigner.reportTable')}</option>
                  <option value="graph">{t('workflowDesigner.reportGraph')}</option>
                  <option value="readonly_form">{t('workflowDesigner.reportReadonlyForm')}</option>
                  <option value="sql_query">{t('workflowDesigner.sqlQuery')}</option>
                </select>
              </div>
              {editingDef.report_type === 'sql_query' ? (
                <>
                  <div className="form-group">
                    <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', cursor: 'pointer' }}>
                      <input
                        type="checkbox"
                        checked={reportVisualMode}
                        onChange={(e) => setReportVisualMode(e.target.checked)}
                        style={{ width: '18px', height: '18px' }}
                      />
                      <span className="form-label" style={{ margin: 0 }}>{t('workflowDesigner.useVisualBuilder')}</span>
                    </label>
                  </div>

                  {reportVisualMode ? (
                    <div style={{ maxHeight: '400px', overflow: 'auto' }}>
                      <QueryBuilder
                        tables={dbTables || []}
                        value={reportVisualQuery}
                        onChange={(q: any) => {
                          setReportVisualQuery(q)
                          handleUpdateStepField('visual_query', q)
                          handleUpdateStepField('sql_limit', q.limit)
                        }}
                      />
                    </div>
                  ) : (
                    <>
                      <div className="form-group">
                        <label className="form-label">{t('workflowDesigner.sqlQueryLabel')}</label>
                        <textarea className="form-textarea" rows={6} value={editingDef.sql_query || ''}
                          onChange={(e) => handleUpdateStepField('sql_query', e.target.value)}
                          placeholder="SELECT name, email FROM users WHERE status = 'active' ORDER BY name"
                          style={{ fontFamily: 'monospace', fontSize: '0.85rem' }} />
                        <small style={{ color: '#7f8c8d' }}>
                          {t('workflowDesigner.sqlQueryHint')}
                        </small>
                      </div>
                      <div className="form-group">
                        <label className="form-label">{t('workflowDesigner.rowLimit')}</label>
                        <input className="form-input" type="number" min={1} max={10000}
                          value={editingDef.sql_limit || 100}
                          onChange={(e) => handleUpdateStepField('sql_limit', parseInt(e.target.value) || 100)}
                          style={{ maxWidth: '200px' }} />
                      </div>
                    </>
                  )}
                </>
              ) : (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.dataSourceLabel')}</label>
                  <select className="form-select" value={editingDef.data_source_step_id || ''}
                    onChange={(e) => handleUpdateStepField('data_source_step_id', e.target.value ? Number(e.target.value) : null)}>
                    <option value="">{t('workflowDesigner.selectStep')}</option>
                    {draftSteps
                      ?.filter((s: any) => s.id !== selectedStep?.id)
                      .map((s: any) => (
                        <option key={s.id} value={s.id}>
                          [{s.id}] {s.title || s.step_type}
                        </option>
                      ))}
                  </select>
                </div>
              )}
            </>
          )
        case 'cmdb_lookup':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.ciTypeRequired')}</label>
                <select className="form-select" value={editingDef.ci_type_id || ''}
                  onChange={(e) => {
                    const val = e.target.value ? Number(e.target.value) : null
                    handleUpdateStepField('ci_type_id', val)
                    const selectedType = cmdbTypes?.find((ty: any) => ty.id === val)
                    handleUpdateStepField('ci_type_name', selectedType?.name || '')
                  }}>
                  <option value="">{t('workflowDesigner.selectCiType')}</option>
                  {cmdbTypes?.map((ty: any) => (
                    <option key={ty.id} value={ty.id}>{ty.icon ? ty.icon + ' ' : ''}{ty.name} ({ty.key})</option>
                  ))}
                </select>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.outputVarName')}</label>
                <input className="form-input" type="text" value={editingDef.output_var || 'cmdb_result'}
                  onChange={(e) => handleUpdateStepField('output_var', e.target.value)}
                  placeholder="cmdb_result" />
                <small style={{ color: '#7f8c8d' }}>{t('workflowDesigner.outputVarHint', { name: editingDef.output_var || 'cmdb_result' })}</small>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.matchMode')}</label>
                <select className="form-select" value={editingDef.match_mode || 'first'}
                  onChange={(e) => handleUpdateStepField('match_mode', e.target.value)}>
                  <option value="first">{t('workflowDesigner.firstMatch')}</option>
                  <option value="all">{t('workflowDesigner.allMatches')}</option>
                </select>
              </div>
              <div className="form-group">
                <label className="form-label" style={{ fontWeight: 'bold' }}>{t('workflowDesigner.lookupCriteria')}</label>
                <small style={{ color: '#7f8c8d' }}>{t('workflowDesigner.lookupCriteriaHint')}</small>
                {(editingDef.lookup_fields || []).map((lf: any, idx: number) => (
                  <div key={idx} style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.5rem', alignItems: 'center' }}>
                    <select className="form-select" value={lf.field_key || ''}
                      onChange={(e) => {
                        const fields = [...(editingDef.lookup_fields || [])]
                        fields[idx] = { ...fields[idx], field_key: e.target.value }
                        handleUpdateStepField('lookup_fields', fields)
                      }}
                      style={{ flex: 1 }}>
                      <option value="">{t('workflowDesigner.fieldDash')}</option>
                      {(cmdbTypes?.find((ty: any) => ty.id === editingDef.ci_type_id)?.field_schema || []).map((fs: any) => (
                        <option key={fs.key} value={fs.key}>{fs.label} ({fs.key})</option>
                      ))}
                      <option value="name">{t('workflowDesigner.ciNameOption')}</option>
                      <option value="status">{t('workflowDesigner.ciStatusOption')}</option>
                    </select>
                    <select className="form-select" value={lf.operator || '='}
                      onChange={(e) => {
                        const fields = [...(editingDef.lookup_fields || [])]
                        fields[idx] = { ...fields[idx], operator: e.target.value }
                        handleUpdateStepField('lookup_fields', fields)
                      }}
                      style={{ flex: '0 0 100px' }}>
                      <option value="=">=</option>
                      <option value="!=">!=</option>
                      <option value="contains">{t('workflowDesigner.contains')}</option>
                      <option value="starts_with">{t('workflowDesigner.startsWith')}</option>
                      <option value="ends_with">{t('workflowDesigner.endsWith')}</option>
                      <option value=">">&gt;</option>
                      <option value="<">&lt;</option>
                      <option value=">=">&gt;=</option>
                      <option value="<=">&lt;=</option>
                    </select>
                    <input className="form-input" type="text" value={lf.value || ''}
                      onChange={(e) => {
                        const fields = [...(editingDef.lookup_fields || [])]
                        fields[idx] = { ...fields[idx], value: e.target.value }
                        handleUpdateStepField('lookup_fields', fields)
                      }}
                      placeholder={t('workflowDesigner.valueOrInput')}
                      style={{ flex: 1 }} />
                    <button className="btn btn-sm" style={{ color: '#dc3545' }}
                      onClick={() => {
                        const fields = (editingDef.lookup_fields || []).filter((_: any, i: number) => i !== idx)
                        handleUpdateStepField('lookup_fields', fields)
                      }}>✕</button>
                  </div>
                ))}
                <button className="btn btn-sm btn-secondary" onClick={() => {
                  const fields = [...(editingDef.lookup_fields || []), { field_key: '', operator: '=', value: '' }]
                  handleUpdateStepField('lookup_fields', fields)
                }}>{t('workflowDesigner.addCriterion')}</button>
              </div>
            </>
          )
        case 'cmdb_update':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.ciId')}</label>
                <input className="form-input" type="text" value={editingDef.ci_id || ''}
                  onChange={(e) => handleUpdateStepField('ci_id', e.target.value)}
                  placeholder="123 or $input.cmdb_result.id" />
                <small style={{ color: '#7f8c8d' }}>{t('workflowDesigner.ciIdHint')}</small>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.ciTypeFallback')}</label>
                <select className="form-select" value={editingDef.ci_type_id || ''}
                  onChange={(e) => handleUpdateStepField('ci_type_id', e.target.value ? Number(e.target.value) : null)}>
                  <option value="">{t('workflowDesigner.notSetOption')}</option>
                  {cmdbTypes?.map((ty: any) => (
                    <option key={ty.id} value={ty.id}>{ty.icon ? ty.icon + ' ' : ''}{ty.name} ({ty.key})</option>
                  ))}
                </select>
                <small style={{ color: '#7f8c8d' }}>{t('workflowDesigner.ciTypeFallbackHint')}</small>
              </div>
              {editingDef.ci_type_id && (
                <div className="form-group">
                  <label className="form-label" style={{ fontWeight: 'bold' }}>{t('workflowDesigner.lookupCriteriaFallback')}</label>
                  {(editingDef.lookup_fields || []).map((lf: any, idx: number) => (
                    <div key={idx} style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.5rem', alignItems: 'center' }}>
                      <select className="form-select" value={lf.field_key || ''}
                        onChange={(e) => {
                          const fields = [...(editingDef.lookup_fields || [])]
                          fields[idx] = { ...fields[idx], field_key: e.target.value }
                          handleUpdateStepField('lookup_fields', fields)
                        }}
                        style={{ flex: 1 }}>
                        <option value="">{t('workflowDesigner.fieldDash')}</option>
                        {(cmdbTypes?.find((ty: any) => ty.id === editingDef.ci_type_id)?.field_schema || []).map((fs: any) => (
                          <option key={fs.key} value={fs.key}>{fs.label} ({fs.key})</option>
                        ))}
                        <option value="name">name</option>
                        <option value="status">status</option>
                      </select>
                      <input className="form-input" type="text" value={lf.value || ''}
                        onChange={(e) => {
                          const fields = [...(editingDef.lookup_fields || [])]
                          fields[idx] = { ...fields[idx], value: e.target.value }
                          handleUpdateStepField('lookup_fields', fields)
                        }}
                        placeholder="$input.field"
                        style={{ flex: 1 }} />
                      <button className="btn btn-sm" style={{ color: '#dc3545' }}
                        onClick={() => {
                          const fields = (editingDef.lookup_fields || []).filter((_: any, i: number) => i !== idx)
                          handleUpdateStepField('lookup_fields', fields)
                        }}>✕</button>
                    </div>
                  ))}
                  <button className="btn btn-sm btn-secondary" onClick={() => {
                    const fields = [...(editingDef.lookup_fields || []), { field_key: '', value: '' }]
                    handleUpdateStepField('lookup_fields', fields)
                  }}>{t('workflowDesigner.addCriterion')}</button>
                </div>
              )}
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.statusOverride')}</label>
                <select className="form-select" value={editingDef.status || ''}
                  onChange={(e) => handleUpdateStepField('status', e.target.value || null)}>
                  <option value="">{t('workflowDesigner.keepCurrent')}</option>
                  <option value="active">{t('workflowDesigner.activeOption')}</option>
                  <option value="maintenance">{t('workflowDesigner.maintenanceOption')}</option>
                  <option value="retired">{t('workflowDesigner.retiredOption')}</option>
                  <option value="decommissioned">{t('workflowDesigner.decommissionedOption')}</option>
                </select>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.nameOverride')}</label>
                <input className="form-input" type="text" value={editingDef.name || ''}
                  onChange={(e) => handleUpdateStepField('name', e.target.value || null)}
                  placeholder={t('workflowDesigner.nameOverridePlaceholder')} />
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.fieldUpdatesJson')}</label>
                <textarea className="form-textarea" rows={4}
                  value={typeof editingDef.updates === 'object' ? JSON.stringify(editingDef.updates, null, 2) : (editingDef.updates || '')}
                  onChange={(e) => {
                    try { handleUpdateStepField('updates', JSON.parse(e.target.value)) }
                    catch { handleUpdateStepField('updates', e.target.value) }
                  }}
                  placeholder='{"hostname": "$input.new_hostname", "environment": "prod"}' />
                <small style={{ color: '#7f8c8d' }}>{t('workflowDesigner.fieldUpdatesHint')}</small>
              </div>
            </>
          )
        case 'try_catch':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.tryStepsJson')}</label>
                <textarea className="form-textarea" rows={6}
                  value={JSON.stringify(editingDef.try_steps || [], null, 2)}
                  onChange={(e) => {
                    try { handleUpdateStepField('try_steps', JSON.parse(e.target.value)) }
                    catch { /* keep last valid JSON while typing */ }
                  }}
                  placeholder='[{"step_type": "api_call", "definition": {"method": "GET", "url": "..."}}]' />
                <small style={{ color: '#666' }}>
                  {t('workflowDesigner.tryStepsHint')}
                </small>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.catchStepsJson')}</label>
                <textarea className="form-textarea" rows={6}
                  value={JSON.stringify(editingDef.catch_steps || [], null, 2)}
                  onChange={(e) => {
                    try { handleUpdateStepField('catch_steps', JSON.parse(e.target.value)) }
                    catch { /* keep last valid JSON while typing */ }
                  }}
                  placeholder={`[{"step_type": "custom_code", "definition": {"code": "output['error'] = input_data.get('error')"}}]`} />
                <small style={{ color: '#666' }}>
                  {t('workflowDesigner.catchStepsHint')}
                </small>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.errorFilter')}</label>
                <input className="form-input" type="text" value={editingDef.error_filter || ''}
                  onChange={(e) => handleUpdateStepField('error_filter', e.target.value || null)}
                  placeholder="data['error_type'] == 'HTTPError'" />
                <small style={{ color: '#666' }}>{t('workflowDesigner.errorFilterHint')}</small>
              </div>
              <div className="form-group">
                <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                  <input type="checkbox" checked={editingDef.compensate_try_steps !== false}
                    onChange={(e) => handleUpdateStepField('compensate_try_steps', e.target.checked)} />
                  {t('workflowDesigner.compensateTry')}
                </label>
              </div>
            </>
          )
        case 'transform':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.transformOpsJson')}</label>
                <textarea className="form-textarea" rows={8}
                  value={typeof editingDef.operations === 'object' ? JSON.stringify(editingDef.operations, null, 2) : (editingDef.operations || '')}
                  onChange={(e) => {
                    try { handleUpdateStepField('operations', JSON.parse(e.target.value)) }
                    catch { handleUpdateStepField('operations', e.target.value) }
                  }}
                  placeholder='[{"op": "rename", "fields": {"old_name": "new_name"}}]' />
                <small style={{ color: '#7f8c8d' }}>{t('workflowDesigner.transformOpsHint')}</small>
              </div>
              <div className="form-group">
                <label className="form-label" style={{ fontWeight: 'bold' }}>{t('workflowDesigner.addOperation')}</label>
                <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                  <button className="btn btn-sm btn-secondary" onClick={() => {
                    const ops = [...(editingDef.operations || [])]
                    ops.push({ op: 'rename', fields: {} })
                    handleUpdateStepField('operations', ops)
                  }}>{t('workflowDesigner.opRename')}</button>
                  <button className="btn btn-sm btn-secondary" onClick={() => {
                    const ops = [...(editingDef.operations || [])]
                    ops.push({ op: 'remove', fields: [] })
                    handleUpdateStepField('operations', ops)
                  }}>{t('workflowDesigner.opRemove')}</button>
                  <button className="btn btn-sm btn-secondary" onClick={() => {
                    const ops = [...(editingDef.operations || [])]
                    ops.push({ op: 'set', fields: {} })
                    handleUpdateStepField('operations', ops)
                  }}>{t('workflowDesigner.opSet')}</button>
                  <button className="btn btn-sm btn-secondary" onClick={() => {
                    const ops = [...(editingDef.operations || [])]
                    ops.push({ op: 'project', fields: [] })
                    handleUpdateStepField('operations', ops)
                  }}>{t('workflowDesigner.opProject')}</button>
                  <button className="btn btn-sm btn-secondary" onClick={() => {
                    const ops = [...(editingDef.operations || [])]
                    ops.push({ op: 'merge', fields: {} })
                    handleUpdateStepField('operations', ops)
                  }}>{t('workflowDesigner.opMerge')}</button>
                  <button className="btn btn-sm btn-secondary" onClick={() => {
                    const ops = [...(editingDef.operations || [])]
                    ops.push({ op: 'map', items_field: '', operations: [] })
                    handleUpdateStepField('operations', ops)
                  }}>{t('workflowDesigner.opMap')}</button>
                  <button className="btn btn-sm btn-secondary" onClick={() => {
                    const ops = [...(editingDef.operations || [])]
                    ops.push({ op: 'join', left_field: '', right: [], on: '' })
                    handleUpdateStepField('operations', ops)
                  }}>{t('workflowDesigner.opJoin')}</button>
                </div>
                <small style={{ color: '#7f8c8d' }}>{t('workflowDesigner.opsHint')}</small>
              </div>
            </>
          )
        case 'join':
          return (
            <>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.branchSourcesJson')}</label>
                <textarea className="form-textarea" rows={6}
                  value={JSON.stringify(editingDef.sources || [], null, 2)}
                  onChange={(e) => {
                    try { handleUpdateStepField('sources', JSON.parse(e.target.value)) }
                    catch { /* keep last valid JSON while typing */ }
                  }}
                  placeholder={'[{"step_id": 12, "as": "validation"}, {"key": "manual", "as": "manual"}]'} />
                <small style={{ color: '#666' }}>{t('workflowDesigner.branchSourcesHint')}</small>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.addSource')}</label>
                <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
                  <select id="join-source-step" className="form-select" style={{ flex: 1, minWidth: '160px' }} defaultValue="">
                    <option value="">{t('workflowDesigner.selectUpstreamStep')}</option>
                    {draftSteps
                      ?.filter((s: any) => s.id !== selectedStep.id)
                      .map((s: any) => (
                        <option key={s.id} value={s.id}>
                          [{s.id}] {s.title || s.step_type}
                        </option>
                      ))}
                  </select>
                  <button className="btn btn-sm btn-secondary" onClick={() => {
                    const el = document.getElementById('join-source-step') as HTMLSelectElement | null
                    if (!el?.value) return
                    const id = Number(el.value)
                    handleUpdateStepField('sources', [...(editingDef.sources || []), { step_id: id, as: `step_${id}` }])
                    el.value = ''
                  }}>{t('workflowDesigner.addStepOutput')}</button>
                  <button className="btn btn-sm btn-secondary" onClick={() => {
                    handleUpdateStepField('sources', [...(editingDef.sources || []), { key: '', as: '' }])
                  }}>{t('workflowDesigner.addInputKey')}</button>
                </div>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.outputKey')}</label>
                <input className="form-input" type="text" value={editingDef.output_key || 'joined'}
                  onChange={(e) => handleUpdateStepField('output_key', e.target.value || 'joined')}
                  placeholder="joined" />
                <small style={{ color: '#666' }}>{t('workflowDesigner.outputKeyHint')}</small>
              </div>
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.missingSources')}</label>
                <select className="form-select" value={editingDef.missing || 'error'}
                  onChange={(e) => handleUpdateStepField('missing', e.target.value)}>
                  <option value="error">{t('workflowDesigner.failJoin')}</option>
                  <option value="skip">{t('workflowDesigner.skipMissing')}</option>
                </select>
              </div>
              <div className="form-group">
                <label style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                  <input type="checkbox" checked={editingDef.include_input !== false}
                    onChange={(e) => handleUpdateStepField('include_input', e.target.checked)} />
                  {t('workflowDesigner.includeInput')}
                </label>
                <small style={{ color: '#666' }}>{t('workflowDesigner.includeInputHint')}</small>
              </div>
            </>
          )
        case 'sub_workflow':
          return (
             <>
               <div className="form-group">
                 <label className="form-label">{t('workflowDesigner.targetWorkflow')}</label>
                 <select className="form-select"
                   value={editingDef.workflow_id ?? ''}
                   onChange={(e) => handleUpdateStepField('workflow_id', e.target.value === '' ? null : Number(e.target.value))}>
                   <option value="">{t('workflowDesigner.selectWorkflowOption')}</option>
                   {workflows.map((w: any) => (
                     <option key={w.id} value={w.id}>
                       {w.name || t('workflowDesigner.workflowHash', { id: w.id })}{w.is_active === false ? t('workflowDesigner.inactiveSuffix') : ''}
                     </option>
                   ))}
                 </select>
                 <small style={{ color: '#666' }}>{t('workflowDesigner.workflowsAvailable', { count: workflows.length })}</small>
               </div>
               <div className="form-group">
                 <label className="form-label">{t('workflowDesigner.executionMode')}</label>
                 <select className="form-select"
                   value={editingDef.execution_mode ?? 'sync'}
                   onChange={(e) => handleUpdateStepField('execution_mode', e.target.value)}>
                   <option value="sync">{t('workflowDesigner.syncModeOption')}</option>
                   <option value="async">{t('workflowDesigner.asyncModeOption')}</option>
                 </select>
                 <small style={{ color: '#666' }}>{t('workflowDesigner.executionModeHint')}</small>
               </div>
               <div className="form-group">
                 <label className="form-label">{t('workflowDesigner.inputDataJson')}</label>
                 <textarea className="form-textarea" rows={4}
                   value={typeof editingDef.input_data === 'object' ? JSON.stringify(editingDef.input_data, null, 2) : (editingDef.input_data || '')}
                   onChange={(e) => { try { handleUpdateStepField('input_data', JSON.parse(e.target.value)) } catch { handleUpdateStepField('input_data', e.target.value) } }}
                   placeholder='{"user_id": "$input.user_id"}' />
                 <small style={{ color: '#666' }}>{t('workflowDesigner.inputDataHint')}</small>
               </div>
               {(editingDef.execution_mode ?? 'sync') === 'sync' && (
                 <div className="form-group">
                   <label className="form-label">{t('workflowDesigner.timeoutSeconds')}</label>
                   <input className="form-input" type="number" value={editingDef.timeout_seconds ?? 300}
                     onChange={(e) => handleUpdateStepField('timeout_seconds', Number(e.target.value))}
                     min={5} max={3600} />
                   <small style={{ color: '#666' }}>{t('workflowDesigner.subWorkflowTimeoutHint')}</small>
                 </div>
               )}
             </>
           )
         case 'readonly_form':
           return (
             <>
               <div className="form-group">
                 <label className="form-label">{t('workflowDesigner.selectFormLabel')}</label>
                 <select className="form-select" value={editingDef.form_id || ''}
                   onChange={(e) => {
                     const fid = Number(e.target.value)
                     const f = forms?.find((fm: any) => fm.id === fid)
                     handleUpdateStepField('form_id', fid)
                     handleUpdateStepField('form_name', f?.name || '')
                   }}>
                   <option value="">{t('workflowDesigner.selectFormDash')}</option>
                   {(forms || []).map((f: any) => (
                     <option key={f.id} value={f.id}>{f.name}{f.is_published ? '' : t('workflowDesigner.draftSuffix')}</option>
                   ))}
                 </select>
                 {renderFormActions(editingDef.form_id)}
               </div>
               <div className="form-group">
                 <label className="form-label">{t('workflowDesigner.title')}</label>
                 <input className="form-input" type="text" value={editingDef.title || ''}
                   onChange={(e) => handleUpdateStepField('title', e.target.value)}
                   placeholder={t('workflowDesigner.readonlyFormTitlePlaceholder')} />
               </div>
             </>
           )
        default:
          return (
            <div className="form-group">
              <label className="form-label">{t('workflowDesigner.definitionJson')}</label>
              <textarea className="form-textarea" rows={8}
                value={JSON.stringify(editingDef, null, 2)}
                onChange={(e) => {
                  try { setEditingDef(JSON.parse(e.target.value)) }
                  catch { }
                }} />
            </div>
          )
      }
    }

    return (
      <div style={{
        position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
        background: 'rgba(0,0,0,0.4)', display: 'flex',
        alignItems: 'center', justifyContent: 'center', zIndex: 1000
      }} onClick={() => setSelectedStep(null)}>
        <div ref={stepEditDialogRef} className="card" style={{
          maxWidth: '600px', width: '90%', maxHeight: '80vh', overflow: 'auto',
          border: '2px solid #3498db', padding: '1.5rem'
        }} onClick={(e) => e.stopPropagation()}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
            <h3 className="card-title" style={{ margin: 0 }}>{t('workflowDesigner.editStep', { type: selectedStep.step_type })}</h3>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <button
                className={`btn btn-sm ${nodeAiPanelOpen ? 'btn-warning' : 'btn-secondary'}`}
                onClick={() => setNodeAiPanelOpen(!nodeAiPanelOpen)}
              >
                {t('workflowDesigner.aiAssist')}
              </button>
              <button
                className="btn btn-sm btn-info"
                onClick={() => {
                  setSaveNodeForm({
                    name: selectedStep.title || `${selectedStep.step_type} node`,
                    description: selectedStep.description || '',
                    category: 'General',
                    tags: '',
                    title: selectedStep.title || '',
                  })
                  setSaveNodeError('')
                  setSaveNodeSuccess(false)
                  setShowSaveNodeModal('my-nodes')
                }}
                title={t('workflowDesigner.saveToMyNodesTitle')}
              >
                {t('workflowDesigner.saveToMyNodes')}
              </button>
              <button
                className="btn btn-sm btn-success"
                onClick={() => {
                  setSaveNodeForm({
                    name: selectedStep.title || `${selectedStep.step_type} node`,
                    description: selectedStep.description || '',
                    category: 'General',
                    tags: '',
                    title: selectedStep.title || '',
                  })
                  setSaveNodeError('')
                  setSaveNodeSuccess(false)
                  setShowSaveNodeModal('marketplace')
                }}
                title={t('workflowDesigner.publishToMarketplaceTitle')}
              >
                {t('workflowDesigner.marketplaceButton')}
              </button>
              <button className="btn btn-sm btn-danger" onClick={handleDeleteStep}>
                {t('workflowDesigner.deleteStep')}
              </button>
            </div>
          </div>
          {renderNodeAiPanel()}
          {connectionSection()}
          
          {/* Step Title and Description */}
          <div className="form-group">
            <label className="form-label">{t('workflowDesigner.stepTitleOptional')}</label>
            <input 
              className="form-input" 
              type="text" 
              value={editingTitle}
              onChange={(e) => setEditingTitle(e.target.value)}
              placeholder={t('workflowDesigner.stepTitlePlaceholder')}
            />
          </div>
          
          <div className="form-group">
            <label className="form-label">{t('workflowDesigner.descriptionOptional')}</label>
            <textarea 
              className="form-textarea" 
              rows={2}
              value={editingDescription}
              onChange={(e) => setEditingDescription(e.target.value)}
              placeholder={t('workflowDesigner.descriptionPlaceholder')}
            />
          </div>
          
          {editorFields()}
          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
            <button className="btn btn-success" onClick={handleSaveStep}>
              {t('workflowDesigner.saveChanges')}
            </button>
            <button className="btn btn-secondary" onClick={() => setSelectedStep(null)}>
              {t('workflowDesigner.cancel')}
            </button>
          </div>
          <small style={{ display: 'block', marginTop: '0.5rem', color: '#7f8c8d' }}>
            {t('workflowDesigner.stagedHint')}
          </small>
        </div>
      </div>
    )
  
}
