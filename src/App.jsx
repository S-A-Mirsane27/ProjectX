import { useState, useEffect, useRef } from 'react'
import './App.css'

const API_BASE = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'
const apiFetch = (url, options = {}) => fetch(`${API_BASE}${url}`, { ...options, headers: { ...(options.headers || {}), ...(localStorage.getItem('px_token') ? { Authorization: `Bearer ${localStorage.getItem('px_token')}` } : {}) } })
// برای فعال‌سازی دکمه رسمی گوگل، بعداً Client ID گوگل را در فایل .env به نام VITE_GOOGLE_CLIENT_ID بگذار
const GOOGLE_CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID || ''

function App() {
  const [backendOnline, setBackendOnline] = useState(false)
  const [opportunities, setOpportunities] = useState([])
  const [runs, setRuns] = useState([])

  // حالت شب / روز (ذخیره در مرورگر)
  const [theme, setTheme] = useState(() => localStorage.getItem('px_theme') || 'light')

  // پروفایل کاربر فعال
  const [user, setUser] = useState(() => {
    try {
      const saved = localStorage.getItem('px_user')
      return saved ? JSON.parse(saved) : null
    } catch {
      return null
    }
  })
  const [showAuthModal, setShowAuthModal] = useState(false)
  const [authMode, setAuthMode] = useState('login')
  const [loginEmail, setLoginEmail] = useState('')
  const [loginName, setLoginName] = useState('')
  const [loginRole, setLoginRole] = useState('برنامه‌نویس وب')
  const [loginPassword, setLoginPassword] = useState('')
  const [displayedCount, setDisplayedCount] = useState(15)
  const [filteredTotal, setFilteredTotal] = useState(0)
  const [hasMore, setHasMore] = useState(false)
  const [adminData, setAdminData] = useState(null)
  const [adminOpportunities, setAdminOpportunities] = useState([])
  const [newPassword, setNewPassword] = useState('')
  const [sourceFilter, setSourceFilter] = useState('all')
  const googleBtnRef = useRef(null)

  // تب فعال و فیلدهای ویرایش پروفایل
  const [activeTab, setActiveTab] = useState('dashboard')
  const [profileName, setProfileName] = useState('')
  const [profileRole, setProfileRole] = useState('')
  const [skills, setSkills] = useState('React,Python,FastAPI,WordPress,JavaScript')
  const [keywords, setKeywords] = useState('وب,سایت,داشبورد,فروشگاه,API')

  // فیلترها
  const [stateFilter, setStateFilter] = useState('all')
  const [minScore, setMinScore] = useState(0)
  const [search, setSearch] = useState('')
  const [sortBy, setSortBy] = useState('score')

  const [loading, setLoading] = useState(false)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    localStorage.setItem('px_theme', theme)
  }, [theme])

  useEffect(() => {
    if (user) {
      localStorage.setItem('px_user', JSON.stringify(user))
      setProfileName(user.name || '')
      setProfileRole(user.specialty || user.role || '')
      setSkills(user.skills || '')
      setKeywords(user.keywords || '')
    } else {
      localStorage.removeItem('px_user')
    }
  }, [user])

  useEffect(() => {
    initLoad()
  }, [])

  useEffect(() => {
    if (backendOnline) {
      fetchOpportunities()
    }
  }, [stateFilter, minScore, search, sourceFilter, backendOnline, user])

  // رندر دکمه رسمی گوگل در صورت وجود Client ID
  useEffect(() => {
    if (!showAuthModal || !GOOGLE_CLIENT_ID || !window.google || !googleBtnRef.current) return
    window.google.accounts.id.initialize({
      client_id: GOOGLE_CLIENT_ID,
      callback: handleGoogleResponse,
    })
    window.google.accounts.id.renderButton(googleBtnRef.current, {
      theme: theme === 'dark' ? 'filled_black' : 'outline',
      size: 'large',
      width: 360,
      text: 'continue_with',
    })
  }, [showAuthModal, theme])

  async function initLoad() {
    if (!localStorage.getItem('px_token')) setUser(null)
    try {
      const res = await apiFetch('/api/health')
      if (res.ok) {
        setBackendOnline(true)
        if (user?.id) {
          const uRes = await apiFetch('/api/users/me')
          if (uRes.ok) setUser(await uRes.json())
          else { localStorage.removeItem('px_token'); setUser(null) }
        }
        await Promise.all([fetchOpportunities(), fetchRuns()])
      }
    } catch {
      setBackendOnline(false)
    }
  }

  async function handleGoogleResponse(response) {
    setError('')
    try {
      const res = await apiFetch('/api/auth/google', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ credential: response.credential }),
      })
      if (!res.ok) throw new Error('خطا در ورود با گوگل')
      const authData = await res.json()
      localStorage.setItem('px_token', authData.access_token)
      setUser(authData.user)
      setShowAuthModal(false)
      setNotice(`👋 خوش آمدی ${authData.user.name}! پروفایل گوگل تو متصل شد.`)
    } catch {
      setError('ورود با حساب گوگل ناموفق بود.')
    }
  }

  async function handleEmailLogin(e) {
    e.preventDefault(); setError(''); setNotice('')
    try {
      const register = authMode === 'register'
      const endpoint = register ? '/api/auth/register' : '/api/auth/login'
      const payload = register ? { email: loginEmail, name: loginName, password: loginPassword, specialty: loginRole } : { email: loginEmail, password: loginPassword }
      const res = await apiFetch(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail || 'ورود ناموفق بود.')
      localStorage.setItem('px_token', data.access_token)
      setUser(data.user); setShowAuthModal(false); setLoginPassword('')
      setNotice(register ? `حساب کاربری ${data.user.name} ساخته شد.` : `خوش آمدی ${data.user.name}!`)
    } catch (err) { setError(err.message || 'خطا در ورود یا ثبت‌نام.') }
  }

  async function changePassword() {
    if (newPassword.length < 10) { setError('رمز جدید باید حداقل ۱۰ کاراکتر باشد.'); return }
    const res = await apiFetch('/api/auth/set-password', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({password:newPassword}) })
    if (res.ok) { setNewPassword(''); setNotice('رمز عبور با موفقیت به‌روزرسانی شد.') } else setError('تغییر رمز عبور انجام نشد.')
  }

  async function saveProfile() {
    if (!user) {
      setShowAuthModal(true)
      return
    }
    setError('')
    setNotice('')
    try {
      const res = await apiFetch('/api/users/me', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: profileName,
          specialty: profileRole,
          skills,
          keywords,
        }),
      })
      if (res.ok) {
        const updated = await res.json()
        setUser(updated)
        setNotice('پروفایل و مهارت‌های تو ذخیره شد و فرصت‌ها دوباره امتیازدهی شدند.')
        fetchOpportunities()
      } else { setError('ذخیره پروفایل انجام نشد. دوباره وارد حساب شو.') }
    } catch {
      setError('خطا در ذخیره پروفایل.')
    }
  }

  async function fetchOpportunities(reset = true) {
    if (!user || !localStorage.getItem('px_token')) { setOpportunities([]); setHasMore(false); return }
    const offset = reset ? 0 : opportunities.length
    const params = new URLSearchParams({ state: stateFilter, min_score: String(minScore), search, source: sourceFilter, limit: '15', offset: String(offset) })
    const res = await apiFetch(`/api/opportunities?${params}`)
    if (res.ok) {
      const data = await res.json()
      setOpportunities((current) => reset ? data.items : [...current, ...data.items])
      setHasMore(data.has_more)
      setFilteredTotal(data.total)
      setDisplayedCount(reset ? data.items.length : offset + data.items.length)
    }
  }

  async function fetchAdmin() {
    const [overviewRes, opportunitiesRes] = await Promise.all([apiFetch('/api/admin/overview'), apiFetch('/api/admin/opportunities')])
    if (overviewRes.ok) setAdminData(await overviewRes.json())
    if (opportunitiesRes.ok) setAdminOpportunities(await opportunitiesRes.json())
    if (!overviewRes.ok) setError('دسترسی مدیریت فقط برای مدیر سیستم فعال است.')
  }

  useEffect(() => { if (activeTab === 'admin' && user?.account_role === 'admin') fetchAdmin() }, [activeTab, user])

  async function fetchRuns() {
    const res = await apiFetch('/api/runs')
    if (res.ok) setRuns(await res.json())
  }

  async function runAgent(isDemo = false) {
    setLoading(true)
    setError('')
    setNotice('')
    try {
      const res = await apiFetch(`/api/agent/run?demo=${isDemo}&source=all`, { method: 'POST' })
      const data = await res.json()
      if (!res.ok) throw new Error(data.detail || 'اسکن فقط برای مدیر فعال است.')
      const errors = (data.results || []).filter((x) => x.error).map((x) => `${x.source}: ${x.error}`).join(' | ')
      setNotice(errors ? `اسکن کامل شد؛ برخی منابع خطا داشتند: ${errors}` : `اسکن انجام شد: ${data.items_found} فرصت، ${data.items_new} مورد جدید.`)
      await Promise.all([fetchOpportunities(), fetchRuns()])
    } catch (err) {
      setError(err.message || 'اتصال به سرور محلی برقرار نشد.')
    } finally {
      setLoading(false)
    }
  }

  async function updateState(oppId, newState) {
    if (!user) {
      setShowAuthModal(true)
      setNotice('برای ذخیره، انجام‌شده زدن یا رد کردن پروژه‌ها، ابتدا وارد پروفایلت شو.')
      return
    }
    const res = await apiFetch(`/api/opportunities/${oppId}/state`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ user_state: newState }),
    })
    if (res.ok) fetchOpportunities()
  }

  const sortedOpportunities = [...opportunities].sort((a, b) => {
    if (sortBy === 'newest') return (b.id || 0) - (a.id || 0)
    return (b.score || 0) - (a.score || 0)
  })

  const totalCount = filteredTotal
  const completedCount = opportunities.filter((o) => o.user_state === 'completed').length
  const savedCount = opportunities.filter((o) => o.user_state === 'saved').length
  const rejectedCount = opportunities.filter((o) => o.user_state === 'rejected').length
  const newCount = opportunities.filter((o) => o.user_state === 'new').length
  const skillChips = skills.split(',').map((s) => s.trim()).filter(Boolean)

  const getMatchClass = (score) => {
    if (score >= 70) return 'px-match-pill high'
    if (score >= 40) return 'px-match-pill med'
    return 'px-match-pill low'
  }

  return (
    <div className={`px-layout ${theme === 'dark' ? 'px-dark' : ''}`} dir="rtl">
      {/* سایدبار */}
      <aside className="px-sidebar">
        <div className="px-profile">
          <div className="px-avatar" onClick={() => setShowAuthModal(true)} style={{ cursor: 'pointer' }}>
            {user?.avatar_url ? (
              <img src={user.avatar_url} alt={user.name} />
            ) : (
              (user?.name?.[0] || '؟')
            )}
            <span className="px-avatar-dot" />
          </div>
          <strong>{user ? user.name : 'کاربر مهمان'}</strong>
          <span>{user ? user.role : 'برای ذخیره، وارد شوید'}</span>
          <button
            className="px-demo-link"
            style={{ marginTop: '10px', width: '100%' }}
            onClick={() => (user ? setActiveTab('settings') : setShowAuthModal(true))}
          >
            {user ? '✏️ ویرایش پروفایل' : '🔐 ورود / ثبت‌نام با گوگل'}
          </button>
        </div>

        <nav className="px-nav">
          <button
            className={`px-nav-item ${activeTab === 'dashboard' ? 'active' : ''}`}
            onClick={() => { setActiveTab('dashboard'); setStateFilter('all') }}
          >
            <span>🏠</span> داشبورد
          </button>
          <button
            className={`px-nav-item ${activeTab === 'explore' ? 'active' : ''}`}
            onClick={() => { setActiveTab('explore'); setStateFilter('new') }}
          >
            <span>🔍</span> مرور فرصت‌ها
          </button>
          <button
            className={`px-nav-item ${activeTab === 'saved' ? 'active' : ''}`}
            onClick={() => { setActiveTab('saved'); setStateFilter('saved') }}
          >
            <span>🔖</span> پروژه‌های ذخیره‌شده
          </button>
          <button
            className={`px-nav-item ${activeTab === 'completed' ? 'active' : ''}`}
            onClick={() => { setActiveTab('completed'); setStateFilter('completed') }}
          >
            <span>✅</span> پروژه‌های انجام‌شده
          </button>
          <button
            className={`px-nav-item ${activeTab === 'settings' ? 'active' : ''}`}
            onClick={() => setActiveTab('settings')}
          >
            <span>⚙️</span> پروفایل و تنظیمات
          </button>
          {user?.account_role === 'admin' && <button className={`px-nav-item ${activeTab === 'admin' ? 'active' : ''}`} onClick={() => setActiveTab('admin')}><span>🛡️</span> مدیریت</button>}
        </nav>

        <div className="px-sidebar-footer">
          <div className="px-sys-box">
            <div className="px-sys-title">
              <span className={backendOnline ? 'px-dot-online' : 'px-dot-offline'} />
              وضعیت سیستم
            </div>
            <div className={`px-sys-state ${backendOnline ? '' : 'offline'}`}>
              {backendOnline ? 'فعال و آماده' : 'سرور خاموش است'}
            </div>
          </div>

          {user?.account_role === 'admin' && <button className="px-scan-btn" onClick={() => runAgent(false)} disabled={loading || !backendOnline}>{loading ? 'در حال اسکن...' : '🔄 جمع‌آوری فرصت‌ها'}</button>}

          {user && (
            <button
              className="px-demo-link"
              onClick={async () => { try { await apiFetch('/api/auth/logout', { method: 'POST' }) } catch {} localStorage.removeItem('px_token'); setUser(null); setNotice('از حساب کاربری خارج شدی.') }}
            >
              🚪 خروج از حساب
            </button>
          )}
        </div>
      </aside>

      {/* محتوای اصلی */}
      <main className="px-main">
        <header className="px-topbar">
          <div className="px-brand">
            <strong>Project<span>X</span></strong>
            <small>Smart Project Finder</small>
          </div>

          <div className="px-search-bar">
            <span className="px-search-icon">🔍</span>
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="جست‌وجو در پروژه‌ها، مهارت‌ها یا پلتفرم‌ها..."
            />
          </div>

          <div className="px-top-actions">
            <button
              className="px-icon-btn"
              title={theme === 'dark' ? 'تغییر به حالت روز' : 'تغییر به حالت شب'}
              onClick={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
            >
              {theme === 'dark' ? '🌙' : '☀️'}
            </button>
            <button className="px-icon-btn" title="پروفایل" onClick={() => setShowAuthModal(true)}>
              👤
            </button>
          </div>
        </header>

        {/* ۴ کارت آماری */}
        <section className="px-stats-grid">
          <div className="px-stat-card red">
            <div className="px-stat-info">
              <strong>{rejectedCount}</strong>
              <span>ردشده</span>
            </div>
            <div className="px-stat-icon">✖️</div>
          </div>
          <div className="px-stat-card yellow">
            <div className="px-stat-info">
              <strong>{savedCount}</strong>
              <span>ذخیره‌شده</span>
            </div>
            <div className="px-stat-icon">🔖</div>
          </div>
          <div className="px-stat-card green">
            <div className="px-stat-info">
              <strong>{completedCount}</strong>
              <span>انجام‌شده</span>
            </div>
            <div className="px-stat-icon">✅</div>
          </div>
          <div className="px-stat-card purple">
            <div className="px-stat-info">
              <strong>{totalCount}</strong>
              <span>کل پروژه‌ها</span>
            </div>
            <div className="px-stat-icon">🚀</div>
          </div>
        </section>

        {/* بنر خوش‌آمدگویی */}
        <section className="px-hero">
          <div className="px-hero-text">
            <h2>{user ? `سلام ${user.name}، به ProjectX خوش آمدی!` : 'به ProjectX خوش آمدید!'}</h2>
            <p>فرصت‌های پروژه‌ای ۳ هفته اخیر بر اساس مهارت‌های پروفایل تو از ۱۰۰ امتیازدهی می‌شوند.</p>
          </div>
          <button
            className="px-hero-btn"
            onClick={() => (user ? setActiveTab('settings') : setShowAuthModal(true))}
          >
            {user ? '⚙️ تنظیم مهارت‌های من' : '🔐 ورود با گوگل / ساخت پروفایل'}
          </button>
        </section>

        {notice && <div className="px-alert">{notice}</div>}
        {error && <div className="px-alert error">{error}</div>}

        {/* تب پروفایل و تنظیمات */}
        {activeTab === 'settings' && (
          <section className="px-card-box">
            <div className="px-box-header">
              <h3>⚙️ پروفایل کاربری و مهارت‌های امتیازدهی</h3>
            </div>
            {!user ? (
              <button className="px-apply-btn" style={{ maxWidth: '260px' }} onClick={() => setShowAuthModal(true)}>
                ابتدا وارد حساب کاربری شو
              </button>
            ) : (
              <>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '14px', marginBottom: '12px' }}>
                  <div className="px-filter-group">
                    <label>نام نمایشی تو</label>
                    <input type="text" value={profileName} onChange={(e) => setProfileName(e.target.value)} />
                  </div>
                  <div className="px-filter-group">
                    <label>عنوان شغلی / تخصص</label>
                    <input type="text" value={profileRole} onChange={(e) => setProfileRole(e.target.value)} />
                  </div>
                  <div className="px-filter-group">
                    <label>مهارت‌های فنی (با کاما جدا کن)</label>
                    <input type="text" value={skills} onChange={(e) => setSkills(e.target.value)} dir="ltr" />
                  </div>
                  <div className="px-filter-group">
                    <label>کلیدواژه‌های مورد علاقه (با کاما جدا کن)</label>
                    <input type="text" value={keywords} onChange={(e) => setKeywords(e.target.value)} />
                  </div>
                </div>
                <button className="px-apply-btn" style={{ maxWidth: '280px' }} onClick={saveProfile}>
                  ذخیره پروفایل و امتیازدهی مجدد
                </button>
                <div className="px-password-change"><label>تعیین یا تغییر رمز عبور</label><input type="password" minLength={10} value={newPassword} onChange={(e)=>setNewPassword(e.target.value)} placeholder="حداقل ۱۰ کاراکتر"/><button className="px-apply-btn" style={{maxWidth:240}} onClick={changePassword}>ذخیره رمز جدید</button></div>
              </>
            )}
          </section>
        )}

        {activeTab === 'admin' && user?.account_role === 'admin' && (
          <section className="px-card-box px-admin-panel">
            <div className="px-box-header"><h3>🛡️ پنل مدیریت ProjectX</h3><button className="px-link-btn" onClick={fetchAdmin}>به‌روزرسانی</button></div>
            {!adminData ? <p>در حال دریافت اطلاعات مدیریت…</p> : <>
              <div className="px-stats-grid">
                {Object.entries(adminData.counts || {}).map(([key,value]) => <div className="px-stat-card purple" key={key}><div className="px-stat-info"><strong>{value}</strong><span>{({users:'کاربران',opportunities:'فرصت‌ها',runs:'اجراها',saved:'ذخیره‌ها'})[key] || key}</span></div></div>)}
              </div>
              <h4>وضعیت منابع</h4><div className="px-admin-sources">{['ponisha','karlancer','parscoders'].map((source) => { const row=adminData.sources?.find(x=>x.source===source); return <div key={source}><strong>{({ponisha:'پونیشا',karlancer:'کارلنسر',parscoders:'پارس‌کدرز'})[source]}</strong><span>{row ? `${row.count} فرصت · آخرین دریافت ${row.last_seen || 'نامشخص'}` : 'هنوز داده‌ای ثبت نشده'}</span></div> })}</div>
              <h4>کاربران اخیر</h4><div className="px-admin-table"><table><thead><tr><th>نام</th><th>ایمیل</th><th>نوع حساب</th><th>تاریخ عضویت</th></tr></thead><tbody>{adminData.users?.map(u=><tr key={u.id}><td>{u.name}</td><td dir="ltr">{u.email}</td><td>{u.account_role==='admin'?'مدیر':'کاربر'}</td><td>{u.created_at}</td></tr>)}</tbody></table></div>
              <h4>آخرین اجراهای جمع‌آوری</h4><div className="px-admin-table"><table><thead><tr><th>منبع</th><th>وضعیت</th><th>دریافت</th><th>جدید</th><th>به‌روزرسانی</th><th>زمان</th></tr></thead><tbody>{adminData.recent_runs?.map(r=><tr key={r.id}><td>{r.source}</td><td>{r.status}</td><td>{r.items_found}</td><td>{r.items_new}</td><td>{r.items_updated}</td><td>{r.created_at}</td></tr>)}</tbody></table></div>
              <h4>فرصت‌های ثبت‌شده (آخرین ۳۰۰ مورد)</h4><div className="px-admin-table"><table><thead><tr><th>عنوان</th><th>منبع</th><th>بودجه</th><th>پیشنهادها</th><th>آخرین مشاهده</th><th>لینک</th></tr></thead><tbody>{adminOpportunities.map(o=><tr key={o.id}><td>{o.title}</td><td>{o.source}</td><td>{o.budget}</td><td>{o.proposal_count ?? 'نامشخص'}</td><td>{o.last_seen_at}</td><td><a href={o.url} target="_blank" rel="noreferrer">باز کردن</a></td></tr>)}</tbody></table></div>
              <button className="px-scan-btn" style={{maxWidth:280,marginTop:16}} onClick={()=>runAgent(false)} disabled={loading}>{loading?'در حال اجرا…':'اجرای جمع‌آوری از همه منابع'}</button>
            </>}
          </section>
        )}

        {/* بخش اصلی دو ستونه */}
        {activeTab !== 'admin' && <section className="px-content-grid">
          <aside className="px-card-box">
            <div className="px-box-header">
              <h3>🔽 فیلترها و اولویت‌ها</h3>
            </div>

            <div className="px-filter-group">
              <label>مهارت‌های پروفایل تو</label>
              <div className="px-chips">
                {skillChips.map((s, i) => (
                  <span key={i} className="px-chip">{s}</span>
                ))}
              </div>
            </div>

            <div className="px-filter-group">
              <label>وضعیت نمایش</label>
              <select value={stateFilter} onChange={(e) => setStateFilter(e.target.value)}>
                <option value="all">همه پروژه‌ها</option>
                <option value="new">جدیدها ({newCount})</option>
                <option value="saved">ذخیره‌شده‌ها ⭐ ({savedCount})</option>
                <option value="completed">انجام‌شده‌ها ✅ ({completedCount})</option>
                <option value="rejected">ردشده‌ها ({rejectedCount})</option>
              </select>
            </div>

            <div className="px-filter-group">
              <label>منبع فرصت</label>
              <select value={sourceFilter} onChange={(e) => setSourceFilter(e.target.value)}>
                <option value="all">همه منابع</option><option value="ponisha">پونیشا</option><option value="karlancer">کارلنسر</option><option value="parscoders">پارس‌کدرز</option>
              </select>
            </div>
            <div className="px-filter-group">
              <label>حداقل امتیاز تطابق: {minScore} / 100</label>
              <input
                type="range"
                min="0"
                max="90"
                step="10"
                value={minScore}
                onChange={(e) => setMinScore(Number(e.target.value))}
                style={{ width: '100%', accentColor: '#6355e8' }}
              />
            </div>

            <div className="px-filter-group">
              <label>اولویت نمایش</label>
              <div className="px-radio-list">
                <div className={`px-radio-item ${sortBy === 'score' ? 'active' : ''}`} onClick={() => setSortBy('score')}>
                  <span>●</span> مرتبط‌ترین‌ها (بالاترین امتیاز)
                </div>
                <div className={`px-radio-item ${sortBy === 'newest' ? 'active' : ''}`} onClick={() => setSortBy('newest')}>
                  <span>●</span> جدیدترین‌ها
                </div>
              </div>
            </div>

            <button className="px-apply-btn" onClick={fetchOpportunities}>اعمال فیلترها</button>
          </aside>

          <div className="px-card-box">
            <div className="px-box-header">
              <h3>پیشنهادهای ویژه برای شما ✨</h3>
              <button className="px-link-btn" onClick={() => { setStateFilter('all'); setMinScore(0); setSearch('') }}>
                مشاهده همه
              </button>
            </div>

            {!user ? (
              <div className="px-empty-state"><p>برای مشاهده فرصت‌ها و ذخیره‌سازی شخصی، وارد حساب کاربری شو.</p><button className="px-apply-btn" onClick={() => setShowAuthModal(true)}>ورود / ثبت‌نام</button></div>
            ) : sortedOpportunities.length === 0 ? (
              <p style={{ color: '#8b94ad', fontSize: '13.5px', textAlign: 'center', padding: '30px 0' }}>
                پروژه‌ای با این فیلتر یافت نشد. از سایدبار روی «🔄 شروع اسکن جدید» کلیک کن.
              </p>
            ) : (
              <div className="px-projects-list">
                {sortedOpportunities.map((opp) => (
                  <article key={opp.id} className={`px-project-row ${opp.user_state === 'rejected' ? 'rejected' : ''}`}>
                    <div className="px-project-main">
                      <div className={`px-source-logo ${opp.source.includes('ponisha') ? 'ponisha' : ''}`}>
                        {({ponisha:'پ',karlancer:'ک',parscoders:'پ'})[opp.source] || '؟'}
                      </div>
                      <div className="px-project-info">
                        <h4>{opp.title}</h4><small className="px-source-label">{({ponisha:'پونیشا',karlancer:'کارلنسر',parscoders:'پارس‌کدرز'})[opp.source] || opp.source}</small>
                        <p>{opp.description}</p>
                        <div className="px-chips">
                          {opp.skills?.map((sk, idx) => (
                            <span key={idx} className="px-chip">{sk}</span>
                          ))}
                        </div>
                      </div>
                    </div>

                    <div className="px-project-meta">
                      <span className={getMatchClass(opp.score)}>
                        {opp.score >= 70 ? `مناسب برای شما (${opp.score})` : `امتیاز: ${opp.score} / 100`}
                      </span>
                      <span className="px-budget">{opp.budget}</span><small>{opp.age_days == null ? 'زمان انتشار: نامشخص' : `انتشار: ${opp.age_days} روز قبل`}</small><small>{opp.proposal_count == null ? 'تعداد پیشنهاد: نامشخص' : `تعداد پیشنهاد: ${opp.proposal_count}`}</small><details className="px-score-details"><summary>دلایل امتیاز</summary>{opp.score_reasons?.map((r,i)=><div key={i}>{r.points > 0 ? `+${r.points}` : '۰'} · {r.label}{r.details ? `: ${r.details}` : ''}</div>)}</details>
                    </div>

                    <div className="px-project-actions">
                      <button
                        className={`px-star-btn ${opp.user_state === 'saved' ? 'saved' : ''}`}
                        title="ذخیره برای بعد"
                        onClick={() => updateState(opp.id, opp.user_state === 'saved' ? 'new' : 'saved')}
                      >
                        {opp.user_state === 'saved' ? '★' : '☆'}
                      </button>
                      <button
                        className={`px-star-btn ${opp.user_state === 'completed' ? 'done' : ''}`}
                        title="علامت‌گذاری به‌عنوان انجام‌شده"
                        onClick={() => updateState(opp.id, opp.user_state === 'completed' ? 'new' : 'completed')}
                      >
                        ✓
                      </button>
                      <button
                        className="px-star-btn"
                        title="رد کردن"
                        onClick={() => updateState(opp.id, opp.user_state === 'rejected' ? 'new' : 'rejected')}
                      >
                        ✕
                      </button>
                      <a href={opp.url} target="_blank" rel="noreferrer" className="px-detail-btn">
                        مشاهده جزئیات ←
                      </a>
                    </div>
                  </article>
                ))}
              </div>
            )}
            <div className="px-pagination" aria-live="polite">
              <span>{opportunities.length} مورد از {filteredTotal} مورد نمایش داده شده</span>
              {hasMore && <button className="px-apply-btn" style={{ maxWidth: 240, marginTop: 12 }} onClick={() => fetchOpportunities(false)}>نمایش ۱۵ مورد بیشتر</button>}
            </div>
          </div>
        </section>}

        {/* ۳ ویجت پایین */}
        <section className="px-bottom-grid">
          <div className="px-card-box">
            <div className="px-box-header">
              <h3>🕒 فعالیت‌های اخیر</h3>
            </div>
            <ul className="px-activity-list">
              {runs.length === 0 ? (
                <li>هنوز اسکنی ثبت نشده است.</li>
              ) : (
                runs.slice(0, 3).map((r) => (
                  <li key={r.id}>
                    <span>• اسکن {r.source} ({r.items_found} مورد)</span>
                    <small>{r.status}</small>
                  </li>
                ))
              )}
            </ul>
          </div>

          <div className="px-card-box">
            <div className="px-box-header">
              <h3>📈 آمار کلی تطابق</h3>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <div>
                <strong style={{ fontSize: '22px', color: '#22c55e' }}>
                  {totalCount > 0 ? Math.round((opportunities.filter((o) => o.score >= 60).length / totalCount) * 100) : 0}%
                </strong>
                <div style={{ fontSize: '12px', color: '#8b94ad' }}>نسبت پروژه‌های مناسب تو</div>
              </div>
              <svg width="110" height="45" viewBox="0 0 110 45">
                <polyline fill="none" stroke="#6355e8" strokeWidth="2.5" points="5,38 25,28 45,32 65,16 85,22 105,8" />
              </svg>
            </div>
          </div>

          <div className="px-card-box">
            <div className="px-box-header">
              <h3>📡 وضعیت منابع</h3>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <div>
                <strong style={{ fontSize: '18px', color: '#22c55e' }}>۳ منبع تعریف‌شده (تست زنده لازم)</strong>
                <div style={{ fontSize: '12px', color: '#8b94ad', marginTop: '4px' }}>
                  پونیشا · کارلنسر · پارس‌کدرز | پروفایل: {user ? user.email : 'مهمان'}
                </div>
              </div>
              {user?.account_role === 'admin' ? <button className="px-link-btn" onClick={() => runAgent(false)}>جمع‌آوری ←</button> : <button className="px-link-btn" onClick={() => fetchOpportunities()}>تازه‌سازی ←</button>}
            </div>
          </div>
        </section>
      </main>

      {/* پنجره ورود با گوگل / ایمیل */}
      {showAuthModal && (
        <div className="px-modal-backdrop" onClick={() => setShowAuthModal(false)}>
          <div className="px-modal" onClick={(e) => e.stopPropagation()}>
            <h3>{authMode === 'register' ? 'ساخت حساب کاربری' : 'ورود به ProjectX'}</h3>
            <p>با ورود به حساب کاربری، مهارت‌ها، پروژه‌های ذخیره‌شده و انجام‌شده مختص خودت در دیتابیس ذخیره می‌شوند.</p>

            {GOOGLE_CLIENT_ID ? (
              <div ref={googleBtnRef} style={{ display: 'flex', justifyContent: 'center', marginBottom: '12px' }} />
            ) : (
              <div className="px-alert" style={{ marginBottom: '14px', fontSize: '11.5px' }}>
                💡 برای فعال شدن دکمه رسمی <strong>Continue with Google</strong>، کافی است کلید <code>VITE_GOOGLE_CLIENT_ID</code> را از Google Cloud در فایل <code>.env</code> قرار دهی. فعلاً با فرم زیر فوری وارد شو:
              </div>
            )}

            <div className="px-divider">ورود یا ثبت‌نام با ایمیل</div>

            <form onSubmit={handleEmailLogin}>
              {authMode === 'register' && <div className="px-filter-group">
                <label>نام نمایشی</label>
                <input
                  type="text"
                  required
                  value={loginName}
                  onChange={(e) => setLoginName(e.target.value)}
                  placeholder="نام شما"
                />
              </div>}
              <div className="px-filter-group">
                <label>ایمیل</label>
                <input
                  type="email"
                  required
                  dir="ltr"
                  value={loginEmail}
                  onChange={(e) => setLoginEmail(e.target.value)}
                  placeholder="example@gmail.com"
                />
              </div>
              {authMode === 'register' && <div className="px-filter-group">
                <label>تخصص</label>
                <input
                  type="text"
                  value={loginRole}
                  onChange={(e) => setLoginRole(e.target.value)}
                  placeholder="برنامه‌نویس وب"
                />
              </div>}
              <div className="px-filter-group"><label>رمز عبور (حداقل ۱۰ کاراکتر)</label><input type="password" minLength={10} required value={loginPassword} onChange={(e)=>setLoginPassword(e.target.value)} autoComplete={authMode === 'register' ? 'new-password' : 'current-password'} /></div>
              <div style={{ display: 'flex', gap: '8px', marginTop: '14px' }}>
                <button type="submit" className="px-apply-btn">{authMode === 'register' ? 'ساخت حساب' : 'ورود'}</button>
                <button
                  type="button"
                  className="px-star-btn"
                  style={{ width: '90px' }}
                  onClick={() => setShowAuthModal(false)}
                >
                  بستن
                </button>
              </div>
            </form>
            <button type="button" className="px-link-btn" style={{ marginTop: 12 }} onClick={() => setAuthMode(authMode === 'login' ? 'register' : 'login')}>{authMode === 'login' ? 'حساب نداری؟ ثبت‌نام کن' : 'قبلاً حساب ساختی؟ وارد شو'}</button>
          </div>
        </div>
      )}
    </div>
  )
}

export default App