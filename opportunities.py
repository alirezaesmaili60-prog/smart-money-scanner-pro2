"""Independent, explainable opportunity routes over validated local observations.

No orders, downloads, calibrated probabilities, or changes to legacy scores.
Missing optional evidence never becomes a positive. Entry budget affects capacity
and execution status, not whether a money-flow opportunity is detected.
"""
from collections import Counter
from datetime import datetime, timezone, time as clock_time
import hashlib
import json
import math

from config import TEHRAN

VERSION = 'opportunities-v1'
ROUTES = ('flow', 'breakout')
STAGES = {'watch', 'entry', 'weakened', 'invalidated', 'insufficient_data', 'expired'}


def number(value, positive=False):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and (value > 0 if positive else True)


def stamp(value):
    try:
        at = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        return at.astimezone(timezone.utc) if at.tzinfo is not None and at.utcoffset() is not None else None
    except (ValueError, TypeError, AttributeError):return None


def context(metric, name):
    try:
        value = json.loads(getattr(metric, name, None) or '{}')
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):return {}


def clean(value):
    if isinstance(value, dict):return {str(k):clean(v) for k,v in value.items()}
    if isinstance(value, (list, tuple)):return [clean(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):return None
    if isinstance(value, datetime):return value.isoformat()
    return value


def session_open(settings,now):
    return (settings.in_trading_session(now) and now.astimezone(TEHRAN).time().replace(tzinfo=None)
            < clock_time.fromisoformat(settings.market_close))


def rules(settings):
    names=('buyer_power_min','volume_ratio_min','confirmation_cycles','continuity_max_gap_seconds',
           'entry_spread_max_bps','entry_vwap_max_premium_percent','entry_daily_participation_max',
           'entry_window_participation_max','max_data_age_seconds','max_source_skew_seconds','second_wave_minutes',
           'market_open','market_close','trading_weekdays','same_time_min_sessions','same_time_lookback_sessions',
           'same_time_tolerance_seconds','window_tolerance_seconds',
           'universe_strict','strict_queue','accumulation_near_percent',
           'accumulation_range_max_percent','accumulation_drift_max_percent','accumulation_positive_fraction',
           'accumulation_net_turnover_min','accumulation_break_buffer_percent','accumulation_fail_buffer_percent',
           'accumulation_break_volume_min','accumulation_tracking_sessions')
    values={name:getattr(settings,name) for name in names}
    return dict(version=VERSION,parameters=values,fingerprint=hashlib.sha256(
        json.dumps(values,sort_keys=True).encode()).hexdigest()[:12])


def _fresh(at, now, settings):
    return bool(at is not None and at.astimezone(TEHRAN).date()==now.astimezone(TEHRAN).date()
                and -settings.max_source_skew_seconds <= (now-at).total_seconds() <= settings.max_data_age_seconds)


def _capacity(entry, settings):
    values={'ask':entry.get('best_ask_value_tomans'),
            'daily':entry.get('average_turnover_30d'), 'window':entry.get('turnover_5m')}
    limits={key:None for key in values}
    if number(values['ask'],True):limits['ask']=values['ask']
    if number(values['daily'],True):limits['daily']=values['daily']*settings.entry_daily_participation_max
    if number(values['window'],True):limits['window']=values['window']*settings.entry_window_participation_max
    complete=all(number(v,True) for v in limits.values())
    maximum=min(limits.values()) if complete else None
    budget=entry.get('reference_order_tomans')
    state=('insufficient_data' if not complete or not number(budget,True)
           else 'ready' if budget<=maximum else 'resize')
    return dict(capacity_tomans=maximum,capacity_components=limits,reference_order_tomans=budget,
                execution_status=state,capacity_basis='observed_before_fees_not_fill_guarantee')


def assess_batch(result, settings, *, source, now=None):
    now=now or datetime.now(timezone.utc)
    if stamp(now) is None:raise ValueError('Opportunity clock must be timezone-aware')
    if source not in {'live','demo'}:raise ValueError('Unknown opportunity source')
    policy=rules(settings);rows=[];counts=Counter();gaps=Counter();rejections=Counter()
    batch_at=stamp(result.timestamp)
    session_ok=source=='demo' or session_open(settings,now)
    for metric in result.stocks:
        entry=context(metric,'entry_quality_json');essential=context(metric,'essential_json')
        daily=context(metric,'daily_context_json');same=context(metric,'same_time_json')
        pattern=context(metric,'accumulation_json')
        observed=stamp(entry.get('asof'))
        day=now.astimezone(TEHRAN).date().isoformat()
        batch_fresh=_fresh(batch_at,now,settings)
        fresh=batch_fresh and _fresh(observed,now,settings) and entry.get('clock_basis')=='symbol_source'
        quality=getattr(metric,'quality','unknown')
        entry_reasons=entry.get('reasons',[])
        entry_reasons=entry_reasons if isinstance(entry_reasons,list) else []
        business_session_ok=session_ok and 'outside_trading_session' not in entry_reasons
        flow=getattr(metric,'net_real_inflow',None);flow5=getattr(metric,'inflow_5m',None)
        power=getattr(metric,'buyer_power',None);price=getattr(metric,'last_price',None)
        financial_errors=set(str(quality).split(','))-{'ok','instrument_unverified','not_verified_tradable','missing_sector'}
        financial_ok=(fresh and not financial_errors and essential.get('status') in {'ok','partial'}
                      and number(price,True) and number(flow))
        instrument_ok=entry.get('instrument_verified') is True
        tradable_ok=entry.get('tradable_verified') is True
        valid=financial_ok and quality=='ok' and instrument_ok and tradable_ok and business_session_ok
        promising=(number(flow) and flow>0 and number(power) and power>=settings.buyer_power_min)
        counts['observed']+=1
        if fresh:counts['fresh']+=1
        if financial_ok:counts['financial_valid']+=1
        if valid:counts['verified_tradable']+=1
        optional={
            'same_time': (same.get('same_time_status')=='ready' and same.get('same_time_asof')==day
                          and same.get('same_time_clock_basis')=='symbol_source'),
            'multiday': (daily.get('asof')==day and daily.get('price_status')=='ready'
                         and daily.get('flow_status') in {'partial','ready'} and daily.get('numeric_status')!='invalid'),
            'transfer':getattr(metric,'transfer_risk',None) not in {'unknown',None},
            'institutional':essential.get('institutional_status')=='ok',
        }
        for key,value in optional.items():
            if not value:gaps[key]+=1
        relative=[]
        if (getattr(metric,'history_status',None)=='ready' and getattr(metric,'history_sessions',0)>=30
                and isinstance(getattr(metric,'history_last_session',None),str) and metric.history_last_session<day and
                number(getattr(metric,'volume_ratio_30d',None))):
            relative.append(('volume_30',metric.volume_ratio_30d))
        if daily.get('asof')==day and daily.get('price_status')=='ready' and daily.get('numeric_status')!='invalid':
            for key in ('relative_volume_30d','relative_turnover_30d'):
                if number(daily.get(key)):relative.append((key,daily[key]))
        if optional['same_time'] and number(same.get('same_time_rvol')):
            relative.append(('same_time',same['same_time_rvol']))
        unusual=any(value>=settings.volume_ratio_min for _,value in relative)
        persistence=(essential.get('sustained_inflow') is True and
                     essential.get('continuity_status') not in {'warming_up','interrupted','gap','out_of_order','counter_reset','invalid_values'})
        price_return=essential.get('price_return_5m_percent')
        price_ok=number(price_return) and price_return>=0
        pressure=(financial_ok and (number(flow) and flow<=0 or number(flow5) and flow5<0))
        transfer=getattr(metric,'transfer_risk','unknown')
        transfer_warn=transfer in {'high','caution'}
        queue=getattr(metric,'queue_status','unknown')
        base_reasons=[]
        if not business_session_ok:base_reasons.append('outside_session')
        if not fresh:base_reasons.append('stale_or_missing_clock')
        if not financial_ok:base_reasons.append('financial_data_unavailable')
        if quality!='ok':base_reasons.append('quality:'+str(quality))
        if not instrument_ok:base_reasons.append('quality:instrument_unverified')
        if not tradable_ok:base_reasons.append('quality:not_verified_tradable')
        if transfer_warn:base_reasons.append('transfer_warning')
        if not number(power):base_reasons.append('buyer_power_missing')
        elif power<settings.buyer_power_min:base_reasons.append('buyer_power_below_threshold')
        book_reasons={'crossed_book','invalid_book_values','two_sided_book_unavailable','quote_above_upper_limit',
                      'price_limit_unavailable','executable_ask_unavailable'}
        reasons=entry_reasons
        spread=entry.get('spread_bps')
        book_ok=(queue=='clear' and number(spread) and 0<=spread<=settings.entry_spread_max_bps
                 and number(entry.get('best_ask_value_tomans'),True)
                 and not book_reasons.intersection(reasons))
        capacity=_capacity(entry,settings)
        for route in ROUTES:
            row=dict(version=VERSION,rules=policy,source=source,inscode=str(metric.inscode),symbol=metric.symbol,
                sector_name=getattr(metric,'sector_name',''),route=route,stage='insufficient_data',interesting=False,
                timestamp=now.isoformat(),batch_at=batch_at.isoformat() if batch_at else None,
                observed_at=observed.isoformat() if observed else None,trading_day=day,
                detection_confirmed=False,trigger_price=None,invalidation_level=None,entry_basis=None,
                entry_min=None,entry_max=None,
                last_price=price,reasons=list(base_reasons),optional_coverage=optional,
                missing_optional=[key for key,value in optional.items() if not value],
                evidence=dict(net_real_inflow=flow,inflow_5m=flow5,buyer_power=power,
                    relative_activity=dict(relative),sustained_inflow=persistence,price_return_5m_percent=price_return),
                **capacity)
            if route=='flow':
                row['interesting']=promising and fresh
                confirmed=(valid and promising and number(flow5) and flow5>0 and persistence and price_ok
                           and unusual and not transfer_warn)
                row['detection_confirmed']=confirmed
                deviation=entry.get('vwap_deviation_percent')
                trigger=(book_ok and number(deviation) and abs(deviation)<=settings.entry_vwap_max_premium_percent)
                if promising:row['stage']='watch'
                if confirmed:
                    row['reasons'].extend(['positive_flow_5m','sustained_demand','unusual_activity'])
                    row.update(stage='entry' if trigger and capacity['capacity_tomans'] is not None else 'watch',
                               trigger_price=price if trigger else None,entry_basis='session_vwap_and_observed_quotes')
                vwap=entry.get('vwap_rials')
                if number(vwap,True):
                    row.update(entry_min=vwap*(1-settings.entry_vwap_max_premium_percent/100),
                               entry_max=vwap*(1+settings.entry_vwap_max_premium_percent/100))
                if not relative:row['reasons'].append('relative_activity_history_missing')
                elif not unusual:row['reasons'].append('activity_not_unusual')
                if not persistence:row['reasons'].append('continuity_pending')
                if not price_ok:row['reasons'].append('price_confirmation_missing')
                if not number(flow5):row['reasons'].append('window_flow_missing')
                if not trigger:row['reasons'].append('price_or_book_not_ready')
            else:
                state=pattern.get('state')
                profiles=pattern.get('profiles',[])
                profiles=profiles if isinstance(profiles,list) else []
                historical_candidate=any(isinstance(p,dict) and p.get('status')=='ready' and p.get('qualified') is True for p in profiles)
                current_pattern=(pattern.get('status')=='ready' and _fresh(stamp(pattern.get('asof')),now,settings)
                    and pattern.get('history_asof')==day and pattern.get('scope') not in {'historical_only_no_live_entry','historical_only'})
                watch_states={'accumulation_candidate','near_breakout','breakout_observed','breakout_confirmed','breakout_retest'}
                row['interesting']=(historical_candidate and pattern.get('history_asof')==day
                                    or current_pattern and state in watch_states)
                row['evidence']['accumulation_state']=state
                row['entry_basis']=pattern.get('confirmation')
                level=pattern.get('breakout_level');failure=pattern.get('failure_level')
                row['trigger_price']=level if current_pattern and number(level,True) else None
                row['invalidation_level']=failure if current_pattern and number(failure,True) else None
                if current_pattern and number(level,True):
                    row.update(entry_min=level,entry_max=level*(1+settings.entry_vwap_max_premium_percent/100))
                basis_ok=(state=='breakout_confirmed' and pattern.get('confirmation')=='completed_daily_close_and_last'
                    or state=='breakout_observed' and pattern.get('confirmation')=='live_provisional')
                confirmed=(valid and current_pattern and basis_ok and promising and number(flow5) and flow5>0
                           and persistence and price_ok and not transfer_warn)
                row['detection_confirmed']=confirmed
                if row['interesting']:row['stage']='watch'
                if confirmed:
                    within=(number(level,True) and number(price,True) and
                            0<=100*(price/level-1)<=settings.entry_vwap_max_premium_percent)
                    row['stage']='entry' if within and book_ok and capacity['capacity_tomans'] is not None else 'watch'
                    row['reasons'].append('provisional_breakout' if state=='breakout_observed' else 'completed_daily_breakout')
                    if not within:row['reasons'].append('breakout_price_outside_entry_band')
                if not current_pattern:row['reasons'].append('accumulation_history_unavailable')
                if current_pattern and (state in {'breakout_failed','failed_attempt','range_broken_down'}
                        or number(failure,True) and number(price,True) and price<failure):
                    row.update(stage='invalidated',immediate_invalidation=True)
                    row['reasons'].append('fixed_breakout_level_lost')
            if pressure:
                row['stage']='invalidated';row['reasons'].append('observed_selling_pressure')
            if queue=='locked' and financial_ok:
                row.update(stage='invalidated',immediate_invalidation=True)
                row['reasons'].append('locked_buy_queue')
            if not valid:
                row['stage']='watch' if row['interesting'] and financial_ok and business_session_ok else 'insufficient_data'
                row['detection_confirmed']=False
            if row['stage']=='invalidated':row['detection_confirmed']=False
            if row['stage']=='entry' and capacity['execution_status']=='resize':row['reasons'].append('reference_order_exceeds_capacity')
            if capacity['capacity_tomans'] is None:row['reasons'].append('capacity_history_missing')
            row['reasons']=list(dict.fromkeys(row['reasons']))
            if row['interesting']:counts[route+'.interesting']+=1
            if row['detection_confirmed']:counts[route+'.confirmed']+=1
            counts[route+'.'+row['stage']]+=1
            for reason in row['reasons']:rejections[route+':'+reason]+=1
            rows.append(clean(row))
    return dict(version=VERSION,source=source,timestamp=now.isoformat(),batch_at=result.timestamp.isoformat(),
                rules=policy,counts=dict(counts),missing_optional=dict(gaps),reasons=dict(rejections),rows=rows)
