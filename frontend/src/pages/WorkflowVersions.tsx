import React, { useState } from 'react'
import { alertDialog } from '../components/AppDialogs'
import { useDialogA11y } from '../hooks/useDialogA11y'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { workflowApi } from '../services/api'
import { useTranslation } from '../i18n'
import { listItems } from '../utils/listItems'
import { WorkflowVersionCompare } from '../components/WorkflowVersionCompare'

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

const fmtDate = (v: string | null, fallback: string) =>
  v ? new Date(v).toLocaleString() : fallback

export const WorkflowVersions: React.FC<WorkflowVersionsProps> = ({ workflowId, canDevelop }) => {
  const queryClient = useQueryClient()
  const { t } = useTranslation()
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [confirmRestoreId, setConfirmRestoreId] = useState<number | null>(null)
  const restoreDialogRef = useDialogA11y(() => setConfirmRestoreId(null))

  const { data: versions, isLoading } = useQuery({
    queryKey: ['workflow-versions', workflowId],
    queryFn: async () => listItems<VersionRow>((await workflowApi.listVersions(workflowId)).data),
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
      void alertDialog(t('workflowVersions.restoreSuccess'))
      setConfirmRestoreId(null)
      queryClient.invalidateQueries({ queryKey: ['workflow-versions'] })
    },
    onError: (err: any) =>
      void alertDialog(err.response?.data?.detail || t('workflowVersions.restoreFailed')),
  })

  const currentVersion = versions?.find((v) => v.version_number === Math.max(...(versions.map((v) => v.version_number) || [0])))

  return (
    <div className="card">
      <h3 className="card-title">{t('workflowVersions.title')}</h3>
      <p style={{ color: '#7f8c8d', marginTop: '-0.5rem', marginBottom: '1rem' }}>
        {t('workflowVersions.intro')}
      </p>

      {isLoading ? (
        <p>{t('workflowVersions.loadingHistory')}</p>
      ) : !versions || versions.length === 0 ? (
        <p style={{ color: '#7f8c8d' }}>{t('workflowVersions.noVersions')}</p>
      ) : (
        <>
          <table className="table">
            <thead>
              <tr>
                <th>{t('workflowVersions.version')}</th>
                <th>{t('workflowVersions.label')}</th>
                <th>{t('workflowVersions.steps')}</th>
                <th>{t('workflowVersions.createdBy')}</th>
                <th>{t('workflowVersions.created')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {versions.map((v) => (
                <tr key={v.id} style={v.id === currentVersion?.id ? { background: '#e8f4fd' } : undefined}>
                  <td>
                    <strong>v{v.version_number}</strong>
                    {v.id === currentVersion?.id && (
                      <span className="badge badge-success" style={{ marginLeft: '0.5rem' }}>{t('workflowVersions.current')}</span>
                    )}
                  </td>
                  <td>{v.label || t('workflowVersions.noLabel')}</td>
                  <td>{v.step_count}</td>
                  <td>{v.created_by ?? t('workflowVersions.system')}</td>
                  <td>{fmtDate(v.created_at, t('workflowVersions.unknownTime'))}</td>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    <button
                      type="button"
                      className="btn btn-sm btn-secondary"
                      onClick={() => setSelectedId(v.id)}
                    >
                      {selectedId === v.id ? t('workflowVersions.hideSnapshot') : t('workflowVersions.viewSnapshot')}
                    </button>
                    {canDevelop && (
                      <button
                        type="button"
                        className="btn btn-sm btn-danger"
                        style={{ marginLeft: '0.5rem' }}
                        onClick={() => setConfirmRestoreId(v.id)}
                      >
                        {t('workflowVersions.restore')}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <WorkflowVersionCompare workflowId={workflowId} versions={versions} />

          {selectedId !== null && (
            <div style={{ marginTop: '1rem' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <h4 style={{ margin: 0 }}>{t('workflowVersions.snapshot')}{detailLoading ? '…' : ` v${detail?.version_number}`}</h4>
                <button type="button" className="btn btn-sm btn-secondary" onClick={() => setSelectedId(null)}>{t('workflowVersions.close')}</button>
              </div>
              {detailLoading ? (
                <p>{t('workflowVersions.loadingSnapshot')}</p>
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
                ref={restoreDialogRef}
                className="card"
                style={{ maxWidth: '440px', width: '90%' }}
                onClick={(e) => e.stopPropagation()}
              >
                <h3 className="card-title">{t('workflowVersions.restoreTitle')}</h3>
                <p style={{ color: '#566b75' }}>
                  {t('workflowVersions.restoreBody')}
                </p>
                <div style={{ display: 'flex', gap: '0.5rem', justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => setConfirmRestoreId(null)}
                  >
                    {t('workflowVersions.cancel')}
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger"
                    disabled={restoreMutation.isPending}
                    onClick={() => restoreMutation.mutate(confirmRestoreId)}
                  >
                    {restoreMutation.isPending ? t('workflowVersions.restoring') : t('workflowVersions.confirmRestore')}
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
