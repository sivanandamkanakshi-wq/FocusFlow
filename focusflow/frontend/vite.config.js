import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // In development, forward API calls to the Flask backend so cookies stay same-origin,
    // exactly like production where Flask serves this app.
    proxy: {
      '/api': 'http://127.0.0.1:5000',
    },
  },
})
