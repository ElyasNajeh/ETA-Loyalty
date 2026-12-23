import { fileURLToPath, URL } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
    },
    optimizeDeps: { entries: ['index.html'] },
    server: {
      watch: {
        ignored: [
          '**/.task01-*/**',
          '**/coverage/**',
          '**/test-results/**',
          '**/playwright-report/**',
        ],
      },
      proxy: {
        '/api/v1': env.VITE_API_PROXY_TARGET || 'http://localhost:8000',
      },
    },
  }
})
