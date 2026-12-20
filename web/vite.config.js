import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// In development the API runs on :8000; in production the API serves the built files itself.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': 'http://localhost:8000', '/fhir': 'http://localhost:8000', '/health': 'http://localhost:8000' } },
})
