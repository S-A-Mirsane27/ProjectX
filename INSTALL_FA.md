# راهنمای جایگزینی و اجرای ProjectX (رابط کاربری جدید)

این راهنما برای **Windows 11** و **کاربر مبتدی** نوشته شده است. مسیر پروژه‌ی فعلی شما: `D:\ProjectX_release`

> **قول مهم:** بسته‌ی ZIP عمداً شامل `.env`، دیتابیس (`projectx.db`)، `node_modules` و `.venv` **نیست**. پس وقتی فایل‌های جدید را روی پروژه‌ی قبلی کپی می‌کنید، حساب‌ها، فرصت‌ها، ذخیره‌ها و تنظیمات شما دست‌نخورده می‌مانند.

---

## قدم ۰ — آنچه از قبل باید داشته باشید

همان چیزهایی که برای اجرای فعلی پروژه نصب کرده‌اید: Node.js و Python. **نیازی به نصب چیز جدیدی نیست** (وابستگی تازه‌ای اضافه نشده است).

## قدم ۱ — بستن برنامه‌ی در حال اجرا

اگر پروژه در حال اجراست، در هر دو پنجره‌ی ترمینال (Backend و Frontend) کلیدهای `Ctrl + C` را بزنید و ترمینال‌ها را ببندید.

## قدم ۲ — بکاپ گرفتن (حتماً)

1. در File Explorer به `D:\` بروید.
2. روی پوشه‌ی `ProjectX_release` راست‌کلیک کنید ← **Copy**.
3. در فضای خالی `D:\` راست‌کلیک کنید ← **Paste**.
4. پوشه‌ی کپی‌شده را **Rename** کنید به: `ProjectX_release_BACKUP_قبل_از_UI_جدید`

(کپی `node_modules` ممکن است چند دقیقه طول بکشد؛ صبر کنید.)

> **حداقل بکاپ ضروری** اگر فضای دیسک کم است: فقط این‌ها را جایی امن کپی کنید:
> - `D:\ProjectX_release\.env`
> - `D:\ProjectX_release\backend\projectx.db` (اگر کنارش فایل‌هایی با پسوند `-wal` و `-shm` بود، آن‌ها را هم)
> - پوشه‌های `src` و `backend` و فایل `index.html`

## قدم ۳ — استخراج ZIP جدید

1. فایل `ProjectX_UI_Redesign_Final.zip` را در `D:\` بگذارید.
2. راست‌کلیک ← **Extract All…** ← مسیر را بگذارید `D:\ProjectX_UI_new` ← **Extract**.
3. داخل `D:\ProjectX_UI_new` پوشه‌ای به نام `ProjectX_release` پیدا می‌کنید.

## قدم ۴ — جایگزینی فایل‌ها (کنترل‌شده)

**روش ساده با File Explorer (پیشنهادی):**

1. وارد `D:\ProjectX_UI_new\ProjectX_release` شوید.
2. با `Ctrl + A` همه‌ی فایل‌ها و پوشه‌ها را انتخاب و `Ctrl + C` بزنید.
3. وارد `D:\ProjectX_release` شوید و `Ctrl + V` بزنید.
4. وقتی ویندوز پرسید، **Replace the files in the destination** (جایگزینی فایل‌ها در مقصد) را انتخاب کنید.

**روش جایگزین با PowerShell** (اختیاری):

```powershell
robocopy "D:\ProjectX_UI_new\ProjectX_release" "D:\ProjectX_release" /E
```

(این دستور هیچ فایلی را در مقصد پاک نمی‌کند؛ فقط فایل‌های جدید یا تغییرکرده را کپی می‌کند.)

### فایل‌ها و پوشه‌هایی که نباید حذف کنید

| مورد | چرا مهم است |
|---|---|
| `D:\ProjectX_release\.env` | تنظیمات و ایمیل مدیر شما |
| `D:\ProjectX_release\backend\projectx.db` (و `-wal` / `-shm`) | تمام کاربران، فرصت‌ها و ذخیره‌ها |
| `D:\ProjectX_release\backend\.venv` | محیط Python شما |
| `D:\ProjectX_release\node_modules` | بسته‌های Node شما |
| پوشه‌ی بکاپ | برای برگشت اضطراری |

### فایل‌های قدیمی که می‌توانید (اختیاری) پاک کنید

این‌ها دیگر استفاده نمی‌شوند و وجودشان ضرری ندارد: `src\assets\hero.png`، `src\assets\react.svg`، `src\assets\vite.svg`، `public\icons.svg`، `public\favicon.svg`.

## قدم ۵ — اجرای Backend

یک پنجره‌ی **PowerShell** باز کنید (منوی Start ← تایپ `PowerShell`) و بزنید:

```powershell
cd D:\ProjectX_release\backend
.\.venv\Scripts\Activate.ps1
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

- اگر خطای «running scripts is disabled» دیدید، یک بار این را بزنید و دوباره `Activate.ps1` را اجرا کنید:
  `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`
- پیام موفقیت: `Application startup complete`
- **این پنجره را باز نگه دارید.**

## قدم ۶ — اجرای Frontend

یک پنجره‌ی **PowerShell دوم** باز کنید:

```powershell
cd D:\ProjectX_release
npm run dev
```

(نیازی به `npm install` نیست. فقط اگر خطای «module not found» دیدید، یک بار `npm install` بزنید و دوباره `npm run dev`.)

## قدم ۷ — آدرس سایت

مرورگر را باز کنید و بروید به:

**http://localhost:5173**

یک بار `Ctrl + F5` بزنید تا کش مرورگر کاملاً تازه شود. (اگر ورود قبلی شما نپرید، دوباره وارد شوید؛ داده‌ها از بین نرفته‌اند.)

## قدم ۸ — تست نهایی (چند دقیقه)

- [ ] لوگوی شما در بالا-راست دیده می‌شود و با کلیک روی آن به صفحه‌ی اصلی می‌روید.
- [ ] با حساب قبلی وارد شوید (و/یا یک حساب تازه بسازید).
- [ ] در «پروفایل» مهارت‌هایتان را ببینید/ویرایش و ذخیره کنید.
- [ ] در صفحه‌ی خانه «فرصت‌های پیشنهادی برای شما» با ۱۵ کارت نمایش داده می‌شود؛ «نمایش بیشتر» ۱۵ تای دیگر اضافه می‌کند.
- [ ] روی ستاره‌ی یک کارت بزنید ← ستاره رنگی شود؛ صفحه را Refresh کنید ← هنوز رنگی باشد؛ از ستاره‌ی بالای صفحه (ذخیره‌ها) فهرست آن را ببینید.
- [ ] در کادر جست‌وجوی بالا (مثلاً «وردپرس») جست‌وجو کنید؛ فیلتر منبع و مرتب‌سازی را امتحان کنید.
- [ ] منوی سمت راست را با دکمه‌ی کوچک بالای آن ببندید و باز کنید.
- [ ] (با حساب مدیر) از منو وارد «مدیریت» شوید. (با حساب عادی، این گزینه نباید دیده شود.)
- [ ] سایت را در موبایل (یا با کوچک کردن پنجره مرورگر) ببینید.

**اگر چیزی درست کار نکرد:** بخش «مشکلات رایج» را ببینید یا به نسخه‌ی بکاپ برگردید.

---

## برگشت به نسخه‌ی قبلی (اگر لازم شد)

1. هر دو ترمینال را با `Ctrl + C` ببندید.
2. پوشه‌ی `D:\ProjectX_release` را حذف کنید (یا Rename به `..._NEW`).
3. پوشه‌ی بکاپ را به `ProjectX_release` برگردانید.

---

## مشکلات رایج

| علامت | راه‌حل |
|---|---|
| بالای صفحه نوار قرمز «اتصال به سرور Backend برقرار نشد» | پنجره‌ی Backend (قدم ۵) بسته شده یا اجرا نشده؛ دوباره اجرا کنید و «تلاش دوباره» بزنید. |
| `address already in use` در Backend | برنامه از قبل اجراست یا پورت ۸۰۰۰ اشغال است؛ ترمینال‌های قدیمی را ببندید. |
| صفحه‌ی سفید | کلیدهای `Ctrl + F5`؛ در ترمینال Frontend خطای قرمز را بررسی کنید. |
| تصویر کارت‌ها نمی‌آید | مطمئن شوید پوشه‌ی `public\images\categories` کپی شده باشد (باید ۳۷ فایل داشته باشد). |
| ورود قبلی کار نکرد | با همان ایمیل دوباره وارد شوید؛ اگر حساب شما رمز محلی ندارد، «ورود با گوگل» یا ثبت‌نام/تعیین رمز طبق README. |
| پنل مدیریت دیده نمی‌شود | مطمئن شوید حساب مدیر در دیتابیس نقش `admin` دارد. برای مدیر اولیه، `PROJECTX_ADMIN_USER_ID` را برابر شناسه‌ی عددی همان حساب در `.env` بگذارید (فقط وقتی هیچ مدیری وجود ندارد) و Backend را دوباره اجرا کنید. |

---

## راهنمای سفارشی‌سازی (برای بعداً)

### تغییر رنگ‌ها
بالای فایل `src\index.css` همه‌ی رنگ‌ها به شکل `--c-primary`، `--c-action` و… تعریف شده‌اند؛ فقط همان‌ها را عوض کنید.

### جایگزین کردن تصاویر دسته‌بندی‌ها
تصاویر در `public\images\categories` هستند و **نام فایل = شناسه‌ی دسته**. برای جایگزینی، فایل جدید را با **همان نام** کپی کنید (پیشنهاد: نسبت ۱۶:۹، مثلاً ۹۶۰×۵۴۰ پیکسل، بدون نوشته روی تصویر).

- ۲۴ دسته با فرمت `.webp`: `wordpress`، `react`، `web_development`، `mobile_app`، `ui_ux`، `graphic_design`، `ecommerce`، `digital_marketing`، `seo`، `content_writing`، `translation`، `video_editing`، `3d_modeling`، `architecture_interior`، `photography`، `audio_podcast`، `network_security`، `hosting_cloud`، `data_analytics`، `artificial_intelligence`، `gaming`، `education`، `legal_consulting`، `finance_accounting`
- ۱۲ دسته با فرمت `.svg` (چون تصویر اولیه‌ی شما ناقص بود): `art_creativity`، `customer_support`، `fitness_sports`، `industrial_manufacturing`، `medical_wellness`، `messaging_projects`، `office_documents`، `real_estate`، `restaurant_cooking`، `startup_business`، `tech_equipment`، `travel_tourism`
- `generic.svg`: تصویر عمومی

اگر برای یکی از ۱۲ دسته‌ی SVG تصویر `.webp` ساختید، نام آن را از فهرست `SVG_IMAGES` در `src\lib\taxonomy.js` حذف کنید.

### دسته‌بندی خودکار
کلمات کلیدی هر دسته در `backend\categories.py` هستند (قالب `"عبارت:وزن"`). برای بهتر شدن تشخیص، عبارت‌ها را آنجا اضافه یا اصلاح کنید؛ نیازی به تغییر دیتابیس نیست.

### فعال کردن ورود با گوگل
مثل قبل: `VITE_GOOGLE_CLIENT_ID` و `GOOGLE_CLIENT_ID` را در `.env` پر کنید و هر دو سرور را دوباره اجرا کنید.
