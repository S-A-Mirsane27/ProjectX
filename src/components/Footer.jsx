import Icon from './Icon'
import { SITE_CONFIG, CURRENT_YEAR } from '../lib/siteConfig'

export default function Footer() {
  const { name, tagline, contactEmail, supportId, quickLinks, legalLinks } = SITE_CONFIG

  return (
    <footer className="px-footer">
      <div className="px-footer__inner">
        {/* درباره ProjectX */}
        <div className="px-footer__col px-footer__about">
          <div className="px-footer__brand">
            <strong>{name}</strong>
            <span>{tagline}</span>
          </div>
          <p>
            {name} پلتفرمی برای پیدا کردن بهترین پروژه‌های فریلنسری از منابع مختلف است.
            با استفاده از جست‌وجوی هوشمند و فیلترهای دقیق، فرصت‌های مناسب مهارت‌هایت را سریع‌تر پیدا کن.
          </p>
        </div>

        {/* دسترسی سریع */}
        <div className="px-footer__col">
          <h3>دسترسی سریع</h3>
          <ul className="px-footer__links">
            {quickLinks.map((link) => (
              <li key={link.href}><a href={link.href}>{link.label}</a></li>
            ))}
          </ul>
        </div>

        {/* تماس با ما */}
        <div className="px-footer__col">
          <h3>تماس با ما</h3>
          <ul className="px-footer__links">
            <li>
              <a href={`mailto:${contactEmail}`} className="px-footer__contact">
                <Icon name="mail" size={16} />
                <span dir="ltr">{contactEmail}</span>
              </a>
            </li>
          </ul>
        </div>

        {/* پشتیبانی */}
        <div className="px-footer__col">
          <h3>پشتیبانی</h3>
          <ul className="px-footer__links">
            <li>
              <a href={`mailto:${contactEmail}`} className="px-footer__contact">
                <Icon name="headset" size={16} />
                <span>ارتباط با پشتیبانی</span>
              </a>
            </li>
            {supportId && (
              <li>
                <span className="px-footer__support-id">
                  <Icon name="key-round" size={16} />
                  <span>شناسه پشتیبانی: <code dir="ltr">{supportId}</code></span>
                </span>
              </li>
            )}
            {!supportId && (
              <li className="px-footer__muted">
                <Icon name="info" size={14} />
                <span>شناسه پشتیبانی به‌زودی اضافه می‌شود.</span>
              </li>
            )}
          </ul>
        </div>

        {/* قوانین و حریم خصوصی — فقط صفحات موجود */}
        {legalLinks.length > 0 && (
          <div className="px-footer__col">
            <h3>قوانین و حریم خصوصی</h3>
            <ul className="px-footer__links">
              {legalLinks.map((link) => (
                <li key={link.href}><a href={link.href}>{link.label}</a></li>
              ))}
            </ul>
          </div>
        )}
      </div>

      {/* پایین فوتر */}
      <div className="px-footer__bottom">
        <span>© {CURRENT_YEAR} {name} — تمام حقوق محفوظ است.</span>
        <span className="px-footer__dev">طراحی و توسعه {name}</span>
      </div>
    </footer>
  )
}
