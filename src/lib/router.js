// مسیریاب سبک مبتنی بر hash (بدون وابستگی تازه). نمونه: #/search?q=وردپرس&sort=newest
import { useMemo, useSyncExternalStore } from 'react'

const subscribe = (cb) => { window.addEventListener('hashchange', cb); return () => window.removeEventListener('hashchange', cb) }
const snapshot = () => window.location.hash.replace(/^#/, '') || '/'

export function useRoute() {
  const raw = useSyncExternalStore(subscribe, snapshot, () => '/')
  return useMemo(() => {
    const [path, qs = ''] = raw.split('?')
    return { raw, path: path || '/', params: Object.fromEntries(new URLSearchParams(qs)) }
  }, [raw])
}

export function href(path = '/', params = {}) {
  const clean = Object.entries(params).filter(([, v]) => v !== '' && v != null && v !== false)
  const qs = new URLSearchParams(clean.map(([k, v]) => [k, String(v)])).toString()
  return `#${path}${qs ? `?${qs}` : ''}`
}

export function navigate(path, params = {}, { replace = false } = {}) {
  const target = href(path, params)
  if (replace) window.history.replaceState(null, '', target)
  else window.location.hash = target
  if (replace) window.dispatchEvent(new HashChangeEvent('hashchange'))
}
