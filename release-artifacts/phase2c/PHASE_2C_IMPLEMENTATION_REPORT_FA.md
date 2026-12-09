# گزارش پیاده‌سازی مرحله ۲-پ — 2026-12-09

## ۱. خلاصه مدیریتی

**READY FOR REVIEW در محدوده آزمایشی Copy-only. فعال‌سازی عملیاتی: خیر.** زیرساخت repository منطقی مشترک، migration افزایشی، آرشیو، revision، PIT، اجرای پژوهشی immutable، پشتیبان و بازیابی اضافه شد. هیچ collector یا بانک عملیاتی موازی ساخته نشد. هیچ الگوریتم معاملاتی یا فایل نسخه قبلی تغییر نکرد.

## ۲. مبنا

بسته مرجع `smart-money-scanner-pro2-phase2b-review-fix.zip` با SHA256 `1f18824ed1193edb4e2dad498c93663e63bfcd8cbb094f8ecf4327aba3feadd1`، شاخه `level-one-preview` و HEAD `c732274f431edafc14608fdeef24753f0b5d50fb`. ۲۲۴ هش بسته و ۱۵۷ فایل سورس در پیش‌پرواز مطابق بودند. HEAD به‌تنهایی مبنا فرض نشد.

## ۳. پیش‌پرواز

تغییرات قبلی و uncommitted حفظ شدند. تمام ۱۵۷ فایل مرجع و تمام فایل‌های قبلی ثبت‌شده در preflight بدون تغییر ماندند. هیچ reset/clean/stash/checkout/commit/push/deploy اجرا نشد. آزمون‌ها روی scratch copy با Python موجود و guard مسدودکننده شبکه اجرا شدند؛ وابستگی جدید نصب نشد. `source-preflight.json` و `original-file-protection.json` شاهد ماشینی هستند.

## ۴. بانک‌های قابل دسترسی

دو فایل دمو موجود در `.runtime/public_cloud/demo` فقط به روش Online Backup کپی و همان کپی‌ها مهاجرت شدند. سه بانک مصنوعی با schema واقعی main، history و intraday نیز بررسی شدند؛ مجموع پنج مورد. بانک پیش‌فرض شخصی `tse_smart_money.db` و بانک ویندوز کاربر موجود نبودند. raw/JSONL واقعی وارد هیچ آزمایشی نشد. Inventory CSV وضعیت وجود/عدم وجود را صریح دارد.

## ۵. schema فعلی

main: sector_snapshots، stock_metric_logs، buy_signals، signal_states، signal_events، opportunity_episodes، opportunity_events، opportunity_cycles. history: daily_prices/daily_clients با PK مرکب inscode/trading_date. intraday: volume_sessions/volume_samples با source، inscode، day و second. شمارش، PK/FK/index، nullable، schema SQL و hash واقعی در `storage_inventory_detail.json` آمده است. user_version قدیمی حفظ شده است.

## ۶. ایرادهای دوام قبلی

C02: cleanup و latest_only حذف می‌کنند و بعضی فرزندان CASCADE هستند. C03: upsert تاریخچه نسخه قبلی را جایگزین می‌کند. C04: بسیاری از uniqueهای قدیمی محیط مستقل ندارند. C05: برچسب live یا زمان دریافت فایل replay اثبات اطلاع تاریخی نیست. هیچ‌کدام با تغییر عدد retention یا حدس زدن زمان اصلاح نشدند.

## ۷. معماری قبل و بعد

قبل: بانک‌های موجود و raw/JSONL، بدون repository پژوهش دائمی نسخه‌دار. بعد: همان ذخیره‌سازها در محیط کپی، namespace پژوهش و رابط ResearchRepository با related_copies. research.db عملیاتی ایجاد نشده است. وابستگی‌های داخل یک SQLite FK دارند؛ ارجاعات میان فایل‌ها شناسه و hash و resolver دارند. import یا شروع برنامه migration نمی‌کند.

## ۸. دوام

Source/artifact/revision/model/rule و run نهایی append-only هستند. آرشیو بدون حذف خودکار نگه داشته می‌شود. cache و status و lock به‌عنوان وضعیت اجرایی/مشتق از شواهد پژوهشی جدا شده‌اند. سیاست ظرفیت در سند `DATA_RETENTION_AND_ARCHIVE_POLICY_FA.md` است.

## ۹. طرح migration

فقط CopyDatabase تولیدشده در پوشه موقت جدید پذیرفته می‌شود؛ نام test یا متغیر محیطی اختیار نوشتن نمی‌دهد. Path دلخواه، overlap، symlink/hardlink و تغییر فایل copy رد می‌شوند. قبل از نوشتن backup جدا و کنترل فضا وجود دارد. DDL و ledger داخل یک تراکنش‌اند. قطع فرایند با `os._exit` نیز آزموده شد.

## ۱۰. ledger

0001_research، version=1، expected_previous=0، checksum، زمان‌ها، app version، COMPLETE و schema fingerprint ثبت می‌شوند. `PRAGMA user_version` رزرو نشده است. checksum یا drift در جداول/triggerها باعث توقف می‌شود؛ IF NOT EXISTS اثبات سازگاری نیست. fingerprint نهایی: `edfa825de1b9349440932c1bd82a1d7b13a1fef10cdc023ca29eca7ea380d62e`.

## ۱۱. schema جدید

ERD، تمام ستون‌ها، PK/FK، indexها، SQL و triggerها در `RESEARCH_DATABASE_SCHEMA_FA.md` هستند. Decimal و واحد/scale داخل research-data-v1 بدون float ذخیره می‌شوند؛ inscode متن است. schema پیش‌نویس RC1 عیناً اجرا نشد: unknown، precision، ledger، immutability و provenance آن تکمیل شدند. Entry/score/gate فعلاً فقط placeholder نسخه‌دار NULL با دلیل کمبود داده‌اند.

## ۱۲. archive

ردیف کامل، PK نوع‌دار، store_id، logical key، hash، schema، محیط و علت حفظ می‌شوند. graph فرزندان قبل از purge ثبت و round-trip/hash آن کنترل می‌شود. هر خطا، تراکنش را برمی‌گرداند. retry duplicate آرشیو نمی‌سازد. مجموع منطقی hot+archive حفظ می‌شود. pending outbox و وابستگی‌های آن محافظت می‌شوند.

## ۱۳. cleanup

فایل‌های database.py، opportunity_store.py، intraday_volume.py، history.py و تمام مسیرهای قبلی **تغییر نکرده‌اند**. adapter جدید فقط روی copy آزمایش شده است؛ تمام مسیرهای حذف موجود در سیاست retention فهرست شده‌اند. برای اثرگذاری روی نگهداری واقعی، اتصال جداگانه به cleanup/upsert لازم است و در این مأموریت فعال نشده است.

## ۱۴. revision

محتوای یکسان dedup می‌شود و known_at نسخه قبلی بازنویسی نمی‌شود. اصلاح close=100 به 101 هر دو نسخه و parent را حفظ می‌کند. منبع/محیط ناسازگار یا parent نامعتبر رد می‌شود؛ cycle با trigger نیز کنترل می‌شود. تاریخچه legacy فاقد provenance با UNKNOWN ثبت می‌شود؛ fetched_at به known_at تبدیل نمی‌شود. full row قبلی پیش از upsert آزمایشی آرشیو می‌شود تا durable reference قدیمی هم حل شود.

## ۱۵. Point-in-Time

همان validatorهای مرحله ۲-ب، cutoff عملیاتی، received_at، known_at، published_at، observed_at و trading_date را کنترل می‌کنند. ترتیب insertion یا rowid ملاک نسخه مناسب نیست؛ زمان دسترسی معتبر ملاک است. تعارض هم‌زمان AMBIGUOUS است. replay بدون artifact اثبات نسخه تاریخی UNKNOWN می‌ماند. proof باید bytes ثبت‌شده با hash و binding به logical key/content hash همان revision داشته باشد؛ این کنترل اثبات اصالت بیرونی نیست. effective_date اختیاری query برای انتخاب دوره است، نه جایگزین زمان اطلاع.

## ۱۶. محیط

binding فیزیکی ذخیره‌ساز و محیط قرارداد هنگام write بررسی می‌شوند. actual/demo/summary مخلوط نمی‌شوند؛ UNKNOWN قرنطینه و قابل ذخیره است. `source=live` به actual ارتقا نمی‌یابد. alias فقط از هویت و منبع سازگار استفاده می‌کند؛ دو نامزد هم‌نام AMBIGUOUS می‌شوند. یک متغیر DATABASE_PATH نمی‌تواند capability را به بانک دیگر ببرد.

## ۱۷. durable reference

reference شامل store/table/PK/logical key/environment/content hash/schema hash/version است. در hot row تغییرکرده یا PK استفاده‌مجددشده، فقط نسخه دقیق آرشیو پذیرفته می‌شود. missing/hash mismatch خطاست. اتصال reference به run نیازمند منبع ثبت‌شده با artifact دقیق همان ردیف و زمان مجاز تا cutoff است. بازیابی میان دو فایل واقعیِ آزمایشی نیز تست شد؛ این یک FK سراسری یا تراکنش توزیع‌شده نیست.

## ۱۸. run immutable

چرخه DRAFT → FINALIZED/FAILED/ABORTED. finalization اتمی است و هویت، محیط، source/artifact، revision as-of، evidence، قواعد/مدل و referenceها بررسی می‌شوند. manifest نسخه‌دار شامل inputها، config، metadata، lineage و hash است. UPDATE/DELETE مستقیم SQL روی run نهایی و وابستگی‌های آن رد می‌شود. اصلاح تحلیل فقط run جدید با parent و علت است. ثبت اصلاحیه بعدی خروجی run قبلی را تغییر نمی‌دهد.

## ۱۹. نسخه مدل و قواعد

research_models تعریف/manifest مدل، نسخه، hash و source را نگه می‌دارد؛ همان نسخه با تعریف متفاوت رد می‌شود. research_rules نقش SCREEN/GATE/SCORE/SIZE/INFO، family، تعریف، source و config hash دارد. config کامل نوع‌دار نیز ذخیره می‌شود. run نسخه/hash پرامپت و مدل مرتبط را تثبیت می‌کند. هیچ موتور F/T/M یا تصمیم V5.1 اجرا نمی‌شود و آستانه مدل فعلی تغییر نکرده است.

## ۲۰. backup

Online Backup API با منبع read-only، بدون checkpoint/VACUUM. WAL فعال با تراکنش commit‌شده و نشده آزموده شد. dependencyها فقط فهرست صریح هستند. manifest شامل فایل/hash/حجم/schema/count/logical hash/integrity/FK/روش و محدودیت چندفایلی است. پشتیبان پیش‌مهاجرت جدا از فایل هدف است.

## ۲۱. rollback

ابزار جدید فقط فایل‌های افزوده این مرحله را حذف می‌کند و قبل از اولین تغییر، hash کل سورس مرجع و همه فایل‌های افزوده را کنترل می‌کند. تغییر کاربر باعث توقف است. روی کپی به نسخه ۱۱۱۸ آزمونی برگشت و همان suite دوباره اجرا شد؛ گزارش `rollback-after.xml`. ابزارهای قبلی و پشتیبان‌های اولیه بدون تغییر در بسته هستند. rollback کد rollback schema بانک نیست.

## ۲۲. restore

پشتیبان خراب پیش از restore رد می‌شود. restore واقعی در پوشه مستقل جدید انجام و schema/count/hash/integrity/FK و وابستگی‌ها مقایسه می‌شود. داده پس از زمان backup در منبع overwrite نمی‌شود. بازیابی آرشیو read-only است و پیام یا ردیف outbox زنده ایجاد نمی‌کند.

## ۲۳. concurrency

BEGIN IMMEDIATE، FK=ON و busy timeout محدود؛ دو migration، ثبت source/revision تکراری، reader/writer، timeout/retry، archive هم‌زمان با writer و finalization هم‌زمان آزموده شدند. قطع واقعی فرایند پیش از ledger/commit/finalize به داده نیمه‌کاره منتهی نشد. global atomicity میان فایل‌ها ادعا نشده است.

## ۲۴. امنیت

SQL پارامتری و identifier allowlist؛ payload schema allowlist؛ خطاها reason code و بدون داده خام/مسیر خصوصی. Public Reader نمی‌تواند copy migration یا repository writer را اجرا کند. guard شبکه در همه اجراها و فرایندهای فرزند فعال بود؛ هیچ بازار، Telegram یا سفارش واقعی اجرا نشد. این ابزارها جای sandbox مالک OS را نمی‌گیرند.

## ۲۵. ظرفیت

اندازه‌های مصنوعی ۱۰۰ و ۱۰۰۰ ردیف اندازه‌گیری شدند؛ اعداد زمان/حجم در `performance.json` هستند. logical union حفظ شد. sorting/hash inventory فعلاً حافظه متناسب با اندازه جدول می‌خواهد؛ ظرفیت بانک بزرگ واقعی و ویندوز اندازه‌گیری نشده است. کمبود فضا قبل از write آزموده شد؛ هیچ حذف خودکار backup/archive اضافه نشده است.

## ۲۶. آزمون‌ها

قبل: 1118 collected / 1118 passed. بعد: 1229 collected / 1229 passed. failed/errors/skipped/xfailed/xpassed همه صفر. 111 آزمون جدید؛ هیچ آزمون قبلی تغییر یا حذف/skip نشد. مراحل اولیه C.2=19، C.3=52، C.4=87 و آزمون‌های توسعه‌یافته C.5 در JUnitهای جدا ثبت‌اند؛ اجرای نهایی همه موارد جدید را پوشش می‌دهد. خطاهای حین توسعه شامل fixture نام واحد نادرست، انتظار error code و بررسی identifier در لیست خالی اصلاح شدند؛ از PASS نهایی برای پنهان‌کردن این سابقه استفاده نشده است. fixture نویسنده SQLite مصنوعی قبل از hash صریح بسته شد تا checkpoint ناشی از بستن دیرهنگام آن با تغییر منبع اشتباه نشود؛ بانک‌های موجود پروژه بدون تغییر بودند.

## ۲۷. Golden Baseline

۲۴/۲۴ خروجی تحلیلی، ورودی‌های golden و UI سه/یازده تب مطابق‌اند. ۱۵۷/۱۵۷ فایل مرجع و در نتیجه ۱۶ فایل حساس بدون تغییرند. سه FIX مرحله ۲-الف و چهار FIX مرحله ۲-ب و ۱۸۳ contract test آن حفظ شده‌اند. A01/A19/A21/A22/A24/A25 فقط در محدوده تعریف‌شده این مرحله پوشش داده شدند؛ ادعای فعال‌شدن تحلیل مالی کامل نداریم.

## ۲۸. معیارهای پذیرش

تمام PASSهای زیر به محیط آفلاین و copy-only محدودند. موارد unavailable در بخش محدودیت‌ها NOT TESTED هستند.

| معیار | موضوع | وضعیت | شاهد |
|---|---|---|---|
| C-AC01 | بسته مرجع ۱۱۱۸ تست احراز شده باشد. | PASS | source-preflight.json; 224 package checks in preflight |
| C-AC02 | Baseline پیش از تغییر موفق باشد. | PASS | before.xml: 1118 |
| C-AC03 | تمام ۲۴ خروجی تحلیلی حفظ شده باشند. | PASS | regression.json: 24/24 |
| C-AC04 | مدل‌ها و آستانه‌ها تغییر ناخواسته نکنند. | PASS | source-preflight.json: 157 unchanged |
| C-AC05 | معماری فقط در smart-money-scanner-pro2 توسعه یافته باشد. | PASS | all added source under existing project/research |
| C-AC06 | بانک عملیاتی موازی ایجاد نشده باشد. | PASS | migration.py: CopyWorkspace only; no operational research.db |
| C-AC07 | ذخیره‌سازهای موجود بازاستفاده شده باشند. | PASS | storage_inventory_detail.json: 5 copies of existing schemas |
| C-AC08 | Database Inventory کامل در محدوده منابع قابل دسترس باشد. | PASS | RESEARCH_STORAGE_INVENTORY.csv + storage_inventory_detail.json; unavailable resources explicit |
| C-AC09 | هیچ بانک واقعی تغییر نکرده باشد. | PASS | original-file-protection.json |
| C-AC10 | migration فقط روی کپی اجرا شده باشد. | PASS | MIG18..21 and SEC12 |
| C-AC11 | migration افزایشی و نسخه‌دار باشد. | PASS | MIG01..04; migration.py |
| C-AC12 | migration ledger و checksum معتبر باشد. | PASS | MIG10..12; research_migrations |
| C-AC13 | migration مجدد idempotent باشد. | PASS | MIG09 and MIG24 |
| C-AC14 | schema legacy بدون تخریب حفظ شده باشد. | PASS | storage_integrity.json |
| C-AC15 | row count و logical hash رکوردهای legacy حفظ شده باشند. | PASS | storage_integrity.json counts/hashes |
| C-AC16 | integrity_check موفق باشد. | PASS | MIG02_04_08_25; inspect_db |
| C-AC17 | foreign_key_check موفق باشد. | PASS | MIG02_04_08_25; inspect_db |
| C-AC18 | archive قبل از purge عملیاتی در محیط آزمون انجام شود. | PASS | ARC01..10 |
| C-AC19 | شکست archive باعث جلوگیری از purge شود. | PASS | ARC12_16_failure_atomic |
| C-AC20 | cascade history محفوظ بماند. | PASS | ARC01_07_10_20_roundtrip |
| C-AC21 | history revisionهای قبلی حفظ شوند. | PASS | history_revision_hot_copy + REV01_06_10 |
| C-AC22 | اصلاحیه موجب بازنویسی تاریخچه پژوهشی نشود. | PASS | history_revision_hot_copy; immutable triggers |
| C-AC23 | PIT query نسخه صحیح را انتخاب کند. | PASS | PIT01_05 + PIT09_registered_proof |
| C-AC24 | داده بعد از cutoff وارد تحلیل گذشته نشود. | PASS | PIT06_07_10_11_14; all Phase2B review-fix tests |
| C-AC25 | ambiguity بدون انتخاب حدسی مدیریت شود. | PASS | PIT12_ambiguity |
| C-AC26 | actual/demo/historical_summary/unknown تفکیک شوند. | PASS | REP06_23_env + original research isolation tests |
| C-AC27 | source=live بدون شواهد به actual تبدیل نشود. | PASS | history_revision_hot_copy UNKNOWN; Phase2B legacy provenance tests |
| C-AC28 | durable reference پس از cleanup قابل بازیابی باشد. | PASS | REP18_22_final_durable_copy + cross_store_reference_recovery |
| C-AC29 | داده پژوهشی نهایی immutable باشد. | PASS | REP16_18_immutability_sql; new_evidence_cannot_join_finalized_run |
| C-AC30 | run جدید lineage قابل ردیابی داشته باشد. | PASS | REP19_20_PIT15_parent_and_old_run |
| C-AC31 | model/rule/prompt/config version ثبت شود. | PASS | register_model_version/rule_version/create_run; model_version_conflict; prompt/config/input hashes |
| C-AC32 | validation برچسب‌های caller را مستقل بررسی کند. | PASS | REP02_03_24_quarantine |
| C-AC33 | Decimal و inscode بدون افت دقت حفظ شوند. | PASS | REP08_10_decimal_null_zero + REP01_04_09_11_14_26 |
| C-AC34 | backup سازگار و قابل بازیابی باشد. | PASS | BKP01_12_restore + BKP02_WAL |
| C-AC35 | restore واقعی روی کپی موفق باشد. | PASS | BKP01_12_restore + migration_backup_is_separate |
| C-AC36 | rollback migration پس از خطا موفق باشد. | PASS | MIG13_16_rollback + CON10_real_process_crash |
| C-AC37 | rollback کد به نسخه ۲-ب موفق باشد. | PASS | rollback-after.xml: 1118 |
| C-AC38 | rollback مراحل قبلی حفظ شده باشد. | PASS | backup-preservation.json + rollback-validation.json |
| C-AC39 | concurrency tests موفق باشند. | PASS | CON01_02_06, CON09, ARC22_real_writer_transaction, MIG24 |
| C-AC40 | شکست تراکنش داده نیمه‌کاره ایجاد نکند. | PASS | CON07_interrupted_finalization + CON10_real_process_crash |
| C-AC41 | کنترل کمبود فضای دیسک موفق باشد. | PASS | MIG23_disk_full; free_space; SQLite transaction rollback |
| C-AC42 | Local-Only بدون رگرسیون باشد. | PASS | original Local-Only tests + SEC12 + public_repository_denied |
| C-AC43 | سه FIX مرحله ۲-الف حفظ شوند. | PASS | all existing public_export contract/freshness/review-fix/closure tests |
| C-AC44 | چهار FIX مرحله ۲-ب حفظ شوند. | PASS | all 183 Phase2B contract tests and review fixes preserved |
| C-AC45 | تمام تست‌های موجود و جدید موفق باشند. | PASS | after.xml |
| C-AC46 | هیچ داده خصوصی در بسته Review نباشد. | PASS | package allowlist + privacy-validation.json |
| C-AC47 | هیچ شبکه، هشدار واقعی یا سفارش اجرا نشده باشد. | PASS | network-isolation.json |
| C-AC48 | هیچ تصمیم مالی ساختگی تولید نشده باشد. | PASS | reserved NULL financial payloads; no financial engine changes |
| C-AC49 | سیاست ظرفیت و محدودیت‌های باقی‌مانده مستند باشند. | PASS | performance.json + DATA_RETENTION_AND_ARCHIVE_POLICY_FA.md |
| C-AC50 | هیچ مرحله بعدی بدون تأیید اجرا نشده باشد. | PASS | no new stage/commit/push/deploy; git branch/head unchanged |

## ۲۹. وضعیت تعارض‌های ممیزی

| تعارض | نتیجه این مرحله | وضعیت عملیاتی |
|---|---|---|
| C02 | آرشیو قبل از purge با cascade و pending protection آزموده شد | اتصال به cleanup واقعی هنوز انجام نشده |
| C03 | revision و archive قبل از upsert آزمایشی | HistoryStore قدیمی بدون تغییر |
| C04 | binding و namespace و رد cross-environment | unique قدیمی بازنویسی نشد؛ داده نامعلوم UNKNOWN |
| C05 | PIT و artifact-bound replay proof | replay قدیمی خودکار actual نمی‌شود |

## ۳۰. محدودیت‌ها

- Windows Native: NOT TESTED; Windows junction behavior only guarded by available reparse metadata; no native claim.
- Actual user Windows database and market collection: NOT TESTED; unavailable/no collection authorized.
- Production activation: NO. Legacy cleanup/upsert/latest_only still unchanged and require separately approved integration.
- No global atomic snapshot/purge across DB files or artifacts. Per-file SQLite consistency; dependency file change detection only.
- Capabilities/immutable triggers protect API mistakes, not an OS owner able to alter files or drop triggers.
- Existing live labels remain UNKNOWN; historical attestation hashes do not prove external authenticity.
- ICU Persian calendar depends on the existing local ICU library; no download/fallback; prior limitation preserved.
- Retention storage grows permanently; measured synthetic sizes 100/1000 rows are not Windows production capacity guarantees.
- Recovery exports archived records read-only, never repopulates/requeues live alert outboxes.
- Backup uses explicit dependency list, not discovery of every private directory. Multi-file production writer coordination is future work.
- In-memory inventory/sort hashing uses memory proportional to table size; large real databases require separately measured capacity.
- Raw market/fundamental/NAV files missing here; no financial importer/decision engine/filter stage implemented.

## ۳۱. Windows

Windows Native، Actual User Database و Live Market Collection: **NOT TESTED**. path/reparse guard و فایل‌های راهنمای PowerShell وجود دارند؛ این امر جای آزمون native نیست. ICU موجود در Linux همان وابستگی قبلی است؛ در نبود آن خطای صریح و بدون دانلود داریم. تست روی Windows باید با بانک مصنوعی و guard شبکه آغاز شود.

## ۳۲. فایل‌ها

فقط فایل‌های جدید این مرحله اضافه شده‌اند. فهرست و هش در PHASE_2C_VALIDATION.json، SHA256SUMS.json و rollback manifest بسته هستند. هیچ diff الگوریتمی یا storage operational وجود ندارد. تمام تغییرات قبلی کاربر/مراحل پیشین حفظ شده‌اند.

## ۳۳. خارج از محدوده

دریافت داده بازار/کدال/NAV، importer مالی، ۱۹ فیلتر، valuation، F/T/M، BUY، رتبه‌بندی UI، collector ابری و مراحل بعد اجرا نشده‌اند.

## ۳۴. فعال‌سازی آینده

پس از بررسی مستقل و تأیید جداگانه: backup هماهنگ بانک واقعی، آزمون روی copy همان بانک در Windows، سیاست ظرفیت و محل backup پایدار، سپس اتصال محدود adapterها به retention/upsert محلی و آزمون prospective. هیچ دستور این مرحله بانک کاربر را به‌طور خودکار ارتقا نمی‌دهد.

## ۳۵. توقف

READY FOR REVIEW — production activation: NO. بسته شامل source، گزارش‌ها، JUnit، SHA256 و ابزار rollback است. بدون تأیید جداگانه وارد پیاده‌سازی بعدی، commit، push یا deploy نمی‌شویم.
