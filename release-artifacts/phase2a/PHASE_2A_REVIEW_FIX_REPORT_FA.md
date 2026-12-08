# گزارش اصلاح بررسی مستقل مرحله ۲-الف

وضعیت: **READY FOR REVIEW**. تاریخ: ۲۰۲۶-۱۲-۰۸، Asia/Tehran. فقط FIX-01 و FIX-02 در همان working tree؛ نه مرحله۲-ب، نه تغییر مدل و بانک، نه commit/push/deploy و نه انتشار واقعی داده. HEAD/branch همان c732274f431edafc14608fdeef24753f0b5d50fb / level-one-preview است.

## علت و بازتولید پیش از تغییر

در کپی دست‌نخورده، Export کاملاً خالی با زمان/هش معتبر FRESH شد؛ رکورد مصنوعی با smart_score=-500 نیز FRESH شد. validate_export قبلاً ساعت manifest را بدون الزام وجود شواهد جاری می‌سنجید؛ اعتبارسنج عددی فقط type/finite بود و محدوده معنایی score را کنترل نمی‌کرد. شواهد بازتولید JSON در validation بسته آمده‌اند.

## FIX-01

validate_export امضای قبلی (status,stale) را حفظ می‌کند. فایل خالی یا مجموعه‌های خالی/فقط رویداد و سیگنال تاریخی در محیط actual اکنون NO DATA بازار هستند؛ داده تاریخی حذف نمی‌شود. حداقل یک stock/sector با ساعت مشاهده و مقدار عددی مالی، یا episode فعال دارای مشاهده و شواهد مالی لازم است. نبود مجموعه اختیاری مانع پذیرش پوشش جزئی نیست. ردیف‌های قدیمی جریان جاری STALE باقی می‌مانند؛ تاریخچه رویداد به‌تنهایی جریان جاری محسوب نمی‌شود.

PublicData دو فیلد file_fresh و market_data_present دارد؛ اولی از generated_at و دومی از شواهد محاسبه می‌شود. صفحه عمومی هر دو را جدا نمایش می‌دهد. فایل تازه می‌تواند NO DATA یا STALE بازار باشد. DEMO و UNKNOWN SOURCE معنای مستقل دارند. fallback فایل خراب از داده معتبر قبلی فقط حالت تاریخی/STALE یا NO DATA و برچسب fallback دارد؛ اینترنت و داده ساختگی ایجاد نمی‌شود.

## FIX-02 و قرارداد واقعی legacy

analyzer.py امتیاز heuristic-v1 و entry_quality.py امتیاز زمینه را در دامنه۰..۱۰۰ تولید می‌کنند. قیمت‌های موجود معتبر باید مثبت باشند؛ spread صفر مجاز است و با قیمت یکی نشده. حجم، تعداد، سرانه، قدرت و نسبت‌های حجم/ظرفیت غیرمنفی‌اند؛ current_trade_count شمارش صحیح است اما average_trade_count_30d میانگین اعشاری می‌تواند باشد. ownership shareهای خرید/فروش حقیقی/حقوقی طبق level_one.py نسبت حجم همان طرف به کل و در۰..۱ هستند.

نسبت قدرت/حجم، مشارکت و پوشش ask می‌تواند بالاتر از۱ باشد؛ سقف حدسی اضافه نشد. net flows و net_volume و inflow_turnover/market_cap/free_float ratios و net_turnover_ratio و تغییر قدرت و بازده/درصدها signed باقی می‌مانند؛ بازده بیشتر از۱۰۰٪ هم ممنوع نشده است. درصدهای تغییر با ownership سهم اشتباه نشده‌اند. NULL همچنان None است، NaN/Infinity و نوع نامعتبر جداگانه رد می‌شوند. هیچ مقدار invalid clamp یا تبدیل به صفر نمی‌شود. خطاها فقط کدهای ثابت مانند score_out_of_range، price_not_positive، negative_nonnegative_metric و ownership_share_out_of_range هستند و مقدار ورودی/اطلاعات حساس را چاپ نمی‌کنند.

## آزمون‌ها

Baseline قبل اصلاح: 870 collected، 870 passed، صفر failed/skipped/xfailed، 40.19s.

اجرای نهایی: 909 collected، 909 passed، 0 failed، 0 skipped، صفر xfailed، 40.51s.

همه تست‌ها در کپی، با sitecustomize شبکه‌مسدود (INET/INET6/connect_ex/DNS بیرونی/UDP)، بدون API و Telegram واقعی اجرا شدند. A01 با ۲۴ هش خروجی و ورودی و UI قبلی پاس شد؛ فایل golden و harness بدون تغییرند. A24 و guardهای public همچنان پاس هستند. ورودی‌های تست تازگی که قبلاً payload خالی داشتند، اکنون یک رکورد مالی مصنوعی مشخص دارند؛ تست خالی مستقل با توقع NO DATA اضافه شد. assert قبلی «stock خالی ولی FRESH» با بررسی رکورد جاری واقعیِ fixture جایگزین شد؛ هیچ شرط امنیتی یا تست رگرسیون ضعیف نشد.

تست‌های جدید: خالی/مجموعه خالی/فقط تاریخچه، پوشش جزئی، scoreهای -500/-1/0/100/101، entry خارج دامنه، قیمت/حجم/تعداد/قدرت منفی، نسبت مالکیت، جریان و بازده منفی معتبر، نسبت معتبر بزرگ‌تر از۱ و بازده۱۵۰٪، NULL، NaN/Infinity، فایل خراب/fallback، DEMO/UNKNOWN مستقل، و نبود دسترسی شبکه عمومی.

## فایل‌های اصلاح‌شده/جدید

- public_export.py
- cloud_app.py
- tests/public_export_helpers.py
- tests/test_public_export_contract.py
- tests/test_public_export_review_fix.py
- docs/PHASE_2A_IMPLEMENTATION_REPORT_FA.md
- docs/PHASE_2A_VALIDATION.json
- docs/PHASE_2A_REVIEW_FIX_REPORT_FA.md

هیچ فایل مدل، وزن، آستانه، migration، بانک یا policy محلی تغییر نکرده است؛ hash تمام فایل‌های حساس نسبت به قبل اصلاح یکسان است.

## Rollback و بسته

پوشه قبلی /workspace/phase2a-review/rollback و ZIP اولیه دست‌نخورده‌اند. بسته جدید rollback همان originals پیش از مرحله۲-الف را حفظ و applied hashها را با فایل‌های جدید هماهنگ می‌کند؛ دو فایل جدید نیز در manifest اضافه می‌شوند. بنابراین همچنان به قبل از کل مرحله۲-الف برمی‌گردد. before_review_fix نیز پشتیبان تکمیلی فایل‌های قبل از این اصلاح را نگه می‌دارد. hash همه targetها قبل از هر نوشتن بررسی می‌شود؛ فایل user-edited موجب امتناع کامل و بدون نوشتن می‌شود. تست rollback فقط روی کپی انجام شده است، نه پروژه اصلی.

## محدودیت‌ها و توقف

اعتبار semantic جای احراز ناشر/کیفیت منبع یا ارزیابی سودآوری را نمی‌گیرد. hash امضا نیست. Freshness۹۰ثانیه و جلسه طبق قرارداد قبلی است؛ نوع‌ها/معنای مدل اصلاح نشده‌اند. Windows واقعی و دریافت بازار NOT TESTED؛ streamlit در محیط ما موجود بود و تست رابط کامل اجرا شد. این بسته جدید فقط Review محلی است؛ Release قبلی روی گیت‌هاب جایگزین نشده و هیچ commit/push/deploy انجام نشد. اینجا پایان اصلاح دو ایراد است؛ مرحله۲-ب شروع نشده است.
