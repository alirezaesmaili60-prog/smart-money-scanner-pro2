"""Read-only local Streamlit view; the polling engine runs in a separate process."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

from config import Settings
from database import Database
from feature_view import expand_context, ESSENTIAL_COLUMNS, DAILY_COLUMNS, SAME_TIME_COLUMNS, STATUS_LABELS, REASON_LABELS


def latest_batch(rows: list[dict]) -> pd.DataFrame:
    """Select one snapshot rather than mixing historical ranks into the live table."""
    frame = pd.DataFrame(rows)
    if frame.empty or "timestamp" not in frame:
        return frame
    stamps = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    return frame.loc[stamps.eq(stamps.max())].copy()


def read_status(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def local_time(value: object) -> str:
    parsed = pd.to_datetime(value, utc=True, errors="coerce")
    if pd.isna(parsed):
        return "—"
    return parsed.tz_convert("Asia/Tehran").strftime("%Y-%m-%d %H:%M:%S")


def show_table(frame: pd.DataFrame, columns: dict[str, str], *, ranking: bool = False) -> None:
    if frame.empty:
        st.info("هنوز داده‌ای ثبت نشده است. موتور را در یک ترمینال جداگانه اجرا کنید.")
        return
    visible = frame[[key for key in columns if key in frame]].copy()
    if "timestamp" in visible:
        visible["timestamp"] = visible["timestamp"].map(local_time)
    translations={
        "history_status":{"ready":"آماده","pending":"در انتظار دریافت","unavailable":"ناموجود",
                          "insufficient":"کمتر از ۳۰ جلسه","stale":"سابقه قدیمی","invalid":"نامعتبر"},
        "transfer_risk":{"high":"هشدار قوی الگو","caution":"نیاز به احتیاط",
                         "not_flagged":"این الگو دیده نشد","unknown":"نامشخص"},
        "signal_confirmation":{"supported":"حجم تأیید؛ بدون هشدار این الگو","caution":"نیاز به احتیاط",
                               "weak_volume":"حجم کمتر از حد تکمیلی","unavailable":"اطلاعات ناکافی"},
    }
    for name,labels in translations.items():
        if name in visible:
            visible[name]=visible[name].map(lambda value:labels.get(value,"بررسی نشده" if pd.isna(value) else value))
    status_columns={"level_one_confirmation"} | {key for key in visible if key.endswith((".status","_status","_confirmation"))}
    for name in status_columns & set(visible.columns):
        if name in translations:continue
        visible[name]=visible[name].map(lambda value:"بررسی نشده" if pd.isna(value) else STATUS_LABELS.get(value,value))
    if "level_one_reasons" in visible:
        visible["level_one_reasons"]=visible["level_one_reasons"].map(lambda value:
            "بررسی نشده" if pd.isna(value) else "؛ ".join(REASON_LABELS.get(x,x) for x in str(value).split(";")))
    for name in ("same_time.same_time_clock_basis","same_time.same_time_share_basis"):
        if name in visible:
            visible[name]=visible[name].map(lambda value:"بررسی نشده" if pd.isna(value) else STATUS_LABELS.get(value,value))
    if "transfer_reason" in visible:
        labels={"institutional_supply_ge_80pct_with_real_net_buy":"عرضه حقوقی برآوردی حداقل ۸۰٪ همراه خالص خرید حقیقی",
                "real_buyers_le_3":"حداکثر ۳ خریدار حقیقی","price_change_abs_le_0_5pct":"تغییر قیمت حداکثر نیم درصد",
                "volume_ge_1_8x_30_sessions":"حجم حداقل ۱٫۸ برابر سابقه","aggregate_heuristic_not_proof":"الگوی آماری؛ اثبات نیست",
                "counterparties_unavailable":"طرف‌های معامله نامشخص","insufficient_data":"داده ناکافی"}
        visible["transfer_reason"]=visible["transfer_reason"].map(
            lambda value:"بررسی نشده" if pd.isna(value) else "؛ ".join(labels.get(x,x) for x in str(value).split(";")))
    if ranking:
        visible.insert(0, "رتبه", range(1, len(visible) + 1))
    st.dataframe(visible.rename(columns=columns), hide_index=True, use_container_width=True)


st.set_page_config(page_title="پایش محلی ورود پول حقیقی", page_icon="📊", layout="wide")
st.markdown("<style>h1,h2,h3,p{direction:rtl;text-align:right}</style>", unsafe_allow_html=True)
st.title("پایش محلی ورود پول حقیقی")
st.caption("مبالغ: تومان | زمان نمایش: تهران | امتیاز قاعده‌محور، بدون تضمین بازده")

settings = Settings.from_env()
guide_path=Path(__file__).resolve().parent/"OUTPUT_GUIDE_FA.md"
if guide_path.is_file():
    with st.expander("راهنمای فیلدها و خروجی برنامه"):
        st.markdown(guide_path.read_text(encoding="utf-8"))
level_one_guide=Path(__file__).resolve().parent/"docs"/"LEVEL_ONE_FA.md"
if level_one_guide.is_file():
    with st.expander("راهنمای شاخص‌های سطح ۱، تداوم و حجم هم‌ساعت"):
        st.markdown(level_one_guide.read_text(encoding="utf-8"))
with st.sidebar:
    st.subheader("اجرای محلی")
    st.caption("دریافت داده بازار فقط در فرایند مستقل موتور انجام می‌شود؛ این صفحه صرفاً داده‌های محلی را بازخوانی می‌کند.")
    st.caption("بازخوانی خودکار هر ۵ ثانیه")


@st.fragment(run_every=5.0)
def render() -> None:
    status = read_status(Path(settings.status_path))
    database_path = status.get("database_path")
    view_settings = settings
    if isinstance(database_path, str) and database_path.strip():
        # Engine-authored local state selects its actual demo/live database.
        view_settings = replace(settings, database_path=Path(database_path).expanduser().resolve())
    source = status.get("source", "unknown")
    if source == "demo":
        st.warning("حالت نمایشی: داده‌ها مصنوعی‌اند؛ هیچ اتصال زنده‌ای به بازار انجام نشده است.")

    with st.container(border=True):
        st.subheader("وضعیت موتور")
        st.write("منبع:", source)
        st.write("وضعیت:", status.get("state", "نامشخص"))
        success = status.get("last_success") or status.get("last_snapshot") or status.get("timestamp")
        st.write("آخرین چرخه موفق (تهران):", local_time(success))
        parsed = pd.to_datetime(status.get("last_snapshot") or success, utc=True, errors="coerce")
        if pd.notna(parsed):
            age = (datetime.now(timezone.utc) - parsed.to_pydatetime()).total_seconds()
            st.write("سن snapshot (ثانیه):", max(0, round(age)))
            if age > settings.max_data_age_seconds:
                st.error("داده کهنه است؛ موتور نباید سیگنال تازه صادر کند.")
        else:
            st.info("هنوز دریافت موفقی گزارش نشده است.")
        if status.get("warming_up"):
            st.info("حافظه پنجره‌های زمانی در حال تکمیل است.")
        if status.get("error"):
            st.error(str(status["error"]))
        if status.get("recording_file"):
            st.caption("فایل snapshotهای ورودی برای بازپخش آفلاین:")
            st.code(status["recording_file"], language=None)
        if source == "live":
            st.write("نمادهای تطبیق‌یافته / سهام طبقه‌بندی‌شده / وضعیت مجاز تأییدشده:",
                     status.get("matched_stocks", 0), "/", status.get("classified_stocks", 0),
                     "/", status.get("verified_active_stocks", 0))
            st.caption("پوشش رتبه‌بندی محدود به داده‌های معتبر دریافت‌شده است؛ پوشش کامل بازار تضمین نشده است.")
            if status.get("enrichment_errors"):
                st.warning("دریافت اطلاعات تکمیلی بعضی نمادها ناموفق بود؛ اطلاعات نامعلوم تأییدشده فرض نمی‌شود.")

    if not Path(view_settings.database_path).is_file():
        st.info("پایگاه داده هنوز ایجاد نشده است. ابتدا python app.py --demo را اجرا کنید.")
        return

    database = None
    try:
        database = Database(view_settings)
        sectors = latest_batch(database.read_table("sector_snapshots", limit=10000))
        stocks = latest_batch(database.read_table("stock_metric_logs", limit=10000))
        signals = pd.DataFrame(database.read_table("buy_signals", limit=1000))
    except Exception as exc:
        st.error(f"خواندن پایگاه داده ممکن نشد ({type(exc).__name__}). تنظیمات مسیر و اجرای موتور را بررسی کنید.")
        return
    finally:
        if database is not None:
            database.close()

    stocks=expand_context(stocks)
    signals=expand_context(signals)
    sector_tab, stock_tab, signal_tab, essential_tab, daily_tab, same_time_tab = st.tabs([
        "ورود پول صنایع", "رتبه‌بندی نمادها", "تاریخچه سیگنال‌ها", "شاخص‌های ضروری", "تداوم چندروزه", "حجم هم‌ساعت"])
    st.caption("جدول‌ها آخرین snapshot ذخیره‌شده را نشان می‌دهند؛ ثبت تاریخی، تأیید تازگی یا اعتبار معاملاتی فعلی نیست.")
    with sector_tab:
        st.subheader("صنایع با بیشترین ورود پول")
        if not sectors.empty and "net_real_inflow" in sectors:
            sectors = sectors.sort_values("net_real_inflow", ascending=False)
        show_table(sectors, {
            "sector_code": "کد صنعت", "sector_name": "صنعت",
            "total_turnover": "ارزش معاملات (تومان)", "net_real_inflow": "برآورد ورود پول روزانه",
            "inflow_5m": "ورود پول ۵ دقیقه", "inflow_10m": "ورود پول ۱۰ دقیقه",
            "momentum_ratio": "مومنتوم ۵ دقیقه", "quality": "کیفیت تجمیع", "timestamp": "زمان تهران",
        }, ranking=True)
    with stock_tab:
        st.subheader("رتبه‌بندی روزانه ورود پول حقیقی")
        if not stocks.empty and "net_real_inflow" in stocks:
            stocks = stocks.sort_values("net_real_inflow", ascending=False)
        show_table(stocks, {
            "symbol": "نماد", "sector_name": "صنعت", "sector_code": "کد صنعت",
            "level_one_confirmation": "تأیید سطح ۱", "smart_score": "امتیاز", "net_real_inflow": "برآورد ورود پول روزانه",
            "inflow_5m": "ورود پول ۵ دقیقه", "inflow_10m": "ورود پول ۱۰ دقیقه",
            "buyer_power": "قدرت خریدار", "per_capita_buy": "سرانه خرید (تومان)",
            "volume_ratio": "حجم / حجم مبنا", "last_price": "آخرین قیمت (ریال)",
            "change_percent": "تغییر قیمت %", "queue_status": "وضعیت صف",
            "average_volume_30d": "میانگین حجم ۳۰ جلسه قبل", "volume_ratio_30d": "حجم / میانگین ۳۰ جلسه",
            "history_sessions": "تعداد جلسات سابقه", "history_last_session": "آخرین جلسه سابقه",
            "history_status": "وضعیت سابقه حجم", "transfer_risk": "هشدار احتمال کدبه‌کد",
            "transfer_reason": "علت هشدار انتقال", "signal_confirmation": "تأیید تکمیلی",
            "quality": "کیفیت داده", "reason": "وضعیت شرایط", "timestamp": "زمان تهران",
        }, ranking=True)
        st.caption("نسبت حجم نمایش‌داده‌شده از حجم مبنا استفاده می‌کند؛ مقایسه با ۳۰ جلسه قبل در ستون جداگانه است. این نسبت روز کامل را مبنا می‌گیرد؛ تعدیل ساعت روز ندارد.")
    with signal_tab:
        st.subheader("سیگنال‌های ثبت‌شده و علت صدور")
        st.caption("تأیید تکمیلی: supported = حجم حداقل ۱٫۸ برابر سابقه و بدون هشدار این الگو؛ caution = احتیاط؛ weak_volume = حجم کمتر؛ unavailable = اطلاعات ناکافی. این‌ها تضمین سود یا نبود کدبه‌کد نیستند.")
        show_table(signals, {
            "timestamp": "زمان تهران", "symbol": "نماد", "sector_code": "کد صنعت",
            "trigger_price": "قیمت محرک (ریال)", "smart_score": "امتیاز",
            "buyer_power": "قدرت خریدار", "per_capita_buy": "سرانه خرید (تومان)",
            "volume_ratio": "حجم / حجم مبنا", "net_real_inflow": "ورود پول (تومان)",
            "level_one_confirmation": "تأیید سطح ۱", "level_one_reasons": "علت تأیید سطح ۱",
            "wave": "موج", "reason": "علت", "entry_status": "وضعیت بررسی",
            "average_volume_30d": "میانگین حجم ۳۰ جلسه قبل", "volume_ratio_30d": "حجم / میانگین ۳۰ جلسه",
            "history_sessions": "تعداد جلسات سابقه", "history_last_session": "آخرین جلسه سابقه",
            "history_status": "وضعیت سابقه حجم", "transfer_risk": "هشدار احتمال کدبه‌کد",
            "transfer_reason": "علت هشدار انتقال", "signal_confirmation": "تأیید تکمیلی",
            "alert_status": "ارسال تلگرام",
        })

    with essential_tab:
        st.subheader("شاخص‌های سطح ۱ و تداوم داخل‌روزی")
        st.caption("نسبت سهم مشارکت و ورود/ارزش به صورت کسر نمایش داده می‌شوند؛ مثلاً ۰٫۲ یعنی ۲۰٪. شناوری بدون منبع معتبر ناموجود می‌ماند. تأیید سطح ۱ برچسب تکمیلی است و امتیاز یا شروط قبلی را حذف نمی‌کند.")
        show_table(stocks,ESSENTIAL_COLUMNS)
    with daily_tab:
        st.subheader("تداوم در جلسات کامل قبل؛ امروز در جمع‌ها نیست")
        st.caption("جمع‌های پول از جلسات کامل قبل‌اند؛ نسبت حجم/ارزش/تعداد، مقدار امروز را با میانگین قبل مقایسه می‌کند. نبود روز تطبیق‌یافته یا شکست مرجع قیمت با صفر پر نمی‌شود.")
        show_table(stocks,DAILY_COLUMNS)
    with same_time_tab:
        st.subheader("حجم تجمعی امروز در مقایسه با ساعت مشابه جلسات قبل")
        st.info("این مقایسه به ثبت سابقه داخل‌روزی نیاز دارد؛ پیش‌فرض حداقل ۵ جلسه از حداکثر ۲۰ جلسه مشاهده‌شده است. نمونه روزانه جای سابقه هم‌ساعت را نمی‌گیرد. داده فعلی یا آینده وارد میانگین نمی‌شود.")
        show_table(stocks,SAME_TIME_COLUMNS)


render()
