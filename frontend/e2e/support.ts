import { mkdirSync } from 'node:fs'
import AxeBuilder from '@axe-core/playwright'
import { expect, type Page } from '@playwright/test'

export const OPERATOR = {
  username: process.env.E2E_OPERATOR ?? 'operador',
  password: process.env.E2E_OPERATOR_PASSWORD ?? 'operador-demo',
}
export const READER = {
  username: process.env.E2E_READER ?? 'leitura',
  password: process.env.E2E_READER_PASSWORD ?? 'leitura-demo',
}

export async function login(page: Page, user: { username: string; password: string }) {
  await page.goto('/')
  await page.getByLabel('Usuário').fill(user.username)
  await page.getByLabel('Senha').fill(user.password)
  await page.getByRole('button', { name: 'Entrar' }).click()
  await expect(page.getByRole('heading', { name: 'Visão geral' })).toBeVisible()
}

export async function goTo(page: Page, name: string) {
  await page.getByRole('navigation', { name: 'Principal' }).getByRole('link', { name }).click()
  await expect(page.getByRole('heading', { level: 1, name })).toBeVisible()
}

/** Regras WCAG A e AA do axe: contraste, rótulos, papéis e ordem de títulos. */
export async function expectAccessible(page: Page) {
  await expect(page.getByRole('status', { name: 'Carregando' })).toHaveCount(0)
  const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze()
  const summary = violations.map((item) => `${item.id}: ${item.nodes.map((node) => node.target).join(' | ')}`)
  expect(summary).toEqual([])
}

/** Captura para a documentação, só com SCREENSHOTS=<pasta>. */
export async function capture(page: Page, name: string) {
  const folder = process.env.SCREENSHOTS
  if (!folder) return
  mkdirSync(folder, { recursive: true })
  // A janela cresce até o tamanho da página: em fullPage, o menu lateral seria cortado no meio.
  const view = page.viewportSize()!
  const height = await page.evaluate(() => document.documentElement.scrollHeight)
  await page.setViewportSize({ ...view, height: Math.max(height, view.height) })
  await page.screenshot({
    path: `${folder}/${name}.png`,
    animations: 'disabled',
    // O aviso de incidente novo só aparece na captura que fala dele.
    style: name === 'monitoramento' ? '' : '.MuiSnackbar-root { display: none }',
  })
  await page.setViewportSize(view)
}
