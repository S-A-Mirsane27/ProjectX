import { useState } from 'react'
import { CATEGORIES, GENERIC_IMAGE, imageUrl } from '../lib/taxonomy'

// تصویر کارت: همیشه نسبت ثابت ۱۶:۹، بدون کشیدگی (object-fit: cover)، با بارگذاری تنبل و تصویر جایگزین در صورت خطا.
export default function CategoryImage({ slug, eager = false, className = '' }) {
  const [failed, setFailed] = useState(false)
  const label = (CATEGORIES[slug] || CATEGORIES.other).label
  return (
    <img
      className={`px-img ${className}`.trim()}
      src={failed ? GENERIC_IMAGE : imageUrl(slug)}
      alt={label}
      width="640" height="360"
      loading={eager ? 'eager' : 'lazy'}
      decoding="async"
      onError={() => setFailed(true)}
    />
  )
}
