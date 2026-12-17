import { SITE_CONFIG, CURRENT_YEAR } from '../lib/siteConfig'

export default function TermsPage() {
  const { name, contact } = SITE_CONFIG

  return (
    <div className="px-page">
      <div className="px-page__head">
        <h1>شرایط استفاده</h1>
        <p>نسخه {SITE_CONFIG.version} — © {CURRENT_YEAR} {name}</p>
      </div>

      <div className="px-legal">
        <div className="px-panel px-legal__content">
          <section>
            <h2>۱. معرفی سرویس</h2>
            <p>
              {name} بستری برای جمع‌آوری، دسته‌بندی و جست‌وجوی هوشمند فرصت‌های فریلنسری و پروژه‌های آنلاین از منابع مختلف است.
              با استفاده از این سرویس، شما می‌توانید پروژه‌های مرتبط با مهارت‌های خود را سریع‌تر پیدا کنید.
            </p>
          </section>

          <section>
            <h2>۲. نقش {name}</h2>
            <p>
              {name} صرفاً یک واسط جمع‌آوری و نمایش اطلاعات است. ما:
            </p>
            <ul>
              <li>کارفرما نیستیم</li>
              <li>منتشرکننده اصلی پروژه‌ها نیستیم</li>
              <li>تضمین‌کننده پروژه‌ها نیستیم</li>
              <li>هیچ تضمین پرداخت، ضمانت معامله یا خدمات امانی ارائه نمی‌دهیم</li>
            </ul>
            <p>
              برای اطمینان از صحت پروژه، همیشه به منبع اصلی مراجعه کنید.
            </p>
          </section>

          <section>
            <h2>۳. مسئولیت کاربر</h2>
            <p>با استفاده از {name}، شما متعهد می‌شوید:</p>
            <ul>
              <li>اطلاعات صحیح و به‌روز در پروفایل خود وارد کنید.</li>
              <li>از سرویس برای اهداف قانونی استفاده کنید.</li>
              <li>پروژه‌ها را قبل از شرکت، در منبع اصلی بررسی کنید.</li>
              <li>مسئولیت ارتباط با کارفرمایان و شرکت در پروژه‌ها بر عهده شماست.</li>
            </ul>
          </section>

          <section>
            <h2>۴. محتوای منابع بیرونی</h2>
            <p>
              اطلاعات پروژه‌ها از منابع بیرونی مانند پونیشا، کارلنسر و پارس‌کدرز جمع‌آوری می‌شود.
              این اطلاعات ممکن است:
            </p>
            <ul>
              <li>در منبع اصلی تغییر کرده باشند.</li>
              <li>منقضی شده باشند.</li>
              <li>نادرست یا ناقص باشند.</li>
            </ul>
            <p>
              {name} مسئولیتی در قبال صحت، کامل بودن یا به‌روز بودن این اطلاعات ندارد.
            </p>
          </section>

          <section>
            <h2>۵. محدودیت مسئولیت</h2>
            <p>
              {name} «به همان وضعیت» ارائه می‌شود. ما هیچ ضمانتی در مورد:
            </p>
            <ul>
              <li>دسترسی مداوم و بدون وقفه سرویس</li>
              <li>صحت اطلاعات جمع‌آوری‌شده</li>
              <li>موفقیت در یافتن پروژه</li>
              <li>نتایج حاصل از استفاده از سرویس</li>
            </ul>
            <p>ارائه نمی‌دهیم.</p>
          </section>

          <section>
            <h2>۶. تغییرات شرایط</h2>
            <p>
              ما حق تغییر این شرایط را در هر زمان داریم.
              استفاده شما از سرویس پس از اعمال تغییرات، به معنای پذیرش شرایط جدید است.
            </p>
          </section>

          <section>
            <h2>۷. ارتباط با ما</h2>
            <p>برای هرگونه سوال درباره این شرایط، با ما در تماس باشید:</p>
            <ul>
              <li>ایمیل: <a href={`mailto:${contact.email}`} dir="ltr">{contact.email}</a></li>
              <li>تلگرام: <a href={contact.telegram.url} target="_blank" rel="noopener noreferrer" dir="ltr">@{contact.telegram.username}</a></li>
              <li>بله: <a href={contact.bale.url} target="_blank" rel="noopener noreferrer" dir="ltr">@{contact.bale.username}</a></li>
            </ul>
          </section>
        </div>
      </div>
    </div>
  )
}
