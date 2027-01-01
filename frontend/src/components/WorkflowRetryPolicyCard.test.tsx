import React from 'react'
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { I18nProvider } from '../i18n'
import { WorkflowRetryPolicyCard } from './WorkflowRetryPolicyCard'

const updateMock = vi.fn()
vi.mock('../services/api', () => ({
  workflowApi: {
    update: (...args: any[]) => updateMock(...args),
  },
}))

describe('WorkflowRetryPolicyCard', () => {
  beforeEach(() => {
    updateMock.mockReset()
  })

  it('loads the saved policy and saves normalized values', async () => {
    updateMock.mockResolvedValue({ data: {} })
    const onSaved = vi.fn()
    render(
      <I18nProvider>
        <WorkflowRetryPolicyCard
          workflowId={7}
          config={{ start_step_ids: [1], retry_policy: { max_retries: 2, delay_seconds: 30 } }}
          onSaved={onSaved}
        />
      </I18nProvider>,
    )
    expect((screen.getByLabelText('Max automatic retries') as HTMLInputElement).value).toBe('2')
    expect((screen.getByLabelText('Delay before retry (seconds)') as HTMLInputElement).value).toBe('30')

    fireEvent.change(screen.getByLabelText('Max automatic retries'), { target: { value: '3' } })
    fireEvent.change(screen.getByLabelText('Delay before retry (seconds)'), { target: { value: '60' } })
    fireEvent.change(screen.getByLabelText('Backoff multiplier'), { target: { value: '2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() => expect(updateMock).toHaveBeenCalledWith(7, {
      config: {
        start_step_ids: [1],
        retry_policy: {
          enabled: true,
          max_retries: 3,
          delay_seconds: 60,
          backoff_multiplier: 2,
        },
      },
    }))
    expect(await screen.findByText('Automatic retry policy saved.')).toBeTruthy()
    expect(onSaved).toHaveBeenCalled()
  })

  it('rejects an out-of-range retry count and shows API errors', async () => {
    updateMock.mockRejectedValue({ response: { data: { detail: 'Workflow not found' } } })
    render(
      <I18nProvider>
        <WorkflowRetryPolicyCard workflowId={7} config={{}} />
      </I18nProvider>,
    )
    fireEvent.change(screen.getByLabelText('Max automatic retries'), { target: { value: '11' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Enter a retry count from 0 to 10.')).toBeTruthy()
    expect(updateMock).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText('Max automatic retries'), { target: { value: '1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Workflow not found')).toBeTruthy()
  })
})
