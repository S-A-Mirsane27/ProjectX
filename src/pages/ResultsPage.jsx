import { useCallback, useMemo, useState } from 'react'
import Icon from '../components/Icon'
import Drawer from '../components/Drawer'
import FilterPanel, { AGE_LEVELS, BUDGETS, FIT_LEVELS, PROPOSAL_LEVELS, SORTS } from '../components/FilterPanel'
import NaturalSearchPanel from '../components/NaturalSearchPanel'
import OpportunityGrid from '../components/OpportunityGrid'
import { useApp } from '../context/AppContext'
import { useOpps } from '../lib/useOpps'
import { CATEGORIES, categoryLabel } from '../lib/taxonomy'
import { navigate, useRoute } from '../lib/router'
import { faNum, formatBudget, hasReliableProposals, sourceLabel } from '../lib/format'

const FILTER_KEYS = ['source', 'category', 'skill', 'budget', 'fit', 'prio', 'age', 'props', 'skills_all', 'skills_any', 'skills_excluded', 'exact_skills', 'budget_min', 'budget_max', 'max_age_days', 'max_proposals']
const NL_KEYS = ['skills_all', 'skills_any', 'skills_excluded', 'exact_skills', 'budget_min', 'budget_max', 'max_age_days', 'max_proposals']

export default function ResultsPage({ mode = 'search' }) {
  const { user, facets, backendOnline, openAuth, stateOf } = useApp()
  const route = useRoute()
  const p = route.params
  const [drawer, setDrawer] = useState(false)
  const saved = mode === 'saved'
  const defaultSort = saved ? 'priority' : 'relevance'
  const sort = p.sort || defaultSort
  const hasNlBudget = !!(p.budget_min || p.budget_max)

  const api = useMemo(() => {
    const q = {
      sort,
      search: p.q || '',
      source: p.source || '',
      category: p.category || '',
      skill: p.skill || '',
      min_fit: p.fit || '',
      min_score: p.prio || '',
      // فیلترهای طبیعی بر معادل‌های دستی هم‌نام اولویت دارند.
      max_age_days: p.max_age_days || p.age || '',
      max_proposals: p.max_proposals || p.props || '',
      skills_all: p.skills_all || '',
      skills_any: p.skills_any || '',
      skills_excluded: p.skills_excluded || '',
    }
    if (p.exact_skills === '1') q.exact_skills = '1'
    if (saved) q.state = 'saved'
    // اگر NL بودجه تعیین کرده باشد، preset دستی بودجه اعمال نمی‌شود تا بازه‌ی
    // متناقض (مثلاً حداقل NL با حداکثر preset) ساخته نشود.
    const b = hasNlBudget ? null : BUDGETS[p.budget]
    if (b) Object.assign(q, b.api)
    if (p.budget_min !== '' && p.budget_min != null) q.budget_min = p.budget_min
    if (p.budget_max !== '' && p.budget_max != null) q.budget_max = p.budget_max
    return q
  }, [sort, p.q, p.source, p.category, p.skill, p.fit, p.prio, p.age, p.props, p.budget,
    p.skills_all, p.skills_any, p.skills_excluded, p.exact_skills, p.budget_min, p.budget_max, p.max_age_days, p.max_proposals, saved, hasNlBudget])

  const feed = useOpps(api, { enabled: !!user && backendOnline === true })
  // انتخاب دستی هر بُعد، معادل زبان طبیعی همان بُعد را پاک می‌کند تا دو
  // پارامتر متناقض هم‌زمان در URL نمانند.
  const patch = useCallback((change) => {
    const next = { ...p, ...change }
    if (change.age) next.max_age_days = ''
    if (change.props) next.max_proposals = ''
    if (change.budget) { next.budget_min = ''; next.budget_max = '' }
    if (change.category) next.title = ''
    // هر بُعدی که کاربر دستی عوض کرده مالکیت جست‌وجوی طبیعی را از دست می‌دهد؛
    // فقط کلیدهای NL که هنوز مقدار دارند در nlk می‌مانند تا جست‌وجوی بعدی
    // بتواند فیلترهای کهنه‌ی NL را پاک کند و فیلترهای دستی را نگه دارد.
    const manual = new Set(Object.keys(change).filter((k) => NL_KEYS.indexOf(k) === -1))
    const owned = String(next.nlk || '').split(',').filter((k) => k && next[k] && !manual.has(k))
    if (owned.length) next.nlk = owned.join(',')
    else delete next.nlk
    navigate(saved ? '/saved' : '/search', next, { replace: true })
  }, [p, saved])
  const reset = () => navigate(saved ? '/saved' : '/search', {}, { replace: true })
  const active = FILTER_KEYS.filter((k) => (k === 'exact_skills' ? p[k] === '1' : p[k]))
  const activeCount = active.length

  // در صفحه‌ی ذخیره‌ها، فرصتی که همین‌جا از حالت ذخیره درآمد، بلافاصله از فهرست کنار می‌رود
  const items = saved ? feed.items.filter((o) => stateOf(o) === 'saved') : feed.items
  const total = saved ? feed.total - (feed.items.length - items.length) : feed.total

  const catList = (p.category || '').split(',').filter(Boolean)
  const hasNl = NL_KEYS.some((k) => (k === 'exact_skills' ? p[k] === '1' : p[k]))
  const heading = saved ? 'ذخیره‌های من' : p.q ? `نتایج جست‌وجو برای «${p.q}»` : hasNl ? 'نتایج جست‌وجوی هوشمند' : p.title || (catList.length === 1 ? categoryLabel(catList[0]) : 'همه‌ی فرصت‌ها')

  const chips = []
  const addChip = (key, label, change) => chips.push({ key, label, change })
  if (p.q) addChip('q', `جست‌وجو: «${p.q}»`, { q: '' })
  if (p.source) addChip('source', `منبع: ${sourceLabel(p.source)}`, { source: '' })
  if (catList.length) addChip('category', `دسته: ${catList.length > 2 ? `${faNum(catList.length)} دسته` : catList.map((s) => CATEGORIES[s]?.label || s).join('، ')}`, { category: '', title: '' })
  if (p.skill) addChip('skill', `مهارت: ${p.skill.split(',').join('، ')}`, { skill: '' })
  if (p.budget && BUDGETS[p.budget]) addChip('budget', `بودجه: ${BUDGETS[p.budget].label}`, { budget: '' })
  if (p.fit) addChip('fit', `تناسب ${FIT_LEVELS.find((x) => x[0] === p.fit)?.[1] || p.fit}`, { fit: '' })
  if (p.prio) addChip('prio', `اولویت ${FIT_LEVELS.find((x) => x[0] === p.prio)?.[1] || p.prio}`, { prio: '' })
  if (p.age) addChip('age', `تازگی: ${AGE_LEVELS.find((x) => x[0] === p.age)?.[1] || p.age}`, { age: '' })
  if (p.props) addChip('props', PROPOSAL_LEVELS.find((x) => x[0] === p.props)?.[1] || p.props, { props: '' })

  // فیلترهای استخراج‌شده از جست‌وجوی زبان طبیعی هم به‌صورت چیپ قابل حذف نمایش داده می‌شوند.
  const nlAll = (p.skills_all || '').split(',').filter(Boolean)
  nlAll.forEach((s) => addChip(`skills_all:${s}`, `همه با هم: ${s}`, { skills_all: nlAll.filter((x) => x !== s).join(',') }))
  const nlAny = (p.skills_any || '').split(',').filter(Boolean)
  nlAny.forEach((s) => addChip(`skills_any:${s}`, `یکی از: ${s}`, { skills_any: nlAny.filter((x) => x !== s).join(',') }))
  const nlExcluded = (p.skills_excluded || '').split(',').filter(Boolean)
  nlExcluded.forEach((s) => addChip(`skills_excluded:${s}`, `بدون: ${s}`, { skills_excluded: nlExcluded.filter((x) => x !== s).join(',') }))
  if (p.exact_skills === '1') addChip('exact_skills', 'تطبیق دقیق مهارت‌ها', { exact_skills: '' })
  if (p.budget_min || p.budget_max) {
    const lo = p.budget_min ? formatBudget(Number(p.budget_min)) : ''
    const hi = p.budget_max ? formatBudget(Number(p.budget_max)) : ''
    addChip('nl_budget', lo && hi ? `بودجه: ${lo} تا ${hi}` : lo ? `بودجه: بیش از ${lo}` : `بودجه: کمتر از ${hi}`, { budget_min: '', budget_max: '' })
  }
  if (p.max_age_days) addChip('max_age_days', `تازگی: ${faNum(p.max_age_days)} روز اخیر`, { max_age_days: '' })
  if (p.max_proposals) addChip('max_proposals', `حداکثر ${faNum(p.max_proposals)} پیشنهاد`, { max_proposals: '' })

  const hasProposals = hasReliableProposals(facets)
  const sorts = SORTS.filter(([k]) => k !== 'competition' || hasProposals)

  if (!user) {
    return (
      <div className="px-empty px-empty--page"><Icon name={saved ? 'bookmark' : 'search'} size={40} /><h2>{saved ? 'ذخیره‌های تو اینجا نمایش داده می‌شوند' : 'برای دیدن فرصت‌ها وارد شو'}</h2>
        <p>{saved ? 'وارد حساب کاربری شو تا فرصت‌های ذخیره‌شده‌ات را ببینی.' : 'فرصت‌ها بر اساس مهارت‌های پروفایل هر کاربر امتیازدهی می‌شوند.'}</p>
        <button type="button" className="px-btn px-btn--primary" onClick={() => openAuth('login')}>ورود / ثبت‌نام</button></div>
    )
  }

  const panel = <FilterPanel params={p} patch={patch} onReset={reset} facets={facets} user={user} activeCount={activeCount} />

  return (
    <div className="px-results">
      {!saved && <aside className="px-results__filters" aria-label="فیلترها">{panel}</aside>}
      <div className="px-results__main">
        {!saved && <NaturalSearchPanel total={total} loading={feed.loading} params={p} />}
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

        {!feed.loading && !saved && (feed.unevaluated?.proposal_count > 0 || feed.unevaluated?.budget > 0) && (
          <div className="px-nl__alert px-nl__alert--warn" role="status">
            <Icon name="info" size={18} />
            <span>
              {feed.unevaluated.proposal_count > 0 && `${faNum(feed.unevaluated.proposal_count)} فرصت چون تعداد پیشنهادهایش در منبع مشخص نیست قابل ارزیابی نبود. `}
              {feed.unevaluated.budget > 0 && `${faNum(feed.unevaluated.budget)} فرصت چون بودجه‌اش مشخص نیست قابل ارزیابی نبود.`}
            </span>
          </div>
        )}

        {chips.length > 0 && (
          <div className="px-active">{chips.map((chip) => (
            <button key={chip.key} type="button" className="px-chip px-chip--removable" onClick={() => patch(chip.change)}>{chip.label}<Icon name="x" size={14} /></button>))}
            <button type="button" className="px-linkbtn" onClick={reset}>پاک کردن همه</button></div>
        )}

        <OpportunityGrid {...feed} items={items} total={total} onLoadMore={feed.loadMore}
          emptyTitle={saved ? 'هنوز فرصتی ذخیره نکرده‌ای' : 'فرصتی با این شرایط پیدا نشد'}
          emptyHint={saved ? 'روی آیکون ذخیره هر فرصت بزن تا اینجا نگهداری شود.' : 'فیلترها یا عبارت جست‌وجو را تغییر بده.'}
          action={saved ? <a className="px-btn px-btn--primary" href="#/">دیدن فرصت‌ها</a> : activeCount ? <button type="button" className="px-btn px-btn--outline" onClick={reset}>پاک کردن فیلترها</button> : null} />
      </div>
      <Drawer open={drawer} title="فیلترها" onClose={() => setDrawer(false)}
        footer={<button type="button" className="px-btn px-btn--primary px-btn--block" onClick={() => setDrawer(false)}>نمایش {faNum(total)} نتیجه</button>}>{panel}</Drawer>
    </div>
  )
}
