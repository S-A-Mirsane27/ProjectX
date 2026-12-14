import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // همه‌ی درخواست‌های /api از همین origin (5173) به Backend می‌روند تا
      // کوکی HttpOnly روی دامنه‌ی فرانت‌اند ذخیره شود. Origin حفظ می‌شود و
      // OriginGuard بک‌اند درخواست را معتبر می‌بیند.
      '/api': {
        target: process.env.PROJECTX_DEV_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
