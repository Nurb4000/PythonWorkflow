import React, { useState, useCallback, useEffect, useRef } from 'react'
import { confirmDialog } from '../components/AppDialogs'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { produce } from 'immer'
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  Handle,
  Position,
  Node,
  Edge,
  MarkerType,
  ReactFlowProvider,
  useUpdateNodeInternals
} from '@xyflow/react'
import { workflowApi, authApi, aiApi, dataQueryApi, marketplaceApi, cmdbApi } from '../services/api'
import { QueryBuilder, VisualQuery, TableInfo } from '../components/QueryBuilder'
import { DateTargetBadge, DateTargetInfo } from '../components/DateTargetBadge'
import api from '../services/api'
import { useTranslation, translate, Locale } from '../i18n'
import '@xyflow/react/dist/style.css'


// Translation helper for module-level node renderers (no React hook available).
const tr = (key: string, vars?: Record<string, string | number>) => {
  let locale: Locale = 'en'
  try {
    const stored = localStorage.getItem('language')
    if (stored === 'de' || stored === 'en') locale = stored
  } catch { /* ignore */ }
  return translate(locale, key, vars)
}

interface WorkflowStep {
  id: number
  workflow_id?: number
  step_type: string
  definition: any
  position: number
  condition_expr: string
  is_enabled: boolean
  title?: string
  description?: string
  max_retries?: number
  retry_delay_seconds?: number
  failure_hook_url?: string
}

interface Workflow {
  id: number
  name: string
  steps: WorkflowStep[]
}

interface Form {
  id: number
  name: string
  is_published: boolean
}

interface UserOption {
  id: number
  username: string
  full_name: string
  email: string
}

interface GroupOption {
  id: number
  name: string
}

const stepTypeToNodeType = (stepType: string): string => {
  const map: Record<string, string> = {
    api_call: 'apiCall',
    database_query: 'databaseQuery',
    delay: 'delay',
    human_task: 'humanTask',
    approval: 'approval',
    webhook: 'webhook',
    custom_code: 'customCode',
    calculation: 'calculation',
    report: 'report',
    loop: 'loop',
    transform: 'transform',
    try_catch: 'tryCatch',
    join: 'join',
    sub_workflow: 'subWorkflow',
    readonly_form: 'readonlyForm',
    cmdb_lookup: 'cmdbLookup',
    cmdb_update: 'cmdbUpdate'
  }
  return map[stepType] || stepType
}

const NODE_WIDTH = 170
const NODE_HEIGHT = 70

// Run-state overlay colors
const runStatusColor: Record<string, string> = {
  completed: '#27ae60',
  failed: '#e74c3c',
  running: '#2980b9',
  waiting: '#f39c12',
  skipped: '#95a5a6',
  pending: '#bdc3c7',
  cancelled: '#e67e22',
}

function getNodeStyle(stepType: string, instanceStatus?: string) {
  const base: any = { position: 'relative' }
  let style: any = {}
  switch (stepType) {
    case 'apiCall':
      style = { ...base, background: '#e3f2fd', border: '2px solid #1565c0' }
      break
    case 'databaseQuery':
      style = { ...base, background: '#e8f5e9', border: '2px solid #2e7d32' }
      break
    case 'email':
      style = { ...base, background: '#fff3e0', border: '2px solid #ef6c00' }
      break
    case 'condition':
      style = { ...base, background: '#fce4ec', border: '2px solid #c2185b' }
      break
    case 'form':
      style = { ...base, background: '#f3e5f5', border: '2px solid #7b1fa2' }
      break
    case 'delay':
      style = { ...base, background: '#e0f7fa', border: '2px solid #00838f' }
      break
    case 'human_task':
      style = { ...base, background: '#fff8e1', border: '2px solid #ff8f00' }
      break
    case 'approval':
      style = { ...base, background: '#e8f5e9', border: '2px solid #388e3c' }
      break
    case 'webhook':
      style = { ...base, background: '#e1f5fe', border: '2px solid #0288d1' }
      break
    case 'custom_code':
      style = { ...base, background: '#f3e5f5', border: '2px solid #7b1fa2' }
      break
    case 'calculation':
      style = { ...base, background: '#fff3e0', border: '2px solid #ef6c00' }
      break
    case 'report':
      style = { ...base, background: '#e8eaf6', border: '2px solid #3f51b5' }
      break
    case 'cmdbLookup':
      style = { ...base, background: '#e0f2f1', border: '2px solid #00695c' }
      break
    case 'cmdbUpdate':
      style = { ...base, background: '#e8f5e9', border: '2px solid #2e7d32' }
      break
    case 'loop':
      style = { ...base, background: '#ede7f6', border: '2px solid #4527a0' }
      break
    case 'transform':
      style = { ...base, background: '#fff8e1', border: '2px solid #ff8f00' }
      break
    case 'tryCatch':
      style = { ...base, background: '#ffebee', border: '2px solid #c62828' }
      break
    case 'join':
      style = { ...base, background: '#e1f5fe', border: '2px solid #0277bd' }
      break
    case 'subWorkflow':
      style = { ...base, background: '#edeaf1', border: '2px solid #6a1b9a' }
      break
    case 'readonlyForm':
      style = { ...base, background: '#e8faf0', border: '2px solid #2e7d32' }
      break
    case 'start':
      style = { ...base, background: '#27ae60', border: 'none', color: 'white', borderRadius: '20px' }
      break
    case 'end':
      style = { ...base, background: '#e74c3c', border: 'none', color: 'white', borderRadius: '20px' }
      break
    default:
      style = { ...base, background: '#eee', border: '2px solid #666' }
  }
  // Run-state overlay: tint the node with status color
  if (instanceStatus && instanceStatus !== 'pending') {
    const c = runStatusColor[instanceStatus] || '#95a5a6'
    style = { ...style, border: `3px solid ${c}`, boxShadow: `0 0 8px ${c}44` }
  }
  return style
}

function nodeLabel(stepType: string, data: any) {
  switch (stepType) {
    case 'apiCall': return `🌐 ${data.method || 'GET'} ${data.url || 'API Call'}`
    case 'databaseQuery': {
      const hasVisual = !!data.visual_query
      return `🗄️ ${data.query_type || 'SELECT'} ${data.table || ''}${hasVisual ? ' (visual)' : ''}`
    }
    case 'email': return `📧 To: ${data.to || 'N/A'}`
    case 'condition': {
      // P4.1: Show first route expression instead of legacy condition_expr
      const firstRoute = data.routes?.[0]
      const expr = firstRoute?.expression || data.condition_expr || 'Condition'
      return `❓ ${expr}`
    }
    case 'form': return `📝 ${data.form_name || `Form #${data.form_id || ''}`}`
    case 'human_task': return `👤 ${data.title || 'Human Task'}`
    case 'approval': return `✅ ${data.title || 'Approval'}`
    case 'webhook': return `🔗 Webhook: ${data.url || '...'}`
    case 'custom_code': return `💻 Custom Code`
    case 'calculation': return `🧮 ${data.title || 'Calculation'}`
    case 'report': {
      const hasVisual = !!data.visual_query
      return `📊 ${data.title || (data.report_type === 'sql_query' ? 'SQL Query' : 'Report')}${hasVisual ? ' (visual)' : ''}`
    }
    case 'cmdb_lookup':
      return `🔍 CMDB Lookup: ${data.ci_type_name || data.output_var || '...'}`
    case 'cmdb_update':
      return `✏️ CMDB Update: ${data.ci_id || data.output_var || '...'}`
    case 'loop': {
      const src = data.collection_source || 'explicit'
      const hasInner = !!(data.inner_step && data.inner_step.step_type)
      const n = Array.isArray(data.collection) ? data.collection.length : null
      return `🔁 Loop${n != null ? ` (${n})` : ''}${hasInner ? ` → ${data.inner_step.step_type}` : ' (no inner step)'}`
    }
    case 'transform': {
      const n = Array.isArray(data.operations) ? data.operations.length : 0
      return `🗂️ Transform${n > 0 ? ` (${n})` : ''}`
    }
    case 'tryCatch': {
      const t = Array.isArray(data.try_steps) ? data.try_steps.length : 0
      const c = Array.isArray(data.catch_steps) ? data.catch_steps.length : 0
      return `🛡️ Try/Catch (${t} try · ${c} catch)`
    }
    case 'join': {
      const n = Array.isArray(data.sources) ? data.sources.length : 0
      return `🧬 Join${n > 0 ? ` (${n} sources)` : ''} → ${data.output_key || 'joined'}`
    }
    case 'subWorkflow':
      return `🔗 Sub-Workflow: ${data.workflow_name || `#${data.workflow_id || 'selected'}`}${data.execution_mode === 'async' ? ' · async' : ''}`
    case 'readonlyForm':
      return `📄 ${data.title || `Form #${data.form_id || ''}`}`
    default: return stepType
  }
}

// INCIDENT_CHANGE_PLAN Phase 4.3: date-target annotation chip on inspector nodes
const DateTargetChip = ({ data }: { data: any }) => {
  const t = data?.dateTarget as DateTargetInfo | undefined
  if (!t) return null
  return (
    <div style={{ marginTop: '5px', fontSize: '0.7rem' }}>
      <DateTargetBadge target={t} />
      <span style={{ marginLeft: '4px', opacity: 0.75 }}>
        {new Date(t.target_datetime).toLocaleString()}
      </span>
    </div>
  )
}

const renderStepNode = (data: any, cfg: { icon: string; title: string; subtitle?: string; style: any }) => {
  const count = Math.max(1, data.next_step_ids?.length || 1)
  const displayTitle = data.title || cfg.title
  const displaySubtitle = data.description || cfg.subtitle

  return (
    <div style={{ padding: '10px 16px', borderRadius: '8px', minWidth: '150px', cursor: 'pointer', ...cfg.style }}>
      <Handle type="target" position={Position.Top} />
      <strong>{cfg.icon} {displayTitle}</strong>
      {displaySubtitle && <div style={{ fontSize: '0.7rem', marginTop: '3px', wordBreak: 'break-word', opacity: 0.8 }}>{displaySubtitle}</div>}
      <DateTargetChip data={data} />
      {Array.from({ length: count }).map((_, i) => (
        <Handle key={i} type="source" position={Position.Bottom} id={`out-${i}`}
          style={{ left: `${((i + 1) * 100) / (count + 1)}%`, background: '#1565c0' }} />
      ))}
      {data.on_failure_target_step_id != null && (
        <Handle type="source" position={Position.Bottom} id="on-failure"
          style={{ left: '94%', background: '#e74c3c' }} />
      )}
    </div>
  )
}

const nodeTypes = {
  apiCall: ({ data }: any) => renderStepNode(data, {
    icon: '🌐', title: tr('workflowDesigner.nodeApiCall'),
    subtitle: `${data.method || 'GET'} ${data.url || ''}`,
    style: getNodeStyle('apiCall', data.instanceStatus)
  }),
  databaseQuery: ({ data }: any) => renderStepNode(data, {
    icon: '🗄️', title: tr('workflowDesigner.nodeDatabase'),
    subtitle: `${data.query_type || 'SELECT'} ${data.table || ''}`,
    style: getNodeStyle('databaseQuery', data.instanceStatus)
  }),
  email: ({ data }: any) => renderStepNode(data, {
    icon: '📧', title: tr('workflowDesigner.nodeEmail'),
    subtitle: tr('workflowDesigner.toValue', { value: data.to || 'N/A' }),
    style: getNodeStyle('email', data.instanceStatus)
  }),
  form: ({ data }: any) => renderStepNode(data, {
    icon: '📝', title: tr('workflowDesigner.nodeForm'),
    subtitle: `${data.form_name || tr('workflowDesigner.formHash', { id: data.form_id || '' })}`,
    style: getNodeStyle('form', data.instanceStatus)
  }),
  delay: ({ data }: any) => renderStepNode(data, {
    icon: '⏱', title: tr('workflowDesigner.nodeDelay'),
    subtitle: `${data.seconds || 0}s`,
    style: getNodeStyle('delay', data.instanceStatus)
  }),
  condition: ({ data }: any) => {
    const displayTitle = data.title || tr('workflowDesigner.nodeCondition')
    // P4.1: Show first route expression on the node
    const firstRoute = data.routes?.[0]
    const displayExpr = firstRoute?.expression || data.condition_expr || ''
    return (
      <div style={{ padding: '10px 16px', borderRadius: '8px', minWidth: '180px', cursor: 'pointer', ...getNodeStyle('condition', data.instanceStatus) }}>
        <Handle type="target" position={Position.Top} />
        <strong>❓ {displayTitle}</strong>
        {data.description && <div style={{ fontSize: '0.7rem', marginTop: '3px', opacity: 0.8 }}>{data.description}</div>}
        {displayExpr && <div style={{ fontSize: '0.65rem', marginTop: '2px', fontFamily: 'monospace', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', maxWidth: '160px' }}>{displayExpr}</div>}
        <DateTargetChip data={data} />
        {data.routes?.map((_: any, i: number) => (
          <Handle key={i} type="source" position={Position.Bottom} id={`route-${i}`}
            style={{ left: `${(i + 1) * 100 / ((data.routes?.length || 1) + 1)}%`, background: '#27ae60' }} />
        ))}
        <Handle type="source" position={Position.Bottom} id="default"
          style={{ left: '90%', background: '#e74c3c' }} />
        {data.on_failure_target_step_id != null && (
          <Handle type="source" position={Position.Bottom} id="on-failure"
            style={{ left: '98%', background: '#b71c1c' }} />
        )}
      </div>
    )
  },
  start: ({ data }: any) => (
    <div style={{ padding: '10px 24px', borderRadius: '20px', minWidth: '120px', textAlign: 'center', cursor: 'pointer', ...getNodeStyle('start') }}>
      <strong>▶ {tr('workflowDesigner.nodeStart')}</strong>
      {data.startStepIds?.map((_: any, i: number) => (
        <Handle key={i} type="source" position={Position.Bottom} id={`start-out-${i}`}
          style={{ left: `${((i + 1) * 100) / ((data.startStepIds?.length || 1) + 1)}%`, background: '#27ae60' }} />
      ))}
    </div>
  ),
  end: ({ data }: any) => (
    <div style={{ padding: '10px 24px', borderRadius: '20px', minWidth: '120px', textAlign: 'center', cursor: 'pointer', ...getNodeStyle('end') }}>
      <Handle type="target" position={Position.Top} />
      <strong>■ {tr('workflowDesigner.nodeEnd')}</strong>
    </div>
  ),
  humanTask: ({ data }: any) => {
    const assignee = data.assigned_user_name || (data.assigned_group_name ? tr('workflowDesigner.groupValue', { value: data.assigned_group_name }) : tr('workflowDesigner.unassigned'))
    return renderStepNode(data, {
      icon: '👤', title: tr('workflowDesigner.nodeHumanTask'),
      subtitle: data.description || tr('workflowDesigner.toValue', { value: assignee }),
      style: getNodeStyle('human_task', data.instanceStatus)
    })
  },
  approval: ({ data }: any) => {
    const assignee = data.assigned_user_name || (data.assigned_group_name ? tr('workflowDesigner.groupValue', { value: data.assigned_group_name }) : tr('workflowDesigner.unassigned'))
    const formLabel = data.form_name ? tr('workflowDesigner.formNameLabel', { name: data.form_name }) : (data.form_id ? tr('workflowDesigner.formHash', { id: data.form_id }) : tr('workflowDesigner.noForm'))
    return renderStepNode(data, {
      icon: '✅', title: tr('workflowDesigner.nodeApproval'),
      subtitle: data.description || `${assignee} · ${formLabel}`,
      style: getNodeStyle('approval', data.instanceStatus)
    })
  },
  webhook: ({ data }: any) => renderStepNode(data, {
    icon: '🔗', title: tr('workflowDesigner.nodeWebhook'),
    subtitle: data.url || tr('workflowDesigner.noUrl'),
    style: getNodeStyle('webhook', data.instanceStatus)
  }),
  customCode: ({ data }: any) => renderStepNode(data, {
    icon: '💻', title: tr('workflowDesigner.nodeCustomCode'),
    subtitle: data.code ? tr('workflowDesigner.codeStep') : tr('workflowDesigner.noCode'),
    style: getNodeStyle('custom_code', data.instanceStatus)
  }),
  calculation: ({ data }: any) => renderStepNode(data, {
    icon: '🧮', title: tr('workflowDesigner.nodeCalculation'),
    subtitle: data.expression || tr('workflowDesigner.noExpression'),
    style: getNodeStyle('calculation', data.instanceStatus)
  }),
  report: ({ data }: any) => renderStepNode(data, {
    icon: '📊', title: tr('workflowDesigner.nodeReport'),
    subtitle: data.report_type === 'sql_query' ? tr('workflowDesigner.sqlQuery') : (data.report_type || tr('workflowDesigner.tableReport')),
    style: getNodeStyle('report', data.instanceStatus)
  }),
  loop: ({ data }: any) => renderStepNode(data, {
    icon: '🔁', title: tr('workflowDesigner.nodeLoop'),
    subtitle: data.inner_step?.step_type || tr('workflowDesigner.iterateCollection'),
    style: getNodeStyle('loop', data.instanceStatus)
  }),
  cmdbLookup: ({ data }: any) => renderStepNode(data, {
    icon: '🔍', title: tr('workflowDesigner.nodeCmdbLookup'),
    subtitle: data.ci_type_name || tr('workflowDesigner.outputPrefix', { name: data.output_var || 'cmdb_result' }),
    style: getNodeStyle('cmdbLookup', data.instanceStatus)
  }),
  cmdbUpdate: ({ data }: any) => renderStepNode(data, {
    icon: '✏️', title: tr('workflowDesigner.nodeCmdbUpdate'),
    subtitle: data.ci_id ? tr('workflowDesigner.ciHash', { id: data.ci_id }) : (data.output_var || tr('workflowDesigner.updateCi')),
    style: getNodeStyle('cmdbUpdate', data.instanceStatus)
  }),
  transform: ({ data }: any) => renderStepNode(data, {
    icon: '🗂️', title: tr('workflowDesigner.nodeTransform'),
    subtitle: Array.isArray(data.operations) && data.operations.length
      ? tr(data.operations.length === 1 ? 'workflowDesigner.opCountOne' : 'workflowDesigner.opCountMany', { count: data.operations.length })
      : tr('workflowDesigner.transformHint'),
    style: getNodeStyle('transform', data.instanceStatus)
  }),
  tryCatch: ({ data }: any) => renderStepNode(data, {
    icon: '🛡️', title: tr('workflowDesigner.nodeTryCatch'),
    subtitle: data.catch_steps?.length
      ? tr('workflowDesigner.tryCount', { tryCount: data.try_steps?.length || 0, catchCount: data.catch_steps.length })
      : tr('workflowDesigner.catchFailedSubgraph'),
    style: getNodeStyle('tryCatch', data.instanceStatus)
  }),
  join: ({ data }: any) => renderStepNode(data, {
    icon: '🧬', title: tr('workflowDesigner.nodeJoin'),
    subtitle: Array.isArray(data.sources) && data.sources.length
      ? tr(data.sources.length === 1 ? 'workflowDesigner.branchCountOne' : 'workflowDesigner.branchCountMany', { count: data.sources.length, key: data.output_key || 'joined' })
      : tr('workflowDesigner.collectInputs', { key: data.output_key || 'joined' }),
    style: getNodeStyle('join', data.instanceStatus)
  }),
  subWorkflow: ({ data }: any) => renderStepNode(data, {
    icon: '🔗', title: tr('workflowDesigner.nodeSubWorkflow'),
    subtitle: `${data.workflow_id ? tr('workflowDesigner.workflowHash', { id: data.workflow_id }) : tr('workflowDesigner.selectWorkflow')} · ${data.execution_mode === 'async' ? tr('workflowDesigner.asyncShort') : tr('workflowDesigner.syncShort')}`,
    style: {
      ...getNodeStyle('subWorkflow', data.instanceStatus),
      border: data.execution_mode === 'async'
        ? '2px dashed #6a1b9a'
        : '2px solid #6a1b9a',
    }
  }),
  readonlyForm: ({ data }: any) => renderStepNode(data, {
    icon: '📄', title: tr('workflowDesigner.nodeReadonlyForm'),
    subtitle: data.form_id ? tr('workflowDesigner.formHash', { id: data.form_id }) : (data.title || tr('workflowDesigner.selectForm')),
    style: getNodeStyle('readonlyForm', data.instanceStatus)
  })
}

const edgeBase = { style: { strokeWidth: 4 }, markerEnd: { type: MarkerType.ArrowClosed } }

// Sentinel value used in a step's connection targets to mean "this path ends here"
const END_TARGET = -1

// My Nodes Library component — fetches and displays saved node templates
const MyNodesList: React.FC<{ onSelect: (node: any) => void }> = ({ onSelect }) => {
  const { t } = useTranslation()
  const [nodes, setNodes] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    marketplaceApi.listMyNodes()
      .then(res => setNodes(res.data))
      .catch(() => setError(t('workflowDesigner.failedLoadMyNodes')))
      .finally(() => setLoading(false))
  }, [])

  if (loading) return <div style={{ textAlign: 'center', padding: '1rem', color: '#95a5a6' }}>{t('workflowDesigner.loading')}</div>
  if (error) return <div style={{ textAlign: 'center', padding: '1rem', color: '#e74c3c' }}>{error}</div>
  if (nodes.length === 0) return <div style={{ textAlign: 'center', padding: '1rem', color: '#95a5a6' }}>{t('workflowDesigner.noSavedNodes')}</div>

  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(250px, 1fr))', gap: '0.75rem' }}>
      {nodes.map(node => (
        <div
          key={node.id}
          style={{
            padding: '0.75rem', border: '1px solid #ddd', borderRadius: '6px', background: '#fafafa',
            cursor: 'pointer', transition: 'border-color 0.2s, box-shadow 0.2s'
          }}
          onClick={() => onSelect(node)}
          onMouseEnter={(e: React.MouseEvent<HTMLDivElement>) => {
            e.currentTarget.style.borderColor = '#3498db'
            e.currentTarget.style.boxShadow = '0 2px 8px rgba(0,0,0,0.1)'
          }}
          onMouseLeave={(e: React.MouseEvent<HTMLDivElement>) => {
            e.currentTarget.style.borderColor = '#ddd'
            e.currentTarget.style.boxShadow = 'none'
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.35rem' }}>
            <strong style={{ fontSize: '0.9rem' }}>{node.title}</strong>
            <span className="badge badge-info" style={{ fontSize: '0.7rem' }}>{node.step_type}</span>
          </div>
          {node.description && (
            <p style={{ color: '#666', fontSize: '0.8rem', margin: '0.25rem 0', lineHeight: 1.3 }}>
              {node.description.length > 80 ? node.description.substring(0, 80) + '...' : node.description}
            </p>
          )}
          <small style={{ color: '#95a5a6' }}>{t('workflowDesigner.clickToInsert')}</small>
        </div>
      ))}
    </div>
  )
}

const edgeColor = (color: string) => ({
  ...edgeBase,
  style: { ...edgeBase.style, stroke: color },
  markerEnd: { ...edgeBase.markerEnd, color }
})

// React Flow only re-measures node handle positions when a node's dimensions change.
// Handles are absolutely positioned, so adding/removing them (start outputs, step connections)
// leaves the stored handle bounds stale and edges connected to them get dropped.
// We force a handle-bounds refresh whenever a node's connection handles change.
const CanvasFlow: React.FC<{
  nodes: Node[]
  edges: Edge[]
  onNodesChange: (changes: any[]) => void
  onNodeDragStop: (event: any, node: Node) => void
  onNodeClick: (event: any, node: Node) => void
  onNodesInitialized?: (instance: any) => void
}> = ({ nodes, edges, onNodesChange, onNodeDragStop, onNodeClick, onNodesInitialized }) => {
  const updateNodeInternals = useUpdateNodeInternals()

  const handleSignature = nodes
    .map((n: any) => {
      const d = n.data || {}
      if (n.id === 'start') return `start:${(d.startStepIds || []).join(',')}`
      const next = (d.next_step_ids || []).join(',') || d.next_step_id || ''
      const routes = (d.routes || []).map((r: any) => r.target_step_id || '').join(',')
      return `${n.id}:${next}|${routes}|${d.default_target_step_id || ''}|${d.on_failure_target_step_id ?? ''}`
    })
    .sort()
    .join(';')

  useEffect(() => {
    const ids = nodes.map((n) => n.id)
    const timer = window.setTimeout(() => {
      ids.forEach((id) => updateNodeInternals(id))
    }, 60)
    return () => window.clearTimeout(timer)
  }, [handleSignature, nodes, updateNodeInternals])

  return (
    <div className="workflow-designer">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onNodeDragStop={onNodeDragStop}
        onNodeClick={onNodeClick}
        onInit={onNodesInitialized}
        nodeTypes={nodeTypes}
        nodesConnectable={false}
      >
        <Background />
        <Controls />
        <MiniMap />
      </ReactFlow>
    </div>
  )
}

interface InspectorData {
  run: any
  steps: any[]
  workflow: { id: number; name: string; environment: string } | null
  graph: { start_step_ids: number[]; steps: any[] }
}

interface WorkflowDesignerProps {
  readOnly?: boolean
  inspectorData?: InspectorData
  focusStepId?: number
  dateTargets?: DateTargetInfo[]
}

export const WorkflowDesigner: React.FC<WorkflowDesignerProps> = ({
  readOnly = false,
  inspectorData,
  focusStepId,
  dateTargets,
}) => {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const { t } = useTranslation()
  const workflowId = parseInt(id!)

  const [nodes, setNodes] = useState<Node[]>([])
  const [edges, setEdges] = useState<Edge[]>([])
  const [selectedStep, setSelectedStep] = useState<WorkflowStep | null>(null)
  const [showAddStep, setShowAddStep] = useState(false)
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiLoading, setAiLoading] = useState(false)
  const [aiError, setAiError] = useState('')

  // Per-node AI assist state
  const [nodeAiPanelOpen, setNodeAiPanelOpen] = useState(false)
  const [nodeAiPrompt, setNodeAiPrompt] = useState('')
  const [nodeAiLoading, setNodeAiLoading] = useState(false)
  const [nodeAiResponse, setNodeAiResponse] = useState<any>(null)
  const [nodeAiError, setNodeAiError] = useState('')
  const [editingDef, setEditingDef] = useState<Record<string, any>>({})
  const [editingTitle, setEditingTitle] = useState('')
  const [editingDescription, setEditingDescription] = useState('')
  // Local draft state — nothing is persisted until "Save Workflow" is clicked.
  const [draftSteps, setDraftSteps] = useState<WorkflowStep[]>([])
  const [configDraft, setConfigDraft] = useState<any>({})
  const [deletedStepIds, setDeletedStepIds] = useState<number[]>([])
  const [isDirty, setIsDirty] = useState(false)

  // UX finding: closing or reloading the tab lost unsaved designer work; only
  // the in-app Cancel button asked for confirmation. Browsers show their own
  // generic prompt for beforeunload when preventDefault is called.
  useEffect(() => {
    if (!isDirty) return
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
      return ''
    }
    window.addEventListener('beforeunload', handleBeforeUnload)
    return () => window.removeEventListener('beforeunload', handleBeforeUnload)
  }, [isDirty])
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const [savedMessage, setSavedMessage] = useState('')
  const nodePositions = useRef<Record<string, { x: number; y: number }>>({})
  const reactFlowInstance = useRef<any>(null)

  // Undo/redo history for the local draft (steps, config, deletions, positions).
  type EditorSnapshot = {
    steps: WorkflowStep[]
    config: Record<string, any>
    deletedStepIds: number[]
    nodePositions: Record<string, { x: number; y: number }>
  }
  const undoStack = useRef<EditorSnapshot[]>([])
  const redoStack = useRef<EditorSnapshot[]>([])
  const [historyCounts, setHistoryCounts] = useState({ undo: 0, redo: 0 })
  const historyMax = 50
  // Latest draft values for snapshotting, including inside stale useCallback closures.
  const latestDraft = useRef({ steps: draftSteps, config: configDraft, deletedStepIds })
  latestDraft.current = { steps: draftSteps, config: configDraft, deletedStepIds }

  const takeSnapshot = (): EditorSnapshot => {
    const { steps, config, deletedStepIds: deleted } = latestDraft.current
    return {
      steps: JSON.parse(JSON.stringify(steps || [])),
      config: JSON.parse(JSON.stringify(config || {})),
      deletedStepIds: [...deleted],
      nodePositions: JSON.parse(JSON.stringify(nodePositions.current || {})),
    }
  }

  const syncHistoryCounts = () => {
    setHistoryCounts({ undo: undoStack.current.length, redo: redoStack.current.length })
  }

  const recordHistory = () => {
    undoStack.current.push(takeSnapshot())
    if (undoStack.current.length > historyMax) undoStack.current.shift()
    redoStack.current = []
    syncHistoryCounts()
  }

  const applySnapshot = (snap: EditorSnapshot) => {
    setDraftSteps(snap.steps)
    setConfigDraft(snap.config)
    setDeletedStepIds(snap.deletedStepIds)
    nodePositions.current = { ...(snap.nodePositions || {}) }
    setSelectedStep(null)
    setShowStartConfig(false)
    setIsDirty(true)
  }

  const handleUndo = () => {
    const snap = undoStack.current.pop()
    if (!snap) return
    redoStack.current.push(takeSnapshot())
    applySnapshot(snap)
    syncHistoryCounts()
  }

  const handleRedo = () => {
    const snap = redoStack.current.pop()
    if (!snap) return
    undoStack.current.push(takeSnapshot())
    applySnapshot(snap)
    syncHistoryCounts()
  }

  // Ctrl/Cmd+Z undoes, Ctrl/Cmd+Shift+Z or Ctrl+Y redoes (outside text fields).
  useEffect(() => {
    if (readOnly) return
    const handler = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return
      const key = e.key.toLowerCase()
      if (key !== 'z' && key !== 'y') return
      const target = e.target as HTMLElement | null
      const tag = target?.tagName?.toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable) return
      e.preventDefault()
      if (key === 'y' || e.shiftKey) handleRedo()
      else handleUndo()
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [readOnly, draftSteps, configDraft, deletedStepIds])

  const { data: workflow, isLoading } = useQuery({
    queryKey: ['workflow', workflowId],
    queryFn: async () => {
      const response = await workflowApi.get(workflowId)
      return response.data as any
    },
    enabled: !!id
  })

  const { data: forms } = useQuery({
    queryKey: ['forms'],
    queryFn: async () => {
      const res = await api.get(`/forms`)
      const d = res.data as any
      return (d.items || d) as Form[]
    }
  })

  const { data: users } = useQuery({
    queryKey: ['users'],
    queryFn: async () => {
      const response = await authApi.listUsers()
      return response.data as UserOption[]
    }
  })

  const { data: groups } = useQuery({
    queryKey: ['groups'],
    queryFn: async () => {
      const response = await authApi.listGroups()
      return response.data as GroupOption[]
    }
  })

  // Tables for QueryBuilder in database_query steps
  const { data: dbTables } = useQuery({
    queryKey: ['data-tables'],
    queryFn: async () => {
      const res = await dataQueryApi.listTables()
      return (res.data.tables || res.data) as TableInfo[]
    },
  })

  // CMDB types for cmdb_lookup and cmdb_update steps
  const { data: cmdbTypes } = useQuery<Array<{ id: number; name: string; key: string; icon: string; field_schema: any[] }>>({
    queryKey: ['cmdb-types'],
    queryFn: async () => {
      const res = await cmdbApi.listTypes()
      const d = res.data as any
      return (d.items || d) as Array<{ id: number; name: string; key: string; icon: string; field_schema: any[] }>
    },
  })

  // Workflows for the sub_workflow node target selector (load up to the page max,
  // including inactive, so any saved workflow is selectable).
  const { data: workflowsData } = useQuery({
    queryKey: ['workflows-for-select'],
    queryFn: async () => {
      const res = await workflowApi.list({ page_size: '200', include_inactive: 'true' })
      const d = res.data as any
      return (d.items || d) as Array<{ id: number; name: string; description?: string; is_active?: boolean }>
    },
  })
  const workflows = workflowsData || []

  // Visual query state for database_query step editor
  const [dbVisualMode, setDbVisualMode] = useState(false)
  const [dbVisualQuery, setDbVisualQuery] = useState<VisualQuery>({
    table: '',
    filters: [{ id: 1, mode: 'native', column: '', rel_chain: [], operator: '=', value: '' }],
    logic: 'AND',
    sortBy: '',
    sortOrder: 'desc',
    limit: 100,
  })

  // Visual query state for report step editor (Phase 3)
  const [reportVisualMode, setReportVisualMode] = useState(false)
  const [reportVisualQuery, setReportVisualQuery] = useState<VisualQuery>({
    table: '',
    filters: [{ id: 1, mode: 'native', column: '', rel_chain: [], operator: '=', value: '' }],
    logic: 'AND',
    sortBy: '',
    sortOrder: 'desc',
    limit: 100,
  })

  // Initialize the draft from the loaded workflow
  useEffect(() => {
    if (workflow?.steps) {
      setDraftSteps(workflow.steps)
      setConfigDraft(workflow.config || {})
      setDeletedStepIds([])
      setIsDirty(false)
      setSaveError('')
      setSavedMessage('')
      // Clear stale node positions and undo history when loading a new workflow
      nodePositions.current = {}
      undoStack.current = []
      redoStack.current = []
      setHistoryCounts({ undo: 0, redo: 0 })
    }
  }, [workflow])

  const [showStartConfig, setShowStartConfig] = useState(false)
  const [startStepIds, setStartStepIds] = useState<number[]>([])

  // Run inspector state
  const [selectedInstance, setSelectedInstance] = useState<any>(null)
  const [aiDiagnoseLoading, setAiDiagnoseLoading] = useState(false)
  const [aiDiagnoseResult, setAiDiagnoseResult] = useState<any>(null)
  const [aiDiagnoseError, setAiDiagnoseError] = useState('')

  // Close instance detail popup on Escape key
  useEffect(() => {
    if (!selectedInstance) return
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setSelectedInstance(null)
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [selectedInstance])

  // Marketplace / My Nodes state
  const [showSaveNodeModal, setShowSaveNodeModal] = useState<'marketplace' | 'my-nodes' | null>(null)
  const instanceDetailDialogRef = useDialogA11y(() => setSelectedInstance(null))
  const stepEditDialogRef = useDialogA11y(() => setSelectedStep(null))
  const startConfigDialogRef = useDialogA11y(() => setShowStartConfig(false))
  const saveNodeDialogRef = useDialogA11y(() => setShowSaveNodeModal(null))
  const [saveNodeForm, setSaveNodeForm] = useState({
    name: '',
    description: '',
    category: 'General',
    tags: '',
    title: '',
  })
  const [saveNodeError, setSaveNodeError] = useState('')
  const [saveNodeSuccess, setSaveNodeSuccess] = useState(false)
  const [showMyNodesPanel, setShowMyNodesPanel] = useState(false)

  const buildGraph = useCallback((opts?: { instanceStatusMap?: Map<number, any>; graphData?: InspectorData['graph'] }) => {
    // In readOnly mode with inspector data, use graph steps; otherwise use draftSteps.
    const isInspectorMode = !!opts?.graphData
    const steps = isInspectorMode
      ? (opts.graphData!.steps.map((gs: any) => ({
          id: gs.id,
          step_type: gs.step_type,
          definition: gs.definition || {},
          position: gs.position,
          condition_expr: '',
          is_enabled: true,
          title: gs.title || '',
          description: gs.description || '',
        })))
      : draftSteps
    const newNodes: Node[] = []
    const newEdges: Edge[] = []
    const stepMap = new Map(steps.map((s: any) => [s.id, s]))
    const toNum = (v: any) => (typeof v === 'string' ? Number(v) : v)

    // Start node → explicitly configured outputs, or auto-connect to first step(s).
    // The resolved list drives both the Start node's output handles and the
    // start edges, so an auto-connected edge always has a handle to attach to.
    const rawStartIds = isInspectorMode ? (opts.graphData!.start_step_ids || []) : (configDraft?.start_step_ids || [])
    let startIds: number[] = rawStartIds
      .map(toNum)
      .filter((sid: number) => stepMap.has(sid))

    // Fallback: if no start_step_ids configured, connect to steps at position 0
    if (startIds.length === 0 && steps.length > 0) {
      const firstSteps = steps.filter((s: any) => s.position === 0)
      startIds = firstSteps.map((s: any) => s.id)
    }

    // Build lookup maps for resolving user/group names on nodes
    const userLookup = new Map<number, string>()
    users?.forEach(u => userLookup.set(u.id, u.full_name || u.username))
    const groupLookup = new Map<number, string>()
    groups?.forEach(g => groupLookup.set(g.id, g.name))

    // Instance status map: stepId -> {status, route_taken}
    const instMap = opts?.instanceStatusMap || new Map()

    // Phase 4.3: date targets keyed by originating workflow step id
    const targetByStepId = new Map<number, DateTargetInfo>()
    ;(dateTargets || []).forEach(dt => {
      if (dt.step_id != null) targetByStepId.set(Number(dt.step_id), dt)
    })

    const startPos = nodePositions.current['start'] || (configDraft?.start_node_pos as { x: number; y: number } | undefined) || { x: 250, y: 0 }
    newNodes.push({
      id: 'start',
      type: 'start',
      position: startPos,
      draggable: !readOnly,
      data: { label: 'Start', startStepIds: startIds }
    })

    steps.forEach((step: any, index: number) => {
      const routes = step.step_type === 'condition' ? (step.definition?.routes || []) : undefined
      const savedPos = step.definition?.pos_x != null ? { x: step.definition.pos_x, y: step.definition.pos_y } : null
      const movedPos = nodePositions.current[`step-${step.id}`]
      const def = step.definition || {}
      // Resolve user/group names for display on nodes
      const assignedUserName = def.assigned_to_user_id ? (userLookup.get(def.assigned_to_user_id) || `User #${def.assigned_to_user_id}`) : null
      const assignedGroupName = def.assigned_group_id ? (groupLookup.get(def.assigned_group_id) || `Group #${def.assigned_group_id}`) : null
      // Lookup instance: normalize step.id to number for map key match
      const graphStepId = Number(step.id)
      let inst = instMap.get(graphStepId)
      // Fallback: linear scan matching step_id field
      if (!inst && opts?.instanceStatusMap) {
        const allInsts = Array.from(opts.instanceStatusMap.values())
        inst = allInsts.find((i: any) => Number(i.step_id || i.id) === graphStepId) || null
      }
      newNodes.push({
        id: `step-${step.id}`,
        type: stepTypeToNodeType(step.step_type),
        position: savedPos || movedPos || { x: 250, y: 100 + (index * 140) },
        draggable: !readOnly,
        selectable: true,
         data: {
           stepId: step.id,
           label: step.step_type,
           title: step.title || '',
           description: step.description || '',
           ...def,
           condition_expr: step.condition_expr,
           routes,
           assigned_user_name: assignedUserName,
           assigned_group_name: assignedGroupName,
           // Run-state overlay data
           instanceStatus: inst?.status,
           instanceRouteTaken: inst?.route_taken || [],
           dateTarget: targetByStepId.get(graphStepId),
           // Embed full instance for click handler (readOnly inspector mode)
           _instanceData: inst || null,
         }
       })
    })

    // Build edges from step definitions — connections are drawn ONLY from node settings
    const addEdgeFor = (stepId: number, sourceHandle: string, target: string | number, label: string, color: string, isTaken?: boolean) => {
      const numTarget = toNum(target)
      const targetId = numTarget === END_TARGET ? 'end' : `step-${numTarget}`
      newEdges.push({
        id: `e-${stepId}-${sourceHandle}`,
        source: `step-${stepId}`,
        sourceHandle,
        target: targetId,
        animated: true,
        label,
        style: {
          ...edgeBase.style,
          stroke: color,
          opacity: isTaken === false ? 0.25 : 1,
          strokeWidth: isTaken ? 4 : (isTaken === false ? 2 : edgeBase.style.strokeWidth),
          strokeDasharray: isTaken === false ? '8 4' : undefined,
        },
        markerEnd: { ...edgeBase.markerEnd, color }
      })
    }

    // Track which steps have outgoing edges
    const hasOutgoing = new Set<number>()

    steps.forEach((step: any) => {
      const def = step.definition || {}
      const inst = instMap.get(step.id)
      const routeTaken = inst?.route_taken || []
      if (step.step_type === 'condition') {
        const routes = def.routes || []
        let hasRoute = false
        routes.forEach((route: any, i: number) => {
          const numTarget = toNum(route.target_step_id)
          if (numTarget && (numTarget === END_TARGET || stepMap.has(numTarget))) {
            hasRoute = true
            const taken = routeTaken.includes(numTarget)
            addEdgeFor(step.id, `route-${i}`, numTarget, route.expression || tr('workflowDesigner.edgeRoute', { n: i + 1 }), taken ? '#27ae60' : '#95a5a6', taken)
          }
        })
        const numDefault = toNum(def.default_target_step_id)
        if (numDefault && (numDefault === END_TARGET || stepMap.has(numDefault))) {
          hasRoute = true
          const taken = routeTaken.includes(numDefault)
          addEdgeFor(step.id, 'default', numDefault, tr('workflowDesigner.edgeElse'), taken ? '#e74c3c' : '#95a5a6', taken)
        }
        if (hasRoute) hasOutgoing.add(step.id)
      } else {
        const targets = def.next_step_ids || (def.next_step_id ? [def.next_step_id] : [])
        let hasTarget = false
        targets.forEach((targetId: number, i: number) => {
          const numTarget = toNum(targetId)
          if (numTarget && (numTarget === END_TARGET || stepMap.has(numTarget))) {
            hasTarget = true
            const taken = routeTaken.includes(numTarget)
            addEdgeFor(step.id, `out-${i}`, numTarget, numTarget === END_TARGET ? tr('workflowDesigner.nodeEnd') : '', taken ? '#1565c0' : '#95a5a6', taken)
          }
        })
        if (hasTarget) hasOutgoing.add(step.id)
      }

      // M6: on-failure edge is drawn in addition to the normal path. It is only
      // highlighted when that handler was actually taken in a run.
      const failureTarget = toNum(def.on_failure_target_step_id)
      if (failureTarget && (failureTarget === END_TARGET || stepMap.has(failureTarget))) {
        const taken = routeTaken.includes(failureTarget)
        addEdgeFor(step.id, 'on-failure', failureTarget, tr('workflowDesigner.edgeOnFailure'), taken ? '#c62828' : '#e74c3c', taken)
        hasOutgoing.add(step.id)
      }
    })

    // Auto-connect terminal steps (no outgoing edges) to the End node
    steps.forEach((step: any) => {
      if (!hasOutgoing.has(step.id)) {
        newEdges.push({
          id: `e-terminal-${step.id}`,
          source: `step-${step.id}`,
          target: 'end',
          animated: true,
          style: { ...edgeBase.style, stroke: '#95a5a6' },
          markerEnd: { ...edgeBase.markerEnd, color: '#95a5a6' }
        })
      }
    })

    startIds.forEach((sid, i) => {
      newEdges.push({
        id: `e-start-${sid}`,
        source: 'start',
        sourceHandle: `start-out-${i}`,
        target: `step-${sid}`,
        animated: true,
        style: { ...edgeBase.style, stroke: '#27ae60' },
        markerEnd: { ...edgeBase.markerEnd, color: '#27ae60' }
      })
    })

    const endPos = nodePositions.current['end'] || (configDraft?.end_node_pos as { x: number; y: number } | undefined) || { x: 250, y: 100 + ((steps.length || 1) * 140) }
    newNodes.push({
      id: 'end',
      type: 'end',
      position: endPos,
      draggable: !readOnly,
      data: { label: 'End' }
    })

    setNodes(newNodes)
    setEdges(newEdges)
  }, [draftSteps, configDraft, users, groups, dateTargets])

  // Build instance status map from inspector data — kept as ref fallback for handleNodeClick
  const instanceStatusMap = useRef<Map<number, any>>(new Map())

  useEffect(() => {
    // Build the map inline so buildGraph always receives a fresh, correct map
    // (eliminates cross-effect ordering dependency)
    const instMap = new Map<number, any>()
    if (inspectorData?.steps) {
      inspectorData.steps.forEach((s: any) => {
        const key = s.step_id != null && s.step_id !== '' ? Number(s.step_id) : Number(s.id)
        instMap.set(key, { status: s.status, route_taken: s.route_taken || [], ...s })
      })
    }
    instanceStatusMap.current = instMap
    buildGraph({
      instanceStatusMap: instMap,
      graphData: inspectorData?.graph,
    })
  }, [buildGraph, inspectorData])

  // Focus on a specific step node if requested
  useEffect(() => {
    if (focusStepId && nodes.length > 0) {
      const nodeId = `step-${focusStepId}`
      const node = nodes.find(n => n.id === nodeId)
      if (node && reactFlowInstance.current) {
        reactFlowInstance.current.fitView({ padding: 1.5, includeHiddenNodes: false })
        // Trigger a click to open the detail panel
        handleNodeClick(nodeId, node?.data)
      }
    }
  }, [focusStepId, nodes.length])

  const handleNodesChange = useCallback((changes: any[]) => {
    setNodes((nds) => {
      return produce(nds, (draft) => {
        changes.forEach(change => {
          if (change.type === 'position' && change.position) {
            const node = draft.find(n => n.id === change.id)
            if (node) {
              node.position = change.position
            }
          }
        })
      })
    })
  }, [])

  const handleNodeDragStop = useCallback((_: any, node: Node) => {
    const stepId = parseInt((node.id as string).replace('step-', ''))
    if (!isNaN(stepId)) {
      const current = latestDraft.current.steps.find((s: any) => s.id === stepId)
      const def = current?.definition || {}
      if (def.pos_x === node.position.x && def.pos_y === node.position.y) return
      recordHistory()
      nodePositions.current[node.id] = { ...node.position }
      setDraftSteps(prev => prev.map(s => {
        if (s.id !== stepId) return s
        return {
          ...s,
          definition: { ...s.definition, pos_x: node.position.x, pos_y: node.position.y }
        }
      }))
      setIsDirty(true)
    }
    if (node.id === 'start' || node.id === 'end') {
      const posKey = node.id === 'start' ? 'start_node_pos' : 'end_node_pos'
      const currentPos = (latestDraft.current.config || {})[posKey]
      if (currentPos && currentPos.x === node.position.x && currentPos.y === node.position.y) return
      recordHistory()
      nodePositions.current[node.id] = { ...node.position }
      setConfigDraft((prev: any) => ({
        ...(prev || {}),
        [posKey]: { x: node.position.x, y: node.position.y }
      }))
      setIsDirty(true)
    }
  }, [])

  const handleNodeClick = (nodeId: string, nodeData?: any) => {
    if (readOnly && inspectorData) {
      // Run inspector mode: show instance detail panel
      if (!nodeId.startsWith('step-')) return
      const stepId = parseInt(nodeId.replace('step-', ''))
      // Primary: use instance embedded in node data at build time
      let inst = nodeData?._instanceData
      // Fallback: lookup from map by normalized key
      if (!inst) {
        inst = instanceStatusMap.current.get(stepId)
      }
      // Second fallback: linear scan of inspector steps
      if (!inst && inspectorData.steps) {
        const matches = inspectorData.steps.filter((s: any) => Number(s.step_id || s.id) === stepId)
        if (matches.length > 0) {
          inst = { status: matches[0].status, route_taken: matches[0].route_taken || [], ...matches[0] }
        }
      }
      if (inst) {
        setSelectedInstance(inst)
        setAiDiagnoseResult(null)
        setAiDiagnoseError('')
      } else {
        // Step was not executed in this run — show definition info from nodeData
        setSelectedInstance({
          _notExecuted: true,
          title: nodeData?.title || '',
          step_type: nodeData?.label || '',
          description: nodeData?.description || '',
          status: 'pending',
          definition: nodeData?.definition || nodeData?.config || {},
        })
        setAiDiagnoseResult(null)
        setAiDiagnoseError('')
      }
      return
    }

    if (nodeId === 'start') {
      setStartStepIds([...(configDraft?.start_step_ids || [])])
      setShowStartConfig(true)
      setShowAddStep(false)
      return
    }
    if (!nodeId.startsWith('step-')) return
    const stepId = parseInt(nodeId.replace('step-', ''))
    const step = draftSteps.find((s: any) => s.id === stepId)
    if (step) {
      setSelectedStep(step)
      setEditingDef({ ...step.definition })
      setEditingTitle(step.title || '')
      setEditingDescription(step.description || '')
      setShowAddStep(false)
      setNodeAiPanelOpen(false)
      setNodeAiResponse(null)
      setNodeAiError('')
      setNodeAiPrompt('')
      // Initialize visual query mode for database_query steps
      if (step.step_type === 'database_query') {
        const def = step.definition || {}
        if (def.visual_query) {
          setDbVisualMode(true)
          setDbVisualQuery(def.visual_query)
        } else {
          setDbVisualMode(false)
          setDbVisualQuery({
            table: def.table || '',
            filters: [{ id: 1, mode: 'native', column: '', rel_chain: [], operator: '=', value: '' }],
            logic: 'AND',
            sortBy: '',
            sortOrder: 'desc',
            limit: 100,
          })
        }
      }
      // Initialize visual query mode for report steps (Phase 3)
      if (step.step_type === 'report' && step.definition?.report_type === 'sql_query') {
        const def = step.definition || {}
        if (def.visual_query) {
          setReportVisualMode(true)
          setReportVisualQuery(def.visual_query)
        } else {
          setReportVisualMode(false)
          setReportVisualQuery({
            table: '',
            filters: [{ id: 1, mode: 'native', column: '', rel_chain: [], operator: '=', value: '' }],
            logic: 'AND',
            sortBy: '',
            sortOrder: 'desc',
            limit: def.sql_limit || 100,
          })
        }
      }
    }
  }

  const handleSaveStartConfig = () => {
    const current = (configDraft || {}).start_step_ids || []
    if (JSON.stringify(current) !== JSON.stringify(startStepIds)) {
      recordHistory()
      setConfigDraft((prev: any) => ({ ...(prev || {}), start_step_ids: startStepIds }))
      setIsDirty(true)
    }
    setShowStartConfig(false)
  }

  // AI diagnose for a failed step instance
  const handleInstanceAiDiagnose = async () => {
    if (!selectedInstance) return
    setAiDiagnoseLoading(true)
    setAiDiagnoseError('')
    setAiDiagnoseResult(null)
    try {
      const res = await aiApi.explainError({
        error_message: selectedInstance.error_message || t('workflowDesigner.stepFailed'),
        step_type: selectedInstance.step_type,
        step_config: selectedInstance.custom_data || {},
        input_data_sample: selectedInstance.input_data,
      })
      setAiDiagnoseResult(res.data.result)
    } catch (err: any) {
      setAiDiagnoseError(err.response?.data?.detail || t('workflowDesigner.aiDiagnoseFailed'))
    } finally {
      setAiDiagnoseLoading(false)
    }
  }

  // Render instance detail panel (readOnly mode)
  const renderInstanceDetailPanel = () => {
    if (!selectedInstance) return null
    const inst = selectedInstance
    const isNotExecuted = inst._notExecuted === true
    const statusBadge = inst.status === 'completed' ? 'success' :
      inst.status === 'failed' ? 'danger' :
      inst.status === 'running' ? 'info' :
      inst.status === 'skipped' ? 'secondary' : 'warning'

    return (
      <div
        style={{
          position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
          backgroundColor: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center', justifyContent: 'center',
          zIndex: 1100
        }}
        onClick={() => setSelectedInstance(null)}
      >
        <div
          ref={instanceDetailDialogRef}
          className="card"
          style={{ maxWidth: '700px', width: '92%', maxHeight: '85vh', overflow: 'auto' }}
          onClick={(e) => e.stopPropagation()}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.75rem' }}>
            <h3 className="card-title" style={{ margin: 0 }}>
              {isNotExecuted ? t('workflowDesigner.stepDefinition') : t('workflowDesigner.stepInstanceDetails')}
            </h3>
            <button className="btn btn-sm btn-secondary" onClick={() => setSelectedInstance(null)}>✕ {t('workflowDesigner.close')}</button>
          </div>

          {isNotExecuted && (
            <div style={{ padding: '0.75rem', background: '#fef9e7', borderRadius: '4px', border: '1px solid #f9e79f', marginBottom: '1rem' }}>
              <strong>{t('workflowDesigner.notExecutedTitle')}</strong>
              <span style={{ marginLeft: '0.5rem', color: '#666' }}>
                {t('workflowDesigner.notExecutedHint')}
              </span>
            </div>
          )}

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0.5rem', marginBottom: '1rem' }}>
            <div><strong>{t('workflowDesigner.stepLabel')}</strong> {inst.title || inst.step_type}</div>
            {!isNotExecuted && <div><strong>{t('workflowDesigner.statusLabel')}</strong> <span className={`badge badge-${statusBadge}`}>{inst.status}</span></div>}
            {isNotExecuted && <div><strong>{t('workflowDesigner.typeLabel')}</strong> {inst.step_type}</div>}
            {!isNotExecuted && <div><strong>{t('workflowDesigner.positionLabel')}</strong> {inst.position}</div>}
            {!isNotExecuted && <div><strong>{t('workflowDesigner.durationLabel')}</strong> {inst.duration_seconds != null ? `${inst.duration_seconds.toFixed(3)}s` : '-'}</div>}
            {!isNotExecuted && <div><strong>{t('workflowDesigner.startedLabel')}</strong> {inst.started_at ? new Date(inst.started_at).toLocaleString() : '-'}</div>}
            {!isNotExecuted && <div><strong>{t('workflowDesigner.completedLabel')}</strong> {inst.completed_at ? new Date(inst.completed_at).toLocaleString() : '-'}</div>}
            {!isNotExecuted && <div><strong>{t('workflowDesigner.retriesLabel')}</strong> {inst.retry_count} / {inst.max_retries}</div>}
            {!isNotExecuted && <div><strong>{t('workflowDesigner.routeToLabel')}</strong> {inst.route_taken?.length ? inst.route_taken.join(', ') : '-'}</div>}
            {inst.dateTarget && (
              <div>
                <strong>{t('workflowDesigner.dateTargetLabel')}</strong>{' '}
                <DateTargetBadge target={inst.dateTarget} />
                <span style={{ marginLeft: '0.35rem', fontSize: '0.8rem', opacity: 0.8 }}>
                  {new Date(inst.dateTarget.target_datetime).toLocaleString()}
                </span>
              </div>
            )}
          </div>

          {isNotExecuted && inst.description && (
            <div style={{ marginBottom: '0.75rem' }}>
              <strong>{t('workflowDesigner.description')}:</strong>
              <p style={{ margin: '0.25rem 0', color: '#555' }}>{inst.description}</p>
            </div>
          )}

          {isNotExecuted && (inst.definition || inst.config) && (
            <details style={{ marginBottom: '0.5rem' }}>
              <summary style={{ cursor: 'pointer', fontWeight: 'bold' }}>{t('workflowDesigner.stepConfiguration')}</summary>
              <pre style={{ background: 'var(--surface-alt)', padding: '0.75rem', borderRadius: '4px', fontSize: '0.8rem', overflow: 'auto', maxHeight: '200px' }}>
                {JSON.stringify(inst.definition || inst.config, null, 2)}
              </pre>
            </details>
          )}

          {isNotExecuted ? null : (
            <>
          {inst.last_error && (
            <div style={{ marginBottom: '0.75rem' }}>
              <strong>{t('workflowDesigner.lastErrorLabel')}</strong>
              <pre style={{ background: '#fdf2f2', padding: '0.5rem', borderRadius: '4px', fontSize: '0.8rem', marginTop: '0.25rem', overflow: 'auto', maxHeight: '100px' }}>{inst.last_error}</pre>
            </div>
          )}

          {inst.error_message && (
            <div style={{ marginBottom: '0.75rem' }}>
              <strong>{t('workflowDesigner.errorLabel')}</strong>
              <pre style={{ background: '#fdf2f2', padding: '0.5rem', borderRadius: '4px', fontSize: '0.8rem', marginTop: '0.25rem', overflow: 'auto', maxHeight: '100px' }}>{inst.error_message}</pre>
              <button
                className="btn btn-sm btn-warning"
                onClick={handleInstanceAiDiagnose}
                disabled={aiDiagnoseLoading}
                style={{ marginTop: '0.5rem' }}
              >
                {aiDiagnoseLoading ? t('workflowDesigner.analyzing') : t('workflowDesigner.aiDiagnose')}
              </button>
            </div>
          )}

          {aiDiagnoseError && <div className="error" style={{ marginTop: '0.5rem' }}>{aiDiagnoseError}</div>}

          {aiDiagnoseResult && (
            <div style={{ marginBottom: '0.75rem', padding: '0.75rem', background: '#fef9e7', borderRadius: '6px', border: '1px solid #f9e79f' }}>
              <strong>{t('workflowDesigner.aiAnalysis')}</strong>
              {aiDiagnoseResult.explanation && <p style={{ margin: '0.25rem 0' }}>{aiDiagnoseResult.explanation}</p>}
              {aiDiagnoseResult.root_cause && <p style={{ margin: '0.25rem 0' }}><strong>{t('workflowDesigner.rootCause')}</strong> {aiDiagnoseResult.root_cause}</p>}
              {aiDiagnoseResult.suggested_fix && <p style={{ margin: '0.25rem 0' }}><strong>{t('workflowDesigner.suggestedFix')}</strong> {aiDiagnoseResult.suggested_fix}</p>}
            </div>
          )}

          {/* Input→Output delta */}
          <details style={{ marginBottom: '0.5rem' }}>
            <summary style={{ cursor: 'pointer', fontWeight: 'bold' }}>{t('workflowDesigner.inputOutputDelta')}</summary>
            <div style={{ padding: '0.5rem', fontSize: '0.8rem' }}>
              {(() => {
                const input = inst.input_data || {}
                const output = inst.output_data || {}
                const allKeys = new Set([...Object.keys(input), ...Object.keys(output)])
                if (allKeys.size === 0) return <span style={{ color: '#95a5a6' }}>{t('workflowDesigner.noData')}</span>
                return (
                  <table className="table" style={{ fontSize: '0.75rem', margin: 0 }}>
                    <thead><tr><th>{t('workflowDesigner.colKey')}</th><th>{t('workflowDesigner.colInput')}</th><th>{t('workflowDesigner.colOutput')}</th><th>{t('workflowDesigner.colChanged')}</th></tr></thead>
                    <tbody>
                      {Array.from(allKeys).map(key => {
                        const inVal = input[key]
                        const outVal = output[key]
                        const changed = JSON.stringify(inVal) !== JSON.stringify(outVal)
                        return (
                          <tr key={key} style={{ background: changed ? '#fef9e7' : 'transparent' }}>
                            <td><code>{key}</code></td>
                            <td style={{ maxWidth: '150px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                              {typeof inVal === 'object' ? JSON.stringify(inVal) : (inVal ?? '-')}
                            </td>
                            <td style={{ maxWidth: '150px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                              {typeof outVal === 'object' ? JSON.stringify(outVal) : (outVal ?? '-')}
                            </td>
                            <td>{changed ? <span style={{ color: '#e67e22' }}>→</span> : <span style={{ color: '#95a5a6' }}>=</span>}</td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                )
              })()}
            </div>
          </details>

          <details style={{ marginBottom: '0.5rem' }}>
            <summary style={{ cursor: 'pointer', fontWeight: 'bold' }}>{t('workflowDesigner.inputData')}</summary>
            <pre style={{ background: 'var(--surface-alt)', padding: '0.5rem', borderRadius: '4px', fontSize: '0.8rem', overflow: 'auto', maxHeight: '200px' }}>{JSON.stringify(inst.input_data, null, 2)}</pre>
          </details>

          <details style={{ marginBottom: '0.5rem' }}>
            <summary style={{ cursor: 'pointer', fontWeight: 'bold' }}>{t('workflowDesigner.outputData')}</summary>
            <pre style={{ background: 'var(--surface-alt)', padding: '0.5rem', borderRadius: '4px', fontSize: '0.8rem', overflow: 'auto', maxHeight: '200px' }}>{JSON.stringify(inst.output_data, null, 2)}</pre>
          </details>

          {/* API response status (if available in output or custom_data) */}
          {(() => {
            const output = inst.output_data || {}
            const customData = inst.custom_data || {}
            const statusCode = output.status_code ?? output.response_status ?? customData.http_status_code ?? customData.response_status_code
            const responseTime = output.response_time_ms ?? customData.response_time_ms ?? customData.duration_ms
            if (statusCode != null) {
              return (
                <div style={{ marginBottom: '0.5rem', padding: '0.5rem', background: '#e8f6f3', borderRadius: '4px', fontSize: '0.8rem' }}>
                  <strong>{t('workflowDesigner.apiResponse')}</strong>{' '}
                  <span className={`badge ${statusCode >= 200 && statusCode < 300 ? 'badge-success' : 'badge-danger'}`}>
                    {statusCode}
                  </span>
                  {responseTime != null && <span style={{ marginLeft: '0.5rem' }}>{responseTime}ms</span>}
                </div>
              )
            }
            return null
          })()}

          {inst.custom_data && Object.keys(inst.custom_data).length > 0 && (
            <details>
              <summary style={{ cursor: 'pointer', fontWeight: 'bold' }}>{t('workflowDesigner.customData')}</summary>
              <pre style={{ background: 'var(--surface-alt)', padding: '0.5rem', borderRadius: '4px', fontSize: '0.8rem', overflow: 'auto', maxHeight: '150px' }}>{JSON.stringify(inst.custom_data, null, 2)}</pre>
            </details>
          )}

          {/* Step timeline — shows all steps for this run in order */}
          {inspectorData && (
            <details style={{ marginTop: '0.5rem' }}>
              <summary style={{ cursor: 'pointer', fontWeight: 'bold' }}>{t('workflowDesigner.runTimeline')}</summary>
              <div style={{ padding: '0.5rem', fontSize: '0.8rem' }}>
                {inspectorData.steps
                  .sort((a: any, b: any) => a.position - b.position)
                  .map((s: any) => {
                    const isActive = s.id === inst.id
                    return (
                      <div
                        key={s.id}
                        style={{
                          display: 'flex', alignItems: 'center', gap: '0.5rem', padding: '0.25rem 0',
                          background: isActive ? '#eaf2f8' : 'transparent', cursor: 'pointer',
                          borderRadius: '3px',
                        }}
                        onClick={() => setSelectedInstance(s)}
                      >
                        <span className={`badge ${s.status === 'completed' ? 'badge-success' : s.status === 'failed' ? 'badge-danger' : s.status === 'running' ? 'badge-info' : s.status === 'skipped' ? 'badge-secondary' : 'badge-warning'}`} style={{ fontSize: '0.65rem', minWidth: '60px', textAlign: 'center' }}>
                          {s.status}
                        </span>
                        <span style={{ flex: 1 }}>{s.title || s.step_type}</span>
                        <span style={{ color: '#95a5a6', fontSize: '0.7rem' }}>
                          {s.duration_seconds != null ? `${s.duration_seconds.toFixed(2)}s` : '-'}
                        </span>
                      </div>
                    )
                  })}
              </div>
            </details>
          )}
            </>
          )}
        </div>
      </div>
    )
  }

  // Save node to My Nodes library
  const handleSaveToMyNodes = async () => {
    if (!selectedStep) return
    setSaveNodeError('')
    setSaveNodeSuccess(false)
    try {
      await marketplaceApi.saveNode({
        step_type: selectedStep.step_type,
        title: saveNodeForm.title || selectedStep.title || `${selectedStep.step_type} node`,
        description: saveNodeForm.description || selectedStep.description || '',
        definition: editingDef,
        condition_expr: selectedStep.condition_expr || '',
        is_enabled: selectedStep.is_enabled,
        max_retries: selectedStep.max_retries || 0,
        retry_delay_seconds: selectedStep.retry_delay_seconds || 0,
        failure_hook_url: selectedStep.failure_hook_url || '',
      })
      setSaveNodeSuccess(true)
    } catch (err: any) {
      setSaveNodeError(err.response?.data?.detail || t('workflowDesigner.failedSaveNode'))
    }
  }

  // Save node to Marketplace
  const handleSaveToMarketplace = async () => {
    if (!selectedStep) return
    setSaveNodeError('')
    setSaveNodeSuccess(false)
    try {
      const nodeContent = JSON.stringify({
        step_type: selectedStep.step_type,
        title: saveNodeForm.title || selectedStep.title || `${selectedStep.step_type} node`,
        description: saveNodeForm.description || selectedStep.description || '',
        definition: editingDef,
        condition_expr: selectedStep.condition_expr || '',
        is_enabled: selectedStep.is_enabled,
        max_retries: selectedStep.max_retries || 0,
        retry_delay_seconds: selectedStep.retry_delay_seconds || 0,
        failure_hook_url: selectedStep.failure_hook_url || '',
      })
      const tagsArray = saveNodeForm.tags.split(',').map((tag: string) => tag.trim()).filter(Boolean)
      await marketplaceApi.createItem({
        item_type: 'node',
        name: saveNodeForm.name || saveNodeForm.title || selectedStep.title || `${selectedStep.step_type} node`,
        description: saveNodeForm.description || '',
        category: saveNodeForm.category,
        tags: tagsArray,
        content: nodeContent,
        content_format: 'json',
        node_type: selectedStep.step_type,
        status: 'published',
      })
      setSaveNodeSuccess(true)
    } catch (err: any) {
      setSaveNodeError(err.response?.data?.detail || t('workflowDesigner.failedPublishNode'))
    }
  }

  // Insert a saved node from My Nodes into the workflow
  const handleInsertMyNode = (node: any) => {
    const tempId = -Date.now() - Math.floor(Math.random() * 100000)
    const newStep: WorkflowStep = {
      id: tempId,
      workflow_id: workflowId,
      step_type: node.step_type,
      definition: { ...node.definition },
      position: draftSteps.length,
      condition_expr: node.condition_expr || '',
      is_enabled: node.is_enabled !== false,
      title: node.title || '',
      description: node.description || '',
      max_retries: node.max_retries || 0,
      retry_delay_seconds: node.retry_delay_seconds || 0,
      failure_hook_url: node.failure_hook_url || '',
    }
    recordHistory()
    setDraftSteps(prev => [...prev, newStep])
    setShowMyNodesPanel(false)
    setIsDirty(true)
    requestAnimationFrame(() => {
      reactFlowInstance.current?.fitView({ padding: 1.5 })
    })
  }

  const handleAddStep = (stepType: string, definition: any) => {
    const tempId = -Date.now() - Math.floor(Math.random() * 100000)
    const newStep: WorkflowStep = {
      id: tempId,
      workflow_id: workflowId,
      step_type: stepType,
      definition,
      position: draftSteps.length,
      condition_expr: '',
      is_enabled: true,
      title: '',
      description: ''
    }
    recordHistory()
    setDraftSteps(prev => [...prev, newStep])
    setShowAddStep(false)
    setIsDirty(true)
    requestAnimationFrame(() => {
      reactFlowInstance.current?.fitView({ padding: 1.5 })
    })
  }

  const handleUpdateStepField = (key: string, value: any) => {
    setEditingDef((prev: any) => ({ ...prev, [key]: value }))
  }

  const handleSaveStep = () => {
    if (!selectedStep) return
    const def = { ...editingDef }
    if (Array.isArray(def.next_step_ids)) {
      def.next_step_ids = def.next_step_ids.filter((target: any) => target)
    }
    recordHistory()
    setDraftSteps(prev => prev.map(s =>
      s.id === selectedStep.id
        ? {
            ...s,
            definition: def,
            // P4.1: condition_expr is legacy; only keep for non-condition steps
            condition_expr: s.step_type === 'condition' ? '' : (s.condition_expr || ''),
            title: editingTitle,
            description: editingDescription
          }
        : s
    ))
    setSelectedStep(null)
    setIsDirty(true)
  }

  const handleDeleteStep = async () => {
    if (!selectedStep) return
    const stepId = selectedStep.id
    if (!(await confirmDialog(t('workflowDesigner.deleteStepConfirm', { type: selectedStep.step_type })))) return

    recordHistory()
    setDraftSteps(prev => prev.map(s => {
      if (s.id === stepId) return s
      const def = { ...s.definition }
      if (Array.isArray(def.next_step_ids)) {
        def.next_step_ids = def.next_step_ids.filter((target: any) => target !== stepId)
      }
      if (def.next_step_id === stepId) delete def.next_step_id
      if (Array.isArray(def.routes)) {
        def.routes = def.routes.map((r: any) => r.target_step_id === stepId ? { ...r, target_step_id: null } : r)
      }
      if (def.default_target_step_id === stepId) def.default_target_step_id = null
      return { ...s, definition: def }
    }))
    setDraftSteps(prev => prev.filter(s => s.id !== stepId))
    setConfigDraft((prev: any) => ({
      ...(prev || {}),
      start_step_ids: ((prev || {}).start_step_ids || []).filter((sid: number) => sid !== stepId)
    }))
    if (stepId > 0) {
      setDeletedStepIds(prev => prev.includes(stepId) ? prev : [...prev, stepId])
    }
    setSelectedStep(null)
    setIsDirty(true)
  }

  const handleAiGenerate = async () => {
    if (!aiPrompt.trim()) return
    setAiLoading(true)
    setAiError('')
    try {
      const response = await api.post(`/ai/generate-step`, null, {
        params: { description: aiPrompt },
      })
      const result = response.data
      if (result.success && result.step) {
        await handleAddStep(result.step.step_type, result.step.definition || {})
        setAiPrompt('')
      } else {
        setAiError(t('workflowDesigner.aiEmptyStep'))
      }
    } catch (err: any) {
      setAiError(err.response?.data?.detail || t('workflowDesigner.aiGenerationFailed'))
    } finally {
      setAiLoading(false)
    }
  }

  // Per-node AI assist handlers
  const handleNodeAiAssist = async (action: string) => {
    if (!selectedStep) return
    if (action === 'generate' && !nodeAiPrompt.trim()) return

    setNodeAiLoading(true)
    setNodeAiError('')
    setNodeAiResponse(null)

    try {
      const body: any = {
        action,
        step_type: selectedStep.step_type,
      }
      if (action === 'generate') {
        body.description = nodeAiPrompt
      } else {
        body.current_config = editingDef
      }

      const res = await aiApi.assistNode(body)
      setNodeAiResponse(res.data.result)
    } catch (err: any) {
      setNodeAiError(err.response?.data?.detail || t('workflowDesigner.aiAssistFailed'))
    } finally {
      setNodeAiLoading(false)
    }
  }

  const applyNodeAiConfig = () => {
    if (!nodeAiResponse) return
    const config = nodeAiResponse.config || nodeAiResponse.result?.fixed_config || nodeAiResponse.result?.optimized_config
    if (config && typeof config === 'object') {
      setEditingDef((prev: any) => ({ ...prev, ...config }))
      setNodeAiPanelOpen(false)
      setNodeAiResponse(null)
    }
  }

  const renderNodeAiPanel = () => {
    if (!selectedStep || !nodeAiPanelOpen) return null

    return (
      <div style={{ marginBottom: '1rem', padding: '0.75rem', background: '#fef9e7', borderRadius: '6px', border: '1px solid #f9e79f' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
          <strong>{t('workflowDesigner.aiAssistTitle', { type: selectedStep.step_type })}</strong>
          <button className="btn btn-sm btn-secondary" onClick={() => { setNodeAiPanelOpen(false); setNodeAiResponse(null); setNodeAiError('') }}>✕</button>
        </div>

        <div style={{ display: 'flex', gap: '0.5rem', marginBottom: '0.5rem' }}>
          <input
            className="form-input"
            type="text"
            value={nodeAiPrompt}
            onChange={(e) => setNodeAiPrompt(e.target.value)}
            placeholder={t('workflowDesigner.aiAssistPlaceholder')}
            style={{ flex: 1 }}
          />
          <button
            className="btn btn-warning btn-sm"
            onClick={() => handleNodeAiAssist('generate')}
            disabled={nodeAiLoading || !nodeAiPrompt.trim()}
          >
            {nodeAiLoading ? '...' : t('workflowDesigner.generate')}
          </button>
          <button
            className="btn btn-info btn-sm"
            onClick={() => handleNodeAiAssist('explain')}
            disabled={nodeAiLoading}
          >
            {nodeAiLoading ? '...' : t('workflowDesigner.explain')}
          </button>
          <button
            className="btn btn-secondary btn-sm"
            onClick={() => handleNodeAiAssist('optimize')}
            disabled={nodeAiLoading}
          >
            {nodeAiLoading ? '...' : t('workflowDesigner.optimize')}
          </button>
        </div>

        {nodeAiError && <div className="error" style={{ fontSize: '0.85rem', marginBottom: '0.5rem' }}>{nodeAiError}</div>}

        {nodeAiResponse && (
          <div style={{ padding: '0.75rem', background: 'var(--surface)', borderRadius: '4px', border: '1px solid #ddd', fontSize: '0.85rem' }}>
            {nodeAiResponse.action === 'generate' && nodeAiResponse.config && (
              <div>
                <strong>{t('workflowDesigner.generatedConfig')}</strong>
                <pre style={{ whiteSpace: 'pre-wrap', marginTop: '0.5rem', background: 'var(--surface-alt)', padding: '0.5rem', borderRadius: '4px' }}>
                  {JSON.stringify(nodeAiResponse.config, null, 2)}
                </pre>
                <button className="btn btn-sm btn-success" style={{ marginTop: '0.5rem' }} onClick={applyNodeAiConfig}>
                  {t('workflowDesigner.applyToNode')}
                </button>
              </div>
            )}
            {nodeAiResponse.action === 'explain' && nodeAiResponse.result && (
              <div>
                <strong>{t('workflowDesigner.explanation')}</strong>
                <p style={{ marginTop: '0.5rem' }}>{nodeAiResponse.result.explanation || JSON.stringify(nodeAiResponse.result)}</p>
                {nodeAiResponse.result.variables_used?.length > 0 && (
                  <div>
                    <strong>{t('workflowDesigner.variablesUsed')}</strong> {nodeAiResponse.result.variables_used.join(', ')}
                  </div>
                )}
              </div>
            )}
            {nodeAiResponse.action === 'fix' && nodeAiResponse.result && (
              <div>
                <strong>{t('workflowDesigner.fix')}</strong>
                <p style={{ marginTop: '0.5rem' }}>{nodeAiResponse.result.explanation || ''}</p>
                {nodeAiResponse.result.fixed_config && (
                  <>
                    <pre style={{ whiteSpace: 'pre-wrap', background: 'var(--surface-alt)', padding: '0.5rem', borderRadius: '4px' }}>
                      {JSON.stringify(nodeAiResponse.result.fixed_config, null, 2)}
                    </pre>
                    <button className="btn btn-sm btn-success" style={{ marginTop: '0.5rem' }} onClick={applyNodeAiConfig}>
                      {t('workflowDesigner.applyFix')}
                    </button>
                  </>
                )}
              </div>
            )}
            {nodeAiResponse.action === 'optimize' && nodeAiResponse.result && (
              <div>
                <strong>{t('workflowDesigner.optimizationSuggestions')}</strong>
                <ul style={{ marginTop: '0.5rem' }}>
                  {(nodeAiResponse.result.suggestions || []).map((s: string, i: number) => (
                    <li key={i}>{s}</li>
                  ))}
                </ul>
                {nodeAiResponse.result.benefits && <p><strong>{t('workflowDesigner.benefits')}</strong> {nodeAiResponse.result.benefits}</p>}
                {nodeAiResponse.result.optimized_config && (
                  <>
                    <pre style={{ whiteSpace: 'pre-wrap', background: 'var(--surface-alt)', padding: '0.5rem', borderRadius: '4px' }}>
                      {JSON.stringify(nodeAiResponse.result.optimized_config, null, 2)}
                    </pre>
                    <button className="btn btn-sm btn-success" style={{ marginTop: '0.5rem' }} onClick={applyNodeAiConfig}>
                      {t('workflowDesigner.applyOptimization')}
                    </button>
                  </>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    )
  }

  const addRoute = () => {
    const routes = [...(editingDef.routes || []), { expression: '', target_step_id: null }]
    setEditingDef((prev: any) => ({ ...prev, routes }))
  }

  const removeRoute = (idx: number) => {
    const routes = (editingDef.routes || []).filter((_: any, i: number) => i !== idx)
    setEditingDef((prev: any) => ({ ...prev, routes }))
  }

  const updateRoute = (idx: number, field: string, value: any) => {
    const routes = [...(editingDef.routes || [])]
    routes[idx] = { ...routes[idx], [field]: value }
    setEditingDef((prev: any) => ({ ...prev, routes }))
  }

  const handleSave = async () => {
    setSaving(true)
    setSaveError('')
    setSavedMessage('')
    try {
      const idMap = new Map<number, number>()

      // 1. Persist brand-new steps first so we know their real ids
      for (const step of draftSteps) {
        if (step.id > 0) continue
        const res = await workflowApi.addStep(workflowId, {
          step_type: step.step_type,
          definition: step.definition,
          position: step.position,
          condition_expr: step.condition_expr,
          is_enabled: step.is_enabled,
          title: step.title || '',
          description: step.description || ''
        })
        idMap.set(step.id, res.data.id)
      }

      // 2. Remap temporary ids to real ids inside step definitions
      const remap = (def: any): any => {
        if (!def || typeof def !== 'object') return def
        const d = { ...def }
        if (Array.isArray(d.next_step_ids)) {
          d.next_step_ids = d.next_step_ids.map((target: any) => idMap.has(target) ? idMap.get(target) : target)
        }
        if (d.next_step_id != null && idMap.has(d.next_step_id)) d.next_step_id = idMap.get(d.next_step_id)
        if (Array.isArray(d.routes)) {
          d.routes = d.routes.map((r: any) => ({
            ...r,
            target_step_id: r.target_step_id != null && idMap.has(r.target_step_id)
              ? idMap.get(r.target_step_id)
              : r.target_step_id
          }))
        }
        if (d.default_target_step_id != null && idMap.has(d.default_target_step_id)) {
          d.default_target_step_id = idMap.get(d.default_target_step_id)
        }
        return d
      }

      // 3. Persist every step with its final (remapped) definition
      for (const step of draftSteps) {
        const realId = step.id > 0 ? step.id : idMap.get(step.id)
        if (realId == null) continue
        await workflowApi.updateStep(workflowId, realId, {
          definition: remap(step.definition),
          condition_expr: step.condition_expr,
          is_enabled: step.is_enabled,
          position: step.position,
          title: step.title || '',
          description: step.description || ''
        })
      }

      // 4. Remove deleted steps
      for (const stepId of deletedStepIds) {
        await workflowApi.deleteStep(workflowId, stepId)
      }

      // 5. Persist workflow config (start node outputs)
      const cfg = {
        ...(configDraft || {}),
        start_step_ids: ((configDraft || {}).start_step_ids || []).map(
          (sid: number) => idMap.has(sid) ? idMap.get(sid) : sid
        )
      }
      await workflowApi.update(workflowId, { config: cfg })

      await queryClient.invalidateQueries({ queryKey: ['workflow', workflowId] })
      setDeletedStepIds([])
      setIsDirty(false)
      setSavedMessage(t('workflowDesigner.savedSuccess'))
    } catch (err: any) {
      setSaveError(err.response?.data?.detail || err.message || t('workflowDesigner.saveFailed'))
    } finally {
      setSaving(false)
    }
  }

  const handleCancel = async () => {
    if (isDirty && !(await confirmDialog(t('workflowDesigner.discardConfirm')))) return
    navigate(`/workflows/${workflowId}`)
  }

  // Quick-action buttons next to form_id selectors in step editors
  const renderFormActions = (formId: number | null | undefined) => {
    if (!formId) return null
    return (
      <div style={{ display: 'flex', gap: '0.35rem', marginTop: '0.35rem' }}>
        <button
          className="btn btn-sm btn-secondary"
          onClick={() => navigate(`/forms?preview=${formId}`)}
          title={t('workflowDesigner.previewFormTitle')}
          style={{ padding: '2px 8px', fontSize: '0.75rem' }}
        >
          {t('workflowDesigner.preview')}
        </button>
        <button
          className="btn btn-sm btn-secondary"
          onClick={() => navigate(`/forms?editing=1&id=${formId}`)}
          title={t('workflowDesigner.editFormTitle')}
          style={{ padding: '2px 8px', fontSize: '0.75rem' }}
        >
          {t('workflowDesigner.edit')}
        </button>
        <button
          className="btn btn-sm btn-primary"
          onClick={() => navigate('/forms?editing=1')}
          title={t('workflowDesigner.createFormTitle')}
          style={{ padding: '2px 8px', fontSize: '0.75rem' }}
        >
          {t('workflowDesigner.newForm')}
        </button>
      </div>
    )
  }

  const renderStepEditor = () => {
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
                    onChange={(q) => {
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
              <div className="form-group">
                <label className="form-label">{t('workflowDesigner.to')}</label>
                <input className="form-input" type="text" value={editingDef.to || ''}
                  onChange={(e) => handleUpdateStepField('to', e.target.value)}
                  placeholder="user@example.com" />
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
                    const f = forms?.find(fm => fm.id === fid)
                    handleUpdateStepField('form_id', fid)
                    handleUpdateStepField('form_name', f?.name || '')
                  }}>
                  <option value="">{t('workflowDesigner.selectFormDash')}</option>
                  {(forms || []).map((f) => (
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
                <label className="form-label">{t('workflowDesigner.formOptionalLabel')}</label>
                <select className="form-select" value={editingDef.form_id || ''}
                  onChange={(e) => {
                    const fid = Number(e.target.value)
                    const f = forms?.find(fm => fm.id === fid)
                    handleUpdateStepField('form_id', fid || null)
                    handleUpdateStepField('form_name', f?.name || '')
                  }}>
                  <option value="">{t('workflowDesigner.noFormOption')}</option>
                  {(forms || []).map((f) => (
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
                      onChange={(q) => { handleUpdateStepField('query_query', q); handleUpdateStepField('query_limit', q.limit) }} />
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
                  onChange={(e) => setEditingDef(prev => ({ ...prev, inner_step: { ...(prev.inner_step || {}), step_type: e.target.value, definition: { ...(prev.inner_step?.definition || {}) } } }))}>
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
                    onChange={(e) => setEditingDef(prev => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), code: e.target.value } } }))}
                    placeholder="output['result'] = input_data['item'] * 2"
                    style={{ fontFamily: 'monospace', fontSize: '0.85rem' }} />
                </div>
              )}
              {editingDef.inner_step?.step_type === 'calculation' && (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.expression')}</label>
                  <input className="form-input" type="text" value={editingDef.inner_step?.definition?.expression || ''}
                    onChange={(e) => setEditingDef(prev => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), expression: e.target.value } } }))}
                    placeholder="e.g., data['item'] * 2" />
                </div>
              )}
              {editingDef.inner_step?.step_type === 'api_call' && (
                <>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.method')}</label>
                    <select className="form-select" value={editingDef.inner_step?.definition?.method || 'GET'}
                      onChange={(e) => setEditingDef(prev => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), method: e.target.value } } }))}>
                      <option>GET</option><option>POST</option><option>PUT</option><option>PATCH</option><option>DELETE</option>
                    </select>
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.url')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.url || ''}
                      onChange={(e) => setEditingDef(prev => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), url: e.target.value } } }))}
                      placeholder="https://api.example.com/endpoint" />
                  </div>
                </>
              )}
              {editingDef.inner_step?.step_type === 'email' && (
                <>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.to')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.to || ''}
                      onChange={(e) => setEditingDef(prev => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), to: e.target.value } } }))}
                      placeholder="recipient@example.com" />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.subject')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.subject || ''}
                      onChange={(e) => setEditingDef(prev => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), subject: e.target.value } } }))} />
                  </div>
                </>
              )}
              {editingDef.inner_step?.step_type === 'database_query' && (
                <>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.table')}</label>
                    <input className="form-input" type="text" value={editingDef.inner_step?.definition?.table || ''}
                      onChange={(e) => setEditingDef(prev => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), table: e.target.value } } }))}
                      placeholder="incidents" />
                  </div>
                  <div className="form-group">
                    <label className="form-label">{t('workflowDesigner.queryType')}</label>
                    <select className="form-select" value={editingDef.inner_step?.definition?.type || 'select'}
                      onChange={(e) => setEditingDef(prev => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), type: e.target.value } } }))}>
                      <option>select</option><option>insert</option><option>update</option><option>delete</option><option>upsert</option>
                    </select>
                  </div>
                </>
              )}
              {editingDef.inner_step?.step_type === 'webhook' && (
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.webhookUrl')}</label>
                  <input className="form-input" type="text" value={editingDef.inner_step?.definition?.url || ''}
                    onChange={(e) => setEditingDef(prev => ({ ...prev, inner_step: { ...(prev.inner_step || {}), definition: { ...(prev.inner_step?.definition || {}), url: e.target.value } } }))}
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
                        onChange={(q) => {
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
                    const selectedType = cmdbTypes?.find(ty => ty.id === val)
                    handleUpdateStepField('ci_type_name', selectedType?.name || '')
                  }}>
                  <option value="">{t('workflowDesigner.selectCiType')}</option>
                  {cmdbTypes?.map(ty => (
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
                      {(cmdbTypes?.find(ty => ty.id === editingDef.ci_type_id)?.field_schema || []).map((fs: any) => (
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
                  {cmdbTypes?.map(ty => (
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
                        {(cmdbTypes?.find(ty => ty.id === editingDef.ci_type_id)?.field_schema || []).map((fs: any) => (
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
                     const f = forms?.find(fm => fm.id === fid)
                     handleUpdateStepField('form_id', fid)
                     handleUpdateStepField('form_name', f?.name || '')
                   }}>
                   <option value="">{t('workflowDesigner.selectFormDash')}</option>
                   {(forms || []).map((f) => (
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

  const renderStartConfig = () => {
    if (!showStartConfig) return null
    const steps = draftSteps
    return (
      <div style={{
        position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
        background: 'rgba(0,0,0,0.4)', display: 'flex',
        alignItems: 'center', justifyContent: 'center', zIndex: 1000
      }} onClick={() => setShowStartConfig(false)}>
        <div ref={startConfigDialogRef} className="card" style={{
          maxWidth: '500px', width: '90%',
          border: '2px solid #27ae60', padding: '1.5rem'
        }} onClick={(e) => e.stopPropagation()}>
          <h3 className="card-title" style={{ margin: '0 0 0.5rem 0' }}>{t('workflowDesigner.startNodeOutputs')}</h3>
          <p style={{ color: '#666', fontSize: '0.85rem', marginBottom: '0.75rem' }}>
            {t('workflowDesigner.startNodeHint')}
          </p>
          {steps.length === 0 && (
            <div className="error">{t('workflowDesigner.addStepFirst')}</div>
          )}
          {steps.map((s: any) => (
            <label key={s.id} style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', padding: '0.4rem 0', cursor: 'pointer' }}>
              <input type="checkbox"
                checked={startStepIds.includes(s.id)}
                onChange={(e) => {
                  if (e.target.checked) {
                    setStartStepIds(prev => [...prev, s.id])
                  } else {
                    setStartStepIds(prev => prev.filter(id => id !== s.id))
                  }
                }} />
              <span>[{s.id}] {s.title || s.step_type}{s.definition?.name ? ` - ${s.definition.name}` : ''}</span>
            </label>
          ))}
          <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1rem' }}>
            <button className="btn btn-success" onClick={handleSaveStartConfig}>
              {t('workflowDesigner.save')}
            </button>
            <button className="btn btn-secondary" onClick={() => setShowStartConfig(false)}>
              {t('workflowDesigner.cancel')}
            </button>
          </div>
          <small style={{ display: 'block', marginTop: '0.5rem', color: '#7f8c8d' }}>
            {t('workflowDesigner.startStagedHint')}
          </small>
        </div>
      </div>
    )
  }

  if (isLoading && !readOnly) {
    return <div className="loading">{t('workflowDesigner.loadingWorkflow')}</div>
  }

  // Run inspector header
  const renderInspectorHeader = () => {
    if (!readOnly || !inspectorData) return null
    const run = inspectorData.run
    const wf = inspectorData.workflow
    const statusBadge = run.status === 'completed' ? 'success' :
      run.status === 'failed' ? 'danger' :
      run.status === 'running' ? 'info' :
      run.status === 'waiting' ? 'warning' : 'secondary'

    return (
      <div className="card-header">
        <div>
          <h2>{t('workflowDesigner.runInspector', { id: run.id, name: wf?.name || t('workflowDesigner.deletedWorkflow') })}</h2>
          <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>
            {t('workflowDesigner.runInspectorHint')}
          </p>
        </div>
        <div style={{ display: 'flex', gap: '1rem', alignItems: 'center' }}>
          <span className={`badge badge-${statusBadge}`} style={{ fontSize: '0.9rem' }}>{run.status}</span>
          <button className="btn btn-secondary" onClick={() => navigate(-1)}>{t('workflowDesigner.backArrow')}</button>
        </div>
      </div>
    )
  }

  return (
    <ReactFlowProvider>
      <div>
        {renderInspectorHeader()}

        {!readOnly && (
          <div className="card-header">
            <div>
              <h2>{t('workflowDesigner.designWorkflow', { name: (workflow as any)?.name || t('workflowDesigner.loading') })}</h2>
              <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>
                {t('workflowDesigner.designHint')}
              </p>
              {isDirty && !saving && (
                <p style={{ color: '#b9770e', marginTop: '0.25rem', fontSize: '0.85rem' }}>
                  {t('workflowDesigner.unsavedHint')}
                </p>
              )}
            </div>
            <div style={{ display: 'flex', gap: '1rem', alignItems: 'center' }}>
              <button
                className="btn btn-secondary"
                onClick={handleUndo}
                disabled={historyCounts.undo === 0}
                title={t('workflowDesigner.undoTitle')}
              >
                ↶ {t('workflowDesigner.undo')}
              </button>
              <button
                className="btn btn-secondary"
                onClick={handleRedo}
                disabled={historyCounts.redo === 0}
                title={t('workflowDesigner.redoTitle')}
              >
                ↷ {t('workflowDesigner.redo')}
              </button>
              <button className="btn btn-primary" onClick={() => setShowAddStep(!showAddStep)}>
                {t('workflowDesigner.addStep')}
              </button>
              <button className="btn btn-info" onClick={() => setShowMyNodesPanel(!showMyNodesPanel)}>
                {showMyNodesPanel ? t('workflowDesigner.hideNodesButton') : t('workflowDesigner.myNodesButton')}
              </button>
              <button className="btn btn-success" onClick={handleSave} disabled={saving || !isDirty}>
                {saving ? t('workflowDesigner.saving') : t('workflowDesigner.saveWorkflow')}
              </button>
              <button className="btn btn-secondary" onClick={handleCancel}>
                {isDirty ? t('workflowDesigner.cancel') : t('workflowDesigner.back')}
              </button>
            </div>
          </div>
        )}

      {!readOnly && (
        <>
          {saveError && <div className="error" style={{ marginBottom: '0.5rem' }}>{saveError}</div>}
          {savedMessage && <div className="success" style={{ marginBottom: '0.5rem' }}>{savedMessage}</div>}

          {showAddStep && (
        <div className="card">
          <h3 className="card-title">{t('workflowDesigner.addNewStep')}</h3>

          {aiError && <div className="error" style={{ marginBottom: '0.5rem' }}>{aiError}</div>}

          <div style={{ marginBottom: '1rem', padding: '0.75rem', background: '#fef9e7', borderRadius: '6px', border: '1px solid #f9e79f' }}>
            <label className="form-label">{t('workflowDesigner.aiStepGenerator')}</label>
            <div style={{ display: 'flex', gap: '0.5rem' }}>
              <input className="form-input" type="text" value={aiPrompt}
                onChange={(e) => setAiPrompt(e.target.value)}
                placeholder={t('workflowDesigner.aiStepPlaceholder')}
                style={{ flex: 1 }} />
              <button className="btn btn-warning" onClick={handleAiGenerate} disabled={aiLoading || !aiPrompt.trim()}>
                {aiLoading ? t('workflowDesigner.generating') : t('workflowDesigner.aiAssist')}
              </button>
            </div>
          </div>

          <p style={{ color: '#666', marginBottom: '0.75rem' }}>{t('workflowDesigner.orChooseStepType')}</p>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: '0.75rem' }}>
            <button className="btn btn-primary" onClick={() => handleAddStep('api_call', { method: 'GET', url: '' })}>
              🌐 {t('workflowDesigner.nodeApiCall')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('database_query', { type: 'select', table: '' })}>
              🗄️ {t('workflowDesigner.databaseQueryOption')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('email', { to: '', subject: '', body: '' })}>
              📧 {t('workflowDesigner.nodeEmail')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('condition', { routes: [{ expression: '', target_step_id: null }], default_target_step_id: null })}>
              ❓ {t('workflowDesigner.nodeCondition')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('form', { form_id: null })}>
              📝 {t('workflowDesigner.nodeForm')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('delay', { seconds: 0 })}>
              ⏱ {t('workflowDesigner.nodeDelay')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('human_task', { assigned_to_user_id: null, form_id: null })}>
              👤 {t('workflowDesigner.nodeHumanTask')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('approval', { assigned_to_user_id: null, form_id: null })}>
              ✅ {t('workflowDesigner.nodeApproval')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('webhook', { url: '' })}>
              🔗 {t('workflowDesigner.nodeWebhook')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('custom_code', { code: '' })}>
              💻 {t('workflowDesigner.nodeCustomCode')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('calculation', { expression: '' })}>
              🧮 {t('workflowDesigner.nodeCalculation')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('report', { report_type: 'sql_query', title: '', sql_query: '', sql_limit: 100 })}>
              📊 {t('workflowDesigner.nodeReport')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('cmdb_lookup', { ci_type_id: null, lookup_fields: [], output_var: 'cmdb_result', match_mode: 'first' })}
              style={{ background: '#00695c' }}>
              🔍 {t('workflowDesigner.nodeCmdbLookup')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('cmdb_update', { ci_id: '', updates: {}, status: null, name: null })}
              style={{ background: '#2e7d32' }}>
              ✏️ {t('workflowDesigner.nodeCmdbUpdate')}
            </button>
            <button className="btn btn-primary" onClick={() => handleAddStep('transform', { operations: [] })}
              style={{ background: '#ff8f00' }}>
              🗂️ {t('workflowDesigner.nodeTransform')}
            </button>

             <button className="btn btn-primary" onClick={() => handleAddStep('loop', {
               collection_source: 'explicit', collection: [],
               inner_step: { step_type: 'custom_code', definition: { code: "output['result'] = input_data['item']" } },
             })} style={{ background: '#4527a0' }}>
               🔁 {t('workflowDesigner.nodeLoop')}
             </button>
              <button className="btn btn-primary" onClick={() => handleAddStep('join', { sources: [], output_key: 'joined', missing: 'error' })}
                style={{ background: '#0277bd' }}>
                🧬 {t('workflowDesigner.nodeJoin')}
              </button>
              <button className="btn btn-primary" onClick={() => handleAddStep('sub_workflow', { workflow_id: null, input_data: {}, execution_mode: 'sync', timeout_seconds: 300 })}
                style={{ background: '#6a1b9a' }}>
                🔗 {t('workflowDesigner.nodeSubWorkflow')}
              </button>
              <button className="btn btn-primary" onClick={() => handleAddStep('try_catch', {
                try_steps: [
                  { step_type: 'custom_code', definition: { code: "output['result'] = input_data.get('value', 0)" } },
                ],
                catch_steps: [
                  { step_type: 'custom_code', definition: { code: "output['error'] = input_data.get('error')" } },
                ],
                error_filter: null,
                compensate_try_steps: true,
              })} style={{ background: '#c62828' }}>
                🛡️ {t('workflowDesigner.nodeTryCatch')}
              </button>
              <button className="btn btn-primary" onClick={() => handleAddStep('readonly_form', { form_id: null, title: 'Read-only Form' })}
                style={{ background: '#00695c' }}>
                📄 {t('workflowDesigner.nodeReadonlyForm')}
              </button>          </div>
        </div>
        )}
      </>
    )}

      <CanvasFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={readOnly ? () => {} : handleNodesChange}
        onNodeDragStop={readOnly ? () => {} : handleNodeDragStop}
        onNodeClick={(_, node) => handleNodeClick(node.id, node.data)}
        onNodesInitialized={(instance) => { reactFlowInstance.current = instance }}
      />

      {!readOnly && renderStepEditor()}
      {!readOnly && renderStartConfig()}
      {readOnly && renderInstanceDetailPanel()}

      {/* My Nodes Library Panel — edit mode only */}
      {!readOnly && showMyNodesPanel && (
        <div className="card" style={{ marginTop: '1rem' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.75rem' }}>
            <h3 className="card-title" style={{ margin: 0 }}>{t('workflowDesigner.myNodesLibrary')}</h3>
            <button className="btn btn-sm btn-secondary" onClick={() => setShowMyNodesPanel(false)}>✕ {t('workflowDesigner.close')}</button>
          </div>
          <p style={{ color: '#666', fontSize: '0.85rem', marginBottom: '1rem' }}>
            {t('workflowDesigner.myNodesPanelHint')}
          </p>
          <MyNodesList onSelect={handleInsertMyNode} />
        </div>
      )}

      {/* Save Node Modal (My Nodes or Marketplace) — edit mode only */}
      {!readOnly && showSaveNodeModal && (
        <div
          style={{
            position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
            backgroundColor: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center', justifyContent: 'center',
            zIndex: 1100
          }}
          onClick={() => setShowSaveNodeModal(null)}
        >
          <div
            ref={saveNodeDialogRef}
            className="card"
            style={{ maxWidth: '500px', width: '90%', maxHeight: '85vh', overflow: 'auto' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1rem' }}>
              <h3 className="card-title" style={{ margin: 0 }}>
                {showSaveNodeModal === 'marketplace' ? t('workflowDesigner.publishNodeTitle') : t('workflowDesigner.saveToMyNodes')}
              </h3>
              <button onClick={() => setShowSaveNodeModal(null)} style={{ background: 'none', border: 'none', fontSize: '1.5rem', cursor: 'pointer', color: '#999' }}>&times;</button>
            </div>

            {saveNodeSuccess && (
              <div style={{ padding: '0.75rem', background: '#f0fff4', borderRadius: '6px', marginBottom: '1rem', color: '#27ae60' }}>
                {showSaveNodeModal === 'marketplace' ? t('workflowDesigner.nodePublished') : t('workflowDesigner.nodeSaved')}
              </div>
            )}

            {saveNodeError && (
              <div style={{ padding: '0.75rem', background: '#fdf2f2', borderRadius: '6px', marginBottom: '1rem', color: '#e74c3c' }}>
                {saveNodeError}
              </div>
            )}

            {!saveNodeSuccess && (
              <>
                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.title')}</label>
                  <input
                    className="form-input"
                    type="text"
                    value={saveNodeForm.title}
                    onChange={(e) => setSaveNodeForm({ ...saveNodeForm, title: e.target.value })}
                    placeholder={t('workflowDesigner.nodeDisplayName')}
                  />
                </div>

                <div className="form-group">
                  <label className="form-label">{t('workflowDesigner.description')}</label>
                  <textarea
                    className="form-textarea"
                    rows={2}
                    value={saveNodeForm.description}
                    onChange={(e) => setSaveNodeForm({ ...saveNodeForm, description: e.target.value })}
                    placeholder={t('workflowDesigner.nodeDescPlaceholder')}
                  />
                </div>

                {showSaveNodeModal === 'marketplace' && (
                  <>
                    <div className="form-group">
                      <label className="form-label">{t('workflowDesigner.marketplaceName')}</label>
                      <input
                        className="form-input"
                        type="text"
                        value={saveNodeForm.name}
                        onChange={(e) => setSaveNodeForm({ ...saveNodeForm, name: e.target.value })}
                        placeholder={t('workflowDesigner.publicListingName')}
                      />
                    </div>

                    <div className="form-group">
                      <label className="form-label">{t('workflowDesigner.category')}</label>
                      <select
                        className="form-select"
                        value={saveNodeForm.category}
                        onChange={(e) => setSaveNodeForm({ ...saveNodeForm, category: e.target.value })}
                      >
                        <option value="Data / ETL">Data / ETL</option>
                        <option value="Notifications">Notifications</option>
                        <option value="Approvals & Tasks">Approvals & Tasks</option>
                        <option value="Reporting">Reporting</option>
                        <option value="Integrations">Integrations</option>
                        <option value="Schedules & Maintenance">Schedules & Maintenance</option>
                        <option value="Onboarding">Onboarding</option>
                        <option value="General">General</option>
                      </select>
                    </div>

                    <div className="form-group">
                      <label className="form-label">{t('workflowDesigner.tagsLabel')}</label>
                      <input
                        className="form-input"
                        type="text"
                        value={saveNodeForm.tags}
                        onChange={(e) => setSaveNodeForm({ ...saveNodeForm, tags: e.target.value })}
                        placeholder={t('workflowDesigner.tagsPlaceholder')}
                      />
                    </div>
                  </>
                )}

                <div style={{ display: 'flex', gap: '0.5rem', marginTop: '1.5rem' }}>
                  <button
                    className="btn btn-success"
                    onClick={showSaveNodeModal === 'marketplace' ? handleSaveToMarketplace : handleSaveToMyNodes}
                  >
                    {showSaveNodeModal === 'marketplace' ? t('workflowDesigner.publishToMarketplace') : t('workflowDesigner.saveToMyNodes')}
                  </button>
                  <button className="btn btn-secondary" onClick={() => setShowSaveNodeModal(null)}>{t('workflowDesigner.cancel')}</button>
                </div>
              </>
            )}

            {saveNodeSuccess && (
              <button className="btn btn-secondary" onClick={() => setShowSaveNodeModal(null)}>{t('workflowDesigner.close')}</button>
            )}
          </div>
        </div>
      )}
      </div>
    </ReactFlowProvider>
  )
}
