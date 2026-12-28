import { useEffect, useRef, useState } from 'react'
import Icon from './Icon'
import { useApp } from '../context/AppContext'
import { apiJson, jsonBody } from '../lib/api'

// برای فعال‌سازی دکمه‌ی رسمی گوگل، VITE_GOOGLE_CLIENT_ID را در فایل .env قرار بده (مثل نسخه‌ی قبل)
const GOOGLE_CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID || ''

const TITLES = {
  login: 'ورود به ProjectX',
  register: 'ساخت حساب کاربری',
  verify: 'تأیید ایمیل',
  forgot: 'فراموشی رمز عبور',
  reset: 'تعیین رمز جدید',
}

export default function AuthModal() {
  const { auth, closeAuth, openAuth, completeAuth, theme, user, endLocalSession } = useApp()
  const { open, mode, message } = auth
  const [view, setView] = useState('login')
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [specialty, setSpecialty] = useState('برنامه‌نویس وب')
  const [password, setPassword] = useState('')
  const [showPass, setShowPass] = useState(false)
  const [code, setCode] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [needVerify, setNeedVerify] = useState(false)
  const [busy, setBusy] = useState(false)
  const [resending, setResending] = useState(false)
  const googleRef = useRef(null)
  const firstField = useRef(null)

  // بازنشانی state هنگام باز/بسته شدن مودال یا تغییر mode؛ هیچ‌چیز در localStorage ذخیره نمی‌شود.
  useEffect(() => {
    if (open) {
      setView(['login', 'register', 'verify', 'forgot', 'reset'].includes(mode) ? mode : 'login')
      setError(''); setNotice(''); setNeedVerify(false)
      setCode(''); setNewPassword(''); setConfirmPassword('')
      setPassword(''); setShowPass(false); setBusy(false); setResending(false)
    } else {
      setPassword(''); setCode(''); setNewPassword(''); setConfirmPassword('')
      setError(''); setNotice(''); setNeedVerify(false)
    }
  }, [open, mode])

  useEffect(() => {
    if (!open) return
    const prev = document.body.style.overflow; document.body.style.overflow = 'hidden'
    const esc = (e) => { if (e.key === 'Escape') closeAuth() }
    document.addEventListener('keydown', esc)
    const timer = setTimeout(() => firstField.current?.focus(), 30)
    return () => { document.body.style.overflow = prev; document.removeEventListener('keydown', esc); clearTimeout(timer) }
  }, [open, view, closeAuth])

  useEffect(() => {
    if (!open || !GOOGLE_CLIENT_ID || (view !== 'login' && view !== 'register')) return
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
        callback: async (response) => {
          setError(''); setNotice('')
          try {
            const data = await apiJson('/api/auth/google', jsonBody('POST', { credential: response.credential }), 'ورود با حساب گوگل ناموفق بود.')
            completeAuth(data, `خوش آمدی ${data.user.name}! حساب گوگل تو متصل شد.`)
          } catch (err) { setError(err.message || 'ورود با حساب گوگل ناموفق بود.') }
        },
      })
      googleRef.current.innerHTML = ''
      window.google.accounts.id.renderButton(googleRef.current, {
        theme: theme === 'dark' ? 'filled_black' : 'outline',
        size: 'large',
        width: Math.min(340, googleRef.current.clientWidth || 340),
        text: 'continue_with',
      })
    }
    setup()
    return () => { cancelled = true; if (timer) clearTimeout(timer) }
  }, [open, view, theme, completeAuth])

  if (!open) return null

  function switchView(next) {
    setError(''); setNotice(''); setNeedVerify(false); setCode('')
    if (next === 'forgot') { setNewPassword(''); setConfirmPassword(''); setPassword('') }
    if (next === 'reset') { setNewPassword(''); setConfirmPassword('') }
    setView(next)
  }

  async function submitRegister(e) {
    e.preventDefault(); setError(''); setNotice(''); setBusy(true)
    try {
      const data = await apiJson('/api/auth/register', jsonBody('POST', { email, name, password, specialty }), 'ثبت‌نام انجام نشد.')
      setNotice(data?.message || 'کد تأیید به ایمیل ارسال شد.')
      setCode('')
      setView('verify')
    } catch (err) { setError(err.message || 'ثبت‌نام انجام نشد.') } finally { setBusy(false) }
  }

  async function submitVerify(e) {
    e.preventDefault(); setError(''); setNotice(''); setBusy(true)
    try {
      const data = await apiJson('/api/auth/verify-email', jsonBody('POST', { email, code: code.trim(), password }), 'تأیید ایمیل انجام نشد.')
      completeAuth(data, 'ایمیل تأیید شد؛ خوش آمدی!')
    } catch (err) { setError(err.message || 'تأیید ایمیل انجام نشد.') } finally { setBusy(false) }
  }

  async function resendCode() {
    if (!email.trim()) { setError('ابتدا ایمیل خود را وارد کن.'); return }
    setError(''); setNotice(''); setResending(true)
    try {
      const data = await apiJson('/api/auth/verify-email/resend', jsonBody('POST', { email: email.trim() }), 'ارسال مجدد کد انجام نشد.')
      setNotice(data?.message || 'اگر این ایمیل قابل تأیید باشد، کد تأیید برای آن ارسال می‌شود.')
    } catch (err) { setError(err.message || 'ارسال مجدد کد انجام نشد.') } finally { setResending(false) }
  }

  async function submitLogin(e) {
    e.preventDefault(); setError(''); setNotice(''); setNeedVerify(false); setBusy(true)
    try {
      const data = await apiJson('/api/auth/login', jsonBody('POST', { email, password }), 'ورود ناموفق بود.')
      completeAuth(data, `خوش آمدی ${data.user.name}!`)
    } catch (err) {
      setError(err.message || 'ورود ناموفق بود.')
      if (err.status === 403) setNeedVerify(true)
    } finally { setBusy(false) }
  }

  async function submitForgot(e) {
    e.preventDefault(); setError(''); setNotice(''); setBusy(true)
    try {
      const data = await apiJson('/api/auth/password-reset/request', jsonBody('POST', { email }), 'درخواست بازیابی رمز انجام نشد.')
      setNotice(data?.message || 'اگر این ایمیل در ProjectX ثبت شده باشد، کد بازیابی رمز برای آن ارسال می‌شود.')
      setCode(''); setNewPassword(''); setConfirmPassword('')
      setView('reset')
    } catch (err) { setError(err.message || 'درخواست بازیابی رمز انجام نشد.') } finally { setBusy(false) }
  }

  async function submitReset(e) {
    e.preventDefault(); setError(''); setNotice('')
    if (newPassword.length < 10) { setError('رمز جدید باید حداقل ۱۰ کاراکتر باشد.'); return }
    if (newPassword !== confirmPassword) { setError('رمز جدید و تکرار آن یکسان نیستند.'); return }
    setBusy(true)
    try {
      await apiJson('/api/auth/password-reset/confirm', jsonBody('POST', { email, code: code.trim(), new_password: newPassword }), 'بازیابی رمز انجام نشد.')
      setPassword(''); setNewPassword(''); setConfirmPassword(''); setCode('')
      if (user) {
        closeAuth()
        endLocalSession()
      } else {
        setView('login')
        setNotice('رمز عبور با موفقیت بازیابی شد؛ اکنون با رمز جدید وارد شو.')
      }
    } catch (err) { setError(err.message || 'بازیابی رمز انجام نشد.') } finally { setBusy(false) }
  }

  const showGoogle = (view === 'login' || view === 'register') && GOOGLE_CLIENT_ID
  const title = TITLES[view] || TITLES.login

  return (
    <div className="px-modal" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) closeAuth() }}>
      <div className="px-dialog px-dialog--auth" role="dialog" aria-modal="true" aria-labelledby="px-auth-title">
        <button type="button" className="px-dialog__close" onClick={closeAuth} aria-label="بستن"><Icon name="x" size={20} /></button>
        <div className="px-auth">
          <h2 id="px-auth-title">{title}</h2>
          {view === 'login' && <p className="px-auth__lead">با ورود، مهارت‌ها و فرصت‌های ذخیره‌شده‌ی اختصاصی تو در حساب خودت نگهداری می‌شوند.</p>}
          {view === 'register' && <p className="px-auth__lead">ایمیل و رمز عبور را وارد کن؛ برای فعال‌سازی حساب یک کد ۶ رقمی به ایمیلت فرستاده می‌شود.</p>}
          {view === 'verify' && <p className="px-auth__lead">کد ۶ رقمی ارسال‌شده به ایمیل <bdi dir="ltr">{email}</bdi> را وارد کن. این کد ۱۰ دقیقه اعتبار دارد.</p>}
          {view === 'forgot' && <p className="px-auth__lead">ایمیل حساب را وارد کن تا در صورت وجود حساب، کد بازیابی رمز برایت ارسال شود.</p>}
          {view === 'reset' && <p className="px-auth__lead">کد ارسال‌شده به ایمیل را همراه با رمز جدید وارد کن. پس از موفقیت، همه‌ی نشست‌های قبلی بسته می‌شوند و باید دوباره وارد شوی.</p>}
          {message && <div className="px-note"><Icon name="info" size={18} />{message}</div>}
          {notice && <div className="px-note" role="status"><Icon name="info" size={18} />{notice}</div>}

          {showGoogle && (<><div ref={googleRef} className="px-auth__google" /><div className="px-divider"><span>یا با ایمیل</span></div></>)}

          {view === 'register' && (
            <form onSubmit={submitRegister} className="px-form">
              <label className="px-field"><span>نام نمایشی</span>
                <input ref={firstField} type="text" required minLength={2} maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder="نام شما" autoComplete="name" /></label>
              <label className="px-field"><span>ایمیل</span>
                <input type="email" required dir="ltr" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" autoComplete="email" /></label>
              <label className="px-field"><span>تخصص</span>
                <input type="text" maxLength={100} value={specialty} onChange={(e) => setSpecialty(e.target.value)} placeholder="برنامه‌نویس وب" /></label>
              <label className="px-field"><span>رمز عبور <small>(حداقل ۱۰ کاراکتر)</small></span>
                <div className="px-field__pass">
                  <input type={showPass ? 'text' : 'password'} required minLength={10} maxLength={128} dir="ltr" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
                  <button type="button" onClick={() => setShowPass((v) => !v)} aria-label={showPass ? 'پنهان کردن رمز' : 'نمایش رمز'}><Icon name={showPass ? 'eye-off' : 'eye'} size={18} /></button>
                </div>
              </label>
              {error && <div className="px-note px-note--error" role="alert"><Icon name="circle-alert" size={18} />{error}</div>}
              <button type="submit" className="px-btn px-btn--primary px-btn--block" disabled={busy}>{busy ? 'لطفاً صبر کن…' : 'ساخت حساب و ارسال کد'}</button>
            </form>
          )}

          {view === 'verify' && (
            <form onSubmit={submitVerify} className="px-form">
              <label className="px-field"><span>ایمیل</span>
                <input type="email" required dir="ltr" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" /></label>
              <label className="px-field"><span>کد تأیید ۶ رقمی</span>
                <input ref={firstField} type="text" required inputMode="numeric" pattern="[0-9]{6}" minLength={6} maxLength={6} dir="ltr" value={code} onChange={(e) => setCode(e.target.value.replace(/[^0-9]/g, '').slice(0, 6))} autoComplete="one-time-code" placeholder="123456" /></label>
              <label className="px-field"><span>رمز عبور انتخابی در ثبت‌نام</span>
                <input type="password" required minLength={10} maxLength={128} dir="ltr" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" /></label>
              {error && <div className="px-note px-note--error" role="alert"><Icon name="circle-alert" size={18} />{error}</div>}
              <button type="submit" className="px-btn px-btn--primary px-btn--block" disabled={busy}>{busy ? 'لطفاً صبر کن…' : 'تأیید ایمیل و ورود'}</button>
              <button type="button" className="px-btn px-btn--outline px-btn--block" onClick={resendCode} disabled={resending || busy}>{resending ? 'در حال ارسال…' : 'ارسال مجدد کد تأیید'}</button>
              <button type="button" className="px-linkbtn" onClick={() => switchView('forgot')}>رمز عبور را فراموش کرده‌ای؟ بازیابی با کد ایمیل</button>
            </form>
          )}

          {view === 'login' && (
            <form onSubmit={submitLogin} className="px-form">
              <label className="px-field"><span>ایمیل</span>
                <input ref={firstField} type="email" required dir="ltr" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" autoComplete="email" /></label>
              <label className="px-field"><span>رمز عبور</span>
                <div className="px-field__pass">
                  <input type={showPass ? 'text' : 'password'} required minLength={1} maxLength={128} dir="ltr" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
                  <button type="button" onClick={() => setShowPass((v) => !v)} aria-label={showPass ? 'پنهان کردن رمز' : 'نمایش رمز'}><Icon name={showPass ? 'eye-off' : 'eye'} size={18} /></button>
                </div>
              </label>
              {error && <div className="px-note px-note--error" role="alert"><Icon name="circle-alert" size={18} />{error}</div>}
              {needVerify && <button type="button" className="px-btn px-btn--outline px-btn--block" onClick={() => { switchView('verify'); setNotice('کد تأیید جدید را درخواست کن یا کد قبلی را وارد کن.') }}><Icon name="mail" size={17} />رفتن به تأیید ایمیل</button>}
              <button type="submit" className="px-btn px-btn--primary px-btn--block" disabled={busy}>{busy ? 'لطفاً صبر کن…' : 'ورود'}</button>
              <button type="button" className="px-linkbtn" onClick={() => switchView('forgot')}>رمز عبور را فراموش کرده‌ای؟</button>
            </form>
          )}

          {view === 'forgot' && (
            <form onSubmit={submitForgot} className="px-form">
              <label className="px-field"><span>ایمیل حساب</span>
                <input ref={firstField} type="email" required dir="ltr" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" autoComplete="email" /></label>
              <div className="px-note"><Icon name="shield-check" size={18} />اگر این ایمیل ثبت شده باشد، کد بازیابی ارسال می‌شود؛ پیام این صفحه برای همه یکسان است.</div>
              {error && <div className="px-note px-note--error" role="alert"><Icon name="circle-alert" size={18} />{error}</div>}
              <button type="submit" className="px-btn px-btn--primary px-btn--block" disabled={busy}>{busy ? 'لطفاً صبر کن…' : 'ارسال کد بازیابی'}</button>
              <button type="button" className="px-linkbtn" onClick={() => switchView('login')}>بازگشت به ورود</button>
            </form>
          )}

          {view === 'reset' && (
            <form onSubmit={submitReset} className="px-form">
              <label className="px-field"><span>ایمیل</span>
                <input type="email" required dir="ltr" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" /></label>
              <label className="px-field"><span>کد بازیابی ۶ رقمی</span>
                <input ref={firstField} type="text" required inputMode="numeric" pattern="[0-9]{6}" minLength={6} maxLength={6} dir="ltr" value={code} onChange={(e) => setCode(e.target.value.replace(/[^0-9]/g, '').slice(0, 6))} autoComplete="one-time-code" placeholder="123456" /></label>
              <label className="px-field"><span>رمز جدید <small>(حداقل ۱۰ کاراکتر)</small></span>
                <input type="password" required minLength={10} maxLength={128} dir="ltr" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} autoComplete="new-password" /></label>
              <label className="px-field"><span>تکرار رمز جدید</span>
                <input type="password" required minLength={10} maxLength={128} dir="ltr" value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} autoComplete="new-password" /></label>
              {error && <div className="px-note px-note--error" role="alert"><Icon name="circle-alert" size={18} />{error}</div>}
              <button type="submit" className="px-btn px-btn--primary px-btn--block" disabled={busy}>{busy ? 'لطفاً صبر کن…' : 'ثبت رمز جدید'}</button>
              <button type="button" className="px-linkbtn" onClick={() => switchView('forgot')}>ارسال دوباره کد</button>
            </form>
          )}

          {(view === 'login' || view === 'register') && (
            <button type="button" className="px-linkbtn" onClick={() => openAuth(view === 'login' ? 'register' : 'login')}>
              {view === 'login' ? 'حساب نداری؟ ثبت‌نام کن' : 'قبلاً حساب ساخته‌ای؟ وارد شو'}
            </button>
          )}
        </div>
      </div>
    </div>
  )
}
