import { useRef, useState } from 'react'
import Icon from './Icon'
import { apiJson, jsonBody } from '../lib/api'
import { navigate } from '../lib/router'
import { faNum, formatBudget, sourceLabel } from '../lib/format'
import { CATEGORIES } from '../lib/taxonomy'

// نمونه‌های کوتاه برای اینکه کاربر بداند چه جمله‌ای قابل تحلیل است.
const EXAMPLES = [
  'ری‌اکت با بودجه بین ۵ تا ۱۰ میلیون تومان',
  'پروژه وردپرس امروز',
  'پایتون یا جنگو، بدون فلاتر',
  'طراحی گرافیک با حداکثر ۵ پیشنهاد',
]

const SORT_LABELS = {
  relevance: 'مرتبط‌ترین',
  fit: 'بالاترین تناسب',
  priority: 'بالاترین اولویت',
  newest: 'جدیدترین',
  competition: 'کمترین رقابت',
}

const ARRAY_KEYS = ['categories', 'skills_all', 'skills_any', 'skills_excluded']

// فیلترهای برگشتی سرور را به یک پیش‌نویس قابل ویرایش تبدیل می‌کند.
function draftFrom(filters = {}) {
  return {
    q: filters.search || '',
    source: filters.source && filters.source !== 'all' ? filters.source : '',
    categories: [...(filters.categories || [])],
    skills_all: [...(filters.skills_all || [])],
    skills_any: [...(filters.skills_any || [])],
    skills_excluded: [...(filters.skills_excluded || [])],
    exact_skills: !!filters.exact_skills,
    budget_min: filters.budget_min ?? '',
    budget_max: filters.budget_max ?? '',
    max_age_days: filters.max_age_days ?? '',
    max_proposals: filters.max_proposals ?? '',
    sort: filters.sort || '',
  }
}

// پیش‌نویس را به پارامترهای مسیر/API تبدیل می‌کند (همان نام‌های /api/opportunities).
function paramsFrom(draft) {
  const out = {}
  if (draft.q) out.q = draft.q
  if (draft.source) out.source = draft.source
  if (draft.categories.length) out.category = draft.categories.join(',')
  if (draft.skills_all.length) out.skills_all = draft.skills_all.join(',')
  if (draft.skills_any.length) out.skills_any = draft.skills_any.join(',')
  if (draft.skills_excluded.length) out.skills_excluded = draft.skills_excluded.join(',')
  if (draft.exact_skills) out.exact_skills = '1'
  if (draft.budget_min !== '') out.budget_min = draft.budget_min
  if (draft.budget_max !== '') out.budget_max = draft.budget_max
  if (draft.max_age_days !== '') out.max_age_days = draft.max_age_days
  if (draft.max_proposals !== '') out.max_proposals = draft.max_proposals
  if (draft.sort) out.sort = draft.sort
  return out
}

function budgetText(min, max) {
  const low = min !== '' ? formatBudget(Number(min)) : ''
  const high = max !== '' ? formatBudget(Number(max)) : ''
  if (low && high) return `بودجه: ${low} تا ${high}`
  if (low) return `بودجه: بیش از ${low}`
  return `بودجه: کمتر از ${high}`
}

export default function NaturalSearchPanel({ total = 0, loading = false, params = {} }) {
  const [text, setText] = useState('')
  const [parsing, setParsing] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState(null)
  const [draft, setDraft] = useState(null)
  const [applied, setApplied] = useState(false)
  const inputRef = useRef(null)

  const runParse = async (queryArg) => {
    const query = String(queryArg ?? text).trim()
    if (!query) {
      setError('عبارت جست‌وجو را بنویس تا تحلیل شود.')
      inputRef.current?.focus()
      return
    }
    setParsing(true)
    setError('')
    setApplied(false)
    try {
      const data = await apiJson('/api/search/parse', jsonBody('POST', { query }), 'تحلیل عبارت انجام نشد.')
      setResult(data)
      setDraft(draftFrom(data.filters))
    } catch (err) {
      setResult(null)
      setDraft(null)
      setError(err.message || 'تحلیل عبارت انجام نشد.')
    } finally {
      setParsing(false)
    }
  }

  const submit = (event) => {
    event.preventDefault()
    runParse()
  }

  const clearAll = () => {
    setText('')
    setResult(null)
    setDraft(null)
    setError('')
    setApplied(false)
    inputRef.current?.focus()
  }

  const removeChip = (chip) => {
    setDraft((d) => {
      if (ARRAY_KEYS.includes(chip.key)) return { ...d, [chip.key]: d[chip.key].filter((x) => x !== chip.value) }
      if (chip.key === 'budget') return { ...d, budget_min: '', budget_max: '' }
      if (chip.key === 'exact_skills') return { ...d, exact_skills: false }
      return { ...d, [chip.key]: '' }
    })
    setApplied(false)
  }

  const apply = () => {
    if (!draft) return
    // فیلترهای طبیعی با پارامترهای فعلی مسیر ادغام می‌شوند تا جست‌وجوی طبیعی
    // فیلترهای دستی نامرتبط (منبع، تناسب، اولویت، skill و ...) را پاک نکند.
    const next = { ...params, ...paramsFrom(draft) }
    if (draft.budget_min !== '' || draft.budget_max !== '') {
      next.budget = ''
      // بازه‌ی بودجه یک بُعد است؛ هر دو سر بازه از NL می‌آید تا بازه‌ی متناقض
      // (مثلاً حداقل NL با حداکثر دستی) ساخته نشود.
      if (draft.budget_min === '') delete next.budget_min
      if (draft.budget_max === '') delete next.budget_max
    }
    if (draft.max_age_days !== '') next.age = ''
    if (draft.max_proposals !== '') next.props = ''
    if (draft.categories.length) next.title = ''
    navigate('/search', next)
    setApplied(true)
  }

  const skillLabel = (skill) => result?.skill_labels?.[skill] || skill

  const chips = []
  if (draft) {
    if (draft.q) chips.push({ key: 'q', label: `متن آزاد: ${draft.q}` })
    if (draft.source) chips.push({ key: 'source', label: `منبع: ${sourceLabel(draft.source)}` })
    draft.categories.forEach((slug) => chips.push({ key: 'categories', value: slug, label: `دسته: ${CATEGORIES[slug]?.label || slug}` }))
    draft.skills_all.forEach((s) => chips.push({ key: 'skills_all', value: s, label: `مهارت (همه با هم): ${skillLabel(s)}` }))
    draft.skills_any.forEach((s) => chips.push({ key: 'skills_any', value: s, label: `یکی از: ${skillLabel(s)}` }))
    draft.skills_excluded.forEach((s) => chips.push({ key: 'skills_excluded', value: s, label: `بدون: ${skillLabel(s)}` }))
    if (draft.exact_skills) chips.push({ key: 'exact_skills', label: 'تطبیق دقیق مهارت‌ها' })
    if (draft.budget_min !== '' || draft.budget_max !== '') chips.push({ key: 'budget', label: budgetText(draft.budget_min, draft.budget_max) })
    if (draft.max_age_days !== '') chips.push({ key: 'max_age_days', label: `تازگی: ${faNum(draft.max_age_days)} روز اخیر` })
    if (draft.max_proposals !== '') chips.push({ key: 'max_proposals', label: `حداکثر ${faNum(draft.max_proposals)} پیشنهاد` })
    if (draft.sort) chips.push({ key: 'sort', label: `مرتب‌سازی: ${SORT_LABELS[draft.sort] || draft.sort}` })
  }

  return (
    <section className="px-nl" aria-label="جست‌وجوی زبان طبیعی">
      <div className="px-nl__head">
        <span className="px-nl__badge"><Icon name="sparkles" size={18} /></span>
        <div>
          <h2>جست‌وجوی هوشمند</h2>
          <p>درخواستت را فارسی بنویس؛ ProjectX آن را به فیلترهای قابل ویرایش تبدیل می‌کند. بدون هوش مصنوعی بیرونی.</p>
        </div>
      </div>

      <form className="px-nl__form" role="search" onSubmit={submit}>
        <Icon name="search-code" size={20} className="px-nl__icon" />
        <input
          ref={inputRef}
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="مثلاً: پروژه ری‌اکت با بودجه بین ۵ تا ۱۰ میلیون تومان، امروز، حداکثر ۵ پیشنهاد"
          aria-label="درخواست جست‌وجو به زبان طبیعی"
          dir="rtl"
          maxLength={500}
          enterKeyHint="search"
        />
        <button type="submit" className="px-nl__submit" disabled={parsing}>
          {parsing ? <><Icon name="refresh-cw" size={17} className="px-nl__spin" />در حال تحلیل…</> : <><Icon name="sparkles" size={17} />تحلیل</>}
        </button>
        {(text || result) && (
          <button type="button" className="px-nl__clear" onClick={clearAll} aria-label="پاک کردن">
            <Icon name="x" size={18} />
          </button>
        )}
      </form>

      {!result && !parsing && (
        <div className="px-nl__examples">
          <span>نمونه:</span>
          {EXAMPLES.map((example) => (
            <button key={example} type="button" className="px-chip px-chip--btn" onClick={() => { setText(example); runParse(example) }}>{example}</button>
          ))}
        </div>
      )}

      {error && (
        <div className="px-nl__alert px-nl__alert--error" role="alert">
          <Icon name="triangle-alert" size={18} /><span>{error}</span>
        </div>
      )}

      {result && draft && (
        <div className="px-nl__preview">
          <div className="px-nl__preview-head">
            <h3>فیلترهای استخراج‌شده</h3>
            <span className="px-nl__confidence" title="میزان اطمینان تحلیل محلی">
              اطمینان: {faNum(Math.round((result.confidence || 0) * 100))}٪
            </span>
          </div>

          {result.needs_clarification && (
            <div className="px-nl__alert px-nl__alert--warn" role="status">
              <Icon name="info" size={18} />
              <div>
                <strong>برای دقیق‌شدن نتیجه یک نکته را روشن کن:</strong>
                <p>{result.clarification_question || 'عبارت مبهم است؛ جزئیات بیشتری بنویس.'}</p>
              </div>
              <button type="button" className="px-linkbtn" onClick={() => { inputRef.current?.focus(); inputRef.current?.select() }}>ویرایش عبارت</button>
            </div>
          )}

          {chips.length > 0 ? (
            <div className="px-nl__chips">
              {chips.map((chip) => (
                <button
                  key={`${chip.key}:${chip.value || ''}`}
                  type="button"
                  className="px-chip px-chip--removable"
                  onClick={() => removeChip(chip)}
                  title="حذف این فیلتر"
                >
                  {chip.label}<Icon name="x" size={13} />
                </button>
              ))}
            </div>
          ) : (
            <p className="px-muted">فیلتر مشخصی استخراج نشد؛ عبارت را با مهارت، دسته، بودجه یا زمان روشن‌تر بنویس.</p>
          )}

          {result.notes?.length > 0 && (
            <ul className="px-nl__notes">
              {result.notes.map((note) => <li key={note}><Icon name="circle-check" size={15} />{note}</li>)}
            </ul>
          )}

          <div className="px-nl__actions">
            <button type="button" className="px-btn px-btn--primary" onClick={apply} disabled={chips.length === 0}>
              <Icon name="search" size={17} />{result.needs_clarification ? 'اعمال فیلترهای فعلی' : 'اعمال جست‌وجو'}
            </button>
            <button type="button" className="px-btn px-btn--outline" onClick={() => { inputRef.current?.focus(); inputRef.current?.select() }}>
              <Icon name="pen-line" size={16} />ویرایش عبارت
            </button>
            <button type="button" className="px-btn px-btn--outline" onClick={clearAll}>
              <Icon name="trash-2" size={16} />پاک کردن
            </button>
          </div>

          {applied && (
            <div className="px-nl__applied" role="status">
              <Icon name="check" size={16} />
              {loading ? 'در حال دریافت نتایج…' : `اعمال شد — ${faNum(total)} فرصت با این فیلترها پیدا شد.`}
            </div>
          )}

          <p className="px-nl__fallback">
            اگر نتیجه دقیق نبود، از <Icon name="sliders-horizontal" size={14} /> فیلترهای دستی کنار صفحه (یا دکمه‌ی «فیلترها» در موبایل) استفاده کن.
          </p>
        </div>
      )}
    </section>
  )
}
