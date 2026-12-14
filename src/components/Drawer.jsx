import { useEffect } from 'react'
import Icon from './Icon'

export default function Drawer({ open, title, onClose, children, footer }) {
  useEffect(() => {
    if (!open) return
    const prev = document.body.style.overflow; document.body.style.overflow = 'hidden'
    const esc = (e) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('keydown', esc)
    return () => { document.body.style.overflow = prev; document.removeEventListener('keydown', esc) }
  }, [open, onClose])
  if (!open) return null
  return (
    <div className="px-drawer-wrap" role="presentation">
      <div className="px-backdrop" onClick={onClose} aria-hidden="true" />
      <aside className="px-drawer" role="dialog" aria-modal="true" aria-label={title}>
        <div className="px-drawer__head"><h2>{title}</h2><button type="button" className="px-iconbtn" onClick={onClose} aria-label="بستن"><Icon name="x" size={20} /></button></div>
        <div className="px-drawer__body">{children}</div>
        {footer && <div className="px-drawer__foot">{footer}</div>}
      </aside>
    </div>
  )
}
