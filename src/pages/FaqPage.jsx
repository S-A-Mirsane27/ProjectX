import { useState } from 'react'
import Icon from '../components/Icon'

const FAQ_ITEMS = [
  {
    id: 'what-is-projectx',
    question: 'ProjectX چیست؟',
    answer: 'ProjectX بستری برای جمع‌آوری، دسته‌بندی و جست‌وجوی هوشمند فرصت‌های فریلنسری و پروژه‌های آنلاین از منابع مختلف است. این پلتفرم پروژه‌ها را از سایت‌هایی مانند پونیشا، کارلنسر و پارس‌کدرز جمع‌آوری کرده و با فیلترهای هوشمند و امتیازدهی، به شما کمک می‌کند پروژه‌های مناسب مهارت‌هایتان را سریع‌تر پیدا کنید.',
  },
  {
    id: 'data-sources',
    question: 'فرصت‌های شغلی از کجا جمع‌آوری می‌شوند؟',
    answer: 'فرصت‌ها از منابع بیرونی مانند پونیشا، کارلنسر و پارس‌کدرز جمع‌آوری می‌شوند. اطلاعات ممکن است در منبع اصلی تغییر کرده یا منقضی شده باشند. برای بررسی جزئیات نهایی و اطمینان از صحت اطلاعات، به منبع اصلی مراجعه کنید.',
  },
  {
    id: 'find-opportunity',
    question: 'چگونه فرصت مناسب خودم را پیدا کنم؟',
    answer: 'چند روش وجود دارد: ۱) از نوار جست‌وجوی بالای سایت استفاده کنید و عبارت مورد نظرتان را به زبان طبیعی بنویسید (مثلاً «پروژه پایتون با بودجه بین ۵ تا ۱۰ میلیون تومان»). ۲) از فیلترهای دستی مانند دسته‌بندی، مهارت، بودجه و تازگی استفاده کنید. ۳) در صفحه خانه، ردیف‌های پیشنهادی ویژه را بررسی کنید.',
  },
  {
    id: 'smart-search',
    question: 'جست‌وجوی هوشمند چگونه کار می‌کند؟',
    answer: 'جست‌وجوی هوشمند با استفاده از پارسر فارسی، عبارت شما را تحلیل کرده و فیلترهای مناسب را استخراج می‌کند. مثلاً اگر بنویسید «پروژه وردپرس امروز با حداکثر ۵ پیشنهاد»، فیلترهای دسته‌بندی وردپرس، تازگی ۱ روز و حداکثر ۵ پیشنهاد به‌صورت خودکار اعمال می‌شوند. همچنین می‌توانید با میکروفون، درخواستتان را صوتی وارد کنید.',
  },
  {
    id: 'save-projects',
    question: 'چگونه پروژه‌ها را ذخیره کنم؟',
    answer: 'روی آیکون ذخیره (نشانک) در هر کارت پروژه یا در صفحه جزئیات پروژه کلیک کنید. پروژه به لیست ذخیره‌های شما اضافه می‌شود و می‌توانید آن را از طریق آیکون ذخیره در هدر یا منوی حساب کاربری مشاهده کنید.',
  },
  {
    id: 'fit-score',
    question: 'امتیاز تناسب پروژه چه معنایی دارد؟',
    answer: 'امتیاز تناسب (Fit Score) نشان می‌دهد تا چه اندازه یک پروژه با مهارت‌ها و کلیدواژه‌های پروفایل شما مطابقت دارد. امتیاز بالاتر یعنی پروژه بیشتر با مهارت‌های شما سازگار است. امتیاز اولویت (Priority) همچنین تازگی و رقابت پروژه را در نظر می‌گیرد.',
  },
  {
    id: 'projectx-role',
    question: 'آیا ProjectX خودش کارفرما یا منتشرکننده پروژه است؟',
    answer: 'خیر. ProjectX صرفاً یک واسط جمع‌آوری و نمایش اطلاعات است. ما کارفرما، منتشرکننده اصلی یا تضمین‌کننده پروژه‌ها نیستیم. هیچ تضمین پرداخت، ضمانت معامله یا خدمات امانی ارائه نمی‌دهیم. برای اطمینان از صحت پروژه، همیشه به منبع اصلی مراجعه کنید.',
  },
  {
    id: 'report-invalid',
    question: 'چگونه یک پروژه نامعتبر را گزارش کنم؟',
    answer: 'از طریق صفحه «گزارش پروژه نامعتبر» در بخش راهنما و پشتیبانی فوتر، فرم مربوطه را پر کنید. نوع مشکل، عنوان، توضیحات و لینک پروژه را وارد کنید. گزارش شما بررسی خواهد شد.',
  },
  {
    id: 'contact-support',
    question: 'چگونه با پشتیبانی ارتباط بگیرم؟',
    answer: 'راه‌های ارتباطی: ایمیل: seyyed.ali.mirsane@gmail.com | تلگرام: @sam27201 | بله: @sam2721. همچنین می‌توانید از فرم «گزارش مشکل فنی» در صفحه تماس با ما استفاده کنید.',
  },
  {
    id: 'personal-info',
    question: 'آیا اطلاعات شخصی کاربران منتشر می‌شود؟',
    answer: 'خیر. اطلاعات شخصی کاربران شامل ایمیل، مهارت‌ها و کلیدواژه‌ها محرمانه بوده و در بخش‌های عمومی سایت نمایش داده نمی‌شوند. فقط نام نمایشی و نام کاربری در بخش‌های عمومی قابل مشاهده است. برای اطلاعات بیشتر، سیاست حفظ حریم خصوصی را مطالعه کنید.',
  },
]

function AccordionItem({ item, isOpen, onToggle }) {
  return (
    <div className={`px-accordion__item ${isOpen ? 'is-open' : ''}`}>
      <button
        type="button"
        className="px-accordion__trigger"
        onClick={onToggle}
        aria-expanded={isOpen}
        aria-controls={`faq-${item.id}`}
      >
        <span className="px-accordion__question">{item.question}</span>
        <Icon name="chevron-down" size={20} className="px-accordion__icon" />
      </button>
      <div
        id={`faq-${item.id}`}
        className="px-accordion__content"
        role="region"
        hidden={!isOpen}
      >
        <p>{item.answer}</p>
      </div>
    </div>
  )
}

export default function FaqPage() {
  const [openId, setOpenId] = useState(null)

  const toggle = (id) => {
    setOpenId(openId === id ? null : id)
  }

  return (
    <div className="px-page">
      <div className="px-page__head">
        <h1>پرسش‌های متداول</h1>
        <p>پاسخ سوالات رایج درباره ProjectX و نحوه استفاده از آن</p>
      </div>

      <div className="px-faq">
        <div className="px-accordion">
          {FAQ_ITEMS.map((item) => (
            <AccordionItem
              key={item.id}
              item={item}
              isOpen={openId === item.id}
              onToggle={() => toggle(item.id)}
            />
          ))}
        </div>

        <div className="px-faq__contact">
          <h2>سوال دیگری دارید؟</h2>
          <p>اگر پاسخ سوال خود را پیدا نکردید، با ما در تماس باشید.</p>
          <div className="px-faq__contact-links">
            <a href="#/contact" className="px-btn px-btn--primary">
              <Icon name="mail" size={18} />
              تماس با ما
            </a>
            <a href="#/report" className="px-btn px-btn--outline">
              <Icon name="flag" size={18} />
              گزارش مشکل
            </a>
          </div>
        </div>
      </div>
    </div>
  )
}
