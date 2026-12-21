import { fileURLToPath, URL } from 'node:url'
import react from '@vitejs/plugin-react'
import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'

export default defineConfig(({ mode }) => {
  // Prefixo '' porque BACKEND_URL só é usada aqui: sem VITE_, ela não vai para o código do navegador.
  const env = loadEnv(mode, process.cwd(), '')

  return {
    plugins: [react()],
    resolve: {
      alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
    },
    test: {
      environment: 'jsdom',
      include: ['src/**/*.test.{ts,tsx}'],
      setupFiles: 'src/test/setup.ts',
      restoreMocks: true,
      testTimeout: 20000,
    },
    server: {
      port: 5173,
      proxy: {
        '/api': { target: env.BACKEND_URL || 'http://127.0.0.1:8000', changeOrigin: true },
      },
    },
  }
})
