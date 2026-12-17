import { SITE_CONFIG, CURRENT_YEAR } from '../lib/siteConfig'

export default function CookiesPage() {
  const { name, contact } = SITE_CONFIG

  return (
    <div className="px-page">
      <div className="px-page__head">
        <h1>سیاست کوکی‌ها</h1>
        <p>نسخه {SITE_CONFIG.version} — © {CURRENT_YEAR} {name}</p>
      </div>

      <div className="px-legal">
        <div className="px-panel px-legal__content">
          <section>
            <h2>۱. کوکی چیست؟</h2>
            <p>
              کوکی فایل کوچکی است که در مرورگر شما ذخیره می‌شود و به وب‌سایت‌ها کمک می‌کند
              اطلاعات مربوط به بازدید شما را به خاطر بسپارند.
            </p>
          </section>

          <section>
            <h2>۲. کوکی‌های مورد استفاده {name}</h2>
            <p>{name} فقط از کوکی‌های ضروری استفاده می‌کند:</p>

            <div className="px-cookies__table">
              <table className="px-table">
                <thead>
                  <tr>
                    <th>نام کوکی</th>
                    <th>هدف</th>
                    <th>مدت</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td dir="ltr">px_session</td>
                    <td>احراز هویت و حفظ نشست کاربر</td>
                    <td>۱۴ روز</td>
                  </tr>
                  <tr>
                    <td dir="ltr">px_theme</td>
                    <td>ذخیره ترجیح حالت روشن/تاریک</td>
                    <td>دائمی</td>
                  </tr>
                  <tr>
                    <td dir="ltr">px_sidebar</td>
                    <td>ذخیره وضعیت باز/بسته بودن پنل فیلتر</td>
                    <td>دائمی</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section>
            <h2>۳. کوکی‌هایی که استفاده نمی‌کنیم</h2>
            <ul>
              <li>کوکی‌های تبلیغاتی</li>
              <li>کوکی‌های ردیابی (Tracking)</li>
              <li>کوکی‌های اشخاص ثالث</li>
              <li>کوکی‌های تحلیل رفتار کاربران</li>
            </ul>
          </section>

          <section>
            <h2>۴. مدیریت کوکی‌ها</h2>
            <p>
              می‌توانید کوکی‌های مرورگر خود را از تنظیمات مرورگر مدیریت کنید.
              توجه داشته باشید که حذف کوکی‌ها ممکن است باعث خروج شما از حساب کاربری شود.
            </p>
          </section>

          <section>
            <h2>۵. ارتباط با ما</h2>
            <p>برای هرگونه سوال درباره کوکی‌ها، با ما در تماس باشید:</p>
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
