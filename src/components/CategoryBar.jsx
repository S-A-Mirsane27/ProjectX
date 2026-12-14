import Icon from './Icon'
import { NAV_CATEGORIES } from '../lib/taxonomy'
import { href, useRoute } from '../lib/router'

export default function CategoryBar() {
  const route = useRoute()
  const active = route.path === '/search' ? route.params.category || '' : null
  return (
    <nav className="px-catbar" aria-label="دسته‌بندی‌های اصلی">
      <div className="px-catbar__scroll">
        {NAV_CATEGORIES.map((c) => {
          const value = c.slugs.join(',')
          return (
            <a key={c.label} href={href('/search', { category: value, title: c.label })} className={`px-catbar__item ${active === value ? 'is-active' : ''}`}>
              <Icon name={c.icon} size={17} />{c.label}
            </a>
          )
        })}
        <a href="#/categories" className={`px-catbar__item px-catbar__item--all ${route.path === '/categories' ? 'is-active' : ''}`}>
          <Icon name="layout-grid" size={17} />همه دسته‌بندی‌ها
        </a>
      </div>
    </nav>
  )
}
