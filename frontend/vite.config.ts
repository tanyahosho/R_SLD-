import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// API + generated files are served by the Python backend on :8000
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5180,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/files': 'http://127.0.0.1:8000',
    },
  },
})
