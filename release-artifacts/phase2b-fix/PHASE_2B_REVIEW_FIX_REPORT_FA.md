# گزارش اصلاح بررسی مستقل مرحله ۲-ب — 2026-12-08

وضعیت: **READY FOR REVIEW**. فقط FIX-01 تا FIX-04 دستور بررسی مستقل اجرا شده‌اند. هیچ مدل معاملاتی، وزن، آستانه، UI، collector، DB یا schema تغییر نکرده است. Commit/Push/Merge/Deploy/تغییر شاخه و مرحله ۲-پ انجام نشده است.

## مبنا و بازتولید پیش از اصلاح

ZIP مرجع smart-money-scanner-pro2-phase2b-review.zip با SHA256 `eb18e7d41ab3cbbe43f8208e90c1a1058df8518cd95addc23a24d69a54abc40a` احراز شد. ۲۰۰/۲۰۰ هش فایل بسته و ۱۵۵/۱۵۵ فایل سورس با working tree برابر بودند. branch `level-one-preview` و HEAD `c732274f431edafc14608fdeef24753f0b5d50fb` حفظ شدند. ۱۰۶۷ آزمون پیش از اصلاح روی کپی آفلاین موفق بود. preflight شامل هش سایر فایل‌های محلی نیز بود؛ داده‌های runtime در بسته کپی نشده‌اند.

چهار تست مستقل test_REPRO_FIX01..04 پیش از اصلاح به‌درستی شکست خوردند؛ JUnit با ۴ شکست موردانتظار در validation/reproductions-before.xml موجود است. این شکست‌ها بخشی از baseline ۱۰۶۷ یا نتیجه نهایی نیستند. همان چهار assert پس از اصلاح در مجموعه نهایی موفق شدند.

| ایراد | رفتار بازتولیدشده قبل | نتیجه بعد |
|---|---|---|
| FIX-01 | market با known/observed=AT و receipt=AT+1day، ELIGIBLE | NOT_ELIGIBLE؛ received_at_after_cutoff و knowledge_precedes_receipt |
| FIX-02 | history با known=AT و بدون روز جلسه، ELIGIBLE | UNKNOWN؛ trading_date_missing |
| FIX-03 | FACT actual رسمی با hash معتبر و بدون published_at، VALID | UNKNOWN؛ published_at_missing و دو reason تعارض کیفیت |
| FIX-04 | Identity actual و Alias demo، VERIFIED | PENDING_IDENTITY؛ alias_environment_mismatch |

## FIX-01: زمان دریافت و دسترسی نسخه

_temporal_findings یک مجموعه قواعد مشترک برای point_in_time و validate_temporal است. در Operational، received_at ارائه‌شده پس از cutoff به NOT_ELIGIBLE می‌رسد. known_at پیش از receipt این نسخه بدون مدرک مستقل به UNKNOWN می‌رسد؛ هیچ زمان قبلی ساخته یا جابه‌جا نمی‌شود. این قاعده درباره دسترسی به همین نسخه است؛ effective_at، پایان دوره مالی و HTTP Date مدرک اطلاع قبلی نیستند.

Historical Replay سیاست مستقل خود را حفظ می‌کند: published_at تاریخی، historical_available_at و historical_version_reference صریح لازم است؛ receipt/known کنونی حفظ می‌شوند. نسخه یا زمان دسترسی تاریخی بعد از cutoff رد می‌شود. مدارک صرفاً ارجاع و metadata هستند؛ اصالت بیرونی آن‌ها اثبات نمی‌شود. OP با پارامترهای replay خودکار به Replay تبدیل نمی‌شود. received_at ناموجود همچنان طبق قرارداد اولیه اختیاری است؛ صحت ادعای known_at با این امر اثبات نمی‌شود.

ClockReference، uncertainty، Age، HTTP Date و source_clock.py دست‌نخورده‌اند. اختلاف observed/receipt تصحیح ضمنی نمی‌شود؛ PARTIAL نیز در PIT به ELIGIBLE قطعی ارتقا پیدا نمی‌کند.

## FIX-02: تاریخچه روزانه

TSETMC_HISTORY الزام مستقل trading_date معتبر و شواهد اطلاع نسخه دارد. وجود observed_at به‌تنهایی جای تاریخ جلسه را نمی‌گیرد؛ observed از تاریخ یا receipt تولید نمی‌شود. تاریخ آینده نسبت به روز بازار Asia/Tehran رد می‌شود. جلسه روز جاری، حتی با known/published موجود، بدون قرارداد اثبات تکمیل UNKNOWN باقی می‌ماند؛ ساعت پایان بازار یا تعطیلات حدس زده نشده‌اند.

برای validate_temporal افق روز جلسه به‌ترتیب cutoff صریح، analysis_cutoff و known_at ارائه‌شده است. PIT همیشه cutoff صریح دارد؛ در Replay افق همان cutoff تصمیم است. روز قبلی با metadata کافی مجاز است؛ این به معنی اثبات وقوع جلسه واقعی از روی تاریخ تقویمی نیست. قرارداد داده روزانه و snapshot لحظه‌ای جدا باقی است. تاریخ شمسی و میلادی هم‌ارز و مرز UTC/تهران در تست‌ها کنترل شدند. history.py و DB تاریخچه تغییر نکردند.

## FIX-03: کیفیت میان قراردادها

validate_source و SourceReference.validate کیفیت اعلام‌شده، validate_temporal و محیط را ترکیب می‌کنند. validate_evidence نیز همین نتیجه را با کیفیت خود شاهد، مقدار/واحد، محیط و وضعیت UNCONFIRMED ترکیب می‌کند. منبع ناقص قابل ثبت می‌ماند؛ quality_status در رکورد، اعلام caller است و نتیجه validator کفایت محاسبه‌شده را نشان می‌دهد.

ترکیب محافظه‌کارانه با اولویت INVALID سپس AMBIGUOUS سپس UNKNOWN سپس PARTIAL و در نهایت VALID است؛ همه reasonها مرتب و یکتا حفظ می‌شوند. VALID اعلامی نمی‌تواند انتشار نامعلوم کدال/صندوق/کلان، مشاهده مفقود MARKET/CLIENT_TYPE یا جلسه نامعلوم HISTORY را بپوشاند. NULL با صفر جایگزین نشده و شش طبقه Evidence و CALCULATION lineage حفظ شده‌اند. hash معتبر اثبات اصالت یا جایگزین زمان انتشار نیست.

## FIX-04: محیط هویت و alias

resolve_alias برای هر دو منبع، validate_source و برای جفت آن‌ها سازگاری محیط را بررسی می‌کند. actual+demo، unknown و historical_summary به احراز VERIFIED نمی‌رسند. actual+actual با provenance کامل پذیرفته می‌شود؛ demo+demo فقط هویت مصنوعی همان محیط را نشان می‌دهد، بدون تبدیل به actual.

سیاست شاهد اضافی صریحاً محافظه‌کارانه است: هر شاهد مرتبط، در بازه معتبر و معلوم تا cutoff که محیط/منشأ ناسازگار داشته باشد، حتی در کنار شاهد مستقل سالم، نتیجه را PENDING_IDENTITY می‌کند. شواهد آینده یا خارج از بازه پیش از این بررسی کنار گذاشته می‌شوند. تعارض تعاریف یک reference و دو نامزد همچنان AMBIGUOUS است. هیچ merge، انتخاب اولین رکورد یا نادیده‌گرفتن پنهانی انجام نمی‌شود. permutations ورودی در تست‌ها نتیجه برابر داشتند.

## reason codeهای افزوده

| code | معنا |
|---|---|
| received_at_after_cutoff | دریافت همین نسخه پس از مرز عملیاتی؛ NOT_ELIGIBLE |
| knowledge_precedes_receipt | اطلاع ادعایی قبل از دریافت همین نسخه، بدون اثبات دسترسی قبلی؛ UNKNOWN در Operational |
| trading_date_missing | تاریخ جلسه روزانه وجود ندارد؛ UNKNOWN |
| trading_date_after_cutoff | روز جلسه از روز بازار تهران در افق بررسی جلوتر است؛ NOT_ELIGIBLE/INVALID |
| history_session_completion_unproven | جلسه جاری و نبود قرارداد اثبات تکمیل؛ UNKNOWN |
| history_session_cutoff_missing | افق معتبر برای بررسی روز جلسه موجود نیست؛ UNKNOWN |
| declared_source_quality_conflict | VALID اعلام‌شده با کفایت محاسبه‌شده منبع ناسازگار است |
| declared_evidence_quality_conflict | VALID اعلام‌شده با کفایت نهایی شاهد ناسازگار است |
| alias_environment_mismatch | محیط alias و هویت متفاوت است؛ PENDING_IDENTITY |
| alias_environment_unknown | محیط یکی از شواهد unknown است؛ PENDING_IDENTITY |
| alias_historical_summary_unverified | خلاصه تاریخی مبنای احراز فعلی نیست؛ PENDING_IDENTITY |
| identity_source_provenance_incomplete | کیفیت محاسبه‌شده یکی از منابع هویت کافی نیست؛ PENDING_IDENTITY |
| identity_source_missing | منبع هویت وجود ندارد؛ PENDING_IDENTITY |

## آزمون‌ها و تغییر عمدی تست قبلی

| اجرا | collected/passed | failed | skipped/xfail/xpass | ثانیه |
|---|---:|---:|---:|---:|
| قبل از اصلاح | 1067/1067 | 0 | 0/0/0 | 41.498 |
| بعد از اصلاح | 1118/1118 | 0 | 0/0/0 | 41.806 |
| متمرکز A01/A24 و research | 387/387 | 0 | 0/0/0 | 4.181 |

۵۱ آزمون جدید مصنوعی اضافه شدند؛ هیچ fixture بازار واقعی یا اتصال واقعی استفاده نشد. تست‌های قبلی حذف/skip/xfail نشدند. دو تغییر عمدی فقط در test_research_temporal_phase2b.py هستند:

۱. TIME08/09 قبلاً فقط knowledge_precedes_official_publication انتظار داشت؛ همان metadata اکنون تناقض known/receipt را هم آشکار می‌کند، پس هر دو reason دقیقاً assert می‌شوند.
۲. TIME14/A19 نسخه قدیمی را با known دو روز قبل و receipt امروز می‌ساخت و ELIGIBLE می‌خواست. fixture اصلی اکنون receipt همان دو روز قبل دارد؛ assert نسخه اصلی مجاز و اصلاحیه آینده غیرمجاز حفظ شده است. ناسازگاری receipt قدیمی با تست مستقل FIX-01 و بازتولید قبل/بعد پوشش داده می‌شود.

در ساخت یک fixture جدید boundary، ابتدا observed_at پس از receipt قرار گرفته بود؛ فقط زمان مشاهده مصنوعی دو میکروثانیه زودتر تنظیم شد تا آزمون واقعاً مرز receipt را بسنجد. شرط expected و validator ضعیف نشدند.

۲۴/۲۴ خروجی تحلیلی A01، ورودی golden و تب‌های ۳/۱۱ با reference برابرند. هر ۱۳۷ فایل نسخه نهایی ۲-الف و ۱۶ هش حساس بدون تغییرند؛ public_export.py و FIX-01..03 مرحله ۲-الف نیز بدون تغییرند. A24 شامل منع HTTP، Telegram و subprocess collector موفق است. تمام اجراهای Python با همان sitecustomize شبکه‌مسدود انجام شدند؛ smoke HTTP/DNS/UDP/connect/connect_ex نیز موفق است.

## فایل‌های تغییرکرده نسبت به بسته اولیه ۲-ب

- `docs/PHASE_2B_IMPLEMENTATION_REPORT_FA.md`
- `docs/PHASE_2B_VALIDATION.json`
- `docs/RESEARCH_DATA_CONTRACTS_FA.md`
- `research/temporal.py`
- `research/provenance.py`
- `research/evidence.py`
- `research/identity.py`
- `tests/test_research_temporal_phase2b.py`

افزوده‌ها:

- `docs/PHASE_2B_REVIEW_FIX_REPORT_FA.md`
- `tests/test_research_review_fix_phase2b.py`

سورس بسته جدید ۱۵۷ فایل است. نسبت به مرحله اولیه ۲-ب: ۸ فایل اصلاح‌شده، ۲ فایل جدید، صفر حذف. نسبت به نسخه نهایی ۲-الف: ۲۰ افزوده و صفر تغییر فایل قبلی. فهرست before/after hash در JSON، manifestهای rollback و SHA256SUMS بسته است؛ هش خود JSON به‌صورت بیرونی ثبت شده تا self-reference ایجاد نشود.

## دو مسیر Rollback

وضعیت: **PASS**. rollback_review_fix فقط اصلاح جدید را به سورس دقیق ۱۵۵ فایل و ۱۰۶۷ تست برمی‌گرداند. rollback_phase2b به‌روزشده کل مرحله را به ۱۳۷ فایل نهایی ۲-الف و ۹۳۵ تست برمی‌گرداند. پشتیبان/manifest اولیه ۲-ب در rollback_phase2b_initial و پشتیبان اولیه ۲-الف در rollback_phase2a بدون تغییر نگهداری می‌شوند.

Dry Run، apply واقعی روی کپی، کنترل hash، حفظ فایل غیرمرتبط، امتناع در برابر تغییر کاربر/فایل frozen، traversal و symlink در تست‌های مستقل پوشش داده شدند. هیچ rollback روی working tree اصلی اعمال نشد؛ بانک اصلی باز یا تغییر نکرد. manifest تمام فایل‌ها را پیش از نوشتن بررسی می‌کند؛ حفاظت تراکنشی در برابر قطع نوشتن یا ویرایش هم‌زمان ادعا نشده است. JUnitهای rollback-2b.xml و rollback-2a.xml و rollback-safety.xml در validation هستند.

## ICU و Windows

ICU نصب‌شده Linux: libicui18n.so.76، runtime دقیق 76.1.0.0، تقویم Persian strict با UCalendar عمومی. چهار بردار معتبر و کبیسه نامعتبر روی این نسخه موفق بودند. find_library('icui18n') و APIهای unsuffixed یا suffix استخراج‌شده لازم‌اند. DLLهای متداول Windows مثل icuinNN.dll ممکن است با کشف فعلی پیدا نشوند. عدم وجود کتابخانه/API خطای کنترل‌شده دارد؛ تغییری در loader یا dependency انجام نشده است.

conversion_method فقط major ABI را ثبت می‌کند؛ تست drift نسخه metadata شبیه‌سازی شده و رد می‌شود، اما minor/patch همان major را پوشش کامل نمی‌دهد. نسخه واقعی دیگر ICU و Windows واقعی **NOT TESTED** هستند. الگوریتم تقویم حدسی، نصب یا دانلود dependency انجام نشده است. پیشنهاد جدا برای آینده: abstraction تقویم، کشف Windows و pin نسخه کامل با goldenهای تقویمی؛ این پیشنهاد در این نوبت اجرا نشده است.

Smoke Test آفلاین از ریشه ZIP در PowerShell:

```powershell
python .\validation\calendar_smoke.py --project .\smart-money-scanner-pro2
$LASTEXITCODE
```

خروج ۰=PASS، ۲=نبود dependency/API، ۱=اختلاف آزمون. این دستور DB/شبکه ندارد و چیزی نصب نمی‌کند. خروجی Linux در validation/calendar-smoke-linux.json و نسخه دقیق در icu-runtime.json است.

## محدودیت و توقف

مدارک caller تصدیق اصالت نیستند؛ روز جلسه جاری بدون قرارداد پایان جلسه UNKNOWN می‌ماند. دریافت ناموجود همچنان اختیاری است و known_at نیازمند provenance واقعی در لایه آینده است. repository/migration/C04، DB versioning، احراز واقعی seed، NAV و تصمیم F/T/M پیاده نشده‌اند. Windows و نسخه دیگر ICU آزموده نشده‌اند. هیچ مدل، فایل عملیاتی یا source_clock تغییر نکرده است. نتیجه: **READY FOR REVIEW**؛ پس از بسته‌بندی متوقف می‌شویم.
