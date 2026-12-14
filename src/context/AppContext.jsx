import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { apiFetch, apiJson, jsonBody, getToken } from '../lib/api'

const AppContext = createContext(null)
export const useApp = () => useContext(AppContext)

const readJson = (key) => { try { const v = localStorage.getItem(key); return v ? JSON.parse(v) : null } catch { return null } }

export function AppProvider({ children }) {
  const [backendOnline, setBackendOnline] = useState(null) // null = در حال بررسی
  const [user, setUser] = useState(() => (getToken() ? readJson('px_user') : null))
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
  useEffect(() => { if (user) localStorage.setItem('px_user', JSON.stringify(user)); else localStorage.removeItem('px_user') }, [user])
  const openAuth = useCallback((mode = 'login', message = '') => setAuth({ open: true, mode, message }), [])
  const closeAuth = useCallback(() => setAuth((a) => ({ ...a, open: false })), [])
  const requireLogin = useCallback((message) => { openAuth('login', message || 'برای ادامه وارد حساب کاربری شو.') }, [openAuth])

  const completeAuth = useCallback((data, welcome) => {
    localStorage.setItem('px_token', data.access_token)
    setUser(data.user); setOverrides({}); closeAuth()
    toast(welcome || `خوش آمدی ${data.user.name}!`, 'success')
  }, [closeAuth, toast])

  const logout = useCallback(async () => {
    try { await apiFetch('/api/auth/logout', { method: 'POST' }) } catch { /* نشست محلی در هر حال پاک می‌شود */ }
    localStorage.removeItem('px_token'); setUser(null); setOverrides({}); setSavedCount(0); setFacets(null)
    toast('از حساب کاربری خارج شدی.', 'info')
    window.location.hash = '#/'
  }, [toast])

  const saveProfile = useCallback(async (payload) => {
    const updated = await apiJson('/api/users/me', jsonBody('PATCH', payload), 'ذخیره پروفایل انجام نشد. دوباره وارد حساب شو.')
    setUser(updated)
    return updated
  }, [])

  // ---------- بررسی اولیه‌ی Backend و نشست ----------
  const checkBackend = useCallback(async () => {
    try {
      const res = await apiFetch('/api/health')
      if (!res.ok) throw new Error('offline')
      setBackendOnline(true)
      if (getToken()) {
        const me = await apiFetch('/api/users/me')
        if (me.ok) setUser(await me.json())
        else if (me.status === 401) { localStorage.removeItem('px_token'); setUser(null) }
      } else setUser(null)
    } catch { setBackendOnline(false) }
  }, [])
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
    auth, openAuth, closeAuth, requireLogin, completeAuth, logout, saveProfile, toasts, toast, dismissToast,
    stateOf, toggleSave, savedCount, facets, detail, openDetail: setDetail, closeDetail: () => setDetail(null),
  }), [backendOnline, checkBackend, user, theme, setTheme, sidebarOpen, setSidebarOpen, mobileMenu, auth, openAuth, closeAuth,
    requireLogin, completeAuth, logout, saveProfile, toasts, toast, dismissToast, stateOf, toggleSave, savedCount, facets, detail])

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>
}
