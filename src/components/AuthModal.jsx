import { useEffect, useRef, useState } from 'react'
import Icon from './Icon'
import { useApp } from '../context/AppContext'
import { apiJson, jsonBody } from '../lib/api'

// برای فعال‌سازی دکمه‌ی رسمی گوگل، VITE_GOOGLE_CLIENT_ID را در فایل .env قرار بده (مثل نسخه‌ی قبل)
const GOOGLE_CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID || ''

export default function AuthModal() {
  const { auth, closeAuth, openAuth, completeAuth, theme } = useApp()
  const { open, mode, message } = auth
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [specialty, setSpecialty] = useState('برنامه‌نویس وب')
  const [password, setPassword] = useState('')
  const [showPass, setShowPass] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const googleRef = useRef(null)
  const firstField = useRef(null)
  const register = mode === 'register'

  useEffect(() => { if (open) { setError(''); setPassword(''); setTimeout(() => firstField.current?.focus(), 30) } }, [open, mode])
  useEffect(() => {
    if (!open) return
    const prev = document.body.style.overflow; document.body.style.overflow = 'hidden'
    const esc = (e) => { if (e.key === 'Escape') closeAuth() }
    document.addEventListener('keydown', esc)
    return () => { document.body.style.overflow = prev; document.removeEventListener('keydown', esc) }
  }, [open, closeAuth])

  useEffect(() => {
    if (!open || !GOOGLE_CLIENT_ID || !window.google || !googleRef.current) return
    window.google.accounts.id.initialize({
      client_id: GOOGLE_CLIENT_ID,
      callback: async (response) => {
        setError('')
        try {
          const data = await apiJson('/api/auth/google', jsonBody('POST', { credential: response.credential }), 'ورود با حساب گوگل ناموفق بود.')
          completeAuth(data, `خوش آمدی ${data.user.name}! حساب گوگل تو متصل شد.`)
        } catch (err) { setError(err.message) }
      },
    })
    window.google.accounts.id.renderButton(googleRef.current, { theme: theme === 'dark' ? 'filled_black' : 'outline', size: 'large', width: 340, text: 'continue_with' })
  }, [open, theme, completeAuth])

  if (!open) return null

  async function submit(e) {
    e.preventDefault(); setError(''); setBusy(true)
    try {
      const payload = register ? { email, name, password, specialty } : { email, password }
      const data = await apiJson(register ? '/api/auth/register' : '/api/auth/login', jsonBody('POST', payload), 'ورود ناموفق بود.')
      completeAuth(data, register ? `حساب کاربری ${data.user.name} ساخته شد.` : `خوش آمدی ${data.user.name}!`)
      setPassword('')
    } catch (err) { setError(err.message || 'خطا در ورود یا ثبت‌نام.') } finally { setBusy(false) }
  }

  return (
    <div className="px-modal" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) closeAuth() }}>
      <div className="px-dialog px-dialog--auth" role="dialog" aria-modal="true" aria-labelledby="px-auth-title">
        <button type="button" className="px-dialog__close" onClick={closeAuth} aria-label="بستن"><Icon name="x" size={20} /></button>
        <div className="px-auth">
          <h2 id="px-auth-title">{register ? 'ساخت حساب کاربری' : 'ورود به ProjectX'}</h2>
          <p className="px-auth__lead">با ورود، مهارت‌ها و فرصت‌های ذخیره‌شده‌ی اختصاصی تو در حساب خودت نگهداری می‌شوند.</p>
          {message && <div className="px-note"><Icon name="info" size={18} />{message}</div>}

          {GOOGLE_CLIENT_ID && (<><div ref={googleRef} className="px-auth__google" /><div className="px-divider"><span>یا با ایمیل</span></div></>)}

          <form onSubmit={submit} className="px-form" noValidate={false}>
            {register && (
              <label className="px-field"><span>نام نمایشی</span>
                <input ref={firstField} type="text" required minLength={2} maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder="نام شما" autoComplete="name" /></label>
            )}
            <label className="px-field"><span>ایمیل</span>
              <input ref={register ? undefined : firstField} type="email" required dir="ltr" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" autoComplete="email" /></label>
            {register && (
              <label className="px-field"><span>تخصص</span>
                <input type="text" maxLength={100} value={specialty} onChange={(e) => setSpecialty(e.target.value)} placeholder="برنامه‌نویس وب" /></label>
            )}
            <label className="px-field"><span>رمز عبور <small>(حداقل ۱۰ کاراکتر)</small></span>
              <div className="px-field__pass">
                <input type={showPass ? 'text' : 'password'} required minLength={10} maxLength={128} dir="ltr" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete={register ? 'new-password' : 'current-password'} />
                <button type="button" onClick={() => setShowPass((v) => !v)} aria-label={showPass ? 'پنهان کردن رمز' : 'نمایش رمز'}><Icon name={showPass ? 'eye-off' : 'eye'} size={18} /></button>
              </div>
            </label>
            {error && <div className="px-note px-note--error" role="alert"><Icon name="circle-alert" size={18} />{error}</div>}
            <button type="submit" className="px-btn px-btn--primary px-btn--block" disabled={busy}>{busy ? 'لطفاً صبر کن…' : register ? 'ساخت حساب' : 'ورود'}</button>
          </form>
          <button type="button" className="px-linkbtn" onClick={() => openAuth(register ? 'login' : 'register', message)}>
            {register ? 'قبلاً حساب ساخته‌ای؟ وارد شو' : 'حساب نداری؟ ثبت‌نام کن'}
          </button>
        </div>
      </div>
    </div>
  )
}
