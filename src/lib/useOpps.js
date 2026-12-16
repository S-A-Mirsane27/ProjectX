import { useCallback, useEffect, useRef, useState } from 'react'
import { apiJson } from './api'

export const PAGE_SIZE = 15

// دریافت فهرست فرصت‌ها با صفحه‌بندی ۱۵تایی. params یک شیء ساده از پارامترهای API است.
export function useOpps(params, { enabled = true } = {}) {
  const [state, setState] = useState({ items: [], total: 0, hasMore: false, loading: false, loadingMore: false, error: '', unevaluated: null })
  const key = JSON.stringify(params)
  const reqId = useRef(0)

  const query = useCallback((offset) => {
    const q = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) })
    Object.entries(JSON.parse(key)).forEach(([k, v]) => { if (v !== '' && v != null) q.set(k, String(v)) })
    return `/api/opportunities?${q}`
  }, [key])

  useEffect(() => {
    if (!enabled) { setState({ items: [], total: 0, hasMore: false, loading: false, loadingMore: false, error: '', unevaluated: null }); return }
    const id = ++reqId.current
    setState((s) => ({ ...s, loading: true, error: '' }))
    apiJson(query(0), {}, 'دریافت فرصت‌ها انجام نشد.')
      .then((d) => { if (id === reqId.current) setState({ items: d.items, total: d.total, hasMore: d.has_more, loading: false, loadingMore: false, error: '', unevaluated: d.unevaluated || null }) })
      .catch((e) => { if (id === reqId.current) setState((s) => ({ ...s, items: [], total: 0, hasMore: false, loading: false, error: e.message })) })
  }, [query, enabled])

  const loadMore = useCallback(async () => {
    const id = reqId.current
    setState((s) => ({ ...s, loadingMore: true }))
    try {
      const offset = state.items.length
      const d = await apiJson(query(offset), {}, 'دریافت فرصت‌های بیشتر انجام نشد.')
      if (id !== reqId.current) return
      setState((s) => ({ ...s, items: [...s.items, ...d.items.filter((n) => !s.items.some((o) => o.id === n.id))], total: d.total, hasMore: d.has_more, loadingMore: false }))
    } catch (e) { setState((s) => ({ ...s, loadingMore: false, error: e.message })) }
  }, [query, state.items.length])

  return { ...state, loadMore }
}
