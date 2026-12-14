import { useEffect, useState } from 'react'
import Icon from '../components/Icon'
import { useApp } from '../context/AppContext'
import { apiJson } from '../lib/api'
import { SOURCES, faNum, formatDateTime } from '../lib/format'
import { href } from '../lib/router'

export default function SourcesPage() {
  const { user, facets, backendOnline, openAuth } = useApp()
  const [runs, setRuns] = useState([])
  useEffect(() => { if (user && backendOnline) apiJson('/api/runs').then(setRuns).catch(() => {}) }, [user, backendOnline])
  const lastRun = (key) => runs.find((r) => r.source === key)

  return (
    <div className="px-page">
      <div className="px-page__head"><h1>منابع فرصت‌ها</h1><p>ProjectX فرصت‌ها را از این سه منبع جمع‌آوری، دسته‌بندی و امتیازدهی می‌کند.</p></div>
      <div className="px-sources">
        {Object.entries(SOURCES).map(([key, s]) => {
          const run = lastRun(key)
          return (
            <article key={key} className="px-source">
              <div className="px-source__top">
                <span className="px-source__logo">{s.label[0]}</span>
                <div><h2>{s.label}</h2><a href={s.url} target="_blank" rel="noreferrer" dir="ltr">{s.host}<Icon name="external-link" size={13} /></a></div>
              </div>
              <dl>
                <div><dt>فرصت‌های دریافت‌شده</dt><dd>{facets ? faNum(facets.sources?.[key] || 0) : user ? '…' : '—'}</dd></div>
                <div><dt>آخرین اسکن</dt><dd>{run ? formatDateTime(run.created_at) : user ? 'ثبت نشده' : '—'}</dd></div>
                <div><dt>وضعیت اسکن</dt><dd>{run ? <span className={`px-pill px-pill--${run.status === 'success' ? 'ok' : 'warn'}`}>{run.status === 'success' ? 'موفق' : 'با هشدار'}</span> : '—'}</dd></div>
              </dl>
              {user ? <a className="px-btn px-btn--soft" href={href('/search', { source: key })}>مشاهده فرصت‌های {s.label}<Icon name="arrow-left" size={16} /></a>
                : <button type="button" className="px-btn px-btn--soft" onClick={() => openAuth('login')}>ورود برای مشاهده فرصت‌ها</button>}
            </article>
          )
        })}
      </div>
    </div>
  )
}
