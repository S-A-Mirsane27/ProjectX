import { useCallback, useEffect, useRef, useState } from 'react'

// تشخیص گفتار فارسی با Web Speech API خودِ مرورگر. ProjectX هیچ صدایی ضبط،
// ذخیره یا به سرور خودش/سرویس دیگری ارسال نمی‌کند؛ فقط متن نهایی را می‌گیرد.
export const SPEECH_LANG = 'fa-IR'

export function getRecognitionCtor() {
  if (typeof window === 'undefined') return null
  return window.SpeechRecognition || window.webkitSpeechRecognition || null
}

export const SPEECH_MESSAGES = {
  unsupported: 'این مرورگر از تشخیص گفتار پشتیبانی نمی‌کند. از Chrome یا Edge استفاده کن یا عبارت را تایپ کن.',
  denied: 'دسترسی به میکروفون داده نشد. در تنظیمات مرورگر اجازه‌ی میکروفون را فعال کن یا عبارت را تایپ کن.',
  'no-speech': 'صدایی شنیده نشد. دوباره روی میکروفون بزن و واضح‌تر صحبت کن.',
  'audio-capture': 'میکروفونی پیدا نشد. اتصال میکروفون را بررسی کن یا عبارت را تایپ کن.',
  network: 'سرویس تشخیص گفتار مرورگر در دسترس نیست (این قابلیت به سرویس خود مرورگر و اینترنت نیاز دارد). عبارت را تایپ کن.',
  'language-not-supported': 'تشخیص گفتار فارسی روی این مرورگر پشتیبانی نمی‌شود. عبارت را تایپ کن.',
  generic: 'تشخیص گفتار انجام نشد. دوباره تلاش کن یا عبارت را تایپ کن.',
}

export function speechErrorMessage(code) {
  if (code === 'not-allowed' || code === 'service-not-allowed') return SPEECH_MESSAGES.denied
  return SPEECH_MESSAGES[code] || SPEECH_MESSAGES.generic
}

// onFinal(text) فقط وقتی صدا می‌شود که کاربر گفتاری گفته باشد؛ ضبط هیچ‌وقت خودکار شروع نمی‌شود.
export function useSpeechInput({ onFinal, onInterim } = {}) {
  const [listening, setListening] = useState(false)
  const [interim, setInterim] = useState('')
  const [error, setError] = useState('')
  const recRef = useRef(null)
  const transcriptRef = useRef('')
  const cancelledRef = useRef(false)
  const errorRef = useRef('')
  const localRef = useRef(false)
  const handlers = useRef({ onFinal, onInterim })
  useEffect(() => { handlers.current = { onFinal, onInterim } })

  // اگر مرورگر بسته‌ی زبانی روی دستگاه دارد، تشخیص محلی را ترجیح می‌دهیم.
  useEffect(() => {
    const Ctor = getRecognitionCtor()
    if (!Ctor || typeof Ctor.available !== 'function') return
    let alive = true
    Promise.resolve()
      .then(() => Ctor.available({ langs: [SPEECH_LANG], processLocally: true }))
      .then((status) => { if (alive) localRef.current = status === 'available' || status === true })
      .catch(() => {})
    return () => { alive = false }
  }, [])

  useEffect(() => () => {
    cancelledRef.current = true
    try { recRef.current?.abort() } catch { /* ignore */ }
  }, [])

  const start = useCallback(() => {
    const Ctor = getRecognitionCtor()
    if (!Ctor) { setError(SPEECH_MESSAGES.unsupported); return false }
    if (recRef.current && listening) return true
    setError('')
    setInterim('')
    transcriptRef.current = ''
    errorRef.current = ''
    cancelledRef.current = false
    let rec
    try {
      rec = new Ctor()
      rec.lang = SPEECH_LANG
      rec.continuous = false
      rec.interimResults = true
      rec.maxAlternatives = 1
      if (localRef.current) rec.processLocally = true
    } catch {
      setError(SPEECH_MESSAGES.generic)
      return false
    }
    rec.onstart = () => setListening(true)
    rec.onresult = (event) => {
      const text = Array.from(event.results).map((r) => r[0]?.transcript || '').join(' ').replace(/\s+/g, ' ').trim()
      transcriptRef.current = text
      setInterim(text)
      handlers.current.onInterim?.(text)
    }
    rec.onerror = (event) => {
      // abort توسط خود کاربر خطا نیست.
      if (event.error === 'aborted') return
      errorRef.current = event.error || 'generic'
      setError(speechErrorMessage(event.error))
    }
    rec.onend = () => {
      setListening(false)
      recRef.current = null
      const text = transcriptRef.current.trim()
      setInterim('')
      if (!cancelledRef.current && !errorRef.current && text) handlers.current.onFinal?.(text)
      else if (!cancelledRef.current && !errorRef.current && !text) setError(SPEECH_MESSAGES['no-speech'])
    }
    recRef.current = rec
    try {
      rec.start()
      return true
    } catch {
      recRef.current = null
      setError(SPEECH_MESSAGES.generic)
      return false
    }
  }, [listening])

  // پایان ضبط و استفاده از متن تشخیص‌داده‌شده
  const stop = useCallback(() => { try { recRef.current?.stop() } catch { /* ignore */ } }, [])

  // لغو ضبط و دور ریختن نتیجه
  const cancel = useCallback(() => {
    cancelledRef.current = true
    try { recRef.current?.abort() } catch { /* ignore */ }
    setListening(false)
    setInterim('')
  }, [])

  const clearError = useCallback(() => setError(''), [])

  return { listening, interim, error, start, stop, cancel, clearError, supported: () => !!getRecognitionCtor() }
}
