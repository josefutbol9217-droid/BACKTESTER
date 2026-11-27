import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// La ventana del programa usa WebView2 109 (último compatible con Windows 8/8.1),
// así que todo se compila para Chromium 109.
export default defineConfig({
  plugins: [react()],
  build: {
    target: 'chrome109',
    cssTarget: 'chrome109',
    outDir: 'dist',
    emptyOutDir: true,
  },
  esbuild: { target: 'chrome109' },
  server: {
    port: 5173,
    proxy: { '/api': 'http://127.0.0.1:8765' },
  },
})
