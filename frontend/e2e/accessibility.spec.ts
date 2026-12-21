import { expect, test } from '@playwright/test'
import { OPERATOR, expectAccessible, goTo, login } from './support'

const PAGES = ['Visão geral', 'Monitoramento', 'Anomalias', 'Risco', 'Incidentes']

test('a tela de login é acessível', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('button', { name: 'Entrar' })).toBeVisible()
  await expectAccessible(page)
})

test('todas as páginas são acessíveis no tema escuro', async ({ page }) => {
  await login(page, OPERATOR)
  await page.getByRole('button', { name: 'Usar tema escuro' }).click()
  for (const name of PAGES) {
    await goTo(page, name)
    await expectAccessible(page)
  }
})

test('dá para entrar e navegar só com o teclado', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByLabel('Usuário')).toBeFocused()
  await page.keyboard.type(OPERATOR.username)
  await page.keyboard.press('Tab')
  await page.keyboard.type(OPERATOR.password)
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Visão geral' })).toBeVisible()

  await page.keyboard.press('Tab')
  await expect(page.getByRole('link', { name: 'Pular para o conteúdo' })).toBeFocused()
  await page.keyboard.press('Tab')
  await page.keyboard.press('Tab')
  await expect(page.getByRole('link', { name: 'Monitoramento' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { level: 1, name: 'Monitoramento' })).toBeVisible()
})

test('em tela estreita o menu abre e a página não rola para o lado', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page, OPERATOR)
  for (const name of PAGES) {
    await page.getByRole('button', { name: 'Abrir menu' }).click()
    await goTo(page, name)
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    expect(overflow, name).toBeLessThanOrEqual(0)
  }
})
