import { useEffect, useRef, useState } from 'react'
import Icon from './Icon'
import { faNum } from '../lib/format'
import { getRecognitionCtor, useSpeechInput } from '../lib/useSpeech'
import { runNaturalSearch } from '../lib/naturalSearch'

// پس از پایان گفتار، متن چند لحظه برای ویرایش یا لغو باقی می‌ماند و بعد خودکار اجرا می‌شود.
const VOICE_AUTO_RUN_MS = 2200

// نمونه‌های کوتاه برای اینکه کاربر بداند چه جمله‌ای قابل تحلیل است.
const EXAMPLES = [
  'ری‌اکت با بودجه بین ۵ تا ۱۰ میلیون تومان',
  'پروژه وردپرس امروز',
  'پایتون یا جنگو، بدون فلاتر',
  'طراحی گرافیک با حداکثر ۵ پیشنهاد',
]

export default function NaturalSearchPanel({ total = 0, loading = false, params = {} }) {
  const [text, setText] = useState('')
  const [parsing, setParsing] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [applied, setApplied] = useState(false)
  const [pendingAuto, setPendingAuto] = useState(false)
  const inputRef = useRef(null)
  const requestId = useRef(0)
  const autoTimer = useRef(null)
  const runRef = useRef(null)
  const baseText = useRef('')

  const cancelAuto = () => {
    if (autoTimer.current) { clearTimeout(autoTimer.current); autoTimer.current = null }
    setPendingAuto(false)
  }

  // متن گفتار تشخیص‌داده‌شده در همان ورودی تایپی قرار می‌گیرد و از همان parser/جست‌وجوی تایپی عبور می‌کند.
  const speech = useSpeechInput({
    onInterim: (value) => setText(value),
    onFinal: (value) => {
      setText(value)
      setError('')
      setNotice('')
      setPendingAuto(true)
      autoTimer.current = setTimeout(() => {
        autoTimer.current = null
        setPendingAuto(false)
        runRef.current?.(value)
      }, VOICE_AUTO_RUN_MS)
    },
  })

  useEffect(() => () => { if (autoTimer.current) clearTimeout(autoTimer.current) }, [])

  // لینک «جست‌وجوی هوشمند» در منو با nl=1 می‌آید تا کاربر مستقیم به ورودی برسد.
  useEffect(() => {
    if (params.nl !== '1') return
    // ورود از منو یعنی شروع یک جست‌وجوی تازه؛ عبارت قبلی در ورودی نمی‌ماند.
    setText('')
    setError('')
    setNotice('')
    setApplied(false)
    inputRef.current?.focus()
    inputRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }, [params.nl])

  const runSearch = async (queryArg) => {
    cancelAuto()
    const query = String(queryArg ?? text).trim()
    if (!query) {
      setError('عبارت جست‌وجو را بنویس تا تحلیل و اجرا شود.')
      inputRef.current?.focus()
      return
    }
    const id = ++requestId.current
    setParsing(true)
    setError('')
    setNotice('')
    setApplied(false)
    try {
      const result = await runNaturalSearch(query, params)
      if (id !== requestId.current) return
      if (!result.ok) {
        // بدون فیلتر قابل جست‌وجو، به‌جای نمایش تصادفی همه‌ی فرصت‌ها
        // فقط پیام روشن‌کننده نشان می‌دهیم.
        setNotice(result.notice || 'فیلتر قابل جست‌وجویی پیدا نشد؛ عبارت را روشن‌تر بنویس.')
        return
      }
      setApplied(true)
      if (result.data.needs_clarification && result.data.clarification_question) {
        setNotice(result.data.clarification_question)
      }
    } catch (err) {
      if (id === requestId.current) setError(err.message || 'جست‌وجو انجام نشد.')
    } finally {
      if (id === requestId.current) setParsing(false)
    }
  }

  useEffect(() => { runRef.current = runSearch })

  const submit = (event) => {
    event.preventDefault()
    if (speech.listening) speech.cancel()
    runSearch()
  }

  const onMic = () => {
    if (speech.listening) { speech.stop(); return }
    cancelAuto()
    setError('')
    baseText.current = text
    speech.start()
  }

  // لغو ضبط: نتیجه‌ی نیمه‌کاره دور ریخته می‌شود و متن قبلی ورودی برمی‌گردد.
  const cancelVoice = () => {
    speech.cancel()
    setText(baseText.current)
  }

  const onTextChange = (event) => {
    // هر ویرایش دستی، اجرای خودکارِ پس از گفتار را لغو می‌کند.
    cancelAuto()
    if (speech.listening) speech.cancel()
    if (speech.error) speech.clearError()
    setText(event.target.value)
  }

  const clearText = () => {
    cancelAuto()
    speech.cancel()
    speech.clearError()
    requestId.current += 1
    setText('')
    setError('')
    setNotice('')
    setApplied(false)
    setParsing(false)
    inputRef.current?.focus()
  }

  return (
    <section className="px-nl" aria-label="جست‌وجوی هوشمند">
      <div className="px-nl__head">
        <span className="px-nl__badge"><Icon name="sparkles" size={18} /></span>
        <div>
          <h2>جست‌وجوی هوشمند</h2>
          <p>درخواستت را فارسی بنویس؛ فیلترها بلافاصله اعمال می‌شوند و در بالای نتایج به شکل چیپ قابل حذف‌اند. بدون هوش مصنوعی بیرونی.</p>
        </div>
      </div>

      <form className="px-nl__form" role="search" onSubmit={submit}>
        <Icon name="search-code" size={20} className="px-nl__icon" />
        <input
          ref={inputRef}
          type="text"
          value={text}
          onChange={onTextChange}
          placeholder="مثلاً: پروژه پایتون با بودجه بین ۵ تا ۱۰ میلیون تومان، امروز، حداکثر ۵ پیشنهاد"
          aria-label="درخواست جست‌وجو به زبان طبیعی"
          dir="rtl"
          maxLength={500}
          enterKeyHint="search"
        />
        {speech.listening && (
          <button type="button" className="px-nl__clear" onClick={cancelVoice} aria-label="لغو ضبط صدا" title="لغو ضبط">
            <Icon name="x" size={18} />
          </button>
        )}
        <button
          type="button"
          className={`px-nl__mic${speech.listening ? ' is-live' : ''}${getRecognitionCtor() ? '' : ' is-unsupported'}`}
          onClick={onMic}
          aria-pressed={speech.listening}
          aria-label={speech.listening ? 'پایان ضبط و استفاده از متن' : 'جست‌وجو با صدا'}
          title={getRecognitionCtor() ? (speech.listening ? 'پایان ضبط' : 'جست‌وجو با صدا (فارسی)') : 'این مرورگر از تشخیص گفتار پشتیبانی نمی‌کند'}
        >
          <Icon name={speech.listening ? 'square' : 'mic'} size={19} />
        </button>
        <button type="submit" className="px-nl__submit" disabled={parsing}>
          {parsing ? <><Icon name="refresh-cw" size={17} className="px-nl__spin" />در حال جست‌وجو…</> : <><Icon name="sparkles" size={17} />جست‌وجو</>}
        </button>
        {(text || applied || notice) && !speech.listening && (
          <button type="button" className="px-nl__clear" onClick={clearText} aria-label="پاک کردن عبارت">
            <Icon name="x" size={18} />
          </button>
        )}
      </form>

      {!applied && !parsing && !text && (
        <div className="px-nl__examples">
          <span>نمونه:</span>
          {EXAMPLES.map((example) => (
            <button key={example} type="button" className="px-chip px-chip--btn" onClick={() => { setText(example); runSearch(example) }}>{example}</button>
          ))}
        </div>
      )}

      {speech.listening && (
        <div className="px-nl__alert px-nl__alert--voice" role="status" aria-live="polite">
          <Icon name="mic" size={18} />
          <div>
            <strong>در حال گوش دادن… جمله‌ات را بگو</strong>
            <p dir="rtl">{speech.interim || 'منتظر صدای تو هستم.'}</p>
            <p className="px-nl__voice-note">تشخیص گفتار توسط خود مرورگر انجام می‌شود؛ ProjectX هیچ صدایی ضبط، ذخیره یا ارسال نمی‌کند.</p>
          </div>
        </div>
      )}

      {pendingAuto && (
        <div className="px-nl__alert px-nl__alert--voice" role="status" aria-live="polite">
          <Icon name="check" size={18} />
          <span>متن گفتار در کادر قرار گرفت و چند لحظه‌ی دیگر جست‌وجو می‌شود؛ برای ویرایش همین حالا در کادر تایپ کن.</span>
          <button type="button" className="px-linkbtn" onClick={cancelAuto}>لغو اجرا</button>
        </div>
      )}

      {(error || speech.error) && (
        <div className="px-nl__alert px-nl__alert--error" role="alert">
          <Icon name="triangle-alert" size={18} /><span>{error || speech.error}</span>
        </div>
      )}

      {notice && (
        <div className="px-nl__alert px-nl__alert--warn" role="status">
          <Icon name="info" size={18} />
          <div>
            <strong>یک نکته برای دقیق‌تر شدن نتیجه:</strong>
            <p>{notice}</p>
          </div>
        </div>
      )}

      {applied && (
        <div className="px-nl__applied" role="status">
          {loading
            ? <><Icon name="refresh-cw" size={16} className="px-nl__spin" />در حال دریافت نتایج…</>
            : <><Icon name="check" size={16} />{faNum(total)} فرصت با این جست‌وجو پیدا شد.</>}
        </div>
      )}

      <p className="px-nl__fallback">
        هر چیپ را که حذف کنی فقط همان فیلتر برداشته می‌شود و نتایج فوراً دوباره دریافت می‌شوند. برای تنظیم دقیق‌تر، از
        <Icon name="sliders-horizontal" size={14} /> فیلترهای دستی کنار صفحه (یا دکمه‌ی «فیلترها» در موبایل) هم می‌توانی استفاده کنی.
      </p>
    </section>
  )
}
