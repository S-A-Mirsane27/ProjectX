import { useEffect } from 'react'
import Icon from './Icon'
import { useApp } from '../context/AppContext'
import { useRoute } from '../lib/router'

export default function Sidebar() {
  const { user, sidebarOpen, setSidebarOpen, mobileMenu, setMobileMenu, logout, openAuth } = useApp()
  const route = useRoute()

  useEffect(() => { setMobileMenu(false) }, [route.raw, setMobileMenu])
  useEffect(() => {
    if (!mobileMenu) return
    const esc = (e) => { if (e.key === 'Escape') setMobileMenu(false) }
    document.addEventListener('keydown', esc); return () => document.removeEventListener('keydown', esc)
  }, [mobileMenu, setMobileMenu])

  const items = [
    { key: 'home', label: 'خانه', icon: 'house', to: '/', active: route.path === '/' },
    { key: 'smart-search', label: 'جست‌وجوی هوشمند', icon: 'sparkles', to: '/search?nl=1', active: route.path === '/search' },
    { key: 'sources', label: 'منابع', icon: 'globe', to: '/sources', active: route.path === '/sources' },
    { key: 'profile', label: 'پروفایل', icon: 'user-round', to: '/profile', active: route.path === '/profile' },
    { key: 'settings', label: 'تنظیمات', icon: 'settings', to: '/settings', active: route.path === '/settings' },
  ]
  if (user?.account_role === 'admin') items.push({ key: 'admin', label: 'مدیریت', icon: 'shield-check', to: '/admin', active: route.path === '/admin' })

  return (
    <>
      {mobileMenu && <div className="px-backdrop" onClick={() => setMobileMenu(false)} aria-hidden="true" />}
      <aside className={`px-sidebar ${sidebarOpen ? 'is-open' : 'is-closed'} ${mobileMenu ? 'is-drawer-open' : ''}`} aria-label="منوی اصلی">
        <div className="px-sidebar__head">
          <button type="button" className="px-sidebar__toggle" onClick={() => setSidebarOpen((v) => !v)}
            aria-expanded={sidebarOpen} aria-label={sidebarOpen ? 'بستن منو' : 'باز کردن منو'} title={sidebarOpen ? 'بستن منو' : 'باز کردن منو'}>
            <Icon name={sidebarOpen ? 'panel-right-close' : 'panel-right-open'} size={20} />
          </button>
          <span className="px-sidebar__title">منو</span>
          <button type="button" className="px-sidebar__close" onClick={() => setMobileMenu(false)} aria-label="بستن منو"><Icon name="x" size={20} /></button>
        </div>

        <nav className="px-sidebar__nav">
          {items.map((it) => (
            <a key={it.key} href={`#${it.to}`} className={`px-nav ${it.active ? 'is-active' : ''}`} title={it.label} aria-current={it.active ? 'page' : undefined}>
              <Icon name={it.icon} size={21} /><span className="px-nav__label">{it.label}</span>
            </a>
          ))}
        </nav>

        <div className="px-sidebar__foot">
          {user ? (
            <button type="button" className="px-nav px-nav--danger" onClick={logout} title="خروج">
              <Icon name="log-out" size={21} /><span className="px-nav__label">خروج</span>
            </button>
          ) : (
            <button type="button" className="px-nav" onClick={() => openAuth('login')} title="ورود / ثبت‌نام">
              <Icon name="user" size={21} /><span className="px-nav__label">ورود / ثبت‌نام</span>
            </button>
          )}
        </div>
      </aside>
    </>
  )
}
