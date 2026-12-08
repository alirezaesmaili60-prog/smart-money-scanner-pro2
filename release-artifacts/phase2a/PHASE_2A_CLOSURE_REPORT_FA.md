# گزارش بستن نهایی مرحله۲-الف — FIX-03

وضعیت: **READY FOR REVIEW**. تاریخ: ۲۰۲۶-۱۲-۰۸، Asia/Tehran. همان working tree در smart-money-scanner-pro2 / level-one-preview با HEAD c732274f431edafc14608fdeef24753f0b5d50fb؛ بدون commit، push، deploy، migration، دریافت واقعی یا مرحله۲-B.

## علت و بازتولید قبل اصلاح

در کپی قبل از تغییر، episode با stage=insufficient_data، last_observed_at هم‌زمان فایل و payload شامل trigger_price تاریخی، بدون last_price یا evidence مالی، به FRESH رسید. market_clocks trigger_price را با قیمت مشاهده‌شده یکسان فرض و مرحله داده‌ناکافی را از نامزدهای freshness حذف نمی‌کرد؛ timestamp ذخیره‌شده قبلی نیز می‌توانست همراه check جدید باقی بماند. بازتولید در validation/reproduction-before.json بسته موجود است.

## رفتار بعد اصلاح

فقط شاخه فرصت در market_clocks تغییر کرد. stage باید watch/entry/weakened باشد؛ insufficient_data/expired/invalidated به‌تنهایی شاهد تازگی نیستند. payload.observed_at باید موجود، aware و معادل last_observed_at رکورد باشد؛ این همان ارتباط موجود بین observed_at producer و last_observed_at store است. checked_at، stage_at، payload.timestamp، ساعت Export یا trigger/invalidation/range هیچ‌کدام جای مشاهده واقعی را نمی‌گیرند.

شاهد مالی فعلی شامل last_price مثبت و finite یا net_real_inflow عددی finite (حتی منفی/صفر) یا buyer_power غیرمنفی finite است. شرط خرید، آستانه قدرت، مثبت‌بودن جریان یا توصیه معاملاتی جدید اضافه نشده است. فقط قیمت محرک یا سطح ابطال تاریخی کافی نیست. مشاهده قدیمی معتبر STALE می‌شود؛ داده ناکافی/سطوح تنها NO DATA هستند؛ DEMO/UNKNOWN_SOURCE قواعد مستقل قبلی را دارند.

stock و sector مستقل، در حلقه‌های قبلی بدون تغییر بررسی می‌شوند؛ فرصت داده‌ناکافی یا terminal نه freshness آن‌ها را وتو می‌کند و نه حذف می‌شود. تمام episodeها در خروجی تاریخی/نمایشی حفظ می‌شوند. opportunity_store، opportunities، مدل‌ها و بانک هیچ تغییری ندارند.

## تست‌ها

Baseline پیش از اصلاح: 909 collected / 909 passed / صفر failed/skipped/xfail، 39.77s.

پس از اصلاح: 935 collected / 935 passed / 0 failed / 0 skipped / صفر xfailed، 41.10s.

۲۶ حالت جدید در tests/test_public_export_closure.py شامل insufficient با trigger، watch/entry/weakened با فقط سطوح تاریخی، قیمت/مشاهده معتبر، نبود یا ناهماهنگی ساعت مشاهده، ساعت check/stage تازه بدون مشاهده، فرصت داده‌ناکافی کنار stock و sector تازه، expired/invalidated، مشاهده کهنه، جریان منفی/صفر معتبر و حفظ DEMO/UNKNOWN است. تست‌های قبل، Empty Export، Semantic Validation، A01 با ۲۴ hash تحلیلی و UI، و A24/عدم شبکه همگی دوباره اجرا شدند. golden و harness قبلی تغییر نکردند.

اجرا از کپی /tmp/tse-phase2a-closure/after، با PYTHONDONTWRITEBYTECODE=1، بدون pytest cache و با sitecustomize مسدودکننده socket/DNS/UDP بود. هیچ HTTP/Telegram واقعی اجرا نشد. Native Windows/بازار واقعی همچنان NOT TESTED است.

## فایل‌ها و هش

تنها فایل production تغییرکرده public_export.py است. فایل تست جدید و سه گزارش مرحله به‌روزرسانی، و همین گزارش ایجاد شدند. هش سورس و تست در زیر آمده؛ هش همه فایل‌ها، شامل گزارش‌ها، در SHA256SUMS.json و applied_sha256 manifest Rollback بسته درج شده است (هش خود این گزارش را درون خودش قرار نمی‌دهیم).

public_export.py SHA256: 5b63a046e7b10970a9e8eaa41c63cb801b69a7eb9524366b6bbf77000c25516e

tests/test_public_export_closure.py SHA256: 9b2e1598429d3df0a6e555aaeb30731ed64e91160d8b94b971ef27005698d50b

## Rollback و توقف

Rollback جدید ۳۹ فایل با همان originals پیش از کل مرحله۲-الف، روی کپی برای بازگردانی کامل و امتناع بدون نوشتن هنگام user-edit آزموده شده است. بسته/manifest اولیه۳۵ و نسخه اصلاحی۳۷ و پشتیبان‌های قبلی دست‌نخورده‌اند. before_closure پشتیبان تکمیلی فایل‌های تغییرکرده قبل این اصلاح است. روی پروژه/بانک اصلی rollback اجرا نشده است.

این بسته فقط Review محلی است؛ Release قبلی گیت‌هاب تغییر نکرده است. hash کنترل یکپارچگی، نه احراز ناشر است. timestampهای خوداظهارشده در Export جای تضمین صحت منبع را نمی‌گیرند. تعریف تازگی و۹۰ثانیه/جلسه قبلی حفظ شده‌اند. هیچ الگوریتم یا تصمیم خرید جدید فعال نشده است. اینجا پایان FIX-03 است؛ مرحله بعد و انتشار اجرا نشده‌اند.
