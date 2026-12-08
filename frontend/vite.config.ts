import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'
import { defineConfig } from 'vitest/config'
export default defineConfig({
  plugins: [react(), tailwind()],
  server: { proxy: { '/api': {
    target: process.env.UNSTALL_DEV_API ?? 'http://127.0.0.1:8100',
    rewrite: (path) => path.replace(/^\/api/, ''),
  } } },
  build: { rollupOptions: { output: { manualChunks(id) {
    if (/[\/]node_modules[\/](react|react-dom|scheduler)[\/]/.test(id)) return 'react-runtime'
    if (/[\/]node_modules[\/](recharts|d3-[^/]+|victory-vendor|decimal.js-light|react-is)[\/]/.test(id)) return 'charts'
  } } } },
  test: { environment: 'jsdom', include: ['src/**/*.test.tsx'], setupFiles: ['./src/test-setup.ts'] },
})
