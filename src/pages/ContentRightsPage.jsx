import { SITE_CONFIG } from '../lib/siteConfig'
import { CURRENT_YEAR } from '../lib/siteConfig'

export default function ContentRightsPage() {
  const { name, contact } = SITE_CONFIG

  return (
    <div className="px-page">
      <div className="px-page__head">
        <h1>حقوق مالکیت محتوا</h1>
        <p>نسخه {SITE_CONFIG.version} — © {CURRENT_YEAR} {name}</p>
      </div>

      <div className="px-legal">
        <div className="px-panel px-legal__content">
          <section>
            <h2>۱. محتوای {name}</h2>
            <p>
              تمام محتوای تولیدشده توسط {name}، از جمله:
            </p>
            <ul>
              <li>امتیازدهی و رتبه‌بندی پروژه‌ها</li>
              <li>نتایج جست‌وجوی هوشمند</li>
              <li>طراحی رابط کاربری و کد منبع</li>
              <li>تصاویر و آیکون‌ها</li>
            </ul>
            <p>
              متعلق به {name} است و تحت حمایت قوانین مالکیت فکری قرار دارد.
            </p>
          </section>

          <section>
            <h2>۲. محتوای منابع بیرونی</h2>
            <p>
              اطلاعات پروژه‌ها از منابع بیرونی مانند پونیشا، کارلنسر و پارس‌کدرز جمع‌آوری می‌شود.
              این اطلاعات متعلق به منابع اصلی است.
            </p>
            <ul>
              <li>{name} این اطلاعات را صرفاً برای نمایش و جست‌وجو استفاده می‌کند.</li>
              <li>حقوق مالکیت اطلاعات متعلق به منابع اصلی است.</li>
              <li>برای استفاده تجاری از این اطلاعات، باید از منبع اصلی اجازه بگیرید.</li>
            </ul>
          </section>

          <section>
            <h2>۳. استفاده از محتوا</h2>
            <p>شما مجاز هستید:</p>
            <ul>
              <li>محتوا را برای استفاده شخصی مشاهده و ذخیره کنید.</li>
              <li>لینک پروژه‌ها را با دیگران به اشتراک بگذارید.</li>
            </ul>
            <p>شما مجاز نیستید:</p>
            <ul>
              <li>محتوا را بدون اجازه کتبی بازتولید کنید.</li>
              <li>از محتوا برای اهداف تجاری استفاده کنید.</li>
              <li>اطلاعات منابع بیرونی را به نام خود منتشر کنید.</li>
            </ul>
          </section>

          <section>
            <h2>۴. گزارش نقض حقوق</h2>
            <p>
              اگر فکر می‌کنید محتوایی در {name} نقض حقوق مالکیت شماست،
              لطفاً با ما تماس بگیرید و مدارک لازم را ارائه دهید.
            </p>
            <ul>
              <li>ایمیل: <a href={`mailto:${contact.email}`} dir="ltr">{contact.email}</a></li>
              <li>تلگرام: <a href={contact.telegram.url} target="_blank" rel="noopener noreferrer" dir="ltr">@{contact.telegram.username}</a></li>
            </ul>
          </section>
        </div>
      </div>
    </div>
  )
}
