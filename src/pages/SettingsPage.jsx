import { useState } from 'react'
import Icon from '../components/Icon'
import { useApp } from '../context/AppContext'
import { apiJson, jsonBody } from '../lib/api'

export default function SettingsPage() {
  const { user, theme, setTheme, toast, openAuth, logout } = useApp()
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)

  async function changePassword(e) {
    e.preventDefault()
    if (password.length < 10) { toast('رمز جدید باید حداقل ۱۰ کاراکتر باشد.', 'error'); return }
    setBusy(true)
    try { await apiJson('/api/auth/set-password', jsonBody('POST', { password }), 'تغییر رمز عبور انجام نشد.'); setPassword(''); toast('رمز عبور با موفقیت به‌روزرسانی شد.', 'success') }
    catch (err) { toast(err.message, 'error') } finally { setBusy(false) }
  }

  return (
    <div className="px-page">
      <div className="px-page__head"><h1>تنظیمات</h1><p>ظاهر برنامه و امنیت حساب کاربری.</p></div>
      <div className="px-settings">
        <section className="px-panel">
          <h2><Icon name="sun" size={19} />ظاهر برنامه</h2>
          <div className="px-seg" role="radiogroup" aria-label="حالت نمایش">
            {[['light', 'روشن', 'sun'], ['dark', 'تیره', 'moon']].map(([k, l, i]) => (
              <button key={k} type="button" role="radio" aria-checked={theme === k} className={theme === k ? 'is-on' : ''} onClick={() => setTheme(k)}><Icon name={i} size={17} />{l}</button>))}
          </div>
        </section>
        <section className="px-panel">
          <h2><Icon name="lock" size={19} />تعیین یا تغییر رمز عبور</h2>
          {user ? (
            <form className="px-form" onSubmit={changePassword}>
              <label className="px-field"><span>رمز عبور جدید <small>(حداقل ۱۰ کاراکتر)</small></span>
                <input type="password" minLength={10} maxLength={128} dir="ltr" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
              <div className="px-form__actions"><button type="submit" className="px-btn px-btn--primary" disabled={busy}>{busy ? 'در حال ذخیره…' : 'ذخیره رمز جدید'}</button></div>
            </form>
          ) : <button type="button" className="px-btn px-btn--primary" onClick={() => openAuth('login')}>برای تغییر رمز وارد شو</button>}
        </section>
        {user && <section className="px-panel"><h2><Icon name="log-out" size={19} />نشست</h2><p className="px-muted">با خروج، نشست این مرورگر بسته می‌شود.</p>
          <button type="button" className="px-btn px-btn--outline" onClick={logout}>خروج از حساب</button></section>}
      </div>
    </div>
  )
}
