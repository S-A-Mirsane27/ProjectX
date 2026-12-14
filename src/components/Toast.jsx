import Icon from './Icon'
import { useApp } from '../context/AppContext'

export default function Toasts() {
  const { toasts, dismissToast } = useApp()
  if (!toasts.length) return null
  return (
    <div className="px-toasts" role="status" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={`px-toast px-toast--${t.kind}`}>
          <Icon name={t.kind === 'error' ? 'circle-alert' : t.kind === 'success' ? 'circle-check' : 'info'} size={18} />
          <span>{t.message}</span>
          <button type="button" className="px-toast__close" aria-label="بستن" onClick={() => dismissToast(t.id)}><Icon name="x" size={16} /></button>
        </div>
      ))}
    </div>
  )
}
