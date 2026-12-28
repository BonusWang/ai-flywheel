import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id)) {
            return 'react-vendor'
          }
          return undefined
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      // Keep the browser's Host header: the backend's portal guard treats a proxied
      // request as same-origin only when Host matches the browser's Origin. Vite's
      // string shorthand sets changeOrigin: true and rewrites Host to the target.
      '/api': { target: 'http://127.0.0.1:8765', changeOrigin: false },
      '/mcp': { target: 'http://127.0.0.1:8765', changeOrigin: false },
      '/llms.txt': { target: 'http://127.0.0.1:8765', changeOrigin: false },
      '/health': { target: 'http://127.0.0.1:8765', changeOrigin: false },
    },
  },
})
