# راهنمای AppCarwash در VS Code

از بخش ۹، [AGENTS.md](AGENTS.md) مرجع روند چهارمرحله‌ای، مجوزها و قواعد امنیتی است. [STATE.md](STATE.md) وضعیت و شواهد پروژه را نگه می‌دارد. مثال‌های این راهنما مجوز اجرا نیستند.

## شروع یا ادامهٔ کار

ریشهٔ پروژه را در VS Code باز کن؛ `AGENTS.md`، `STATE.md`، `.agents` و `reference` باید کنار هم باشند. هنگام استخراج نسخهٔ تازه، پوشه‌ای خالی انتخاب کن. از افزونه‌های Python مایکروسافت و Codex یا ترمینال Codex استفاده کن. برای بازیابی وضعیت، این پیام را در چت بفرست:

```text
Read AGENTS.md and the relevant STATE.md entries. Check the working tree,
index and untracked files. Report the current section, next authorized
step and blockers briefly in Persian. Stay read-only for this assessment.
```

برای طرح یکپارچهٔ بخش از `appcarwash-slice` و برای بازبینی و پذیرش از `appcarwash-check` استفاده کن. اگر در دسترس نبودند، فایل `SKILL.md` مربوط را در `.agents/skills/` بخوان. نصب سراسری لازم نیست.

## محیط محلی ویندوز

پروژه از Python، Django 5.2 LTS، قالب‌های سمت سرور، CSS، JavaScript محدود و PostgreSQL با psycopg 3 استفاده می‌کند. نسخه‌های سازگار را حفظ کن. در PWA فقط دارایی‌های عمومی رابط را برای استفادهٔ آفلاین ذخیره کن.

در صورت نیاز، ابزارها را در PowerShell بررسی کن:

```powershell
py -0p
python --version
.\.venv\Scripts\python.exe --version
psql --version
git --version
```

* نبودن `py` به‌تنهایی نبودن Python را ثابت نمی‌کند. در VS Code از `Python: Select Interpreter` برای انتخاب مفسر موجود `.venv` استفاده کن. اجرای مستقیم آن نیازی به تغییر سیاست PowerShell ندارد. فقط برای محیط تازه و در محدودهٔ مجاز، با مفسر سازگار انتخاب‌شده از `python -m venv .venv` استفاده کن.
* نسخهٔ `psql` فقط وضعیت ابزار را نشان می‌دهد. در صورت خطای مسیر، SQL Shell و پوشهٔ `bin` را بررسی کن. پایگاه را دوباره نساز. نبود Git را جداگانه گزارش کن؛ بررسی‌های مستقل از آن را ادامه بده.
* منابع رسمی: [Python](https://www.python.org/downloads/)، [PostgreSQL](https://www.postgresql.org/download/windows/)، [VS Code](https://code.visualstudio.com/)، [Git](https://git-scm.com/downloads).

## پایگاه داده و پیش‌نمایش

در محدودهٔ مجاز طبق `AGENTS.md`، مقصد و نقش را پیش از عملیات بررسی کن. نمونهٔ بررسی اتصال محلی:

```powershell
psql -h 127.0.0.1 -p 5454 -U appcarwash_app -d appcarwash_dev -c "SELECT current_database(), current_user, inet_server_port();"
```

* نقش اجرا `appcarwash_app` و نقش مهاجرت `appcarwash_migrator` است. آزمون خودکار فقط روی پایگاه و نقش ایزولهٔ `appcarwash_test` انجام می‌شود. از `postgres` برای Django استفاده نکن.
* شناسهٔ داخلی کاربر ثابت است. شمارهٔ موبایل می‌تواند تغییر کند. نقش و مجوز را در محدودهٔ کارواش مجاز بررسی کن.
* از احراز هویت امن محلی استفاده کن. رمز را فقط در اعلان امن وارد کن. اسرار، توکن دعوت و شمارهٔ واقعی را در چت، گزارش یا Git قرار نده.
* برای پیش‌نمایش محلی از راه‌انداز موجود با کلید پایدار DPAPI استفاده کن. اگر راه‌انداز یا کلید در دسترس نیست، مشکل را گزارش کن و کلید را جایگزین نکن.

```powershell
powershell.exe -NoProfile -File "$env:LOCALAPPDATA\AppCarwash\Start-Preview.ps1"
```

## پیش‌نمایش ایزولهٔ پذیرش

پایگاه `appcarwash_acceptance` و نقش‌های آن فقط برای پذیرش محلی هستند. دستور `Provision` را یک‌بار در ترمینال محلی اجرا کنید و رمز مدیر PostgreSQL را در اعلان مخفی وارد کنید. رمزهای نقش‌ها و کلیدهای پذیرش در DPAPI حساب ویندوز ذخیره می‌شوند. پس از هر تغییر طرحواره، `Migrate` را دوباره اجرا کنید.

```powershell
powershell.exe -NoProfile -File .\scripts\acceptance\preview.ps1 -Action Provision
powershell.exe -NoProfile -File .\scripts\acceptance\preview.ps1 -Action Migrate
powershell.exe -NoProfile -File .\scripts\acceptance\preview.ps1 -Action Seed
powershell.exe -NoProfile -File .\scripts\acceptance\preview.ps1 -Action Serve
node .\scripts\acceptance\browser.cjs survey
```

آدرس پذیرش `http://127.0.0.1:8001/` است. اجرای مجدد `Seed` دادهٔ پایهٔ نظرسنجی را حفظ می‌کند. برای مرورگر از Playwright موجود استفاده کنید. اگر Node آن را پیدا نمی‌کند، `APPCARWASH_PLAYWRIGHT` را به مسیر بستهٔ موجود و در صورت نیاز `APPCARWASH_CHROMIUM` را به مسیر فایل اجرایی Chromium تنظیم کنید. آزمون کامل بک‌اند را روی پایگاه پذیرش اجرا نکنید.

## پذیرش دستی

در [پیش‌نمایش ایزولهٔ پذیرش](http://127.0.0.1:8001/) با حساب‌های آزمایشی تعیین‌شده، چک‌لیست بخش را طبق `AGENTS.md` اجرا کن. فقط اگر UI-032 مستقیماً تحت تأثیر تغییر است، نمایش فارسی و RTL، خوانایی شماره، مخفی بودن منو پیش از ورود، یکسان‌سازی ارقام فارسی و انگلیسی و رد شمارهٔ کوتاه یا با پیش‌شمارهٔ 08 را بررسی کن. کد محلی پیامک واقعی ارسال نمی‌کند و مالکیت موبایل را اثبات نمی‌کند.

نتیجه را با شناسهٔ نسخه و PASS یا FAIL اعلام کن. در صورت خطا، گام، انتظار و نتیجهٔ واقعی را بنویس. پذیرش دستی و مجوز انتشار طبق `AGENTS.md` مستقل‌اند.

[محیط Python در VS Code](https://code.visualstudio.com/docs/python/environments) · [پایگاه داده در Django](https://docs.djangoproject.com/en/5.2/ref/databases/) · [مدل کاربر](https://docs.djangoproject.com/en/5.2/topics/auth/customizing/) · [psql](https://www.postgresql.org/docs/current/app-psql.html)

برای ارزیابی ظاهر و واکنش‌گرایی، قواعد تطابق با مرجع در AGENTS.md را جداگانه بررسی کنید.
