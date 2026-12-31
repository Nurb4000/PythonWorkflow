import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

// Second review, frontend finding #2: requests must go through services/api.ts
// so they get token refresh, X-Tenant-Id and 401 handling. Auth.tsx is the token
// owner and may read the stored token; no other component/page may bypass it.
const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

function sourceFiles(dir: string): string[] {
  const out: string[] = []
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) out.push(...sourceFiles(full))
    else if (/\.(ts|tsx)$/.test(entry.name) && !entry.name.includes('.test.')) out.push(full)
  }
  return out
}

const rel = (file: string) => path.relative(frontendRoot, file).replaceAll('\\', '/')
const tokenOwners = new Set(['src/services/api.ts', 'src/components/Auth.tsx'])

describe('shared API client usage', () => {
  it('has no raw axios imports or fetch calls outside services/api.ts', () => {
    const offenders = sourceFiles(path.join(frontendRoot, 'src'))
      .filter((file) => rel(file) !== 'src/services/api.ts')
      .filter((file) => {
        const text = fs.readFileSync(file, 'utf8')
        return /from\s+['"]axios['"]|require\(['"]axios['"]\)|(^|[^A-Za-z0-9_.])fetch\s*\(/.test(text)
      })
      .map(rel)
    expect(offenders).toEqual([])
  })

  it('does not read the stored token outside the shared client and Auth provider', () => {
    const offenders = sourceFiles(path.join(frontendRoot, 'src'))
      .filter((file) => !tokenOwners.has(rel(file)))
      .filter((file) => /localStorage\.getItem\(['"]token['"]\)/.test(fs.readFileSync(file, 'utf8')))
      .map(rel)
    expect(offenders).toEqual([])
  })
})
