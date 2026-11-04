"""Offline integration with synthetic daily and intraday histories, no HTTP."""
import json
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import sqlite3

import pandas as pd
import pytest

from analyzer import Analyzer
from config import Settings
from confirmation import confirm_level_one
from database import Database
from demo import demo_snapshot
from feature_view import expand_context
from history_features import daily_features,with_live_ratios
from intraday_volume import IntradayVolume

AT=datetime(2026,11,3,7,tzinfo=timezone.utc)


def history_context():
    prices=[];clients=[]
    for i in range(1,66):
        day=int((AT.date()-timedelta(days=i)).strftime('%Y%m%d'))
        prices.append(dict(insCode='1',dEven=day,priceFirst=10000,priceMax=10100,priceMin=9900,
                           pClosing=10000,pDrCotVal=10000,priceYesterday=10000,qTotTran5J=1_000_000,qTotCap=1e10,zTotTran=1000))
        clients.append(dict(insCode='1',dEven=day,buy_I_Volume=800000,sell_I_Volume=200000,
                            buy_N_Volume=200000,sell_N_Volume=800000,buy_I_Count=100,sell_I_Count=200,buy_N_Count=5,sell_N_Count=10))
    return daily_features({'closingPriceDaily':prices},{'clientType':clients},'1',AT.date())


def snap(at,tick=21):
    original=demo_snapshot(at,tick)
    s=replace(original.stocks[0],inscode='1',last_price=10100,previous_close=10000)
    return replace(original,source='live',stocks=[s])


def test_end_to_end_samehour_multiday_essential_and_frozen_signal_context(tmp_path):
    settings=replace(Settings(),database_path=tmp_path/'live.db')
    now=[AT]
    service=IntradayVolume(settings,clock=lambda:now[0])
    db=Database(settings)
    try:
        for days in (1,2,3,6,7):
            now[0]=AT-timedelta(days=days)
            service.apply(snap(now[0],tick=0))
        # Prior same-clock totals ~24m; today's47m exceeds threshold1.8.
        analyzer=Analyzer(settings);daily=history_context()
        for tick in range(22):
            at=AT-timedelta(seconds=(21-tick)*30)
            now[0]=at
            raw=snap(at,120+tick)
            stock=raw.stocks[0]
            stock=replace(stock,daily_context=with_live_ratios(daily,stock),average_volume_30d=1_000_000,
                          history_sessions=30,history_last_session='2026-11-02',history_status='ready')
            attached=service.apply(replace(raw,stocks=[stock]))
            result=analyzer.analyze(attached,now=at)
        metric=result.stocks[0]
        assert json.loads(metric.same_time_json)['same_time_samples']==5
        assert metric.level_one_confirmation=='confirmed',metric.level_one_reasons
        assert metric.eligible
        signals=db.persist(result)
        assert len(signals)==1
        saved=db.read_table('buy_signals')[0]
        assert saved['level_one_confirmation']=='confirmed'
        assert json.loads(saved['daily_context_json'])['positive_real_days_10']==10
        assert json.loads(saved['essential_json'])['institutional_net_inflow'] < 0
        display=expand_context(pd.DataFrame(db.read_table('stock_metric_logs')))
        assert display.iloc[0]['same_time.same_time_rvol']>=1.8
        # No mutable reference to history/cache can rewrite recorded evidence.
        daily['positive_real_days_10']=0
        assert json.loads(db.read_table('buy_signals')[0]['daily_context_json'])['positive_real_days_10']==10
    finally:
        db.close();service.close()


def good_inputs():
    return (dict(status='ok',institutional_status='ok',buyer_power=3,real_net_inflow=100,
                 price_return_5m_percent=0,continuity_status='confirmed',sustained_inflow=True),
            dict(multiday_confirmation='supported'),dict(same_time_confirmation='supported'))


def test_confirmation_missing_and_observed_negative_are_distinct():
    essential,daily,same=good_inputs()
    assert confirm_level_one(essential,daily,same,quality_ok=True,transfer_risk='not_flagged')[0]=='confirmed'
    assert confirm_level_one(essential,daily,{},quality_ok=True,transfer_risk='not_flagged')[0]=='insufficient_data'
    assert confirm_level_one(essential,daily,same,quality_ok=True,transfer_risk='high')[0]=='not_confirmed'
    assert confirm_level_one(essential,daily,same,quality_ok=False,transfer_risk='not_flagged')[0]=='invalid'
    assert confirm_level_one(dict(essential,price_return_5m_percent=-.1),daily,same,quality_ok=True,transfer_risk='not_flagged')[0]=='not_confirmed'


def test_upgrade_adds_nullable_context_without_rewriting_old_signals(tmp_path):
    settings=replace(Settings(),database_path=tmp_path/'old.db')
    db=Database(settings)
    analyzer=Analyzer(settings)
    for tick in range(22):
        at=AT-timedelta(seconds=(21-tick)*30)
        result=analyzer.analyze(demo_snapshot(at,tick),now=at)
    assert len(db.persist(result))==3
    db.close()
    cols=('essential_json','daily_context_json','same_time_json','level_one_confirmation','level_one_reasons')
    with sqlite3.connect(settings.database_path) as conn:
        for table in ('stock_metric_logs','buy_signals'):
            for name in cols:conn.execute(f'ALTER TABLE {table} DROP COLUMN {name}')
    db=Database(settings)
    try:
        old=db.read_table('buy_signals')
        assert len(old)==3
        assert all(s['essential_json'] is None and s['level_one_confirmation'] is None for s in old)
    finally:db.close()


def test_feature_view_handles_legacy_and_corrupt_json_without_inventing_values():
    frame=pd.DataFrame([dict(symbol='old',essential_json=None),dict(symbol='bad',essential_json='{bad')])
    view=expand_context(frame)
    assert len(view)==2 and 'essential.real_net_inflow' not in view


@pytest.mark.parametrize('kwargs',[dict(same_time_min_sessions=1),dict(same_time_min_sessions=21),
                                    dict(same_time_tolerance_seconds=999),dict(confirmation_cycles=1)])
def test_new_configuration_rejects_misleading_coverage(kwargs):
    with pytest.raises(ValueError):Settings(**kwargs)
