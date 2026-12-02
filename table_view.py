"""Shared table presentation; importing it never starts a dashboard or engine."""
import pandas as pd
import streamlit as st
from accumulation_view import STATES as ACCUMULATION_STATES, REASONS as ACCUMULATION_REASONS, CONFIRMATIONS as ACCUMULATION_CONFIRMATIONS
from feature_view import STATUS_LABELS, REASON_LABELS, ENTRY_STATUS_LABELS, ENTRY_REASON_LABELS

def local_time(value: object) -> str:
    parsed = pd.to_datetime(value, utc=True, errors="coerce")
    if pd.isna(parsed):
        return "—"
    return parsed.tz_convert("Asia/Tehran").strftime("%Y-%m-%d %H:%M:%S")


def show_table(frame: pd.DataFrame, columns: dict[str, str], *, ranking: bool = False, empty_message: str | None = None) -> None:
    if frame.empty:
        st.info(empty_message or "هنوز داده‌ای ثبت نشده است. موتور را در یک ترمینال جداگانه اجرا کنید.")
        return
    visible = frame[[key for key in columns if key in frame]].copy()
    for name in ("timestamp","entry.asof","entry.assessed_at","accumulation.asof","accumulation.assessed_at","last_observed_at","state_timestamp"):
        if name in visible:visible[name]=visible[name].map(local_time)
    translations={
        "entry.status":ENTRY_STATUS_LABELS,
        "accumulation.state":ACCUMULATION_STATES,"accumulation.confirmation":ACCUMULATION_CONFIRMATIONS,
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
    if "accumulation.reasons" in visible:
        visible["accumulation.reasons"]=visible["accumulation.reasons"].map(lambda value:
            "بررسی نشده" if pd.isna(value) else "؛ ".join(ACCUMULATION_REASONS.get(x,x) for x in str(value).split(";")))
    if "entry.reasons" in visible:
        visible["entry.reasons"]=visible["entry.reasons"].map(lambda value:
            "بررسی نشده" if pd.isna(value) else "؛ ".join(ENTRY_REASON_LABELS.get(x,x) for x in str(value).split(";")))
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
