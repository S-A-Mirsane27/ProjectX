import Icon from './Icon'
import CategoryImage from './CategoryImage'
import { useApp } from '../context/AppContext'
import { CATEGORIES } from '../lib/taxonomy'
import { faNum, formatBudget, scoreTier, sourceLabel, timeLabel } from '../lib/format'

export default function OpportunityCard({ opp, featured = false }) {
  const { stateOf, toggleSave, openDetail } = useApp()
  const saved = stateOf(opp) === 'saved'
  const cat = CATEGORIES[opp.category] || CATEGORIES.other
  const budget = formatBudget(opp.budget_value)
  const time = timeLabel(opp)
  const fit = opp.fit_score ?? opp.score

  return (
    <article className={`px-card ${featured ? 'px-card--featured' : ''}`} onClick={() => openDetail(opp)}>
      <div className="px-card__media">
        <CategoryImage slug={opp.category} />
        {/* آیکون ذخیره — Bookmark (مستطیلی با بریدگی V) */}
        <button
          type="button"
          className={`px-bookmark ${saved ? 'is-on' : ''}`}
          aria-pressed={saved}
          aria-label={saved ? 'حذف از ذخیره‌ها' : 'ذخیره‌ی فرصت'}
          title={saved ? 'حذف از ذخیره‌ها' : 'ذخیره‌ی فرصت'}
          onClick={(e) => { e.stopPropagation(); toggleSave(opp) }}
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill={saved ? 'currentColor' : 'none'} stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
          </svg>
        </button>
        <span className="px-card__source">{sourceLabel(opp.source)}</span>
      </div>

      <div className="px-card__body">
        <div className="px-card__cat"><Icon name={cat.icon} size={15} />{cat.label}</div>
        <h3 className="px-card__title" title={opp.title}>{opp.title}</h3>

        <ul className="px-card__meta">
          {budget && <li title="بودجه"><Icon name="banknote" size={16} />{budget}</li>}
          {time && <li title="زمان"><Icon name="clock" size={16} />{time}</li>}
          {opp.proposal_count != null && <li title="تعداد پیشنهادها"><Icon name="users" size={16} />{faNum(opp.proposal_count)} پیشنهاد</li>}
        </ul>

        {opp.skills?.length > 0 && (
          <div className="px-card__skills">{opp.skills.slice(0, 3).map((s) => <span key={s} className="px-chip">{s}</span>)}</div>
        )}

        <div className="px-card__foot">
          <div className="px-card__scores">
            <span className={`px-score px-score--${scoreTier(fit)}`} title="امتیاز تناسب با مهارت‌های تو">تناسب {faNum(fit)}</span>
            <span className="px-score px-score--prio" title="امتیاز اولویت (تناسب، تازگی و رقابت)">اولویت {faNum(opp.score)}</span>
          </div>
          <button type="button" className="px-btn px-btn--soft px-card__cta" onClick={(e) => { e.stopPropagation(); openDetail(opp) }}>
            مشاهده جزئیات<Icon name="arrow-left" size={16} />
          </button>
        </div>
      </div>
    </article>
  )
}

export function SkeletonCard() {
  return (
    <div className="px-card px-card--skeleton" aria-hidden="true">
      <div className="px-card__media px-skel" />
      <div className="px-card__body"><div className="px-skel px-skel--line" /><div className="px-skel px-skel--title" /><div className="px-skel px-skel--line" /><div className="px-skel px-skel--btn" /></div>
    </div>
  )
}
