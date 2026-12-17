// تنظیمات مرکزی سایت — ایمیل تماس و اطلاعات فوتر از اینجا خوانده می‌شود.
// برای تغییر ایمیل تماس فقط همین فایل را ویرایش کنید.
export const SITE_CONFIG = {
  name: 'ProjectX',
  tagline: 'رادار فرصت‌های فریلنسری',
  // ایمیل رسمی تماس — placeholder تا مشخص شدن ایمیل واقعی
  contactEmail: 'support@projectx.example.com',
  // شناسه پشتیبانی — هنوز مشخص نشده؛ پس از مشخص شدن اینجا را پر کنید
  supportId: null,
  // لینک‌های سریع فوتر
  quickLinks: [
    { label: 'صفحه اصلی', href: '#/' },
    { label: 'دسته‌بندی فرصت‌ها', href: '#/categories' },
    { label: 'منابع', href: '#/sources' },
    { label: 'پروفایل', href: '#/profile' },
    { label: 'تنظیمات', href: '#/settings' },
  ],
  // لینک‌های حقوقی — فقط صفحاتی که واقعاً وجود دارند را اضافه کنید
  legalLinks: [], // مثال: [{ label: 'حریم خصوصی', href: '#/privacy' }]
}

// سال جاری به‌صورت پویا
export const CURRENT_YEAR = new Date().getFullYear()
