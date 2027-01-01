import axios, { isAxiosError } from 'axios'

export { isAxiosError }

export const hasStoredToken = (): boolean => !!localStorage.getItem('token')

const api = axios.create({
  baseURL: '/api/v1',
  headers: {
    'Content-Type': 'application/json'
  },
  // L6: withCredentials enables cookie-based auth as an alternative to localStorage.
  // When the backend sets HttpOnly cookies, the browser sends them automatically.
  // The interceptor below falls back to localStorage for backward compatibility.
  withCredentials: true,
})

// Add auth token to requests — prefer cookie (set by backend), fall back to localStorage
// L5 note: localStorage is accessible to any script running on the page (XSS exposure).
// The withCredentials flag enables cookie-based auth as an alternative. When the backend
// sets HttpOnly cookies, the browser sends them automatically and localStorage can be removed.
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('token')
  if (token && !config.headers.Authorization) {
    config.headers.Authorization = `Bearer ${token}`
  }
  // Multi-tenancy: send the user's active tenant so the backend scopes every query to it.
  // The active tenant is selected via the UI switcher and persisted here; when absent the
  // backend falls back to the user's default tenant.
  const tenant = localStorage.getItem('activeTenantId')
  if (tenant) {
    config.headers['X-Tenant-Id'] = tenant
  }
  // FormData uploads need a multipart content type; the client defaults to
  // application/json. The browser adapter adds the boundary itself.
  if (typeof FormData !== 'undefined' && config.data instanceof FormData) {
    const headers: any = config.headers
    if (headers) {
      if (typeof headers.setContentType === 'function') headers.setContentType('multipart/form-data')
      else headers['Content-Type'] = 'multipart/form-data'
    }
  }
  return config
})

// UX finding: this interceptor used to clear the token and reload to /login on
// any 401, before the refresh-and-retry interceptor (which lived on a different
// axios instance in Auth.tsx) could run. An expired access token therefore lost
// the current screen. Now the shared client refreshes first, retries the
// original request once, and only clears credentials when refresh fails.
let refreshInFlight: Promise<string | null> | null = null

const refreshAccessToken = (): Promise<string | null> => {
  if (!refreshInFlight) {
    refreshInFlight = (async () => {
      const refreshToken = localStorage.getItem('refreshToken')
      if (!refreshToken) return null
      try {
        // Bare axios: skips this client's interceptors (no retry loop).
        const resp: any = await axios.post('/api/v1/auth/refresh', { refresh_token: refreshToken })
        const { access_token, refresh_token: newRefresh } = resp.data || {}
        if (!access_token) return null
        localStorage.setItem('token', access_token)
        if (newRefresh) localStorage.setItem('refreshToken', newRefresh)
        api.defaults.headers.common['Authorization'] = `Bearer ${access_token}`
        axios.defaults.headers.common['Authorization'] = `Bearer ${access_token}`
        return access_token as string
      } catch {
        return null
      } finally {
        refreshInFlight = null
      }
    })()
  }
  return refreshInFlight
}

const clearCredentialsAndRedirect = () => {
  localStorage.removeItem('token')
  localStorage.removeItem('refreshToken')
  delete api.defaults.headers.common['Authorization']
  delete axios.defaults.headers.common['Authorization']
  if (!window.location.pathname.startsWith('/login')) {
    window.location.href = '/login'
  }
}

// Handle expired/invalid tokens: refresh + retry once, else clear and go to login
// (skips the login endpoint itself so failed password attempts show an error).
const handleUnauthorized = async (error: any) => {
  const status = error.response?.status
  const original: any = error.config
  const url: string = original?.url || ''
  if (status === 401) {
    const isLoginOrRefresh = url.includes('/auth/login') || url.includes('/auth/refresh')
    if (!isLoginOrRefresh && original && !original._retry) {
      original._retry = true
      const newToken = await refreshAccessToken()
      if (newToken) {
        original.headers = original.headers || {}
        original.headers.Authorization = `Bearer ${newToken}`
        return api(original)
      }
    }
    if (!url.includes('/auth/login') && !url.includes('/auth/me')) {
      clearCredentialsAndRedirect()
    }
  } else if (status === 403) {
    // Multi-tenancy: a 403 on a request that carried an active-tenant header usually means
    // the persisted tenant selection is stale (membership revoked). Recover by clearing it so
    // the next request falls back to the user's default tenant instead of staying locked out.
    const cfgHeaders: Record<string, any> = error.config?.headers || {}
    const carriedTenant = Object.keys(cfgHeaders).some(
      (k) => String(k).toLowerCase() === 'x-tenant-id'
    )
    if (carriedTenant && localStorage.getItem('activeTenantId')) {
      localStorage.removeItem('activeTenantId')
      window.location.reload()
      return Promise.reject(error)
    }
  }
  return Promise.reject(error)
}

api.interceptors.response.use((response) => response, handleUnauthorized)

// Workflow APIs
export const workflowApi = {
  list: (params?: Record<string, string>) => api.get('/workflows/', { params: { page_size: '200', ...params } }),
  get: (id: number) => api.get(`/workflows/${id}`),
  create: (data: any) => api.post('/workflows/', data),
  update: (id: number, data: any) => api.put(`/workflows/${id}`, data),
  delete: (id: number, deleteForms?: boolean) => api.delete(`/workflows/${id}`, { params: { delete_forms: deleteForms } }),
  getAssociatedForms: (id: number) => api.get(`/workflows/${id}/associated-forms`),
  setPermissions: (id: number, groupIds: number[]) =>
    api.put(`/workflows/${id}/permissions`, groupIds),
  addStep: (workflowId: number, stepData: any) => 
    api.post(`/workflows/${workflowId}/steps`, stepData),
  updateStep: (workflowId: number, stepId: number, stepData: any) =>
    api.put(`/workflows/${workflowId}/steps/${stepId}`, stepData),
  deleteStep: (workflowId: number, stepId: number) =>
    api.delete(`/workflows/${workflowId}/steps/${stepId}`),
  triggerRun: (workflowId: number, data: any) => 
    api.post(`/workflows/${workflowId}/run`, data),
  dryRun: (workflowId: number, inputData?: any) =>
    api.post(`/workflows/${workflowId}/dry-run`, { input_data: inputData || {} }),
  debugStart: (workflowId: number, data: any) =>
    api.post(`/workflows/${workflowId}/debug/sessions`, data),
  debugGet: (workflowId: number, sessionId: number) =>
    api.get(`/workflows/${workflowId}/debug/sessions/${sessionId}`),
  debugStep: (workflowId: number, sessionId: number, contextPatch?: any) =>
    api.post(`/workflows/${workflowId}/debug/sessions/${sessionId}/step`, { context_patch: contextPatch || {} }),
  debugContinue: (workflowId: number, sessionId: number) =>
    api.post(`/workflows/${workflowId}/debug/sessions/${sessionId}/continue`),
  debugStop: (workflowId: number, sessionId: number) =>
    api.post(`/workflows/${workflowId}/debug/sessions/${sessionId}/stop`),
  listTestCases: (workflowId: number) =>
    api.get(`/workflows/${workflowId}/test-cases`),
  createTestCase: (workflowId: number, data: any) =>
    api.post(`/workflows/${workflowId}/test-cases`, data),
  updateTestCase: (workflowId: number, caseId: number, data: any) =>
    api.put(`/workflows/${workflowId}/test-cases/${caseId}`, data),
  deleteTestCase: (workflowId: number, caseId: number) =>
    api.delete(`/workflows/${workflowId}/test-cases/${caseId}`),
  runTestCase: (workflowId: number, caseId: number) =>
    api.post(`/workflows/${workflowId}/test-cases/${caseId}/run`),
  runAllTestCases: (workflowId: number) =>
    api.post(`/workflows/${workflowId}/test-cases/run`),
  // T1.2: workflow version history / restore (backend-only, now surfaced in UI)
  listVersions: (workflowId: number) => api.get(`/workflows/${workflowId}/versions`, { params: { page_size: 200 } }),
  getVersion: (workflowId: number, versionId: number) =>
    api.get(`/workflows/${workflowId}/versions/${versionId}`),
  restoreVersion: (workflowId: number, versionId: number) =>
    api.post(`/workflows/${workflowId}/versions/${versionId}/restore`),
  compareVersions: (workflowId: number, fromVersionId: number, toVersionId: number) =>
    api.get(`/workflows/${workflowId}/versions/compare`, {
      params: { from_version_id: fromVersionId, to_version_id: toVersionId },
    })
}

// Task escalation rules API (admin/developer)
export const escalationRuleApi = {
  list: () => api.get('/escalation-rules'),
  create: (data: any) => api.post('/escalation-rules', data),
  update: (id: number, data: any) => api.put(`/escalation-rules/${id}`, data),
  delete: (id: number) => api.delete(`/escalation-rules/${id}`),
}

// Notification APIs (T1.1: in-app notification center — backend-only, now surfaced)
export const notificationApi = {
  list: (params?: { page?: number; page_size?: number; unread?: boolean; type?: string }) =>
    api.get('/notifications', { params }),
  unreadCount: () => api.get('/notifications/unread-count'),
  markRead: (id: number) => api.post(`/notifications/${id}/read`),
  markAllRead: () => api.post('/notifications/read-all'),
  delete: (id: number) => api.delete(`/notifications/${id}`),
  channels: () => api.get('/notifications/channels'),
  updateChannels: (data: {
    slack_webhook_url?: string | null
    teams_webhook_url?: string | null
    webhook_url?: string | null
    webhook_secret?: string | null
    routing?: Record<string, string[]> | null
  }) => api.put('/notifications/channels', data),
  testChannel: (channel: string) => api.post('/notifications/channels/test', null, { params: { channel } }),
}

// Auth / user / group APIs
export const authApi = {
  listUsers: (includeInactive?: boolean) => api.get('/auth/users', { params: { page_size: 200, ...(includeInactive ? { include_inactive: true } : {}) } }),
  createUser: (data: any) => {
    const { custom_data, ...params } = data
    // Admin-only endpoint: honors the requested role (register downgrades it to
    // "user") and stores custom_data from the JSON body. Credentials go in the
    // body, not the URL, so passwords never reach access logs (H11).
    return api.post('/auth/users', { ...(custom_data || {}), ...params })
  },
  importUsers: (rows: Array<Record<string, string>>) => api.post('/auth/users/import', { rows }),
  sendInvite: (userId: number) => api.post(`/auth/users/${userId}/invite`),
  updateUser: (id: number, data: any) => {
    const { custom_data, ...params } = data
    return api.put(`/auth/users/${id}`, custom_data || {}, { params })
  },
  deleteUser: (id: number) => api.delete(`/auth/users/${id}`),
  listGroups: (includeInactive?: boolean) => api.get('/auth/groups', { params: { page_size: 200, ...(includeInactive ? { include_inactive: true } : {}) } }),
  createGroup: (data: any) => api.post('/auth/groups', null, { params: data }),
  updateGroup: (id: number, data: any) => api.put(`/auth/groups/${id}`, null, { params: data }),
  deleteGroup: (id: number) => api.delete(`/auth/groups/${id}`),
  setUserGroups: (userId: number, groupIds: number[]) =>
    api.put(`/auth/users/${userId}/groups`, groupIds),
  changePassword: (data: { old_password: string; new_password: string }) =>
    api.put('/auth/me/password', data),
  forgotPassword: (email: string) => api.post('/auth/forgot-password', { email }),
  resetPassword: (token: string, new_password: string) =>
    api.post('/auth/reset-password', { token, new_password }),
  listApiTokens: (userId: number) => api.get(`/auth/${userId}/tokens`, { params: { page_size: 200 } }),
  createApiToken: (userId: number, name: string, permissions: string[], workflowIds: number[] = []) => {
    const params = new URLSearchParams()
    params.append('name', name)
    permissions.forEach(p => params.append('permissions', p))
    workflowIds.forEach(id => params.append('workflow_ids', String(id)))
    return api.post(`/auth/${userId}/tokens?${params.toString()}`)
  },
  revokeApiToken: (userId: number, tokenId: number) =>
    api.delete(`/auth/${userId}/tokens/${tokenId}`),
}

// Workflow Run APIs
export const runApi = {
  list: (workflowId: number) => api.get(`/workflows/${workflowId}/runs/`),
  get: (workflowId: number, runId: number) => 
    api.get(`/workflows/${workflowId}/runs/${runId}`),
  getSteps: (workflowId: number, runId: number) => 
    api.get(`/workflows/${workflowId}/runs/${runId}/steps`),
  cancel: (workflowId: number, runId: number) => 
    api.delete(`/workflows/${workflowId}/runs/${runId}`),
  getRun: (runId: number) => api.get(`/runs/${runId}`),
  getRunSteps: (runId: number) => api.get(`/runs/${runId}/steps`),
  getInspector: (runId: number) => api.get(`/runs/${runId}/inspector`),
  diff: (runId: number, otherRunId: number) => api.get(`/runs/${runId}/diff/${otherRunId}`),
  cancelGlobal: (runId: number) => api.delete(`/runs/${runId}`),
  rerun: (runId: number) => api.post(`/runs/${runId}/rerun`),
  replay: (runId: number, stepId?: number) => api.post(`/runs/${runId}/replay`, stepId != null ? { step_id: stepId } : {}),
  pause: (runId: number) => api.post(`/runs/${runId}/pause`),
  resume: (runId: number) => api.post(`/runs/${runId}/resume`),
  skipStep: (runId: number, stepId: number) => api.post(`/runs/${runId}/steps/${stepId}/skip`),
  forceCompleteStep: (runId: number, stepId: number, outputData: Record<string, any> = {}) =>
    api.post(`/runs/${runId}/steps/${stepId}/force-complete`, { output_data: outputData })
}

// Admin APIs
export const adminApi = {
  getStats: (workflowId?: number, days?: number) => 
    api.get('/admin/stats', { params: { workflow_id: workflowId, days } }),
  listRuns: (params?: any) => 
    api.get('/admin/runs', { params }),
  getAuditLog: (workflowId: number) => 
    api.get(`/admin/workflows/${workflowId}/audit-log`),
  listSchedules: () => api.get('/admin/schedules'),
  createSchedule: (data: any) => api.post('/admin/schedules', data),
  updateSchedule: (id: number, data: any) => api.put(`/admin/schedules/${id}`, data),
  deleteSchedule: (id: number) => api.delete(`/admin/schedules/${id}`),
  getLogs: (params?: any) => api.get('/admin/logs', { params }),
  exportLogs: (params?: any) => api.get('/admin/logs/export', { params, responseType: 'blob' }),
  listFormUploads: (params?: any) => api.get('/admin/form-uploads', { params }),
  listWebhookLogs: (params?: any) => api.get('/admin/webhook-logs', { params }),
  getWebhookLogStats: (hours?: number) => api.get('/admin/webhook-logs/stats', { params: { hours } }),
  getWebhookLog: (id: number) => api.get(`/admin/webhook-logs/${id}`),
  cleanupWebhookLogs: (olderThanDays: number) =>
    api.delete('/admin/webhook-logs', { params: { older_than_days: olderThanDays } }),
  // N14: webhook dead-letter view, retry policies, redaction + secret rotation
  listDeadLetterWebhooks: (params?: any) => api.get('/admin/webhook-logs/dead-letter', { params }),
  retryWebhookLog: (id: number) => api.post(`/admin/webhook-logs/${id}/retry`),
  discardWebhookLog: (id: number) => api.post(`/admin/webhook-logs/${id}/discard`),
  getWebhookRetryPolicies: () => api.get('/admin/webhook-logs/retry-policies'),
  saveWebhookRetryPolicy: (data: any) => api.put('/admin/webhook-logs/retry-policies', data),
  deleteWebhookRetryPolicy: (endpoint: string) =>
    api.delete('/admin/webhook-logs/retry-policies', { params: { endpoint } }),
  getWebhookRedaction: () => api.get('/admin/webhook-logs/redaction'),
  updateWebhookRedaction: (data: any) => api.put('/admin/webhook-logs/redaction', data),
  getSecretsStatus: () => api.get('/settings/secrets'),
  rotateWebhookSecret: () => api.post('/settings/secrets/rotate', { key: 'webhook_secret' }),
  rotateEncryption: () => api.post('/settings/secrets/rotate-encryption'),
  // Inbound webhook management (URLs, sample payloads, test delivery)
  listInboundWebhooks: () => api.get('/admin/inbound-webhooks'),
  testInboundWebhook: (workflowId: number, payload: any) =>
    api.post(`/admin/inbound-webhooks/${workflowId}/test`, { payload }),
  setInboundWebhookSecret: (workflowId: number, secret?: string) =>
    api.post(`/admin/inbound-webhooks/${workflowId}/secret`, { secret: secret || null }),
  clearInboundWebhookSecret: (workflowId: number) =>
    api.delete(`/admin/inbound-webhooks/${workflowId}/secret`),
}

// Credentials vault APIs (named, encrypted, tenant-scoped outbound credentials)
export const credentialApi = {
  list: () => api.get('/credentials'),
  create: (data: any) => api.post('/credentials', data),
  update: (id: number, data: any) => api.put(`/credentials/${id}`, data),
  rotate: (id: number, secret: string) => api.post(`/credentials/${id}/rotate`, { secret }),
  delete: (id: number) => api.delete(`/credentials/${id}`),
}

// Lookup directory APIs (users, CI items and configured lookup)
export const lookupApi = {
  searchUsers: (params: { q: string; field: string; limit: number }) =>
    api.get('/lookup/users', { params }),
  searchCiItems: (params: { q: string; type_key: string; field: string; limit: number }) =>
    api.get('/lookup/ci-items', { params }),
  perform: (lookup_config: Record<string, any>, search_value: string) =>
    api.post('/lookup/perform', { lookup_config, search_value }),
}

// Where-used scan APIs (field references, inline-field scans and migration plan)
export const whereUsedApi = {
  listFields: () => api.get('/field-library/', { params: { page_size: 200 } }),
  fieldReferences: (fieldId: number) => api.get(`/admin/where-used/field/${fieldId}`),
  scanForms: (minUses: number) => api.get('/field-library/scan/forms', { params: { min_uses: minUses } }),
  scanCiTypes: (minUses: number) => api.get('/field-library/scan/ci-types', { params: { min_uses: minUses } }),
  migrationPlan: () => api.get('/field-library/migration-plan'),
}

// Scheduled report APIs (admin schedule management, run-now and history)
export const scheduledReportApi = {
  listReports: () => api.get('/reports'),
  listSchedules: () => api.get('/scheduled'),
  upsertSchedule: (reportId: number, data: any) => api.post(`/${reportId}/schedule`, data),
  deleteSchedule: (reportId: number) => api.delete(`/${reportId}/schedule`),
  runNow: (reportId: number) => api.post(`/${reportId}/run-now`),
  history: (reportId: number, params?: any) => api.get(`/${reportId}/history`, { params }),
}

// Audit trail APIs (admin change history, filters and CSV export)
export const auditApi = {
  list: (params?: any) => api.get('/audit/', { params }),
  exportCsv: (params?: any) =>
    api.get('/audit/export', { params, responseType: 'blob' }),
}

// Privacy / GDPR APIs (admin export and erasure)
export const privacyApi = {
  exportUserData: (userId: number) =>
    api.get(`/privacy/users/${userId}/export`, { responseType: 'blob' }),
  eraseUserData: (userId: number) =>
    api.post(`/privacy/users/${userId}/erase`),
}

// Portal APIs
export const portalApi = {
  listWorkflows: () => api.get('/portal/workflows'),
  runWorkflow: (workflowId: number, inputData: any = {}, priority?: number | null) =>
    api.post(`/portal/workflows/${workflowId}/run`, inputData, { params: priority !== undefined && priority !== null ? { priority } : undefined }),
  myRuns: () => api.get('/portal/my-runs', { params: { page_size: 200 } }),
  failedRuns: () => api.get('/portal/failed-runs'),
  retryFailedRuns: (runIds: number[]) => api.post('/portal/failed-runs/retry', { run_ids: runIds }),
  myTasks: () => api.get('/portal/my-tasks', { params: { page_size: 200 } })  // P3.3
}

// Task APIs
export const taskApi = {
  listTasks: (params?: any) => api.get('/tasks', { params }),
  getTask: (taskId: number) => api.get(`/tasks/${taskId}`),
  openTask: (taskId: number) => api.post(`/tasks/${taskId}/open`),
  reviewTask: (taskId: number) => api.post(`/tasks/${taskId}/review`),
  takeTask: (taskId: number) => api.post(`/tasks/${taskId}/take`),
  completeTask: (taskId: number, resultData?: any) => 
    api.post(`/tasks/${taskId}/complete`, resultData || {}),
  closeTask: (taskId: number) => api.post(`/tasks/${taskId}/close`),
  rejectTask: (taskId: number, reason?: string) => 
    api.post(`/tasks/${taskId}/reject`, {}, { params: { reason } }),
  pauseTask: (taskId: number, pauseState: string) => 
    api.post(`/tasks/${taskId}/pause`, pauseState),
  resumeTask: (taskId: number) => 
    api.post(`/tasks/${taskId}/resume`),
  updateTask: (taskId: number, data: any) => api.put(`/tasks/${taskId}`, data),
  deleteTask: (taskId: number) => api.delete(`/tasks/${taskId}`),
  // T3.7: delegation, comments, attachments
  assignableUsers: () => api.get('/tasks/assignable-users'),
  delegateTask: (taskId: number, toUserId: number, note?: string) =>
    api.post(`/tasks/${taskId}/delegate`, { to_user_id: toUserId, note }),
  reassignTask: (taskId: number, data: { user_id?: number | null; group_id?: number | null; note?: string }) =>
    api.post(`/tasks/${taskId}/reassign`, data),
  listComments: (taskId: number) => api.get(`/tasks/${taskId}/comments`),
  addComment: (taskId: number, body: string) => api.post(`/tasks/${taskId}/comments`, { body }),
  listAttachments: (taskId: number) => api.get(`/tasks/${taskId}/attachments`),
  uploadAttachment: (taskId: number, file: File) => {
    const form = new FormData()
    form.append('file', file)
    return api.post(`/tasks/${taskId}/attachments`, form, {
      headers: { 'Content-Type': 'multipart/form-data' }
    })
  },
  downloadAttachment: (taskId: number, attachmentId: number) =>
    api.get(`/tasks/${taskId}/attachments/${attachmentId}/download`, { responseType: 'blob' })
}

// AI APIs
export const aiApi = {
  generateStep: (description: string, context?: any) =>
    api.post('/ai/generate-step', null, { params: { description, context } }),
  generateWorkflow: (description: string, template_name?: string) =>
    api.post('/ai/generate-workflow', null, { params: { description, template_name } }),
  generateForm: (description: string) =>
    api.post('/ai/generate-form', null, { params: { description } }),
  assistNode: (body: { action: string; step_type: string; description?: string; current_config?: any; upstream_data_shapes?: any; error_message?: string }) =>
    api.post('/ai/assist-node', body),
  assistQuery: (body: { action: string; description?: string; sql?: string; table?: string; error_message?: string; available_columns?: any[] }) =>
    api.post('/ai/assist-query', body),
  assistForm: (body: { action: string; description?: string; current_schema?: any }) =>
    api.post('/ai/assist-form', body),
  assistReport: (body: { action: string; description?: string; current_report?: any }) =>
    api.post('/ai/assist-report', body),
  assistCron: (description: string) =>
    api.post('/ai/assist-cron', { description }),
  assistWebhook: (body: { action: string; description?: string; current_config?: any }) =>
    api.post('/ai/assist-webhook', body),
  assistCIType: (body: { action: string; description?: string; current_schema?: any }) =>
    api.post('/ai/assist-ci-type', body),
  assistTask: (body: { action: string; description?: string; current_config?: any }) =>
    api.post('/ai/assist-task', body),
  assistLdap: (body: { action: string; description?: string; current_filter?: string }) =>
    api.post('/ai/assist-ldap', body),
  assistMarketplace: (body: { action: string; description?: string; current_item?: any }) =>
    api.post('/ai/assist-marketplace', body),
  assistEmailTemplate: (body: { action: string; description?: string; current_template?: any }) =>
    api.post('/ai/assist-email-template', body),
  explainError: (body: { step_type: string; step_config: any; error_message: string; input_data_sample?: any }) =>
    api.post('/ai/explain-error', body),
  validateStandards: (body: { content_type: string; content: any }) =>
    api.post('/ai/validate-standards', body),
  getHealth: () => api.get('/ai/health'),
  getKnowledgeBase: () => api.get('/ai/knowledge-base'),
}

// Custom Fields APIs
export const dataFieldApi = {
  list: (params?: any) => api.get('/data-fields/', { params: { page_size: 200, ...params } }),
  get: (id: number) => api.get(`/data-fields/${id}`),
  create: (data: any) => api.post('/data-fields/', data),
  update: (id: number, data: any) => api.put(`/data-fields/${id}`, data),
  delete: (id: number) => api.delete(`/data-fields/${id}`),
}

// Forms APIs
export const formsApi = {
  list: (params?: any) => api.get('/forms', { params: { page_size: 200, ...params } }),
  get: (id: number) => api.get(`/forms/${id}`),
  listTemplates: (category?: string) =>
    api.get('/forms/templates', { params: { page_size: 200, ...(category ? { category } : {}) } }),
  saveTemplate: (id: number, templateName: string, category = 'general') =>
    api.post(`/forms/${id}/save-template`, null, { params: { template_name: templateName, category } }),
}

// Data Query APIs
export const dataQueryApi = {
  listTables: () => api.get('/data-query/tables'),
  runVisual: (body: any) => api.post('/data-query/build', body),
  runSql: (body: any) => api.post('/data-query/sql', body),
  updateCustomData: (table: string, recordId: number, data: any) =>
    api.put(`/data-query/records/${table}/${recordId}/custom-data`, data),
  bulkUpdateCustomData: (data: any) => api.post('/data-query/bulk-update/custom-data', data),
}

// Data Export APIs
export const dataExportApi = {
  exportTable: (tableName: string, params?: any) =>
    api.get(`/data-export/table/${tableName}`, { params, responseType: 'blob' }),
  exportQuery: (body: any) =>
    api.post('/data-export/query', body, { responseType: 'blob' }),
}

// SQL Views APIs
export const sqlViewApi = {
  list: () => api.get('/sql-views/', { params: { page_size: 200 } }),
  create: (data: { name: string; definition_sql: string; description?: string }) => api.post('/sql-views/', null, { params: data }),
  update: (id: number, data: any) => api.put(`/sql-views/${id}`, null, { params: data }),
  delete: (id: number) => api.delete(`/sql-views/${id}`),
}

// Workflow Import/Export APIs
export const workflowExportApi = {
  export: (workflowId: number, format: string = 'xml') =>
    api.get(`/workflows/${workflowId}/export`, { params: { fmt: format }, responseType: 'blob' }),
  import: (fileContent: string, filename: string, options?: any) =>
    api.post('/workflows/import-body', { file_content: fileContent, filename, ...options }),
  duplicate: (workflowId: number, newName?: string) =>
    api.post(`/workflows/${workflowId}/duplicate`, null, { params: { new_name: newName } }),
  listDemos: () => api.get('/workflows/demo-list'),
  getDemo: (filename: string) =>
    api.get(`/workflows/demo/${filename}`, { responseType: 'blob' }),
}

// Marketplace APIs
export const marketplaceApi = {
  // Items
  listItems: (params?: any) => api.get('/marketplace/items', { params }),
  getItem: (id: number) => api.get(`/marketplace/items/${id}`),
  createItem: (data: any) => api.post('/marketplace/items', data),
  updateItem: (id: number, data: any) => api.put(`/marketplace/items/${id}`, null, { params: data }),
  deleteItem: (id: number, archive?: boolean) => api.delete(`/marketplace/items/${id}`, { params: { archive } }),
  // Install (dispatches to workflow or node based on item type in DB)
  installItem: (id: number, options?: any) =>
    api.post(`/marketplace/items/${id}/install`, {}, { params: options || {} }),
  // Preview / audit
  previewItem: (id: number) => api.post(`/marketplace/items/${id}/preview`),
  // Graph data for visual flow preview
  getItemGraph: (id: number) => api.get(`/marketplace/items/${id}/graph`),
  // Package download
  getPackage: (id: number) => api.get(`/marketplace/items/${id}/package`),
  // My Nodes
  listMyNodes: () => api.get('/marketplace/my-nodes', { params: { page_size: 200 } }),
  saveNode: (data: any) => api.post('/marketplace/my-nodes', null, { params: data }),
  deleteMyNode: (id: number) => api.delete(`/marketplace/my-nodes/${id}`),
  // Categories
  getCategories: () => api.get('/marketplace/categories'),
}

// CMDB APIs
export const cmdbApi = {
  // CI Types
  listTypes: (params?: any) => api.get('/cmdb/types', { params }),
  getType: (id: number) => api.get(`/cmdb/types/${id}`),
  createType: (data: any) => api.post('/cmdb/types', data),
  updateType: (id: number, data: any) => api.put(`/cmdb/types/${id}`, data),
  deleteType: (id: number) => api.delete(`/cmdb/types/${id}`),
  // Configuration Items
  listItems: (params?: any) => api.get('/cmdb/items', { params }),
  getItem: (id: number) => api.get(`/cmdb/items/${id}`),
  createItem: (data: any) => api.post('/cmdb/items', data),
  updateItem: (id: number, data: any) => api.put(`/cmdb/items/${id}`, data),
  deleteItem: (id: number) => api.delete(`/cmdb/items/${id}`),
  getItemRelationships: (id: number) => api.get(`/cmdb/items/${id}/relationships`, { params: { page_size: 200 } }),
  getItemGraph: (id: number, depth?: number) => api.get(`/cmdb/items/${id}/graph`, { params: { depth } }),
  // Relationships
  createRelationship: (data: any) => api.post('/cmdb/relationships', data),
  updateRelationship: (id: number, data: any) => api.put(`/cmdb/relationships/${id}`, data),
  deleteRelationship: (id: number) => api.delete(`/cmdb/relationships/${id}`),
  // Bulk import
  bulkImport: (data: any) => api.post('/cmdb/items/bulk-import', data),
  // Search
  search: (params?: any) => api.get('/cmdb/search', { params }),
  // History
  getItemHistory: (id: number) => api.get(`/cmdb/items/${id}/history`, { params: { page_size: 200 } }),
  // Stats
  getStats: (days?: number) => api.get('/cmdb/stats', { params: { days } }),
  // Templates
  listTemplates: () => api.get('/cmdb/templates', { params: { page_size: 200 } }),
  applyTemplate: (key: string) => api.post(`/cmdb/templates/${key}/apply`),
  // Export
  exportItems: (typeId?: number, format: 'json' | 'csv' = 'json') => 
    api.get('/cmdb/items/export', { params: { type_id: typeId, format }, responseType: 'blob' }),
}

// Service Management APIs (SERVICE_MANAGEMENT_PLAN Phase 1)
export const servicesApi = {
  // Services
  listServices: (params?: any) => api.get('/services/services', { params }),
  getService: (id: number) => api.get(`/services/services/${id}`),
  createService: (data: any) => api.post('/services/services', data),
  updateService: (id: number, data: any) => api.put(`/services/services/${id}`, data),
  deleteService: (id: number) => api.delete(`/services/services/${id}`),
  // Categories
  listCategories: () => api.get('/services/categories'),
  createCategory: (data: any) => api.post('/services/categories', data),
  updateCategory: (id: number, data: any) => api.put(`/services/categories/${id}`, data),
  deleteCategory: (id: number) => api.delete(`/services/categories/${id}`),
  // SLA Stats (Phase 5)
  getSlaStats: (days?: number) => api.get('/services/sla-stats', { params: { days } }),
  // OLA Stats (Task-level)
  getOlaStats: (days?: number) => api.get('/services/ola-stats', { params: { days } }),
}

// Priority Matrix API (SERVICE_MANAGEMENT_PLAN Phase 3)
export const priorityApi = {
  getMatrix: () => api.get('/settings/priority-matrix'),
  updateMatrix: (data: any) => api.put('/settings/priority-matrix', data),
  getPortalMatrix: () => api.get('/portal/priority-matrix'),
}

// Date Targets API (INCIDENT_CHANGE_PLAN Phase 0/4)
export const dateTargetsApi = {
  getStats: (days?: number) => api.get('/date-targets/stats', { params: { days } }),
  list: (params?: { run_id?: number; run_ids?: number[]; status?: string; target_key?: string }) =>
    api.get('/date-targets', {
      params: params
        ? {
            run_id: params.run_id,
            run_ids: params.run_ids && params.run_ids.length > 0 ? params.run_ids.join(',') : undefined,
            status: params.status,
            target_key: params.target_key
          }
        : undefined
    })
}

// Knowledge Base Articles API (SERVICE_MANAGEMENT_PLAN Phase 6)
export const kbApi = {
  listArticles: (params?: any) => api.get('/kb-articles', { params: { page_size: 200, ...params } }),
  getArticle: (id: number) => api.get(`/kb-articles/${id}`),
  getArticleBySlug: (slug: string) => api.get(`/kb-articles/slug/${slug}`),
  createArticle: (data: any) => api.post('/kb-articles', null, { params: data }),
  updateArticle: (id: number, data: any) => api.put(`/kb-articles/${id}`, data),
  deleteArticle: (id: number) => api.delete(`/kb-articles/${id}`),
}

// Role permissions API (N7): table/field access per custom role
export const roleApi = {
  list: (params?: any) => api.get('/admin/roles/', { params }),
}

export const rolePermissionApi = {
  list: (params?: { role_id?: number; table_name?: string; page?: number; page_size?: number }) =>
    api.get('/admin/role-permissions/', { params }),
  create: (data: any) => api.post('/admin/role-permissions/', data),
  update: (id: number, data: any) => api.put(`/admin/role-permissions/${id}`, data),
  remove: (id: number) => api.delete(`/admin/role-permissions/${id}`),
}

// Tenant provisioning and membership admin API (N7)
export const tenantApi = {
  list: (includeInactive = false) =>
    api.get('/tenants/', { params: { include_inactive: includeInactive, page_size: 200 } }),
  create: (data: { name: string; slug?: string }) => api.post('/tenants/', data),
  update: (id: number, data: { name?: string; is_active?: boolean; max_concurrent_runs?: number; max_run_duration_seconds?: number; max_steps_per_run?: number; max_run_input_bytes?: number }) => api.put(`/tenants/${id}`, data),
  listMembers: (id: number) => api.get(`/tenants/${id}/members`, { params: { page_size: 200 } }),
  addMember: (id: number, userId: number) => api.post(`/tenants/${id}/members`, { user_id: userId }),
  removeMember: (id: number, userId: number) => api.delete(`/tenants/${id}/members/${userId}`),
}

// Environment promotion API (N7)
export const promotionApi = {
  promoteWorkflow: (id: number, targetEnv = 'production') =>
    api.post(`/admin/promote/workflow/${id}`, null, { params: { target_env: targetEnv } }),
  promoteForm: (id: number, targetEnv = 'production') =>
    api.post(`/admin/promote/form/${id}`, null, { params: { target_env: targetEnv } }),
}

// Bulk operations API (N7)
export const bulkApi = {
  deprecateWorkflows: (ids: number[], suggestedReplacementId?: number) =>
    api.post('/bulk/workflows/deprecate', ids, {
      params: suggestedReplacementId ? { suggested_replacement_id: suggestedReplacementId } : undefined,
    }),
  reactivateWorkflows: (ids: number[]) => api.post('/bulk/workflows/reactivate', ids),
  reassignWorkflowOwner: (ids: number[], newOwnerId: number) =>
    api.post('/bulk/workflows/reassign-owner', { workflow_ids: ids, new_owner_id: newOwnerId }),
  deprecateForms: (ids: number[]) => api.post('/bulk/forms/deprecate', ids),
  reactivateForms: (ids: number[]) => api.post('/bulk/forms/reactivate', ids),
  deactivateCiTypes: (ids: number[]) => api.post('/bulk/ci-types/deprecate', ids),
  reactivateCiTypes: (ids: number[]) => api.post('/bulk/ci-types/reactivate', ids),
  cancelRuns: (runIds: number[]) => api.post('/bulk/runs/cancel', { run_ids: runIds }),
  retryRuns: (runIds: number[]) => api.post('/bulk/runs/retry', { run_ids: runIds }),
}

// Unified search API (N7)
export const searchApi = {
  search: (q: string, params?: { page?: number; page_size?: number }) =>
    api.get('/search/', { params: { q, ...params } }),
}

export default api
