import { useEffect } from 'react'
import Icon from './Icon'
import FilterPanel from './FilterPanel'
import { useApp } from '../context/AppContext'

// پنل فیلتر سمت راست: فقط فیلترهای محتوا (فرصت‌ها و پروژه‌ها)
// لینک‌های ناوبری به منوی حساب کاربری منتقل شده‌اند.
export default function Sidebar({ params, patch, onReset, facets, user, activeCount }) {
  const { sidebarOpen, setSidebarOpen, mobileMenu, setMobileMenu } = useApp()

  useEffect(() => { setMobileMenu(false) }, [setMobileMenu])
  useEffect(() => {
    if (!mobileMenu) return
    const esc = (e) => { if (e.key === 'Escape') setMobileMenu(false) }
    document.addEventListener('keydown', esc); return () => document.removeEventListener('keydown', esc)
  }, [mobileMenu, setMobileMenu])

  // در موبایل: Drawer از سمت راست
  // در دسکتاپ: پنل ثابت سمت راست
  const isOpen = mobileMenu || sidebarOpen

  return (
    <>
      {mobileMenu && <div className="px-backdrop" onClick={() => setMobileMenu(false)} aria-hidden="true" />}
      <aside
        className={`px-sidebar px-filter-panel ${isOpen ? 'is-open' : 'is-closed'} ${mobileMenu ? 'is-drawer-open' : ''}`}
        aria-label="فیلترها"
      >
        <div className="px-sidebar__head">
          <button
            type="button"
            className="px-sidebar__toggle"
            onClick={() => setSidebarOpen((v) => !v)}
            aria-expanded={sidebarOpen}
            aria-label={sidebarOpen ? 'بستن فیلترها' : 'باز کردن فیلترها'}
            title={sidebarOpen ? 'بستن فیلترها' : 'باز کردن فیلترها'}
          >
            <Icon name={sidebarOpen ? 'panel-right-close' : 'panel-right-open'} size={20} />
          </button>
          <span className="px-sidebar__title">فیلترها</span>
          <button type="button" className="px-sidebar__close" onClick={() => setMobileMenu(false)} aria-label="بستن فیلترها">
            <Icon name="x" size={20} />
          </button>
        </div>

        <div className="px-sidebar__body">
          <FilterPanel
            params={params}
            patch={patch}
            onReset={onReset}
            facets={facets}
            user={user}
            activeCount={activeCount}
          />
        </div>
      </aside>
    </>
  )
}
