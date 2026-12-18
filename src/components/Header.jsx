import { useEffect, useRef, useState } from 'react'
import Icon from './Icon'
import { useApp } from '../context/AppContext'
import { href, useRoute } from '../lib/router'
import { runNaturalSearch } from '../lib/naturalSearch'
import { baseUrl, faNum } from '../lib/format'
import { getRecognitionCtor, useSpeechInput } from '../lib/useSpeech'

export default function Header() {
  const { user, savedCount, openAuth, logout, theme, setTheme } = useApp()
  const route = useRoute()
  const [q, setQ] = useState('')
  const [menuOpen, setMenuOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const menuRef = useRef(null)
  const inputRef = useRef(null)

  const speech = useSpeechInput({
    onInterim: (value) => setQ(value),
    onFinal: (value) => {
      setQ(value)
      // اجرای خودکار پس از گفتار
      setTimeout(() => { runSearch(value) }, 800)
    },
  })

  useEffect(() => { setQ(route.path === '/search' ? route.params.q || '' : '') }, [route.path, route.params.q])
  useEffect(() => { setMenuOpen(false) }, [route.raw])
  useEffect(() => {
    if (!menuOpen) return
    const close = (e) => { if (menuRef.current && !menuRef.current.contains(e.target)) setMenuOpen(false) }
    const esc = (e) => { if (e.key === 'Escape') setMenuOpen(false) }
    document.addEventListener('mousedown', close); document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', esc) }
  }, [menuOpen])

  const runSearch = async (textArg) => {
    const text = (textArg ?? q).trim()
    if (!text || busy) return
    setBusy(true)
    try {
      const result = await runNaturalSearch(text, route.params)
      if (result.ok) { setQ('') }
      else if (result.notice) { alert(result.notice) }
    } catch (err) { alert(err.message || 'جست‌وجو انجام نشد.') }
    finally { setBusy(false) }
  }

  const submit = (e) => { e.preventDefault(); runSearch() }

  const onMic = () => {
    if (speech.listening) { speech.stop(); return }
    speech.start()
  }

  const toggleTheme = () => setTheme(theme === 'dark' ? 'light' : 'dark')

  return (
    <header className="px-header">
      <div className="px-header__inner">
        {/* لوگو سمت چپ */}
        <a className="px-logo" href="#/" aria-label="ProjectX — بازگشت به صفحه‌ی اصلی">
          <img src={baseUrl('brand/projectx-logo-header.png')} alt="ProjectX" width="61" height="44" />
        </a>

        {/* نوار جست‌وجوی مرکزی با میکروفون */}
        <form className="px-search" role="search" onSubmit={submit}>
          <Icon name="search" size={20} className="px-search__icon" />
          <input
            ref={inputRef}
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            enterKeyHint="search"
            placeholder="جست‌وجوی فرصت‌ها و مهارت‌ها…"
            aria-label="جست‌وجو در فرصت‌ها"
            maxLength={500}
          />
          {/* دکمه میکروفون داخل نوار جست‌وجو */}
          <button
            type="button"
            className={`px-search__mic${speech.listening ? ' is-live' : ''}`}
            onClick={onMic}
            aria-pressed={speech.listening}
            aria-label={speech.listening ? 'پایان ضبط' : 'جست‌وجو با صدا'}
            title={getRecognitionCtor() ? (speech.listening ? 'پایان ضبط' : 'جست‌وجو با صدا (فارسی)') : 'این مرورگر از تشخیص گفتار پشتیبانی نمی‌کند'}
            disabled={!getRecognitionCtor()}
          >
            <Icon name={speech.listening ? 'square' : 'mic'} size={18} />
          </button>
          <button type="submit" className="px-search__btn" disabled={busy} aria-label="جست‌وجو">
            <Icon name="search" size={18} /><span>جست‌وجو</span>
          </button>
        </form>

        {/* آیکون‌های سمت راست: فیلتر، ذخیره‌ها، تغییر حالت، حساب */}
        <div className="px-header__actions">
          {/* دکمه فیلتر - رفتن به صفحه نتایج با فیلترها */}
          <a
            className="px-iconbtn px-header__filter"
            aria-label="فیلترها"
            title="فیلترها"
            href={href('/search')}
          >
            <Icon name="sliders-horizontal" size={20} />
          </a>

          {/* دکمه ذخیره‌ها */}
          <a className="px-hbtn px-header__saved" href={href('/saved')} aria-label="ذخیره‌ها" title="ذخیره‌ها">
            <Icon name="bookmark" size={20} />
            {user && savedCount > 0 && <span className="px-hbtn__badge">{faNum(savedCount)}</span>}
          </a>

          {/* دکمه تغییر Theme */}
          <button
            type="button"
            className="px-iconbtn px-header__theme"
            aria-label={theme === 'dark' ? 'حالت روشن' : 'حالت تیره'}
            title={theme === 'dark' ? 'حالت روشن' : 'حالت تیره'}
            onClick={toggleTheme}
          >
            <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={20} />
          </button>

          {/* منوی حساب کاربری */}
          <div className="px-account" ref={menuRef}>
            {user ? (
              <button type="button" className="px-hbtn px-hbtn--user" aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => setMenuOpen((v) => !v)}>
                <span className="px-avatar">{user.avatar_url ? <img src={user.avatar_url} alt="" referrerPolicy="no-referrer" /> : (user.name?.[0] || '؟')}</span>
                <span className="px-hbtn__label px-hbtn__name">{user.name}</span>
                <Icon name="chevron-down" size={16} className="px-hbtn__chev" />
              </button>
            ) : (
              <button type="button" className="px-hbtn" onClick={() => openAuth('login')}>
                <Icon name="user" size={21} /><span className="px-hbtn__label">ورود / ثبت‌نام</span>
              </button>
            )}
            {menuOpen && user && (
              <div className="px-menu" role="menu">
                <div className="px-menu__who"><strong>{user.name}</strong><span dir="ltr">{user.username || '@' + (user.name?.replace(/\s+/g, '').toLowerCase() || 'user')}</span></div>
                <a role="menuitem" href="#/profile"><Icon name="user-round" size={18} />پروفایل من</a>
                <a role="menuitem" href="#/saved"><Icon name="bookmark" size={18} />ذخیره‌ها</a>
                <a role="menuitem" href="#/settings"><Icon name="settings" size={18} />تنظیمات</a>
                <a role="menuitem" href="#/sources"><Icon name="globe" size={18} />منابع</a>
                {user.account_role === 'admin' && <a role="menuitem" href="#/admin"><Icon name="shield-check" size={18} />مدیریت</a>}
                <button role="menuitem" type="button" className="is-danger" onClick={logout}><Icon name="log-out" size={18} />خروج از حساب</button>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* نمایش خطا/وضعیت گفتار */}
      {speech.error && (
        <div className="px-header__speech-error" role="alert">
          <Icon name="triangle-alert" size={16} /><span>{speech.error}</span>
          <button type="button" className="px-linkbtn" onClick={speech.clearError}>بستن</button>
        </div>
      )}
      {speech.listening && (
        <div className="px-header__speech-live" role="status" aria-live="polite">
          <Icon name="mic" size={16} />
          <span>{speech.interim || 'در حال گوش دادن…'}</span>
          <button type="button" className="px-linkbtn" onClick={() => { speech.cancel(); setQ('') }}>لغو</button>
        </div>
      )}
    </header>
  )
}
