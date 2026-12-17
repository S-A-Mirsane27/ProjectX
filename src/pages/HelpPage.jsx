import Icon from '../components/Icon'

const HELP_SECTIONS = [
  {
    id: 'getting-started',
    title: 'شروع کار با ProjectX',
    icon: 'rocket',
    steps: [
      'وارد حساب کاربری شوید یا حساب جدید بسازید.',
      'در صفحه پروفایل، مهارت‌ها و کلیدواژه‌های خود را وارد کنید.',
      'از صفحه اصلی، ردیف‌های پیشنهادی را بررسی کنید.',
      'از نوار جست‌وجوی بالای سایت برای یافتن پروژه‌های خاص استفاده کنید.',
    ],
  },
  {
    id: 'smart-search',
    title: 'استفاده از جست‌وجوی هوشمند',
    icon: 'sparkles',
    steps: [
      'در نوار جست‌وجوی بالای سایت، عبارت خود را به زبان طبیعی بنویسید.',
      'مثلاً: «پروژه پایتون با بودجه بین ۵ تا ۱۰ میلیون تومان».',
      'یا از دکمه میکروفون استفاده کنید و عبارت را بگویید.',
      'فیلترهای استخراج‌شده به‌صورت چیپ در بالای نتایج نمایش داده می‌شوند.',
      'هر چیپ را کلیک کنید تا آن فیلتر حذف شود.',
    ],
  },
  {
    id: 'filters',
    title: 'استفاده از فیلترها',
    icon: 'sliders-horizontal',
    steps: [
      'از آیکون فیلتر در هدر یا دکمه «فیلترها» در صفحه نتایج استفاده کنید.',
      'فیلترهای موجود: منبع، دسته‌بندی، مهارت، بودجه، تناسب، اولویت، تازگی و تعداد پیشنهاد.',
      'فیلترها به‌صورت خودکار در URL ذخیره می‌شوند.',
      'برای پاک کردن همه فیلترها، دکمه «پاک کردن همه» را بزنید.',
    ],
  },
  {
    id: 'saving',
    title: 'ذخیره و مدیریت پروژه‌ها',
    icon: 'bookmark',
    steps: [
      'روی آیکون ذخیره (نشانک) در هر کارت پروژه کلیک کنید.',
      'پروژه به لیست ذخیره‌های شما اضافه می‌شود.',
      'برای مشاهده پروژه‌های ذخیره‌شده، از آیکون ذخیره در هدر استفاده کنید.',
      'برای حذف از ذخیره‌ها، دوباره روی آیکون ذخیره کلیک کنید.',
    ],
  },
  {
    id: 'profile',
    title: 'مدیریت پروفایل',
    icon: 'user-round',
    steps: [
      'در صفحه پروفایل، نام نمایشی و تخصص خود را ویرایش کنید.',
      'مهارت‌های فنی را با کاما جدا کنید (مثلاً: React, Python, WordPress).',
      'کلیدواژه‌های مورد علاقه را اضافه کنید.',
      'تصویر پروفایل خود را آپلود کنید.',
      'تغییرات را ذخیره کنید تا امتیازدهی مجدد انجام شود.',
    ],
  },
  {
    id: 'theme',
    title: 'تغییر حالت روشن و تاریک',
    icon: 'moon',
    steps: [
      'در هدر سایت، آیکون خورشید/ماه را پیدا کنید.',
      'با کلیک روی آن، بین حالت روشن و تاریک جابجا شوید.',
      'انتخاب شما به‌صورت خودکار ذخیره می‌شود.',
    ],
  },
]

export default function HelpPage() {
  return (
    <div className="px-page">
      <div className="px-page__head">
        <h1>راهنمای استفاده از ProjectX</h1>
        <p>آموزش گام‌به‌گام استفاده از امکانات مختلف پلتفرم</p>
      </div>

      <div className="px-help">
        {HELP_SECTIONS.map((section) => (
          <div key={section.id} className="px-help__section px-panel">
            <div className="px-help__section-head">
              <span className="px-help__section-icon">
                <Icon name={section.icon} size={22} />
              </span>
              <h2>{section.title}</h2>
            </div>
            <ol className="px-help__steps">
              {section.steps.map((step, index) => (
                <li key={index}>
                  <span className="px-help__step-number">{index + 1}</span>
                  <span>{step}</span>
                </li>
              ))}
            </ol>
          </div>
        ))}

        {/* لینک‌های مرتبط */}
        <div className="px-help__links">
          <a href="#/faq" className="px-help__link">
            <Icon name="help-circle" size={20} />
            <div>
              <strong>پرسش‌های متداول</strong>
              <span>پاسخ سوالات رایج</span>
            </div>
            <Icon name="chevron-left" size={18} />
          </a>
          <a href="#/contact" className="px-help__link">
            <Icon name="mail" size={20} />
            <div>
              <strong>تماس با ما</strong>
              <span>ارتباط با تیم پشتیبانی</span>
            </div>
            <Icon name="chevron-left" size={18} />
          </a>
          <a href="#/report" className="px-help__link">
            <Icon name="flag" size={20} />
            <div>
              <strong>گزارش مشکل</strong>
              <span>گزارش باگ یا مشکل فنی</span>
            </div>
            <Icon name="chevron-left" size={18} />
          </a>
        </div>
      </div>
    </div>
  )
}
