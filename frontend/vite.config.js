import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Dev server proxies every backend route to Django so the SPA is same-origin
// (session cookies + CSRF just work, no CORS involved).
// base '/app/' keeps built asset URLs (/app/assets/...) aligned with the
// Django view that serves dist/index.html for every /app/* route.
export default defineConfig({
  base: '/app/',
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/devices': 'http://127.0.0.1:8000',
      '/payroll': 'http://127.0.0.1:8000',
      '/admin': 'http://127.0.0.1:8000',
      '/static': 'http://127.0.0.1:8000',
      '/media': 'http://127.0.0.1:8000',
      '/login': 'http://127.0.0.1:8000',
      '/logout': 'http://127.0.0.1:8000',
      '/ws': { target: 'ws://127.0.0.1:8000', ws: true },
    },
  },
  build: {
    outDir: 'dist',
    manifest: true,
  },
});
