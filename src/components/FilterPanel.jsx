import Icon from './Icon'
import { CATEGORIES } from '../lib/taxonomy'
import { SOURCES, faNum, hasReliableProposals } from '../lib/format'

export const BUDGETS = {
  lt1: { label: 'کمتر از ۱ میلیون تومان', api: { budget_max: 1_000_000 } },
  '1to5': { label: '۱ تا ۵ میلیون تومان', api: { budget_min: 1_000_000, budget_max: 5_000_000 } },
  '5to20': { label: '۵ تا ۲۰ میلیون تومان', api: { budget_min: 5_000_000, budget_max: 20_000_000 } },
  gt20: { label: 'بیش از ۲۰ میلیون تومان', api: { budget_min: 20_000_000 } },
}
export const FIT_LEVELS = [['30', 'حداقل ۳۰'], ['50', 'حداقل ۵۰'], ['70', 'حداقل ۷۰']]
export const AGE_LEVELS = [['1', 'امروز'], ['3', '۳ روز اخیر'], ['7', 'هفته‌ی اخیر'], ['14', '۲ هفته‌ی اخیر']]
export const PROPOSAL_LEVELS = [['5', 'حداکثر ۵ پیشنهاد'], ['10', 'حداکثر ۱۰ پیشنهاد'], ['20', 'حداکثر ۲۰ پیشنهاد']]
export const SORTS = [
  ['relevance', 'مرتبط‌ترین'], ['fit', 'بالاترین امتیاز تناسب'], ['priority', 'بالاترین اولویت'], ['newest', 'جدیدترین'], ['competition', 'کمترین رقابت'],
]

function Radio({ name, value, current, onPick, children, count, disabled }) {
  return (
    <label className={`px-opt ${disabled ? 'is-disabled' : ''}`}>
      <input type="radio" name={name} checked={current === value} disabled={disabled} onChange={() => onPick(value)} />
      <span className="px-opt__mark" /><span className="px-opt__text">{children}</span>
      {count != null && <small>{faNum(count)}</small>}
    </label>
  )
}

function Section({ title, icon, children, open = true }) {
  return (
    <details className="px-fsec" open={open}>
      <summary><Icon name={icon} size={17} /><span>{title}</span><Icon name="chevron-down" size={16} className="px-fsec__chev" /></summary>
      <div className="px-fsec__body">{children}</div>
    </details>
  )
}

// params: پارامترهای فعلی مسیر؛ patch(obj): تغییر پارامترها
export default function FilterPanel({ params, patch, onReset, facets, user, activeCount }) {
  const selectedCats = (params.category || '').split(',').filter(Boolean)
  const selectedSkills = (params.skill || '').split(',').filter(Boolean)
  const profileSkills = (user?.skills || '').split(',').map((s) => s.trim()).filter(Boolean)
  const catList = Object.entries(facets?.categories || {}).filter(([slug, n]) => n > 0 && CATEGORIES[slug])
    .sort((a, b) => (a[0] === 'other') - (b[0] === 'other') || b[1] - a[1])
  const toggle = (list, v) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v])
  const hasProposals = hasReliableProposals(facets)

  return (
    <div className="px-filters">
      <div className="px-filters__head">
        <h2><Icon name="sliders-horizontal" size={19} />فیلترها</h2>
        {activeCount > 0 && <button type="button" className="px-linkbtn" onClick={onReset}>پاک کردن ({faNum(activeCount)})</button>}
      </div>

      <Section title="منبع فرصت" icon="globe">
        <Radio name="source" value="" current={params.source || ''} onPick={(v) => patch({ source: v })} count={facets?.total}>همه منابع</Radio>
        {Object.entries(SOURCES).map(([key, s]) => (
          <Radio key={key} name="source" value={key} current={params.source || ''} onPick={(v) => patch({ source: v })} count={facets?.sources?.[key]}>{s.label}</Radio>
        ))}
      </Section>

      <Section title="دسته‌بندی" icon="layout-grid">
        <div className="px-checklist">
          {catList.length === 0 && <p className="px-muted">دسته‌ای برای نمایش نیست.</p>}
          {catList.map(([slug, n]) => (
            <label key={slug} className="px-opt px-opt--check">
              <input type="checkbox" checked={selectedCats.includes(slug)} onChange={() => patch({ category: toggle(selectedCats, slug).join(','), title: '' })} />
              <span className="px-opt__mark" /><span className="px-opt__text">{CATEGORIES[slug].label}</span><small>{faNum(n)}</small>
            </label>
          ))}
        </div>
      </Section>

      <Section title="مهارت" icon="tag">
        {profileSkills.length ? (
          <div className="px-chipset">
            {profileSkills.map((s) => (
              <button type="button" key={s} className={`px-chip px-chip--btn ${selectedSkills.includes(s) ? 'is-on' : ''}`} aria-pressed={selectedSkills.includes(s)}
                onClick={() => patch({ skill: toggle(selectedSkills, s).join(',') })}>{s}</button>
            ))}
          </div>
        ) : <p className="px-muted">مهارتی در پروفایل ثبت نشده است؛ از صفحه‌ی <a href="#/profile">پروفایل</a> اضافه کن.</p>}
      </Section>

      <Section title="بودجه" icon="banknote">
        <Radio name="budget" value="" current={params.budget || ''} onPick={(v) => patch({ budget: v })}>همه</Radio>
        {Object.entries(BUDGETS).map(([k, b]) => <Radio key={k} name="budget" value={k} current={params.budget || ''} onPick={(v) => patch({ budget: v })}>{b.label}</Radio>)}
        <p className="px-muted px-hint">فقط فرصت‌هایی که بودجه‌ی مشخص دارند فیلتر می‌شوند.</p>
      </Section>

      <Section title="میزان تناسب" icon="badge-check">
        <Radio name="fit" value="" current={params.fit || ''} onPick={(v) => patch({ fit: v })}>همه</Radio>
        {FIT_LEVELS.map(([v, l]) => <Radio key={v} name="fit" value={v} current={params.fit || ''} onPick={(x) => patch({ fit: x })}>{l}</Radio>)}
      </Section>

      <Section title="میزان اولویت" icon="trending-up" open={false}>
        <Radio name="prio" value="" current={params.prio || ''} onPick={(v) => patch({ prio: v })}>همه</Radio>
        {FIT_LEVELS.map(([v, l]) => <Radio key={v} name="prio" value={v} current={params.prio || ''} onPick={(x) => patch({ prio: x })}>{l}</Radio>)}
      </Section>

      <Section title="تازگی فرصت" icon="clock" open={false}>
        <Radio name="age" value="" current={params.age || ''} onPick={(v) => patch({ age: v })}>همه</Radio>
        {AGE_LEVELS.map(([v, l]) => <Radio key={v} name="age" value={v} current={params.age || ''} onPick={(x) => patch({ age: x })}>{l}</Radio>)}
      </Section>

      <Section title="تعداد پیشنهادها" icon="users" open={false}>
        <Radio name="props" value="" current={params.props || ''} onPick={(v) => patch({ props: v })}>همه</Radio>
        {PROPOSAL_LEVELS.map(([v, l]) => <Radio key={v} name="props" value={v} current={params.props || ''} disabled={!hasProposals} onPick={(x) => patch({ props: x })}>{l}</Radio>)}
        {!hasProposals && <p className="px-muted px-hint">منابع فعلاً تعداد پیشنهاد را اعلام نکرده‌اند؛ این فیلتر پس از دریافت داده فعال می‌شود.</p>}
      </Section>
    </div>
  )
}
