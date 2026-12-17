import { useEffect, useRef, useState } from 'react'
import Icon from './Icon'
import { useApp } from '../context/AppContext'
import { href, useRoute } from '../lib/router'
import { runNaturalSearch } from '../lib/naturalSearch'
import { baseUrl, faNum } from '../lib/format'

export default function Header() {
  const { user, savedCount, setMobileMenu, openAuth, logout, theme, setTheme } = useApp()
  const route = useRoute()
  const [q, setQ] = useState('')
  const [menuOpen, setMenuOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const menuRef = useRef(null)

  useEffect(() => { setQ(route.path === '/search' ? route.params.q || '' : '') }, [route.path, route.params.q])
  useEffect(() => { setMenuOpen(false) }, [route.raw])
  useEffect(() => {
    if (!menuOpen) return
    const close = (e) => { if (menuRef.current && !menuRef.current.contains(e.target)) setMenuOpen(false) }
    const esc = (e) => { if (e.key === 'Escape') setMenuOpen(false) }
    document.addEventListener('mousedown', close); document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', esc) }
  }, [menuOpen])

  // جست‌وجوی هدر از همان مسیر مشترک جست‌وجوی طبیعی عبور می‌کند؛
  // متن خام هرگز مستقیماً به q تبدیل نمی‌شود و فیلترهای قبلی حفظ می‌شوند.
  const submit = async (e) => {
    e.preventDefault()
    const text = q.trim()
    if (!text || busy) return
    setBusy(true)
    try {
      const result = await runNaturalSearch(text, route.params)
      if (result.ok) {
        setQ('')
      } else if (result.notice) {
        alert(result.notice)
      }
    } catch (err) {
      alert(err.message || 'جست‌وجو انجام نشد.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <header className="px-header">
      <div className="px-header__inner">
        <button type="button" className="px-iconbtn px-header__menu" aria-label="باز کردن منو" onClick={() => setMobileMenu(true)}>
          <Icon name="menu" size={22} />
        </button>

        <a className="px-logo" href="#/" aria-label="ProjectX — بازگشت به صفحه‌ی اصلی">
          <img src={baseUrl('brand/projectx-logo-header.png')} alt="ProjectX" width="61" height="44" />
        </a>

        <form className="px-search" role="search" onSubmit={submit}>
          <Icon name="search" size={20} className="px-search__icon" />
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} enterKeyHint="search"
            placeholder="جست‌وجوی فرصت‌ها و مهارت‌ها…" aria-label="جست‌وجو در فرصت‌ها" />
          <button type="submit" className="px-search__btn" disabled={busy} aria-label="جست‌وجو"><Icon name="search" size={18} /><span>جست‌وجو</span></button>
        </form>

        <div className="px-header__actions">
          <a className="px-hbtn" href={href('/saved')} aria-label="ذخیره‌ها" title="ذخیره‌ها">
            <Icon name="star" size={21} />
            <span className="px-hbtn__label">ذخیره‌ها</span>
            {user && savedCount > 0 && <span className="px-hbtn__badge">{faNum(savedCount)}</span>}
          </a>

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
                <div className="px-menu__who"><strong>{user.name}</strong><span dir="ltr">{user.email}</span></div>
                <a role="menuitem" href="#/profile"><Icon name="user-round" size={18} />پروفایل من</a>
                <a role="menuitem" href="#/saved"><Icon name="star" size={18} />ذخیره‌ها</a>
                <a role="menuitem" href="#/settings"><Icon name="settings" size={18} />تنظیمات</a>
                {user.account_role === 'admin' && <a role="menuitem" href="#/admin"><Icon name="shield-check" size={18} />مدیریت</a>}
                <button role="menuitem" type="button" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>
                  <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={18} />{theme === 'dark' ? 'حالت روشن' : 'حالت تیره'}
                </button>
                <button role="menuitem" type="button" className="is-danger" onClick={logout}><Icon name="log-out" size={18} />خروج از حساب</button>
              </div>
            )}
          </div>
        </div>
      </div>
    </header>
  )
}
