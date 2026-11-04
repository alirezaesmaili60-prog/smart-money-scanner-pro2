"""Additional evidence label; never changes the original score or candidate gates."""
import math


def confirm_level_one(essential,daily,same_time,*,quality_ok,settings=None,transfer_risk='unknown'):
    if not quality_ok or essential.get('status')=='invalid':
        return 'invalid','invalid_live_data'
    unknown=[];failures=[]
    if essential.get('status') not in {'ok','partial'}:unknown.append('essential_unavailable')
    if essential.get('institutional_status')!='ok':unknown.append('institutional_unavailable')
    def positive_or_missing(key,threshold,reason):
        value=essential.get(key)
        if not isinstance(value,(int,float)) or isinstance(value,bool) or not math.isfinite(value):
            unknown.append(key+'_unavailable')
        elif value<threshold:failures.append(reason)
    positive_or_missing('buyer_power',getattr(settings,'buyer_power_min',2),'buyer_power_below_threshold')
    positive_or_missing('real_net_inflow',1e-12,'nonpositive_daily_inflow')
    positive_or_missing('price_return_5m_percent',0,'negative_5m_price_return')
    if essential.get('continuity_status') in {'warming_up','interrupted','gap','out_of_order','counter_reset'}:
        unknown.append('continuity_warming_up')
    elif essential.get('sustained_inflow') is not True:failures.append('inflow_not_sustained')
    for label,value in (('multiday',daily.get('multiday_confirmation')),('same_time',same_time.get('same_time_confirmation'))):
        if value in {None,'unavailable'}:unknown.append(label+'_unavailable')
        elif value!='supported':failures.append(label+'_not_supported')
    if transfer_risk in {'high','caution'}:failures.append('transfer_pattern_warning')
    elif transfer_risk in {'unknown',None}:unknown.append('transfer_check_unavailable')
    # Missing evidence is reported independently; never treated as an observed negative.
    if unknown:return 'insufficient_data',';'.join(unknown+failures)
    if failures:return 'not_confirmed',';'.join(failures)
    return 'confirmed','live_continuity;nonnegative_price_5m;positive_multiday;same_time_volume;no_transfer_pattern_flag'
