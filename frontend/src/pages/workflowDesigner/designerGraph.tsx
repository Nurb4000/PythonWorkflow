import React, { useEffect, useState } from 'react'
import {
  ReactFlow, Background, Controls, MiniMap, Handle, Position, Node, Edge, MarkerType, useUpdateNodeInternals,
} from '@xyflow/react'
import { useTranslation, translate, Locale } from '../../i18n'
import { DateTargetBadge, DateTargetInfo } from '../../components/DateTargetBadge'
import { marketplaceApi } from '../../services/api'
import { listItems } from '../../utils/listItems'

// Translation helper for module-level node renderers (no React hook available).
export const tr = (key: string, vars?: Record<string, string | number>) => {
  let locale: Locale = 'en'
  try {
    const stored = localStorage.getItem('language')
    if (stored === 'de' || stored === 'en') locale = stored
  } catch { /* ignore */ }
  return translate(locale, key, vars)
}

export interface WorkflowStep {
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

export interface Workflow {
  id: number
  name: string
  steps: WorkflowStep[]
}

export interface Form {
  id: number
  name: string
  is_published: boolean
}

export interface UserOption {
  id: number
  username: string
  full_name: string
  email: string
}

export interface GroupOption {
  id: number
  name: string
}

export const stepTypeToNodeType = (stepType: string): string => {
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

export const NODE_WIDTH = 170
export const NODE_HEIGHT = 70

// Run-state overlay colors
export const runStatusColor: Record<string, string> = {
  completed: '#27ae60',
  failed: '#e74c3c',
  running: '#2980b9',
  waiting: '#f39c12',
  skipped: '#95a5a6',
  pending: '#bdc3c7',
  cancelled: '#e67e22',
}

export function getNodeStyle(stepType: string, instanceStatus?: string) {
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

export function nodeLabel(stepType: string, data: any) {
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
export const DateTargetChip = ({ data }: { data: any }) => {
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

export const renderStepNode = (data: any, cfg: { icon: string; title: string; subtitle?: string; style: any }) => {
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

export const nodeTypes = {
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

export const edgeBase = { style: { strokeWidth: 4 }, markerEnd: { type: MarkerType.ArrowClosed } }

// Sentinel value used in a step's connection targets to mean "this path ends here"
export const END_TARGET = -1

// My Nodes Library component — fetches and displays saved node templates
export const MyNodesList: React.FC<{ onSelect: (node: any) => void }> = ({ onSelect }) => {
  const { t } = useTranslation()
  const [nodes, setNodes] = useState<any[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    marketplaceApi.listMyNodes()
      .then(res => setNodes(listItems(res.data)))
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

export const edgeColor = (color: string) => ({
  ...edgeBase,
  style: { ...edgeBase.style, stroke: color },
  markerEnd: { ...edgeBase.markerEnd, color }
})

// React Flow only re-measures node handle positions when a node's dimensions change.
// Handles are absolutely positioned, so adding/removing them (start outputs, step connections)
// leaves the stored handle bounds stale and edges connected to them get dropped.
// We force a handle-bounds refresh whenever a node's connection handles change.
export const CanvasFlow: React.FC<{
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

export interface InspectorData {
  run: any
  steps: any[]
  workflow: { id: number; name: string; environment: string } | null
  graph: { start_step_ids: number[]; steps: any[] }
}

export interface WorkflowDesignerProps {
  readOnly?: boolean
  inspectorData?: InspectorData
  focusStepId?: number
  dateTargets?: DateTargetInfo[]
}
