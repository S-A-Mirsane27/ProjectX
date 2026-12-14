import Icon from './Icon'
import OpportunityCard, { SkeletonCard } from './OpportunityCard'
import { faNum } from '../lib/format'

// نمایش فهرست کارت‌ها (شبکه‌ای یا ردیف افقی) به‌همراه «نمایش بیشتر» ۱۵تایی.
export default function OpportunityGrid({ items, total, loading, loadingMore, hasMore, error, onLoadMore, layout = 'grid', emptyTitle, emptyHint, action }) {
  if (loading && !items.length) {
    return <div className={layout === 'row' ? 'px-row' : 'px-grid'}>{Array.from({ length: layout === 'row' ? 5 : 8 }, (_, i) => <SkeletonCard key={i} />)}</div>
  }
  if (error && !items.length) {
    return <div className="px-empty"><Icon name="triangle-alert" size={34} /><h3>دریافت فرصت‌ها انجام نشد</h3><p>{error}</p></div>
  }
  if (!items.length) {
    return (
      <div className="px-empty"><Icon name="inbox" size={36} /><h3>{emptyTitle || 'فرصتی پیدا نشد'}</h3>
        <p>{emptyHint || 'فیلترها یا عبارت جست‌وجو را تغییر بده.'}</p>{action}</div>
    )
  }
  if (layout === 'row') {
    return (
      <div className={`px-row ${loading ? 'is-loading' : ''}`} role="list">
        {items.map((o) => <div role="listitem" className="px-row__cell" key={o.id}><OpportunityCard opp={o} /></div>)}
        {hasMore && (
          <div className="px-row__cell px-row__more">
            <button type="button" className="px-btn px-btn--outline" onClick={onLoadMore} disabled={loadingMore}>
              {loadingMore ? 'در حال دریافت…' : 'نمایش بیشتر'}<Icon name="chevron-left" size={16} />
            </button>
          </div>
        )}
      </div>
    )
  }
  return (
    <>
      <div className={`px-grid ${loading ? 'is-loading' : ''}`} role="list" aria-busy={loading}>{items.map((o) => <div role="listitem" className="px-grid__cell" key={o.id}><OpportunityCard opp={o} /></div>)}</div>
      <div className="px-more" aria-live="polite">
        <span>{faNum(items.length)} مورد از {faNum(total)} مورد نمایش داده شده</span>
        {hasMore && <button type="button" className="px-btn px-btn--outline" onClick={onLoadMore} disabled={loadingMore}>{loadingMore ? 'در حال دریافت…' : 'نمایش بیشتر'}</button>}
        {error && <span className="px-more__error">{error}</span>}
      </div>
    </>
  )
}
