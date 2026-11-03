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

    sector_tab, stock_tab, signal_tab = st.tabs(["ورود پول صنایع", "رتبه‌بندی نمادها", "تاریخچه سیگنال‌ها"])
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
            "smart_score": "امتیاز", "net_real_inflow": "برآورد ورود پول روزانه",
            "inflow_5m": "ورود پول ۵ دقیقه", "inflow_10m": "ورود پول ۱۰ دقیقه",
            "buyer_power": "قدرت خریدار", "per_capita_buy": "سرانه خرید (تومان)",
            "volume_ratio": "حجم / حجم مبنا", "last_price": "آخرین قیمت (ریال)",
            "change_percent": "تغییر قیمت %", "queue_status": "وضعیت صف",
            "quality": "کیفیت داده", "reason": "وضعیت شرایط", "timestamp": "زمان تهران",
        }, ranking=True)
        st.caption("نسبت حجم نمایش‌داده‌شده از حجم مبنا استفاده می‌کند؛ میانگین ۳۰ جلسه در این نسخه موجود نیست.")
    with signal_tab:
        st.subheader("سیگنال‌های ثبت‌شده و علت صدور")
        show_table(signals, {
            "timestamp": "زمان تهران", "symbol": "نماد", "sector_code": "کد صنعت",
            "trigger_price": "قیمت محرک (ریال)", "smart_score": "امتیاز",
            "buyer_power": "قدرت خریدار", "per_capita_buy": "سرانه خرید (تومان)",
            "volume_ratio": "حجم / حجم مبنا", "net_real_inflow": "ورود پول (تومان)",
            "wave": "موج", "reason": "علت", "entry_status": "وضعیت بررسی",
            "alert_status": "ارسال تلگرام",
        })


render()
