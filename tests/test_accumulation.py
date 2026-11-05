"""Entirely synthetic daily bars; no actual instruments or network calls."""
from dataclasses import replace
from datetime import date,datetime,timedelta,timezone
import copy
import json

import pytest

from accumulation import build_accumulation_history,assess_accumulation,parameters
from config import Settings
from demo import demo_snapshot

DAY=date(2026,11,5)
AT=datetime(2026,11,5,7,tzinfo=timezone.utc)


def payloads(count=65,break_at=None,fail_at=None):
    prices=[];clients=[]
    for i in range(count):
        day=DAY-timedelta(days=count-i)
        price=100.;volume=1000.;high=102.;low=98.
        if break_at is not None and i>=break_at:
            price=104.;volume=2000.;high=105.;low=103.
        if fail_at is not None and i>=fail_at:
            price=100.;high=101.;low=99.
        previous=100. if i==0 else prices[-1]['pClosing']
        prices.append(dict(insCode='1',dEven=int(day.strftime('%Y%m%d')),priceFirst=price,priceMax=high,
                           priceMin=low,pClosing=price,pDrCotVal=price,priceYesterday=previous,
                           qTotTran5J=volume,qTotCap=volume*price,zTotTran=10))
        clients.append(dict(insCode='1',dEven=int(day.strftime('%Y%m%d')),buy_I_Volume=volume*.8,
                            sell_I_Volume=volume*.2,buy_N_Volume=volume*.2,sell_N_Volume=volume*.8,
                            buy_I_Count=2,sell_I_Count=8,buy_N_Count=1,sell_N_Count=2))
    return {'closingPriceDaily':prices},{'clientType':clients}


def history(*args,**kwargs):
    p,c=payloads(*args,**kwargs)
    return build_accumulation_history(p,c,'1',DAY)


def live(ctx,price=100,volume=1000,high=None):
    sample=demo_snapshot(AT,21).stocks[0]
    return replace(sample,inscode='1',last_price=price,previous_close=ctx['last_reference_close'],
                   total_volume=volume,real_buy_volume=volume*.8,real_sell_volume=volume*.2,
                   real_buy_count=2,real_sell_count=8,day_high_price=high or price,day_low_price=min(98,price),
                   accumulation_context=ctx)


def assess(ctx,price=100,volume=1000,high=None,**kwargs):
    return assess_accumulation(live(ctx,price,volume,high),timestamp=AT,quality_ok=True,queue_status='clear',**kwargs)


def test_20_and_40_session_profiles_and_cumulative_flows():
    ctx=history()
    assert ctx['status']=='ready' and ctx['anchor']['window']==40
    for profile in ctx['profiles']:
        assert profile['qualified']
        assert profile['positive_days']==profile['window']
        assert profile['net_real_inflow']==6000*profile['window']
    out=assess(ctx)
    assert out['state']=='near_breakout' and out['window']==40
    assert out['breakout_level']==pytest.approx(102.51)


def test_fewer_than_20_is_unknown_and_40_missing_does_not_fake_40_coverage():
    ctx=history(19)
    assert ctx['status']=='insufficient' and assess(ctx)['state']=='unavailable'
    ctx=history(25)
    assert ctx['anchor']['window']==20
    assert ctx['profiles'][1]['status']=='insufficient'


def test_today_and_future_do_not_change_reference_or_profiles():
    p,c=payloads()
    before=build_accumulation_history(p,c,'1',DAY)
    for day in (DAY,DAY+timedelta(days=1)):
        raw=int(day.strftime('%Y%m%d'))
        p['closingPriceDaily'].append(dict(p['closingPriceDaily'][-1],dEven=raw,priceMax=99999,qTotTran5J=1e12))
        c['clientType'].append(dict(c['clientType'][-1],dEven=raw,buy_I_Volume=1e12))
    assert build_accumulation_history(p,c,'1',DAY)==before


def test_missing_middle_client_is_unknown_not_replaced_with_an_older_session():
    p,c=payloads();c['clientType'].pop(-5)
    ctx=build_accumulation_history(p,c,'1',DAY)
    assert ctx['anchor'] is None
    assert all(v['status']=='unavailable' for v in ctx['profiles'])
    assert assess(ctx)['state']=='unavailable'


def test_wide_range_and_one_day_net_buying_are_not_sustained_accumulation():
    p,c=payloads()
    p['closingPriceDaily'][-3]['priceMax']=140
    assert build_accumulation_history(p,c,'1',DAY)['anchor'] is None
    p,c=payloads()
    for row in c['clientType'][:-1]:row.update(buy_I_Volume=400,sell_I_Volume=600,buy_N_Volume=600,sell_N_Volume=400)
    ctx=build_accumulation_history(p,c,'1',DAY)
    assert ctx['anchor'] is None
    assert all('insufficient_positive_days' in row['reasons'] for row in ctx['profiles'])


def test_reference_break_and_stale_history_cannot_confirm():
    p,c=payloads();p['closingPriceDaily'][-2]['priceYesterday']=50
    ctx=build_accumulation_history(p,c,'1',DAY)
    assert ctx['status']=='unavailable' and ctx['anchor'] is None
    p,c=payloads()
    assert build_accumulation_history(p,c,'1',DAY+timedelta(days=20))['status']=='stale'


def test_live_break_is_provisional_not_a_completed_day_confirmation():
    ctx=history()
    result=assess(ctx,price=104,volume=2000)
    assert result['state']=='breakout_observed'
    assert result['confirmation']=='live_provisional'
    assert assess(ctx,price=104,volume=1100)['state']=='price_break_unconfirmed'
    assert assess(ctx,price=101)['state']=='near_breakout'
    assert assess(ctx,price=99)['state']=='accumulation_candidate'


def test_completed_breakout_uses_prior_range_and_keeps_anchor_fixed():
    ctx=history(break_at=62)
    episode=ctx['episode']
    assert episode['state']=='breakout_confirmed'
    assert episode['range_high']==102
    assert episode['range_end_session']<episode['breakout_session']
    assert ctx['profiles'][0]['range_high']==105  # rollingrange grew; episodeanchor did not.
    result=assess(ctx,price=104,volume=1000)
    assert result['state']=='breakout_confirmed' and result['range_high']==102
    assert assess(ctx,price=102)['state']=='breakout_retest'
    assert assess(ctx,price=100)['state']=='breakout_failed'


def test_failed_and_aged_episodes_are_explicit_and_deterministic_after_restart():
    ctx=history(break_at=62,fail_at=64)
    assert ctx['episode']['state']=='breakout_failed'
    assert assess(ctx)['state']=='breakout_failed'
    assert json.loads(json.dumps(ctx,allow_nan=False))==ctx
    assert history(break_at=62,fail_at=64)==ctx
    old=history(break_at=56)
    assert old['episode']['state']=='post_breakout'
    assert assess(old,price=104)['state']=='post_breakout'


def test_intraday_failed_attempt_needs_observed_high_and_volume():
    ctx=history()
    result=assess(ctx,price=100,volume=2000,high=104)
    assert result['state']=='failed_attempt' and result['confirmation']=='live_provisional'
    assert assess(ctx,price=100,volume=1000,high=104)['state']!='failed_attempt'
    assert assess(ctx,price=96)['state']=='range_broken_down'


def test_invalid_live_data_queue_or_today_corporate_break_does_not_reassure():
    ctx=history()
    assert assess_accumulation(live(ctx),timestamp=AT,quality_ok=False,queue_status='clear')['status']=='invalid'
    assert assess_accumulation(live(ctx),timestamp=AT,quality_ok=True,queue_status='locked')['status']=='blocked'
    changed=replace(live(ctx),previous_close=50)
    assert assess_accumulation(changed,timestamp=AT,quality_ok=True,queue_status='clear')['reasons']==['current_reference_break']
    bad=replace(live(ctx),day_high_price=50)
    assert assess_accumulation(bad,timestamp=AT,quality_ok=True,queue_status='clear')['status']=='invalid'


def test_replay_policy_mismatch_is_unknown_not_mixed_with_new_thresholds():
    ctx=history()
    assert assess(ctx,settings=replace(Settings(),accumulation_near_percent=1))['reasons']==['history_policy_mismatch']


def test_extreme_history_is_json_safe_and_not_qualified():
    p,c=payloads()
    for row in p['closingPriceDaily']:row['qTotCap']=1e308
    ctx=build_accumulation_history(p,c,'1',DAY)
    json.dumps(ctx,allow_nan=False)
    assert not ctx['anchor']


@pytest.mark.parametrize('kwargs',[dict(accumulation_positive_fraction=.2),dict(accumulation_tracking_sessions=True),
    dict(accumulation_net_turnover_min=2),dict(accumulation_break_volume_min=0)])
def test_invalid_configuration(kwargs):
    with pytest.raises(ValueError):Settings(**kwargs)


def test_missing_40_session_coverage_does_not_turn_into_negative_or_full_coverage():
    p,c=payloads();c['clientType'].pop(-30)
    ctx=build_accumulation_history(p,c,'1',DAY)
    assert ctx['anchor']['window']==20
    assert ctx['profiles'][0]['qualified'] is True
    assert ctx['profiles'][1]['qualified'] is None


def test_live_numeric_overflow_never_confirms_volume_or_serializes_infinity():
    ctx=history();ctx['average_volume_30d']=1e-308
    out=assess(ctx,price=104,volume=1e308)
    assert out['volume_ratio_30d'] is None and out['state']=='price_break_unconfirmed'
    json.dumps(out,allow_nan=False)
    ctx=history();ctx['anchor']['range_high']=1.797e308
    out=assess(ctx)
    assert out['status']=='invalid' and out['breakout_level'] is None
    json.dumps(out,allow_nan=False)


def test_naive_live_clock_is_rejected():
    with pytest.raises(ValueError):
        assess_accumulation(live(history()),timestamp=AT.replace(tzinfo=None),quality_ok=True,queue_status='clear')
