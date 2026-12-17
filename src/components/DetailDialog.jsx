import { useEffect, useRef } from 'react'
import Icon from './Icon'
import CategoryImage from './CategoryImage'
import { useApp } from '../context/AppContext'
import { CATEGORIES } from '../lib/taxonomy'
import { faNum, formatBudget, scoreTier, sourceLabel, timeLabel } from '../lib/format'

export default function DetailDialog() {
  const { detail: opp, closeDetail, stateOf, toggleSave } = useApp()
  const closeRef = useRef(null)

  useEffect(() => {
    if (!opp) return
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    closeRef.current?.focus()
    const esc = (e) => { if (e.key === 'Escape') closeDetail() }
    document.addEventListener('keydown', esc)
    return () => { document.body.style.overflow = prev; document.removeEventListener('keydown', esc) }
  }, [opp, closeDetail])

  if (!opp) return null
  const saved = stateOf(opp) === 'saved'
  const cat = CATEGORIES[opp.category] || CATEGORIES.other
  const budget = formatBudget(opp.budget_value)
  const time = timeLabel(opp)
  const fit = opp.fit_score ?? opp.score
  const description = (opp.description || '').trim()

  return (
    <div className="px-modal" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) closeDetail() }}>
      <div className="px-dialog" role="dialog" aria-modal="true" aria-labelledby="px-detail-title">
        <button ref={closeRef} type="button" className="px-dialog__close" onClick={closeDetail} aria-label="بستن"><Icon name="x" size={20} /></button>
        <div className="px-dialog__media"><CategoryImage slug={opp.category} eager /></div>
        <div className="px-dialog__body">
          <div className="px-dialog__tags">
            <span className="px-tag px-tag--source">{sourceLabel(opp.source)}</span>
            <span className="px-tag"><Icon name={cat.icon} size={14} />{cat.label}</span>
          </div>
          <h2 id="px-detail-title">{opp.title}</h2>

          <ul className="px-dialog__facts">
            <li><Icon name="banknote" size={18} /><span>بودجه</span><strong>{budget || 'نامشخص'}</strong></li>
            <li><Icon name="clock" size={18} /><span>زمان</span><strong>{time || 'نامشخص'}</strong></li>
            <li><Icon name="users" size={18} /><span>پیشنهادها</span><strong>{opp.proposal_count == null ? 'نامشخص' : faNum(opp.proposal_count)}</strong></li>
          </ul>

          <div className="px-dialog__scores">
            <span className={`px-score px-score--${scoreTier(fit)}`}>تناسب {faNum(fit)} از ۱۰۰</span>
            <span className="px-score px-score--prio">اولویت {faNum(opp.score)} از ۱۰۰</span>
          </div>

          {opp.skills?.length > 0 && <div className="px-dialog__skills">{opp.skills.map((s) => <span key={s} className="px-chip">{s}</span>)}</div>}

          {description && (<><h3 className="px-dialog__h"><Icon name="scroll-text" size={18} />توضیحات</h3><p className="px-dialog__desc">{description.length > 1200 ? `${description.slice(0, 1200)}…` : description}</p></>)}

          {opp.match_reasons?.length > 0 && (
            <>
              <h3 className="px-dialog__h"><Icon name="search-code" size={18} />دلیل ارتباط با جست‌وجو</h3>
              <ul className="px-reasons">
                {opp.match_reasons.map((r, i) => (
                  <li key={i}><b>{r.strength > 0 ? `${faNum(r.strength)}٪` : '—'}</b><span>{r.label}{r.details ? `: ${r.details}` : ''}</span></li>
                ))}
              </ul>
            </>
          )}

          {opp.score_reasons?.length > 0 && (
            <>
              <h3 className="px-dialog__h"><Icon name="activity" size={18} />دلایل امتیاز</h3>
              <ul className="px-reasons">
                {opp.score_reasons.map((r, i) => (
                  <li key={i}><b>{r.points > 0 ? `+${faNum(r.points)}` : '۰'}</b><span>{r.label}{r.details ? `: ${r.details}` : ''}</span></li>
                ))}
              </ul>
            </>
          )}

          <div className="px-dialog__actions">
            <a className="px-btn px-btn--primary" href={opp.url} target="_blank" rel="noreferrer">مشاهده در {sourceLabel(opp.source)}<Icon name="external-link" size={17} /></a>
            <button type="button" className={`px-btn px-btn--outline ${saved ? 'is-saved' : ''}`} onClick={() => toggleSave(opp)} aria-pressed={saved}>
              <Icon name="bookmark" size={18} fill={saved ? 'currentColor' : 'none'} />{saved ? 'ذخیره شد' : 'ذخیره'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
