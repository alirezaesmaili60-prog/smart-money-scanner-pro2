# گزارش پیاده‌سازی مرحله ۲-ب — 2026-12-08

## ۱. نتیجه و دامنه

وضعیت: **READY FOR REVIEW**. توسعه صرفاً افزایشی و پژوهشی است: هویت و alias زمانی، طبقه‌بندی ابزار، واحد و Decimal دقیق، زمان/تقویم و PIT، provenance/revision، شش طبقه Evidence، محیط داده، مبنای قیمت و serialization. هیچ موتور تصمیم V5.1 یا تغییر UI فعال نشده است. همه ۱۴۵ فایل موجود پیش از مرحله، از جمله داده‌های محلی موجود، بدون تغییر هش باقی مانده‌اند. تمام تست‌ها روی کپی موقت اجرا شدند.

## ۲. نسخه مبنا و Preflight

- repository: smart-money-scanner-pro2؛ branch: `level-one-preview`؛ HEAD: `c732274f431edafc14608fdeef24753f0b5d50fb`.
- ZIP مبنا: smart-money-scanner-pro2-phase2a-final-closure.zip، SHA256: `9619ed1c496b3f142df6e42d689b14447200492a26d50de3abf4805b4d51a44a`.
- ۱۳۷/۱۳۷ فایل سورس بسته نهایی با working tree قبل از توسعه برابر بودند. تغییرات تأییدشده ۲-الف در working tree بودند؛ HEAD به‌تنهایی مبنا فرض نشد. reset/checkout/stash/clean انجام نشد.
- SHA بسته RC1 برابر 49c1002b307881df20ae59d98f271ee69bd478070cdecb6284aa4677fd10c71d است. ارجاع‌های SKILL/CODEX_TASK/V5.1/data-contract/integration-contract/filter-registry/watchlist و integration_audit و FEATURE_AUDIT با دامنه مأموریت تطبیق داده شدند. نام/هش منابع در JSON ثبت است. حکم جدید کاربر بر branch یا مراحل قدیمی بسته مرجع مقدم است.
- Python 3.12.14؛ Linux؛ وابستگی‌های محیط در validation/dependencies.json. هیچ نصب یا دانلود dependency انجام نشد. تقویم ICU 76 موجود سیستم بازاستفاده شد. اجرای واقعی Windows و محیط رایانه کاربر NOT TESTED است.
- بانک‌های موجود باز یا migrate نشدند. داده runtime/cache، fixture و source تفکیک شدند؛ هیچ DB، .env، JSONL واقعی، token یا cache در بسته قرار نمی‌گیرد.

## ۳. معماری قبل و بعد

قبلاً fetcher/history/enrichment محلی → domain snapshots → analyzer/level_one/entry/accumulation/opportunities → ذخیره محلی/صف هشدار → export انتخابی → Public Reader وجود داشت. research/contracts.py تنها vocabulary پژوهش بود.

اکنون یک لایه مستقل research با هفت ماژول جدید به کنار آن افزوده شده است. هیچ import معکوس از موتور موجود به ماژول‌های جدید اضافه نشده است. هیچ اتصال به DB، collector، UI یا ارسال هشدار در این لایه نیست. SourceReference opaque است. اتصال به قرارداد قبلی از طریق as_reference انجام می‌شود. تست مستقل import با DB/network/subprocess ممنوع موفق است.

## ۴. فهرست تغییرات

۱۸ فایل جدید؛ صفر فایل موجود اصلاح‌شده و صفر حذف‌شده. فهرست کامل و هش‌ها در JSON و SHA256SUMS.json بسته است. این اعداد نسبت به **نسخه نهایی ۲-الف** هستند؛ git diff نسبت به HEAD تاریخی همچنان تغییرات قبلی ۲-الف را نشان می‌دهد.

- `docs/PHASE_2B_IMPLEMENTATION_REPORT_FA.md`
- `docs/PHASE_2B_VALIDATION.json`
- `docs/RESEARCH_DATA_CONTRACTS_FA.md`
- `docs/RESEARCH_UNIT_INVENTORY.csv`
- `research/data_types.py`
- `research/evidence.py`
- `research/identity.py`
- `research/provenance.py`
- `research/serialization.py`
- `research/temporal.py`
- `research/units.py`
- `tests/research_data_helpers.py`
- `tests/test_research_identity_phase2b.py`
- `tests/test_research_isolation_phase2b.py`
- `tests/test_research_provenance_phase2b.py`
- `tests/test_research_serialization_phase2b.py`
- `tests/test_research_temporal_phase2b.py`
- `tests/test_research_units_phase2b.py`

## ۵. هویت، alias و طبقه‌بندی

inscode رشته ASCII است؛ هیچ محدودیت حدسی طول یا تبدیل عددی ندارد. نوع‌ها شامل سهام، حق تقدم، ETF، صندوق اهرمی/طلا/درآمد ثابت، بدهی، مشتقه، سایر و UNKNOWN هستند؛ هیچ صندوقی وارد universe فعلی نشده است. VERIFIED نیازمند metadata منبع معتبر، زمان اطلاع و مرجع احراز است؛ صحت ناشر به‌صورت شبکه‌ای تأیید نمی‌شود.

نام اصلی در symbol/original و نام نرمال در فیلد جدا حفظ می‌شود. fa-search-v1، NFKC، ی/ک، نیم‌فاصله و ارقام را به‌صورت مستند یکسان می‌کند. resolver بازه نیمه‌باز، cutoff و زمان اطلاع alias و هویت را بررسی می‌کند. collision یا تعریف متعارض به AMBIGUOUS، نقص شاهد به PENDING_IDENTITY می‌رسد؛ هیچ first-wins وجود ندارد. نسخه آینده هویت جای نسخه مجاز گذشته را نمی‌گیرد. هشت seed بدون شاهد، pending هستند و PRESET موجود تغییر نکرده است.

## ۶. واحدها و دقت

Unit Inventory دارای 150 ردیف از مسیرهای واقعی کد است. قیمت legacy ریال، پول خروجی غالباً تومان، سهم/تعداد و نسبت/درصد مجزا هستند. جریان پول برآورد قیمت آخرین است؛ تبدیل واحد آن را به ارزش واقعی معاملات تبدیل نمی‌کند. موارد raw بررسی‌نشده و NAV فاقد producer با وضعیت صریح نامعلوم ثبت شده‌اند.

Quantity ورودی متنی/صحیح/Decimal دقیق می‌گیرد؛ float، bool، NaN و Infinity رد می‌شوند. scale جدا از currency است. اصل و مقدار تبدیل‌شده همراه method حفظ می‌شوند و نتیجه هنگام deserialization دوباره کنترل می‌شود. round ضمنی، clamp یا جایگزینی NULL با صفر وجود ندارد. تبدیل دوباره wrapper رد می‌شود؛ مبلغ کل، قیمت هر سهم و قیمت هر واحد قابل اختلاط نیستند. دقت از دست‌رفته floatهای legacy بازسازی نشده است.

## ۷. زمان، تقویم، PIT و revision

observed/received/published/known/effective/generated/source_timestamp، روز بازار و دوره مالی جدا هستند. timestampها aware، مقایسه بر instant UTC و روز بازار Asia/Tehran است. زمان تولید export جای مشاهده یا اطلاع را نمی‌گیرد. ClockReference، HTTP Date، uncertainty و cache age فعلی دست‌نخورده‌اند؛ adapter فقط metadata را حفظ می‌کند.

Persian با ICU نصب‌شده و strict calendar اعتبارسنجی/تبدیل می‌شود؛ original و conversion_method حفظ می‌شوند. نبود ICU خطای صریح دارد، بدون الگوریتم حدسی یا دانلود. نسخه متفاوت ICU نیازمند تصمیم بازتولید آگاهانه است؛ Windows بدون ICU تضمین نشده است.

Operational PIT نیازمند known_at و برای منبع رسمی published_at و برای market/client observed_at است. زمان‌های ارائه‌شده پس از cutoff رد می‌شوند؛ زمان ضروری نامعلوم UNKNOWN است. known پیش از انتشار و اختلاف ساعت observed/received در validator مستقل با reason/PARTIAL گزارش می‌شود؛ زنجیره واحد سخت‌گیرانه به همه منابع تحمیل نشده است. PIT فیلتر زمانی است و صحت اقتصادی یا اصالت را اثبات نمی‌کند.

Historical replay علاوه بر انتشار تاریخی به historical_available_at و historical_version_reference مستقل نیاز دارد. زمان دریافت کنونی یا known_at کنونی backdate نمی‌شود. revision_id، parent و زمان‌های هر نسخه قابل نمایش‌اند؛ DB versioning و انتخاب پایدار نسخه پیاده نشده است.

## ۸. Provenance، Evidence و محیط

source type، environment، classification و quality مستقل‌اند. hash خام از بایت ورودی و hash normalized از canonical نسخه‌دار جدا هستند. ارجاع به خودی خود فایل/URL را باز نمی‌کند؛ hash هم اثبات authenticity نیست. actual بدون metadata لازم رد می‌شود؛ برچسب live یا مسیر actual به UNKNOWN می‌رسد. actual+demo نامعتبر و summary تنها با اجازه صریح برای اطلاع‌رسانی PARTIAL است.

FACT مرجع می‌خواهد؛ CALCULATION به input references/formula/units/version/cutoff نیاز دارد. ESTIMATE روش، ASSUMPTION شرح صریح، SCENARIO مرجع سناریو و UNCONFIRMED وضعیت مستقل دارند. منبع DERIVED بدون lineage محاسبه پذیرفته نیست. هیچ Data Level/Confidence یا F/T/M محاسبه نشده است.

## ۹. مبنای قیمت و حمل داده

RAW/ADJUSTED/UNKNOWN مستقل‌اند؛ ADJUSTED به method/factor reference/version/effective date/known/source نیاز دارد. اختلاط خام و تعدیل‌شده یا نسخه ناسازگار رد می‌شود. موتور تعدیل و تفسیر خودکار corporate action ساخته نشده است؛ guards قدیمی حفظ شده‌اند.

JSON/JSONL/CSV typed و UTF-8، schema صریح، Decimal متنی، شناسه بلند، NULL، metadata زمان، ambiguity و طبقه‌بندی را round-trip می‌کنند. CSV دو ستون schema_version و record_json دارد؛ parser از spreadsheet auto-coercion استفاده نمی‌کند. دست‌کاری با Excel تضمین نشده است. registry ثابت، رد unknown classes/schema/duplicate keys، بدون eval یا اجرای reference است.

## ۱۰. نتایج آزمون و Baseline

| اجرا | collected | passed | failed | skipped | xfailed | xpassed | زمان ثانیه |
|---|---:|---:|---:|---:|---:|---:|---:|
| پیش از تغییر | 935 | 935 | ۰ | ۰ | ۰ | ۰ | 43.265 |
| نهایی | 1067 | 1067 | ۰ | ۰ | ۰ | ۰ | 43.079 |
| متمرکز | 336 | 336 | ۰ | ۰ | ۰ | ۰ | 4.208 |

۱۳۲ آزمون جدید شامل پارامتری‌ها اضافه شده‌اند. تمام تست‌های قبلی و golden بدون تغییر مانده‌اند. ID01..15، UNIT01..16، TIME01..20، PROV01..20، PRICE01..06 و RT01..13 در فایل‌های نام‌دار جدید و مجموعه مرجع پوشش دارند. TIME19/PRICE06 و FIXها با تست‌های قبلی معتبر کنترل می‌شوند؛ ادعای تست مستقل جدید برای کل موتور قیمت وجود ندارد.

JUnit قبل/بعد و متمرکز داخل validation است. در دور نخست، یک fixture جدید نام نرمال‌شده را هنگام تغییر نام حفظ کرده بود و به‌درستی رد شد؛ fixture با normalized_symbol=None اصلاح شد. هیچ assert قدیمی ضعیف، skip/xfail جدید یا baseline بازنویسی نشد. تست مستقل ناسازگاری مقدار normalized، rounding ضمنی، scale صندوق و ترتیب revision هویت اضافه شد.

۲۴/۲۴ بخش تحلیلی A01، ورودی fixture و سه/یازده تب UI با golden قبلی تطابق دارند. ۱۶/۱۶ هش حساس نسبت به خروجی نهایی ۲-الف برابرند؛ alert.py نسبت به قبل از ۲-الف تغییر عمدی policy داشت و همین نسخه تأییدشده ثابت مانده است. FIX-01، FIX-02، FIX-03 و public_export.py بدون تغییر هستند.

## ۱۱. شبکه و محدوده ایزولاسیون

همان sitecustomize مرحله ۲-الف برای connect/connect_ex، DNS خارجی و UDP در همه subprocessهای Python تست استفاده شد. smoke شامل HTTP نیز پیش از شبکه متوقف شد. ساخت socket INET در sandbox این محیط نیز PermissionError داشت؛ smoke خود guard را با test double کنترل می‌کند. A24 فراخوانی HTTP/Telegram و subprocess collector در مسیر عمومی را ممنوع و عدم فراخوانی را assert می‌کند. هیچ دریافت واقعی، alert واقعی یا انتشار انجام نشد. آزمون privilege یا پیکربندی firewall ویندوز انجام نشده است.

## ۱۲. وضعیت معیارهای ممیزی اصلی

| معیار | وضعیت در محدوده |
|---|---|
| A01 | PASS، ۲۴ خروجی، fixture ورودی و UI بدون تغییر |
| A19 | PASS در قرارداد و validator اصلاحیه/cutoff؛ historical DB versioning و بک‌تست جدید انجام نشده |
| A20 | PASS در هویت/واحد/زمان صندوق؛ احراز رسمی صندوق، NAV واقعی و valuation NOT IMPLEMENTED |
| A21 | PASS در مرز research؛ برخورد کلید/source در DB legacy هنوز حل نشده |
| A24 | PASS، مجموعه Public Reader و تمام FIXها بدون تغییر |
| A25 | PASS در typed JSON/JSONL/CSV؛ importer عملیاتی legacy ساخته نشده |
| A22 | NOT IMPLEMENTED؛ migration مرحله بعد است، PASS اعلام نمی‌شود |

## ۱۳. Acceptance B01..B35

| معیار | وضعیت | شاهد |
|---|---|---|
| B01 | PASS | reference package SHA256 + 137 source files |
| B02 | PASS | validation/baseline.xml: 935 passed |
| B03 | PASS | frozen_source_hashes: 16/16; existing model files unchanged |
| B04 | PASS | A01 golden section hashes: 24/24 |
| B05 | PASS | domain.py unchanged + TIME20 + A01 |
| B06 | PASS | research/contracts.py unchanged + ID01_ID02 adapter |
| B07 | PASS | ID01..04, RT05 |
| B08 | PASS | ID06_ID08 + duplicate-reference order-independent tests |
| B09 | PASS | ID09_ID10 + future identity revision tests |
| B10 | PASS | ID07 + RT04 |
| B11 | PASS | ID11_ID12, A20 unit/time checks; no new universe membership |
| B12 | PASS | ID13_ID14 + PRESET unchanged |
| B13 | PASS | UNIT01..04 |
| B14 | PASS | UNIT05 + fund scale mismatch |
| B15 | PASS | UNIT10, RT07 |
| B16 | PASS | PRICE01..05 + unchanged legacy reference-break tests |
| B17 | PASS | TIME01..04 |
| B18 | PASS | TIME08_TIME09, TIME16_TIME17, TIME18 |
| B19 | PASS | TIME10..15, A19 |
| B20 | PASS | TIME13_TIME18 + missing clock tests |
| B21 | PASS | PROV06..11 |
| B22 | PASS | PROV12..16, A21 |
| B23 | PASS | PROV16_PROV17 |
| B24 | PASS | PROV01..05, PROV18..20 |
| B25 | PASS | RT01..RT13 + UNIT16 |
| B26 | PASS | TIME14_A19 + PROV20 |
| B27 | PASS | unchanged local-only policy/public-reader tests |
| B28 | PASS | unchanged FIX-01..03 tests and public_export.py hash |
| B29 | PASS | 145 preexisting file hashes unchanged; tests only on disposable copies |
| B30 | PASS | seven pure research modules; no operational repository/collector |
| B31 | PASS | validation/after.xml: 1067 passed; baseline tests untouched |
| B32 | PASS | rollback_phase2b/rollback-validation.json + rollback-baseline.xml |
| B33 | PASS | validation/phase2a-backup-preservation.json: 22 files / 39 manifest entries unchanged |
| B34 | PASS | network smoke + A24; no git mutation or deployment |
| B35 | PASS | research contracts only; no F/T/M/GATE/SIZE decision implementation |

## ۱۴. Rollback و حفظ پشتیبان

ابزار مستقل rollback_phase2b در ریشه بسته و خارج از سورس است؛ هدف نهایی ۲-الف با ۹۳۵ تست است. چون تمام تغییرات افزایشی‌اند، originals فقط توضیح دارد و هیچ فایل پیشین جایگزین نشده است. manifest هش قبل/بعد ۱۸ فایل جدید و هش ۱۳۷ فایل مبنای محفوظ را ثبت می‌کند. همه فایل‌ها پیش از اولین نوشتن preflight می‌شوند؛ تغییر کاربر، symlink، traversal و مسیر DB رد می‌شوند. Dry Run پیش‌فرض است و فایل غیرمرتبط حفظ می‌شود. atomic transaction فایل‌سیستم یا حفاظت از ویرایش هم‌زمان ادعا نشده؛ برنامه و editor هنگام apply متوقف باشند.

وضعیت بررسی rollback روی کپی: **PASS**. نتیجه جزئی و JUnit مستقل در rollback_phase2b/rollback-validation.json و validation قرار دارد. آزمون ۹۳۵ تست پس از rollback فقط روی کپی است؛ working tree اصلی rollback نشده است. پشتیبان اولیه ۲-الف با ۲۲ فایل و ۳۹ ورودی manifest بدون تغییر در rollback_phase2a موجود است و برای این بازگشت استفاده نمی‌شود.

نمونه روی کپی بازشده از بسته:

```text
python rollback_phase2b/rollback_phase2b.py --project smart-money-scanner-pro2
python rollback_phase2b/rollback_phase2b.py --project smart-money-scanner-pro2 --apply
```

## ۱۵. محدودیت‌ها، تعارض‌ها و backlog مرحله ۲-پ

۱. C04: source/environment در uniqueهای legacy و upsert هنوز نیازمند migration روی کپی، حفظ row count/FK/integrity و rollback جداست. این مرحله هیچ داده ناسازگار قبلی را پاک یا اصلاح نکرده است.
۲. زمان انتشار/known_at معتبر در آرشیو قدیمی ممکن است موجود نباشد؛ از دریافت امروز یا generated_at ساخته نشده است. historical eligibility بدون شاهد UNKNOWN باقی می‌ماند.
۳. ICU و tzdata روی Windows واقعی و نسخه‌های دیگر NOT TESTED؛ برای اتصال عملیاتی باید dependency و سازگاری تقویم مشخص و آزمون شوند. نبود ICU در این محیط شبیه‌سازی و fail-closed تأیید شده است.
۴. نام/نوع واحد صندوق‌ها و هشت seed بدون سند pending هستند؛ metadata این مرحله اثبات اصالت ناشر، NAV، مالکیت یا معاملات کدبه‌کد نیست.
۵. serialization مستقل research است؛ داده واقعی، UI آنلاین، اجرای جمع‌آور محلی واقعی و انتشار اینترنتی در این نوبت آزموده نشده‌اند.
۶. بازیابی دقت float legacy ممکن نیست. ورودی خام دقیق/واحد معتبر باید پیش از adapter آینده حفظ شود. Inventory یک migration plan خودکار نیست؛ موارد بررسی‌نشده صریح باقی‌اند.
۷. قواعد نمره‌دهی و ابهامات rubric V5.1، Signal Confidence، F/T/M، cohort ranking، GATE/SIZE و مدل صندوق به مراحل مجاز بعدی و تأیید جداگانه تعلق دارند؛ در اینجا حل یا حدس زده نشده‌اند.
۸. گام بعدِ مجاز فقط پس از تأیید مستقل: طراحی و تست repository/migration مرحله ۲-پ روی کپی، پیش از هر اتصال به DB یا UI. هیچ مرحله بعدی آغاز نشده است.

## ۱۶. توقف

بسته سورس، گزارش‌ها، JUnit، manifest/hash و rollback برای بررسی آماده می‌شود. Commit، Push، Merge، Deploy، تغییر branch، migration، تغییر الگوریتم و انتشار GitHub انجام نشده است. نتیجه نهایی: **READY FOR REVIEW**.
