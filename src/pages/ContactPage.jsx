import Icon from '../components/Icon'
import { SITE_CONFIG } from '../lib/siteConfig'

export default function ContactPage() {
  const { contact } = SITE_CONFIG

  return (
    <div className="px-page">
      <div className="px-page__head">
        <h1>تماس با ما</h1>
        <p>برای ارتباط با تیم ProjectX از یکی از راه‌های زیر استفاده کنید</p>
      </div>

      <div className="px-contact">
        {/* کارت‌های ارتباطی */}
        <div className="px-contact__cards">
          {/* ایمیل */}
          <a href={`mailto:${contact.email}`} className="px-contact__card">
            <div className="px-contact__card-icon">
              <Icon name="mail" size={28} />
            </div>
            <h2>ایمیل</h2>
            <p>برای سوالات عمومی و پشتیبانی</p>
            <span className="px-contact__card-value" dir="ltr">{contact.email}</span>
          </a>

          {/* تلگرام */}
          <a href={contact.telegram.url} target="_blank" rel="noopener noreferrer" className="px-contact__card">
            <div className="px-contact__card-icon">
              <Icon name="send" size={28} />
            </div>
            <h2>تلگرام</h2>
            <p>برای ارتباط سریع‌تر</p>
            <span className="px-contact__card-value" dir="ltr">@{contact.telegram.username}</span>
          </a>

          {/* بله */}
          <a href={contact.bale.url} target="_blank" rel="noopener noreferrer" className="px-contact__card">
            <div className="px-contact__card-icon">
              <Icon name="message-circle" size={28} />
            </div>
            <h2>بله</h2>
            <p>پیام‌رسان بله</p>
            <span className="px-contact__card-value" dir="ltr">@{contact.bale.username}</span>
          </a>
        </div>

        {/* اطلاعات تکمیلی */}
        <div className="px-contact__info">
          <div className="px-panel">
            <h2><Icon name="clock" size={18} /> زمان پاسخگویی</h2>
            <p>
              تلاش می‌کنیم حداکثر تا ۲۴ ساعت کاری به پیام‌های شما پاسخ دهیم.
              در روزهای تعطیل ممکن است پاسخ با تأخیر ارسال شود.
            </p>
          </div>

          <div className="px-panel">
            <h2><Icon name="flag" size={18} /> گزارش مشکل</h2>
            <p>
              اگر مشکلی در استفاده از ProjectX مشاهده کردید،
              می‌توانید از فرم گزارش مشکل استفاده کنید.
            </p>
            <a href="#/report" className="px-btn px-btn--primary" style={{ marginTop: '12px' }}>
              <Icon name="send" size={18} />
              گزارش مشکل
            </a>
          </div>

          <div className="px-panel">
            <h2><Icon name="help-circle" size={18} /> پرسش‌های متداول</h2>
            <p>
              قبل از تماس، پرسش‌های متداول را بررسی کنید؛
              ممکن است پاسخ سوال شما آنجا موجود باشد.
            </p>
            <a href="#/faq" className="px-btn px-btn--outline" style={{ marginTop: '12px' }}>
              <Icon name="help-circle" size={18} />
              مشاهده FAQ
            </a>
          </div>
        </div>

        {/* هشدار امنیتی */}
        <div className="px-contact__security">
          <div className="px-note">
            <Icon name="shield-check" size={18} />
            <div>
              <strong>هشدار امنیتی</strong>
              <p>
                ProjectX هیچ‌گاه درخواست اطلاعات حساس مانند رمز عبور، اطلاعات بانکی یا کد تأیید از طریق پیام‌رسان‌ها نمی‌کند.
                تنها کانال‌های رسمی ارتباطی همین صفحه هستند. در صورت مشاهده پیام مشکوک، آن را نادیده بگیرید و گزارش دهید.
              </p>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
