"""Focused Persian opportunity presentation and local notifications."""
from datetime import datetime, timezone
import hashlib
import json
import math

from config import TEHRAN
from opportunities import stamp,session_open,rules

ROUTES={'flow':'ورود پول کوتاه‌مدت','breakout':'انباشت و شکست'}
STAGES={'watch':'زیر نظر','entry':'ورود قابل بررسی','weakened':'تضعیف‌شده',
        'invalidated':'باطل‌شده','insufficient_data':'داده ناکافی','expired':'منقضی‌شده'}
EXECUTION={'ready':'مبلغ مرجع در حدود ظرفیت','resize':'مبلغ مرجع بیش از ظرفیت',
           'insufficient_data':'ظرفیت نامشخص','blocked':'مانع معامله'}
REASONS={
    'outside_session':'خارج از ساعت معاملات','stale_or_missing_clock':'زمان داده کهنه یا نامشخص',
    'buyer_power_missing':'قدرت خریدار قابل محاسبه نیست','buyer_power_below_threshold':'قدرت خریدار به حد مرجع نرسیده',
    'financial_data_unavailable':'اطلاعات قیمت/معاملات معتبر کافی نیست',
    'transfer_warning':'هشدار الگوی انتقال؛ نیاز به احتیاط',
    'positive_flow_5m':'ورود پول ۵ دقیقه مثبت','sustained_demand':'تقاضای حقیقی تداوم دارد',
    'unusual_activity':'حجم/ارزش نسبت به سابقه غیرعادی است',
    'relative_activity_history_missing':'سابقه مقایسه حجم/ارزش موجود نیست',
    'activity_not_unusual':'حجم/ارزش به حد غیرعادی نرسیده',
    'continuity_pending':'تداوم تقاضا هنوز تأیید نشده','price_confirmation_missing':'روند قیمت ۵ دقیقه تأیید نشده',
    'window_flow_missing':'جریان پول ۵ دقیقه هنوز قابل محاسبه نیست',
    'price_or_book_not_ready':'قیمت یا فاصله سفارش‌ها برای ورود آماده نیست',
    'provisional_breakout':'عبور اولیه داخل روز؛ هنوز شکست روزانه نیست',
    'completed_daily_breakout':'شکست جلسه کامل همراه بررسی جاری',
    'breakout_price_outside_entry_band':'قیمت خارج از محدوده بررسی شکست',
    'accumulation_history_unavailable':'سابقه معتبر انباشت کافی نیست',
    'fixed_breakout_level_lost':'سطح ثابت ابطال شکست از دست رفته',
    'observed_selling_pressure':'خروج پول/فشار فروش مشاهده شد','locked_buy_queue':'صف خرید قفل شده',
    'reference_order_exceeds_capacity':'مبلغ مرجع از ظرفیت برآوردی بیشتر است',
    'capacity_history_missing':'سابقه لازم برای برآورد ظرفیت کامل نیست',
    'selling_pressure_confirmation_pending':'فشار فروش اولیه؛ در انتظار تداوم برای ابطال',
    'session_closed':'جلسه معاملاتی پایان یافته','observation_stale':'مشاهده قبلی کهنه شده',
    'symbol_missing_from_batch':'نماد در دریافت تازه موجود نیست',
    'out_of_order_symbol_observation':'مشاهده خود نماد عقب‌تر از آخرین داده است',
}
QUALITY={'not_verified_tradable':'وضعیت مجاز نماد هنوز تأیید نشده',
         'instrument_unverified':'نوع ابزار تأیید نشده','missing_sector':'صنعت نامشخص',
         'invalid_values':'مقادیر نامعتبر','counter_reset':'بازنشانی شمارنده معاملات',
         'stale_data':'داده کهنه','invalid_symbol_timestamp':'ساعت نماد نامعتبر'}
OPTIONAL={'same_time':'حجم هم‌ساعت','multiday':'تداوم چندروزه','transfer':'بررسی الگوی انتقال','institutional':'داده حقوقی'}
KINDS={'created':'ثبت در پایش','entry':'تریگر ورود قابل بررسی','flow_confirmed':'ورود پول تأیید شد',
       'recovered':'بازیابی شرایط','watch':'زیر نظر','weakened':'هشدار تضعیف',
       'invalidated':'هشدار ابطال','expired':'پایان اعتبار','insufficient_data':'داده ناکافی',
       'data_unavailable':'داده تازه در دسترس نیست'}


def reason(value):
    if value.startswith('quality:'):
        return '؛ '.join(QUALITY.get(key,key) for key in value[8:].split(','))
    return REASONS.get(value,value)


def local_time(value):
    at=stamp(value)
    return at.astimezone(TEHRAN).strftime('%Y-%m-%d %H:%M:%S') if at else '—'


def event_current(event,episode,status,settings,now):
    if not episode or event.get('source')!=episode.get('source') or event.get('source')!=status.get('source'):return False
    at=stamp(event.get('timestamp'));observed=stamp(episode.get('last_observed_at')) if episode else None
    if at is None or not -settings.max_source_skew_seconds<=(now-at).total_seconds()<=settings.max_data_age_seconds:return False
    if event.get('kind') in {'invalidated','expired','weakened'}:
        return episode is not None and event.get('stage')==episode.get('stage')
    frozen=json.loads(event.get('payload_json') or '{}')
    latest=json.loads(episode.get('payload_json') or '{}')
    fingerprint=rules(settings)['fingerprint']
    return bool(episode and frozen.get('rules',{}).get('fingerprint')==fingerprint
                and latest.get('rules',{}).get('fingerprint')==fingerprint
                and status.get('state')=='running' and session_open(settings,now)
                and observed is not None and -settings.max_source_skew_seconds<=(now-observed).total_seconds()<=settings.max_data_age_seconds
                and episode.get('stage') in {'entry','watch'}
                and (episode.get('stage')=='entry' if event.get('kind')=='entry'
                     else json.loads(episode.get('payload_json') or '{}').get('detection_confirmed') is True))


def alert_message(event):
    payload=json.loads(event.get('payload_json') or '{}')
    def money(value):return f'{value:,.0f}' if isinstance(value,(float,int)) and math.isfinite(value) else 'نامشخص'
    evidence=payload.get('evidence',{})
    return ('پایش ورود پول — '+KINDS.get(event.get('kind'),event.get('kind',''))+'\n'
        +f"{event.get('symbol','')} | {ROUTES.get(event.get('route'),event.get('route'))} | فرصت {event.get('episode_id','')}\n"
        +'زمان تهران: '+local_time(event.get('timestamp'))+'\n'
        +'قیمت مشاهده‌شده (ریال): '+money(payload.get('last_price'))+'\n'
        +'ورود پول ۵ دقیقه (تومان): '+money(evidence.get('inflow_5m'))+'\n'
        +'ظرفیت برآوردی قبل از هزینه (تومان): '+money(payload.get('capacity_tomans'))+'\n'
        +'وضعیت مبلغ مرجع: '+EXECUTION.get(payload.get('execution_status'),'نامشخص')+'\n'
        +'؛ '.join(reason(r) for r in payload.get('reasons',[])[:4])+'\n'
        +'اطلاعات، شواهد قاعده‌محور است؛ اجرای سفارش و بازده تضمین نیست. سفارشی ارسال نشده است.')


def rows_for_view(records,status,settings,now=None):
    now=now or datetime.now(timezone.utc);rows=[]
    for record in records:
        payload=json.loads(record['payload_json'])
        observed=stamp(record.get('last_observed_at'))
        current=(status.get('state')=='running' and status.get('source')=='live'
            and session_open(settings,now) and observed is not None
            and record['trading_day']==now.astimezone(TEHRAN).date().isoformat()
            and -settings.max_source_skew_seconds<=(now-observed).total_seconds()<=settings.max_data_age_seconds)
        if payload.get('rules',{}).get('fingerprint')!=rules(settings)['fingerprint']:current=False
        mode='زنده' if current else 'نمایشی' if record['source']=='demo' else 'ثبت‌شده'
        evidence=payload.get('evidence',{})
        rows.append(dict(id=record['id'],inscode=record['inscode'],symbol=record['symbol'],
            route=record['route'],strategy=ROUTES.get(record['route'],record['route']),stage=record['stage'],
            state=STAGES.get(record['stage'],record['stage'])+('' if current else ' ('+mode+')'),mode=mode,current=current,
            detected=payload.get('detection_confirmed') is True,price=payload.get('last_price'),
            trigger=payload.get('trigger_price'),entry_min=payload.get('entry_min'),entry_max=payload.get('entry_max'),
            invalidation=payload.get('invalidation_level'),capacity=payload.get('capacity_tomans'),
            budget=payload.get('reference_order_tomans'),execution=EXECUTION.get(payload.get('execution_status'),'نامشخص'),
            reason='؛ '.join(reason(r) for r in payload.get('reasons',[])[:3]),
            missing='، '.join(OPTIONAL.get(k,k) for k in payload.get('missing_optional',[])) or 'ندارد',
            flow5=evidence.get('inflow_5m'),power=evidence.get('buyer_power'),
            observed_at=local_time(record.get('last_observed_at')),payload=payload))
    return rows


def render_opportunities(data,status,settings,database_path,*,public=False):
    import pandas as pd
    import streamlit as st
    from streamlit.components.v1 import html
    now=datetime.now(timezone.utc)
    st.subheader('فرصت‌ها و هشدارهای ورود پول')
    st.caption('دو مسیر مستقل: ورود پول کوتاه‌مدت و انباشت/شکست. مبلغ سفارش، ظرفیت ورود را تغییر می‌دهد؛ تشخیص جریان پول به آن وابسته نیست. قواعد اولیه‌اند و احتمال موفقیت نیستند.')
    with st.expander('راهنمای استفاده از فرصت‌ها'):
        st.markdown('**زیر نظر:** شواهد اولیه وجود دارد؛ تریگر کامل نیست. **ورود قابل بررسی:** شروط مسیر و قیمت برقرارند؛ ظرفیت و مبلغ مرجع را جدا بررسی کنید. **تضعیف/ابطال:** شرایط از دست رفته است. **داده ناکافی:** امکان قضاوت معتبر نداریم. برچسب **ثبت‌شده** یا **نمایشی** به معنی ورود زنده اکنون نیست.')
        st.caption('دلیل، زمان و جزئیات هر فرصت را در همان جدول ببینید. هشدارها و علت توقف نمادها در تب سوم هستند؛ '+
                   ('تب‌های تحلیلی فقط‌نمایش از گزینه کنار صفحه باز می‌شوند؛ عملیات مدیریتی در نسخه محلی هستند.' if public else 'ابزارهای قبلی از گزینه کنار صفحه باز می‌شوند.'))
    if not settings.opportunity_engine_enabled:
        st.warning('موتور فرصت‌های جدید در تنظیمات خاموش است؛ فرصت تازه تولید نمی‌شود. ابزارهای قبلی از گزینه کنار صفحه در دسترس‌اند.')
    if status.get('error'):st.error('خطای موتور: '+str(status['error']))
    if not data['available']:
        st.info('موتور ابری در حال آماده‌شدن است؛ وضعیت دریافت بالای صفحه را بررسی کنید.' if public else
                'موتور فرصت‌های نسخه جدید هنوز روی این پایگاه اجرا نشده است. راه‌انداز و موتور را کامل ببندید و نسخه جدید را اجرا کنید. داده‌های قبلی در ابزارهای پیشرفته محفوظ‌اند.')
        return
    rows=rows_for_view(data['episodes'],status,settings,now)
    current=[row for row in rows if row['current']]
    columns=st.columns(4)
    for column,label,value in zip(columns,('ورود قابل بررسی اکنون','ورود پول تأییدشده','زیر نظر اکنون','فرصت ثبت‌شده'),
            (sum(r['stage']=='entry' for r in current),sum(r['detected'] for r in current),
             sum(r['stage']=='watch' for r in current),data['total'])):column.metric(label,value)
    if status.get('source')!='demo' and not current and rows:st.warning('آخرین فرصت‌های ذخیره‌شده نمایش داده می‌شوند؛ داده تازه یا بازار فعال برای ورود اکنون تأیید نشده است.')
    st.caption('منبع: '+str(status.get('source','نامشخص'))+' | وضعیت موتور: '+str(status.get('state','نامشخص'))
               +' | آخرین دریافت: '+local_time(status.get('last_snapshot')))
    sound=st.checkbox('هشدار صوتی محلی (اختیاری)',value=False,key='opportunity_sound')
    events=data['events'];episodes={row['id']:row for row in data['episodes']}
    cursor_key=str(database_path)+'|'+str(status.get('source'))
    cursors=st.session_state.setdefault('opportunity_event_cursors',{})
    old=cursors.get(cursor_key,0);latest=max((event['id'] for event in events),default=old)
    fresh=[event for event in reversed(events) if event['id']>old and event['notify']
           and event_current(event,episodes.get(event['episode_id']),status,settings,now)]
    for event in fresh[-3:]:
        st.toast(event['symbol']+' — '+KINDS.get(event['kind'],event['kind']),icon='🔔')
    cursors[cursor_key]=max(old,latest)
    if sound:
        token=hashlib.sha256(cursor_key.encode()).hexdigest()[:12]
        play=max((event['id'] for event in fresh if event['kind'] in {'entry','invalidated'}),default=0)
        html('''<button onclick="localStorage.setItem('tse-audio','yes');beep()">آزمایش و فعال‌سازی صدا</button>
            <span style="font:12px sans-serif">صدا به اجازه مرورگر نیاز دارد.</span>
            <script>function beep(){try{let c=new(window.AudioContext||window.webkitAudioContext)();c.resume();let o=c.createOscillator(),g=c.createGain();o.connect(g);g.connect(c.destination);g.gain.value=.08;o.frequency.value=700;o.start();o.stop(c.currentTime+.22);o.onended=()=>c.close();}catch(e){}}
            const id=__EVENT_ID__,key=__AUDIO_KEY__;
            if(id>0&&localStorage.getItem('tse-audio')==='yes'&&Number(localStorage.getItem(key)||0)<id){beep();localStorage.setItem(key,String(id));}</script>'''
            .replace('__EVENT_ID__',str(play)).replace('__AUDIO_KEY__',json.dumps('tse-audio-'+token)),height=42)
    active_tab,accumulation_tab,alerts_tab=st.tabs(['فرصت‌های فعال','پایش انباشت','هشدارها و ارزیابی'])
    table_columns={'symbol':'نماد','strategy':'مسیر','state':'وضعیت','price':'آخرین قیمت (ریال)',
        'reason':'دلیل وضعیت','capacity':'ظرفیت برآوردی (تومان)','execution':'وضعیت مبلغ مرجع','observed_at':'زمان داده تهران'}
    def table(values,key):
        if not values:
            st.info('هنوز فرصتی در این بخش ثبت نشده است؛ قیف پذیرش، علت توقف نمادها را در تب هشدارها نشان می‌دهد.')
            return
        frame=pd.DataFrame(values)
        frame['order']=frame['stage'].map({'entry':0,'watch':1,'weakened':2,'insufficient_data':3,'invalidated':4,'expired':5})
        frame=frame.sort_values(['current','order','detected','id'],ascending=[False,True,False,False])
        visible=frame[list(table_columns)].rename(columns=table_columns)
        display=visible.copy()
        display['مسیر']=display['مسیر'].map({ROUTES['flow']:'ورود پول',ROUTES['breakout']:'شکست'})
        display['زمان داده تهران']=display['زمان داده تهران'].str[-8:]
        def paint(_):
            styles=pd.DataFrame('',index=visible.index,columns=visible.columns)
            for index,row in frame.iterrows():
                color=('#f1f5f9' if not row['current'] else '#dcfce7' if row['stage']=='entry' and row['execution']==EXECUTION['ready']
                       else '#fef3c7' if row['stage']=='entry' else '#fee2e2' if row['stage'] in {'invalidated','weakened','expired'} else '#e0f2fe')
                styles.loc[index,'وضعیت']='background-color:'+color+';color:#172554'
                if row['execution']==EXECUTION['resize']:styles.loc[index,'وضعیت مبلغ مرجع']='background-color:#fef3c7;color:#78350f'
            return styles
        widths={name:st.column_config.TextColumn(width='medium' if name in {'وضعیت','دلیل وضعیت','وضعیت مبلغ مرجع'} else 'small')
                for name in table_columns.values()}
        widths['آخرین قیمت (ریال)']=st.column_config.NumberColumn(width='small')
        widths['ظرفیت برآوردی (تومان)']=st.column_config.NumberColumn('ظرفیت (تومان)',width='small',help='ظرفیت برآوردی پیش از هزینه؛ تضمین اجرای سفارش نیست.')
        widths['زمان داده تهران']=st.column_config.TextColumn('ساعت تهران',width='small',help='تاریخ کامل در خروجی CSV حفظ می‌شود.')
        st.dataframe(display.style.apply(paint,axis=None).format({'آخرین قیمت (ریال)':'{:,.0f}',
                     'ظرفیت برآوردی (تومان)':'{:,.0f}'},na_rep='—'),
                     column_config=widths,hide_index=True,use_container_width=True)
        dates=sorted({row['observed_at'][:10] for row in values if row['observed_at']!='—'})
        st.caption('تاریخ مشاهدات (تهران): '+'، '.join(dates))
        export=visible.copy()
        for name in export.select_dtypes(include=['object','string']).columns:
            export[name]=export[name].map(lambda v:"'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v)
        st.download_button('دریافت فهرست CSV',export.to_csv(index=False).encode('utf-8-sig'),
                           file_name=key+'.csv',mime='text/csv',key=key+'_csv')
        with st.expander('شواهد، محدوده بررسی و علت کمبود تأیید'):
            choices={row['id']:row for row in values}
            chosen=st.selectbox('فرصت',list(choices),format_func=lambda code:
                choices[code]['symbol']+' — '+choices[code]['strategy']+' — '+str(code),key=key+'_detail')
            selected=choices[chosen]
            st.write('علت‌ها:','؛ '.join(reason(r) for r in selected['payload'].get('reasons',[])))
            st.write('شواهد تکمیلی ناموجود:',selected['missing'])
            details={name:selected[name] for name in ('trigger','entry_min','entry_max','invalidation','flow5','power','budget','capacity')}
            st.dataframe(pd.DataFrame([details]).rename(columns={'trigger':'تریگر مشاهده/شکست (ریال)',
                'entry_min':'کف بازه بررسی (ریال)','entry_max':'سقف بازه بررسی (ریال)',
                'invalidation':'سطح ابطال ساختاری (ریال)','flow5':'ورود پول ۵ دقیقه (تومان)',
                'power':'قدرت خریدار','budget':'مبلغ مرجع (تومان)','capacity':'ظرفیت برآوردی (تومان)'}),hide_index=True,use_container_width=True)
            st.caption('سطح ابطال خالی یعنی مبنای ساختاری تعریف نشده؛ خروج پول و صف/کیفیت داده همچنان پیگیری می‌شوند. ظرفیت از مشاهده تابلو و گردش معاملات، قبل از هزینه است و اجرای سفارش را تضمین نمی‌کند.')
    with active_tab:
        route=st.selectbox('مسیر فرصت',['all','flow','breakout'],format_func=lambda key:'هر دو مسیر' if key=='all' else ROUTES[key],key='opportunity_route')
        stage=st.selectbox('نوع نمایش',['all','entry','confirmed','watch','insufficient_data'],
            format_func=lambda key:{'all':'همه فرصت‌های ثبت‌شده','entry':'ورود قابل بررسی','confirmed':'ورود پول تأییدشده',
                                   'watch':'زیر نظر','insufficient_data':'داده ناکافی'}[key],key='opportunity_stage')
        selected=[r for r in rows if route=='all' or r['route']==route]
        if stage=='confirmed':selected=[r for r in selected if r['detected']]
        elif stage!='all':selected=[r for r in selected if r['stage']==stage]
        table(selected,'opportunity_active')
    with accumulation_tab:
        st.caption('انباشت احتمالی و بازآزمایی به‌تنهایی ورود نیستند. عبور داخل روز اولیه می‌ماند؛ شکست روزانه تأیید جلسه کامل دارد.')
        table([r for r in rows if r['route']=='breakout'],'opportunity_accumulation')
    with alerts_tab:
        if events:
            visible=[dict(id=e['id'],episode=e['episode_id'],symbol=e['symbol'],route=ROUTES[e['route']],
                          kind=KINDS.get(e['kind'],e['kind']),at=local_time(e['timestamp']),status=e['alert_status']) for e in events]
            st.dataframe(pd.DataFrame(visible).rename(columns={'id':'شناسه رویداد','episode':'شناسه فرصت','symbol':'نماد',
                'route':'مسیر','kind':'هشدار/تغییر وضعیت','at':'زمان تهران','status':'ارسال تلگرام'}),hide_index=True,use_container_width=True)
        else:st.info('هنوز رویدادی ثبت نشده است.')
        cycle=data.get('cycle')
        if cycle:
            st.write('آخرین قیف پذیرش:',local_time(cycle['timestamp']))
            st.dataframe(pd.DataFrame([cycle['counts']]).rename(columns={'observed':'دریافت‌شده','fresh':'زمان معتبر',
                'financial_valid':'داده مالی معتبر','verified_tradable':'مجاز تأییدشده',
                **{route+'.'+stage:ROUTES[route]+' — '+{'interesting':'دارای شواهد اولیه','confirmed':'تأیید جریان پول'}.get(stage,STAGES.get(stage,stage)) for route in ROUTES for stage in ('interesting','confirmed','entry','watch','insufficient_data','invalidated')}}),hide_index=True,use_container_width=True)
            with st.expander('علت‌های توقف و پوشش شواهد تکمیلی'):
                st.dataframe(pd.DataFrame([{'مسیر':ROUTES.get(key.split(':',1)[0],key),'علت':reason(key.split(':',1)[-1]),'تعداد':value}
                                          for key,value in cycle['reasons'].items()]),hide_index=True,use_container_width=True)
                st.write('داده‌های تکمیلی ناموجود:',{OPTIONAL.get(key,key):value for key,value in cycle['missing_optional'].items()})
            st.download_button('دریافت گزارش قیف پذیرش JSON',json.dumps(cycle,ensure_ascii=False,indent=2).encode('utf-8'),
                file_name='opportunity_funnel.json',mime='application/json',key='opportunity_funnel_download')
        if public:
            st.caption('این نمای عمومی فقط مشاهده و دریافت گزارش دارد؛ محاسبات سفارشی و انتخاب فایل در نسخه محلی در دسترس‌اند.')
            return
        st.caption('برای مقایسه آفلاین مسیر قدیم و جدید از ابزار strategy_comparison.py روی snapshotهای ذخیره‌شده استفاده کنید؛ گزارش عملکرد فرضی، احتمال موفقیت زنده نیست.')
        with st.expander('مقایسه آفلاین قدیم و جدید بدون ترمینال'):
            from background_history import start_comparison
            path=st.text_input('مسیر فایل snapshot نشست پایان‌یافته یا کپی ثابت آن',
                value=str(status.get('recording_file') or ''),key='opportunity_comparison_path')
            st.caption('فایل باید ثابت باشد؛ اگر موتور هنوز در آن می‌نویسد، پس از پایان نشست یا با یک کپی ثابت بررسی کنید. این ابزار فقط داده محلی می‌خواند و سفارش یا دریافت بازار ندارد.')
            a,b,c=st.columns(3)
            buy=a.number_input('هزینه خرید (واحد پایه)',min_value=0.,max_value=9999.,value=40.,key='opportunity_compare_buy')
            sell=b.number_input('هزینه فروش (واحد پایه)',min_value=0.,max_value=9999.,value=90.,key='opportunity_compare_sell')
            slip=c.number_input('لغزش هر سمت (واحد پایه)',min_value=0.,max_value=9999.,value=10.,key='opportunity_compare_slip')
            key=(str(database_path),status.get('source'),path.strip(),float(buy),float(sell),float(slip),rules(settings)['fingerprint'])
            task=st.session_state.get('opportunity_comparison_task')
            if task and task['future'].done():
                try:st.session_state['opportunity_comparison_result']=dict(key=task['key'],report=task['future'].result())
                except Exception as exc:
                    st.session_state['opportunity_comparison_result']=dict(key=task['key'],error=type(exc).__name__)
                st.session_state.pop('opportunity_comparison_task',None);task=None
            if st.button('ساخت مقایسه قدیم و جدید',disabled=task is not None,key='opportunity_build_comparison'):
                from pathlib import Path
                file=Path(path).expanduser()
                if not path.strip() or not file.is_file():st.error('فایل snapshot یافت نشد؛ مسیر فایل محلی را بررسی کنید.')
                else:
                    task=dict(key=key,future=start_comparison(file,settings,buy_cost_bps=buy,sell_cost_bps=sell,slippage_bps=slip))
                    st.session_state['opportunity_comparison_task']=task
            if task:st.info('مقایسه در پس‌زمینه اجرا می‌شود؛ پایش فرصت‌های تازه ادامه دارد.')
            saved=st.session_state.get('opportunity_comparison_result')
            if saved and saved['key']==key:
                if saved.get('error'):st.error('مقایسه کامل نشد ('+saved['error']+'). فایل ثابت و کامل و مقادیر هزینه را بررسی کنید.')
                else:
                    report=saved['report']
                    if report['source']!=status.get('source'):
                        st.warning('منبع فایل مقایسه با منبع نمای فعلی متفاوت است: '+str(report['source']))
                    cohorts={'legacy_initial':'نامزدهای قواعد قبلی','legacy_strict':'فهرست سخت‌گیرانه قبلی',
                             'new_flow':'مسیر جدید ورود پول','new_breakout':'مسیر جدید شکست'}
                    summaries=pd.DataFrame(report['summaries'])
                    summaries['cohort']=summaries['cohort'].map(cohorts)
                    st.dataframe(summaries.rename(columns={'cohort':'گروه','minutes':'افق دقیقه','events':'رویدادها',
                        'statuses':'وضعیت داده آینده','mean_net_return_percent':'میانگین بازده فرضی خالص ٪',
                        'positive_outcome_percent':'درصد نتیجه مثبت در موارد ارزیابی‌شده'}),hide_index=True,use_container_width=True)
                    st.caption('ورود فرضی از اولین مشاهده بعد از هشدار است؛ داده ناقص/صف نامعتبر معامله فرض نمی‌شود. شمار هشدار بیشتر، اثبات کیفیت بهتر نیست. قواعد روی دوره جداگانه نیز باید ارزیابی شوند.')
                    st.download_button('دریافت گزارش مقایسه JSON',json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2).encode('utf-8'),
                        file_name='strategy_comparison.json',mime='application/json',key='opportunity_compare_download')
