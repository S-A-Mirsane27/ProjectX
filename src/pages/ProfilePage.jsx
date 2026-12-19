import { useEffect, useRef, useState } from 'react'
import Icon from '../components/Icon'
import { useApp } from '../context/AppContext'
import { formatDateTime } from '../lib/format'
import { apiJson } from '../lib/api'

const MAX_AVATAR_SIZE = 5 * 1024 * 1024 // 5MB
// با بک‌اند هماهنگ است: فقط JPEG، PNG و WebP (GIF پشتیبانی نمی‌شود)
const ALLOWED_TYPES = ['image/jpeg', 'image/png', 'image/webp']

export default function ProfilePage() {
  const { user, openAuth, saveProfile, toast, setUser } = useApp()
  const [form, setForm] = useState({ name: '', specialty: '', skills: '', keywords: '' })
  const [busy, setBusy] = useState(false)
  const [avatarPreview, setAvatarPreview] = useState(null)
  const [avatarFile, setAvatarFile] = useState(null)
  const [avatarBusy, setAvatarBusy] = useState(false)
  const fileInputRef = useRef(null)

  useEffect(() => {
    if (user) {
      setForm({
        name: user.name || '',
        specialty: user.specialty || user.role || '',
        skills: user.skills || '',
        keywords: user.keywords || '',
      })
      setAvatarPreview(user.avatar_url || null)
    }
  }, [user])

  if (!user) {
    return (
      <div className="px-empty px-empty--page">
        <Icon name="user" size={40} />
        <h2>پروفایل کاربری</h2>
        <p>برای مشاهده و ویرایش پروفایل وارد حساب کاربری شو.</p>
        <button type="button" className="px-btn px-btn--primary" onClick={() => openAuth('login')}>ورود / ثبت‌نام</button>
      </div>
    )
  }

  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }))
  const chips = (s) => s.split(',').map((x) => x.trim()).filter(Boolean)

  // انتخاب تصویر پروفایل
  const handleAvatarSelect = (e) => {
    const file = e.target.files?.[0]
    if (!file) return

    // اعتبارسنجی فرمت
    if (!ALLOWED_TYPES.includes(file.type)) {
      toast('فرمت تصویر مجاز نیست. فقط JPEG، PNG و WebP.', 'error')
      e.target.value = ''
      return
    }

    // اعتبارسنجی حجم
    if (file.size > MAX_AVATAR_SIZE) {
      toast('حجم تصویر بیش از ۵ مگابایت است.', 'error')
      e.target.value = ''
      return
    }

    // پیش‌نمایش
    const reader = new FileReader()
    reader.onload = (ev) => {
      setAvatarPreview(ev.target.result)
      setAvatarFile(file)
    }
    reader.readAsDataURL(file)
  }

  // ذخیره تصویر پروفایل
  const handleAvatarSave = async () => {
    if (!avatarFile) return
    setAvatarBusy(true)
    try {
      // آپلود تصویر به سرور — نام فیلد باید با بک‌اند (File(...)) یکی باشد
      const formData = new FormData()
      formData.append('file', avatarFile)
      const res = await apiJson('/api/users/me/avatar', {
        method: 'POST',
        body: formData,
      }, 'آپلود تصویر انجام نشد.')
      setUser(res)
      setAvatarFile(null)
      toast('تصویر پروفایل ذخیره شد.', 'success')
    } catch (err) {
      toast(err.message || 'آپلود تصویر انجام نشد.', 'error')
    } finally {
      setAvatarBusy(false)
    }
  }

  // حذف تصویر از سرور
  const handleAvatarDeleteServer = async () => {
    setAvatarBusy(true)
    try {
      const res = await apiJson('/api/users/me/avatar', { method: 'DELETE' }, 'حذف تصویر انجام نشد.')
      setUser(res)
      setAvatarPreview(null)
      setAvatarFile(null)
      if (fileInputRef.current) fileInputRef.current.value = ''
      toast('تصویر پروفایل حذف شد.', 'success')
    } catch (err) {
      toast(err.message || 'حذف تصویر انجام نشد.', 'error')
    } finally {
      setAvatarBusy(false)
    }
  }

  async function submit(e) {
    e.preventDefault()
    setBusy(true)
    try {
      await saveProfile(form)
      toast('پروفایل و مهارت‌های تو ذخیره شد و فرصت‌ها دوباره امتیازدهی شدند.', 'success')
    } catch (err) {
      toast(err.message, 'error')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="px-page">
      <div className="px-page__head">
        <h1>پروفایل من</h1>
        <p>مهارت‌ها و کلیدواژه‌های تو مبنای امتیاز تناسب فرصت‌ها هستند.</p>
      </div>

      <div className="px-profile">
        {/* کارت پروفایل — بدون نمایش ایمیل */}
        <aside className="px-panel px-profile__card">
          {/* آواتار با امکان آپلود */}
          <div className="px-profile__avatar-wrap">
            <span className="px-avatar px-avatar--xl">
              {avatarPreview ? (
                <img src={avatarPreview} alt={user.name} />
              ) : (
                (user.name?.[0] || '؟')
              )}
            </span>
            <div className="px-profile__avatar-actions">
              <input
                ref={fileInputRef}
                type="file"
                accept={ALLOWED_TYPES.join(',')}
                onChange={handleAvatarSelect}
                className="px-profile__avatar-input"
                id="avatar-upload"
              />
              <label htmlFor="avatar-upload" className="px-btn px-btn--soft px-btn--sm" title="انتخاب تصویر">
                <Icon name="image" size={16} />
                {avatarPreview ? 'تغییر' : 'افزودن تصویر'}
              </label>
              {avatarPreview && (
                <button
                  type="button"
                  className="px-btn px-btn--outline px-btn--sm px-profile__avatar-delete"
                  onClick={handleAvatarDeleteServer}
                  disabled={avatarBusy}
                  title="حذف تصویر"
                >
                  <Icon name="trash-2" size={16} />
                  حذف
                </button>
              )}
            </div>
            {avatarFile && (
              <button
                type="button"
                className="px-btn px-btn--primary px-btn--sm"
                onClick={handleAvatarSave}
                disabled={avatarBusy}
              >
                {avatarBusy ? <><Icon name="refresh-cw" size={16} className="px-nl__spin" />در حال ذخیره…</> : <><Icon name="save" size={16} />ذخیره تصویر</>}
              </button>
            )}
          </div>

          <h2>{user.name}</h2>
          <p className="px-profile__username" dir="ltr">@{user.username || user.email?.split('@')[0]}</p>

          <dl>
            <div><dt>تخصص</dt><dd>{user.specialty || user.role}</dd></div>
            <div><dt>نوع حساب</dt><dd>{user.account_role === 'admin' ? 'مدیر' : 'کاربر'}</dd></div>
            <div><dt>عضویت از</dt><dd>{formatDateTime(user.created_at)}</dd></div>
          </dl>
        </aside>

        {/* فرم ویرایش پروفایل */}
        <form className="px-panel px-form" onSubmit={submit}>
          <div className="px-form__grid">
            <label className="px-field">
              <span>نام نمایشی</span>
              <input type="text" required minLength={2} maxLength={80} value={form.name} onChange={set('name')} />
            </label>
            <label className="px-field">
              <span>عنوان شغلی / تخصص</span>
              <input type="text" maxLength={100} value={form.specialty} onChange={set('specialty')} />
            </label>
            <label className="px-field px-field--wide">
              <span>مهارت‌های فنی <small>(با کاما جدا کن)</small></span>
              <input type="text" maxLength={2000} dir="ltr" value={form.skills} onChange={set('skills')} placeholder="React, Python, WordPress" />
              <div className="px-chipset">{chips(form.skills).map((s) => <span key={s} className="px-chip">{s}</span>)}</div>
            </label>
            <label className="px-field px-field--wide">
              <span>کلیدواژه‌های مورد علاقه <small>(با کاما جدا کن)</small></span>
              <input type="text" maxLength={2000} value={form.keywords} onChange={set('keywords')} placeholder="وب, سایت, فروشگاه" />
              <div className="px-chipset">{chips(form.keywords).map((s) => <span key={s} className="px-chip">{s}</span>)}</div>
            </label>
          </div>
          <div className="px-form__actions">
            <button type="submit" className="px-btn px-btn--primary" disabled={busy}>
              <Icon name="save" size={18} />
              {busy ? 'در حال ذخیره…' : 'ذخیره پروفایل و امتیازدهی مجدد'}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
