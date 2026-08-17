import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api/network': { target: 'http://localhost:8081', changeOrigin: true, rewrite: (p) => p.replace(/^\/api\/network/, '') },
      '/api/alerts': { target: 'http://localhost:8082', changeOrigin: true, rewrite: (p) => p.replace(/^\/api\/alerts/, '') },
      '/api/users': { target: 'http://localhost:8083', changeOrigin: true, rewrite: (p) => p.replace(/^\/api\/users/, '') },
      '/api/analytics': { target: 'http://localhost:8000', changeOrigin: true, rewrite: (p) => p.replace(/^\/api\/analytics/, '') },
    },
  },
})
