import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import api from '../services/api'
import { I18nProvider } from '../i18n'
import { WhereUsedPage } from './WhereUsedPage'

describe('WhereUsedPage', () => {
  const originalAdapter = api.defaults.adapter
  let calls: Array<{ url: string; method: string; params?: any }> = []

  beforeEach(() => {
    localStorage.setItem('language', 'en')
    calls = []
    api.defaults.adapter = (async (config: any) => {
      const url = String(config.url || '')
      const method = String(config.method || 'get').toLowerCase()
      calls.push({ url, method, params: config.params })
      const ok = (data: any) => ({ data, status: 200, statusText: 'OK', headers: {}, config })
      if (url === '/field-library/') {
        return ok({ items: [{ id: 7, key: 'cost_center', label: 'Cost Center' }], total: 1 })
      }
      if (url === '/admin/where-used/field/7') {
        return ok({
          field_id: 7,
          forms: [{
            type: 'form', id: 1, name: 'Asset Form', field_name: 'cost_center', reference_type: 'field_def_id',
          }],
          ci_types: [{
            type: 'ci_type', id: 2, name: 'Server', field_key: 'cost_center', reference_type: 'field_def_id',
          }],
          total_references: 2,
        })
      }
      if (url === '/field-library/scan/forms') {
        return ok({
          candidates: [{ field_name: 'serial', type: 'string', count: 3, forms: [{ form_id: 1, form_name: 'Asset Form' }] }],
          total: 1,
        })
      }
      if (url === '/field-library/scan/ci-types') {
        return ok({
          candidates: [{ field_key: 'owner', type: 'string', count: 2, ci_types: [{ ci_type_id: 2, ci_type_name: 'Server' }] }],
          total: 1,
        })
      }
      if (url === '/field-library/migration-plan') {
        return ok({
          forms: { total_forms_scanned: 1, candidates: [{ field_name: 'serial', type: 'string', count: 3, forms: [{ form_id: 1, form_name: 'Asset Form' }] }] },
          ci_types: { total_ci_types_scanned: 1, candidates: [{ field_key: 'owner', type: 'string', count: 2, ci_types: [{ ci_type_id: 2, ci_type_name: 'Server' }] }] },
          summary: { total_candidates: 2, recommendation: 'Review candidates and promote to field library' },
        })
      }
      return ok({})
    }) as any
  })

  afterEach(() => {
    api.defaults.adapter = originalAdapter
    localStorage.clear()
  })

  const renderPage = () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return render(
      <QueryClientProvider client={queryClient}>
        <I18nProvider>
          <WhereUsedPage />
        </I18nProvider>
      </QueryClientProvider>
    )
  }

  it('loads field references and runs form, CI type and migration scans', async () => {
    renderPage()
    const select = screen.getByLabelText('Field definition') as HTMLSelectElement
    await screen.findByRole('option', { name: 'Cost Center (cost_center)' })
    fireEvent.change(select, { target: { value: '7' } })
    expect(await screen.findByText('Asset Form')).toBeTruthy()
    expect(screen.getByText('Server')).toBeTruthy()
    expect(screen.getByText('Total references: 2')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Scan forms' }))
    expect(await screen.findByText('serial')).toBeTruthy()
    expect(calls.some((c) => c.url === '/field-library/scan/forms' && c.params?.min_uses === 2)).toBe(true)

    fireEvent.change(screen.getByLabelText('Minimum uses'), { target: { value: '3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Scan CI types' }))
    expect(await screen.findByText('owner')).toBeTruthy()
    expect(calls.some((c) => c.url === '/field-library/scan/ci-types' && c.params?.min_uses === 3)).toBe(true)

    fireEvent.click(screen.getByRole('button', { name: 'Migration plan' }))
    await waitFor(() => {
      expect(screen.getByText('Migration candidates: 2')).toBeTruthy()
    })
    expect(screen.getByText('Review candidates and promote to field library')).toBeTruthy()
  })
})
