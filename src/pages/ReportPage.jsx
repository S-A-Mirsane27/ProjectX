import { useState } from 'react'
import Icon from '../components/Icon'
import { useRoute } from '../lib/router'
import { SITE_CONFIG } from '../lib/siteConfig'

const REPORT_TYPES = [
  { value: 'technical', label: 'مشکل فنی', icon: 'bug' },
  { value: 'invalid', label: 'پروژه نامعتبر', icon: 'flag' },
  { value: 'spam', label: 'spam یا تقلب', icon: 'shield-alert' },
  { value: 'other', label: 'سایر', icon: 'help-circle' },
]

const PAGES = [
  { value: 'home', label: 'صفحه اصلی' },
  { value: 'search', label: 'صفحه جست‌وجو' },
  { value: 'categories', label: 'دسته‌بندی‌ها' },
  { value: 'sources', label: 'منابع' },
  { value: 'profile', label: 'پروفایل' },
  { value: 'settings', label: 'تنظیمات' },
  { value: 'detail', label: 'جزئیات پروژه' },
  { value: 'other', label: 'سایر' },
]

export default function ReportPage() {
  const route = useRoute()
  const initialType = route.params.type === 'invalid' ? 'invalid' : 'technical'

  const [form, setForm] = useState({
    type: initialType,
    title: '',
    description: '',
    page: '',
    projectUrl: '',
  })
  const [status, setStatus] = useState({ state: 'idle', message: '' })

  const set = (field) => (e) => {
    setForm((f) => ({ ...f, [field]: e.target.value }))
    if (status.state !== 'idle') setStatus({ state: 'idle', message: '' })
  }

  const handleSubmit = (e) => {
    e.preventDefault()

    // اعتبارسنجی
    if (!form.title.trim()) {
      setStatus({ state: 'error', message: 'لطفاً عنوان مشکل را وارد کنید.' })
      return
    }
    if (!form.description.trim()) {
      setStatus({ state: 'error', message: 'لطفاً توضیحات مشکل را وارد کنید.' })
      return
    }

    // ساخت متن ایمیل
    const subject = `[${REPORT_TYPES.find((t) => t.value === form.type)?.label || 'گزارش'}] ${form.title}`
    const body = [
      `نوع مشکل: ${REPORT_TYPES.find((t) => t.value === form.type)?.label || form.type}`,
      `عنوان: ${form.title}`,
      '',
      'توضیحات:',
      form.description,
      '',
      form.page ? `صفحه مرتبط: ${form.page}` : '',
      form.projectUrl ? `لینک پروژه: ${form.projectUrl}` : '',
      '',
      '---',
      `ارسال‌شده از ProjectX`,
      `زمان: ${new Date().toLocaleString('fa-IR')}`,
    ].filter(Boolean).join('\n')

    // باز کردن اپلیکیشن ایمیل با متن آماده
    const mailtoUrl = `mailto:${SITE_CONFIG.contact.email}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`
    window.location.href = mailtoUrl

    // اعلام صادقانه — بدون ادعای ارسال موفق
    setStatus({
      state: 'info',
      message: 'اپلیکیشن ایمیل شما باز شد. اگر باز نشد، می‌توانید مستقیماً به ایمیل زیر پیام بدهید:',
    })
  }

  // currentType is computed but not currently used in the JSX
  // const currentType = REPORT_TYPES.find((t) => t.value === form.type)

  return (
    <div className="px-page">
      <div className="px-page__head">
        <h1>گزارش مشکل</h1>
        <p>مشکلی را که مشاهده کرده‌اید گزارش دهید تا بررسی شود</p>
      </div>

      <div className="px-report">
        <form className="px-panel px-form" onSubmit={handleSubmit}>
          {/* نوع مشکل */}
          <div className="px-field">
            <span>نوع مشکل</span>
            <div className="px-report__types">
              {REPORT_TYPES.map((type) => (
                <button
                  key={type.value}
                  type="button"
                  className={`px-report__type ${form.type === type.value ? 'is-active' : ''}`}
                  onClick={() => setForm((f) => ({ ...f, type: type.value }))}
                  aria-pressed={form.type === type.value}
                >
                  <Icon name={type.icon} size={20} />
                  <span>{type.label}</span>
                </button>
              ))}
            </div>
          </div>

          {/* عنوان */}
          <label className="px-field">
            <span>عنوان مشکل</span>
            <input
              type="text"
              required
              maxLength={200}
              value={form.title}
              onChange={set('title')}
              placeholder="مثلاً: خطای ۵۰۰ در صفحه جست‌وجو"
            />
          </label>

          {/* توضیحات */}
          <label className="px-field">
            <span>توضیحات</span>
            <textarea
              required
              rows={5}
              maxLength={2000}
              value={form.description}
              onChange={set('description')}
              placeholder="مشکل را با جزئیات شرح دهید..."
              className="px-field__textarea"
            />
          </label>

          {/* صفحه مرتبط */}
          <label className="px-field">
            <span>صفحه یا بخش مرتبط (اختیاری)</span>
            <select value={form.page} onChange={set('page')} className="px-field__select">
              <option value="">انتخاب کنید...</option>
              {PAGES.map((p) => (
                <option key={p.value} value={p.value}>{p.label}</option>
              ))}
            </select>
          </label>

          {/* لینک پروژه (فقط برای گزارش پروژه نامعتبر) */}
          {form.type === 'invalid' && (
            <label className="px-field">
              <span>لینک پروژه نامعتبر</span>
              <input
                type="url"
                dir="ltr"
                value={form.projectUrl}
                onChange={set('projectUrl')}
                placeholder="https://..."
                className="px-field__input-ltr"
              />
            </label>
          )}

          {/* وضعیت ارسال */}
          {status.state !== 'idle' && (
            <div className={`px-note ${status.state === 'error' ? 'px-note--error' : ''}`}>
              <Icon name={status.state === 'error' ? 'triangle-alert' : 'info'} size={18} />
              <div>
                <p>{status.message}</p>
                {status.state === 'info' && (
                  <p className="px-report__email-hint">
                    ایمیل: <a href={`mailto:${SITE_CONFIG.contact.email}`} dir="ltr">{SITE_CONFIG.contact.email}</a>
                  </p>
                )}
              </div>
            </div>
          )}

          {/* دکمه ارسال */}
          <div className="px-form__actions">
            <button type="submit" className="px-btn px-btn--primary">
              <Icon name="send" size={18} />
              ارسال گزارش
            </button>
            <a href="#/" className="px-btn px-btn--outline">
              انصراف
            </a>
          </div>
        </form>

        {/* اطلاعات تکمیلی */}
        <aside className="px-panel px-report__info">
          <h2><Icon name="info" size={18} /> نکات مهم</h2>
          <ul className="px-report__info-list">
            <li>
              <Icon name="check" size={16} />
              <span>گزارش شما از طریق ایمیل ارسال می‌شود.</span>
            </li>
            <li>
              <Icon name="check" size={16} />
              <span>لطفاً توضیحات کامل و دقیق بنویسید.</span>
            </li>
            <li>
              <Icon name="check" size={16} />
              <span>در صورت امکان، لینک صفحه مرتبط را اضافه کنید.</span>
            </li>
            <li>
              <Icon name="check" size={16} />
              <span>برای گزارش پروژه نامعتبر، لینک پروژه را حتماً وارد کنید.</span>
            </li>
          </ul>

          <div className="px-report__contact">
            <h3>راه‌های دیگر ارتباط</h3>
            <ul className="px-footer__contact-list">
              <li>
                <a href={`mailto:${SITE_CONFIG.contact.email}`} className="px-footer__contact-item">
                  <span className="px-footer__contact-icon">
                    <Icon name="mail" size={16} />
                  </span>
                  <span className="px-footer__contact-info">
                    <span dir="ltr">{SITE_CONFIG.contact.email}</span>
                  </span>
                </a>
              </li>
              <li>
                <a href={SITE_CONFIG.contact.telegram.url} target="_blank" rel="noopener noreferrer" className="px-footer__contact-item">
                  <span className="px-footer__contact-icon">
                    <Icon name="send" size={16} />
                  </span>
                  <span className="px-footer__contact-info">
                    <span dir="ltr">@{SITE_CONFIG.contact.telegram.username}</span>
                  </span>
                </a>
              </li>
            </ul>
          </div>
        </aside>
      </div>
    </div>
  )
}
