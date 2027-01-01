import React, { useState, useMemo } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, Link } from 'react-router-dom'
import { taskApi, dateTargetsApi } from '../services/api'
import { listItems } from '../utils/listItems'
import { useAuth } from '../components/Auth'
import { hasRole } from '../utils/roles'
import { FormRenderer } from '../components/FormRenderer'
import { DateTargetBadge, DateTargetInfo, pickRunTarget } from '../components/DateTargetBadge'
import { useTranslation } from '../i18n'

interface Task {
  id: number
  workflow_run_id: number | null
  step_id: number | null
  title: string
  description: string
  status: string
  assigned_to_user_id: number | null
  assigned_group_id: number | null
  form_id: number | null
  task_data: any
  result_data: any
  pause_state?: string
  assigned_user?: { id: number; username: string; full_name: string } | null
  assigned_group?: { id: number; name: string } | null
  delegated_to_user_id?: number | null
  escalation_level?: number
  escalated_at?: string | null
  created_at: string
  updated_at: string
  completed_at: string | null
  closed_at: string | null
}

export const TaskDetail: React.FC = () => {
  const { id } = useParams<{ id: string }>()
  const { user } = useAuth()
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const taskId = parseInt(id!)
  
  const [resultData, setResultData] = useState<any>({})
  const [rejectReason, setRejectReason] = useState('')
  const [showRawData, setShowRawData] = useState(false)
  const [delegateUserId, setDelegateUserId] = useState('')
  const [delegateNote, setDelegateNote] = useState('')
  const [commentBody, setCommentBody] = useState('')
  const [attachmentMsg, setAttachmentMsg] = useState('')

  const { data: task, isLoading } = useQuery({
    queryKey: ['task', taskId],
    queryFn: async () => {
      const response = await taskApi.getTask(taskId)
      return response.data as Task
    },
    enabled: !!id
  })

  const { data: assignableUsers } = useQuery({
    queryKey: ['task-assignable-users'],
    queryFn: async () => listItems<{ id: number; username: string; full_name: string; role: string }>((await taskApi.assignableUsers()).data),
  })

  const { data: comments } = useQuery({
    queryKey: ['task-comments', taskId],
    queryFn: async () => listItems<{ id: number; body: string; created_at: string; author?: { id: number; username: string; full_name: string } | null }>((await taskApi.listComments(taskId)).data),
    enabled: !!id
  })

  const { data: attachments } = useQuery({
    queryKey: ['task-attachments', taskId],
    queryFn: async () => listItems<{ id: number; filename: string; size_bytes: number; content_type?: string; created_at: string }>((await taskApi.listAttachments(taskId)).data),
    enabled: !!id
  })

  const delegateMutation = useMutation({
    mutationFn: () => taskApi.delegateTask(taskId, Number(delegateUserId), delegateNote || undefined),
    onSuccess: () => {
      setDelegateUserId('')
      setDelegateNote('')
      queryClient.invalidateQueries({ queryKey: ['task', taskId] })
      queryClient.invalidateQueries({ queryKey: ['task-comments', taskId] })
      queryClient.invalidateQueries({ queryKey: ['task', taskId, 'delegation'] })
      setDelegateNote('')
    },
  })

  const commentMutation = useMutation({
    mutationFn: () => taskApi.addComment(taskId, commentBody),
    onSuccess: () => {
      setCommentBody('')
      queryClient.invalidateQueries({ queryKey: ['task-comments', taskId] })
    },
  })

  const uploadMutation = useMutation({
    mutationFn: (file: File) => taskApi.uploadAttachment(taskId, file),
    onSuccess: () => {
      setAttachmentMsg('')
      queryClient.invalidateQueries({ queryKey: ['task-attachments', taskId] })
    },
    onError: (err: any) => setAttachmentMsg(err?.response?.data?.detail || t('tasks.uploadFailed')),
  })

  const [pauseState, setPauseState] = useState(task?.pause_state || 'in_process')

  const pauseMutation = useMutation({
    mutationFn: (state: string) => taskApi.pauseTask(taskId, state),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['task', taskId] })
    },
  })

  const resumeMutation = useMutation({
    mutationFn: () => taskApi.resumeTask(taskId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['task', taskId] })
    },
  })

  const { data: runDateTargets } = useQuery({
    queryKey: ['date-targets', 'run', task?.workflow_run_id],
    queryFn: async () => {
      const response = await dateTargetsApi.list({ run_id: task!.workflow_run_id! })
      return listItems<DateTargetInfo>(response.data)
    },
    enabled: !!task?.workflow_run_id
  })

  const runTarget = useMemo(() => pickRunTarget(runDateTargets), [runDateTargets])

  const takeMutation = useMutation({
    mutationFn: () => taskApi.takeTask(taskId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['task', taskId] })
  })

  const completeMutation = useMutation({
    mutationFn: (resultData: any) => taskApi.completeTask(taskId, resultData || {}),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['task', taskId] })
  })

  const rejectMutation = useMutation({
    mutationFn: () => taskApi.rejectTask(taskId, rejectReason),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['task', taskId] })
  })

  const closeMutation = useMutation({
    mutationFn: () => taskApi.closeTask(taskId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['task', taskId] })
  })

  const formInitialData = useMemo(
    () => ({ ...(task?.task_data || {}), ...(task?.result_data || {}) }),
    [task?.task_data, task?.result_data]
  )

  if (isLoading) {
    return <div className="loading">{t('tasks.loading')}</div>
  }

  if (!task) {
    return <div className="error">{t('tasks.notFound')}</div>
  }

  const userGroupIds = user?.groups?.map((g: { id: number }) => g.id) || []

  const canTake = task.status === 'open' && 
    (task.assigned_to_user_id === user?.id || 
     (task.assigned_group_id != null && userGroupIds.includes(task.assigned_group_id)) ||
     hasRole(user, 'admin'))
  
  const canComplete = task.status === 'owned' && 
    (task.assigned_to_user_id === user?.id || hasRole(user, 'admin'))

  const canEditForm = canComplete
  
  const canReject = (task.status === 'owned' || task.status === 'completed') && 
    (task.assigned_to_user_id === user?.id || hasRole(user, 'admin'))
  
  const canClose = task.status === 'completed' && 
    hasRole(user, 'admin', 'developer', 'staff')

  const canDelegate = (task.assigned_to_user_id === user?.id || hasRole(user, 'admin')) &&
    !['completed', 'closed'].includes(task.status)

  const handleDownload = async (attId: number, filename: string) => {
    try {
      const resp = await taskApi.downloadAttachment(taskId, attId)
      const url = window.URL.createObjectURL(resp.data)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      a.remove()
      window.URL.revokeObjectURL(url)
    } catch {
      setAttachmentMsg(t('tasks.downloadFailed'))
    }
  }

  return (
    <div>
      <div className="card-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '1rem' }}>
        <div>
          <h2 style={{ margin: 0 }}>{task.title}</h2>
          <span className={`badge ${task.status === 'open' ? 'badge-warning' : 
            task.status === 'review' ? 'badge-info' : 
            task.status === 'owned' ? 'badge-primary' : 
            task.status === 'completed' ? 'badge-success' : 'badge-secondary'}`}>
            {task.status}
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
          <label style={{ fontSize: '0.85rem', color: '#666' }}>{t('tasks.slaPause')}</label>
          {pauseState === 'in_process' ? (
            <select
              className="form-input"
              value={pauseState}
              onChange={(e) => setPauseState(e.target.value)}
              style={{ maxWidth: '250px' }}
            >
              <option value="pending_customer_feedback">{t('tasks.pausePendingCustomerFeedback')}</option>
              <option value="scheduled_with_customer">{t('tasks.pauseScheduledWithCustomer')}</option>
              <option value="pending_vendor">{t('tasks.pausePendingVendor')}</option>
              <option value="pending_internal_team">{t('tasks.pausePendingInternalTeam')}</option>
              <option value="in_process">{t('tasks.pauseInProcess')}</option>
              <option value="scheduled">{t('tasks.pauseScheduled')}</option>
            </select>
          ) : (
            <span className="badge badge-warning">{pauseState.replace(/_/g, ' ')}</span>
          )}
          {pauseState !== 'in_process' && (
            <button
              className="btn btn-sm btn-secondary"
              onClick={() => resumeMutation.mutate()}
              disabled={resumeMutation.isPending}
            >
              {resumeMutation.isPending ? t('tasks.resuming') : t('tasks.resume')}
            </button>
          )}
          {pauseState === 'in_process' && (
            <button
              className="btn btn-sm btn-primary"
              onClick={() => pauseMutation.mutate(pauseState)}
              disabled={pauseMutation.isPending || pauseState === 'in_process'}
            >
              {pauseMutation.isPending ? t('tasks.pausing') : t('tasks.setPause')}
            </button>
          )}
        </div>
      </div>

      <div className="card">
        <h3 className="card-title">{t('tasks.details')}</h3>
        <div className="grid grid-2">
          <div>
            <strong>{t('tasks.assignedTo')}</strong> {task.assigned_user?.full_name || task.assigned_user?.username || t('tasks.unassigned')}
          </div>
          <div>
            <strong>{t('tasks.group')}</strong> {task.assigned_group?.name || '-'}
          </div>
          <div>
            <strong>{t('tasks.workflowRun')}</strong> {task.workflow_run_id ? <Link to={`/runs/${task.workflow_run_id}`}>#{task.workflow_run_id}</Link> : '-'}
          </div>
          {runTarget && (
            <div>
              <strong>{t('tasks.dateTarget')}</strong> <DateTargetBadge target={runTarget} />
            </div>
          )}
          <div>
            <strong>{t('tasks.created')}</strong> {new Date(task.created_at).toLocaleString()}
          </div>
          {task.delegated_to_user_id && (
            <div>
              <strong>{t('tasks.delegatedTo')}</strong> {t('tasks.userRef', { id: task.delegated_to_user_id ?? '' })}
            </div>
          )}
          {(task.escalation_level || 0) > 0 && (
            <div>
              <strong>{t('tasks.escalated')}</strong>{' '}
              <span className="badge badge-danger">{t('tasks.level', { level: task.escalation_level ?? 0 })}</span>
              {task.escalated_at ? ` (${new Date(task.escalated_at).toLocaleString()})` : ''}
            </div>
          )}
          {task.completed_at && (
            <div>
              <strong>{t('tasks.completed')}</strong> {new Date(task.completed_at).toLocaleString()}
            </div>
          )}
        </div>
        
        {task.description && (
          <div style={{ marginTop: '1rem' }}>
            <strong>{t('tasks.description')}</strong>
            <p>{task.description}</p>
          </div>
        )}

        {(Object.keys(task.task_data).length > 0 || Object.keys(task.result_data).length > 0) && (
          <div style={{ marginTop: '1rem' }}>
            <button
              className="btn btn-sm btn-secondary"
              onClick={() => setShowRawData(!showRawData)}
              style={{ marginBottom: showRawData ? '0.5rem' : 0 }}
            >
              {showRawData ? t('tasks.hideRawData') : t('tasks.showRawData')}
            </button>
            {showRawData && (
              <>
                {Object.keys(task.task_data).length > 0 && (
                  <div style={{ marginTop: '0.5rem' }}>
                    <strong>{t('tasks.taskData')}</strong>
                    <pre style={{ background: 'var(--surface-alt)', padding: '1rem', borderRadius: '4px', overflow: 'auto' }}>
                      {JSON.stringify(task.task_data, null, 2)}
                    </pre>
                  </div>
                )}
                {Object.keys(task.result_data).length > 0 && (
                  <div style={{ marginTop: '0.5rem' }}>
                    <strong>{t('tasks.resultData')}</strong>
                    <pre style={{ background: 'var(--surface-alt)', padding: '1rem', borderRadius: '4px', overflow: 'auto' }}>
                      {JSON.stringify(task.result_data, null, 2)}
                    </pre>
                  </div>
                )}
              </>
            )}
          </div>
        )}
      </div>

      {task.form_id && (
        <div className="card">
          <h3 className="card-title">{t('tasks.form')}</h3>
          <p style={{ color: '#7f8c8d', marginBottom: '1rem' }}>
            {canEditForm
              ? t('tasks.formHintEditable')
              : task.status === 'open'
                ? t('tasks.formHintTake')
                : t('tasks.formHintReadOnly')}
          </p>
          <FormRenderer
            key={`${task.form_id}-${task.status}-${task.completed_at || task.updated_at || ''}`}
            formId={task.form_id}
            readOnly={!canEditForm}
            initialData={formInitialData}
            onSubmitData={canEditForm ? (data) => completeMutation.mutate(data) : undefined}
            submitLabel={t('tasks.completeTaskSave')}
          />
        </div>
      )}

      <div className="card">
          <h3 className="card-title">{t('tasks.collaboration')}</h3>

          {canDelegate && (
            <div style={{ marginBottom: '1rem' }}>
              <strong>{t('tasks.delegateTitle')}</strong>
              <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap', marginTop: '0.5rem' }}>
                <select
                  className="form-input"
                  value={delegateUserId}
                  onChange={(e) => setDelegateUserId(e.target.value)}
                  style={{ maxWidth: '240px' }}
                >
                  <option value="">{t('tasks.selectUser')}</option>
                  {(assignableUsers || [])
                    .filter(u => u.id !== user?.id)
                    .map(u => (
                      <option key={u.id} value={u.id}>
                        {u.full_name || u.username} ({u.role})
                      </option>
                    ))}
                </select>
                <input
                  type="text"
                  className="form-input"
                  placeholder={t('tasks.noteOptional')}
                  value={delegateNote}
                  onChange={(e) => setDelegateNote(e.target.value)}
                  style={{ maxWidth: '260px' }}
                />
                <button
                  className="btn btn-sm btn-primary"
                  disabled={!delegateUserId || delegateMutation.isPending}
                  onClick={() => delegateMutation.mutate()}
                >
                  {delegateMutation.isPending ? t('tasks.delegating') : t('tasks.delegate')}
                </button>
              </div>
              {delegateMutation.isError && (
                <div className="error" style={{ marginTop: '0.5rem' }}>
                  {(delegateMutation.error as any)?.response?.data?.detail || t('tasks.delegateFailed')}
                </div>
              )}
            </div>
          )}

          <div style={{ marginBottom: '1rem' }}>
            <strong>{t('tasks.comments')}</strong>
            {(comments || []).length === 0 ? (
              <p style={{ color: '#7f8c8d', fontSize: '0.85rem' }}>{t('tasks.noComments')}</p>
            ) : (
              <ul style={{ listStyle: 'none', padding: 0, marginTop: '0.5rem' }}>
                {(comments || []).map((c) => (
                  <li key={c.id} style={{ padding: '0.4rem 0', borderBottom: '1px solid #eee', fontSize: '0.9rem' }}>
                    <strong>{c.author?.full_name || c.author?.username || t('tasks.unknown')}</strong>
                    <span style={{ color: '#7f8c8d', marginLeft: '0.5rem', fontSize: '0.8rem' }}>
                      {c.created_at ? new Date(c.created_at).toLocaleString() : ''}
                    </span>
                    <div>{c.body}</div>
                  </li>
                ))}
              </ul>
            )}
            <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.5rem' }}>
              <input
                type="text"
                className="form-input"
                placeholder={t('tasks.commentPlaceholder')}
                value={commentBody}
                onChange={(e) => setCommentBody(e.target.value)}
                style={{ flex: 1 }}
              />
              <button
                className="btn btn-sm btn-secondary"
                disabled={!commentBody.trim() || commentMutation.isPending}
                onClick={() => commentMutation.mutate()}
              >
                {commentMutation.isPending ? t('tasks.posting') : t('tasks.addComment')}
              </button>
            </div>
          </div>

          <div>
            <strong>{t('tasks.attachments')}</strong>
            {(attachments || []).length === 0 ? (
              <p style={{ color: '#7f8c8d', fontSize: '0.85rem' }}>{t('tasks.noAttachments')}</p>
            ) : (
              <ul style={{ listStyle: 'none', padding: 0, marginTop: '0.5rem' }}>
                {(attachments || []).map((a) => (
                  <li key={a.id} style={{ padding: '0.3rem 0', fontSize: '0.9rem', display: 'flex', gap: '0.75rem', alignItems: 'center' }}>
                    <span>{a.filename} ({Math.ceil((a.size_bytes || 0) / 1024)} KB)</span>
                    <button className="btn btn-sm btn-secondary" onClick={() => handleDownload(a.id, a.filename)}>
                      {t('tasks.download')}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <input
              type="file"
              style={{ marginTop: '0.5rem' }}
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) uploadMutation.mutate(f)
                e.target.value = ''
              }}
            />
            {uploadMutation.isPending && <span style={{ marginLeft: '0.5rem', fontSize: '0.85rem' }}>{t('tasks.uploading')}</span>}
            {attachmentMsg && <div className="error" style={{ marginTop: '0.5rem' }}>{attachmentMsg}</div>}
          </div>
      </div>

      <div className="card">
        <h3 className="card-title">{t('tasks.actions')}</h3>
        <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
          {canTake && (
            <button
              className="btn btn-primary"
              onClick={() => takeMutation.mutate()}
              disabled={takeMutation.isPending}
            >
              {t('tasks.takeTask')}
            </button>
          )}
          
          {canComplete && !task.form_id && (
            <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center', flexWrap: 'wrap' }}>
              <input
                type="text"
                className="form-input"
                placeholder={t('tasks.resultPlaceholder')}
                value={JSON.stringify(resultData, null, 2)}
                onChange={(e) => {
                  try {
                    setResultData(JSON.parse(e.target.value))
                  } catch {
                    // Ignore invalid JSON
                  }
                }}
                style={{ width: '300px' }}
              />
              <button
                className="btn btn-success"
                onClick={() => completeMutation.mutate(resultData)}
                disabled={completeMutation.isPending}
              >
                {t('tasks.completeTask')}
              </button>
            </div>
          )}

          {canReject && (
            <div style={{ display: 'flex', gap: '0.5rem', alignItems: 'center' }}>
              <input
                type="text"
                className="form-input"
                placeholder={t('tasks.rejectReasonPlaceholder')}
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value)}
                style={{ width: '200px' }}
              />
              <button
                className="btn btn-danger"
                onClick={() => rejectMutation.mutate()}
                disabled={rejectMutation.isPending}
              >
                {t('tasks.reject')}
              </button>
            </div>
          )}

          {canClose && (
            <button
              className="btn btn-secondary"
              onClick={() => closeMutation.mutate()}
              disabled={closeMutation.isPending}
            >
              {t('tasks.closeTask')}
            </button>
          )}
        </div>
      </div>

      <div style={{ marginTop: '1rem' }}>
        <Link to="/admin/tasks" className="btn btn-secondary">{t('tasks.backToTasks')}</Link>
      </div>
    </div>
  )
}
