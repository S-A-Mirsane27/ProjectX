// ارتباط با Backend. کلید توکن (px_token) همان کلید نسخه‌ی قبلی است تا نشست‌های فعلی حفظ شوند.
export const API_BASE = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'
export const getToken = () => localStorage.getItem('px_token')

export function apiFetch(url, options = {}) {
  const token = getToken()
  return fetch(`${API_BASE}${url}`, {
    ...options,
    headers: { ...(options.headers || {}), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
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
