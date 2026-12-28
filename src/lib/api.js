// ارتباط با Backend از مسیر same-origin. در توسعه، Vite مسیر /api را به
// Backend پروکسی می‌کند تا کوکی HttpOnly روی همین دامنه ست شود.
export const API_BASE = ''

export const AUTH_EXPIRED_EVENT = 'px:auth-expired'

// Endpointهایی که 401 آن‌ها بخشی از خود فرم است (مثلاً رمز اشتباه) و نباید
// باعث پاک‌شدن نشست یا بازشدن خودکار پنجره‌ی ورود شوند.
const AUTH_401_SUPPRESSED = new Set([
  '/api/auth/login',
  '/api/auth/register',
  '/api/auth/google',
  '/api/auth/set-password',
  '/api/auth/verify-email',
  '/api/auth/verify-email/resend',
  '/api/auth/password-reset/request',
  '/api/auth/password-reset/confirm',
])

// Phase 3: مهاجرت Bearer حذف شده است؛ کلیدهای قدیمی فقط یک‌بار پاک می‌شوند.
// این تابع هیچ‌گاه توکن را نمی‌خواند یا استفاده نمی‌کند.
export function purgeLegacyStorage() {
  try {
    localStorage.removeItem('px_token')
    localStorage.removeItem('px_user')
  } catch { /* localStorage در دسترس نیست */ }
}

export function apiFetch(url, options = {}) {
  const { suppress401 = false, headers, ...fetchOptions } = options
  const path = String(url).split('?')[0]
  return fetch(`${API_BASE}${url}`, {
    ...fetchOptions,
    credentials: 'include',
    headers: { ...(headers || {}) },
  }).then((res) => {
    if (
      res.status === 401 &&
      !suppress401 &&
      !AUTH_401_SUPPRESSED.has(path) &&
      typeof window !== 'undefined'
    ) {
      // یک‌بار در هر پاسخ؛ هیچ retry خودکاری انجام نمی‌شود.
      window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT))
    }
    return res
  })
}

function errorMessage(data, fallback) {
  const detail = data && data.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail.length) return 'اطلاعات واردشده معتبر نیست؛ ورودی‌ها را بررسی کن.'
  return fallback
}

export async function apiJson(url, options = {}, fallback = 'درخواست انجام نشد.') {
  const res = await apiFetch(url, options)
  let data = null
  try { data = await res.json() } catch { /* پاسخ بدون بدنه */ }
  if (!res.ok) {
    const err = new Error(errorMessage(data, fallback))
    err.status = res.status
    throw err
  }
  return data
}

export const jsonBody = (method, body) => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
