import { defineConfig, devices } from '@playwright/test'

// Roda contra o Compose completo, já no ar (docs/runbooks/DEMO.md). Não há API falsa aqui.
export default defineConfig({
  testDir: 'e2e',
  workers: 1, // só uma simulação ao vivo por vez, e os testes seguem a mesma
  forbidOnly: Boolean(process.env.CI),
  timeout: 180_000,
  expect: { timeout: 15_000 },
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: process.env.BASE_URL ?? 'http://127.0.0.1:3000',
    ...devices['Desktop Chrome'],
    viewport: { width: 1440, height: 900 },
    locale: 'pt-BR',
    // De propósito diferente do horário da rede: as telas não podem depender do fuso do navegador.
    timezoneId: 'Asia/Tokyo',
    actionTimeout: 15_000,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
})
