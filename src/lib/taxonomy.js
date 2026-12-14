// دسته‌بندی‌ها، تصاویر و گروه‌های نمایشی. slug هر دسته با نام فایل تصویرش و با دسته‌بندی Backend (categories.py) یکی است.
import { baseUrl } from './format'

export const CATEGORIES = {
  wordpress: { label: 'وردپرس', icon: 'layout-template' },
  react: { label: 'ری‌اکت', icon: 'atom' },
  web_development: { label: 'برنامه‌نویسی وب', icon: 'code' },
  mobile_app: { label: 'اپلیکیشن موبایل', icon: 'smartphone' },
  ui_ux: { label: 'طراحی رابط کاربری', icon: 'pencil' },
  graphic_design: { label: 'طراحی گرافیک', icon: 'palette' },
  ecommerce: { label: 'فروشگاه اینترنتی', icon: 'shopping-cart' },
  digital_marketing: { label: 'بازاریابی دیجیتال', icon: 'megaphone' },
  seo: { label: 'سئو و بهینه‌سازی', icon: 'search-code' },
  content_writing: { label: 'تولید محتوا', icon: 'pen-line' },
  translation: { label: 'ترجمه و تایپ', icon: 'languages' },
  video_editing: { label: 'تدوین ویدئو', icon: 'video' },
  '3d_modeling': { label: 'مدلسازی و سه‌بعدی', icon: 'box' },
  architecture_interior: { label: 'معماری و طراحی داخلی', icon: 'building-2' },
  photography: { label: 'عکاسی و ویرایش عکس', icon: 'camera' },
  audio_podcast: { label: 'صدا و پادکست', icon: 'mic' },
  network_security: { label: 'شبکه و امنیت', icon: 'shield' },
  hosting_cloud: { label: 'زیرساخت و هاستینگ', icon: 'cloud' },
  data_analytics: { label: 'تحلیل داده و گزارش‌گیری', icon: 'chart-column' },
  artificial_intelligence: { label: 'هوش مصنوعی', icon: 'bot' },
  gaming: { label: 'بازی و سرگرمی', icon: 'gamepad-2' },
  education: { label: 'آموزش و تدریس', icon: 'graduation-cap' },
  legal_consulting: { label: 'حقوقی و مشاوره', icon: 'scale' },
  finance_accounting: { label: 'مالی و حسابداری', icon: 'coins' },
  industrial_manufacturing: { label: 'صنعت و تولید', icon: 'factory' },
  medical_wellness: { label: 'پزشکی و سلامت', icon: 'heart-pulse' },
  travel_tourism: { label: 'گردشگری و سفر', icon: 'plane' },
  real_estate: { label: 'املاک و ساختمان', icon: 'house' },
  restaurant_cooking: { label: 'رستوران و آشپزی', icon: 'chef-hat' },
  fitness_sports: { label: 'ورزش و تناسب اندام', icon: 'dumbbell' },
  startup_business: { label: 'کسب‌وکار و استارتاپ', icon: 'lightbulb' },
  customer_support: { label: 'پشتیبانی و خدمات', icon: 'headset' },
  messaging_projects: { label: 'پیام‌رسان و شبکه اجتماعی', icon: 'messages-square' },
  art_creativity: { label: 'هنر و خلاقیت', icon: 'palette' },
  office_documents: { label: 'کارهای اداری و دفتری', icon: 'file-text' },
  tech_equipment: { label: 'فناوری و تجهیزات', icon: 'laptop' },
  other: { label: 'سایر پروژه‌ها', icon: 'layers' },
}

// تصاویر سالم به‌صورت WebP هستند؛ ۱۲ تصویری که فایل اولیه‌شان ناقص بود، کاشی برداری (SVG) هستند.
const SVG_IMAGES = new Set([
  'art_creativity', 'customer_support', 'fitness_sports', 'industrial_manufacturing', 'medical_wellness', 'messaging_projects',
  'office_documents', 'real_estate', 'restaurant_cooking', 'startup_business', 'tech_equipment', 'travel_tourism', 'other',
])
export const GENERIC_IMAGE = baseUrl('images/categories/generic.svg')
export function imageUrl(slug) {
  if (!slug || slug === 'other' || !CATEGORIES[slug]) return GENERIC_IMAGE
  return baseUrl(`images/categories/${slug}.${SVG_IMAGES.has(slug) ? 'svg' : 'webp'}`)
}
export const categoryLabel = (slug) => (CATEGORIES[slug] || CATEGORIES.other).label

// ۱۳ دسته‌ی سریع صفحه‌ی خانه. هر گروه چند slug دارد (فیلتر Backend با کاما).
const used = new Set()
const g = (key, label, icon, image, slugs) => { slugs.forEach((s) => used.add(s)); return { key, label, icon, image, slugs } }
export const QUICK_GROUPS = [
  g('web', 'برنامه‌نویسی وب', 'code', 'web_development', ['web_development', 'react']),
  g('wordpress', 'وردپرس', 'layout-template', 'wordpress', ['wordpress']),
  g('uiux', 'طراحی UI/UX', 'pencil', 'ui_ux', ['ui_ux']),
  g('graphic', 'طراحی گرافیک', 'palette', 'graphic_design', ['graphic_design', 'art_creativity']),
  g('mobile', 'اپلیکیشن موبایل', 'smartphone', 'mobile_app', ['mobile_app']),
  g('shop', 'فروشگاه اینترنتی', 'shopping-cart', 'ecommerce', ['ecommerce']),
  g('content', 'تولید محتوا', 'pen-line', 'content_writing', ['content_writing', 'translation']),
  g('seo', 'سئو', 'search-code', 'seo', ['seo']),
  g('marketing', 'دیجیتال مارکتینگ', 'megaphone', 'digital_marketing', ['digital_marketing', 'messaging_projects']),
  g('ai', 'هوش مصنوعی', 'bot', 'artificial_intelligence', ['artificial_intelligence']),
  g('data', 'تحلیل داده', 'chart-column', 'data_analytics', ['data_analytics']),
  g('security', 'شبکه و امنیت', 'shield', 'network_security', ['network_security', 'hosting_cloud']),
]
export const OTHER_GROUP = {
  key: 'other', label: 'سایر پروژه‌ها', icon: 'layers', image: 'other',
  slugs: [...Object.keys(CATEGORIES).filter((s) => !used.has(s) && s !== 'other'), 'other'],
}
export const ALL_QUICK_GROUPS = [...QUICK_GROUPS, OTHER_GROUP]

// نوار دسته‌بندی زیر هدر
export const NAV_CATEGORIES = [
  { label: 'توسعه وب', icon: 'code', slugs: ['web_development', 'react', 'hosting_cloud'] },
  { label: 'برنامه‌نویسی موبایل', icon: 'smartphone', slugs: ['mobile_app'] },
  { label: 'طراحی گرافیک', icon: 'palette', slugs: ['graphic_design', 'art_creativity'] },
  { label: 'سئو و محتوا', icon: 'search-code', slugs: ['seo', 'content_writing', 'translation'] },
  { label: 'دیجیتال مارکتینگ', icon: 'megaphone', slugs: ['digital_marketing', 'messaging_projects'] },
  { label: 'طراحی سایت', icon: 'layout-template', slugs: ['wordpress', 'ui_ux', 'ecommerce'] },
  { label: 'پشتیبانی و مشاوره', icon: 'headset', slugs: ['customer_support', 'legal_consulting', 'startup_business', 'finance_accounting'] },
]

// بخش‌های افقی صفحه‌ی خانه (فقط وقتی داده‌ی کافی باشد نمایش داده می‌شوند)
export const HOME_ROWS = [
  { key: 'web', title: 'پروژه‌های برنامه‌نویسی', slugs: ['web_development', 'react', 'mobile_app', 'hosting_cloud'] },
  { key: 'design', title: 'طراحی و گرافیک', slugs: ['graphic_design', 'ui_ux', 'art_creativity'] },
  { key: 'wp', title: 'پروژه‌های وردپرس', slugs: ['wordpress'] },
  { key: 'content', title: 'پروژه‌های تولید محتوا', slugs: ['content_writing', 'seo', 'translation'] },
]
export const MIN_ROW_ITEMS = 4
