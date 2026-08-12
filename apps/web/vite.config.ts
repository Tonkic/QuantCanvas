import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => {
  const environment = loadEnv(mode, '.', '')
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: { '/api': environment.QUANTCANVAS_API_TARGET || 'http://127.0.0.1:8000' },
    },
  }
})
