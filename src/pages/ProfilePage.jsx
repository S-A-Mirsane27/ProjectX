import { useEffect, useState } from 'react'
import Icon from '../components/Icon'
import { useApp } from '../context/AppContext'
import { formatDateTime } from '../lib/format'

export default function ProfilePage() {
  const { user, openAuth, saveProfile, toast } = useApp()
  const [form, setForm] = useState({ name: '', specialty: '', skills: '', keywords: '' })
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (user) setForm({ name: user.name || '', specialty: user.specialty || user.role || '', skills: user.skills || '', keywords: user.keywords || '' })
  }, [user])

  if (!user) {
    return (<div className="px-empty px-empty--page"><Icon name="user" size={40} /><h2>پروفایل کاربری</h2><p>برای مشاهده و ویرایش پروفایل وارد حساب کاربری شو.</p>
      <button type="button" className="px-btn px-btn--primary" onClick={() => openAuth('login')}>ورود / ثبت‌نام</button></div>)
  }
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }))
  const chips = (s) => s.split(',').map((x) => x.trim()).filter(Boolean)

  async function submit(e) {
    e.preventDefault(); setBusy(true)
    try { await saveProfile(form); toast('پروفایل و مهارت‌های تو ذخیره شد و فرصت‌ها دوباره امتیازدهی شدند.', 'success') }
    catch (err) { toast(err.message, 'error') } finally { setBusy(false) }
  }

  return (
    <div className="px-page">
      <div className="px-page__head"><h1>پروفایل من</h1><p>مهارت‌ها و کلیدواژه‌های تو مبنای امتیاز تناسب فرصت‌ها هستند.</p></div>
      <div className="px-profile">
        <aside className="px-panel px-profile__card">
          <span className="px-avatar px-avatar--xl">{user.avatar_url ? <img src={user.avatar_url} alt="" referrerPolicy="no-referrer" /> : (user.name?.[0] || '؟')}</span>
          <h2>{user.name}</h2><p dir="ltr">{user.email}</p>
          <dl><div><dt>تخصص</dt><dd>{user.specialty || user.role}</dd></div><div><dt>نوع حساب</dt><dd>{user.account_role === 'admin' ? 'مدیر' : 'کاربر'}</dd></div><div><dt>عضویت از</dt><dd>{formatDateTime(user.created_at)}</dd></div></dl>
        </aside>
        <form className="px-panel px-form" onSubmit={submit}>
          <div className="px-form__grid">
            <label className="px-field"><span>نام نمایشی</span><input type="text" required minLength={2} maxLength={80} value={form.name} onChange={set('name')} /></label>
            <label className="px-field"><span>عنوان شغلی / تخصص</span><input type="text" maxLength={100} value={form.specialty} onChange={set('specialty')} /></label>
            <label className="px-field px-field--wide"><span>مهارت‌های فنی <small>(با کاما جدا کن)</small></span><input type="text" maxLength={2000} dir="ltr" value={form.skills} onChange={set('skills')} placeholder="React, Python, WordPress" />
              <div className="px-chipset">{chips(form.skills).map((s) => <span key={s} className="px-chip">{s}</span>)}</div></label>
            <label className="px-field px-field--wide"><span>کلیدواژه‌های مورد علاقه <small>(با کاما جدا کن)</small></span><input type="text" maxLength={2000} value={form.keywords} onChange={set('keywords')} placeholder="وب, سایت, فروشگاه" />
              <div className="px-chipset">{chips(form.keywords).map((s) => <span key={s} className="px-chip">{s}</span>)}</div></label>
          </div>
          <div className="px-form__actions"><button type="submit" className="px-btn px-btn--primary" disabled={busy}><Icon name="save" size={18} />{busy ? 'در حال ذخیره…' : 'ذخیره پروفایل و امتیازدهی مجدد'}</button></div>
        </form>
      </div>
    </div>
  )
}
