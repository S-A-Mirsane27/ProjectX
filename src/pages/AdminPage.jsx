import { useCallback, useEffect, useState } from 'react'
import Icon from '../components/Icon'
import { useApp } from '../context/AppContext'
import { apiJson } from '../lib/api'
import { faNum, formatDateTime, sourceLabel } from '../lib/format'

const PAGE = 20
const statusLabel = { success: 'موفق', warning: 'هشدار' }

export default function AdminPage() {
  const { user, openAuth, toast } = useApp()
  const [overview, setOverview] = useState(null)
  const [opps, setOpps] = useState([])
  const [health, setHealth] = useState(null)
  const [error, setError] = useState('')
  const [scanning, setScanning] = useState(false)
  const [scanResult, setScanResult] = useState(null)
  const [page, setPage] = useState(0)
  const isAdmin = user?.account_role === 'admin'

  const load = useCallback(async () => {
    setError('')
    try {
      const [o, list, h] = await Promise.all([apiJson('/api/admin/overview'), apiJson('/api/admin/opportunities'), apiJson('/api/health')])
      setOverview(o); setOpps(list); setHealth(h)
    } catch (e) { setError(e.status === 403 ? 'دسترسی مدیریت فقط برای مدیر سیستم فعال است.' : e.message) }
  }, [])
  useEffect(() => { if (isAdmin) load() }, [isAdmin, load])

  async function scan() {
    setScanning(true); setScanResult(null)
    try {
      const data = await apiJson('/api/agent/run?demo=false&source=all', { method: 'POST' }, 'اسکن انجام نشد.')
      setScanResult(data); toast(`اسکن انجام شد: ${faNum(data.items_found)} فرصت، ${faNum(data.items_new)} مورد جدید.`, 'success'); load()
    } catch (e) { toast(e.message, 'error') } finally { setScanning(false) }
  }

  if (!user) return (<div className="px-empty px-empty--page"><Icon name="shield-check" size={40} /><h2>پنل مدیریت</h2><p>برای ادامه وارد حساب مدیر شو.</p><button type="button" className="px-btn px-btn--primary" onClick={() => openAuth('login')}>ورود</button></div>)
  if (!isAdmin) return (<div className="px-empty px-empty--page"><Icon name="lock" size={40} /><h2>دسترسی ندارید</h2><p>این بخش فقط برای حساب مدیر در دسترس است.</p><a className="px-btn px-btn--outline" href="#/">بازگشت به خانه</a></div>)

  const counts = overview?.counts || {}
  const stats = [
    ['users', 'کاربران', counts.users, 'users'], ['opportunities', 'فرصت‌های دریافت‌شده', counts.opportunities, 'briefcase'],
    ['new', 'فرصت‌های جدید (۲۴ ساعت اخیر)', counts.new_24h, 'sparkles'], ['runs', 'اجراهای اسکن', counts.runs, 'refresh-cw'], ['saved', 'ذخیره‌های کاربران', counts.saved, 'star'],
  ]
  const lastRun = (key) => overview?.recent_runs?.find((r) => r.source === key)
  const pageItems = opps.slice(page * PAGE, page * PAGE + PAGE)
  const pages = Math.max(1, Math.ceil(opps.length / PAGE))

  return (
    <div className="px-page px-admin">
      <div className="px-page__head px-page__head--row">
        <div><h1>پنل مدیریت</h1><p>اطلاعات این صفحه مستقیماً از Backend و دیتابیس خوانده می‌شود.</p></div>
        <div className="px-page__tools">
          <button type="button" className="px-btn px-btn--outline" onClick={load}><Icon name="refresh-cw" size={17} />به‌روزرسانی</button>
          <button type="button" className="px-btn px-btn--primary" onClick={scan} disabled={scanning}><Icon name="radar" size={18} />{scanning ? 'در حال اسکن…' : 'اجرای جمع‌آوری از همه منابع'}</button>
        </div>
      </div>
      {error && <div className="px-note px-note--error" role="alert"><Icon name="circle-alert" size={18} />{error}</div>}
      {!overview && !error && <p className="px-muted">در حال دریافت اطلاعات مدیریت…</p>}

      {overview && (<>
        <div className="px-stats">{stats.map(([k, l, v, i]) => <div key={k} className="px-stat"><span className="px-stat__icon"><Icon name={i} size={20} /></span><div><strong>{faNum(v ?? 0)}</strong><span>{l}</span></div></div>)}</div>

        {scanResult && (<section className="px-panel"><h2><Icon name="radar" size={19} />نتیجه‌ی آخرین اسکن</h2>
          <ul className="px-runlist">{scanResult.results.map((r) => (
            <li key={r.source}><strong>{sourceLabel(r.source)}</strong><span className={`px-pill px-pill--${r.status === 'success' ? 'ok' : 'warn'}`}>{statusLabel[r.status] || r.status}</span>
              <span>{faNum(r.items_found)} دریافت | {faNum(r.items_new)} جدید | {faNum(r.items_updated)} به‌روز</span>{r.error && <em>{r.error}</em>}</li>))}</ul></section>)}

        <div className="px-admin__cols">
          <section className="px-panel"><h2><Icon name="globe" size={19} />وضعیت منابع</h2>
            <div className="px-srcstat">{['ponisha', 'karlancer', 'parscoders'].map((key) => {
              const row = overview.sources?.find((x) => x.source === key); const run = lastRun(key)
              return (<div key={key}><div className="px-srcstat__top"><strong>{sourceLabel(key)}</strong>
                {run ? <span className={`px-pill px-pill--${run.status === 'success' ? 'ok' : 'warn'}`}>{statusLabel[run.status] || run.status}</span> : <span className="px-pill">بدون اسکن</span>}</div>
                <p>{row ? `${faNum(row.count)} فرصت | آخرین دریافت ${formatDateTime(row.last_seen)}` : 'هنوز داده‌ای ثبت نشده'}</p>
                {run?.error_message && <p className="px-srcstat__err"><Icon name="triangle-alert" size={15} />{run.error_message}</p>}</div>)
            })}</div></section>
          <section className="px-panel"><h2><Icon name="activity" size={19} />سلامت سیستم</h2>
            <ul className="px-health">
              <li><span>Backend</span><span className={`px-pill px-pill--${health?.status === 'ok' ? 'ok' : 'warn'}`}>{health?.status === 'ok' ? 'سالم' : 'مشکل‌دار'}</span></li>
              <li><span>دیتابیس</span><span className={`px-pill px-pill--${health?.database === 'connected' ? 'ok' : 'warn'}`}>{health?.database === 'connected' ? 'متصل' : 'خطا'}</span></li>
              <li><span>منابع تعریف‌شده</span><strong>{faNum(health?.sources?.length || 0)}</strong></li>
              <li><span>خطاهای اجراهای اخیر</span><strong>{faNum((overview.recent_runs || []).filter((r) => r.error_message).length)}</strong></li>
            </ul></section>
        </div>

        <section className="px-panel"><h2><Icon name="users" size={19} />مدیریت کاربران</h2>
          <div className="px-tablewrap"><table className="px-table"><thead><tr><th>نام</th><th>ایمیل</th><th>تخصص</th><th>نوع حساب</th><th>عضویت</th><th>آخرین ورود</th></tr></thead>
            <tbody>{overview.users?.map((u) => <tr key={u.id}><td>{u.name}</td><td dir="ltr">{u.email}</td><td>{u.specialty}</td><td><span className={`px-pill ${u.account_role === 'admin' ? 'px-pill--ok' : ''}`}>{u.account_role === 'admin' ? 'مدیر' : 'کاربر'}</span></td><td>{formatDateTime(u.created_at)}</td><td>{u.last_login_at ? formatDateTime(u.last_login_at) : '—'}</td></tr>)}</tbody></table></div></section>

        <section className="px-panel"><h2><Icon name="scroll-text" size={19} />گزارش فعالیت‌ها (اجراهای جمع‌آوری)</h2>
          <div className="px-tablewrap"><table className="px-table"><thead><tr><th>منبع</th><th>وضعیت</th><th>دریافت</th><th>جدید</th><th>به‌روزرسانی</th><th>زمان</th><th>خطا</th></tr></thead>
            <tbody>{overview.recent_runs?.map((r) => <tr key={r.id}><td>{sourceLabel(r.source)}</td><td><span className={`px-pill px-pill--${r.status === 'success' ? 'ok' : 'warn'}`}>{statusLabel[r.status] || r.status}</span></td><td>{faNum(r.items_found)}</td><td>{faNum(r.items_new)}</td><td>{faNum(r.items_updated)}</td><td>{formatDateTime(r.created_at)}</td><td className="px-table__err">{r.error_message || '—'}</td></tr>)}</tbody></table></div></section>

        <section className="px-panel"><h2><Icon name="briefcase" size={19} />فرصت‌های ثبت‌شده <small>(آخرین {faNum(opps.length)} مورد)</small></h2>
          <div className="px-tablewrap"><table className="px-table"><thead><tr><th>عنوان</th><th>منبع</th><th>بودجه</th><th>پیشنهادها</th><th>آخرین مشاهده</th><th>لینک</th></tr></thead>
            <tbody>{pageItems.map((o) => <tr key={o.id}><td className="px-table__title">{o.title}</td><td>{sourceLabel(o.source)}</td><td>{o.budget}</td><td>{o.proposal_count ?? 'نامشخص'}</td><td>{formatDateTime(o.last_seen_at)}</td><td><a href={o.url} target="_blank" rel="noreferrer">باز کردن</a></td></tr>)}</tbody></table></div>
          <div className="px-pager"><button type="button" className="px-btn px-btn--outline" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>قبلی</button><span>صفحه {faNum(page + 1)} از {faNum(pages)}</span>
            <button type="button" className="px-btn px-btn--outline" disabled={page + 1 >= pages} onClick={() => setPage((p) => p + 1)}>بعدی</button></div></section>
      </>)}
    </div>
  )
}
