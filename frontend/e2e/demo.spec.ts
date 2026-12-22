import { expect, test, type Page } from '@playwright/test'
import { OPERATOR, READER, capture, expectAccessible, goTo, login } from './support'

// Os passos da demonstração (PROJECT_PLAN.MD, seção 1), todos pela interface. O passo 9 chega com a Etapa 7.
// Os testes usam a mesma página, em ordem: cada passo parte de onde o anterior parou.
test.describe.configure({ mode: 'serial' })

let page: Page
let cellCode: string
const status = () => page.getByTestId('session-status')

test.beforeAll(async ({ browser }) => {
  // O axe precisa de um contexto criado à parte, e não o de browser.newPage().
  page = await (await browser.newContext()).newPage()
  await login(page, OPERATOR)
})

test.afterAll(async () => {
  await page.context().close()
})

async function stopIfActive() {
  const stop = page.getByRole('button', { name: 'Parar simulação' })
  const start = page.getByRole('button', { name: 'Iniciar simulação' })
  await expect(stop.or(start)).toBeVisible()
  if (await stop.isVisible()) await stop.click()
  await expect(start).toBeVisible({ timeout: 45_000 })
}

test('2. iniciar uma simulação de funcionamento normal', async () => {
  await goTo(page, 'Monitoramento')
  await stopIfActive()
  await page.getByLabel('Nome').fill('Demonstração')
  await page.getByRole('combobox', { name: 'Velocidade' }).click()
  await page.getByRole('option', { name: /300x/ }).click()
  await page.getByRole('button', { name: 'Iniciar simulação' }).click()
  await expect(status()).toContainText('Em andamento', { timeout: 60_000 })
})

test('1. selecionar uma região e suas células', async () => {
  await page.getByRole('combobox', { name: 'Região' }).click()
  const region = page.getByRole('option').last()
  const name = (await region.textContent()) ?? ''
  await region.click()
  await expect(page.getByRole('combobox', { name: 'Região' })).toHaveText(name)
  await page.getByRole('combobox', { name: 'Célula', exact: true }).click()
  const cell = page.getByRole('option').last()
  cellCode = (await cell.textContent()) ?? ''
  await cell.click()
  await expect(page.getByRole('combobox', { name: 'Célula', exact: true })).toHaveValue(cellCode)
  expect(new URL(page.url()).searchParams.get('celula')).toBeTruthy()
})

test('3. ver os indicadores chegando', async () => {
  const latency = page.getByTestId('chart-latency_ms')
  await expect(latency).toBeVisible({ timeout: 30_000 })
  await expect(page.getByText('Faixa esperada para o horário', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Ver tabelas' }).click()
  const newest = latency.getByRole('row').nth(1).getByRole('cell').first()
  const before = (await newest.textContent()) ?? ''
  await expect(newest).not.toHaveText(before, { timeout: 30_000 })
  await expectAccessible(page)
  await page.getByRole('button', { name: 'Ver gráficos' }).click()
  await expectAccessible(page)
})

test('4 e 5. injetar uma degradação e ver a detecção', async () => {
  const form = page.getByRole('form', { name: 'Injetar degradação' })
  await expect(form.getByRole('combobox', { name: 'Célula afetada' })).toHaveText(cellCode)
  await form.getByRole('button', { name: 'Injetar degradação' }).click()
  await expect(form.getByText(/Pedido enviado/)).toBeVisible()
  // O aviso chega sozinho, pelos eventos ao vivo.
  await expect(page.getByText(`Novo incidente em ${cellCode}`, { exact: false })).toBeVisible({ timeout: 90_000 })
  const found = page.getByRole('region', { name: 'Anomalias no período' })
  await expect(found.getByRole('link').first()).toBeVisible({ timeout: 30_000 })
  await capture(page, 'monitoramento')
})

test('6. consultar o risco calculado', async () => {
  await goTo(page, 'Visão geral')
  await expect(page.getByRole('group', { name: 'Incidentes ativos' })).not.toContainText(/^Incidentes ativos0/)
  await expectAccessible(page)
  await capture(page, 'visao-geral')
  await goTo(page, 'Risco')
  const top = page.getByRole('region', { name: 'Maiores riscos' })
  await expect(top.getByRole('link', { name: cellCode }).first()).toBeVisible()
  await expectAccessible(page)
  await capture(page, 'risco')
})

test('7. ver os fatores que explicam o alerta', async () => {
  await goTo(page, 'Anomalias')
  await expectAccessible(page)
  await capture(page, 'anomalias')
  await page.getByRole('link', { name: cellCode }).first().click()
  await expect(page.getByTestId('explanation').first()).not.toBeEmpty()
  await expect(page.getByRole('table', { name: 'Desvios em relação ao esperado' }).first()).toBeVisible()
  await expect(page.getByRole('img', { name: /Composição do risco/ }).first()).toBeVisible()
  await expectAccessible(page)
  await capture(page, 'anomalia')
})

test('8. tratar o incidente e consultar o histórico', async () => {
  await page.getByRole('link', { name: 'Abrir incidente' }).click()
  await expect(page.getByText(/^Aberto por/)).toBeVisible()
  await page.getByRole('button', { name: 'Reconhecer' }).click()
  await page.getByLabel('Nota (opcional)').fill('Equipe de campo avisada')
  await page.getByRole('button', { name: 'Confirmar' }).click()
  const history = page.getByRole('region', { name: 'Histórico' })
  await expect(history.getByText('Aberto → Reconhecido')).toBeVisible()
  await expect(history.getByText('“Equipe de campo avisada”')).toBeVisible()
  await expect(history.getByText(new RegExp(`· ${OPERATOR.username}$`))).toBeVisible()
  await expectAccessible(page)
  await capture(page, 'incidente')

  await goTo(page, 'Incidentes')
  await page.getByRole('combobox', { name: 'Status' }).click()
  await page.getByRole('option', { name: 'Reconhecido' }).click()
  await expect(page.getByRole('link', { name: cellCode }).first()).toBeVisible()
  await expectAccessible(page)
  await capture(page, 'incidentes')
})

test('parar a simulação, e os dados continuam consultáveis', async () => {
  await goTo(page, 'Monitoramento')
  await page.getByRole('button', { name: 'Parar simulação' }).click()
  await expect(status()).toContainText('Parada', { timeout: 45_000 })
  await goTo(page, 'Incidentes')
  await page.getByRole('combobox', { name: 'Status' }).click()
  await page.getByRole('option', { name: 'Todos' }).click()
  await expect(page.getByRole('link', { name: cellCode }).first()).toBeVisible()
})

test('o papel de leitura vê tudo e não altera nada', async ({ browser }) => {
  const reader = await browser.newPage()
  await login(reader, READER)
  await goTo(reader, 'Monitoramento')
  await expect(reader.getByText('exige o papel de operador')).toBeVisible()
  await expect(reader.getByRole('button', { name: 'Iniciar simulação' })).toHaveCount(0)
  await goTo(reader, 'Incidentes')
  await reader.goto('/incidentes?status=todos')
  await reader.getByRole('link', { name: cellCode }).first().click()
  await expect(reader.getByRole('region', { name: 'Histórico' })).toBeVisible()
  await expect(reader.getByRole('button', { name: 'Resolver' })).toHaveCount(0)
  await reader.close()
})
