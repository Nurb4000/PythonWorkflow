import React, { useState, useCallback, useEffect, useRef } from 'react'
import { useModKeyShortcut } from '../hooks/useShortcuts'
import { confirmDialog } from '../components/AppDialogs'
import { StepEditorPanel } from './workflowDesigner/StepEditorPanel'
import { AiWorkflowGenerator } from './workflowDesigner/AiWorkflowGenerator'
import { WorkflowTestingPanel } from './workflowDesigner/WorkflowTestingPanel'
import { lintWorkflow } from './workflowDesigner/workflowLint'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { produce } from 'immer'
import {
  Node,
  Edge,
  ReactFlowProvider
} from '@xyflow/react'
import { workflowApi, authApi, aiApi, dataQueryApi, marketplaceApi, cmdbApi } from '../services/api'
import { QueryBuilder, VisualQuery, TableInfo } from '../components/QueryBuilder'
import { DateTargetBadge, DateTargetInfo } from '../components/DateTargetBadge'
import api from '../services/api'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'
import '@xyflow/react/dist/style.css'


import { tr, WorkflowStep, Form, UserOption, GroupOption, stepTypeToNodeType, edgeBase, END_TARGET, MyNodesList, CanvasFlow, InspectorData, WorkflowDesignerProps } from './workflowDesigner/designerGraph'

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
    // eslint-disable-next-line react-hooks/exhaustive-deps -- undo/redo handlers read current state refs; deps cover the state they snapshot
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
      return listItems<UserOption>(response.data)
    }
  })

  const { data: groups } = useQuery({
    queryKey: ['groups'],
    queryFn: async () => {
      const response = await authApi.listGroups()
      return listItems<GroupOption>(response.data)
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
  const [showTestingPanel, setShowTestingPanel] = useState(false)
  const [showLintPanel, setShowLintPanel] = useState(false)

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
  }, [draftSteps, configDraft, users, groups, dateTargets, readOnly])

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
    // eslint-disable-next-line react-hooks/exhaustive-deps -- focus only when the requested step or node list changes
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
    // eslint-disable-next-line react-hooks/exhaustive-deps -- recordHistory reads the current editor state refs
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

  const handleAiWorkflowGenerated = (steps: any[]) => {
    recordHistory()
    const baseId = -Date.now() - Math.floor(Math.random() * 100000)
    const newSteps: WorkflowStep[] = steps.map((step, index) => ({
      id: baseId - index,
      workflow_id: workflowId,
      step_type: step.step_type,
      definition: { ...(step.definition || {}) },
      position: draftSteps.length + index,
      condition_expr: step.condition_expr || '',
      is_enabled: true,
      title: step.title || '',
      description: step.description || '',
    }))
    for (let i = 0; i < newSteps.length - 1; i++) {
      const current = newSteps[i]
      const nextId = newSteps[i + 1].id
      if (current.step_type === 'condition') {
        const def = { ...(current.definition || {}) }
        def.routes = Array.isArray(def.routes)
          ? def.routes.map((r: any) => ({ ...r, target_step_id: r.target_step_id ?? nextId }))
          : [{ expression: 'True', target_step_id: nextId }]
        if (def.default_target_step_id == null) def.default_target_step_id = nextId
        current.definition = def
      } else {
        current.definition = { ...(current.definition || {}), next_step_ids: [nextId] }
      }
    }
    setDraftSteps(prev => [...prev, ...newSteps])
    setConfigDraft((prev: any) => ({
      ...(prev || {}),
      start_step_ids: [...((prev || {}).start_step_ids || []), newSteps[0].id],
    }))
    setIsDirty(true)
    setShowAddStep(false)
    requestAnimationFrame(() => reactFlowInstance.current?.fitView({ padding: 1.5 }))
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

  // Ctrl/Cmd+S saves the workflow when there are unsaved changes.
  useModKeyShortcut('s', !readOnly && isDirty && !saving, () => {
    void handleSave()
  })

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

  const renderStepEditor = () => (
    <StepEditorPanel ctx={{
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
    }} />
  )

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

  const lintIssues = readOnly
    ? []
    : lintWorkflow({ steps: draftSteps, startStepIds: configDraft?.start_step_ids || [] })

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
              <button className="btn btn-info" onClick={() => setShowTestingPanel(!showTestingPanel)}>
                {t('workflowDesigner.testingButton')}
              </button>
              <button className="btn btn-info" onClick={() => setShowLintPanel(!showLintPanel)}>
                {t('workflowDesigner.lintButton')}{lintIssues.length > 0 ? ` (${lintIssues.length})` : ''}
              </button>
              <button className="btn btn-success" onClick={handleSave} disabled={saving || !isDirty} title={t('workflowDesigner.saveShortcut')}>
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

          <AiWorkflowGenerator onGenerated={handleAiWorkflowGenerated} />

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

      {/* Designer lint panel — edit mode only, live over the unsaved draft */}
      {!readOnly && showLintPanel && (
        <div className="card" style={{ marginTop: '1rem' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '0.5rem' }}>
            <h3 className="card-title" style={{ margin: 0 }}>{t('workflowDesigner.lintTitle')}</h3>
            <button className="btn btn-sm btn-secondary" onClick={() => setShowLintPanel(false)}>✕ {t('common.close')}</button>
          </div>
          <p style={{ color: '#666', fontSize: '0.85rem', marginBottom: '0.75rem' }}>
            {t('workflowDesigner.lintHint')}
          </p>
          {lintIssues.length === 0 ? (
            <p style={{ color: '#27ae60', margin: 0 }}>{t('workflowDesigner.lintClean')}</p>
          ) : (
            <>
              <p style={{ fontSize: '0.85rem', marginBottom: '0.5rem' }}>
                {t('workflowDesigner.lintSummary', {
                  errors: lintIssues.filter((i) => i.severity === 'error').length,
                  warnings: lintIssues.filter((i) => i.severity === 'warning').length,
                })}
              </p>
              <ul style={{ listStyle: 'none', padding: 0, margin: 0 }}>
                {lintIssues.map((issue) => (
                  <li key={issue.id} style={{ padding: '0.35rem 0', borderBottom: '1px solid var(--border, #eee)' }}>
                    <span className={`badge badge-${issue.severity === 'error' ? 'danger' : 'warning'}`}>
                      {issue.severity}
                    </span>{' '}
                    {issue.stepId != null && (
                      <button
                        type="button"
                        onClick={() => handleNodeClick(`step-${issue.stepId}`, null)}
                        style={{ background: 'none', border: 'none', color: '#2980b9', cursor: 'pointer', padding: 0, textDecoration: 'underline', marginRight: '0.35rem' }}
                      >
                        {issue.stepTitle || `#${issue.stepId}`}
                      </button>
                    )}
                    <span>{t(`workflowDesigner.lint.issue.${issue.code}`, issue.params || {})}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}

      {/* Debug and test panel — edit mode only; uses the saved workflow */}
      {!readOnly && showTestingPanel && (
        <WorkflowTestingPanel
          workflowId={workflowId}
          steps={(((workflow as any)?.steps || []) as any[]).map((s: any) => ({
            id: s.id,
            title: s.title,
            step_type: s.step_type,
            position: s.position,
          }))}
        />
      )}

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
