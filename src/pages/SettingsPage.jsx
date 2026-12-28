import { useEffect, useRef, useState } from 'react'
import Icon from '../components/Icon'
import { useApp } from '../context/AppContext'
import { apiJson, jsonBody } from '../lib/api'

// ورود مجدد گوگل برای تعیین اولین رمز حساب‌های Google-only
const GOOGLE_CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID || ''

export default function SettingsPage() {
  const { user, auth, theme, setTheme, toast, openAuth, logout, replaceSession, endLocalSession } = useApp()
  const [currentPassword, setCurrentPassword] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [googleCredential, setGoogleCredential] = useState('')
  const [busy, setBusy] = useState(false)
  const googleRef = useRef(null)
  const hasPassword = !!user?.has_password

  useEffect(() => {
    if (!user || hasPassword || auth.open || !GOOGLE_CLIENT_ID) return
    let cancelled = false
    let timer = 0
    let tries = 0
    const setup = () => {
      if (cancelled || !googleRef.current) return
      if (!window.google?.accounts?.id) {
        if (tries < 20) { tries += 1; timer = setTimeout(setup, 200) }
        return
      }
      window.google.accounts.id.initialize({
        client_id: GOOGLE_CLIENT_ID,
        callback: (response) => setGoogleCredential(response.credential),
      })
      googleRef.current.innerHTML = ''
      window.google.accounts.id.renderButton(googleRef.current, {
        theme: theme === 'dark' ? 'filled_black' : 'outline',
        size: 'large',
        width: Math.min(320, googleRef.current.clientWidth || 320),
        text: 'continue_with',
      })
    }
    setup()
    return () => { cancelled = true; if (timer) clearTimeout(timer) }
  }, [user, hasPassword, theme, auth.open])

  async function changePassword(e) {
    e.preventDefault()
    if (hasPassword && !currentPassword) { toast('برای تغییر رمز، رمز فعلی را وارد کن.', 'error'); return }
    if (!hasPassword && !googleCredential) { toast('برای تعیین رمز، ابتدا با گوگل وارد شو.', 'error'); return }
    if (password.length < 10) { toast('رمز جدید باید حداقل ۱۰ کاراکتر باشد.', 'error'); return }
    if (password !== confirm) { toast('رمز جدید و تکرار آن یکسان نیستند.', 'error'); return }
    setBusy(true)
    try {
      const payload = hasPassword
        ? { password, current_password: currentPassword }
        : { password, google_credential: googleCredential }
      const data = await apiJson('/api/auth/set-password', jsonBody('POST', payload), 'تغییر رمز عبور انجام نشد.')
      replaceSession(data)
      setCurrentPassword(''); setPassword(''); setConfirm(''); setGoogleCredential('')
      const revoked = Number(data.revoked_sessions) || 0
      toast(`رمز فعلی به‌روزرسانی شد؛ ${revoked} نشست قبلی بسته شد و نشست این دستگاه تازه شد.`, 'success')
    } catch (err) { toast(err.message, 'error') } finally { setBusy(false) }
  }

  async function logoutAll() {
    if (!window.confirm('همه‌ی نشست‌ها، از جمله همین دستگاه، بسته شوند؟')) return
    setBusy(true)
    try {
      await apiJson('/api/auth/logout-all', { method: 'POST' }, 'خروج از همه‌ی دستگاه‌ها انجام نشد.')
      endLocalSession()
    } catch (err) { toast(err.message, 'error') } finally { setBusy(false) }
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
          <h2><Icon name="lock" size={19} />{hasPassword ? 'تغییر رمز عبور' : 'تعیین رمز'}</h2>
          {user ? (
            <form className="px-form" onSubmit={changePassword}>
              {hasPassword ? (
                <label className="px-field"><span>رمز فعلی</span>
                  <input type="password" maxLength={128} dir="ltr" autoComplete="current-password" value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} /></label>
              ) : (
                <div className="px-note"><Icon name="shield-check" size={18} />این حساب با گوگل ساخته شده است؛ برای تعیین رمز، با همان حساب گوگل دوباره وارد شو. اگر به گوگل دسترسی نداری، از گزینه‌ی «رمز فعلی را فراموش کرده‌ای؟» در پنجره‌ی ورود، رمز را با کد ایمیل تعیین کن.</div>
              )}
              {!hasPassword && (GOOGLE_CLIENT_ID
                ? <div ref={googleRef} className="px-auth__google" />
                : <div className="px-note px-note--error" role="alert"><Icon name="circle-alert" size={18} />ورود مجدد گوگل روی این نصب فعال نیست؛ تا فعال‌شدن آن تعیین رمز ممکن نیست.</div>)}
              {!hasPassword && googleCredential && <div className="px-note"><Icon name="check" size={18} />هویت گوگل تأیید شد.</div>}
              {!hasPassword && <button type="button" className="px-linkbtn" onClick={() => openAuth('forgot')}>تعیین رمز با کد ایمیل</button>}
              <label className="px-field"><span>رمز جدید <small>(حداقل ۱۰ کاراکتر)</small></span>
                <input type="password" minLength={10} maxLength={128} dir="ltr" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} /></label>
              <label className="px-field"><span>تکرار رمز جدید</span>
                <input type="password" minLength={10} maxLength={128} dir="ltr" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} /></label>
              <div className="px-form__actions"><button type="submit" className="px-btn px-btn--primary" disabled={busy || (!hasPassword && !googleCredential)}>{busy ? 'در حال ذخیره…' : 'ذخیره رمز جدید'}</button></div>
            </form>
          ) : <button type="button" className="px-btn px-btn--primary" onClick={() => openAuth('login')}>برای تغییر رمز وارد شو</button>}
        </section>
        {user && <section className="px-panel"><h2><Icon name="log-out" size={19} />نشست‌ها</h2>
          <p className="px-muted">«خروج از حساب» فقط نشست این مرورگر را می‌بندد؛ «خروج از همه‌ی دستگاه‌ها» تمام نشست‌های این حساب را می‌بندد.</p>
          <div className="px-form__actions">
            <button type="button" className="px-btn px-btn--outline" onClick={logout}>خروج از حساب</button>
            <button type="button" className="px-btn px-btn--outline" onClick={logoutAll} disabled={busy}>خروج از همه‌ی دستگاه‌ها</button>
          </div></section>}
      </div>
    </div>
  )
}
