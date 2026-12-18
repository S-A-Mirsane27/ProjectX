import { SITE_CONFIG, CURRENT_YEAR } from '../lib/siteConfig'

export default function CookiesPage() {
  const { name, contact } = SITE_CONFIG

  return (
    <div className="px-page">
      <div className="px-page__head">
        <h1>سیاست کوکی‌ها و ذخیره‌سازی مرورگر</h1>
        <p>نسخه {SITE_CONFIG.version} — © {CURRENT_YEAR} {name}</p>
      </div>

      <div className="px-legal">
        <div className="px-panel px-legal__content">
          <section>
            <h2>۱. کوکی و ذخیره‌سازی مرورگر چیست؟</h2>
            <p>
              کوکی (Cookie) فایل کوچکی است که وب‌سایت‌ها در مرورگر شما ذخیره می‌کنند.
              localStorage نیز یک ابزار ذخیره‌سازی در مرورگر است که داده‌ها را به‌صورت محلی نگه می‌دارد.
              هر دو متفاوت هستند و نقش‌های متفاوتی دارند.
            </p>
          </section>

          <section>
            <h2>۲. کوکی‌های مورد استفاده {name}</h2>
            <p>{name} فقط از کوکی ضروری برای احراز هویت استفاده می‌کند:</p>

            <div className="px-cookies__table">
              <table className="px-table">
                <thead>
                  <tr>
                    <th>نام کوکی</th>
                    <th>نوع</th>
                    <th>هدف</th>
                    <th>مدت</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td dir="ltr">px_session</td>
                    <td>Cookie (HttpOnly)</td>
                    <td>احراز هویت و حفظ نشست کاربر — قابل دسترسی فقط توسط سرور</td>
                    <td>۱۴ روز</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p style={{ marginTop: '8px', fontSize: '13px', color: 'var(--c-text-2)' }}>
              توجه: کوکی px_session از نوع HttpOnly است و جاوااسکریپت نمی‌تواند به آن دسترسی داشته باشد.
              این کوکی فقط برای احراز هویت استفاده می‌شود و اطلاعات شخصی در آن ذخیره نمی‌شود.
            </p>
          </section>

          <section>
            <h2>۳. اطلاعات ذخیره‌شده در localStorage مرورگر</h2>
            <p>
              این موارد در localStorage مرورگر شما ذخیره می‌شوند و <strong>کوکی نیستند</strong>:
            </p>

            <div className="px-cookies__table">
              <table className="px-table">
                <thead>
                  <tr>
                    <th>نام</th>
                    <th>نوع</th>
                    <th>هدف</th>
                    <th>مدت</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td dir="ltr">px_theme</td>
                    <td>localStorage</td>
                    <td>ذخیره ترجیح حالت روشن/تاریک رابط کاربری</td>
                    <td>دائمی</td>
                  </tr>
                  <tr>
                    <td dir="ltr">px_sidebar</td>
                    <td>localStorage</td>
                    <td>ذخیره وضعیت باز/بسته بودن پنل فیلتر</td>
                    <td>دائمی</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p style={{ marginTop: '8px', fontSize: '13px', color: 'var(--c-text-2)' }}>
              این اطلاعات فقط ترجیحات ظاهری شما هستند و هیچ اطلاعات شخصی یا احراز هویت در آنها ذخیره نمی‌شود.
              با پاک کردن داده‌های مرورگر، این ترجیحات حذف می‌شوند.
            </p>
          </section>

          <section>
            <h2>۴. چیزهایی که {name} استفاده نمی‌کند</h2>
            <ul>
              <li>کوکی‌های تبلیغاتی</li>
              <li>کوکی‌های ردیابی (Tracking)</li>
              <li>کوکی‌های اشخاص ثالث</li>
              <li>کوکی‌های تحلیل رفتار کاربران</li>
              <li>ذخیره اطلاعات احراز هویت (رمز عبور، توکن و غیره) در localStorage</li>
            </ul>
          </section>

          <section>
            <h2>۵. مدیریت کوکی‌ها و داده‌های مرورگر</h2>
            <p>
              می‌توانید کوکی‌ها و داده‌های localStorage مرورگر خود را از تنظیمات مرورگر مدیریت کنید.
              توجه داشته باشید که:
            </p>
            <ul>
              <li>حذف کوکی px_session باعث خروج شما از حساب کاربری می‌شود.</li>
              <li>حذف localStorage باعث بازگشت ترجیحات ظاهری به حالت پیش‌فرض می‌شود.</li>
              <li>هیچ اطلاعات حساسی در localStorage ذخیره نمی‌شود.</li>
            </ul>
          </section>

          <section>
            <h2>۶. ارتباط با ما</h2>
            <p>برای هرگونه سوال درباره کوکی‌ها و حریم خصوصی، با ما در تماس باشید:</p>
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