import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const target = process.env.OPSDESK_API ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target, ws: true },
      '/hooks/': { target },
      '/health': { target },
    },
  },
})
