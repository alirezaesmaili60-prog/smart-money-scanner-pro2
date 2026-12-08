# گزارش پیاده‌سازی مرحله ۲-الف — smart-money-scanner-pro2

تاریخ تکمیل: ۲۰۲۶-۱۲-۰۸، مرجع کاربر Asia/Tehran. مبنا: ممیزی ۲۰۲۶-۱۲-۰۷. وضعیت: **READY FOR REVIEW** برای معیارهای آفلاین؛ آزمون عملی Windows و دریافت واقعی بازار **NOT TESTED**.

## ۱. نتیجه و محدوده

مسیر عمومی به reader فایل منتخب تبدیل شد؛ collector، subprocess و fallback شبکه حذف شدند. شواهد اسکنر از قرارداد تصمیم پژوهشی جدا شد. هیچ موتور F/T/M یا تصمیم K، collector کدال/صندوق، بانک پژوهشی، migration یا انتشار اجرا نشده است. تمام تغییرات برای Review در working tree هستند؛ نه commit، نه push، نه merge/deploy و نه سفارش/هشدار واقعی.

## ۲. نسخه و Preflight

مخزن `/workspace/smart-money-scanner-pro2`؛ شاخه اولیه و نهایی `level-one-preview`؛ HEAD اولیه و نهایی `c732274f431edafc14608fdeef24753f0b5d50fb`. اختلاف tracked با مبنای ممیزی قبل از شروع صفر بود؛ تنها untracked همان `integration_audit.md` بود و دست‌نخورده حفظ شد. هیچ reset/clean/stash/checkout/rebase انجام نشد.

Python موجود 3.12.14، وابستگی‌های نصب‌شده ۵۲ بسته؛ نصب یا ارتقای وابستگی انجام نشد. نسخه‌های اصلی مطابق requirements: httpx 0.28.1، SQLAlchemy 2.0.36، Streamlit 1.41.1، filelock 3.16.1، pytest 8.3.4، tzdata 2025.2. محیط Native Windows/Python3.11 در این اجرا در دسترس نبود.

بانک موجود فقط دو فایل demo در `.runtime/public_cloud/demo` بود؛ بانک واقعی Windows، داده واقعی بازار/کدال و NAV در دسترس نبودند. هیچ متغیر محرمانه یا ردیف شخصی در گزارش dump نشده است. منابع عملیاتی دیگر با قرارداد فعلی: `data/history.sqlite3`، `data/history_raw`، `data/volume_history`، `data/snapshots/live|demo`؛ این فایل‌های واقعی در این محیط ساخته/دریافت نشدند.

## ۳. منابع بررسی‌شده

دستور کامل ارسالی Phase2A، integration_audit.md، ZIP/پوشه RC1 شامل SKILL/CODEX_TASK، V5.1 و integration/data-contract، README و docs/FEATURE_AUDIT_FA.csv و راهنماهای Windows/Live/History/Cloud و کد/تست‌های مرتبط بررسی شدند. منابع کامل V5.1 در ممیزی همین گفتگو خوانده شده بودند و همان بسته بدون تغییر بازاستفاده شد. SHA256 بسته برابر `49c1002b307881df20ae59d98f271ee69bd478070cdecb6284aa4677fd10c71d` است. شاخه تاریخی local-screener مبنا قرار نگرفت. baseline بازگشت‌پذیر تمام ۱۱۷ فایل tracked و hash همه ۱۲۶ فایل موجودِ خارج از cache/venv/git قبل از تغییر در scratch ثبت شد.

## ۴. معماری قبل و بعد

قبل: cloud_app → shared_cloud_engine → touch → Popen cloud_worker → run_engine(public_cloud=True) → دریافت بازار و DB ابری؛ restart پس از خروج worker.

بعد: cloud_app → نقش PUBLIC_READER → CloudEngine.read → PublicExportReader → JSON allowlisted → rendererهای همان سه/یازده تب. Engine اسم سازگار قدیمی است و هیچ engine واقعی شروع نمی‌کند. Worker مستقیم با exit=2 پیش از import app/DB/HTTP متوقف می‌شود. `cloud_settings` صرفاً profile بی‌اثر برای display/تست‌های reader قدیمی مانده؛ مسیر عمومی هیچ DB را باز یا ایجاد نمی‌کند.

محلی: START_WINDOWS → app.py --live --ack-local + dashboard.py همان مسیر سابق است. guard فقط قابلیت دریافت/اجرای موتور را در نقش‌های reader مسدود می‌کند. مدل‌ها و داده ذخیره‌شده تغییر نکرده‌اند.

## ۵. فهرست تغییرات و دلیل

| فایل | وضعیت | دلیل و ارتباط با ممیزی |
| --- | --- | --- |
| HISTORY_WINDOWS.md | modified | روشن‌کردن حفظ تاریخچه محلی و منع دریافت عمومی |
| LIVE_WINDOWS.md | modified | روشن‌کردن تأیید محلی و حدود تضمین دستگاه |
| README.md | modified | اصلاح توصیف collector ابری و پیوند راهنما؛ دریافت محلی حفظ شد |
| WINDOWS_LAUNCHER.md | modified | حفظ راه‌انداز و تفکیک reader عمومی |
| alert.py | modified | guard ارسال بیرونی؛ قوانین هشدار، retry و outbox ثابت |
| app.py | modified | guard قبل از lock/DB/کلاینت؛ public_cloud حتی demo رد؛ پیام CLI روشن‌تر |
| cloud_app.py | modified | شروع collector حذف؛ reader/metadata/stale و همان تب‌ها |
| cloud_runtime.py | modified | حذف subprocess/restart/engine lock؛ reader محدود و تنظیمات ناسازگار fail-closed |
| cloud_worker.py | modified | ورودی worker قدیمی با exit=2 قبل از app/DB/HTTP متوقف می‌شود |
| diagnose_live.py | modified | guard پیش از تشخیص سیستم و HTTP |
| docs/FREE_CLOUD_FA.md | modified | راهنمای reader، Export، وضعیت‌ها، محدودیت فیزیکی دستگاه و نبود انتشار |
| docs/PHASE_2A_IMPLEMENTATION_REPORT_FA.md | created | گزارش انسانی الزامی مرحله |
| docs/PHASE_2A_VALIDATION.json | created | گزارش ماشینی الزامی مرحله |
| enrichment.py | modified | guard قبل از کلاینت و درخواست هویت/وضعیت |
| fetcher.py | modified | guard قبل از ساخت کلاینت و درخواست MarketWatch/ClientType |
| history.py | modified | guard کلاینت/درخواست daily API؛ HistoryStore/upsert ثابت |
| launcher.py | modified | guard قبل از نوشتن فایل و subprocess در نقش reader |
| opportunity_view.py | modified | فقط پیام خالی public اصلاح شد؛ شاخه و محاسبه محلی ثابت |
| public_advanced.py | modified | فقط توضیحات عمومی از collector به Export تغییر کرد |
| public_export.py | created | قرارداد حداقلی allowlist، هش، زمان، نوع، محیط و reader محدود؛ بدون استخراج خودکار DB |
| research/__init__.py | created | namespace افزایشی در همین پروژه |
| research/contracts.py | created | نوع‌های مستقل ScannerEvidence/ResearchDecision بدون الگوریتم/DB/HTTP |
| runtime_policy.py | created | نقش‌های اجرا و منع ارتقا از public/reader به collector |
| tests/fixtures/phase2a_baseline.json | created | هش ورودی و ۲۴ خروجی baseline و UI؛ از سورس مبنا، نه خروجی جدید |
| tests/phase2a_snapshot.py | created | harness قطعی شواهد پیش از تغییر |
| tests/public_export_helpers.py | created | fixture فقط مصنوعی برای فایل منتخب؛ شناسه عددی رشته‌ای ساختگی |
| tests/test_cloud.py | modified | جایگزینی انتظار collector عمومی با منع سخت‌گیرانه؛ رفتار قدیمی ممنوع شده |
| tests/test_local_only_policy.py | created | مرز نقش، موتور، کلاینت ساخته‌شده قبلی، launcher، Telegram و worker مستقیم |
| tests/test_public_advanced.py | modified | تطبیق فقط AppTest عمومی با Export مصنوعی؛ تست‌های SQL حفظ شدند |
| tests/test_public_export_contract.py | created | schema/hash/count/allowlist/type/source/time و موارد خرابی/ابهام |
| tests/test_public_export_freshness.py | created | قدیمی، نبود فایل، fallback حافظه‌ای، demo/unknown و restart |
| tests/test_public_reader_no_network.py | created | AppTest نبود/خرابی Export؛ سه و یازده تب بدون شبکه/DB/worker حفظ می‌شوند |
| tests/test_research_contracts.py | created | استقلال پژوهش، NOT_EVALUATED، None و عدم تبدیل SCREEN به GATE |
| tests/test_scanner_regression_phase2a.py | created | A01 با ورودی‌ها و تمام خروجی‌های ثبت‌شده و UI |
| volume_history.py | modified | guard ساخت/شروع worker/درخواست؛ فرمول‌ها و cache ثابت |

فایل حذف‌شده: **هیچ‌کدام**. حذف کد collector از worker/runtime عمومی تغییر عمدی مجاز C01 است، نه حذف collector محلی.

## ۶. تعارض‌های هدف

- **C01: PASS در مرز مسیرهای برنامه.** هیچ Popen/دریافت در cloud entry/runtime/worker وجود ندارد و run_engine(public_cloud=True) پیش از lock/DB رد می‌شود؛ کلاینت‌های ساخته‌شده قبلی نیز در نقش reader نمی‌توانند درخواست بفرستند.
- **C06: رفع در حد قرارداد.** SCREEN از چهار نقش پژوهش جدا و GateId فقط G1–G5 است. عدم عبور اسکنر، Gate یا NO BUY پژوهشی نمی‌سازد.
- **C07: رفع در حد استقلال.** شرط جریان پول در فرصت flow موجود ثابت مانده؛ ResearchDecision به ScannerEvidence وابستگی اجباری ندارد. تابع BUY EARLY اجرا نشده و سیاست M به آن تحمیل نشده است.

## ۷. نقش‌های اجرا و حدود تضمین

`LOCAL_COLLECTOR`: API محلی مورد اعتماد؛ CLI واقعی همچنان --ack-local لازم دارد. `LOCAL_READER` و `PUBLIC_READER`: بدون موتور/شبکه. `DEMO` و `OFFLINE_TEST`: بدون I/O خارجی؛ موتور مصنوعی فقط در مسیر محلی می‌تواند اجرا شود. تلاش ارتقا از نقش محدود رد می‌شود. cloud_app در ورود و callback نقش عمومی را اعمال می‌کند و CloudEngine.read/touch scope محدود دارند؛ تغییر env، restart یا public_cloud=False این مرز را دور نمی‌زند.

ContextVar قرارداد اجرای برنامه است، نه sandbox Python. برای سازگاری، فراخواننده API محلی بدون نقش صریح، trusted local فرض می‌شود؛ این فرض، Windows بودن یا یک env، مالکیت دستگاه را اثبات نمی‌کند. احراز سخت‌افزاری، کد دلخواه مهاجم و HTTP مستقیم خارج از مسیر برنامه در این مرحله پیاده نشده‌اند. guardها فرمول/threshold/model version را تغییر نمی‌دهند.

## ۸. Export حداقلی و Freshness

فایل JSON شامل schema_version=1، export_id، source، environment، generated_at، data_asof، model_version، units، payload_hash، record_counts و payload است. units قیمت IRR و پول IRT؛ inscode رشته ASCII عددی بدون coercion، حداکثر۴۰ کاراکتر. actual/local_collector، demo/synthetic_demo و unknown متمایزند. این‌ها ادعای manifest هستند، نه احراز ناشر.

مجموعه‌های مجاز: stocks، sectors، signals، states، events، management_states و opportunities شامل episodes/events/cycle. همه زیرساختارها allowlist صریح دارند؛ هیچ JSON آزاد/DB/پرتفوی/توکن/مسیر/.env صادر نمی‌شود. reference_order_tomans و estimated_order_shares فقط مبلغ/تعداد فرضی سنجش ظرفیت اسکنرند، نه موجودی شخصی. project_selected صرفاً projection رکوردهای قبلاً انتخاب‌شده است؛ خواندن خودکار DB یا upload ندارد.

هش SHA256 از JSON canonical با sort_keys، ensure_ascii=False، separators بدون فاصله و allow_nan=False؛ record_counts دقیقاً با payload تطبیق داده می‌شود. خواندن حداکثر۱۶MiB و هر مجموعه حداکثر۵۰۰۰ ردیف است. کلید تکراری، JSON خراب/خالی/ناقص، schema/hash/count/unit/type غلط، source مختلط و زمان ناسازگار رد می‌شوند. متن‌های دارای مسیر/ایمیل/نشانه credential نیز رد می‌شوند؛ allowlist و بازبینی ناشر همچنان لازم‌اند.

زمان‌ها ISO8601 aware؛ generated_at≥data_asof و زمان آینده بیش از tolerance موجود۱۵ثانیه رد می‌شود. ساعت ردیف‌ها نباید از cutoff جلوتر باشد؛ ردیف جاری قدیمی از ردیف صنعت تازه، تازگی قرض نمی‌گیرد. event تاریخی می‌تواند قدیمی باشد. ساخت فایل تازه داده کهنه را تازه نمی‌کند. آستانه۹۰ثانیه پیش‌فرض پیشنهادی مبتنی بر config موجود، با TSE_PUBLIC_MAX_AGE_SECONDS تنظیم‌پذیر است؛ استاندارد قطعی بازار نیست. خارج جلسه فعلی شنبه–چهارشنبه 09:00–12:30 تهران actual به STALE می‌رود؛ تقویم تعطیلات اضافه نشده است.

حالت‌ها: FRESH، STALE، NO DATA، INVALID DATA، DEMO، UNKNOWN SOURCE. unknown فقط metadata دارد و به‌عنوان شواهد معتبر بازار نمایش داده نمی‌شود. آخرین actual/demo معتبر فقط در حافظه فرایند برای خطای فایل بعدی می‌ماند و stale برچسب می‌خورد؛ بعد از restart بدون فایل معتبر، No Data است. DEMO حتی در fallback هم actual معرفی نمی‌شود. هیچ حالت خطا درخواست شبکه یا collector ایجاد نمی‌کند.

## ۹. جداسازی پژوهش و شواهد اسکنر

research/contracts.py وابستگی DB/HTTP/اسکنر ندارد؛ frozen dataclasses و enum مستقل دارد. ScannerEvidence فقط داده و reference شواهد فعلی است. ResearchDecision با هویت دستی یا reference ساخته می‌شود؛ F/T/M، Data/Signal Confidence، regime، data_level و model_version پیش‌فرض None، verdict برابر NOT_EVALUATED و gate_results خالی‌اند. EntryPlan فقط reference است. نبود داده صفر یا NO BUY نمی‌شود. هیچ converter از ScannerScore به F/T/M یا تابع تصمیم فعال وجود ندارد.

## ۱۰. baseline و عدم رگرسیون A01

ورودی‌ها، source fixture، cutoffها و normalizations در tests/fixtures/phase2a_baseline.json و harness ثبت شده‌اند. golden فقط از baseline-copy دست‌نخورده گرفته شد و تکرار آن یکسان بود. ۵۰ tick×۴ نماد، ۲۲ tick هم‌ساعت/چندروزه، ۳ حالت انباشت، ۵ batch فرصت، ۳ سیگنال روزانه و موج دوم [1,0,0,1,0] پوشش دارند. در UI محلی سه/یازده تب، هفت/یازده جدول و کنترل‌ها با baseline مقایسه شده‌اند.

| بخش خروجی | قبل | بعد |
| --- | --- | --- |
| accumulation | 949fcad50b83301ff07facaf7dd2bda31de9d8535aa83137c7c37a0104560886 | برابر با قبل — PASS |
| alert_contexts | 6f55a378e16efe52edc9b75505fd4ae7ea0613e50bee9f9c02e52e0e09b1226c | برابر با قبل — PASS |
| daily_backtest | 118442ca2bd44656ff2aff76c0fb96607088a815a127c00aa5310819730bb9c7 | برابر با قبل — PASS |
| entry_quality | 7e14dc8b9d635100bafacfd3dac4fb9fd5bfc6c8ab22d2408c61408499df621b | برابر با قبل — PASS |
| lifecycle_events | 6f7490cb1bf222c97754ce0d23d176dd0c3701046549986dd204414e450fb6ca | برابر با قبل — PASS |
| lifecycle_outbox | e0470da6c43f0c94c21aa1859a15c80f73b32190addede98c60af9b74eb122a3 | برابر با قبل — PASS |
| lifecycle_states | 3eb7535c9d745898e6bf743f36bb5b263a2980fdf56c86c1e0b4440aafddf294 | برابر با قبل — PASS |
| opportunity_assessments | 9478475ff23ae8d5660929e4257bd3ad89f58c82070ab49b5fa1283f3c800676 | برابر با قبل — PASS |
| opportunity_outbox | 4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945 | برابر با قبل — PASS |
| opportunity_tables | 0627ad69e2aca24c79274859e76a499aea336faf20685abd043c1ab702f66d36 | برابر با قبل — PASS |
| replay | 01b248b32765a2d818c2ce6103cd24009a5d6bdf2704a500b08d15153b16f0de | برابر با قبل — PASS |
| replay_events | 9c9ea12e741bf6b623215c75cbc57ee841595eb05130b13720f1893d4340080d | برابر با قبل — PASS |
| replay_signals | c61c693e16b28845f0f1b696c1396719c2f3ba9d98464be403ff7314616c5034 | برابر با قبل — PASS |
| replay_states | 5a51bdd095eecd5e9e221d0019aa8ea18e83b3ae81f89c3635d1bba749314dc7 | برابر با قبل — PASS |
| same_time_multiday | 2eb28ec8ccb841df3fdfa445d8618e227da1c5003999c90990305fbbc41a87d1 | برابر با قبل — PASS |
| scanner_all_ticks | 4049cb31ffcffc1b2289ba2a8e37f74af7fb6a5a42b3dcf3a1b801a8adf6d530 | برابر با قبل — PASS |
| scanner_db | ebd6d62eef664b9e330757cc971584438038707034c0976f9822a40c51e7932a | برابر با قبل — PASS |
| scanner_events | b50bd4a26a32583ec601b8670efd1340933cc977950efe0bd1982841fe06936f | برابر با قبل — PASS |
| scanner_outbox | 46240f5df95e07face248b858d50f1e7be98c687d82ddfbb8c815fa5cedba257 | برابر با قبل — PASS |
| scanner_states | 55b314a248c987cbb19eb8b9c150c7553b4f3d73365a100ab92d453e44578c20 | برابر با قبل — PASS |
| second_wave_issued | 3db6a13c92d6db013a5030141590d7640683d885301899d5fc18e309ac1f1f69 | برابر با قبل — PASS |
| second_wave_outbox_after | a670306827bae33446b1337f644579779606185864ae74d3acf2cff31c076e3e | برابر با قبل — PASS |
| second_wave_outbox_before | 490f41eb338a725f7b0683f9c310790d132e42ac918208da90a0ebf4e01954da | برابر با قبل — PASS |
| second_wave_signals | 515f4cf8eeb0fa89bfd951cb7a223b181c89f44b2858855959aa833ff96b2be1 | برابر با قبل — PASS |

هش ورودی: `7ee2fbaa7986cd24f2352f9d833a2399a8cb59bad3ddb5ed37ee63f84c62553e`؛ هش UI: `af547f9ff661dcb4d370bb11c5108b1e2ed4c0d1f7267ba20776563d5847ebce`. فقط مسیر موقت replay/history، سن نمایشی مبتنی بر ساعت اجرا و تاریخ پیش‌فرض date-input نرمال شده‌اند؛ هیچ خروجی مالی/تحلیلی یا timestamp منبع حذف نشده است. prose و screenshot UI در هش نیستند.

## ۱۱. نتیجه تست‌ها و تغییر عمدی تست قدیمی

همه runهای نهایی از کپی ایزوله با PYTHONDONTWRITEBYTECODE=1 و بدون pytest cache/DB اصلی اجرا شدند. sitecustomize در scratch، اتصال INET/INET6، connect_ex، DNS بیرونی و UDP را با AssertionError دارای OFFLINE_TEST_NETWORK_ATTEMPT مسدود می‌کند. قبل از تغییر baseline اجرا شد؛ بعداً همان baseline دست‌نخورده با guard سخت‌گیرانه DNS/UDP نیز تکرار شد. هیچ وابستگی نصب نشد.

| اجرا | collected | passed | failed | skipped | xfailed | ثانیه |
| --- | --- | --- | --- | --- | --- | --- |
| baseline اولیه | 667 | 667 | 0 | 0 | 0 | 39.75 |
| baseline شبکه سخت‌گیرانه | 667 | 667 | 0 | 0 | 0 | 39.344 |
| هدفمند نهایی | 216 | 216 | 0 | 0 | 0 | 5.026 |
| UI خالی/نامعتبر | 3 | 3 | 0 | 0 | 0 | 0.871 |
| کل suite نهایی | 870 | 870 | 0 | 0 | 0 | 42.252 |

دستور نهایی، از `/tmp/tse-phase2a/final-copy`:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/tmp/tse-phase2a:/tmp/tse-phase2a/final-copy /workspace/smart-money-scanner-pro2/.venv/bin/python -m pytest -q -p no:cacheprovider --basetemp=/tmp/tse-phase2a/final-test-temp --junitxml=/tmp/tse-phase2a/final-junit.xml
```

تست‌های قدیمی که شروع/اشتراک/restart/backoff collector ابری، اجرای demo عمومی با DB و worker demo را انتظار داشتند، عمداً با منع collector و نبود side effect جایگزین شدند. AppTest عمومی به Export مصنوعی متصل شد؛ ۳→۱۱→۳ تب و شمار ردیف جدول‌های پیشرفته حفظ شدند. تست‌های SQL/reader/retention قبلی بدون تضعیف حفظ شدند. skip/xfail اضافه نشد. تفاوت تعداد نهایی با baseline به معنی صرفاً تعداد تست‌های جدید نیست؛ parametrization تنظیمات ممنوع نیز بیشتر شده است.

runهای هدفمند اولیه سه شکست در اعتبارسنجی Export را آشکار کردند. ناسازگاری نوع شناسه fixture، same_time در count/bool/ratio، weekdays و flagهای SQLite، و ایرادهای مستقل stale/null/stage در کد قرارداد اصلاح شدند. fixture/hashes اسکنر مبنا بازنویسی نشدند و assertهای آن تضعیف نشدند. یکی از اجراهای هدفمند نخست از cwd checkout بود؛ DBهای آن همگی tmp بودند، شبکه مسدود بود و هش فایل‌های اصلی ثابت ماند؛ runهای نهایی از کپی اجرا شدند.

## ۱۲. A24 — کامپیوتر خاموش و مسیر عمومی

PASS: فایل تازه، قدیمی، نبود فایل، خراب، هش/schema غلط، زمان آینده/ناسازگار، Demo، Unknown، Refresh، restart، چند بیننده، worker مستقیم و تنظیم ناسازگار آزموده شدند. تعداد فراخوانی بازار واقعی و collector child عمومی صفر است. نبود فایل به اینترنت fallback نمی‌کند. Reader state برابر public_reader است؛ داده export به وضعیت موتور running یا toast/هشدار زنده تبدیل نمی‌شود.

## ۱۳. معیارهای پذیرش

| معیار | وضعیت | شاهد/حد |
| --- | --- | --- |
| AC01 | PASS | همین repository و HEAD/branch؛ هیچ پروژه دیگری وارد نشد |
| AC02 | PASS | namespace و reader افزودنی؛ اسکنر مستقل جدید نیست |
| AC03 | PASS | حفظ API محلی، launcher، fixture و UI؛ اجرای عملی Windows/بازار NOT TESTED |
| AC04 | PASS | در public entry/runtime/worker و کلاینت‌های برنامه هیچ دریافت بیرونی مجاز نیست؛ مرز برنامه است نه sandbox Python |
| AC05 | PASS | Refresh/restart/multiple viewers/worker و تنظیم ناسازگار collector راه نمی‌اندازند |
| AC06 | PASS | فقط JSON منتخب allowlisted؛ مسیر عمومی DB را باز نمی‌کند |
| AC07 | PASS | data_asof و ردیف‌های جاری، نه generated_at، مبنای STALE هستند |
| AC08 | PASS | No Data/Invalid هیچ fallback شبکه ندارند |
| AC09 | PASS | actual/demo/unknown متمایز؛ provenance مختلط رد می‌شود؛ شکاف legacy DB حل نشده |
| AC10 | PASS | فقط fixture مصنوعی؛ allowlist بازگشتی و منع فیلد/متن خصوصی |
| AC11 | PASS | ۱۵ فایل حساس byte-identical؛ alert و collector فقط guard؛ مقایسه AST و golden |
| AC12 | PASS | A01: ۲۴ بخش خروجی + هش ورودی + UI یکسان با baseline |
| AC13 | PASS | قرارداد مستقل با manual instrument، پنج gate و SCREEN مستقل |
| AC14 | PASS | None و NOT_EVALUATED؛ بدون scoring/decision فعال |
| AC15 | PASS | DB/hash/schema/config/retention/cleanup/upsert/unique ثابت |
| AC16 | PASS | مجموعه کامل 870 passed |
| AC17 | PASS | صفر failed/skipped/xfail؛ تست‌های cloud قدیمی عمداً با معیار ممنوعیت جایگزین شدند |
| AC18 | PASS | README، راهنمای cloud/Windows و دو گزارش مرحله |
| AC19 | PASS | rollback فایل‌محور با هش کل تغییرات و امتناع از دست‌زدن به فایل کاربر؛ روی کپی آزموده می‌شود |
| AC20 | PASS | بدون commit/push/merge/deploy، بازار، Telegram واقعی، سفارش یا انتشار داده |

## ۱۴. حفظ بانک و الگوریتم

هش دو DB موجود، config.py، database.py، opportunity_store.py، intraday_volume.py و گزارش ممیزی ثابت ماند. هیچ schema/migration/retention/cleanup/unique/upsert تغییر نکرد. از ۱۶ فایل حساس بررسی‌شده، ۱۵ فایل byte-identical هستند؛ alert.py فقط guard ارسال دارد. guardهای collector با مقایسه AST پس از کنارگذاشتن فقط import/call guard و docstring، با مبنا برابرند؛ پیام خطای CLI نیز فقط متن روشن‌تر دارد.

| فایل | هش فعلی/اولیه برابر |
| --- | --- |
| config.py | 9f9e6a92ac823f0bcb7d0cf6f78df92d5b80c0b73321c12eb93363694a45074c |
| database.py | 72323a53f5c47154566dc20f8e2e799ee55583979ce801e87b81fa93f4932710 |
| opportunity_store.py | 6dbd9b5a389c36c289ac5219b3dc696fc4c36da480194ac61052cd9889ec4fe9 |
| integration_audit.md | 39512444fa0a94a294569433c1811e4eda72d8bf8a53a3142ceb7ded31cf4af6 |
| intraday_volume.py | d766237794b416741fef9dc5318dfe1b66fc2f062a62cf35a070146046f21053 |
| .runtime/public_cloud/demo/opportunities.db | eb15df6b9fc5bbf0b534c62528a3070458f9c83fccd671505c83f1c03f264a0e |
| .runtime/public_cloud/demo/opportunities.intraday.sqlite3 | 915e5d8ec65a53f03e64c0244777ec790265f47fbec6cec79ad8e5ed26c9abb6 |

## ۱۵. موارد عمداً موکول‌شده

دوام بانک، revision/known_at، حل source در legacy و replay، migration، احراز هویت/واحدهای جامع، importer مالی و NAV، collector کدال/صندوق، ۱۹ فیلتر عملیاتی/۱۵۰ شاخص، F/T/M و Confidence rubric، RSI/MACD/MA/Fib، valuation، K و ریسک سبد، ranking پژوهشی، full export/import/sync و انتشار عمومی همگی backlog هستند. هیچ‌یک در این مرحله کامل‌شده اعلام نمی‌شوند.

## ۱۶. محدودیت‌ها

- Native Windows/Tk، دریافت واقعی TSETMC و ارسال واقعی Telegram: NOT TESTED؛ هیچ ادعای تأیید زنده نیست.

- Runtime roles/--ack-local احراز فیزیکی دستگاه نیستند؛ کتابخانه محلی پیش‌فرض فراخواننده trusted-local را برای سازگاری فرض می‌کند. کد دلخواه Python خارج از مسیرهای برنامه sandbox نشده است.

- انتشار عمومی و انتقال خودکار Export، scope انتشار داده واقعی و احراز ناشر جداگانه‌اند؛ hash امضا نیست.

- پیش‌فرض تازگی ۹۰ ثانیه پیشنهادی و قابل تنظیم است؛ خارج جلسه STALE، بدون تقویم جدید تعطیلات.

- fallback فقط آخرین فایل معتبر در حافظه همان فرایند است؛ پس از restart بدون فایل معتبر No Data.

- بانک دائمی/revision/retention و شکاف source در جدول‌های legacy و replay unknown عمداً اصلاح نشده‌اند.

- مقایسه regression محدود به fixtureهای ثبت‌شده است؛ همه حالت‌های بازار یا سودآوری را اثبات نمی‌کند. UI prose/screenshot جزو هش جدول‌ها نیست.

## ۱۷. Rollback بدون حذف تغییرات کاربر

پشتیبان فقط سورس و فایل‌های تغییرکرده است، نه بانک/توکن/اطلاعات واقعی. در `/workspace/phase2a-review/rollback` شامل rollback_phase2a.py، rollback_manifest.json و originals آماده شده و داخل بسته Review نیز قرار می‌گیرد. برای کامپیوتر دیگر ابتدا همان پوشه را کنار نسخه پروژه نگه دارید. پیش از rollback موتور/داشبورد را ببندید. ابزار ابتدا hash تمام فایل‌های دست‌خورده را کنترل می‌کند؛ اگر حتی یک فایل پس از این تغییرات توسط کاربر تغییر کرده باشد، با exit=2 و **بدون هیچ نوشتن** متوقف می‌شود. فایل نامرتبط یا گزارش ممیزی قدیمی را حذف نمی‌کند. reset/clean/checkout استفاده نمی‌شود.

```powershell
py rollback_phase2a.py --project "D:\مسیر\smart-money-scanner-pro2"
py rollback_phase2a.py --project "D:\مسیر\smart-money-scanner-pro2" --apply
```

دستور اول فقط check است. دستور دوم پس از check کامل نسخه اولیه فایل‌های اصلاح‌شده را برمی‌گرداند و فقط فایل‌های جدید همین مرحله با hash دقیق را حذف می‌کند. آزمون restore کامل و امتناع از فایل user-edited روی کپی انجام شده؛ روی پروژه/DB اصلی apply نشده است. اگر check رد شد، تغییرات شخصی باید جدا review شوند؛ ابزار آن‌ها را دور نمی‌زند.

## ۱۸. Smoke Test محلی Windows — NOT TESTED در این محیط

۱. بانک اصلی و `.intraday.sqlite3` و data و تنظیمات شخصی را پشتیبان بگیرید؛ آن‌ها را با فایل‌های تست جایگزین نکنید.
۲. برای بررسی آفلاین روی نسخه آزمایشی پروژه، مسیر DB/status/recording را به پوشه تازه بدهید و `python app.py --demo --cycles 3 --interval 0.1` اجرا کنید. داده باید demo و هشدار واقعی غیرفعال باشد.
۳. داشبورد محلی را با همان مسیرها اجرا کنید؛ نمای ساده و گزینه یازده تب را بررسی کنید. داده ناموجود باید توضیح داشته باشد.
۴. برای reader، `streamlit run cloud_app.py` را با مسیر Export مصنوعی یا مسیر ناموجود اجرا کنید؛ در نبود فایل NO DATA و همان تب‌ها باید دیده شوند. TSE_CLOUD_ENABLED=true باید خطا بدهد، نه collector.
۵. `python cloud_worker.py --live --ack-local` باید exit=2 بدهد و DB/worker تازه نسازد.
۶. دریافت واقعی فقط در زمان مناسب روی دستگاه خودتان، با `START_WINDOWS.cmd` یا `python app.py --live --ack-local` و تنظیمات واقعی محلی مجاز قبلی است؛ این گزارش تأیید موفقیت endpoint واقعی نیست.
۷. خاموش‌شدن PC فقط آخرین Export منتقل‌شده را باقی می‌گذارد؛ در این مرحله انتقال خودکار وجود ندارد. اطلاعات واقعی را برای این smoke test عمومی آپلود نکنید.

## ۱۹. پیشنهاد مرحله بعد و توقف

پیشنهاد بعدی فقط پس از Review و تأیید: مرحله ۲-ب برای قرارداد هویت/واحد/منبع و تعیین تکلیف انتشار، پیش از دوام بانک/مهاجرت. هیچ مرحله ۲-ب یا ۳–۵ شروع نشده است. نتیجه این مرحله **READY FOR REVIEW** است، با محدودیت‌های آفلاین و Windows بالا؛ نه تأیید انتشار و نه تکمیل V5.1.


## اصلاح بررسی مستقل — نسخه جدید

FIX-01: فایل خالی/فقط تاریخچه بدون داده جاری بازار NO DATA است؛ file_fresh و market_data_present مستقل نمایش داده می‌شوند. FIX-02: محدوده score/قیمت/مقادیر غیرمنفی و ownership share طبق قرارداد legacy کنترل می‌شود؛ flows/returns signed، نسبت‌های بدون سقف و NULL حفظ می‌شوند. هیچ مدل/بانک تغییر نکرد.

Baseline این اصلاح 870 passed؛ نهایی **909 passed، صفر failed/skipped/xfailed**. A01/A24 مجدداً پاس شدند. تست‌های تازگی اکنون رکورد جاری مصنوعی دارند؛ گزارش اولیه بالا شاهد نسخه قبلی است و نتیجه جدید جایگزین وضعیت تست/Export آن می‌شود. جزئیات و فهرست فایل‌های این اصلاح در [گزارش مستقل](PHASE_2A_REVIEW_FIX_REPORT_FA.md) است. Rollback هماهنگ در پوشه rollback بسته جدید است و originals اولیه حفظ شده‌اند. وضعیت READY FOR REVIEW؛ بدون انتشار و مرحله بعد.

## بستن نهایی FIX-03

فرصت insufficient_data یا فقط trigger_price تاریخی دیگر شاهد تازگی بازار نیست؛ فرصت معتبر به payload.observed_at معادل last_observed_at و شواهد مالی فعلی نیاز دارد. stock/sector مستقل و تمام داده‌های تاریخی حفظ می‌شوند. نتیجه جدید **935 passed، صفر failed/skipped/xfail** است؛ نتیجه قبل۹۰۹ شاهد نسخه پیشین باقی می‌ماند. ۲۴ خروجی و۱۶ هش حساس ثابت‌اند. جزئیات: [گزارش بستن نهایی](PHASE_2A_CLOSURE_REPORT_FA.md). Rollback۳۹فایلی بسته جدید، با همان originals اولیه است. بدون انتشار یا مرحله۲-B.
