import React, { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { workflowApi } from '../services/api'

interface VersionRow {
  id: number
  version_number: number
  label: string
  step_count: number
  created_by: number | null
  created_at: string | null
}

interface VersionDetail extends VersionRow {
  workflow_id: number
  snapshot: Record<string, any>
}

interface WorkflowVersionsProps {
  workflowId: number
  canDevelop: boolean
}

// Snapshot saved by restore() carries its own version metadata; reuse the row shape.
type AnyVersion = VersionRow & { snapshot?: Record<string, any> }

const fmtDate = (v: string | null) =>
  v ? new Date(v).toLocaleString() : 'unknown time'

export const WorkflowVersions: React.FC<WorkflowVersionsProps> = ({ workflowId, canDevelop }) => {
  const queryClient = useQueryClient()
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [confirmRestoreId, setConfirmRestoreId] = useState<number | null>(null)

  const { data: versions, isLoading } = useQuery({
    queryKey: ['workflow-versions', workflowId],
    queryFn: async () => (await workflowApi.listVersions(workflowId)).data as VersionRow[],
  })

  const { data: detail, isLoading: detailLoading } = useQuery({
    queryKey: ['workflow-version-detail', workflowId, selectedId],
    queryFn: async () =>
      (await workflowApi.getVersion(workflowId, selectedId as number))
        .data as VersionDetail,
    enabled: selectedId !== null,
  })

  const restoreMutation = useMutation({
    mutationFn: (versionId: number) => workflowApi.restoreVersion(workflowId, versionId),
    onSuccess: () => {
      alert('Workflow restored to the selected version (saved as a new version).')
      setConfirmRestoreId(null)
      queryClient.invalidateQueries({ queryKey: ['workflow-versions'] })
    },
    onError: (err: any) =>
      alert(err.response?.data?.detail || 'Restore failed'),
  })

  const currentVersion = versions?.find((v) => v.version_number === Math.max(...(versions.map((v) => v.version_number) || [0])))

  return (
    <div className="card">
      <h3 className="card-title">Version History & Restore</h3>
      <p style={{ color: '#7f8c8d', marginTop: '-0.5rem', marginBottom: '1rem' }}>
        Point-in-time snapshots of the workflow definition. Restoring reverts the workflow to an
        earlier snapshot and captures the result as a new version. Requires developer/admin access.
      </p>

      {isLoading ? (
        <p>Loading version history…</p>
      ) : !versions || versions.length === 0 ? (
        <p style={{ color: '#7f8c8d' }}>No version history yet. Versions are created when a workflow is saved.</p>
      ) : (
        <>
          <table className="table">
            <thead>
              <tr>
                <th>Version</th>
                <th>Label</th>
                <th>Steps</th>
                <th>Created By</th>
                <th>Created</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {versions.map((v) => (
                <tr key={v.id} style={v.id === currentVersion?.id ? { background: '#e8f4fd' } : undefined}>
                  <td>
                    <strong>v{v.version_number}</strong>
                    {v.id === currentVersion?.id && (
                      <span className="badge badge-success" style={{ marginLeft: '0.5rem' }}>current</span>
                    )}
                  </td>
                  <td>{v.label || '(no label)'}</td>
                  <td>{v.step_count}</td>
                  <td>{v.created_by ?? 'system'}</td>
                  <td>{fmtDate(v.created_at)}</td>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    <button
                      type="button"
                      className="btn btn-sm btn-secondary"
                      onClick={() => setSelectedId(v.id)}
                    >
                      {selectedId === v.id ? 'Hide snapshot' : 'View snapshot'}
                    </button>
                    {canDevelop && (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        style={{ marginLeft: '0.5rem' }}
                        onClick={() => setConfirmRestoreId(v.id)}
                      >
                        Restore
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          {selectedId !== null && (
            <div style={{ marginTop: '1rem' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <h4 style={{ margin: 0 }}>Snapshot{detailLoading ? '…' : ` v${detail?.version_number}`}</h4>
                <button type="button" className="btn btn-sm btn-secondary" onClick={() => setSelectedId(null)}>Close</button>
              </div>
              {detailLoading ? (
                <p>Loading snapshot…</p>
              ) : detail && (
                <pre style={{ background: '#f4f6f7', padding: '0.75rem', borderRadius: '6px', overflowX: 'auto', maxHeight: '320px', overflowY: 'auto' }}>
                  {JSON.stringify(detail.snapshot, null, 2)}
                </pre>
              )}
            </div>
          )}

          {confirmRestoreId !== null && (
            <div
              style={{
                position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
                background: 'rgba(0,0,0,0.5)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 1000,
              }}
              onClick={() => setConfirmRestoreId(null)}
            >
              <div
                className="card"
                style={{ maxWidth: '440px', width: '90%' }}
                onClick={(e) => e.stopPropagation()}
              >
                <h3 className="card-title">Restore version</h3>
                <p style={{ color: '#566b75' }}>
                  This reverts the workflow to the selected snapshot and saves the result as a new
                  version. The current definition will be replaced. Continue?
                </p>
                <div style={{ display: 'flex', gap: '0.5rem', justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => setConfirmRestoreId(null)}
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger"
                    disabled={restoreMutation.isPending}
                    onClick={() => restoreMutation.mutate(confirmRestoreId)}
                  >
                    {restoreMutation.isPending ? 'Restoring…' : 'Confirm Restore'}
                  </button>
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  )
}
