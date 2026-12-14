import Icon from '../components/Icon'
import CategoryImage from '../components/CategoryImage'
import { useApp } from '../context/AppContext'
import { CATEGORIES } from '../lib/taxonomy'
import { href } from '../lib/router'
import { faNum } from '../lib/format'

export default function CategoriesPage() {
  const { facets } = useApp()
  const slugs = Object.keys(CATEGORIES)
  return (
    <div className="px-page">
      <div className="px-page__head"><h1>همه دسته‌بندی‌ها</h1><p>با انتخاب هر دسته، فقط فرصت‌های مرتبط با همان موضوع نمایش داده می‌شود.</p></div>
      <div className="px-catgrid" role="list">
        {slugs.map((slug) => {
          const n = facets?.categories?.[slug]
          return (
            <a role="listitem" key={slug} className="px-catcard" href={href('/search', { category: slug, title: CATEGORIES[slug].label })}>
              <div className="px-catcard__img"><CategoryImage slug={slug} /></div>
              <div className="px-catcard__body"><span><Icon name={CATEGORIES[slug].icon} size={16} />{CATEGORIES[slug].label}</span>
                {n != null && <small>{faNum(n)} فرصت</small>}</div>
            </a>
          )
        })}
      </div>
    </div>
  )
}
