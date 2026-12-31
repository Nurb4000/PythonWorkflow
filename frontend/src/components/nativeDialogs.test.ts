import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const walk = (dir: string): string[] =>
  fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) return walk(full)
    return /\.(tsx?|jsx?)$/.test(entry.name) && !/\.test\.(tsx?|jsx?)$/.test(entry.name)
      ? [full]
      : []
  })

describe('in-app dialogs guard', () => {
  it('has no native alert() or confirm() calls in app source', () => {
    const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
    const offenders: string[] = []
    for (const file of walk(root)) {
      if (file.endsWith(path.join('components', 'AppDialogs.tsx'))) continue
      const text = fs.readFileSync(file, 'utf8')
      if (/(?<![\w.])(?:window\.)?(?:alert|confirm)\s*\(/.test(text)) {
        offenders.push(path.relative(root, file))
      }
    }
    expect(offenders).toEqual([])
  })
})
