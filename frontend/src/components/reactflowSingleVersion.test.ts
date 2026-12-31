import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

// Second review, frontend finding #3: only one React Flow package should ship.
// Both older graph components use @xyflow/react v12; the v11 `reactflow`
// package is removed from package.json and the lock file.
const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

function sourceFiles(dir: string): string[] {
  const out: string[] = []
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) out.push(...sourceFiles(full))
    else if (/\.(ts|tsx)$/.test(entry.name) && !entry.name.endsWith('.test.ts') && !entry.name.endsWith('.test.tsx')) out.push(full)
  }
  return out
}

describe('single React Flow version', () => {
  it('does not depend on the old reactflow v11 package', () => {
    const pkg = JSON.parse(fs.readFileSync(path.join(frontendRoot, 'package.json'), 'utf8'))
    expect(pkg.dependencies.reactflow).toBeUndefined()
    expect(pkg.dependencies['@xyflow/react']).toBeTruthy()
  })

  it('has no source imports from reactflow', () => {
    const offenders = sourceFiles(path.join(frontendRoot, 'src'))
      .filter((file) => /from\s+['"]reactflow['"]|require\(['"]reactflow['"]\)/.test(fs.readFileSync(file, 'utf8')))
      .map((file) => path.relative(frontendRoot, file))
    expect(offenders).toEqual([])
  })

  it('migrated both graph components to @xyflow/react', () => {
    for (const rel of ['src/components/CIDependencyGraph.tsx', 'src/pages/CMDBRelationshipGraph.tsx']) {
      const text = fs.readFileSync(path.join(frontendRoot, rel), 'utf8')
      expect(text).toContain("from '@xyflow/react'")
      expect(text).toContain("import '@xyflow/react/dist/style.css'")
    }
  })

  it('does not list reactflow in the Vite manual chunks', () => {
    const vite = fs.readFileSync(path.join(frontendRoot, 'vite.config.ts'), 'utf8')
    expect(vite).not.toContain("'@xyflow/react', 'reactflow'")
  })
})
