# معماری کانکتورها، خط لوله‌ی داده و منابع پروژه

این سند قرارداد مشترک کانکتورها، مراحل خط لوله، Fetch Reliability فاز ۱، غنی‌سازی Detail و Backfill، تاکسونومی شش‌وضعیتی کامل‌بودن، تغییرات پایگاه داده (Migration v4 و v5)، سیاست‌های Robots/Dedup، Lease/Scheduler/Monitoring فاز ۵ و روش اجرای مستقل کانکتورها را توضیح می‌دهد. همه‌ی تغییرات فقط در لایه‌ی Backend/داده است و هیچ تغییری در UI، جست‌وجو، فیلترها، Scoring یا سیستم احراز هویت ایجاد نشده است.

## ۱. وضعیت منابع کشف‌شده

منابع در تاریخ ۱۴۰۵/۱۰/۰۵ (2026-12-26) با درخواست‌های عمومی و بدون ورود/دورزدن CAPTCHA بررسی شدند. جدول زیر همان چیزی است که در رجیستری `pipeline.SPECS` و جدول `connector_sources` ثبت شده است.

| کلید | منبع | وضعیت | پیاده‌سازی | دلیل / توضیح |
|---|---|---|---|---|
| `ponisha` | پونیشا | `implemented` | بله (کانکتور قدیمی + خط لوله‌ی مشترک) | `robots.txt` صفحات عمومی را مجاز می‌داند؛ `?page=N` مجاز است. JSON داخلی `__NEXT_DATA__` + fallback به HTML. |
| `karlancer` | کارلنسر | `implemented` | بله (قدیمی + خط لوله) | `/search` و `?page=N` مجاز؛ `?q=*` ممنوع و استفاده نمی‌شود. تعداد پیشنهادها عمومی نیست (`None`). |
| `parscoders` | پارس کدرز | `implemented` | بله (قدیمی + خط لوله) | `robots.txt` شامل `Disallow: *?*` است؛ فقط صفحه‌ی Canonical `/project` درخواست می‌شود و سقف صفحه = ۱. |
| `rgb` | آر جی بی فریلنس | `implemented` | بله | صفحه‌بندی فقط به شکل مسیر `/projects/page/N/` مجاز است (کوئری ممنوع)؛ صفحه‌ی جزئیات توضیحات کامل را می‌آورد. |
| `lancerify` | لنسریفای | `implemented` | بله | `/search-projects` و `/project/*` مجاز؛ `?pageNumber=N` مجاز. جزئیات: توضیحات، مهلت شمسی، سطح تجربه، نوع قرارداد. |
| `termit` | ترمیت | `implemented` | بله | صفحات عمومی `/projects` مجاز؛ JSON-LD از نوع `JobPosting`. `unitText=HOUR` با بودجه‌ی قابل‌مشاهده در تناقض است و فقط به‌عنوان Feature «اعتبارسنجی‌نشده» حفظ می‌شود. |
| `karkon` | کار کن | `implemented` | بله | `robots.txt` شامل `Disallow: /*?*` است؛ فقط `/projects` و `/projects/{slug}` بدون کوئری. تاریخ مطلق انتشار عمومی نیست؛ فقط `age_days` نسبی ثبت می‌شود. |
| `dorlancer` | دورلنسر | `implemented` | بله | API عمومی `api.dorlancer.ir/api/projects/latest` و `/api/projects/{id}` مجاز است. فیلدهای بودجه در API عمومی `null` هستند؛ قیمت «نامشخص» می‌ماند. صفحه‌بندی API توسط سرور نادیده گرفته می‌شود، پس فقط یک درخواست فهرست زده می‌شود. |
| `parsfl` | ParsFL | `duplicate` | خیر | به Lancerify ریدایرکت می‌شود (همان بازار)؛ با کانکتور `lancerify` پوشش داده می‌شود. |
| `freelanceprj` | Freelanceprj | `inactive` | خیر | سایت پیام تعلیق حساب/سرویس نشان می‌دهد و پروژه‌ی عمومی فعالی ندارد. |
| `teamlancer` | Teamlancer | `blocked` | خیر | پاسخ عمومی HTTP 503 (سرویس در دسترس نیست) از این محیط. |
| `progetto` | Progetto | `blocked` | خیر | فقط Landing/ورود؛ `/projects` پاسخ 404 و جریان‌های محافظت‌شده Cloudflare Turnstile دارند. دور زده نشد. |
| `seemerce` | Seemerce | `conditional` | خیر | صفحات عمومی `/projects` فقط کارت فریلنسر نشان می‌دهند؛ هیچ کارت پروژه‌ی کارفرما مشاهده نشد. |
| `anjammidam` | Anjammidam | `excluded` | خیر | بازارگاه خدمات/گیگ (anjam midam) است و فهرست پروژه‌ی کارفرما ندارد. |
| `telegram_channels` | کانال‌های تلگرام | `blocked` | خیر | پیش‌نمایش عمومی `t.me/s/` از این محیط Timeout داد و نمونه‌ی قابل اتکا به دست نیامد. |

منابع پیاده‌سازی‌شده به‌صورت پیش‌فرض فعال‌اند و از طریق جدول `connector_sources` یا CLI/API قابل فعال/غیرفعال‌سازی هستند. غیرفعال‌کردن هیچ داده‌ای را حذف نمی‌کند.

## ۲. معماری و مراحل خط لوله

قرارداد مشترک در `backend/connectors/contracts.py` تعریف شده و خط لوله در `backend/connectors/pipeline.py` این مراحل را اجرا می‌کند:

1. **Fetch (منبع):** هر کانکتور `fetch_projects(limit, max_days, max_pages, client, delay, detail_limit, ...)` را ارائه می‌دهد و آیتم‌های «خام در واحد منبع» (تومان، تاریخ شمسی، برچسب‌های اصلی سایت و ...) را برمی‌گرداند. همه‌ی درخواست‌ها از `FetchSession` مشترک در `_common.py` عبور می‌کنند (بخش ۵).
2. **Backfill پیش از Fetch تازه:** در `run_source` پیش از Fetch فهرست جدید، آیتم‌هایی که آخرین نسخه‌ی خام آن‌ها برای همان Opportunity وضعیت Detail در انتظار دارد با `pipeline.backfill_pending_details` واکشی می‌شوند. سهم مصرف‌شده از سقف `detail_limit` همان اجرا کم می‌شود و باقی‌مانده به Fetch تازه‌ی کانکتور داده می‌شود؛ بنابراین سقف Detail در هر اجرا مشترک و رعایت‌شده است.
3. **Raw storage:** هر آیتم خام پیش از هر پردازشی در `raw_opportunities` ذخیره و Commit می‌شود (`raw_key` یکتا بر اساس منبع/شناسه/URL و `raw_hash`). داده‌ی خام immutable است: در برخورد `raw_key` فقط `last_seen_at` و `error` به‌روزرسانی می‌شوند و `raw_json`/`raw_hash` هرگز بازنویسی نمی‌شوند. در صورت خطای پردازش یا رد اعتبارسنجی، داده‌ی خام باقی می‌ماند تا پس از اصلاح Parser دوباره پردازش شود (`pipeline.reprocess_raw`).
4. **Source parser:** Parser هر منبع در `connector_*.py` (توابع خالص `parse_listing`/`parse_detail` یا معادل JSON) داده را به شکل خام استاندارد تبدیل می‌کند.
5. **Detail enrichment:** کانکتورهای دارای صفحه‌ی جزئیات (`rgb`، `lancerify`، `termit`، `karkon`، `dorlancer`) با `enrich.enrich_items` و تنظیمات `DETAIL_PARSER`، `DETAIL_LIMIT`، `DETAIL_REQUIRED_FIELDS`، `parse_detail` و `detail_url` غنی‌سازی می‌شوند. پاسخ خام صفحه‌ی جزئیات و متادیتای قطعی `_detail` همراه آیتم خام ذخیره می‌شوند.
6. **Shared normalizer:** `normalizer.normalize_record` فیلدهای استاندارد را می‌سازد: `id, source, external_id, title, description, url, category, skills, price, status, posted_at, source_updated_at, collected_at` و فیلدهای اختیاری (`proposals_count, deadline, duration, experience_level, work_mode, employment_type, location, team_size, employer_rating, employer_history, portfolio_required, long_term`).
7. **Skill enrichment:** `skill_taxonomy.enrich` واژگان مرکزی سه‌سطحی را اعمال می‌کند (زبان‌ها، فریم‌ورک‌ها/ابزارها، حوزه‌های کاری). خروجی `skills_meta` هر مهارت دارای `canonical_skill_id, canonical_name, source_skill_name, parent_technology, detection_method, confidence` است. تشخیص مستقیم از برچسب رسمی، عنوان و توضیحات انجام می‌شود؛ استنتاج فقط از طریق `parent_technology` قطعی است (مثلاً Laravel → PHP) و مهارت‌های ناشناخته بدون خطا با `is_known=False` حفظ می‌شوند. لیست استاندارد `skills` فقط مهارت‌های مستقیم شناخته‌شده + برچسب‌های ناشناخته را دارد؛ استنتاج‌ها فقط در `skills_meta` هستند.
8. **Feature extraction/validation:** ویژگی‌های خاص سایت در `features` (JSON) با ساختار `name, type, source, value, extraction_method, validity` نگه داشته می‌شوند. ویژگی‌های خام ناشناخته حفظ می‌شوند؛ فقط `validity == "valid"` برای نمایش خودکار مجاز است (`features.displayable_features`). مقادیری مثل `jsonld_salary_unit_text` با تناقض، `validity="unvalidated"` دارند.
9. **Validation:** `validation.validate_record` قوانین لازم را بررسی می‌کند: عنوان/URL معتبر، سازگاری قیمت (مثلاً `price_type=unknown` نباید بازه‌ی عددی داشته باشد، `budget_min <= budget_max`، واحد پول IRR)، قالب تاریخ‌ها، قرارداد `skills_meta` و `features` و سازگاری provenance/completeness. اعتبارسنجی هم statusهای Canonical شش‌وضعیتی و هم aliasهای قدیمی Phase 1 را می‌پذیرد.
10. **Deduplication:** اثر انگشت محتوایی (`dedup_fingerprint`) و کلیدهای هویت درون‌اجرایی. آیتم تکراری در همان اجرا فقط یک بار پردازش می‌شود. آیتم تکراری همان منبع، ردیف قبلی را به‌روزرسانی می‌کند (`id` و `first_seen_at` حفظ می‌شود). تشابه میان دو منبع باعث حذف نمی‌شود؛ ردیف مستقل درج و در `opportunity_duplicate_links` پیوند ثبت می‌شود.
11. **Persistence:** `persistence.persist_opportunity` ستون‌های Canonical (قیمت IRR، دسته، مهارت‌ها، Featureها، provenance، completeness، validation و ...) را می‌نویسد و هم‌زمان ستون‌های قدیمی (`budget_min/max/type` به تومان، `skills`، `skills_meta_json` و ...) را برای سازگاری UI/API فعلی پر می‌کند. تبدیل به تومان فقط در مرز نمایش/ستون‌های قدیمی انجام می‌شود (`normalizer.render_price_legacy`)؛ داده‌ی Canonical همیشه IRR است.

### ساختار قیمت

`price_type` یکی از `fixed | range | negotiable | auction | hourly | free | unknown` است. `budget_min`/`budget_max` در خروجی Canonical همیشه ریال (`IRR`) هستند (`price_min_irr`/`price_max_irr` در DB) و `price_raw` متن اصلی منبع را نگه می‌دارد. قیمت نامشخص هرگز حدس زده نمی‌شود و «تعداد پیشنهاد» با بودجه اشتباه گرفته نمی‌شود. در DB قدیمی، ستون‌های `budget_min/budget_max` ترجیحاً برای سازگاری با UI به تومان نوشته می‌شوند و ستون‌های `price_*` منبع حقیقت Canonical هستند.

### غنی‌سازی Detail، Provenance خام و Backfill

- **فایل‌های خام جدا از داده‌ی نرمال‌شده:** هر نسخه‌ی Detail به‌صورت یک ردیف جدید در `raw_opportunities` ذخیره می‌شود؛ `raw_json` نسخه‌های قبلی هرگز بازنویسی نمی‌شود. پاسخ کامل صفحه‌ی جزئیات در `raw_data.detail_response_text` و URL/نسخه‌ی Parser در `raw_data.detail_url`/`raw_data.detail_parser` حفظ می‌شوند تا حتی در صورت شکست Parser، امکان پردازش مجدد وجود داشته باشد.
- **متادیتای قطعی `_detail`:** شامل `status`، `url`، `required_fields`، `parser` (فقط اگر Parser واقعاً اجرا شده باشد) و در صورت خطا `error` است. هیچ timestamp متغیری داخل `_detail` قرار نمی‌گیرد تا هش داده‌ی خام قطعی بماند.
- **`parser_version` و `detail_parser_version`:** `parser_version` نسخه‌ی Parser فهرست/کارت منبع است. `detail_parser_version` فقط نسخه‌ی Parser Detail است که واقعاً برای همان آیتم اجرا شده است؛ برای Detail دریافت‌نشده، به تعویق‌افتاده یا شکست Fetch پیش از اجرای Parser مقدار `NULL` ثبت می‌شود. اگر ثبت نسخه‌ی مورد انتظار لازم باشد باید در فیلد جداگانه‌ای نگه داشته شود، نه در این ستون.
- **زمان‌ها:** `fetched_at` زمان ذخیره‌ی آیتم خام و `detail_fetched_at` زمان تلاش واقعی برای Detail است؛ برای ردیف‌های legacy که زمان دقیق ندارند از `collected_at` موجود استفاده می‌شود و زمان ساختگی ساخته نمی‌شود. `detail_fetched_at` برای Detailهای دریافت‌نشده/محدودشده `NULL` است.
- **وضعیت‌های Detail:** `available`، `detail_not_fetched`، `detail_not_fetched_due_to_limit`، `extraction_failed`، `unparseable`. آیتم‌های فراتر از `detail_limit` با `detail_not_fetched_due_to_limit` و آیتم‌های داخل محدوده که Fetch/Parse آن‌ها شکست خورده با `extraction_failed` یا `unparseable` ثبت می‌شوند. `unparseable` به‌صورت خودکار دوباره Fetch نمی‌شود؛ پاسخ خام آن برای اصلاح Parser نگه داشته می‌شود.
- **Backfill اجرای بعدی:** فقط آخرین ردیف خام هر Opportunity که وضعیت آن در `DETAIL_PENDING_STATUSES` (`detail_not_fetched`، `detail_not_fetched_due_to_limit`، `extraction_failed`) باشد یا ردیف legacy با `detail_status` خالی باشد کاندید است. تلاش‌ها از همان `detail_limit` اجرا کم می‌شوند، هر آیتم در صورت موفقیت یا شکست به‌صورت ردیف خام جدید ذخیره می‌شود و Opportunity موجود به‌روزرسانی می‌شود؛ ردیف یا Opportunity تکراری ساخته نمی‌شود و خطای یک پروژه بقیه‌ی منبع را متوقف نمی‌کند.
- **سازگاری ردیف‌های legacy:** برای ردیف‌های پیش از فاز ۲ که `_detail` ندارند، وضعیت از نشانه‌های Phase 1 استنتاج می‌شود: وجود `source_fields.detail_parser`/`detail_url` → `available`، وجود `detail_error` یا خطای `detail_fetch` → `extraction_failed`، پیام «detail page could not be interpreted» → `unparseable`، و برای منابع Detail-capable بدون هیچ نشانه‌ای → `detail_not_fetched` و واجد Backfill. همگام‌سازی متادیتای این ردیف‌ها هرگز `raw_json` را تغییر نمی‌دهد.
- **تنظیمات Detail کانکتورها:**

| کانکتور | `DETAIL_PARSER` | `DETAIL_LIMIT` | `DETAIL_REQUIRED_FIELDS` |
|---|---|---|---|
| `rgb` | `rgb_project_detail_v1` | 80 | `description` |
| `lancerify` | `lancerify_project_detail_v1` | 80 | `deadline`, `experience_level`, `employment_type` |
| `termit` | `termit_project_detail_v1` | 80 | `description` |
| `karkon` | `karkon_project_detail_v1` | 30 | `description`, `posted_at`, `experience_level` |
| `dorlancer` | `dorlancer_public_api_detail_v1` | 60 | `duration` |

### کامل‌بودن (Completeness) و Provenance

برای هر فیلد استاندارد در `completeness_json.fields` وضعیت و منبع ثبت می‌شود. تاکسونومی Canonical فاز ۲ شش وضعیت دارد:

- `available`: مقدار از داده‌ی عمومی منبع استخراج شده است (provenance یکی از `direct | extracted | inferred`).
- `site_lacks_data`: سایت عمومی این داده را برای این آیتم ارائه نمی‌دهد (مثلاً تعداد پیشنهاد در کارلنسر یا بودجه در API دورلنسر).
- `detail_not_fetched`: داده معمولاً در صفحه‌ی جزئیات است، اما هنوز آن Detail واکشی نشده است.
- `detail_not_fetched_due_to_limit`: Detail به‌دلیل رسیدن به سقف `detail_limit` در آن اجرا واکشی نشده و در اجرای بعدی قابل Backfill است.
- `extraction_failed`: صفحه‌ی جزئیات درخواست شد اما دریافت یا استخراج آن شکست خورد.
- `unparseable`: پاسخ خام دریافت شد اما Parser نتوانست آن را به داده‌ی قابل استفاده تبدیل کند.

`completeness_json.counts` و `score` بر اساس همین وضعیت‌های Canonical محاسبه می‌شوند. نام‌های قدیمی Phase 1 برای سازگاری خوانده و به معادل Canonical تبدیل می‌شوند: `present` → `available`، `extraction_failure` → `extraction_failed`، `uninterpretable` → `unparseable`. مقدار `site_lacks_data` هرگز برای فیلدهای وابسته به Detail که هنوز واکشی نشده‌اند استفاده نمی‌شود.

`provenance_json` و `field_issues_json` نیز به‌ترتیب منبع هر فیلد و جزئیات مشکلات را نگه می‌دارند تا «نبود داده در سایت» با «خطای استخراج» و «داده‌ی نامفهوم» مخلوط نشود.

## ۳. تغییرات پایگاه داده: Migration v4

Migration فعلی `(4, "raw_parser_fetch_provenance")` در `backend/migrations.py` افزایشی و برگشت‌پذیر است و روی ساختار v3 (شامل `raw_opportunities`، `connector_sources`، `opportunity_duplicate_links` و ستون‌های Canonical در `opportunities`) اجرا می‌شود. روی دیتابیس موجود هیچ تغییر دستی اعمال نمی‌شود و اجرای Migration هنگام `database.init_db()` در Startup برنامه انجام می‌شود؛ تست‌ها فقط از دیتابیس موقت استفاده می‌کنند.

- **ستون‌های جدید `raw_opportunities` در v4:**
  - `parser_version`: نسخه‌ی Parser فهرست/کارت که آیتم خام را ساخته است.
  - `detail_parser_version`: فقط نسخه‌ی Parser Detail که واقعاً اجرا شده؛ برای Detail دریافت‌نشده/محدودشده یا شکست پیش از Parse مقدار `NULL` (ستون nullable).
  - `detail_status`: یکی از وضعیت‌های Canonical Detail (`available`، `detail_not_fetched`، `detail_not_fetched_due_to_limit`، `extraction_failed`، `unparseable`) یا خالی برای ردیف legacy.
  - `fetched_at` و `detail_fetched_at`: زمان ذخیره‌ی خام و زمان تلاش Detail؛ برای ردیف legacy در همگام‌سازی از `collected_at` پر می‌شوند و مقدار ساختگی ندارند.
- **ایندکس جدید:** `idx_raw_opportunities_detail_status` روی `raw_opportunities(source, detail_status)` برای جست‌وجوی سریع کاندیدهای Backfill.
- **حفظ داده‌ها:** ردیف‌های موجود `raw_opportunities` (از جمله `raw_json` و `normalized_json`) و ردیف‌های `opportunities` دست‌نخورده می‌مانند. در برخورد کلید خام، فقط فیلدهای چرخه‌ی حیات (`last_seen_at`, `error`) به‌روزرسانی می‌شوند. متادیتای v4 ردیف‌های legacy هنگام Reprocess/Backfill به‌صورت غیرمخرب کامل می‌شود.
- **ساختار پیشین v3:** جدول `raw_opportunities` (نگهداری داده‌ی خام و وضعیت پردازش `parse_status`: `raw | normalized | validation_failed | duplicate_in_run | error`)، جدول `connector_sources` (رجیستری منابع، فعال/غیرفعال، سیاست Robots، یادداشت‌ها و آخرین اجرا)، جدول `opportunity_duplicate_links` (پیوند تکراری‌های میان‌منبعی بدون حذف فیزیکی) و ستون‌های Canonical `opportunities` در v3 اضافه شده‌اند و v4 آن‌ها را تغییر نمی‌دهد.
- **Down migration v4:** فقط ایندکس و ستون‌های v4 را حذف می‌کند و داده‌ها/ساختار v1 تا v3 (از جمله `raw_json`، `auth_otps` و `email_verified_at`) را دست نمی‌زند. این مسیر در تست‌ها بررسی شده است.

## ۴. سیاست Robots و دسترسی عمومی

همه‌ی کانکتورها فقط مسیرهای عمومی مجاز را درخواست می‌کنند، `robots.txt` هر دامنه پیش از طراحی بررسی شده و هیچ‌کدام ورود، CAPTCHA، Turnstile یا محدودیت نرخ را دور نمی‌زنند. در زمان اجرا هر درخواست پیش از ارسال با سیاست کش‌شده‌ی Robots همان Origin بررسی می‌شود. خلاصه‌ی سیاست‌ها:

- **RGB:** فقط `/projects/` و `/projects/page/N/`؛ درخواست‌های `?page=` هرگز ارسال نمی‌شوند.
- **Lancerify:** `/search-projects?pageNumber=N` و `/project/{slug}` مجاز؛ مسیرهای Identity/Dashboard استفاده نمی‌شوند.
- **Termit:** `/projects?page=N` و صفحات پروژه‌ی عمومی مجاز.
- **Karkon:** فقط `/projects` و `/projects/{slug}`؛ هیچ Query String ارسال نمی‌شود.
- **Dorlancer:** فقط API عمومی `api.dorlancer.ir` بدون احراز هویت؛ یک درخواست فهرست (پارامترهای صفحه توسط سرور نادیده گرفته می‌شوند) و درخواست جزئیات برای هر آیتم.
- **Ponisha / Karlancer / ParsCoders:** همان سیاست‌های قدیمی؛ ParsCoders به‌دلیل `Disallow: *?*` روی یک صفحه‌ی Canonical محدود شده است.

## ۵. Fetch Reliability فاز ۱

پایداری Fetch در `backend/connectors/_common.py` به‌صورت مشترک و برای همه‌ی کانکتورهای قدیمی و جدید پیاده‌سازی شده است:

- **Parsing سیاست Robots:** `parse_robots` گروه‌های `User-agent`، دستورهای `Allow`/`Disallow`، الگوهای `*` و `$`، اولویت طولانی‌ترین تطابق (و Allow در تساوی) و `Crawl-delay` را پشتیبانی می‌کند. دستورهای ناشناخته نادیده گرفته می‌شوند و `Disallow` خالی به معنای Allow است.
- **کش و رفتار محافظه‌کارانه Robots:** کش سیاست‌ها به‌ازای هر Client است تا درخواست‌های فهرست و Detail یک اجرا یک Lookup مشترک داشته باشند و بین Clientهای مستقل نشت نکند. TTL موفق/غایب ۳۶۰۰ ثانیه و TTL خطا ۳۰۰ ثانیه است. پاسخ 404/410 یعنی Allow؛ پاسخ 200 شبیه HTML یا خطای شبکه/5xx/وضعیت‌های غیرمنتظره به‌صورت محافظه‌کارانه Disallow-all ثبت می‌شود. قفل‌های هم‌زمانی از Fetch تکراری `robots.txt` جلوگیری می‌کنند.
- **Timeout و Client:** `make_client` از `httpx.AsyncClient` با Timeout کل ۲۰ ثانیه و Timeout اتصال ۵ ثانیه، `User-Agent` شفاف `ProjectXConnector`، `Accept-Language` فارسی و `follow_redirects=True` استفاده می‌کند.
- **Retry محدود:** `FetchSession` خطاهای شبکه و پاسخ‌های 5xx را با Backoff نمایی (پایه ۰٫۵ ثانیه، سقف ۸ ثانیه) و حداکثر ۳ تلاش (شامل درخواست اول) تکرار می‌کند. برای HTTP 429 مقدار `Retry-After` (ثانیه یا تاریخ HTTP) تا سقف ۶۰ ثانیه رعایت می‌شود؛ اگر سرور تأخیر بیشتری بخواهد، بدون Sleep طولانی و بدون Retry بیشتر متوقف می‌شود. 401/403 بدون Retry به‌عنوان دسترسی رد‌شده ثبت می‌شوند.
- **فاصله‌گذاری هر Host:** حداقل فاصله‌ی پیش‌فرض ۰٫۲ ثانیه و `Crawl-delay` معتبر (با سقف ۳۰ ثانیه) برای هر Origin اعمال می‌شود. قفل هر Host از ارسال هم‌زمان درخواست‌های مجاز جلوگیری می‌کند و مدت انتظار در آمار ثبت می‌شود. `delay=0` فقط در تست‌ها/فراخوانی‌های صریح برای سریع‌شدن اجرا به کار می‌رود.
- **ایزوله‌سازی صفحه و آیتم:** `crawl` یک صفحه‌ی خراب را گزارش می‌کند و صفحه‌های بعدی را تا سقف دو خطای متوالی صفحه/Parse ادامه می‌دهد. `pages_fetched`، `stop_reason` (مانند `limit_reached`, `robots_disallowed`, `rate_limited`, `access_denied`, `network_error`, `parse_error`, `last_page`, `no_more_items`) و `last_error` در آمار اجرا ثبت می‌شوند. خطای یک آیتم یا یک Detail اجرای بقیه را متوقف نمی‌کند.
- **ایزوله‌سازی منبع و هم‌زمانی:** `fetch_source` خطای کامل یک کانکتور را به `stop_reason="connector_error"` تبدیل می‌کند و `run_collectors` اجرای منابع دیگر را ادامه می‌دهد. `_ACTIVE_SOURCE_RUNS` مانع اجرای هم‌زمان دو باره‌ی یک منبع می‌شود و اجرای دوم با `concurrent_run_blocked` بدون درخواست شبکه/نوشتن DB برمی‌گردد. آمار Fetch و Backfill در `run_stats_json` جدول `agent_runs` ذخیره می‌شود.

## ۶. اجرای مستقل با CLI

فایل `backend/connectors/cli.py` برای اجرای مستقل کانکتورها بدون نیاز به API/فرانت‌اند است. مسیر دیتابیس با متغیر محیطی `PROJECTX_DB_PATH` تعیین می‌شود (پیش‌فرض `backend/projectx.db`). برای آزمایش، مسیر موقت بدهید تا دیتابیس اصلی دست‌نخورده بماند:

```powershell
$env:PROJECTX_DB_PATH = "C:\Temp\projectx_test.db"
backend\.venv\Scripts\python.exe backend\connectors\cli.py list
backend\.venv\Scripts\python.exe backend\connectors\cli.py list --implemented
backend\.venv\Scripts\python.exe backend\connectors\cli.py disable karkon
backend\.venv\Scripts\python.exe backend\connectors\cli.py enable karkon
backend\.venv\Scripts\python.exe backend\connectors\cli.py run rgb --limit 20 --max-days 21
backend\.venv\Scripts\python.exe backend\connectors\cli.py run --all --limit 20
backend\.venv\Scripts\python.exe backend\connectors\cli.py run rgb lancerify --limit 10 --json
backend\.venv\Scripts\python.exe backend\connectors\cli.py stats
backend\.venv\Scripts\python.exe backend\connectors\cli.py reprocess --source rgb --limit 50
```

- `run` فقط منابع فعال را اجرا می‌کند؛ اجرای منبع غیرفعال یا ناموجود کد خطای غیرصفر برمی‌گرداند. برای نمایش جزئیات مصرف سقف Detail می‌توان از `--json` استفاده کرد.
- `stats` اجراهای اخیر، آمار خام، شمارش وضعیت‌های پردازش، Canonical به تفکیک منبع و پیوندهای تکراری را نشان می‌دهد.
- `reprocess` هیچ درخواست شبکه‌ای نمی‌زند و از `raw_opportunities` دوباره نرمال‌سازی/اعتبارسنجی/ذخیره‌سازی می‌کند؛ متادیتای v4 ردیف‌های legacy را بدون تغییر `raw_json` همگام می‌کند.
- API ادمین نیز منابع را مدیریت می‌کند: `GET /api/agent/sources` و `PATCH /api/agent/sources/{source}` با بدنه `{"enabled": true|false}`؛ اجرای جمعی همان `POST /api/agent/run` قبلی است و پاسخ آن شامل `results, items_found, items_new` است. مقدار `trigger` برای اجراهای CLI `cli`، API `api` و اجرای دستی `manual` است.

در CLI گزینه‌ی `--source` یا نام منابع به‌صورت positional پذیرفته می‌شود؛ برای `--all` یا بدون نام، همه‌ی منابع فعال اجرا می‌شوند. `--demo` فقط برای پونیشا داده‌ی نمونه‌ی آفلاین تولید می‌کند.

## ۷. ساختار فایل‌ها

| فایل | نقش |
|---|---|
| `backend/skill_taxonomy.py` | تاکسونومی مرکزی ۸۸ مدخلی و غنی‌سازی مهارت |
| `backend/connectors/contracts.py` | ثابت‌ها و Enumهای قرارداد، وضعیت‌های Detail/Completeness و aliasهای سازگاری |
| `backend/connectors/parsing.py` | ابزارهای خالص متن/عدد/تاریخ شمسی/تومان و ریال/URL/Hash |
| `backend/connectors/features.py` | ساخت، اعتبارسنجی و نمایش‌پذیری Featureها |
| `backend/connectors/normalizer.py` | نرمال‌سازی استاندارد، قیمت IRR، مهارت‌ها، provenance و completeness شش‌وضعیتی |
| `backend/connectors/validation.py` | اعتبارسنجی خالص رکوردها و سازگاری وضعیت‌های قدیمی/جدید |
| `backend/connectors/dedup.py` | اثر انگشت و یافتن تکراری‌ها درون‌اجرا/همان‌منبع/میان‌منبع |
| `backend/connectors/persistence.py` | ذخیره‌ی خام immutable، متادیتای Parser/زمان Fetch، درج/به‌روزرسانی فرصت‌ها و همگام‌سازی legacy |
| `backend/connectors/enrich.py` | دریافت محدود و هم‌زمان صفحه‌ی جزئیات، حفظ پاسخ خام و ایزوله‌سازی خطا |
| `backend/connectors/pipeline.py` | رجیستری منابع، Backfill پیش از Fetch، اشتراک سقف Detail و اجرای مرحله‌ای/گزارش اجرا |
| `backend/connectors/_common.py` | ابزارهای مشترک HTTP/Crawl و Fetch Reliability (Robots، Retry، Backoff، Pacing، Robots Cache) |
| `backend/connectors/lease.py` | Lease پایدار دیتابیسی، Fencing، Heartbeat، بازیابی Lease منقضی و نهایی‌سازی اجرا |
| `backend/connectors/scheduler.py` | Scheduler مستقل asyncio (opt-in)، Claim اتمیک Due، Backoff/Jitter و Shutdown کنترل‌شده |
| `backend/monitoring.py` | سلامت مشتق‌شده‌ی هر منبع از اجراها/داده/Lease/زمان‌بندی |
| `backend/connectors/cli.py` | ابزار خط فرمان مستقل |
| `backend/connectors/connector_rgb.py` | کانکتور RGB و hooks صفحه‌ی جزئیات |
| `backend/connectors/connector_lancerify.py` | کانکتور Lancerify و hooks صفحه‌ی جزئیات |
| `backend/connectors/connector_termit.py` | کانکتور Termit و hooks صفحه‌ی جزئیات |
| `backend/connectors/connector_karkon.py` | کانکتور Karkon و hooks صفحه‌ی جزئیات |
| `backend/connectors/connector_dorlancer.py` | کانکتور Dorlancer و hooks API جزئیات |
| `backend/connectors/connector_ponisha.py` / `connector_karlancer.py` / `connector_parscoders.py` | کانکتورهای قدیمی سازگار با خط لوله |
| `backend/migrations.py` | Migrationهای افزایشی و برگشت‌پذیر v1 تا v5 |
| `backend/main.py` | اتصال خط لوله به API ادمین و Startup؛ در فاز ۳: قرارداد Canonical در `/api/opportunities` و جست‌وجوی مبتنی بر تاکسونومی مشترک؛ در فاز ۴: گروه‌بندی/انتخاب Canonical مشترک با Persistence در Search و Facets بدون تغییر UI/احراز هویت |
| `backend/tests/test_connectors_pipeline.py` | تست‌های آفلاین قرارداد، Parserها، خط لوله، Dedup، فاز ۲ و Migrationها |
| `backend/tests/test_phase3_api_search.py` | تست‌های آفلاین فاز ۳ برای API متعارف/قدیمی، عدم نشت داده‌ی خام، تاکسونومی مشترک، جست‌وجو و فیلتر مهارت |
| `backend/tests/test_phase4_dedup_consistency.py` | تست‌های آفلاین فاز ۴ برای یکتایی نتایج Search، حفظ داده‌ی منابع، به‌روزرسانی بدون بازنویسی، عدم ادغام اشتباه، ردیف‌های Legacy، فیلتر/Facets/صفحه‌بندی و اجرای مجدد |
| `backend/tests/test_phase5_scheduler_lease.py` | تست‌های آفلاین فاز ۵ برای Lease/Fencing/Recovery، چرخه‌ی عمر اجرا، Scheduler/Backoff/Jitter/Shutdown، Monitoring، APIهای Admin و CLI |

## ۸. تست‌ها

تست‌های کانکتور/خط لوله کاملاً آفلاین‌اند (بدون شبکه) و از دیتابیس SQLite موقت استفاده می‌کنند؛ دیتابیس واقعی `backend/projectx.db` هرگز توسط تست‌ها تغییر نمی‌کند. پوشش تست‌ها:

- Parse قیمت/تاریخ شمسی، تاکسونومی (مستقیم/ناشناخته/استنتاجی)، Feature و اعتبارسنجی
- Parserهای پنج کانکتور جدید با Fixtureهای درون‌خطی هم‌شکل با DOM/API واقعی
- سیاست‌های Robots با Client جعلی (RGB فقط مسیر، Karkon تک‌صفحه، ParsCoders بدون کوئری، Termit/Lancerify با کوئری)
- Fetch Reliability: Parse/کش Robots، رفتار محافظه‌کارانه Robots، Timeout/Header، Retry/Backoff برای 5xx و خطای شبکه، رعایت/سقف `Retry-After` برای 429، فاصله‌گذاری هر Host و `Crawl-delay`، ایزوله‌سازی خطای صفحه و توقف‌های امن
- ذخیره‌ی خام پیش از پردازش، حفظ byte-for-byte داده‌ی خام در خطای پردازش/اعتبارسنجی، Reprocess از خام و عدم بازنویسی `raw_json`
- Dedup درون‌اجرا، به‌روزرسانی همان ردیف در اجرای مجدد (حفظ `id`/`first_seen_at`) و پیوند تکراری میان‌منبعی بدون حذف
- غنی‌سازی مشترک Detail، ایزوله‌سازی خطای هر آیتم/صفحه‌ی جزئیات، حفظ پاسخ خام و ثبت Parser فقط در صورت اجرای واقعی
- تاکسونومی شش‌وضعیتی Completeness، سازگاری aliasهای Phase 1 و اعتبارسنجی counts قدیمی/جدید
- Backfill در اجرای بعدی، اشتراک سقف Detail با Fetch تازه، جلوگیری از Opportunity/ردیف خام تکراری، Retry وضعیت‌های Pending و استنتاج وضعیت ردیف‌های legacy بدون تغییر `raw_json`
- Registry منابع پیاده‌سازی‌شده/بررسی‌نشده، فعال/غیرفعال‌سازی بدون حذف داده و عدم بازنویسی پرچم enabled در Startup
- Migrationها از v1/v2/v3 به v4 با حفظ داده‌های قدیمی، Down برگشت‌پذیر و اعمال مجدد
- ایزوله‌سازی خطای منبع/صفحه، مسدودسازی اجرای هم‌زمان همان منبع و ثبت `stop_reason`/آمار در `agent_runs`
- فاز ۴: پیوند پایدار و بی‌اثر در اجرای مجدد تکراری‌های میان‌منبعی، حفظ همه‌ی ردیف‌های خام/منبع، تشخیص تعارض بدون بازنویسی، گروه‌بندی مشترک Search/Persistence روی شواهد معتبر (Canonical URL یا اثرانگشت محتوای محافظه‌کارانه) و یکتایی `total`/صفحه‌بندی/Facets

اجرا از ریشه‌ی مخزن:

```powershell
backend\.venv\Scripts\python.exe -m unittest backend.tests.test_connectors_pipeline -v
backend\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
```

## ۹. محدودیت‌ها و نکات شناخته‌شده

- **کارلنسر:** تعداد پیشنهادها عمومی نیست و همیشه `site_lacks_data`/`unavailable` است.
- **RGB و کار کن:** تاریخ انتشار مطلق عمومی نیست؛ `age_days` از متن نسبی («۹ روز پیش»، «۵ ماه پیش») محاسبه می‌شود و `posted_at` ساخته نمی‌شود. در RGB «۳ روز مهلت» یک بازه‌ی نسبی است و به‌عنوان Feature نگه داشته می‌شود، نه `deadline` مطلق.
- **ترمیت:** `unitText=HOUR` در JSON-LD با بودجه‌ی پروژه در تناقض است؛ برای جلوگیری از داده‌ی اشتباه، به‌عنوان Feature با `validity="unvalidated"` حفظ شده و بودجه‌ی قابل‌مشاهده (تومان، نوع `range`) استفاده می‌شود.
- **دورلنسر:** API عمومی بودجه را `null` برمی‌گرداند؛ قیمت «نامشخص» می‌ماند. اگر بودجه‌ای بدون نوع/واحد برگردد، «نامفهوم» ثبت می‌شود و حدس عددی زده نمی‌شود. پارامترهای صفحه‌بندی API توسط سرور نادیده گرفته می‌شوند، بنابراین کانکتور فقط یک صفحه‌ی فهرست درخواست می‌کند.
- **پارس کدرز:** به‌دلیل `Disallow: *?*` صفحه‌بندی غیرفعال است و در هر اجرا فقط صفحه‌ی اول `/project` خوانده می‌شود.
- **ردیف‌های Legacy:** زمان دقیق Fetch تاریخی قابل بازیابی نیست؛ در صورت نبود مقدار، `fetched_at`/`detail_fetched_at` از `collected_at` استفاده می‌کنند و `detail_parser_version` بدون شاهد اجرای واقعی Parser `NULL` می‌ماند. ردیف‌های legacy بدون نشانه‌ی Detail در منابع Detail-capable به‌عنوان `detail_not_fetched` و واجد Backfill در نظر گرفته می‌شوند و `raw_json` آن‌ها هرگز بازنویسی نمی‌شود.
- **سقف Detail:** `detail_limit` بین Backfill و Fetch تازه‌ی همان اجرا مشترک است؛ مصرف Detail ممکن است باعث شود برخی آیتم‌های تازه‌ی همان اجرا با `detail_not_fetched_due_to_limit` بمانند تا در اجرای بعدی Backfill شوند.
- **منابع مسدود/شرطی:** Teamlancer (503)، Progetto (ورود/Turnstile)، Telegram (Timeout)، Seemerce (بدون کارت پروژه)، Anjammidam (بازار خدمات) و ParsFL (تکراری Lancerify) کانکتور ندارند و وضعیت آن‌ها در Registry ثبت شده است.

## ۱۰. فاز ۳ — API متعارف و جست‌وجوی مشترک

- **قرارداد API:** پاسخ `/api/opportunities` فیلدهای قدیمی (`skills_meta`, `budget*`, `score`, `fit_score`, `match_score`, ...) را حفظ می‌کند و فیلدهای Canonical شامل `price_type`, `price_min_irr`, `price_max_irr`, `currency`, `price_unit`, `skills`, `features`, `completeness`, `provenance`, `status`, `quality_score` و `relevance_score` را اضافه می‌کند. `quality_score` همان `score` و `relevance_score` همان `match_score` است؛ در نبود شاهد جست‌وجو `None` می‌ماند.
- **ردیف‌های Legacy:** ردیف‌های قدیمی همچنان با مقادیر ذخیره‌شده‌ی خود نمایش داده می‌شوند و فیلدهای Canonical ناموجود با پیش‌فرض‌های امن قرارداد (`unknown`/`IRR`، `features=[]`، `{}`) و بدون حدس یا ساخت داده ارائه می‌شوند.
- **عدم نشت داده‌ی خام:** فقط Featureهایی با `validity="valid"` نمایش داده می‌شوند و کلیدهای `raw_value` به‌صورت بازگشتی و ستون‌های خام (`raw_data_json`, `source_fields_json`, ...) هرگز در پاسخ API قرار نمی‌گیرند. وضعیت‌های قدیمی Completeness هنگام خواندن به نام‌های Canonical نگاشت می‌شوند.
- **تشخیص و تطبیق مشترک مهارت:** `skill_taxonomy.py` تنها مرجع تشخیص مستقیم/استنتاجی، aliasهای فارسی/انگلیسی و نگاشت کنترل‌شده‌ی `parent_technology` است؛ `search_parser` و `main` از همان کمک‌کننده‌ها استفاده می‌کنند. استنتاج فقط از والد قطعی است (مثلاً Django → Python) و تگ ناشناخته حدس زده نمی‌شود.
- **جست‌وجو و فیلترها:** جست‌وجوی فارسی/انگلیسی، عبارت‌های چندکلمه‌ای (مثل React Native)، `skill`/`skills_all`/`skills_any`/`skills_excluded` و `exact_skills` از همان تاکسونومی و شواهد مستقیم/استنتاجی استفاده می‌کنند؛ هر ردیف حداکثر یک بار برمی‌گردد و امتیاز/مرتب‌سازی قبلی حفظ شده است. `/api/opportunities/facets` نیز دسته‌بندی Canonical ذخیره‌شده را در صورت معتبر بودن ترجیح می‌دهد.
- **Migration:** برای فاز ۳ Migration جدیدی لازم نبود؛ ستون‌های Canonical در Migrationهای v3/v4 موجودند. تست‌های فاز ۳ کاملاً آفلاین و روی SQLite موقت اجرا می‌شوند و دیتابیس واقعی را باز نمی‌کنند.

## ۱۱. فاز ۴ — یکسان‌سازی Dedup در Pipeline، Persistence و Search

- **منبع واحد قواعد:** `dedup.py` تنها مرجع گروه‌بندی، شواهد تکراری، انتخاب Canonical و تشخیص تعارض است؛ `persistence.py` و `/api/opportunities` و `/api/opportunities/facets` همگی از همان `build_groups`/`canonical_for_rows`/`evidence_reason` استفاده می‌کنند.
- **شواهد معتبر:** برای یک منبع فقط شناسه‌ی پروژه یا URL کانونیک؛ برای میان‌منبع فقط URL کانونیک یکسان یا اثرانگشت محتوای محافظه‌کارانه (عنوان نرمال‌شده + ۲۴۰ نویسه‌ی ابتدایی توضیح نرمال‌شده). شباهت عنوان به‌تنهایی، متن یکسان در یک منبع و شناسه‌ی محلی منبع هرگز باعث ادغام نمی‌شوند؛ سبدهای مبهم بدون حدس کنار گذاشته می‌شوند.
- **انتخاب Canonical قطعی:** ترتیب ثابت بر اساس ردیف نرمال‌شده/اعتبارسنجی‌شده، تعداد فیلدهای در دسترس Completeness، بودجه‌ی معلوم، تعداد مهارت، پیشنهاد/سن معلوم، وجود توضیح، کوچک‌ترین `id` و در نهایت منبع/URL. این انتخاب مستقل از فیلتر/مرتب‌سازی جست‌وجو است.
- **پیوند و حفظ داده:** `persist_opportunity` فقط ردیف همان منبع (`WHERE id=?`) را به‌روزرسانی می‌کند و `reconcile_opportunity_links` فقط ردیف‌های `opportunity_duplicate_links` را همگام می‌کند؛ هیچ ردیف `opportunities`/`raw_opportunities` حذف یا مقادیر یک منبع روی منبع دیگر کپی نمی‌شود. اجرای مجدد پایدار و بی‌اثر است.
- **تعارض‌ها:** اختلاف مقادیر قابل‌مقایسه‌ی ردیف‌های پیوندشده (عنوان، توضیح، قیمت، وضعیت، پیشنهاد، مهارت، دسته و ...) به‌صورت مشتق‌شده در `conflicts` گزارش می‌شود و جایگزینی خاموش رخ نمی‌دهد.
- **Search و Facets:** ابتدا همه‌ی ردیف‌ها و پیوندها گروه‌بندی و تنها نماینده‌ی Canonical هر گروه امتیازدهی/مرتب‌سازی/صفحه‌بندی می‌شود؛ `total`، `has_more`، `unevaluated` و Facets بر اساس پروژه‌های یکتا هستند. فیلدهای افزودنی `canonical_id`، `linked_sources`، `linked_opportunities` (با `url` مستقل هر منبع)، `duplicate_count` و `conflicts` برای رهگیری اضافه شده‌اند؛ کلیدهای سطح بالا و قرارداد قبلی پاسخ تغییر نکرده و هیچ کلید/مقدار خام نشت نمی‌کند.
- **فیلتر منبع و Facets:** فیلتر `source` گروهی را برمی‌گرداند که آن منبع در یکی از ردیف‌های پیوندشده‌اش وجود دارد (حتی اگر Canonical از منبع دیگری باشد). شمارش `sources` در Facets برای هر منبع تعداد پروژه‌های یکتایی است که در آن منبع حضور دارند؛ بنابراین شمارش منابع می‌تواند هم‌پوشانی داشته باشد و مجموعشان از `total` بیشتر شود.
- **وضعیت کاربر:** وضعیت هر ردیف پیوندشده خوانده و در `linked_opportunities[].user_state`، `user_states` و `user_state_conflict` گزارش می‌شود؛ فیلتر `state` هر گروهی را که آن وضعیت را در یکی از ردیف‌هایش دارد برمی‌گرداند. `user_state` تک‌مقداری فقط برای سازگاری است: وضعیت یکتا، یا تنها وضعیت غیر `new`؛ در تعارض چند وضعیت غیر `new` مقدار ردیف Canonical حفظ و تعارض علامت‌گذاری می‌شود. خواندن/جست‌وجو/فیلتر/Facets هرگز ردیف‌های `user_opportunity_states` را تغییر نمی‌دهد و تعارض‌های موجود تا اقدام کاربر دست‌نخورده می‌مانند.\n- **PATCH وضعیت گروهی:** `PATCH /api/opportunities/{opp_id}/state` ابتدا با همان `build_groups` گروه پروژه‌ی عضو `opp_id` را می‌یابد و در یک تراکنش `BEGIN IMMEDIATE` وضعیت مجاز (`new/saved/completed/rejected`) را برای همه‌ی رکوردهای همان گروه و فقط برای کاربر درخواست‌دهنده به‌صورت Upsert اعمال می‌کند. موفقیت عملیات تعارض قبلی را برطرف و وضعیت یکسان را در همه‌ی ردیف‌ها قابل مشاهده می‌کند؛ `new` تمام وضعیت‌های ذخیره‌شده‌ی گروه را پاک می‌کند. خطای هر ردیف کل تراکنش را Rollback می‌کند و پروژه‌ها/کاربران دیگر دست‌نخورده می‌مانند. `opp_id` ناموجود ۴۰۴ برمی‌گرداند.
- **Legacy و Migration:** ردیف‌های Legacy بدون اثرانگشت/پیوند ذخیره‌شده نیز با همان شواهد URL/محتوا گروه می‌شوند. برای فاز ۴ Migration جدیدی (v5) لازم نبود؛ تعارض‌ها از ردیف‌های پیوندشده مشتق می‌شوند و Schema فعلی حفظ شده است.
- **تست:** `backend/tests/test_phase4_dedup_consistency.py` روی SQLite موقت و کاملاً آفلاین سناریوهای دو/سه‌منبعی و حفظ لینک‌ها، فیلتر منبع/وضعیت، Facets هم‌پوشان، به‌روزرسانی یک منبع، عدم ادغام عنوان‌های مشابه، سازگاری Legacy/Canonical، `total`/صفحه‌بندی، حفظ `user_state` روی ردیف‌های غیر‌Canonical و تعارض وضعیت‌ها، تغییر گروهی وضعیت از هر عضو گروه، بازگردانی به `new`، پاک‌شدن تعارض پس از PATCH، جداسازی کاربر/پروژه‌ی دیگر، Rollback کامل هنگام خطای یک ردیف، عدم نشت داده‌ی خام و اجرای مجدد Pipeline را پوشش می‌دهد.

## ۱۲. فاز ۵ — Lease پایدار، Scheduler، Monitoring و APIهای Admin

### Migration v5 (افزایشی و برگشت‌پذیر)

Migration `(5, "scheduler_leases_run_lifecycle")` در `backend/migrations.py` بدون حذف/بازنویسی داده‌های قبلی اعمال می‌شود:

- ستون‌های جدید `agent_runs`: `started_at`, `heartbeat_at`, `stop_reason` (پیش‌فرض `''`), `parameters_json` (پیش‌فرض `'{}'`) و `worker_id`.
- جدول `connector_run_leases` با کلید اصلی `source` و ستون‌های `owner_id, run_id, acquired_at, heartbeat_at, expires_at`؛ حداکثر یک Lease معتبر برای هر منبع.
- جدول `connector_schedules` با کلید اصلی `source` و تنظیمات `schedule_enabled` (پیش‌فرض 0)، `interval_seconds`, `next_run_at`, `limit`, `max_days`, `max_pages`, `detail_limit`, `jitter_seconds`, `backoff_base_seconds`, `backoff_max_seconds`, `consecutive_failures`, `last_scheduled_at` و `updated_at`.
- ایندکس‌های تاریخچه‌ی اجرا روی `agent_runs(source, created_at)`، `(source, status, created_at)` و `(created_at)` و ایندکس Due روی `connector_schedules(schedule_enabled, next_run_at)`.
- down migration v5 فقط همین ایندکس‌ها/جدول‌ها/ستون‌های جدید را حذف می‌کند و داده‌های فازهای قبل را دست نمی‌زند.

### Lease، Fencing و چرخه‌ی عمر اجرا

- قفل درون‌پردازه‌ای `_ACTIVE_SOURCE_RUNS` به‌عنوان Fast Path حفظ شده و Lease دیتابیسی مبنای هماهنگی بین‌پردازه‌ای است. `lease.acquire_run` با `BEGIN IMMEDIATE` یک ردیف `agent_runs` با وضعیت `running` و Lease اتمیک می‌سازد؛ اگر Lease فعال منبع متعلق به اجرای دیگری باشد، اجرای دوم بدون ساخت ردیف جدید با `status=skipped`, `blocked=True`, `stop_reason=concurrent_run_blocked` برمی‌گردد.
- هر منبع Lease مستقل دارد؛ اجرای دو منبع مختلف هم‌زمان مجاز است (مثلاً `rgb` و `ponisha`).
- نوشتن‌های Pipeline از طریق `FencedConnection` انجام می‌شوند. پیش از نوشتن/Commit مالکیت و انقضای Lease بررسی می‌شود؛ مالک منقضی یا جایگزین‌شده `LeaseLostError` می‌گیرد و نمی‌تواند داده‌ی خام/فرصت یا نتیجه‌ی نهایی بنویسد. Heartbeat در حین اجرا Lease و `agent_runs.heartbeat_at` را تمدید می‌کند.
- نهایی‌سازی ردیف اجرا و آزادسازی Lease فقط توسط همان `owner_id`/`run_id` و به‌صورت اتمیک انجام می‌شود. وضعیت‌های ثبت‌شده: `success`, `warning`, `failed`, `timeout`, `interrupted` با `stop_reason` متناظر (`completed`, `source_error`, `timeout`, `cancelled`, `lease_lost` و ...). لغو وظیفه‌ی asyncio با `interrupted/cancelled` نهایی و Lease آزاد می‌شود.
- **Crash Recovery:** `recover_expired_leases` (و `acquire_run` پیش از Claim جدید) Lease منقضی را حذف و ردیف `running` مربوطه را `interrupted` با `stop_reason=lease_expired` می‌کند؛ ردیف‌های `running` بی‌Lease نیز `interrupted/orphaned_run_recovered` می‌شوند. به Lease فعال دست نمی‌زند.
- پارامترهای اجرا (`limit`, `max_days`, `max_pages`, `detail_limit`) پیش از اجرا اعتبارسنجی می‌شوند (`limit` در ۱..۱۰۰۰، `max_days` در ۱..۳۶۵، `max_pages >= 1`، `detail_limit >= 0`) و به سقف واقعی هر Connector محدود می‌شوند؛ مثلاً RGB حداکثر ۷ صفحه/۸۰ Detail، ParsCoders یک صفحه و بدون Detail، Karkon 1/30، Dorlancer 1/60، Lancerify 10/80، Termit 20/80، Ponisha 15 و بدون Detail، Karlancer 5 و بدون Detail.

### Scheduler مستقل (فقط asyncio و کتابخانه‌ی استاندارد)

- `backend/connectors/scheduler.py` بدون FastAPI/Uvicorn/APScheduler/Celery/Redis کار می‌کند. فعال‌سازی نیازمند **هر دو** شرط است: `PROJECTX_SCHEDULER_ENABLED=1` (پیش‌فرض خاموش) و `schedule_enabled=1` برای منبع implemented و enabled. ردیف‌های زمان‌بندی هنگام `ensure_sources` با پیش‌فرض خاموش ساخته می‌شوند.
- اجراها ترتیبی هستند؛ پیش از هر اجرا `claim_due_schedule` به‌صورت اتمیک `next_run_at` موقت را جلو می‌برد و `next_run_at` نهایی بر اساس زمان اتمام اجرا محاسبه می‌شود؛ بنابراین پس از Restart یا عقب‌افتادن ساعت، اجرای انبوه جبرانی رخ نمی‌دهد.
- موفقیت: `interval_seconds` + Jitter کران‌دار؛ خطا/Timeout/Interrupted/Warning: افزایش `consecutive_failures` و Backoff نمایی کران‌دار از `backoff_base_seconds` تا `backoff_max_seconds` + Jitter؛ Skip ناشی از Lease فعال (`concurrent_run_blocked`) شکست محسوب نمی‌شود و با تأخیر کوتاه کران‌دار دوباره زمان‌بندی می‌شود.
- `ConnectorScheduler` نقاط تزریق `runner/now/sleep/rng/env` دارد؛ `run_cycle` حداکثر یک اجرا برای هر منبع Due انجام می‌دهد، `run_forever` تا Shutdown یا `max_cycles` ادامه می‌دهد و `shutdown(cancel_active=...)` توقف کنترل‌شده (لغو اجرای جاری یا اتمام آن) را فراهم می‌کند. Trigger اجراهای Scheduler برابر `scheduler` است و Timeout هر اجرا با `PROJECTX_SCHEDULER_RUN_TIMEOUT_SECONDS` کنترل می‌شود.

### CLI فاز ۵

دستورهای قبلی `list`, `enable`, `disable`, `run`, `stats`, `reprocess` حفظ شده‌اند؛ `run` گزینه‌ی `--detail-limit` و خطای کد ۲ برای پارامتر نامعتبر دارد. دستورهای جدید:

```powershell
backend\.venv\Scripts\python.exe backend\connectors\cli.py scheduler-status --json
backend\.venv\Scripts\python.exe backend\connectors\cli.py scheduler-once --json
backend\.venv\Scripts\python.exe backend\connectors\cli.py scheduler-run --max-cycles 1
backend\.venv\Scripts\python.exe backend\connectors\cli.py schedules --json
backend\.venv\Scripts\python.exe backend\connectors\cli.py schedule-show rgb --json
backend\.venv\Scripts\python.exe backend\connectors\cli.py schedule-set rgb --interval 900 --limit 100 --max-pages 3 --detail-limit 40 --jitter 30 --backoff-base 60 --backoff-max 600
backend\.venv\Scripts\python.exe backend\connectors\cli.py schedule-enable rgb
backend\.venv\Scripts\python.exe backend\connectors\cli.py schedule-disable rgb
```

`scheduler-once` و `scheduler-run` بدون `PROJECTX_SCHEDULER_ENABLED=1` کد ۱ برمی‌گردانند. `schedule-set/enable/disable` مقادیر را اعتبارسنجی و به سقف واقعی Connector محدود می‌کنند؛ منبع ناموجود/غیرپیاده‌سازی‌شده یا مقدار نامعتبر کد ۲ می‌دهد. همه‌ی دستورها فقط با `PROJECTX_DB_PATH` موقت آزمایش شوند.

### Monitoring و APIهای Admin

`backend/monitoring.py` سلامت هر منبع را فقط از `agent_runs.status` استخراج نمی‌کند؛ ترکیب می‌کند: فعال/پیاده‌سازی‌بودن، آخرین اجرا/موفقیت/خطا/`stop_reason`، آخرین زمان دریافت واقعی داده از `raw_opportunities`/`opportunities`، مدت آخرین/میانگین/حداکثر اجرا، صفحات/آیتم‌ها/خطاهای Fetch، نرخ موفقیت/هشدار/خطا در بازه‌ی قابل تنظیم، وضعیت Lease و اجرای فعال، و `next_run_at`. سلامت مشتق‌شده یکی از `healthy`, `warning`, `blocked`, `slow`, `stale`, `disabled` است (اولویت `blocked` ← `stale` ← `slow` ← `warning` ← `healthy`؛ منبع غیرفعال/غیرپیاده‌سازی‌شده `disabled`). `run_source=skipped` با `concurrent_run_blocked` مسدودیت سایت محسوب نمی‌شود.

همه‌ی Endpointهای زیر Admin-only هستند (بدون نشست ۴۰۱، کاربر عادی ۴۰۳) و قرارداد `/api/runs`، `/api/health` و سایر Endpointهای UI حفظ شده است:

- `GET /api/admin/monitoring/summary` — خلاصه‌ی سلامت همه‌ی منابع، شمارش وضعیت‌ها، Leaseهای فعال/منقضی و نزدیک‌ترین `next_run_at`.
- `GET /api/admin/monitoring/sources/{source}` — جزئیات سلامت یک منبع؛ ناموجود ۴۰۴.
- `GET /api/admin/monitoring/sources/{source}/runs` — تاریخچه‌ی صفحه‌بندی‌شده با `page`, `per_page` (حداکثر ۱۰۰), `limit`, `offset`, `status`, `trigger`.
- `GET /api/admin/scheduler` — وضعیت Scheduler، `next_run_at`، Timeout/Poll و تنظیمات همه‌ی منابع.
- `GET /api/admin/scheduler/schedules` و `GET /api/admin/scheduler/schedules/{source}` — فهرست/نمایش زمان‌بندی.
- `PATCH /api/admin/scheduler/schedules/{source}` — تغییر `schedule_enabled`, `interval_seconds`, `limit`, `max_days`, `max_pages`, `detail_limit`, `jitter_seconds`, `backoff_base_seconds`, `backoff_max_seconds`, `next_run_at`؛ مقدار نامعتبر ۴۰۰ و منبع ناموجود ۴۰۴.
- `POST /api/admin/scheduler/schedules/{source}/enable` و `/disable` — فعال/غیرفعال‌سازی زمان‌بندی؛ فعال‌سازی `next_run_at` را Due می‌کند و غیرفعال‌سازی آن را `NULL`.
- `POST /api/agent/run` — پارامترهای `limit`, `max_days`, `max_pages`, `detail_limit` را مانند CLI اعتبارسنجی می‌کند (خطا ۴۰۰)، به سقف واقعی Connector محدود می‌کند و اجرا را با Trigger=`api` ثبت می‌کند.
- `GET /api/runs` برای کاربران احراز هویت‌شده حفظ شده و ستون‌های جدید v5 نیز در ردیف‌ها دیده می‌شوند؛ `GET /api/health` عمومی فقط `status, project, database, sources` را برمی‌گرداند و هیچ Lease/Owner/Schedule داخلی را افشا نمی‌کند.

### متغیرهای محیطی فاز ۵

در `.env.example` مستند شده‌اند: `PROJECTX_LEASE_TTL_SECONDS=120`، `PROJECTX_HEARTBEAT_INTERVAL_SECONDS`، `PROJECTX_WORKER_ID`، `PROJECTX_SCHEDULER_ENABLED=0`، `PROJECTX_SCHEDULER_RUN_TIMEOUT_SECONDS=900`، `PROJECTX_SCHEDULER_POLL_SECONDS=5`، `PROJECTX_MONITOR_WINDOW_HOURS=24`، `PROJECTX_MONITOR_STALE_HOURS=24` و `PROJECTX_MONITOR_SLOW_MS=60000`. همه‌ی تست‌های فاز ۵ در `backend/tests/test_phase5_scheduler_lease.py` کاملاً آفلاین روی SQLite موقت اجرا می‌شوند و نه شبکه‌ای درخواست می‌کنند و نه `backend/projectx.db` را باز/تغییر می‌دهند.
