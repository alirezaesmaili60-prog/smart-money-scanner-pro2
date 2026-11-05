"""Past-only accumulation ranges and fixed-anchor breakout episodes.

Public daily aggregates are circumstantial evidence, not owner identities or
proof that a participant completed buying. No future rows or live bars enter
historical range construction. No order or original signal gate is changed.
"""
from datetime import date,datetime,timedelta
import math
from config import TEHRAN
from history import parse_prices,parse_clients
from history_features import _continuous,_clients_valid,_power,_mean

VERSION='accumulation-v1'
WINDOWS=(20,40)
DEFAULTS=dict(accumulation_range_max_percent=20.,accumulation_drift_max_percent=12.,
              accumulation_positive_fraction=.60,accumulation_net_turnover_min=.03,
              accumulation_near_percent=2.,accumulation_break_buffer_percent=.5,
              accumulation_fail_buffer_percent=.5,accumulation_break_volume_min=1.8,
              accumulation_tracking_sessions=5)


def parameters(settings=None):
    values={k:getattr(settings,k,v) for k,v in DEFAULTS.items()}
    for name,value in values.items():
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0:
            raise ValueError(name+' must be finite and positive')
    if not .5<=values['accumulation_positive_fraction']<=1 or values['accumulation_net_turnover_min']>1:
        raise ValueError('Invalid accumulation fractions')
    if any(values[k]>100 for k in ('accumulation_range_max_percent','accumulation_drift_max_percent','accumulation_near_percent','accumulation_break_buffer_percent','accumulation_fail_buffer_percent')):
        raise ValueError('Invalid accumulation price limits')
    n=values['accumulation_tracking_sessions']
    if not isinstance(n,int) or not 1<=n<=20:raise ValueError('Tracking sessions must be in [1,20]')
    return values


def _finite(value,positive=False):
    return isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and (value>0 if positive else value>=0)


def _profile(prices,valid,count,params):
    result=dict(window=count,status='insufficient',qualified=None,reasons=['insufficient_sessions'])
    if len(prices)<count:return result
    recent=prices[-count:]
    continuous,reason=_continuous(prices,count)
    result.update(start_session=recent[0].trading_date,end_session=recent[-1].trading_date)
    if not continuous:
        result.update(status='invalid',reasons=[reason]);return result
    if not all(p.trading_date in valid for p in recent):
        result.update(status='unavailable',reasons=['missing_or_invalid_clients']);return result
    low=min(p.low_price for p in recent);high=max(p.high_price for p in recent)
    if low<=0 or high<low or recent[0].close_price<=0:
        result.update(status='invalid',reasons=['invalid_range']);return result
    flows=[(valid[p.trading_date].real_buy_volume-valid[p.trading_date].real_sell_volume)*p.last_price/10 for p in recent]
    turnover=sum(p.turnover_rials/10 for p in recent)
    net=sum(flows);recent_net=sum(flows[-count//2:]);last5=sum(flows[-5:])
    width=(high/low-1)*100;drift=(recent[-1].close_price/recent[0].close_price-1)*100
    if turnover<=0 or not all(math.isfinite(v) for v in [net,recent_net,last5,turnover,width,drift]):
        result.update(status='invalid',reasons=['invalid_numeric_result']);return result
    ratio=net/turnover
    positive=sum(v>0 for v in flows)
    checks=dict(range_too_wide=width>params['accumulation_range_max_percent'],
                price_already_trending=abs(drift)>params['accumulation_drift_max_percent'],
                nonpositive_cumulative_flow=net<=0,insufficient_positive_days=positive<count*params['accumulation_positive_fraction'],
                weak_net_flow_share=ratio<params['accumulation_net_turnover_min'],recent_distribution=recent_net<=0 or last5<=0)
    result.update(status='ready',qualified=not any(checks.values()),reasons=[k for k,v in checks.items() if v],
                  range_low=low,range_high=high,range_width_percent=width,price_drift_percent=drift,
                  net_real_inflow=net,positive_days=positive,net_turnover_ratio=ratio,
                  recent_half_inflow=recent_net,last5_inflow=last5)
    return result


def _best(profiles,after=None):
    candidates=[p for p in profiles if p['qualified'] and (after is None or p['start_session']>after)]
    return max(candidates,key=lambda p:p['window']) if candidates else None


def build_accumulation_history(price_payload,client_payload,inscode,day,settings=None):
    """Summarize observed completed sessions before day; retain a fixed break anchor."""
    params=parameters(settings)
    out=dict(version=VERSION,asof=day.isoformat(),inscode=inscode,status='unavailable',
             last_session=None,last_reference_close=None,profiles=[],anchor=None,episode=None,
             average_volume_30d=None,reasons=[],settings=params,source='official_daily_aggregates_unadjusted')
    try:
        prices=parse_prices(price_payload,inscode,start=day-timedelta(days=365),end=day-timedelta(days=1))
        prices=[p for p in prices if p.volume>0 and p.trade_count>0]
        clients=parse_clients(client_payload,inscode,start=day-timedelta(days=365),end=day-timedelta(days=1)) if client_payload is not None else []
        by_day={c.trading_date:c for c in clients}
        valid={p.trading_date:by_day[p.trading_date] for p in prices if p.trading_date in by_day and _clients_valid(p,by_day[p.trading_date])}
        if not prices:
            out.update(status='insufficient',reasons=['insufficient_sessions']);return out
        out.update(last_session=prices[-1].trading_date,last_reference_close=prices[-1].close_price)
        profiles=[_profile(prices,valid,n,params) for n in WINDOWS]
        out['profiles']=profiles
        if (day-date.fromisoformat(prices[-1].trading_date)).days>10:
            out.update(status='stale',reasons=['stale_history']);return out
        if _continuous(prices,30)[0]:out['average_volume_30d']=_mean(p.volume for p in prices[-30:])
        episode=None
        for i in range(20,len(prices)):
            current=prices[i]
            if episode is not None:
                episode['age_sessions']=i-episode['_index']
                if episode['state']=='breakout_confirmed':
                    # Require consecutive, unbroken observed prices since the opening.
                    okay,why=_continuous(prices[episode['_index']:i+1],i-episode['_index']+1)
                    if not okay:
                        episode.update(state='invalid_history',reason=why)
                    elif current.last_price<episode['failure_level'] and current.close_price<episode['failure_level']:
                        episode.update(state='breakout_failed',failure_session=current.trading_date,reason='completed_close_below_fixed_level')
                    elif episode['age_sessions']>params['accumulation_tracking_sessions']:
                        episode.update(state='post_breakout',reason='tracking_window_ended')
            prefix=prices[:i]
            ready30=_continuous(prefix,30)[0]
            current_client=valid.get(current.trading_date)
            if not ready30 or current_client is None:continue
            candidates=[_profile(prefix,valid,n,params) for n in WINDOWS]
            anchor=_best(candidates,episode['breakout_session'] if episode else None)
            if anchor is None:continue
            mean=_mean(p.volume for p in prefix[-30:])
            power=_power(current_client)
            if not mean or power is None:continue
            level=anchor['range_high']*(1+params['accumulation_break_buffer_percent']/100)
            net=current_client.real_buy_volume-current_client.real_sell_volume
            if (current.last_price>=level and current.close_price>=level and current.volume/mean>=params['accumulation_break_volume_min']
                    and net>0 and math.isfinite(power) and power>=2 and _continuous(prices[:i+1],31)[0]):
                episode=dict(state='breakout_confirmed',reason='completed_close_volume_real_flow',window=anchor['window'],
                    range_start_session=anchor['start_session'],range_end_session=anchor['end_session'],
                    range_low=anchor['range_low'],range_high=anchor['range_high'],breakout_level=level,
                    failure_level=anchor['range_high']*(1-params['accumulation_fail_buffer_percent']/100),
                    breakout_session=current.trading_date,age_sessions=0,_index=i,
                    volume_ratio_at_break=current.volume/mean,confirmation_basis='completed_daily_close_and_last')
        out['anchor']=_best(profiles,episode['breakout_session'] if episode else None)
        if episode:
            episode.pop('_index',None);out['episode']=episode
        ready=any(p['status']=='ready' for p in profiles)
        out.update(status='ready' if ready else 'insufficient' if all(p['status']=='insufficient' for p in profiles) else 'unavailable',
                   reasons=[] if ready else list(dict.fromkeys(reason for p in profiles for reason in p['reasons'])))
        # Deterministic inputs must always be safe for snapshot serialization.
        import json
        json.dumps(out,allow_nan=False)
        return out
    except (ValueError,TypeError,KeyError,OverflowError,ZeroDivisionError) as exc:
        out.update(status='invalid',profiles=[],anchor=None,episode=None,average_volume_30d=None,reasons=['invalid_history:'+type(exc).__name__])
        return out


def assess_accumulation(stock,*,timestamp,quality_ok,queue_status,settings=None):
    """Live overlay on frozen prior-session anchors; live breakouts are provisional."""
    if not isinstance(timestamp,datetime) or timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError('Accumulation timestamp must include a timezone')
    params=parameters(settings)
    history=getattr(stock,'accumulation_context',None)
    history=history if isinstance(history,dict) else {}
    out=dict(version=VERSION,state='unavailable',status='unavailable',asof=timestamp.isoformat(),
             history_asof=history.get('asof'),last_session=history.get('last_session'),profiles=history.get('profiles',[]),
             confirmation='none',window=None,range_low=None,range_high=None,breakout_level=None,failure_level=None,
             breakout_session=None,age_sessions=None,volume_ratio_30d=None,reasons=[],settings=params)
    if quality_ok is not True:
        out.update(status='invalid',reasons=['invalid_live_data']);return out
    if history.get('asof')!=timestamp.astimezone(TEHRAN).date().isoformat() or history.get('status')!='ready':
        out['reasons']=history.get('reasons') or ['history_unavailable'];return out
    if not _finite(stock.previous_close,True) or not _finite(history.get('last_reference_close'),True) or abs(stock.previous_close/history['last_reference_close']-1)>.001:
        out.update(status='invalid',reasons=['current_reference_break']);return out
    if history.get('version')!=VERSION or history.get('settings')!=params:
        out['reasons']=['history_policy_mismatch'];return out
    episode=history.get('episode');anchor=history.get('anchor')
    if episode and episode.get('state')=='invalid_history' and anchor is None:
        out.update(status='invalid',reasons=['episode_reference_break']);return out
    use_episode=episode is not None and anchor is None
    if use_episode:
        chosen=episode
        out.update(window=chosen['window'],range_low=chosen['range_low'],range_high=chosen['range_high'],
                   breakout_level=chosen['breakout_level'],failure_level=chosen['failure_level'],
                   breakout_session=chosen['breakout_session'],age_sessions=chosen['age_sessions'])
    elif anchor:
        chosen=anchor
        out.update(window=chosen['window'],range_low=chosen['range_low'],range_high=chosen['range_high'],
                   breakout_level=chosen['range_high']*(1+params['accumulation_break_buffer_percent']/100),
                   failure_level=chosen['range_high']*(1-params['accumulation_fail_buffer_percent']/100))
    else:
        out.update(status='ready',state='no_pattern',reasons=['no_qualified_accumulation_range']);return out
    out['range_start_session']=chosen.get('range_start_session',chosen.get('start_session'))
    out['range_end_session']=chosen.get('range_end_session',chosen.get('end_session'))
    if use_episode:out['volume_ratio_at_break']=chosen.get('volume_ratio_at_break')
    for name in ('range_low','range_high','breakout_level','failure_level'):
        value=out.get(name)
        if not isinstance(value,(int,float)) or isinstance(value,bool) or not math.isfinite(value):
            out.update(status='invalid',state='unavailable',reasons=['invalid_numeric_result'])
            for key in ('range_low','range_high','breakout_level','failure_level'):out[key]=None
            return out
    price=stock.last_price
    real_values=(stock.real_buy_volume,stock.real_sell_volume)
    counts=(stock.real_buy_count,stock.real_sell_count)
    if (not _finite(price,True) or not _finite(stock.total_volume) or not all(_finite(v) for v in real_values)
            or max(real_values)>stock.total_volume or not all(isinstance(c,int) and not isinstance(c,bool) and c>=0 for c in counts)
            or any(v>0 and c==0 for v,c in zip(real_values,counts))):
        out.update(status='invalid',reasons=['invalid_live_values']);return out
    if queue_status!='clear':
        out.update(status='blocked' if queue_status=='locked' else 'unavailable',state='blocked',reasons=['buy_queue_'+str(queue_status)]);return out
    mean=history.get('average_volume_30d')
    ratio=stock.total_volume/mean if _finite(mean,True) else None
    if ratio is not None and not math.isfinite(ratio):ratio=None
    out['volume_ratio_30d']=ratio
    day_high=getattr(stock,'day_high_price',None)
    day_low=getattr(stock,'day_low_price',None)
    if (day_high is not None and (not _finite(day_high,True) or day_high<price)
            or day_low is not None and (not _finite(day_low,True) or day_low>price)
            or day_high is not None and day_low is not None and day_high<day_low):
        out.update(status='invalid',reasons=['inconsistent_live_range']);return out
    if use_episode:
        out.update(status='ready',state=episode['state'],confirmation=episode['confirmation_basis'],reasons=[episode['reason']])
        if episode['state']=='breakout_failed':out['confirmation']='completed_daily_failure'
        elif episode['state']=='post_breakout':out['confirmation']='historical_only'
        if episode['state']=='breakout_confirmed':
            if price<out['failure_level']:
                out.update(state='breakout_failed',confirmation='live_provisional',reasons=['live_return_below_fixed_level'])
            elif stock.real_buy_volume<=stock.real_sell_volume:
                out.update(state='breakout_under_pressure',reasons=['current_real_flow_nonpositive'])
            elif price<out['breakout_level']:
                out.update(state='breakout_retest',reasons=['retest_fixed_level'])
        return out
    net=stock.real_buy_volume-stock.real_sell_volume
    power=_power(stock)
    if price<out['range_low']*(1-params['accumulation_fail_buffer_percent']/100):
        out.update(status='ready',state='range_broken_down',reasons=['live_price_below_range']);return out
    if (_finite(day_high,True) and day_high>=out['breakout_level'] and price<out['failure_level']
            and ratio is not None and ratio>=params['accumulation_break_volume_min']):
        out.update(status='ready',state='failed_attempt',confirmation='live_provisional',reasons=['intraday_high_crossed_then_returned']);return out
    if price>=out['breakout_level']:
        supported=ratio is not None and ratio>=params['accumulation_break_volume_min'] and net>0 and power is not None and math.isfinite(power) and power>=2
        out.update(status='ready',state='breakout_observed' if supported else 'price_break_unconfirmed',
                   confirmation='live_provisional',reasons=['live_bar_not_completed'] if supported else ['break_volume_or_real_demand_missing'])
    elif price>=out['range_high']*(1-params['accumulation_near_percent']/100) and net>0 and power is not None and math.isfinite(power) and power>=1.5:
        out.update(status='ready',state='near_breakout',reasons=['near_range_high_with_real_demand'])
    else:
        out.update(status='ready',state='accumulation_candidate',reasons=['qualified_prior_accumulation'])
    return out
