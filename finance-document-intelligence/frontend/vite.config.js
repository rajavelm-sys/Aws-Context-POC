import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    host: 'localhost',
    port: 5173,
    // Fail instead of silently switching to another port. The backend only allows the
    // configured frontend origin (CORS), so the dev server must stay on port 5173.
    strictPort: true,
    // Only this machine's own names are served: a request that carries another Host header (DNS rebinding) is refused.
    allowedHosts: ['localhost', '127.0.0.1'],
  },
})
