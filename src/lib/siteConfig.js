// تنظیمات مرکزی سایت — اطلاعات تماس، پشتیبانی و فوتر از اینجا خوانده می‌شود.
// برای تغییر اطلاعات تماس فقط همین فایل را ویرایش کنید.

export const SITE_CONFIG = {
  name: 'ProjectX',
  tagline: 'رادار فرصت‌های فریلنسری',
  description: 'ProjectX بستری برای جمع‌آوری، دسته‌بندی و جست‌وجوی هوشمند فرصت‌های فریلنسری و پروژه‌های آنلاین از منابع مختلف است.',

  // ===== اطلاعات تماس رسمی =====
  contact: {
    email: 'seyyed.ali.mirsane@gmail.com',
    telegram: {
      username: 'sam27201',
      url: 'https://t.me/sam27201',
    },
    bale: {
      username: 'sam2721',
      url: 'https://ble.ir/sam2721',
    },
  },

  // ===== لینک‌های سریع =====
  quickLinks: [
    { label: 'صفحه اصلی', href: '#/' },
    { label: 'دسته‌بندی فرصت‌ها', href: '#/categories' },
    { label: 'منابع پروژه‌ها', href: '#/sources' },
    { label: 'پروژه‌های ذخیره‌شده', href: '#/saved' },
    { label: 'پروفایل کاربر', href: '#/profile' },
  ],

  // ===== لینک‌های راهنما و پشتیبانی =====
  helpLinks: [
    { label: 'راهنمای استفاده از ProjectX', href: '#/help' },
    { label: 'پرسش‌های متداول', href: '#/faq' },
    { label: 'گزارش مشکل فنی', href: '#/report' },
    { label: 'گزارش پروژه نامعتبر', href: '#/report?type=invalid' },
    { label: 'تماس با پشتیبانی', href: '#/contact' },
  ],

  // ===== لینک‌های قوانین و حریم خصوصی =====
  legalLinks: [
    { label: 'شرایط استفاده', href: '#/terms' },
    { label: 'سیاست حفظ حریم خصوصی', href: '#/privacy' },
    { label: 'سیاست کوکی‌ها', href: '#/cookies' },
    { label: 'حقوق مالکیت محتوا', href: '#/content-rights' },
  ],

  // ===== اطلاعات نسخه =====
  version: '2.0.0',
}

// سال جاری به‌صورت پویا
export const CURRENT_YEAR = new Date().getFullYear()
