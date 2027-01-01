import React from 'react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { I18nProvider } from '../i18n'
import { WorkflowVersionCompare } from './WorkflowVersionCompare'

const compareMock = vi.fn()
vi.mock('../services/api', () => ({
  workflowApi: {
    compareVersions: (...args: any[]) => compareMock(...args),
  },
}))

const versions = [
  { id: 11, version_number: 2, label: 'second' },
  { id: 10, version_number: 1, label: 'first' },
]

const sampleResult = {
  workflow_id: 5,
  from_version: { id: 10, version_number: 1, label: 'first' },
  to_version: { id: 11, version_number: 2, label: 'second' },
  field_changes: [{ path: 'name', kind: 'changed', before: 'Old', after: 'New' }],
  steps: [
    {
      index: 0,
      status: 'changed',
      title: 'Wait',
      step_type: 'delay',
      changes: [{ path: 'definition.seconds', kind: 'changed', before: 5, after: 10 }],
    },
    { index: 1, status: 'added', title: 'Approve', step_type: 'approval', changes: [] },
  ],
  summary: {
    identical: false,
    fields_changed: 1,
    steps_added: 1,
    steps_removed: 0,
    steps_changed: 1,
    steps_unchanged: 0,
    steps_total: 2,
  },
}

describe('WorkflowVersionCompare', () => {
  beforeEach(() => {
    compareMock.mockReset()
  })

  it('defaults to oldest and newest versions and shows the diff', async () => {
    compareMock.mockResolvedValue({ data: sampleResult })
    render(
      <I18nProvider>
        <WorkflowVersionCompare workflowId={5} versions={versions} />
      </I18nProvider>,
    )

    const from = screen.getByLabelText('From') as HTMLSelectElement
    const to = screen.getByLabelText('To') as HTMLSelectElement
    await waitFor(() => expect(from.value).toBe('10'))
    expect(to.value).toBe('11')

    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    await waitFor(() => expect(compareMock).toHaveBeenCalledWith(5, 10, 11))
    expect(await screen.findByText(/1 field changes, 1 steps changed, 1 added/)).toBeTruthy()
    expect(screen.getByText('definition.seconds')).toBeTruthy()
    expect(screen.getByText('Approve')).toBeTruthy()
  })

  it('shows an error when the API fails', async () => {
    compareMock.mockRejectedValue({ response: { data: { detail: 'Version not found' } } })
    render(
      <I18nProvider>
        <WorkflowVersionCompare workflowId={5} versions={versions} />
      </I18nProvider>,
    )
    await waitFor(() => expect((screen.getByLabelText('From') as HTMLSelectElement).value).toBe('10'))
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    expect(await screen.findByText('Version not found')).toBeTruthy()
  })
})
