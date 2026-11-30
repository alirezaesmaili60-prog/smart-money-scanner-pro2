"""Read-only local Streamlit view; the polling engine runs in a separate process."""
from __future__ import annotations

import json
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

from config import Settings
from database import Database
from accumulation_view import COLUMNS as ACCUMULATION_COLUMNS, STATES as ACCUMULATION_STATES, CONFIRMATIONS as ACCUMULATION_CONFIRMATIONS, REASONS as ACCUMULATION_REASONS
from feature_view import expand_context, ESSENTIAL_COLUMNS, DAILY_COLUMNS, SAME_TIME_COLUMNS, STATUS_LABELS, REASON_LABELS, ENTRY_COLUMNS, ENTRY_STATUS_LABELS, ENTRY_REASON_LABELS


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
    for name in ("timestamp","entry.asof","entry.assessed_at","accumulation.asof","accumulation.assessed_at"):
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


LIFECYCLE_LABELS={"initial":"نامزد اولیه","confirmed":"تأییدشده","weakened":"تضعیف‌شده",
                  "invalidated":"باطل‌شده","expired":"منقضی‌شده"}
LIFECYCLE_REASONS={
    "initial_candidate":"ثبت نامزد اولیه","level_one_confirmed":"تأیید سطح ۱ برقرار است",
    "confirmation_upgrade":"ارتقای تأیید","thresholds_not_met":"شروط اولیه برقرار نیست",
    "confirmation_lost":"تأیید تکمیلی از دست رفته","data_unavailable":"داده تازه در دسترس نیست",
    "invalid_data":"داده نامعتبر","negative_5m_inflow":"ورود پول ۵ دقیقه منفی شده",
    "nonpositive_daily_inflow":"ورود روزانه مثبت نیست","buy_queue_locked":"صف خرید قفل‌شده",
    "queue_locked":"صف خرید قفل‌شده","session_closed":"پایان جلسه معاملاتی",
    "outside_trading_session":"خارج از ساعت معاملات","trading_day_changed":"جلسه معاملاتی تغییر کرده",
    "legacy_observation":"بررسی جدید سیگنال قدیمی","not_confirmed":"تأیید تکمیلی برقرار نیست",
    "initial_conditions_and_level_one_confirmed":"صدور با تأیید سطح ۱",
    "level_one_not_confirmed":"تأیید سطح ۱ هنوز برقرار نیست",
    "quality_not_verified":"کیفیت تأیید نشده","observed_locked_buy_queue":"صف خرید قفل‌شده مشاهده شد",
    "observed_negative_5m_inflow":"خروج پول ۵ دقیقه مشاهده شد",
    "observed_nonpositive_daily_inflow":"ورود روزانه مثبت نیست",
    "current_conditions_and_level_one_confirmed":"شروط فعلی و تأیید سطح ۱ برقرارند",
    "initial_conditions_no_longer_pass":"شروط اولیه از دست رفته",
    "level_one_no_longer_confirmed":"تأیید سطح ۱ از دست رفته",
    "awaiting_level_one_confirmation":"در انتظار تأیید سطح ۱",
    "legacy_current_observation":"بررسی تازه سیگنال قدیمی",
    "superseded_by_new_wave":"موج جدید جایگزین شده","missing_symbol":"نماد در دریافت اخیر نیست",
    "session_ended":"پایان جلسه معاملاتی","stale_observation":"مشاهده قبلی کهنه شده",
}


def lifecycle_reason(value):
    if pd.isna(value):return "—"
    return "؛ ".join(" / ".join(LIFECYCLE_REASONS.get(token,REASON_LABELS.get(token,STATUS_LABELS.get(token,token)))
                    for token in part.split(":")) for part in str(value).split(";"))


def lifecycle_table(rows,*,events=False):
    enriched=[]
    for row in rows:
        value=dict(row)
        try:
            evidence=json.loads(value.get("evidence_json") or "{}")
            if isinstance(evidence,dict):
                value["entry_quality_json"]=evidence.get("entry_quality_json")
                value["accumulation_json"]=evidence.get("accumulation_json")
        except (ValueError,TypeError):pass
        enriched.append(value)
    frame=expand_context(pd.DataFrame(enriched))
    if frame.empty:
        st.info("هنوز رویدادی برای چرخه عمر سیگنال ثبت نشده است؛ سابقه صدور اولیه جدا حفظ می‌شود.")
        return
    columns={"signal_id":"شناسه سیگنال","symbol":"نماد","sector_code":"کد صنعت","trading_day":"جلسه صدور",
             "state":"وضعیت","previous_state":"وضعیت قبلی","reason":"علت",
             "trigger_price":"قیمت مشاهده‌شده (ریال)","level_one_confirmation":"تأیید سطح ۱",
             "last_observed_at":"آخرین مشاهده (تهران)","timestamp":"آخرین بررسی (تهران)",
             "state_timestamp":"زمان تغییر وضعیت (تهران)","alert_status":"ارسال هشدار",
             "accumulation.state":"وضعیت انباشت و شکست",
            "entry.entry_score":"امتیاز کیفیت ورود (۰–۱۰۰)","entry.status":"وضعیت بررسی ورود"}
    if events:columns["timestamp"]="زمان رویداد (تهران)"
    if "entry.status" in frame:
        frame["entry.status"]=frame["entry.status"].map(lambda value:ENTRY_STATUS_LABELS.get(value,value))
    if not events and "last_observed_at" in frame:
        stamps=pd.to_datetime(frame["last_observed_at"],utc=True,errors="coerce")
        frame["observed_age_seconds"]=(datetime.now(timezone.utc)-stamps).dt.total_seconds().clip(lower=0).round()
        columns["observed_age_seconds"]="سن آخرین مشاهده (ثانیه)"
    for key in ("state","previous_state"):
        if key in frame:
            frame[key]=frame[key].map(lambda value:LIFECYCLE_LABELS.get(value,"—" if pd.isna(value) else value))
    if "reason" in frame:
        frame["reason"]=frame["reason"].map(lifecycle_reason)
    for key in ("last_observed_at","timestamp","state_timestamp"):
        if key in frame:frame[key]=frame[key].map(local_time)
    visible=frame[[key for key in columns if key in frame]].rename(columns=columns)
    st.dataframe(visible,hide_index=True,use_container_width=True)


@st.cache_data(ttl=300,show_spinner=False)
def known_symbol_catalog(database_path):
    return dashboard_database(database_path).known_symbols()


@st.cache_resource(show_spinner=False)
def dashboard_database(database_path):
    # Initialize/migrate once, rather than taking the schema/WAL lock every 5s.
    return Database(replace(Settings.from_env(), database_path=Path(database_path)))


def database_revision(path):
    revision=[]
    for filename in (str(path),str(path)+'-wal'):
        try:
            stat=Path(filename).stat();revision.append((stat.st_ino,stat.st_size,stat.st_mtime_ns))
        except OSError:revision.append(None)
    return tuple(revision)


@st.cache_data(ttl=5,max_entries=8,show_spinner=False)
def opportunity_snapshot(database_path,revision,source):
    from opportunity_store import read_opportunities
    return read_opportunities(database_path,source)


@st.cache_data(ttl=30,max_entries=8,show_spinner=False)
def dashboard_snapshot(database_path,revision,trading_day):
    database=dashboard_database(database_path)
    stocks=pd.DataFrame(database.latest_snapshot('stock_metric_logs'))
    from config import TEHRAN
    observed_day=(pd.to_datetime(stocks.iloc[0]['timestamp'],utc=True).tz_convert(TEHRAN).date().isoformat()
                  if not stocks.empty else trading_day)
    return dict(sectors=pd.DataFrame(database.latest_snapshot('sector_snapshots')),
        stocks=expand_context(stocks),
        signals=expand_context(pd.DataFrame(database.read_table('buy_signals',limit=1000))),
        states=database.latest_signal_states(limit=1000),
        management_states=database.management_signal_states(observed_day),
        events=database.signal_events(limit=1000),
        summary=database.observation_summary(datetime.fromisoformat(trading_day+'T12:00:00+03:30')))


def render_refresh_summary(status, snapshot, view_settings):
    from collections import Counter
    now=datetime.now(timezone.utc)
    summary=snapshot['summary']
    left,middle,right=st.columns(3)
    left.metric('آخرین داده ذخیره‌شده بازار',local_time(summary['latest_stock_timestamp']))
    middle.metric('آخرین صدور سیگنال',local_time(summary['last_signal_timestamp']))
    right.metric('سیگنال‌های ثبت‌شده امروز',summary['signals_today'])
    st.caption('تاریخچه سیگنال فقط با صدور یک نامزد جدید ردیف تازه می‌گیرد؛ قیمت و زمان ردیف‌های قبلی بازنویسی نمی‌شوند. تغییر وضعیت آن‌ها در تب «وضعیت جاری سیگنال‌ها» است.')
    parsed=pd.to_datetime(summary['latest_stock_timestamp'],utc=True,errors='coerce')
    fresh=pd.notna(parsed) and -view_settings.max_source_skew_seconds <= (now-parsed.to_pydatetime()).total_seconds() <= view_settings.max_data_age_seconds
    if status.get('source')=='live' and status.get('state')=='running' and fresh:
        st.success('داده بازار تازه است. ثابت ماندن تاریخچه به‌تنهایی نشانه توقف برنامه نیست؛ ممکن است نامزد جدیدی همه شروط صدور را نگذرانده باشد.')
    elif status.get('source')=='live' and status.get('state')=='running':
        st.error('وضعیت ذخیره‌شده موتور running است، اما داده بازار تازه تأیید نشده؛ این عبارت به‌تنهایی زنده بودن موتور را ثابت نمی‌کند.')
    st.caption('آخرین بازخوانی این صفحه: '+local_time(now)+' | RUNNING بالای مرورگر به اجرای صفحه مربوط است؛ دریافت بازار فرایند جداگانه‌ای دارد.')
    stocks=snapshot['stocks']
    eligible=int(stocks['eligible'].eq(1).sum()) if 'eligible' in stocks else 0
    ready=int((stocks['inflow_5m'].notna() & stocks['inflow_10m'].notna()).sum()) if {'inflow_5m','inflow_10m'}<=set(stocks) else 0
    rejected=Counter()
    for row in stocks.to_dict('records'):
        if row.get('eligible')==1:continue
        rejected.update(set(str(row.get('reason') or '').replace(',',';').split(';'))-{''})
    counts=dict(stocks=len(stocks),eligible=eligible,
        verified_active_stocks=status.get('verified_active_stocks'),
        window_ready_stocks=ready,rejection_counts=dict(rejected))
    if status.get('warming_up'):
        st.info('پنجره‌های زمانی بعضی نمادها هنوز کامل نیستند؛ این پیام به معنی توقف همه تحلیل‌ها نیست. بعد از شروع موتور، تشکیل سابقه ۵ و ۱۰ دقیقه‌ای به زمان نیاز دارد.')
    st.caption(f"نمادهای آخرین دریافت: {len(stocks)} | عبور از شروط اولیه همین دریافت: {eligible} | مجاز تأییدشده: {status.get('verified_active_stocks','نامشخص')}. تأیید وضعیت مجاز با ظرفیت محدود و چرخشی انجام می‌شود؛ تعداد کم به‌تنهایی خطا نیست.")
    with st.expander('گزارش کوتاه وضعیت برای بررسی مشکل'):
        labels={'not_verified_tradable':'وضعیت مجاز معامله تأیید نشده','instrument_unverified':'نوع ابزار تأیید نشده',
                'sector_or_exceptional_inflow':'شرط صنعت یا ورود مستقل برقرار نیست',
                'buyer_power':'قدرت خریدار به حد لازم نرسیده','per_capita_buy':'سرانه خرید به حد لازم نرسیده',
                'volume_ratio':'نسبت حجم به حد لازم نرسیده','entry_price_range':'قیمت خارج از بازه ورود',
                'positive_5m_inflow_required':'ورود پول مثبت ۵ دقیقه‌ای موجود نیست',
                'buy_queue_locked':'صف خرید قفل است','buy_queue_unknown':'اطلاعات صف کافی نیست'}
        st.write('پنجره ۵ و ۱۰ دقیقه کامل:',ready,'از',len(stocks))
        for reason,count in rejected.most_common(5):st.write(labels.get(reason,reason)+': '+str(count)+' نماد')
        report=dict(database_path=str(view_settings.database_path),status_path=str(settings.status_path),
                    state=status.get('state'),source=status.get('source'),last_poll=status.get('last_poll'),
                    last_success=status.get('last_success'),last_snapshot=status.get('last_snapshot'),
                    error=status.get('error'),summary=summary,counts=counts)
        st.code(json.dumps(report,ensure_ascii=False,indent=2,default=str),language='json')


def collect_history_task(key):
    from background_history import cancel_study
    from accumulation_history import merge_reports
    task=st.session_state.get('accumulation_history_task')
    if not task:return
    if task['key']!=key:
        cancel_study(task)
        del st.session_state['accumulation_history_task']
        return
    if not task['future'].done():return
    del st.session_state['accumulation_history_task']
    try:
        report=task['future'].result()
        old=st.session_state.get('accumulation_history_result')
        same=old is not None and old['key']==key
        if task['kind']=='patch':
            if not same:return
            old.update(report=merge_reports(old['report'],report),progress=task['progress'])
        else:
            st.session_state['accumulation_history_result']=dict(key=key,report=report,
                job_id=old.get('job_id') if same else None,
                progress=old.get('progress') if same else None,
                fetch_requested=old.get('fetch_requested',False) if same and not task.get('force') else False,
                calculated_at=time.monotonic())
        st.session_state.pop('accumulation_history_failure',None)
    except Exception as exc:
        st.session_state['accumulation_history_failure']=dict(key=key,at=time.monotonic(),kind=type(exc).__name__)


def render_management_strict(stocks, signal_states, status, view_settings):
    from management_view import management_candidates, COLUMNS, DETAIL_COLUMNS, GROUPS
    result = management_candidates(stocks, signal_states, status, view_settings)
    candidates = result['rows']
    st.subheader("داشبورد مدیریتی بررسی خرید")
    st.caption("فقط همگرایی شروط فعلی موتور، تأیید سطح ۱، کیفیت کامل ورود و سیگنال جاری تأییدشده نمایش داده می‌شود. این فهرست برای بررسی خرید است؛ سفارش ارسال نمی‌کند و تضمین بازده نیست.")
    left, middle, right = st.columns(3)
    left.metric("نامزدهای فعلی بررسی خرید", len(candidates))
    right.metric("نمادهای آخرین دریافت", result['counts']['checked'])
    daily_breaks = (candidates['management_group_code'].isin({'breakout_confirmed', 'breakout_retest'}).sum()
                    if not candidates.empty else 0)
    middle.metric("همراه شکست روزانه تأییدشده", int(daily_breaks))
    with st.expander("مبنای انتخاب و علت خالی بودن فهرست"):
        counts = result['counts']
        st.write(f"شروط اولیه: {counts['eligible']} نماد؛ همراه تأیید سطح ۱: {counts['level_one']}؛ همراه کیفیت کامل ورود: {counts['entry_ready']}؛ دارای سیگنال معتبر و داده تازه: {counts['current']}.")
        st.caption("این شمارش‌ها زنجیره فیلترها در آخرین داده ذخیره‌شده‌اند؛ تعداد نهایی فقط اعتبار فعلی را نشان می‌دهد. امتیاز بالا به‌تنهایی کافی نیست و آستانه امتیاز تازه‌ای اضافه نشده است.")
        st.caption("تأیید سطح ۱ شامل تداوم داخل‌روزی، تداوم چندروزه، حجم هم‌ساعت و نبود هشدار الگوی انتقال است. نسبت حجم ۳۰ جلسه یک شاهد جداست و جای حجم هم‌ساعت را نمی‌گیرد.")
        st.caption("انباشت احتمالی و نزدیکی به سقف محدوده به‌تنهایی خرید نیستند. شواهد شکست فقط از تحلیل جاری موتور اضافه می‌شوند؛ محاسبه تاریخی انباشت به این فهرست سیگنال زنده اضافه نمی‌کند.")
    if result['blocker']:
        st.info(result['blocker'])
        return
    if candidates.empty:
        st.info("اکنون نمادی با همه تأییدهای لازم و سیگنال جاری معتبر وجود ندارد. شمارش مراحل بالا و تب‌های جزئیات، علت کمبود تأییدها را نشان می‌دهند.")
        return
    industries = sorted(candidates['sector_name'].dropna().astype(str).unique())
    left, right = st.columns(2)
    industry = left.selectbox("فیلتر صنعت", ['همه صنایع', *industries], key='management_industry')
    groups = [key for key in GROUPS if key in set(candidates['management_group_code'])]
    group = right.selectbox("فیلتر نوع تأیید", ['all', *groups],
                            format_func=lambda key: 'همه تأییدها' if key == 'all' else GROUPS[key],
                            key='management_group')
    visible = candidates
    if industry != 'همه صنایع':visible = visible[visible['sector_name'] == industry]
    if group != 'all':visible = visible[visible['management_group_code'] == group]
    if visible.empty:
        st.info("برای ترکیب این فیلترها نمادی وجود ندارد.")
        return
    show_table(visible, COLUMNS, ranking=True)
    st.caption("مرتب‌سازی با امتیاز ورود پول و سپس کیفیت ورود است؛ امتیازها احتمال سود نیستند. آخرین قیمت مشاهده‌شده است و قیمت اجرای سفارش را تعیین نمی‌کند.")
    st.caption("شکست اولیه داخل روز با شکست تأییدشده جلسه کامل متفاوت است. انباشت و شکست شرط الزامی مسیر مستقل ورود پول نیستند؛ نبود این تأیید به معنی تأیید انباشت نیست.")
    csv_frame = visible[[key for key in COLUMNS if key in visible]].copy()
    csv_frame['entry.asof'] = csv_frame['entry.asof'].map(local_time)
    # Symbols and industry labels come from external metadata; export as text in spreadsheets.
    for column in csv_frame.select_dtypes(include=['object', 'string']).columns:
        csv_frame[column] = csv_frame[column].map(lambda value:
            "'" + value if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')) else value)
    st.download_button("دریافت همین فهرست CSV", data=csv_frame.rename(columns=COLUMNS).to_csv(index=False).encode('utf-8-sig'),
                       file_name='management_buy_candidates.csv', mime='text/csv', key='download_management_candidates')
    with st.expander("شواهد مؤثر در تأیید هر نماد"):
        options = dict(zip(visible['inscode'].astype(str), visible['symbol']))
        selected = st.selectbox("نماد برای مشاهده دلایل", list(options),
                                format_func=lambda code: f"{options[code]} — {code}", key='management_symbol')
        row = visible.loc[visible['inscode'].astype(str) == selected].iloc[0]
        st.write("دلیل حضور: شروط اولیه موتور، تداوم ورود پول، حجم هم‌ساعت، بررسی الگوی انتقال و حدود مرجع ورود هم‌زمان تأیید شده‌اند؛ وضعیت جاری سیگنال نیز تأییدشده است.")
        show_table(pd.DataFrame([row]), DETAIL_COLUMNS)
        st.caption("کیفیت ورود به مبلغ مرجع سفارشِ همین ردیف وابسته است. سهم سفارش از ارزش روزانه و ۵ دقیقه به صورت کسر است؛ ۰٫۰۱ یعنی ۱٪. هر ۱۰۰ واحد پایه فاصله خریدوفروش برابر ۱٪ است.")
        pattern = row.get('accumulation.state')
        if row['management_group_code'] != 'flow':
            show_table(pd.DataFrame([row]), {key: ACCUMULATION_COLUMNS[key] for key in (
                'accumulation.state', 'accumulation.window', 'accumulation.breakout_level',
                'accumulation.failure_level', 'accumulation.volume_ratio_at_break')})
        else:
            label = ACCUMULATION_STATES.get(pattern, 'تأیید جاری موجود نیست') if row['management_pattern_current'] else 'بررسی جاری معتبر موجود نیست'
            st.write("وضعیت جداگانه انباشت و شکست:", label)
            st.caption("این نماد بر پایه مسیر مستقل ورود پول نمایش داده شده است؛ تأیید شکست از حضور آن در فهرست نتیجه نمی‌شود.")


def render_condition_overview(stocks, signal_states, status, view_settings):
    from condition_view import condition_overview, CHECKS, COLUMNS
    st.subheader('وضعیت تأییدها در یک نگاه')
    st.caption('شرایط هر سهم در ستون جداست؛ لازم نیست همه شروط خرید را داشته باشد. فهرست سخت‌گیرانه خرید فعلی پایین همین جدول جدا باقی مانده است.')
    selected_mode=st.selectbox('زمان نمایش جدول',['auto','current','stored'],
        format_func=lambda key:{'auto':'خودکار؛ زنده یا آخرین نتایج ذخیره‌شده',
                               'current':'فقط شرایط فعلی بازار',
                               'stored':'آخرین نتایج ذخیره‌شده'}[key],key='condition_mode')
    result=condition_overview(stocks,signal_states,status,view_settings)
    mode='stored' if selected_mode=='stored' or selected_mode=='auto' and result['blocker'] else 'current'
    scope=(mode,str(view_settings.database_path))
    if st.session_state.get('condition_scope')!=scope:
        st.session_state.update(condition_scope=scope,condition_filter='any',
            condition_industry='همه صنایع',condition_include_unmatched=mode=='stored')
    include_unmatched=st.checkbox('نمایش نمادهای بدون تأیید هم، برای بررسی علت',
        key='condition_include_unmatched')
    if mode=='stored' or include_unmatched:
        result=condition_overview(stocks,signal_states,status,view_settings,
                                  mode=mode,include_unmatched=include_unmatched)
    if not result['blocker'] and result['rows'].empty and not stocks.empty and not include_unmatched:
        result=condition_overview(stocks,signal_states,status,view_settings,mode=mode,include_unmatched=True)
        st.info('هنوز هیچ‌یک از تأییدها ثبت نشده؛ برای روشن بودن علت، همه نمادهای آخرین دریافت با وضعیت واقعی داده‌ها نمایش داده می‌شوند. این ردیف‌ها تأیید خرید ندارند.')
    if result['blocker']:
        st.info('نمای مقایسه شرایط فعلی: '+result['blocker'])
        return
    if mode=='stored':
        st.warning('نمای ذخیره‌شده، مربوط به '+local_time(result['observed_at'])+
                   ' است؛ تأییدهای جدول فقط برای همان مشاهده‌اند و سیگنال خرید فعلی نیستند. نمادهای فاقد تأیید نیز قابل نمایش‌اند.')
        if result['source']=='demo':st.info('این نتایج ذخیره‌شده نمایشی و مصنوعی‌اند.')
        elif result['source']!='live':st.info('منبع داده ذخیره‌شده مشخص نیست؛ تأیید معتبر به آن نسبت داده نمی‌شود.')
    keys=('level_one','entry','accumulation') if mode=='stored' else ('all','level_one','entry','accumulation','lifecycle')
    columns=st.columns(len(keys))
    for column,key in zip(columns,keys):
        column.metric(CHECKS[key]+(' (ثبت‌شده)' if mode=='stored' else ''),result['counts'][key])
    st.caption('شمارنده‌ها مستقل و هم‌پوشان‌اند؛ جمع آن‌ها تعداد سهم یا امتیاز خرید نیست. انباشت احتمالی و شکست اولیه با تأیید روزانه تفاوت دارند.')
    rows=result['rows']
    if rows.empty:
        st.info('هنوز نمادی در آخرین دریافت ذخیره نشده است.')
        return
    left,right=st.columns(2)
    chosen=left.selectbox('نمایش سهام دارای کدام شرط؟',['any',*CHECKS],
                         format_func=lambda key:'حداقل یکی از شرایط' if key=='any' else CHECKS[key],
                         key='condition_filter')
    industries=sorted(rows['sector_name'].dropna().astype(str).unique())
    industry=right.selectbox('صنعت در نمای مقایسه',['همه صنایع',*industries],key='condition_industry')
    if chosen!='any':rows=rows[rows['has.'+chosen]]
    if industry!='همه صنایع':rows=rows[rows['sector_name']==industry]
    if rows.empty:
        st.info('برای این شرط و صنعت نمادی وجود ندارد؛ شرط دیگری را انتخاب کنید.')
        return
    st.caption('زمان آخرین دریافت این جدول: '+local_time(rows.iloc[0]['timestamp'])+' | هر نماد فقط یک بار نمایش داده می‌شود.')
    visible=rows[[name for name in COLUMNS if name in rows]].rename(columns=COLUMNS)
    def color(value):
        if str(value).startswith('✓'):return 'background-color:#dcfce7;color:#14532d'
        if str(value).startswith(('◐','◷')):return 'background-color:#fef3c7;color:#78350f'
        if value in {'تأیید نشد','نامعتبر','شکست ناموفق','باطل‌شده','منقضی‌شده','فشار عرضه'}:
            return 'background-color:#fee2e2;color:#7f1d1d'
        return 'background-color:#f1f5f9;color:#475569'
    labels=[COLUMNS['check.'+key] for key in CHECKS]
    styled=visible.style.apply(lambda column:column.map(color),subset=labels)
    st.dataframe(styled,hide_index=True,use_container_width=True)
    st.caption('✓ سبز: شرط جاری تأیید شده | ◐ زرد: شاهد احتمالی یا اولیه | ◷ زرد: نتیجه ثبت‌شده قبلی | خاکستری: تأیید کامل یا داده کافی موجود نیست | قرمز: رد یا ضعف مشاهده‌شده. داشتن یک ستون مثبت، تأیید همه شروط خرید نیست.')
    export=visible.copy()
    export['زمان دریافت (تهران)']=rows['timestamp'].map(local_time)
    export['نوع نما']='ذخیره‌شده؛ نه خرید فعلی' if mode=='stored' else 'شرایط فعلی'
    export['منبع']=result['source']
    for column in export.select_dtypes(include=['object','string']).columns:
        export[column]=export[column].map(lambda value:
            "'"+value if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')) else value)
    st.download_button('دریافت جدول مقایسه شرایط CSV',data=export.to_csv(index=False).encode('utf-8-sig'),
                       file_name='condition_overview_stored.csv' if mode=='stored' else 'condition_overview.csv',
                       mime='text/csv',key='download_condition_overview')


def render_management(stocks, signal_states, status, view_settings):
    render_condition_overview(stocks,signal_states,status,view_settings)
    st.divider()
    render_management_strict(stocks,signal_states,status,view_settings)


def render_historical_accumulation(view_settings,status,stocks):
    from background_history import start_study,cancel_study
    from history_request import submit_request,read_request,MAX_HISTORY_SYMBOLS
    from config import TEHRAN
    st.subheader("محاسبه مستقل از دریافت زنده")
    st.caption("این محاسبه سوابق سیگنال را تغییر نمی‌دهد و نتیجه آن تاریخی است؛ به معنی وضعیت زنده یا مجوز خرید نیست.")
    if stocks.empty or "inscode" not in stocks:
        st.info("برای انتخاب نماد، ابتدا باید فهرست نمادها در پایگاه محلی موجود باشد.")
        return
    options={str(row['inscode']):dict(inscode=str(row['inscode']),symbol=row.get('symbol',str(row['inscode'])),sector_name=row.get('sector_name','')) for row in stocks.to_dict('records')}
    all_symbols=st.checkbox("بررسی خودکار همه نمادها",value=True,key="accumulation_all_symbols")
    if all_symbols:
        codes=sorted(options)
        st.info(f"همه {len(codes)} نماد موجود در پایگاه محلی بررسی می‌شوند؛ انتخاب دستی لازم نیست. پوشش کل بازار از این تعداد نتیجه نمی‌شود.")
        st.caption("تحلیل محلی هنگام بازشدن صفحه و سپس هر ۵ دقیقه تازه می‌شود؛ دکمه زیر بازخوانی فوری است. دریافت کمبودها همچنان اختیاری و صف‌بندی‌شده است.")
    else:
        codes=st.multiselect("نمادهای بررسی تاریخی",options=list(options),default=list(options)[:20],
                         format_func=lambda code:options[code]['symbol']+" — "+code,key="accumulation_history_symbols")
    day=st.date_input("بررسی جلسات کامل قبل از تاریخ",value=datetime.now(timezone.utc).astimezone(TEHRAN).date(),
                      max_value=datetime.now(timezone.utc).astimezone(TEHRAN).date(),key="accumulation_history_cutoff")
    default_path=view_settings.evaluation_history_path or Path(view_settings.database_path).parent/"data"/"history.sqlite3"
    history=st.text_input("مسیر پایگاه تاریخچه روزانه (اختیاری)",value=str(default_path),key="accumulation_history_path")
    local_settings=replace(view_settings,evaluation_history_path=Path(history).expanduser().resolve() if history.strip() else None)
    source='demo' if status.get('source')=='demo' else 'live'
    can_request=(status.get('source')=='live' and status.get('state')!='stopped' and status.get('history_enabled') is not False)
    fetch=st.checkbox("دریافت تاریخچه‌های ناموجود از API رسمی توسط موتور محلی",value=False,
                      disabled=not can_request,key="accumulation_fetch_missing")
    st.caption("برای دریافت اختیاری، موتور نسخه جدید باید در حالت زنده روشن باشد؛ باز بودن بازار لازم نیست. درخواست‌ها محدود و فاصله‌دارند. این صفحه خودش به بازار وصل نمی‌شود.")
    params={name:getattr(local_settings,name) for name in vars(local_settings) if name.startswith('accumulation_')}
    key=(str(Path(local_settings.database_path).resolve()),str(local_settings.evaluation_history_path),tuple(codes),day.isoformat(),source,json.dumps(params,sort_keys=True))
    force=st.button("محاسبه انباشت از تاریخچه",key="calculate_accumulation_history")
    collect_history_task(key)
    previous=st.session_state.get('accumulation_history_result')
    same_key=previous is not None and previous['key']==key
    auto_due=all_symbols and (not same_key or time.monotonic()-previous.get('calculated_at',0)>=300)
    if not codes or len(codes)>MAX_HISTORY_SYMBOLS:
        st.error("فهرست نمادها خالی یا بزرگ‌تر از ظرفیت بررسی است؛ حالت انتخاب دستی را بررسی کنید.")
        return
    task=st.session_state.get('accumulation_history_task')
    if force and task:
        cancel_study(task);st.session_state.pop('accumulation_history_task',None);task=None
    failure=st.session_state.get('accumulation_history_failure')
    cooldown=failure and failure['key']==key and time.monotonic()-failure['at']<30
    if (force or auto_due and not cooldown) and not task:
        task=start_study(local_settings,[options[c] for c in codes],as_of=day,source=source)
        task.update(key=key,kind='full',force=force)
        st.session_state['accumulation_history_task']=task
        collect_history_task(key)
    if st.session_state.get('accumulation_history_task'):
        st.info("محاسبه تاریخچه در پس‌زمینه انجام می‌شود؛ دریافت زنده و بازخوانی جدول‌ها منتظر آن نمی‌مانند. آخرین نتیجه آماده تا پایان محاسبه حفظ می‌شود.")
    if cooldown:
        st.error(f"محاسبه محلی ممکن نشد ({failure['kind']}). مسیر و سلامت تاریخچه را بررسی کنید؛ تلاش خودکار با فاصله انجام می‌شود.")
    saved=st.session_state.get('accumulation_history_result')
    if not saved or saved['key']!=key:return
    if fetch and can_request and saved['report']['missing_codes'] and (force or not saved.get('fetch_requested')):
        try:
            job=submit_request(local_settings.database_path,saved['report']['missing_codes'],extend=all_symbols)
            saved.update(job_id=job['id'],fetch_requested=True)
        except ValueError:
            st.warning("درخواست قبلی هنوز فعال است یا کدها برای دریافت معتبر نیستند؛ پس از پایان آن دوباره تلاش کنید.")
    job=read_request(local_settings.database_path)
    if saved.get('job_id') and job.get('id')==saved['job_id']:
        progress=(tuple(job.get('downloaded',[])),tuple(job.get('failed',[])))
        if (progress!=saved.get('progress') and (progress[0] or progress[1])
                and not st.session_state.get('accumulation_history_task') and not cooldown):
            try:
                old=saved.get('progress') or ((),())
                changed=(set(progress[0])-set(old[0])) | (set(progress[1])-set(old[1]))
                changed=changed & set(codes)
                if changed:
                    task=start_study(local_settings,[options[c] for c in codes if c in changed],as_of=day,source=source)
                    task.update(key=key,kind='patch',progress=progress)
                    st.session_state['accumulation_history_task']=task
                else:saved['progress']=progress
            except Exception as exc:st.warning(f"بازخوانی تاریخچه دریافت‌شده ممکن نشد ({type(exc).__name__}).")
        labels={'requested':'در انتظار موتور','running':'در حال دریافت','completed':'دریافت تمام شد','completed_with_errors':'دریافت با بعضی خطاها پایان یافت','failed':'درخواست نامعتبر'}
        st.info(f"تاریخچه: {labels.get(job.get('status'),job.get('status'))}؛ دریافت‌شده {len(progress[0])} / {len(job.get('codes',[]))}؛ ناموفق {len(progress[1])}")
        if job.get('status') in {'requested','running'}:
            st.caption("صف با بازخوانی صفحه پیگیری می‌شود؛ اگر جلو نرفت، اجرای موتور نسخه جدید و فعال بودن تاریخچه را بررسی کنید.")
    report=saved['report']
    st.warning("نتیجه زیر فقط تحلیل تاریخی است؛ قیمت زنده، صف فعلی و امکان ورود اکنون را تأیید نمی‌کند.")
    st.write("تاریخ مبنای سابقه:",report['cutoff'],"| زمان محاسبه:",local_time(report['generated_at']))
    st.write("نمادهای بررسی‌شده:",report['checked'],"| دارای بازه معتبر:",report['ready'],"| فاقد سابقه کافی/معتبر:",len(report['missing_codes']))
    if report['missing_codes']:
        st.info("برای نمادهای ناموجود، مسیر تاریخچه را بررسی یا دریافت اختیاری را فعال و دوباره محاسبه کنید. دریافت داده به معنی تشخیص انباشت نیست.")
    columns=dict(ACCUMULATION_COLUMNS)
    columns.pop('last_price',None)
    columns.pop('accumulation.asof',None)
    columns.pop('accumulation.assessed_at',None)
    columns={'symbol':'نماد','historical_close_rials':'پایانی آخرین جلسه سابقه (ریال)',**columns}
    show_table(expand_context(pd.DataFrame(report['rows'])),columns)
    st.download_button("دریافت گزارش تاریخی انباشت",data=json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2).encode('utf-8'),
                       file_name="accumulation_history_report.json",mime="application/json",key="download_accumulation_history")


def render_evaluation(view_settings,status):
    st.subheader("مقایسه سیگنال اولیه و تأیید سطح ۱")
    st.caption("گزارش فقط با فشردن دکمه ساخته می‌شود؛ دریافت داده یا ارسال سفارش انجام نمی‌دهد. نتیجه بر پایه داده ذخیره‌شده است و با بازخوانی صفحه خودکار به‌روز نمی‌شود.")
    st.info("هزینه‌ها فرض اولیه‌اند، تعرفه رسمی نیستند. هر ۱۰۰ واحد پایه معادل ۱٪ است. بازده فرضی تضمین پر شدن سفارش نیست.")
    default_history=getattr(view_settings,"evaluation_history_path",None)
    if default_history is None:default_history=Path(view_settings.database_path).parent/"data"/"history.sqlite3"
    history=st.text_input("مسیر اختیاری پایگاه تاریخچه روزانه",value=str(default_history),key="evaluation_history_input")
    left,middle,right=st.columns(3)
    buy=left.number_input("هزینه خرید (واحد پایه)",min_value=0.0,max_value=9999.0,value=40.0,step=1.0,key="evaluation_buy_cost")
    sell=middle.number_input("هزینه فروش (واحد پایه)",min_value=0.0,max_value=9999.0,value=90.0,step=1.0,key="evaluation_sell_cost")
    slip=right.number_input("لغزش هر سمت (واحد پایه)",min_value=0.0,max_value=9999.0,value=10.0,step=1.0,key="evaluation_slippage")
    key=(str(Path(view_settings.database_path).resolve()),history.strip(),float(buy),float(sell),float(slip),
         view_settings.market_open,view_settings.market_close,view_settings.window_tolerance_seconds,status.get("source","unknown"))
    if st.button("ساخت گزارش مقایسه‌ای",key="build_comparative_report"):
        try:
            from evaluation_report import from_database
            history_path=Path(history).expanduser().resolve() if history.strip() else None
            if history_path is not None and not history_path.is_file():
                st.warning("فایل تاریخچه روزانه یافت نشد؛ نتیجه افق‌های چندجلسه‌ای ممکن است داده ناکافی باشد.")
                history_path=None
            with st.spinner("در حال بررسی داده‌های محلی..."):
                report=from_database(Path(view_settings.database_path),history_database=history_path,
                    as_of=datetime.now(timezone.utc),settings=view_settings,
                    buy_cost_bps=float(buy),sell_cost_bps=float(sell),slippage_bps=float(slip),
                    max_gap_seconds=view_settings.window_tolerance_seconds)
            # Freeze this report with its source and assumptions; never relabel another DB's cached output.
            st.session_state["comparative_report"]={"key":key,"report":report}
        except Exception as exc:
            st.error(f"ساخت گزارش ممکن نشد ({type(exc).__name__}). مسیر و سازگاری داده‌های محلی را بررسی کنید.")
            st.session_state.pop("comparative_report",None)
    saved=st.session_state.get("comparative_report")
    if not saved or tuple(saved.get("key",()))!=key:
        st.caption("برای دیدن نتیجه با مسیر و هزینه‌های فعلی، دکمه ساخت گزارش را بزنید.")
        return
    report=saved["report"]
    st.write("زمان ساخت گزارش (تهران):",local_time(report.get("generated_at")))
    st.caption("این گزارش یک تصویر ثابت است؛ برای لحاظ کردن داده‌های تازه دوباره دکمه ساخت را بزنید. ارتقای تأیید از زمان همان ارتقا ارزیابی می‌شود، نه از زمان صدور اولیه. گروه‌ها هم‌پوشانی دارند و بازده‌ها بازده پرتفوی نیستند.")
    summaries=pd.DataFrame(report.get("summaries",[]))
    labels={"cohort":"گروه","horizon":"افق","sector_code":"صنعت","events":"رویدادها",
            "evaluated":"ارزیابی‌شده","pending":"در انتظار داده آینده","skipped":"کنارگذاشته‌شده",
            "mean_net_return_percent":"میانگین بازده خالص ٪","win_rate_percent":"درصد بازده مثبت"}
    cohorts={"initial":"همه سیگنال‌های اولیه","confirmed_at_issue":"تأیید سطح ۱ هنگام صدور","confirmed_upgrade":"ارتقای تأیید پس از صدور"}
    horizons={"EOD":"پایان جلسه","1_session":"۱ جلسه بعد","3_sessions":"۳ جلسه بعد","5_sessions":"۵ جلسه بعد"}
    for key_name,mapping in (("cohort",cohorts),("horizon",horizons)):
        if key_name in summaries:summaries[key_name]=summaries[key_name].map(lambda value:mapping.get(value,value))
    cohort_counts=report.get("cohorts",{})
    no_events=not any(value for value in cohort_counts.values()) if isinstance(cohort_counts,dict) else False
    if summaries.empty or no_events:
        st.info("هنوز رویداد کافی برای مقایسه ثبت نشده است؛ نبود نتیجه به معنی بازده صفر یا شکست راهبرد نیست.")
    else:
        st.dataframe(summaries.rename(columns=labels),hide_index=True,use_container_width=True)
        evaluated=pd.to_numeric(summaries.get("ارزیابی‌شده",summaries.get("evaluated",pd.Series(dtype=float))),errors="coerce")
        if not evaluated.fillna(0).gt(0).any():
            st.info("هنوز نتیجه قابل ارزیابی نداریم؛ تعداد موارد در انتظار و کنارگذاشته‌شده را ببینید. نرخ موفقیت صفر فرض نمی‌شود.")
    details=pd.DataFrame(report.get("results",[]))
    with st.expander("جزئیات هر رویداد و علت کمبود داده"):
        if details.empty:st.info("رویدادی برای نمایش وجود ندارد.")
        else:
            details=details.copy()
            for name,mapping in (("cohort",cohorts),("horizon",horizons),("status",{"evaluated":"ارزیابی شد","pending":"در انتظار","skipped":"کنار گذاشته شد"})):
                if name in details:details[name]=details[name].map(lambda value:mapping.get(value,value))
            for name in ("event_at","entry_at","exit_at"):
                if name in details:details[name]=details[name].map(local_time)
            st.dataframe(details.rename(columns={"symbol":"نماد","cohort":"گروه","horizon":"افق","status":"وضعیت","reason":"علت",
                "signal_id":"شناسه سیگنال","event_id":"شناسه ارتقا","sector_code":"صنعت","event_at":"زمان رویداد (تهران)",
                "entry_at":"زمان ورود فرضی (تهران)","exit_at":"زمان خروج فرضی (تهران)",
                "entry_price_rials":"بهای ورود با هزینه (ریال)","exit_price_rials":"دریافتی خروج با هزینه (ریال)",
                "gross_return_percent":"بازده ناخالص ٪","net_return_percent":"بازده خالص ٪",
                "max_observed_favorable_return_percent":"بیشترین رشد مشاهده‌شده ٪",
                "max_observed_adverse_return_percent":"بیشترین افت مشاهده‌شده ٪",
                "path_coverage":"پوشش مسیر","path_observations":"تعداد مشاهده مسیر"}),hide_index=True,use_container_width=True)
    encoded=json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2)
    st.download_button("دریافت گزارش JSON",data=encoded.encode("utf-8"),file_name="comparative_signal_report.json",mime="application/json",key="download_comparative_report")


st.set_page_config(page_title="پایش محلی ورود پول حقیقی", page_icon="📊", layout="wide")
st.markdown("<style>h1,h2,h3,p{direction:rtl;text-align:right}</style>", unsafe_allow_html=True)
st.title("پایش محلی ورود پول حقیقی")
st.caption("مبالغ: تومان | زمان نمایش: تهران | امتیاز قاعده‌محور، بدون تضمین بازده")

settings = Settings.from_env()
show_advanced=st.sidebar.checkbox('نمایش ابزارهای پیشرفته و تب‌های قبلی',key='show_advanced')
if show_advanced:
    guide_path=Path(__file__).resolve().parent/"OUTPUT_GUIDE_FA.md"
    if guide_path.is_file():
        with st.expander("راهنمای فیلدها و خروجی برنامه"):
            st.markdown(guide_path.read_text(encoding="utf-8"))
    level_one_guide=Path(__file__).resolve().parent/"docs"/"LEVEL_ONE_FA.md"
    if level_one_guide.is_file():
        with st.expander("راهنمای شاخص‌های سطح ۱، تداوم و حجم هم‌ساعت"):
            st.markdown(level_one_guide.read_text(encoding="utf-8"))
    lifecycle_guide=Path(__file__).resolve().parent/"docs"/"SIGNAL_LIFECYCLE_FA.md"
    if lifecycle_guide.is_file():
        with st.expander("راهنمای چرخه عمر و ارزیابی سیگنال‌ها"):
            st.markdown(lifecycle_guide.read_text(encoding="utf-8"))
    entry_guide=Path(__file__).resolve().parent/"docs"/"ENTRY_QUALITY_FA.md"
    if entry_guide.is_file():
        with st.expander("راهنمای VWAP، نقدشوندگی و کیفیت نقطه ورود"):
            st.markdown(entry_guide.read_text(encoding="utf-8"))
    accumulation_guide=Path(__file__).resolve().parent/"docs"/"ACCUMULATION_FA.md"
    if accumulation_guide.is_file():
        with st.expander("راهنمای انباشت و شکست"):
            st.markdown(accumulation_guide.read_text(encoding="utf-8"))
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

    if not show_advanced:
        from opportunity_store import read_opportunities
        from opportunity_view import render_opportunities
        try:
            data=opportunity_snapshot(str(view_settings.database_path),database_revision(view_settings.database_path),source)
            render_opportunities(data,status,view_settings,view_settings.database_path)
        except Exception as exc:
            st.error(f"خواندن فرصت‌ها ممکن نشد ({type(exc).__name__}). مسیر پایگاه و اجرای موتور را بررسی کنید.")
        return

    st.info('این بخش، ابزارها و سیگنال‌های قواعد قبلی را حفظ می‌کند. فرصت‌ها و هشدارهای موتور جدید در نمای ساده هستند؛ شروط و امتیازهای دو مسیر را یکی نگیرید.')
    with st.expander("وضعیت موتور و داده", expanded=False):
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

    try:
        from config import TEHRAN
        today=datetime.now(timezone.utc).astimezone(TEHRAN).date().isoformat()
        snapshot=dashboard_snapshot(str(view_settings.database_path),database_revision(view_settings.database_path),today)
        sectors,stocks,signals=snapshot['sectors'],snapshot['stocks'],snapshot['signals']
        signal_states,signal_events=snapshot['states'],snapshot['events']
    except Exception as exc:
        st.error(f"خواندن پایگاه داده ممکن نشد ({type(exc).__name__}). تنظیمات مسیر و اجرای موتور را بررسی کنید.")
        return
    render_refresh_summary(status,snapshot,view_settings)
    management_tab, sector_tab, stock_tab, signal_tab, essential_tab, daily_tab, same_time_tab, lifecycle_tab, evaluation_tab, entry_tab, accumulation_tab = st.tabs([
        "داشبورد مدیریتی", "ورود پول صنایع", "رتبه‌بندی نمادها", "تاریخچه سیگنال‌ها", "شاخص‌های ضروری", "تداوم چندروزه", "حجم هم‌ساعت",
        "وضعیت جاری سیگنال‌ها", "ارزیابی سیگنال‌ها", "کیفیت نقطه ورود", "انباشت و شکست"])
    st.caption("جدول‌ها آخرین snapshot ذخیره‌شده را نشان می‌دهند؛ ثبت تاریخی، تأیید تازگی یا اعتبار معاملاتی فعلی نیست.")
    with management_tab:
        render_management(stocks, snapshot['management_states'], status, view_settings)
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
            "level_one_confirmation": "تأیید سطح ۱", "smart_score": "امتیاز",
            "accumulation.state":"وضعیت انباشت و شکست",
            "entry.entry_score":"امتیاز کیفیت ورود (۰–۱۰۰)","entry.status":"وضعیت بررسی ورود", "net_real_inflow": "برآورد ورود پول روزانه",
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
            "accumulation.state":"وضعیت انباشت و شکست",
            "entry.entry_score":"امتیاز کیفیت ورود (۰–۱۰۰)","entry.status":"وضعیت بررسی ورود",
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

    with lifecycle_tab:
        st.subheader("آخرین وضعیت و سابقه تغییر هر سیگنال")
        st.caption("صدور اولیه و شواهد آن بازنویسی نمی‌شود. تضعیف به علت کمبود داده با خروج پول منفی یکسان نیست؛ باطل‌شده و منقضی‌شده مجوز ورود تازه نیستند.")
        observed=[pd.to_datetime(row.get("last_observed_at"),utc=True,errors="coerce")
                  for row in signal_states if row.get("state") in {"initial","confirmed","weakened"}]
        stale=any(pd.isna(at) or (datetime.now(timezone.utc)-at.to_pydatetime()).total_seconds()>settings.max_data_age_seconds for at in observed)
        if status.get("state")!="running" or stale:
            st.warning("این وضعیت‌ها آخرین بررسی ذخیره‌شده‌اند؛ موتور فعال/داده تازه برای همه ردیف‌ها تأیید نشده است. زمان آخرین مشاهده را بررسی کنید.")
        lifecycle_table(signal_states)
        with st.expander("تاریخچه تغییر وضعیت‌ها"):
            lifecycle_table(signal_events,events=True)
    with evaluation_tab:
        render_evaluation(view_settings,status)

    with entry_tab:
        st.subheader("VWAP، فاصله سفارش‌ها و نقدشوندگی نسبت به مبلغ مرجع")
        st.caption("این امتیاز قاعده‌محور مستقل از امتیاز ورود پول و تأیید سطح ۱ است؛ احتمال سود یا دستور خرید نیست. شرایط قبلی صدور سیگنال حفظ شده‌اند و حمایت/مقاومت هنوز در این بررسی وجود ندارد.")
        st.info("مبلغ مرجع از راه‌انداز قابل انتخاب است و در هر ردیف حفظ می‌شود؛ پیش‌فرض ۱۰۰ میلیون تومان صرفاً فرض محاسبه ظرفیت است و توصیه مبلغ خرید نیست. ارزش بهترین عرضه فقط یک ردیفِ یک لحظه از تابلوست و اجرای سفارش را تضمین نمی‌کند.")
        st.caption("امتیاز نهایی فقط با داده کامل و معتبر نمایش داده می‌شود؛ امتیاز اجزای موجود با پوشش ناقص به ۱۰۰ تبدیل نمی‌شود. نسبت‌های مشارکت به صورت کسرند؛ ۰٫۰۱ یعنی ۱٪. هر ۱۰۰ واحد پایه فاصله سفارش‌ها برابر ۱٪ است.")
        st.caption("حتی با امتیاز بالا، وضعیت «احتیاط» یعنی دست‌کم یکی از حدود مرجع حجم سفارش، فاصله قیمت یا عرضه برقرار نیست. این هشدار با امتیازهای دیگر جبران نمی‌شود.")
        show_table(stocks,ENTRY_COLUMNS)

    with accumulation_tab:
        st.subheader("انباشت احتمالی ۲۰ / ۴۰ جلسه و شکست محدوده ثابت")
        st.info("این بررسی از جلسات کامل قبل استفاده می‌کند؛ ۲۰ و ۴۰ جلسه تقریب یک و دو ماه معاملاتی‌اند. عبور امروز «اولیه» است؛ تأیید روزانه به آخرین و پایانی جلسه کامل، حجم و تقاضای حقیقی نیاز دارد. خرید کامل بازیگر یا رشد آینده قابل اثبات نیست.")
        st.caption("نتیجه مستقل از شروط قبلی خرید است. محدوده شکست پس از تشکیل ثابت می‌ماند؛ داده ناقص با صفر پر نمی‌شود و وضعیت هر بازه جدا نمایش داده می‌شود. شکست تأییدشده قدیمی به معنی مجوز ورود فعلی نیست.")
        try:
            catalog=pd.DataFrame(known_symbol_catalog(str(view_settings.database_path)))
        except Exception:
            st.warning("خواندن فهرست کامل محلی ممکن نشد؛ فعلاً نمادهای آخرین snapshot بررسی می‌شوند.")
            catalog=stocks
        if not stocks.empty and "inscode" in stocks:
            current=stocks[[name for name in ("inscode","symbol","sector_name") if name in stocks]]
            catalog=pd.concat([catalog,current],ignore_index=True).drop_duplicates("inscode",keep="last")
        render_historical_accumulation(view_settings,status,catalog)
        with st.expander("آخرین snapshot موتور؛ ممکن است مربوط به نسخه قبلی باشد"):
            show_table(stocks,ACCUMULATION_COLUMNS)


render()
