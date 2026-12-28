import React, { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { adminApi } from '../services/api'
import axios from 'axios'
import { useTranslation } from '../i18n'

interface FormUploadRow {
  id: number
  original_name: string
  stored_name: string
  content_type: string
  size_bytes: number
  uploaded_by: number | null
  uploader_username: string | null
  created_at: string
}

const formatSize = (bytes: number) => {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export const UploadsAdmin: React.FC = () => {
  const { t } = useTranslation()
  const [q, setQ] = useState('')
  const [search, setSearch] = useState('')

  const { data, isLoading } = useQuery({
    queryKey: ['admin-form-uploads', search],
    queryFn: async () => {
      const response = await adminApi.listFormUploads({ q: search, limit: 500 })
      return response.data as { total: number; items: FormUploadRow[] }
    }
  })

  const items = useMemo(() => data?.items || [], [data])

  const downloadFile = async (storedName: string) => {
    try {
      const token = localStorage.getItem('token')
      const res = await axios.get(`/api/forms/download/${encodeURIComponent(storedName)}`, {
        headers: { Authorization: `Bearer ${token}` },
        responseType: 'blob'
      })
      const url = window.URL.createObjectURL(new Blob([res.data]))
      const a = document.createElement('a')
      a.href = url
      const contentDisposition = res.headers['content-disposition'] || ''
      const match = contentDisposition.match(/filename="?([^";]+)"?/)
      a.download = match ? match[1] : storedName
      document.body.appendChild(a)
      a.click()
      a.remove()
      window.URL.revokeObjectURL(url)
    } catch (err: any) {
      alert(err.response?.data?.detail || t('uploads.downloadFailed'))
    }
  }

  return (
    <div className="page-container">
      <h2>{t('uploads.title')}</h2>
      <p style={{ color: '#7f8c8d', marginTop: '0.5rem' }}>
        {t('uploads.subtitle', { count: data?.total ?? 0 })}
      </p>

      <form
        style={{ margin: '1rem 0', display: 'flex', gap: '0.5rem' }}
        onSubmit={(e) => { e.preventDefault(); setSearch(q) }}
      >
        <input
          className="form-input"
          style={{ maxWidth: '300px' }}
          placeholder={t('uploads.searchPlaceholder')}
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <button type="submit" className="btn btn-primary">{t('uploads.search')}</button>
        {search && (
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => { setQ(''); setSearch('') }}
          >
            {t('uploads.clear')}
          </button>
        )}
      </form>

      {isLoading ? (
        <p>{t('uploads.loading')}</p>
      ) : items.length === 0 ? (
        <p style={{ color: '#7f8c8d' }}>{t('uploads.empty')}</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>{t('uploads.colFile')}</th>
              <th>{t('uploads.colSize')}</th>
              <th>{t('uploads.colType')}</th>
              <th>{t('uploads.colUploadedBy')}</th>
              <th>{t('uploads.colUploadedAt')}</th>
              <th>{t('uploads.colDownload')}</th>
            </tr>
          </thead>
          <tbody>
            {items.map((file) => (
              <tr key={file.id}>
                <td>{file.original_name}</td>
                <td>{formatSize(file.size_bytes)}</td>
                <td>{file.content_type || '-'}</td>
                <td>{file.uploader_username || `#${file.uploaded_by}`}</td>
                <td>{file.created_at ? new Date(file.created_at).toLocaleString() : '-'}</td>
                <td>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={() => downloadFile(file.stored_name)}
                  >
                    {t('uploads.download')}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  )
}
