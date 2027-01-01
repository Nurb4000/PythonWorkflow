/** Accepted workflow import file extensions (XML, JSON and Git-friendly YAML). */
export const WORKFLOW_PACKAGE_ACCEPT = '.xml,.json,.yaml,.yml'

export function isWorkflowPackageFile(name: string): boolean {
  const lower = (name || '').toLowerCase()
  return (
    lower.endsWith('.xml') ||
    lower.endsWith('.json') ||
    lower.endsWith('.yaml') ||
    lower.endsWith('.yml')
  )
}
