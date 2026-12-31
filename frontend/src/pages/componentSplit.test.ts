import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

// Second review, frontend finding #13: keep the largest page components split.
// The designer and settings pages delegate their heavy panels to child modules.
const frontendRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

function read(rel: string): string {
  return fs.readFileSync(path.join(frontendRoot, rel), 'utf8')
}

function lineCount(rel: string): number {
  return read(rel).split(/\r?\n/).length
}

describe('largest page components stay split', () => {
  it('keeps WorkflowDesigner and SettingsPage below their size limits', () => {
    expect(lineCount('src/pages/WorkflowDesigner.tsx')).toBeLessThanOrEqual(2000)
    expect(lineCount('src/pages/SettingsPage.tsx')).toBeLessThanOrEqual(850)
  })

  it('imports the extracted workflow designer modules', () => {
    const page = read('src/pages/WorkflowDesigner.tsx')
    expect(page).toContain("from './workflowDesigner/designerGraph'")
    expect(page).toContain("from './workflowDesigner/StepEditorPanel'")
    expect(read('src/pages/workflowDesigner/designerGraph.tsx')).toContain('export const CanvasFlow')
    expect(read('src/pages/workflowDesigner/designerGraph.tsx')).toContain('export const MyNodesList')
    expect(read('src/pages/workflowDesigner/StepEditorPanel.tsx')).toContain('export const StepEditorPanel')
  })

  it('imports the extracted settings sections', () => {
    const page = read('src/pages/SettingsPage.tsx')
    expect(page).toContain("from './settings/GeneralSettingsSections'")
    expect(page).toContain("from './settings/AuthSettingsSections'")
    expect(page).toContain("from './settings/SettingsSecretsSection'")
    expect(read('src/pages/settings/SettingsSecretsSection.tsx')).toContain('export const SettingsSecretsSection')
    const general = read('src/pages/settings/GeneralSettingsSections.tsx')
    for (const name of ['SettingsAppearanceSection', 'SettingsEmailSection', 'SettingsBrandingSection', 'SettingsOfferingsBannerSection', 'SettingsMarketplaceCategoriesSection', 'SettingsPriorityMatrixSection', 'SettingsIMAPSection', 'SettingsDemoSection']) {
      expect(general).toContain(`export const ${name}`)
    }
    const auth = read('src/pages/settings/AuthSettingsSections.tsx')
    for (const name of ['SettingsLLMSection', 'SettingsLDAPSection', 'SettingsOIDCSection', 'SettingsSAMLSection']) {
      expect(auth).toContain(`export const ${name}`)
    }
  })

  it('passes every context field the extracted components destructure', () => {
    const names = (block: string) => new Set(Array.from(block.matchAll(/^\s*(\w+),$/gm)).map((m) => m[1]))
    const settingsPage = read('src/pages/SettingsPage.tsx')
    const settingsBlock = settingsPage.match(/const settingsCtx = \{\n([\s\S]*?)\s{2}\}/)
    expect(settingsBlock).toBeTruthy()
    const settingsKeys = names(settingsBlock![1])
    for (const rel of ['src/pages/settings/GeneralSettingsSections.tsx', 'src/pages/settings/AuthSettingsSections.tsx']) {
      for (const m of read(rel).matchAll(/const \{\n([\s\S]*?)\s{2}\} = ctx/g)) {
        for (const name of names(m[1])) expect(settingsKeys.has(name)).toBe(true)
      }
    }
    const stepBlock = settingsPage === '' ? '' : read('src/pages/WorkflowDesigner.tsx').match(/<StepEditorPanel ctx=\{\{\n([\s\S]*?)\s{4}\}\} \/>/)
    expect(stepBlock).toBeTruthy()
    const stepKeys = names(stepBlock![1])
    const stepPanel = read('src/pages/workflowDesigner/StepEditorPanel.tsx')
    const stepDestructure = stepPanel.match(/const \{\n([\s\S]*?)\s{2}\} = ctx/)
    expect(stepDestructure).toBeTruthy()
    for (const name of names(stepDestructure![1])) expect(stepKeys.has(name)).toBe(true)
  })
})
