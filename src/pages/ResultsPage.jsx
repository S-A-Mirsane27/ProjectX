import { useCallback, useMemo, useState } from 'react'
import Icon from '../components/Icon'
import Drawer from '../components/Drawer'
import FilterPanel, { AGE_LEVELS, BUDGETS, FIT_LEVELS, PROPOSAL_LEVELS, SORTS } from '../components/FilterPanel'
import OpportunityGrid from '../components/OpportunityGrid'
import { useApp } from '../context/AppContext'
import { useOpps } from '../lib/useOpps'
import { CATEGORIES, categoryLabel } from '../lib/taxonomy'
import { navigate, useRoute } from '../lib/router'
import { faNum, hasReliableProposals, sourceLabel } from '../lib/format'

const FILTER_KEYS = ['source', 'category', 'skill', 'budget', 'fit', 'prio', 'age', 'props']

export default function ResultsPage({ mode = 'search' }) {
  const { user, facets, backendOnline, openAuth, stateOf } = useApp()
  const route = useRoute()
  const p = route.params
  const [drawer, setDrawer] = useState(false)
  const saved = mode === 'saved'
  const defaultSort = saved ? 'priority' : 'relevance'
  const sort = p.sort || defaultSort

  const api = useMemo(() => {
    const q = { sort, search: p.q || '', source: p.source || '', category: p.category || '', skill: p.skill || '', min_fit: p.fit || '', min_score: p.prio || '', max_age_days: p.age || '', max_proposals: p.props || '' }
    if (saved) q.state = 'saved'
    const b = BUDGETS[p.budget]; if (b) Object.assign(q, b.api)
    return q
  }, [sort, p.q, p.source, p.category, p.skill, p.fit, p.prio, p.age, p.props, p.budget, saved])

  const feed = useOpps(api, { enabled: !!user && backendOnline === true })
  const patch = useCallback((change) => navigate(saved ? '/saved' : '/search', { ...p, ...change }, { replace: true }), [p, saved])
  const reset = () => navigate(saved ? '/saved' : '/search', p.q ? { q: p.q } : {}, { replace: true })
  const active = FILTER_KEYS.filter((k) => p[k])
  const activeCount = active.length

  // در صفحه‌ی ذخیره‌ها، فرصتی که همین‌جا از حالت ذخیره درآمد، بلافاصله از فهرست کنار می‌رود
  const items = saved ? feed.items.filter((o) => stateOf(o) === 'saved') : feed.items
  const total = saved ? feed.total - (feed.items.length - items.length) : feed.total

  const catList = (p.category || '').split(',').filter(Boolean)
  const heading = saved ? 'ذخیره‌های من' : p.q ? `نتایج جست‌وجو برای «${p.q}»` : p.title || (catList.length === 1 ? categoryLabel(catList[0]) : 'همه‌ی فرصت‌ها')

  const chips = []
  if (p.source) chips.push(['source', `منبع: ${sourceLabel(p.source)}`])
  if (catList.length) chips.push(['category', `دسته: ${catList.length > 2 ? `${faNum(catList.length)} دسته` : catList.map((s) => CATEGORIES[s]?.label || s).join('، ')}`])
  if (p.skill) chips.push(['skill', `مهارت: ${p.skill.split(',').join('، ')}`])
  if (p.budget && BUDGETS[p.budget]) chips.push(['budget', `بودجه: ${BUDGETS[p.budget].label}`])
  if (p.fit) chips.push(['fit', `تناسب ${FIT_LEVELS.find((x) => x[0] === p.fit)?.[1] || p.fit}`])
  if (p.prio) chips.push(['prio', `اولویت ${FIT_LEVELS.find((x) => x[0] === p.prio)?.[1] || p.prio}`])
  if (p.age) chips.push(['age', `تازگی: ${AGE_LEVELS.find((x) => x[0] === p.age)?.[1] || p.age}`])
  if (p.props) chips.push(['props', PROPOSAL_LEVELS.find((x) => x[0] === p.props)?.[1] || p.props])

  const hasProposals = hasReliableProposals(facets)
  const sorts = SORTS.filter(([k]) => k !== 'competition' || hasProposals)

  if (!user) {
    return (
      <div className="px-empty px-empty--page"><Icon name={saved ? 'star' : 'search'} size={40} /><h2>{saved ? 'ذخیره‌های تو اینجا نمایش داده می‌شوند' : 'برای دیدن فرصت‌ها وارد شو'}</h2>
        <p>{saved ? 'وارد حساب کاربری شو تا فرصت‌های ذخیره‌شده‌ات را ببینی.' : 'فرصت‌ها بر اساس مهارت‌های پروفایل هر کاربر امتیازدهی می‌شوند.'}</p>
        <button type="button" className="px-btn px-btn--primary" onClick={() => openAuth('login')}>ورود / ثبت‌نام</button></div>
    )
  }

  const panel = <FilterPanel params={p} patch={patch} onReset={reset} facets={facets} user={user} activeCount={activeCount} />

  return (
    <div className="px-results">
      {!saved && <aside className="px-results__filters" aria-label="فیلترها">{panel}</aside>}
      <div className="px-results__main">
        <div className="px-results__head">
          <div><h1>{heading}</h1>{!feed.loading && <p>{faNum(total)} فرصت</p>}</div>
          <div className="px-toolbar">
            {!saved && <button type="button" className="px-btn px-btn--outline px-toolbar__filter" onClick={() => setDrawer(true)}>
              <Icon name="funnel" size={17} />فیلترها{activeCount > 0 && <span className="px-count">{faNum(activeCount)}</span>}</button>}
            <label className="px-select"><Icon name="arrow-up-down" size={17} /><span className="px-select__label">مرتب‌سازی:</span>
              <select value={sorts.some(([k]) => k === sort) ? sort : defaultSort} onChange={(e) => patch({ sort: e.target.value })} aria-label="مرتب‌سازی">
                {sorts.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>
          </div>
        </div>

        {chips.length > 0 && (
          <div className="px-active">{chips.map(([k, label]) => (
            <button key={k} type="button" className="px-chip px-chip--removable" onClick={() => patch({ [k]: '', ...(k === 'category' ? { title: '' } : {}) })}>{label}<Icon name="x" size={14} /></button>))}
            <button type="button" className="px-linkbtn" onClick={reset}>پاک کردن همه</button></div>
        )}

        <OpportunityGrid {...feed} items={items} total={total} onLoadMore={feed.loadMore}
          emptyTitle={saved ? 'هنوز فرصتی ذخیره نکرده‌ای' : 'فرصتی با این شرایط پیدا نشد'}
          emptyHint={saved ? 'روی ستاره‌ی هر فرصت بزن تا اینجا نگهداری شود.' : 'فیلترها یا عبارت جست‌وجو را تغییر بده.'}
          action={saved ? <a className="px-btn px-btn--primary" href="#/">دیدن فرصت‌ها</a> : activeCount ? <button type="button" className="px-btn px-btn--outline" onClick={reset}>پاک کردن فیلترها</button> : null} />
      </div>
      <Drawer open={drawer} title="فیلترها" onClose={() => setDrawer(false)}
        footer={<button type="button" className="px-btn px-btn--primary px-btn--block" onClick={() => setDrawer(false)}>نمایش {faNum(total)} نتیجه</button>}>{panel}</Drawer>
    </div>
  )
}
