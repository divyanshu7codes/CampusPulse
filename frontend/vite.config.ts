import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

/**
 * A Vercel build must name the real API: without VITE_API_URL the bundle would fall back to
 * http://localhost:8000 (see src/api.ts) and ship a site that cannot reach its server.
 * Local and Docker builds keep that fallback. VITE_* values are public: never put a secret in one.
 */
function requireProductionApiUrl(mode: string) {
  if (!process.env.VERCEL) return
  const value = loadEnv(mode, process.cwd(), 'VITE_').VITE_API_URL ?? ''
  let url: URL | null = null
  try { url = new URL(value) } catch { /* reported below */ }
  if (!url || url.protocol !== 'https:' || ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) {
    throw new Error('VITE_API_URL must be the https:// origin of the API (for example https://your-api.onrender.com). Set it in the Vercel project\'s environment variables and redeploy.')
  }
}

export default defineConfig(({ command, mode }) => {
  if (command === 'build') requireProductionApiUrl(mode)
  return { plugins: [react()], server: { port: 5173 } }
})
