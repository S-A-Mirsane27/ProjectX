import { useRef, useState, useEffect } from 'react'
import Icon from '../components/Icon'
import CategoryImage from '../components/CategoryImage'
import OpportunityCard from '../components/OpportunityCard'
import { useApp } from '../context/AppContext'
import { useOpps } from '../lib/useOpps'
import { ALL_QUICK_GROUPS, HOME_ROWS, MIN_ROW_ITEMS } from '../lib/taxonomy'
import { href } from '../lib/router'
import { faNum } from '../lib/format'

// ردیف افقی قابل پیمایش با دکمه‌های فلش
function HorizontalRow({ title, items, emptyHint }) {
  const scrollRef = useRef(null)
  const [canScrollLeft, setCanScrollLeft] = useState(false)
  const [canScrollRight, setCanScrollRight] = useState(true)

  const checkScroll = () => {
    const el = scrollRef.current
    if (!el) return
    setCanScrollLeft(el.scrollLeft > 10)
    setCanScrollRight(el.scrollLeft < el.scrollWidth - el.clientWidth - 10)
  }

  useEffect(() => {
    checkScroll()
    const el = scrollRef.current
    if (!el) return
    el.addEventListener('scroll', checkScroll, { passive: true })
    window.addEventListener('resize', checkScroll)
    return () => { el.removeEventListener('scroll', checkScroll); window.removeEventListener('resize', checkScroll) }
  }, [])

  const scroll = (dir) => {
    const el = scrollRef.current
    if (!el) return
    const amount = el.clientWidth * 0.8
    el.scrollBy({ left: dir * amount, behavior: 'smooth' })
  }

  if (!items.length) return null

  return (
    <section className="px-section px-hrow-section">
      <div className="px-section__head">
        <h2>{title}</h2>
      </div>
      <div className="px-hrow-wrap">
        {canScrollLeft && (
          <button type="button" className="px-hrow-arrow px-hrow-arrow--start" onClick={() => scroll(-1)} aria-label="اسکرول به چپ">
            <Icon name="chevron-right" size={20} />
          </button>
        )}
        <div className="px-hrow" ref={scrollRef} role="list">
          {items.map((opp) => (
            <div key={opp.id} className="px-hrow__cell" role="listitem">
              <OpportunityCard opp={opp} />
            </div>
          ))}
        </div>
        {canScrollRight && (
          <button type="button" className="px-hrow-arrow px-hrow-arrow--end" onClick={() => scroll(1)} aria-label="اسکرول به راست">
            <Icon name="chevron-left" size={20} />
          </button>
        )}
      </div>
      {emptyHint && <p className="px-hrow__hint">{emptyHint}</p>}
    </section>
  )
}

// ردیف دسته‌بندی افقی
function CategoryRow({ row, enabled }) {
  const feed = useOpps({ sort: 'priority', category: row.slugs.join(',') }, { enabled })
  if (!feed.loading && !feed.items.length) return null

  return (
    <HorizontalRow
      title={row.title}
      items={feed.items}
      emptyHint={feed.loading ? 'در حال بارگذاری…' : null}
    />
  )
}

// ردیف ویژه با کارت‌های بزرگ‌تر
function FeaturedRow({ title, params, enabled }) {
  const feed = useOpps(params, { enabled })
  if (!feed.loading && !feed.items.length) return null

  return (
    <section className="px-section px-featured-section">
      <div className="px-section__head">
        <div>
          <h2><Icon name="sparkles" size={20} className="px-featured-icon" />{title}</h2>
          <p>بر اساس مهارت‌ها و کلیدواژه‌های پروفایل تو</p>
        </div>
        <a className="px-linkbtn" href={href('/search', { sort: 'priority' })}>
          مشاهده همه<Icon name="chevron-left" size={16} />
        </a>
      </div>
      <div className="px-hrow-wrap">
        <div className="px-hrow px-hrow--featured" role="list">
          {feed.items.slice(0, 10).map((opp) => (
            <div key={opp.id} className="px-hrow__cell px-hrow__cell--featured" role="listitem">
              <OpportunityCard opp={opp} featured />
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}

// ردیف دسته‌بندی‌ها با تصاویر
function CategoryTiles() {
  return (
    <section className="px-section">
      <div className="px-section__head">
        <h2>دسته‌بندی‌ها</h2>
        <a className="px-linkbtn" href="#/categories">همه دسته‌بندی‌ها<Icon name="chevron-left" size={16} /></a>
      </div>
      <div className="px-hrow-wrap">
        <div className="px-hrow px-hrow--cats" role="list">
          {ALL_QUICK_GROUPS.map((g) => (
            <a
              key={g.key}
              className="px-hrow__cell px-hrow__cell--cat"
              href={href('/search', { category: g.slugs.join(','), title: g.label })}
              role="listitem"
            >
              <div className="px-cat-tile">
                <div className="px-cat-tile__img">
                  <CategoryImage slug={g.image} />
                </div>
                <span className="px-cat-tile__label">{g.label}</span>
              </div>
            </a>
          ))}
        </div>
      </div>
    </section>
  )
}

export default function HomePage() {
  const { user, openAuth, facets, backendOnline } = useApp()
  const enabled = !!user && backendOnline === true
  const rows = facets ? HOME_ROWS.filter((r) => r.slugs.reduce((n, s) => n + (facets.categories?.[s] || 0), 0) >= MIN_ROW_ITEMS) : []

  return (
    <div className="px-home">
      {/* Hero Section */}
      <section className="px-hero">
        <div className="px-hero__text">
          <h1>فرصت مناسب بعدی‌ات را پیدا کن</h1>
          <p>بهترین پروژه‌های فریلنسری را از منابع مختلف پیدا کن، مقایسه کن و فرصت‌های مناسب مهارت‌هایت را انتخاب کن.</p>
          <div className="px-hero__actions">
            <a className="px-btn px-btn--light" href={href('/search')}>مشاهده فرصت‌ها<Icon name="arrow-left" size={18} /></a>
            {!user && <button type="button" className="px-btn px-btn--ghost" onClick={() => openAuth('register')}>ساخت حساب رایگان</button>}
          </div>
          {facets && <ul className="px-hero__facts"><li><strong>{faNum(facets.total)}</strong> فرصت</li><li><strong>{faNum(Object.keys(facets.sources || {}).length)}</strong> منبع</li></ul>}
        </div>
      </section>

      {/* دسته‌بندی‌ها — ردیف افقی */}
      <CategoryTiles />

      {user ? (
        <>
          {/* پیشنهادهای ویژه برای شما */}
          <FeaturedRow title="پیشنهادهای ویژه برای شما" params={{ sort: 'priority' }} enabled={enabled} />

          {/* ردیف‌های افقی دسته‌بندی */}
          {rows.map((r) => <CategoryRow key={r.key} row={r} enabled={enabled} />)}

          {/* جدیدترین فرصت‌ها */}
          <FeaturedRow title="جدیدترین فرصت‌ها" params={{ sort: 'newest' }} enabled={enabled} />
        </>
      ) : (
        <section className="px-cta">
          <Icon name="sparkles" size={30} />
          <div><h2>فرصت‌های پیشنهادی مخصوص تو</h2><p>وارد شو تا فرصت‌ها بر اساس مهارت‌هایت امتیازدهی شوند و بتوانی آن‌ها را ذخیره کنی.</p></div>
          <button type="button" className="px-btn px-btn--primary" onClick={() => openAuth('login')}>ورود / ثبت‌نام</button>
        </section>
      )}
    </div>
  )
}
