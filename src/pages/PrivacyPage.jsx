import { SITE_CONFIG, CURRENT_YEAR } from '../lib/siteConfig'

export default function PrivacyPage() {
  const { name, contact } = SITE_CONFIG

  return (
    <div className="px-page">
      <div className="px-page__head">
        <h1>سیاست حفظ حریم خصوصی</h1>
        <p>نسخه {SITE_CONFIG.version} — © {CURRENT_YEAR} {name}</p>
      </div>

      <div className="px-legal">
        <div className="px-panel px-legal__content">
          <section>
            <h2>۱. اطلاعات جمع‌آوری‌شده</h2>
            <p>{name} اطلاعات زیر را جمع‌آوری می‌کند:</p>
            <ul>
              <li><strong>اطلاعات حساب کاربری:</strong> نام، ایمیل، رمز عبور (رمزگذاری‌شده)، تخصص، مهارت‌ها و کلیدواژه‌ها.</li>
              <li><strong>اطلاعات پروفایل:</strong> تصویر پروفایل (در صورت آپلود)، تاریخ عضویت.</li>
              <li><strong>اطلاعات استفاده:</strong> پروژه‌های ذخیره‌شده، ترجیحات جست‌وجو و فیلترها.</li>
            </ul>
          </section>

          <section>
            <h2>۲. نحوه استفاده از اطلاعات</h2>
            <p>اطلاعات شما صرفاً برای:</p>
            <ul>
              <li>ارائه خدمات شخصی‌سازی‌شده (امتیازدهی بر اساس مهارت‌ها)</li>
              <li>نمایش پروژه‌های ذخیره‌شده</li>
              <li>بهبود تجربه کاربری</li>
              <li>ارتباط با شما در صورت نیاز</li>
            </ul>
            <p>استفاده می‌شود.</p>
          </section>

          <section>
            <h2>۳. اشتراک‌گذاری اطلاعات</h2>
            <p>ما اطلاعات شخصی شما را با اشخاص ثالث به اشتراک نمی‌گذاریم، مگر:</p>
            <ul>
              <li>به درخواست قانونی</li>
              <li>برای محافظت از حقوق و امنیت کاربران</li>
            </ul>
          </section>

          <section>
            <h2>۴. امنیت اطلاعات</h2>
            <p>ما اقدامات امنیتی زیر را اجرا می‌کنیم:</p>
            <ul>
              <li>رمزنگاری رمز عبور با الگوریتم PBKDF2</li>
              <li>استفاده از کوکی‌های HttpOnly برای نشست کاربران</li>
              <li>محافظت از مسیرهای API با OriginGuard</li>
              <li>محدودیت نرخ درخواست‌ها (Rate Limiting)</li>
            </ul>
          </section>

          <section>
            <h2>۵. حقوق کاربر</h2>
            <p>شما حق دارید:</p>
            <ul>
              <li>اطلاعات خود را مشاهده و ویرایش کنید.</li>
              <li>پروفایل، مهارت‌ها و کلیدواژه‌های خود را تغییر دهید.</li>
              <li>تصویر پروفایل خود را تغییر یا حذف کنید.</li>
              <li>از جمع‌آوری اطلاعات جلوگیری کنید (با عدم استفاده از سرویس).</li>
            </ul>
            <p style={{ marginTop: '8px', fontSize: '13px', color: 'var(--c-text-2)' }}>
              توجه: در نسخه فعلی، حذف کامل حساب کاربری از طریق رابط کاربری در دسترس نیست.
              برای درخواست حذف حساب، با ما تماس بگیرید.
            </p>
          </section>

          <section>
            <h2>۶. کوکی‌ها</h2>
            <p>
              {name} از کوکی‌های ضروری برای حفظ نشست کاربران استفاده می‌کند.
              این کوکی‌ها حاوی اطلاعات شخصی نبوده و صرفاً برای احراز هویت کاربران هستند.
              ما از کوکی‌های تبلیغاتی یا ردیابی استفاده نمی‌کنیم.
            </p>
          </section>

          <section>
            <h2>۷. ارتباط با ما</h2>
            <p>برای هرگونه سوال درباره حریم خصوصی، با ما در تماس باشید:</p>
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
