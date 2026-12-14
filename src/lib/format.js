export const faNum = (n) => (n == null || Number.isNaN(Number(n)) ? '' : Number(n).toLocaleString('fa-IR'))

export const SOURCES = {
  ponisha: { label: 'پونیشا', host: 'ponisha.ir', url: 'https://ponisha.ir/search/projects' },
  karlancer: { label: 'کارلنسر', host: 'karlancer.com', url: 'https://www.karlancer.com/search' },
  parscoders: { label: 'پارس‌کدرز', host: 'parscoders.com', url: 'https://parscoders.com/project' },
}
export const sourceLabel = (key) => SOURCES[key]?.label || key

// بودجه فقط وقتی نمایش داده می‌شود که عدد معتبر داشته باشد
export function formatBudget(value) {
  if (value == null) return ''
  if (value >= 1_000_000_000) return `${faNum(Math.round((value / 1_000_000_000) * 10) / 10)} میلیارد تومان`
  if (value >= 1_000_000) return `${faNum(Math.round((value / 1_000_000) * 10) / 10)} میلیون تومان`
  return `${faNum(value)} تومان`
}

const DAY = 86_400_000
const parseServerDate = (s) => (s ? new Date(String(s).replace(' ', 'T') + 'Z') : null)

// زمان انتشار (اگر منبع اعلام کرده) یا زمان دریافت توسط ProjectX
export function timeLabel(opp) {
  if (opp.age_days != null) return opp.age_days <= 0 ? 'امروز منتشر شد' : `${faNum(opp.age_days)} روز پیش`
  const seen = parseServerDate(opp.first_seen_at)
  if (!seen || Number.isNaN(seen.getTime())) return ''
  const days = Math.max(0, Math.floor((Date.now() - seen.getTime()) / DAY))
  return days === 0 ? 'امروز دریافت شد' : `دریافت‌شده ${faNum(days)} روز پیش`
}

export const formatDateTime = (s) => {
  const d = parseServerDate(s)
  if (!d || Number.isNaN(d.getTime())) return s || 'نامشخص'
  return d.toLocaleString('fa-IR', { dateStyle: 'medium', timeStyle: 'short' })
}

export const scoreTier = (score) => (score >= 70 ? 'high' : score >= 40 ? 'mid' : 'low')

export const baseUrl = (path) => `${import.meta.env.BASE_URL}${path}`.replace(/\/{2,}/g, '/')

// «تعداد پیشنهاد» فقط وقتی برای فیلتر/مرتب‌سازی معتبر است که منابع آن را برای بخش قابل‌توجهی از فرصت‌ها اعلام کرده باشند
export const hasReliableProposals = (facets) => !!facets && facets.with_proposals >= Math.max(10, facets.total * 0.05)
