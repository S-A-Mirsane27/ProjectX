import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { AUTH_EXPIRED_EVENT, apiFetch, apiJson, jsonBody, purgeLegacyStorage } from '../lib/api'

const AppContext = createContext(null)
export const useApp = () => useContext(AppContext)

export function AppProvider({ children }) {
  const [backendOnline, setBackendOnline] = useState(null) // null = در حال بررسی
  const [user, setUser] = useState(null)
  const [theme, setThemeState] = useState(() => localStorage.getItem('px_theme') || 'light')
  const [sidebarOpen, setSidebarOpenState] = useState(() => localStorage.getItem('px_sidebar') !== 'closed')
  const [mobileMenu, setMobileMenu] = useState(false)
  const [auth, setAuth] = useState({ open: false, mode: 'login', message: '' })
  const [toasts, setToasts] = useState([])
  const [overrides, setOverrides] = useState({})
  const [savedCount, setSavedCount] = useState(0)
  const [facets, setFacets] = useState(null)
  const [detail, setDetail] = useState(null)
  const toastId = useRef(0)
  const bootRunning = useRef(false)
  const lastAuthExpiryAt = useRef(0)

  // ---------- پوسته و منو ----------
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem('px_theme', theme) }, [theme])
  const setTheme = useCallback((t) => setThemeState(t), [])
  const setSidebarOpen = useCallback((v) => {
    setSidebarOpenState((cur) => { const next = typeof v === 'function' ? v(cur) : v; localStorage.setItem('px_sidebar', next ? 'open' : 'closed'); return next })
  }, [])

  // ---------- اعلان‌ها ----------
  const toast = useCallback((message, kind = 'info') => {
    const id = ++toastId.current
    setToasts((list) => [...list.slice(-3), { id, message, kind }])
    setTimeout(() => setToasts((list) => list.filter((t) => t.id !== id)), kind === 'error' ? 6000 : 4000)
  }, [])
  const dismissToast = useCallback((id) => setToasts((list) => list.filter((t) => t.id !== id)), [])

  // ---------- احراز هویت ----------
  const openAuth = useCallback((mode = 'login', message = '') => setAuth({ open: true, mode, message }), [])
  const closeAuth = useCallback(() => setAuth((a) => ({ ...a, open: false })), [])
  const requireLogin = useCallback((message) => { openAuth('login', message || 'برای ادامه وارد حساب کاربری شو.') }, [openAuth])

  const clearAuthState = useCallback(() => {
    setUser(null); setOverrides({}); setSavedCount(0); setFacets(null)
  }, [])

  // 401 واقعی (نشست نامعتبر): یک‌بار state را پاک کن و فرم ورود را باز کن.
  // هیچ درخواست تکراری/حلقه‌ای اینجا انجام نمی‌شود.
  const handleExpiredSession = useCallback(() => {
    const now = Date.now()
    if (now - lastAuthExpiryAt.current < 1500) return
    lastAuthExpiryAt.current = now
    clearAuthState()
    const message = 'نشست تو منقضی شده است؛ دوباره وارد شو.'
    toast(message, 'error')
    openAuth('login', message)
  }, [clearAuthState, openAuth, toast])

  useEffect(() => {
    window.addEventListener(AUTH_EXPIRED_EVENT, handleExpiredSession)
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, handleExpiredSession)
  }, [handleExpiredSession])

  const completeAuth = useCallback((data, welcome) => {
    if (!data?.user) return
    setUser(data.user); setOverrides({}); closeAuth()
    toast(welcome || `خوش آمدی ${data.user.name}!`, 'success')
  }, [closeAuth, toast])

  const replaceSession = useCallback((data) => {
    // پس از تغییر رمز، کوکی جدید توسط پاسخ ست می‌شود؛ فقط پروفایل را تازه کن.
    if (data?.user) { setUser(data.user); setOverrides({}) }
  }, [])

  const endLocalSession = useCallback(() => {
    clearAuthState()
    toast('از حساب کاربری خارج شدی.', 'info')
    window.location.hash = '#/'
  }, [clearAuthState, toast])

  const logout = useCallback(async () => {
    try {
      const res = await apiFetch('/api/auth/logout', { method: 'POST', suppress401: true })
      if (!res.ok && res.status !== 401) throw new Error('logout-failed')
      endLocalSession()
    } catch {
      // کوکی HttpOnly را نمی‌توان از JavaScript پاک کرد؛ اگر سرور در دسترس
      // نیست، UI را به‌دروغ خارج‌شده نشان نده و امکان تلاش دوباره بده.
      toast('خروج انجام نشد؛ اتصال به سرور را بررسی و دوباره تلاش کن.', 'error')
    }
  }, [endLocalSession, toast])

  const saveProfile = useCallback(async (payload) => {
    const updated = await apiJson('/api/users/me', jsonBody('PATCH', payload), 'ذخیره پروفایل انجام نشد. دوباره وارد حساب شو.')
    setUser(updated)
    return updated
  }, [])

  // ---------- بررسی اولیه‌ی Backend و بازیابی نشست ----------
  const restoreSession = useCallback(async () => {
    // تنها منبع بازیابی نشست، کوکی HttpOnly است؛ توکنی از localStorage خوانده نمی‌شود.
    const me = await apiFetch('/api/users/me', { suppress401: true })
    if (me.ok) setUser(await me.json())
    else if (me.status === 401) clearAuthState()
  }, [clearAuthState])

  const checkBackend = useCallback(async () => {
    // React StrictMode در dev افکت را دوبار اجرا می‌کند؛ bootstrap فقط یک‌بار.
    if (bootRunning.current) return
    bootRunning.current = true
    purgeLegacyStorage()
    try {
      const res = await apiFetch('/api/health')
      if (!res.ok) throw new Error('offline')
      setBackendOnline(true)
      await restoreSession()
    } catch {
      setBackendOnline(false)
    } finally {
      bootRunning.current = false
    }
  }, [restoreSession])

  useEffect(() => { checkBackend() }, [checkBackend])

  // ---------- آمار دسته‌ها و تعداد ذخیره‌ها ----------
  const userId = user?.id
  useEffect(() => {
    if (!userId || !backendOnline) return
    let alive = true
    apiJson('/api/opportunities/facets').then((d) => alive && setFacets(d)).catch(() => {})
    apiJson('/api/opportunities?state=saved&limit=1').then((d) => alive && setSavedCount(d.total)).catch(() => {})
    return () => { alive = false }
  }, [userId, backendOnline])

  // ---------- ذخیره (ستاره) ----------
  const stateOf = useCallback((opp) => overrides[opp.id] ?? opp.user_state, [overrides])
  const toggleSave = useCallback(async (opp) => {
    if (!user) { requireLogin('برای ذخیره‌ی فرصت‌ها ابتدا وارد حساب کاربری شو.'); return }
    const before = overrides[opp.id] ?? opp.user_state
    const next = before === 'saved' ? 'new' : 'saved'
    setOverrides((o) => ({ ...o, [opp.id]: next }))
    setSavedCount((c) => Math.max(0, c + (next === 'saved' ? 1 : -1)))
    try {
      await apiJson(`/api/opportunities/${opp.id}/state`, jsonBody('PATCH', { user_state: next }), 'ذخیره انجام نشد.')
      toast(next === 'saved' ? 'به ذخیره‌ها اضافه شد.' : 'از ذخیره‌ها حذف شد.', 'success')
    } catch (err) {
      setOverrides((o) => ({ ...o, [opp.id]: before }))
      setSavedCount((c) => Math.max(0, c + (next === 'saved' ? -1 : 1)))
      toast(err.message || 'ذخیره انجام نشد.', 'error')
    }
  }, [user, overrides, requireLogin, toast])

  const value = useMemo(() => ({
    backendOnline, checkBackend, user, setUser, theme, setTheme, sidebarOpen, setSidebarOpen, mobileMenu, setMobileMenu,
    auth, openAuth, closeAuth, requireLogin, completeAuth, replaceSession, logout, endLocalSession, saveProfile, toasts, toast, dismissToast,
    stateOf, toggleSave, savedCount, facets, detail, openDetail: setDetail, closeDetail: () => setDetail(null),
  }), [backendOnline, checkBackend, user, theme, setTheme, sidebarOpen, setSidebarOpen, mobileMenu, auth, openAuth, closeAuth,
    requireLogin, completeAuth, replaceSession, logout, endLocalSession, saveProfile, toasts, toast, dismissToast, stateOf, toggleSave, savedCount, facets, detail])

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>
}
