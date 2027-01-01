import { describe, it, expect } from 'vitest'
import { isWorkflowPackageFile, WORKFLOW_PACKAGE_ACCEPT } from './workflowFiles'

describe('workflow package file helpers', () => {
  it('accepts XML, JSON and YAML files', () => {
    expect(isWorkflowPackageFile('workflow.xml')).toBe(true)
    expect(isWorkflowPackageFile('workflow.json')).toBe(true)
    expect(isWorkflowPackageFile('workflow.yaml')).toBe(true)
    expect(isWorkflowPackageFile('WORKFLOW.YML')).toBe(true)
    expect(WORKFLOW_PACKAGE_ACCEPT).toBe('.xml,.json,.yaml,.yml')
  })

  it('rejects other files', () => {
    expect(isWorkflowPackageFile('notes.txt')).toBe(false)
    expect(isWorkflowPackageFile('workflow.toml')).toBe(false)
    expect(isWorkflowPackageFile('')).toBe(false)
  })
})
