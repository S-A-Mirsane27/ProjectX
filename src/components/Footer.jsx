import { useState } from 'react'
import Icon from './Icon'
import { SITE_CONFIG, CURRENT_YEAR } from '../lib/siteConfig'

// بخش فوتر با قابلیت آکاردئونی در موبایل
function FooterSection({ title, children, defaultOpen = true }) {
  const [open, setOpen] = useState(defaultOpen)

  return (
    <div className={`px-footer__section ${open ? 'is-open' : ''}`}>
      <button
        type="button"
        className="px-footer__section-toggle"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        <h3>{title}</h3>
        <Icon name="chevron-down" size={16} className="px-footer__section-chevron" />
      </button>
      <div className="px-footer__section-content">
        {children}
      </div>
    </div>
  )
}

export default function Footer() {
  const { name, tagline, description, contact, quickLinks, helpLinks, legalLinks, version } = SITE_CONFIG

  return (
    <footer className="px-footer">
      <div className="px-footer__inner">
        {/* درباره ProjectX */}
        <div className="px-footer__col px-footer__about">
          <div className="px-footer__brand">
            <strong>{name}</strong>
            <span>{tagline}</span>
          </div>
          <p>{description}</p>
          <div className="px-footer__disclaimer">
            <Icon name="info" size={14} />
            <p>
              فرصت‌ها از منابع بیرونی جمع‌آوری می‌شوند. اطلاعات ممکن است در منبع اصلی تغییر کرده یا منقضی شده باشند.
              برای بررسی جزئیات نهایی به منبع اصلی مراجعه کنید. {name} کارفرما یا منتشرکننده اصلی پروژه‌ها نیست.
            </p>
          </div>
        </div>

        {/* دسترسی سریع */}
        <FooterSection title="دسترسی سریع">
          <ul className="px-footer__links">
            {quickLinks.map((link) => (
              <li key={link.href}>
                <a href={link.href}>{link.label}</a>
              </li>
            ))}
          </ul>
        </FooterSection>

        {/* راهنما و پشتیبانی */}
        <FooterSection title="راهنما و پشتیبانی">
          <ul className="px-footer__links">
            {helpLinks.map((link) => (
              <li key={link.href}>
                <a href={link.href}>{link.label}</a>
              </li>
            ))}
          </ul>
        </FooterSection>

        {/* قوانین و حریم خصوصی */}
        <FooterSection title="قوانین و حریم خصوصی">
          <ul className="px-footer__links">
            {legalLinks.map((link) => (
              <li key={link.href}>
                <a href={link.href}>{link.label}</a>
              </li>
            ))}
          </ul>
        </FooterSection>

        {/* ارتباط با ما */}
        <FooterSection title="ارتباط با ما">
          <ul className="px-footer__contact-list">
            <li>
              <a href={`mailto:${contact.email}`} className="px-footer__contact-item">
                <span className="px-footer__contact-icon">
                  <Icon name="mail" size={18} />
                </span>
                <span className="px-footer__contact-info">
                  <strong>ایمیل</strong>
                  <span dir="ltr">{contact.email}</span>
                </span>
              </a>
            </li>
            <li>
              <a href={contact.telegram.url} target="_blank" rel="noopener noreferrer" className="px-footer__contact-item">
                <span className="px-footer__contact-icon">
                  <Icon name="send" size={18} />
                </span>
                <span className="px-footer__contact-info">
                  <strong>تلگرام</strong>
                  <span dir="ltr">@{contact.telegram.username}</span>
                </span>
              </a>
            </li>
            <li>
              <a href={contact.bale.url} target="_blank" rel="noopener noreferrer" className="px-footer__contact-item">
                <span className="px-footer__contact-icon">
                  <Icon name="message-circle" size={18} />
                </span>
                <span className="px-footer__contact-info">
                  <strong>بله</strong>
                  <span dir="ltr">@{contact.bale.username}</span>
                </span>
              </a>
            </li>
          </ul>
        </FooterSection>
      </div>

      {/* پایین فوتر */}
      <div className="px-footer__bottom">
        <div className="px-footer__bottom-left">
          <span>© {CURRENT_YEAR} {name} — تمام حقوق محفوظ است.</span>
        </div>
        <div className="px-footer__bottom-right">
          <span className="px-footer__dev">طراحی و توسعه {name}</span>
          <span className="px-footer__version">نسخه {version}</span>
        </div>
      </div>
    </footer>
  )
}
