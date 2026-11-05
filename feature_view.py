"""Pure presentation helpers for persisted context; never download or infer missing data."""
import json
import pandas as pd
from accumulation_view import COLUMNS as ACCUMULATION_COLUMNS

ESSENTIAL_COLUMNS={
    'symbol':'نماد','sector_name':'صنعت',
    'essential.status':'وضعیت شاخص‌ها','essential.real_net_inflow':'خالص حقیقی (تومان)',
    'essential.institutional_net_inflow':'خالص حقوقی (تومان)',
    'essential.per_capita_sell':'سرانه فروش (تومان)','essential.buyer_seller_count_ratio':'تعداد خریدار / فروشنده',
    'essential.real_buy_share':'سهم خرید حقیقی','essential.institutional_buy_share':'سهم خرید حقوقی',
    'essential.inflow_turnover_ratio':'ورود پول / ارزش معاملات',
    'essential.inflow_market_cap_ratio':'ورود پول / ارزش بازار','essential.inflow_free_float_ratio':'حجم خالص / شناوری',
    'essential.average_trade_volume':'میانگین حجم هر معامله','essential.average_trade_value':'میانگین ارزش هر معامله (تومان)',
    'essential.buyer_power_change_5m':'تغییر قدرت خریدار ۵ دقیقه','essential.price_return_5m_percent':'بازده قیمت ۵ دقیقه ٪',
    'essential.positive_inflow_cycles':'چرخه‌های متوالی ورود','essential.sustained_inflow_seconds':'مدت ورود متوالی (ثانیه)',
    'essential.institutional_inflow_5m':'ورود حقوقی ۵ دقیقه (تومان)',
    'essential.positive_institutional_cycles':'چرخه‌های متوالی خرید حقوقی',
    'essential.market_cap_status':'وضعیت ارزش بازار','essential.continuity_status':'وضعیت تداوم','essential.institutional_status':'اعتبار حقوقی',
    'essential.free_float_status':'وضعیت شناوری','level_one_confirmation':'تأیید سطح ۱','level_one_reasons':'علت تأیید سطح ۱',
    'timestamp':'زمان تهران'}
DAILY_COLUMNS={'symbol':'نماد','daily.status':'وضعیت سابقه چندروزه','daily.last_session':'آخرین جلسه سابقه',
    **{f'daily.net_real_inflow_{n}d':f'خالص حقیقی {n} جلسه (تومان)' for n in (3,5,10,20)},
    **{f'daily.net_institutional_inflow_{n}d':f'خالص حقوقی {n} جلسه (تومان)' for n in (3,5,10,20)},
    'daily.positive_real_days_10':'روزهای ورود در ۱۰ جلسه','daily.consecutive_institutional_buy_days':'خرید متوالی حقوقی (جلسه)',
    'daily.buyer_power_above_2_days_10':'قدرت بالای ۲ در ۱۰ جلسه','daily.buyer_power_5d_change':'تغییر قدرت در ۵ جلسه',
    'daily.per_capita_buy_5d_change_percent':'تغییر سرانه ۵ جلسه ٪',
    **{f'daily.average_volume_{n}d':f'میانگین حجم {n} جلسه' for n in (5,20,30,60)},
    **{f'daily.relative_volume_{n}d':f'حجم / میانگین {n} جلسه' for n in (5,20,30,60)},
    'daily.relative_turnover_30d':'ارزش / میانگین ۳۰ جلسه','daily.relative_trade_count_30d':'تعداد معامله / میانگین ۳۰ جلسه',
    'daily.price_change_5d_percent':'روند قیمت ۵ جلسه ٪','daily.price_change_20d_percent':'روند قیمت ۲۰ جلسه ٪',
    'daily.client_status':'اعتبار حقیقی/حقوقی تاریخی',
    'daily.positive_institutional_days_10':'روزهای خرید حقوقی در ۱۰ جلسه',
    'daily.buyer_power_consecutive_above_2':'جلسات متوالی قدرت بالای ۲',
    'daily.per_capita_buy_increasing_sessions':'فاصله‌های متوالی افزایش سرانه',
    'daily.multiday_confirmation':'تأیید چندروزه','daily.flow_status':'کیفیت جریان تاریخی','timestamp':'زمان تهران'}
SAME_TIME_COLUMNS={'symbol':'نماد','same_time.same_time_status':'وضعیت حجم هم‌ساعت',
    'same_time.same_time_clock':'ساعت مقایسه تهران','same_time.same_time_rvol':'حجم / میانگین هم‌ساعت',
    'same_time.same_time_average_volume':'میانگین حجم هم‌ساعت','same_time.same_time_samples':'جلسات قابل‌مقایسه',
    'same_time.same_time_observed_sessions':'جلسات مشاهده‌شده','same_time.same_time_missing_sessions':'جلسات بدون نمونه نزدیک',
    'same_time.same_time_zero_sessions':'جلسات با حجم صفر','same_time.same_time_invalid_sessions':'جلسات نامعتبر',
    'same_time.same_time_approximate_sessions':'جلسات با ساعت تقریبی',
    'same_time.same_time_capital_break_sessions':'جلسات با تغییر سرمایه',
    'same_time.same_time_unknown_share_sessions':'جلسات با سرمایه نامشخص',
    'same_time.same_time_clock_basis':'مبنای ساعت','same_time.same_time_share_basis':'مبنای سرمایه',
    'same_time.same_time_confirmation':'تأیید حجم هم‌ساعت','level_one_confirmation':'تأیید سطح ۱','timestamp':'زمان تهران'}


ENTRY_COLUMNS={
    'symbol':'نماد','sector_name':'صنعت','smart_score':'امتیاز ورود پول',
    'entry.entry_score':'امتیاز کیفیت ورود (۰–۱۰۰)','entry.status':'وضعیت بررسی ورود',
    'entry.limits_passed':'رعایت همه حدود مرجع',
    'entry.coverage_weight':'پوشش داده از ۱۰۰','entry.available_points':'امتیاز اجزای موجود؛ غیرنهایی',
    'entry.reference_order_tomans':'مبلغ مرجع سفارش (تومان)',
    'last_price':'آخرین قیمت (ریال)','entry.vwap_rials':'VWAP جلسه (ریال)',
    'entry.vwap_deviation_percent':'فاصله قیمت از VWAP ٪','entry.spread_rials':'فاصله خریدوفروش (ریال)',
    'entry.spread_bps':'فاصله خریدوفروش (واحد پایه)',
    'entry.average_turnover_30d':'میانگین ارزش ۳۰ جلسه (تومان)',
    'entry.turnover_5m':'ارزش معاملات ۵ دقیقه (تومان)',
    'entry.daily_participation_ratio':'سفارش / میانگین ارزش روزانه',
    'entry.window_participation_ratio':'سفارش / ارزش ۵ دقیقه',
    'entry.best_ask_value_tomans':'ارزش بهترین عرضه (تومان)',
    'entry.ask_coverage_ratio':'بهترین عرضه / مبلغ مرجع',
    'entry.estimated_order_shares':'تعداد سهم تخمینی مبلغ مرجع',
    'entry.component.vwap.points':'امتیاز VWAP (از ۳۰)',
    'entry.component.spread.points':'امتیاز فاصله سفارش‌ها (از ۳۰)',
    'entry.component.daily_liquidity.points':'امتیاز نقدشوندگی روزانه (از ۱۵)',
    'entry.component.window_liquidity.points':'امتیاز نقدشوندگی ۵ دقیقه (از ۱۵)',
    'entry.component.ask_depth.points':'امتیاز عرضه بهترین ردیف (از ۱۰)',
    'entry.reasons':'علت بررسی ورود','entry.asof':'زمان داده ورود (تهران)',
    'entry.assessed_at':'زمان محاسبه ورود (تهران)','entry.source_age_seconds':'سن داده هنگام محاسبه (ثانیه)',
    'timestamp':'زمان تهران'}
ENTRY_STATUS_LABELS={'caution':'احتیاط؛ خارج از حدود مرجع','ready':'محاسبه کامل','partial':'پوشش ناقص؛ امتیاز نهایی نامشخص',
    'unavailable':'اطلاعات لازم ناموجود','blocked':'مانع ورود مشاهده شد','invalid':'داده نامعتبر',
    'not_assessed':'بررسی نشده'}
ENTRY_REASON_LABELS={
    'invalid_live_data':'کیفیت داده زنده تأیید نشده',
    'instrument_unverified':'نوع ابزار تأیید نشده','observed_not_tradable':'نماد مجاز به معامله نیست',
    'tradability_unverified':'وضعیت معامله تأیید نشده','locked_buy_queue':'صف خرید قفل‌شده',
    'queue_unknown':'وضعیت صف نامشخص','invalid_session_values':'مقادیر جلسه نامعتبر',
    'session_trades_unavailable':'حجم و ارزش معامله معتبر موجود نیست',
    'session_vwap_unavailable':'VWAP جلسه قابل محاسبه نیست','nonfinite_result':'نتیجه عددی نامعتبر',
    'far_from_vwap':'فاصله زیاد قیمت از VWAP','invalid_book_values':'اطلاعات سفارش‌ها نامعتبر',
    'two_sided_book_unavailable':'خریدوفروش دوطرفه معتبر موجود نیست',
    'executable_ask_unavailable':'عرضه معتبر قابل بررسی نیست','crossed_book':'قیمت خرید بالاتر از فروش؛ تابلو ناسازگار',
    'price_limit_unavailable':'سقف مجاز قیمت نامشخص','quote_above_upper_limit':'سفارش بالاتر از سقف مجاز',
    'wide_spread':'فاصله خریدوفروش زیاد','insufficient_top_ask_depth':'عرضه بهترین ردیف کمتر از مبلغ مرجع',
    'daily_turnover_history_unavailable':'سابقه معتبر ارزش معاملات روزانه موجود نیست',
    'large_relative_to_daily_turnover':'مبلغ مرجع نسبت به ارزش روزانه زیاد است',
    'recent_turnover_unavailable':'ارزش معاملات ۵ دقیقه معتبر موجود نیست',
    'window_turnover_exceeds_session':'ارزش بازه از کل جلسه بیشتر است',
    'large_relative_to_recent_turnover':'مبلغ مرجع نسبت به ارزش ۵ دقیقه زیاد است',
    'near_vwap':'قیمت نزدیک VWAP','spread_within_limit':'فاصله سفارش‌ها در حد بررسی',
    'reference_order_within_best_ask':'بهترین عرضه مبلغ مرجع را پوشش می‌دهد',
    'daily_participation_within_limit':'سهم مبلغ مرجع از ارزش روزانه در حد بررسی',
    'window_participation_within_limit':'سهم مبلغ مرجع از ارزش ۵ دقیقه در حد بررسی',
    'unavailable':'ناموجود','history_unavailable':'سابقه ناموجود'}


def expand_context(frame):
    if frame.empty:return frame.copy()
    records=[]
    for row in frame.to_dict('records'):
        for column,prefix in (('essential_json','essential'),('daily_context_json','daily'),('same_time_json','same_time'),('entry_quality_json','entry'),('accumulation_json','accumulation')):
            status_key=prefix+'.'+('same_time_status' if prefix=='same_time' else 'status')
            row[status_key]='not_assessed'
            if prefix in {'entry','accumulation'}:
                for name in ENTRY_COLUMNS if prefix=='entry' else ACCUMULATION_COLUMNS:
                    if name.startswith(prefix+'.') and name!=status_key:row[name]=None
                if prefix=='accumulation':row['accumulation.state']='not_assessed'
            try:
                raw=row.get(column)
                values=json.loads(raw) if isinstance(raw,str) else {}
                if isinstance(values,dict):
                    row.update({prefix+'.'+key:value for key,value in values.items() if not isinstance(value,(dict,list))})
                    if prefix=='accumulation':
                        if isinstance(values.get('reasons'),list):row['accumulation.reasons']=';'.join(str(r) for r in values['reasons'])
                        for profile in values.get('profiles',[]):
                            if isinstance(profile,dict) and profile.get('window') in (20,40):
                                row.update({'accumulation.profile'+str(profile['window'])+'.'+key:value for key,value in profile.items()
                                            if not isinstance(value,(dict,list))})
                    if prefix=='entry':
                        reasons=values.get('reasons')
                        if isinstance(reasons,list):row['entry.reasons']=';'.join(str(reason) for reason in reasons)
                        components=values.get('components')
                        if isinstance(components,dict):
                            for name,component in components.items():
                                if isinstance(component,dict):
                                    row.update({'entry.component.'+name+'.'+key:value for key,value in component.items()
                                                if not isinstance(value,(dict,list))})
                elif prefix=='entry' and raw is not None:
                    row[status_key]='invalid'
            except (ValueError,TypeError):row[status_key]='invalid'
        records.append(row)
    return pd.DataFrame(records,index=frame.index)


STATUS_LABELS={'ready':'آماده','ok':'معتبر','partial':'ناقص','invalid':'نامعتبر','unavailable':'ناموجود',
    'insufficient':'داده ناکافی','insufficient_data':'داده ناکافی','insufficient_history':'سابقه هم‌ساعت ناکافی',
    'stale':'کهنه','supported':'پشتیبانی می‌شود','mixed':'شواهد مختلط','weak_volume':'حجم کمتر از حد',
    'confirmed':'تأیید شد','not_confirmed':'تأیید نشد','warming_up':'در حال تکمیل',
    'observing':'در حال مشاهده','interrupted':'تداوم قطع شده','gap':'فاصله در دریافت',
    'counter_reset':'بازنشانی شمارنده','out_of_order':'زمان نامرتب','outside_session':'خارج از جلسه',
    'incomplete':'ناقص','invalid_values':'مقادیر نامعتبر','invalid_source':'منبع نامعتبر',
    'invalid_snapshot':'داده نامعتبر','pending':'در انتظار دریافت'}

STATUS_LABELS.update({'not_assessed':'بررسی نشده','reference_break':'شکست مرجع قیمت','history_gap':'فاصله طولانی جلسات',
    'missing_or_invalid_clients':'حقیقی/حقوقی ناقص یا نامعتبر','approximate_clock':'ساعت تقریبی؛ تأیید ناممکن',
    'invalid_stock':'نماد نامعتبر','duplicate':'دریافت تکراری','symbol_source':'زمان خود نماد',
    'snapshot_fallback':'زمان مشترک اسنپشات','observed_shares':'سرمایه مشاهده‌شده',
    'unadjusted_incomplete_share_history':'بدون تعدیل؛ سابقه سرمایه ناقص'})
REASON_LABELS={
    'invalid_live_data':'داده زنده نامعتبر','essential_unavailable':'شاخص‌های ضروری ناموجود',
    'institutional_unavailable':'حقوقی تأیید نشده','buyer_power_unavailable':'قدرت خریدار نامشخص',
    'buyer_power_below_threshold':'قدرت خریدار کمتر از حد','real_net_inflow_unavailable':'ورود روزانه نامشخص',
    'nonpositive_daily_inflow':'ورود روزانه مثبت نیست','price_return_5m_percent_unavailable':'روند قیمت ۵ دقیقه نامشخص',
    'negative_5m_price_return':'روند قیمت ۵ دقیقه منفی','continuity_warming_up':'سابقه تداوم در حال تکمیل',
    'inflow_not_sustained':'ورود پول متوالی نیست','multiday_unavailable':'سابقه چندروزه ناکافی',
    'same_time_unavailable':'سابقه هم‌ساعت ناکافی','multiday_not_supported':'تداوم چندروزه تأیید نشد',
    'same_time_not_supported':'حجم هم‌ساعت تأیید نشد','transfer_pattern_warning':'هشدار الگوی انتقال',
    'transfer_check_unavailable':'بررسی انتقال نامشخص','live_continuity':'تداوم ورود داخل‌روزی',
    'nonnegative_price_5m':'قیمت ۵ دقیقه بدون افت','positive_multiday':'تداوم مثبت چندروزه',
    'same_time_volume':'حجم هم‌ساعت تأیید','no_transfer_pattern_flag':'بدون هشدار این الگوی انتقال',
    'outside_trading_session':'خارج از ساعت معاملات','not_assessed':'بررسی نشده'}

ENTRY_REASON_LABELS.update({'stale_symbol_data':'داده خود نماد کهنه است','future_symbol_data':'زمان نماد بیش از حد جلوست',
                          'symbol_clock_unavailable':'زمان مستقل نماد نامشخص است',
                          'outside_trading_session':'خارج از ساعت معاملات'})
