/**
 * CI Dependency Graph Page — visualizes relationships for a specific CI item.
 */
import React from 'react'
import { useParams, Link } from 'react-router-dom'
import CIDependencyGraph from '../components/CIDependencyGraph'
import { useTranslation } from '../i18n'

export const CIDependencyGraphPage: React.FC = () => {
  const { t } = useTranslation()
  const { id } = useParams<{ id: string }>()
  const itemId = parseInt(id!)

  if (!itemId) {
    return <div className="error">{t('ciDepGraph.invalidId')}</div>
  }

  return (
    <div style={{ padding: '1.5rem' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '1.5rem' }}>
        <h2 style={{ margin: 0 }}>{t('ciDepGraph.title')}</h2>
        <Link to={`/cmdb/items/${itemId}`} className="btn btn-secondary">{t('ciDepGraph.backToItem')}</Link>
      </div>
      
      <div style={{ marginBottom: '1rem', color: '#666' }}>
        {t('ciDepGraph.description')}
      </div>

      <CIDependencyGraph itemId={itemId} depth={2} />
    </div>
  )
}
