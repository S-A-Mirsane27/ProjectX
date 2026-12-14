import Icon from '../components/Icon'
import CategoryImage from '../components/CategoryImage'
import OpportunityGrid from '../components/OpportunityGrid'
import { useApp } from '../context/AppContext'
import { useOpps } from '../lib/useOpps'
import { ALL_QUICK_GROUPS, HOME_ROWS, MIN_ROW_ITEMS } from '../lib/taxonomy'
import { href } from '../lib/router'
import { faNum } from '../lib/format'

function HeroArt() {
  return (
    <svg className="px-hero__art" viewBox="0 0 520 340" role="img" aria-label="تصویر گرافیکی فرصت‌های فریلنسری" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <linearGradient id="hg1" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#FFFFFF" stopOpacity=".98" /><stop offset="1" stopColor="#E5F4EC" /></linearGradient>
        <filter id="hs" x="-20%" y="-20%" width="140%" height="150%"><feDropShadow dx="0" dy="10" stdDeviation="12" floodColor="#04281A" floodOpacity=".28" /></filter>
      </defs>
      <circle cx="270" cy="170" r="150" fill="#fff" fillOpacity=".07" />
      <circle cx="270" cy="170" r="104" fill="#fff" fillOpacity=".06" />
      {/* پنجره‌ی کد */}
      <g filter="url(#hs)">
        <rect x="70" y="58" width="330" height="214" rx="18" fill="url(#hg1)" />
        <path d="M70 76a18 18 0 0 1 18-18h294a18 18 0 0 1 18 18v22H70z" fill="#087443" />
        <circle cx="92" cy="78" r="5" fill="#E9A600" /><circle cx="110" cy="78" r="5" fill="#fff" fillOpacity=".7" /><circle cx="128" cy="78" r="5" fill="#fff" fillOpacity=".5" />
        <g fill="none" strokeLinecap="round" strokeLinejoin="round" strokeWidth="9">
          <path d="M118 150 90 178l28 28" stroke="#0A9865" />
          <path d="M352 150l28 28-28 28" stroke="#0A9865" />
        </g>
        <g fill="#C9DDD3"><rect x="146" y="132" width="120" height="10" rx="5" /><rect x="146" y="156" width="170" height="10" rx="5" /><rect x="146" y="180" width="96" height="10" rx="5" /><rect x="146" y="204" width="150" height="10" rx="5" /></g>
        <rect x="146" y="228" width="64" height="22" rx="11" fill="#0A9865" />
      </g>
      {/* کارت تناسب */}
      <g filter="url(#hs)"><rect x="338" y="40" width="138" height="66" rx="16" fill="#fff" />
        <circle cx="372" cy="73" r="18" fill="#E5F4EC" /><path d="m364 73 6 6 11-12" fill="none" stroke="#087443" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" />
        <rect x="400" y="60" width="62" height="9" rx="4.5" fill="#202826" /><rect x="400" y="77" width="44" height="8" rx="4" fill="#B9C6C0" /></g>
      {/* کارت ذخیره */}
      <g filter="url(#hs)"><rect x="36" y="214" width="146" height="64" rx="16" fill="#fff" />
        <circle cx="68" cy="246" r="18" fill="#FFF4D1" /><path d="m68 236 3.1 6.4 7 1-5.1 5 1.2 7-6.2-3.3-6.2 3.3 1.2-7-5.1-5 7-1z" fill="#E9A600" />
        <rect x="96" y="233" width="68" height="9" rx="4.5" fill="#202826" /><rect x="96" y="250" width="46" height="8" rx="4" fill="#B9C6C0" /></g>
      {/* نمودار */}
      <g filter="url(#hs)"><rect x="336" y="196" width="140" height="92" rx="16" fill="#fff" />
        <g fill="#B8E0CC"><rect x="356" y="244" width="16" height="28" rx="4" /><rect x="380" y="228" width="16" height="44" rx="4" /></g>
        <g fill="#0A9865"><rect x="404" y="214" width="16" height="58" rx="4" /><rect x="428" y="232" width="16" height="40" rx="4" /></g></g>
    </svg>
  )
}

function Section({ title, subtitle, action, children, id }) {
  return (
    <section className="px-section" id={id}>
      <div className="px-section__head">
        <div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{action}
      </div>
      {children}
    </section>
  )
}

function Feed({ params, enabled, title, subtitle, id }) {
  const feed = useOpps(params, { enabled })
  return (
    <Section id={id} title={title} subtitle={subtitle}>
      <OpportunityGrid {...feed} onLoadMore={feed.loadMore} emptyTitle="هنوز فرصتی ثبت نشده" emptyHint="پس از اولین جمع‌آوری توسط مدیر، فرصت‌ها اینجا نمایش داده می‌شوند." />
    </Section>
  )
}

function Row({ row, enabled }) {
  const feed = useOpps({ sort: 'priority', category: row.slugs.join(',') }, { enabled })
  if (!feed.loading && !feed.items.length) return null
  return (
    <Section title={row.title} action={<a className="px-linkbtn" href={href('/search', { category: row.slugs.join(','), title: row.title })}>مشاهده همه<Icon name="chevron-left" size={16} /></a>}>
      <OpportunityGrid {...feed} layout="row" onLoadMore={feed.loadMore} />
    </Section>
  )
}

export default function HomePage() {
  const { user, openAuth, facets, backendOnline } = useApp()
  const enabled = !!user && backendOnline === true
  const rows = facets ? HOME_ROWS.filter((r) => r.slugs.reduce((n, s) => n + (facets.categories?.[s] || 0), 0) >= MIN_ROW_ITEMS) : []

  return (
    <div className="px-home">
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
        <HeroArt />
      </section>

      <Section title="دسته‌بندی‌ها" subtitle="با انتخاب هر دسته فقط فرصت‌های مرتبط را ببین">
        <div className="px-quick" role="list">
          {ALL_QUICK_GROUPS.map((g) => (
            <a role="listitem" key={g.key} className="px-quick__item" href={href('/search', { category: g.slugs.join(','), title: g.label })}>
              <span className="px-quick__img"><CategoryImage slug={g.image} /></span>
              <span className="px-quick__label"><Icon name={g.icon} size={15} />{g.label}</span>
            </a>
          ))}
        </div>
      </Section>

      {user ? (
        <>
          <Feed id="recommended" title="فرصت‌های پیشنهادی برای شما" subtitle="بر اساس مهارت‌ها و کلیدواژه‌های پروفایل تو و سیستم امتیازدهی ProjectX" params={{ sort: 'priority' }} enabled={enabled} />
          <Feed id="newest" title="جدیدترین فرصت‌ها" subtitle="بر اساس زمان انتشار یا دریافت" params={{ sort: 'newest' }} enabled={enabled} />
          {rows.map((r) => <Row key={r.key} row={r} enabled={enabled} />)}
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
