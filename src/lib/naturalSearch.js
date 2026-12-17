// ماژول مشترک جست‌وجوی طبیعی: همه‌ی ورودی‌ها (هدر، پنل هوشمند، صوت)
// از همین مسیر عبور می‌کنند تا رفتار یکسان و فیلترهای دستی حفظ شوند.
import { apiJson, jsonBody } from './api'
import { navigate } from './router'

// کلیدهایی که آخرین جست‌وجوی طبیعی در URL نوشته است. جست‌وجوی جدید فقط
// همین‌ها را پاک می‌کند تا فیلترهای دستی نامرتبط (منبع، تناسب، اولویت و ...)
// حفظ شوند و فیلترهای کهنه‌ی جست‌وجوی قبلی باقی نمانند.
export const NL_KEYS_PARAM = 'nlk'

// خروجی parser را به شکل پارامترهای مسیر تبدیل می‌کند.
// جست‌وجوی طبیعی هرگز متن خام را به q تبدیل نمی‌کند.
export function draftFrom(filters = {}) {
  return {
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

export function paramsFrom(draft) {
  const out = {}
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

// فیلترهای جدید را با فیلترهای فعلی URL ادغام می‌کند:
// - فیلترهای طبیعی کهنه (بر اساس nlk) حذف می‌شوند.
// - فیلترهای دستی نامرتبط حفظ می‌شوند.
// - فیلتر طبیعی در هر بُعد بر فیلتر دستی هم‌نام اولویت دارد.
export function buildNextParams(params, draft, appliedParams) {
  const parsed = appliedParams || paramsFrom(draft)
  const next = { ...params }
  const previous = String(params[NL_KEYS_PARAM] || '').split(',').filter(Boolean)
  previous.forEach((key) => { if (!(key in parsed)) delete next[key] })
  Object.assign(next, parsed)

  if (parsed.budget_min != null || parsed.budget_max != null) {
    next.budget = ''
    if (parsed.budget_min == null) delete next.budget_min
    if (parsed.budget_max == null) delete next.budget_max
  }
  if (parsed.max_age_days != null) next.age = ''
  if (parsed.max_proposals != null) next.props = ''
  if (parsed.category) next.title = ''

  delete next.nl
  const owned = Object.keys(parsed)
  if (owned.length) next[NL_KEYS_PARAM] = owned.join(',')
  else delete next[NL_KEYS_PARAM]
  return next
}

/**
 * جست‌وجوی طبیعی مشترک: متن → parser → ادغام با فیلترهای فعلی → navigate.
 *
 * @param {string} query - متن ورودی کاربر
 * @param {object} currentParams - پارامترهای فعلی URL (برای حفظ فیلترهای دستی)
 * @returns {Promise<{ok: boolean, data?: object, notice?: string}>}
 *   ok=true  → ناوبری انجام شد؛ data پاسخ کامل parser است.
 *   ok=false → فیلتری پیدا نشد؛ notice پیام توضیحی parser است.
 *   در صورت خطای شبکه، خطا throw می‌شود تا فراخواننده مدیریت کند.
 */
export async function runNaturalSearch(query, currentParams) {
  const data = await apiJson('/api/search/parse', jsonBody('POST', { query }), 'جست‌وجو انجام نشد.')
  const draft = draftFrom(data.filters || {})
  const applied = data.api_params && Object.keys(data.api_params).length
    ? { ...data.api_params }
    : paramsFrom(draft)

  // جست‌وجوی طبیعی هرگز متن خام یا باقی‌مانده را به q/search تبدیل نمی‌کند.
  delete applied.search
  delete applied.q

  if (!Object.keys(applied).length) {
    return {
      ok: false,
      data,
      notice: data.clarification_question || 'فیلتر قابل جست‌وجویی پیدا نشد؛ عبارت را روشن‌تر بنویس.',
    }
  }

  navigate('/search', buildNextParams(currentParams, draft, applied))
  return { ok: true, data }
}
