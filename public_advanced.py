"""Read-only public versions of the original analytical tabs.

No dashboard.py import, schema initialization, arbitrary file selection,
background study submission, engine controls or network calls.
"""
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
import sqlite3

import pandas as pd
import streamlit as st

from feature_view import expand_context,ESSENTIAL_COLUMNS,DAILY_COLUMNS,SAME_TIME_COLUMNS,ENTRY_COLUMNS
from accumulation_view import COLUMNS as ACCUMULATION_COLUMNS
from condition_view import condition_overview,COLUMNS as CONDITION_COLUMNS
from management_view import management_candidates,COLUMNS as MANAGEMENT_COLUMNS
from table_view import show_table,local_time

TABS=['داشبورد مدیریتی','ورود پول صنایع','رتبه‌بندی نمادها','تاریخچه سیگنال‌ها',
      'شاخص‌های ضروری','تداوم چندروزه','حجم هم‌ساعت','وضعیت جاری سیگنال‌ها',
      'ارزیابی سیگنال‌ها','کیفیت نقطه ورود','انباشت و شکست']


def read_public_analysis(path,source):
    empty=dict(stocks=[],sectors=[],signals=[],states=[],events=[],management_states=[])
    path=Path(path).resolve()
    if source not in {'live','demo'} or not path.is_file():return empty
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2) as db:
        db.row_factory=sqlite3.Row
        db.execute('BEGIN')
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        def rows(query,args=()):
            result=[]
            for raw in db.execute(query,args):
                row=dict(raw)
                # These columns are stored by UTCDateTime in SQLite UTC. Never
                # make this assumption about JSON/source clocks supplied by feeds.
                for name in ('timestamp','state_timestamp','last_observed_at'):
                    if row.get(name):
                        at=datetime.fromisoformat(row[name])
                        row[name]=at.replace(tzinfo=timezone.utc) if at.tzinfo is None else at.astimezone(timezone.utc)
                result.append(row)
            return result
        for key,table in (('stocks','stock_metric_logs'),('sectors','sector_snapshots')):
            if table in tables:
                empty[key]=rows(f'SELECT * FROM {table} WHERE timestamp=(SELECT MAX(timestamp) FROM {table}) ORDER BY id')
        if {'buy_signals','signal_states'}<=tables:
            empty['signals']=rows('SELECT b.* FROM buy_signals b JOIN signal_states s ON s.signal_id=b.id WHERE s.source=? ORDER BY b.timestamp DESC,b.id DESC LIMIT 1000',(source,))
            empty['states']=rows('SELECT * FROM signal_states WHERE source=? ORDER BY timestamp DESC,id DESC LIMIT 1000',(source,))
            empty['management_states']=rows('''SELECT s.* FROM signal_states s JOIN
                (SELECT inscode,trading_day,MAX(id) AS signal_id FROM buy_signals GROUP BY inscode,trading_day) b
                ON b.signal_id=s.signal_id WHERE s.source=?''',(source,))
        if 'signal_events' in tables:
            empty['events']=rows('SELECT * FROM signal_events WHERE source=? ORDER BY timestamp DESC,id DESC LIMIT 1000',(source,))
    return empty


def render_public_advanced(data,status,settings):
    st.subheader('ابزارهای پیشرفته و تب‌های قبلی')
    st.caption('نمای عمومی فقط‌نمایش است. جدول‌ها از بانک ابری همین سایت‌اند و به تاریخچه کامپیوتر شما متصل نیستند. قواعد فهرست قدیمی با موتور فرصت‌های جدید متفاوت‌اند.')
    stocks=expand_context(pd.DataFrame(data['stocks']))
    sectors=pd.DataFrame(data['sectors']);signals=expand_context(pd.DataFrame(data['signals']))
    if not stocks.empty:
        st.caption('زمان آخرین جدول نمادها (تهران): '+local_time(stocks['timestamp'].max()))
    else:st.info('هنوز جدول تحلیلی ابری ثبت نشده است؛ بعد از به‌روزرسانی موتور و نخستین دریافت موفق در ساعت بازار، جدول‌ها پر می‌شوند.')
    st.caption('این جدول‌ها آخرین مشاهده ذخیره‌شده‌اند؛ وضعیت قدیمی یا نمایشی، تأیید خرید اکنون نیست.')
    tabs=st.tabs(TABS)
    def table(frame,columns,ranking=False):
        frame=frame.copy()
        if 'state' in frame:
            labels={'initial':'نامزد اولیه','confirmed':'تأییدشده','weakened':'تضعیف‌شده',
                    'invalidated':'باطل‌شده','expired':'منقضی‌شده'}
            frame['state']=frame['state'].map(lambda value:labels.get(value,value))
        show_table(frame,columns,ranking=ranking,empty_message='هنوز داده‌ای برای این بخش روی سایت ثبت نشده است.')
    with tabs[0]:
        st.subheader('وضعیت تأییدها در یک نگاه')
        strict=management_candidates(stocks,data['management_states'],status,settings)
        overview=condition_overview(stocks,data['management_states'],status,settings,include_unmatched=True)
        if overview['blocker']:
            overview=condition_overview(stocks,data['management_states'],status,settings,mode='stored',include_unmatched=True)
            st.info('آخرین شواهد ثبت‌شده نمایش داده می‌شوند؛ این بخش تأیید خرید فعلی نیست.')
        table(overview['rows'],CONDITION_COLUMNS)
        st.subheader('فهرست سخت‌گیرانه قواعد قبلی')
        if strict['blocker']:st.info(strict['blocker'])
        table(strict['rows'],MANAGEMENT_COLUMNS)
    with tabs[1]:
        st.subheader('صنایع با بیشترین ورود پول')
        table(sectors.sort_values('net_real_inflow',ascending=False) if not sectors.empty else sectors,SECTOR_COLUMNS,True)
    with tabs[2]:
        st.subheader('رتبه‌بندی روزانه ورود پول حقیقی')
        table(stocks.sort_values('net_real_inflow',ascending=False) if not stocks.empty else stocks,STOCK_COLUMNS,True)
    with tabs[3]:
        st.subheader('سیگنال‌های ثبت‌شده قواعد قبلی و علت صدور')
        st.caption('این تاریخچه از اجرای نسخه جدید موتور روی سایت ثبت می‌شود؛ سوابق ویندوز خودکار منتقل نمی‌شوند. رویدادهای موتور فرصت‌ها در نمای ساده هستند.')
        table(signals,SIGNAL_COLUMNS)
    with tabs[4]:
        st.subheader('شاخص‌های سطح ۱ و تداوم داخل‌روزی')
        table(stocks,ESSENTIAL_COLUMNS)
    with tabs[5]:
        st.subheader('تداوم در جلسات کامل قبل؛ امروز در جمع‌ها نیست')
        table(stocks,DAILY_COLUMNS)
    with tabs[6]:
        st.subheader('حجم تجمعی امروز در مقایسه با ساعت مشابه جلسات قبل')
        st.info('مقایسه هم‌ساعت به سابقه داخل‌روزی معتبر نیاز دارد. خواب یا بازسازی میزبان رایگان می‌تواند این سابقه را ناقص کند؛ داده روزانه جایگزین آن نیست.')
        table(stocks,SAME_TIME_COLUMNS)
    with tabs[7]:
        st.subheader('آخرین وضعیت و سابقه تغییر سیگنال‌های قواعد قبلی')
        states=pd.DataFrame(data['states'])
        table(states,STATE_COLUMNS)
        with st.expander('تاریخچه تغییر وضعیت‌ها'):
            table(pd.DataFrame(data['events']),STATE_COLUMNS)
    with tabs[8]:
        st.subheader('پوشش ارزیابی سیگنال‌ها')
        st.info('نسخه رایگان فقط آخرین جدول کامل بازار را نگه می‌دارد؛ مسیر کامل قیمت بعد از هشدار برای بک‌تست موجود نیست. بنابراین بازده و نرخ موفقیت از این جدول محاسبه نمی‌شود. ابزار ارزیابی کامل در نسخه محلی باقی است.')
        counts=Counter(row['state'] for row in data['states'])
        table(pd.DataFrame([{'state':key,'count':value} for key,value in counts.items()]),{'state':'وضعیت ثبت‌شده','count':'تعداد سیگنال'})
    with tabs[9]:
        st.subheader('VWAP، فاصله سفارش‌ها و نقدشوندگی نسبت به مبلغ مرجع')
        st.caption('امتیاز کیفیت ورود مستقل از امتیاز ورود پول است؛ ظرفیت برآوردی اجرای سفارش را تضمین نمی‌کند.')
        table(stocks,ENTRY_COLUMNS)
    with tabs[10]:
        st.subheader('انباشت احتمالی ۲۰ / ۴۰ جلسه و شکست محدوده ثابت')
        st.caption('نتیجه از سابقه دریافت‌شده موتور است؛ عبور داخل روز اولیه باقی می‌ماند. درخواست دستی دریافت/محاسبه تاریخچه در نمای عمومی وجود ندارد.')
        table(stocks,ACCUMULATION_COLUMNS)


STATE_COLUMNS={'symbol':'نماد','signal_id':'شناسه سیگنال','state':'وضعیت ثبت‌شده',
               'reason':'علت','trigger_price':'قیمت محرک (ریال)','level_one_confirmation':'تأیید سطح ۱',
               'timestamp':'زمان بررسی تهران','last_observed_at':'زمان آخرین مشاهده تهران'}

SECTOR_COLUMNS = {'sector_code': 'کد صنعت',
 'sector_name': 'صنعت',
 'total_turnover': 'ارزش معاملات (تومان)',
 'net_real_inflow': 'برآورد ورود پول روزانه',
 'inflow_5m': 'ورود پول ۵ دقیقه',
 'inflow_10m': 'ورود پول ۱۰ دقیقه',
 'momentum_ratio': 'مومنتوم ۵ دقیقه',
 'quality': 'کیفیت تجمیع',
 'timestamp': 'زمان تهران'}

STOCK_COLUMNS = {'symbol': 'نماد',
 'sector_name': 'صنعت',
 'sector_code': 'کد صنعت',
 'level_one_confirmation': 'تأیید سطح ۱',
 'smart_score': 'امتیاز',
 'accumulation.state': 'وضعیت انباشت و شکست',
 'entry.entry_score': 'امتیاز کیفیت ورود (۰–۱۰۰)',
 'entry.status': 'وضعیت بررسی ورود',
 'net_real_inflow': 'برآورد ورود پول روزانه',
 'inflow_5m': 'ورود پول ۵ دقیقه',
 'inflow_10m': 'ورود پول ۱۰ دقیقه',
 'buyer_power': 'قدرت خریدار',
 'per_capita_buy': 'سرانه خرید (تومان)',
 'volume_ratio': 'حجم / حجم مبنا',
 'last_price': 'آخرین قیمت (ریال)',
 'change_percent': 'تغییر قیمت %',
 'queue_status': 'وضعیت صف',
 'average_volume_30d': 'میانگین حجم ۳۰ جلسه قبل',
 'volume_ratio_30d': 'حجم / میانگین ۳۰ جلسه',
 'history_sessions': 'تعداد جلسات سابقه',
 'history_last_session': 'آخرین جلسه سابقه',
 'history_status': 'وضعیت سابقه حجم',
 'transfer_risk': 'هشدار احتمال کدبه\u200cکد',
 'transfer_reason': 'علت هشدار انتقال',
 'signal_confirmation': 'تأیید تکمیلی',
 'quality': 'کیفیت داده',
 'reason': 'وضعیت شرایط',
 'timestamp': 'زمان تهران'}

SIGNAL_COLUMNS = {'timestamp': 'زمان تهران',
 'symbol': 'نماد',
 'sector_code': 'کد صنعت',
 'trigger_price': 'قیمت محرک (ریال)',
 'smart_score': 'امتیاز',
 'accumulation.state': 'وضعیت انباشت و شکست',
 'entry.entry_score': 'امتیاز کیفیت ورود (۰–۱۰۰)',
 'entry.status': 'وضعیت بررسی ورود',
 'buyer_power': 'قدرت خریدار',
 'per_capita_buy': 'سرانه خرید (تومان)',
 'volume_ratio': 'حجم / حجم مبنا',
 'net_real_inflow': 'ورود پول (تومان)',
 'level_one_confirmation': 'تأیید سطح ۱',
 'level_one_reasons': 'علت تأیید سطح ۱',
 'wave': 'موج',
 'reason': 'علت',
 'entry_status': 'وضعیت بررسی',
 'average_volume_30d': 'میانگین حجم ۳۰ جلسه قبل',
 'volume_ratio_30d': 'حجم / میانگین ۳۰ جلسه',
 'history_sessions': 'تعداد جلسات سابقه',
 'history_last_session': 'آخرین جلسه سابقه',
 'history_status': 'وضعیت سابقه حجم',
 'transfer_risk': 'هشدار احتمال کدبه\u200cکد',
 'transfer_reason': 'علت هشدار انتقال',
 'signal_confirmation': 'تأیید تکمیلی',
 'alert_status': 'ارسال تلگرام'}
