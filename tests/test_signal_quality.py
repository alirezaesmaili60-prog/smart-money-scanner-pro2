import asyncio
from dataclasses import replace
from datetime import date,datetime,timedelta,timezone
import sqlite3

import pytest

from app import demo_snapshot
from analyzer import Analyzer
from config import Settings
from database import Database
from signal_quality import assess
from volume_history import baseline,VolumeHistory

DAY=date(2026,11,3)
AT=datetime(2026,11,3,7,tzinfo=timezone.utc)


def payload(n=31):
    rows=[]
    for i in range(n):
        day=DAY-timedelta(days=i)
        rows.append(dict(insCode='1',dEven=int(day.strftime('%Y%m%d')),priceFirst=100,priceMax=110,
                         priceMin=90,pClosing=100,pDrCotVal=100,priceYesterday=100,
                         qTotTran5J=999999 if i==0 else 100,qTotCap=10000,zTotTran=10))
    return {'closingPriceDaily':rows}


def stock(**kw):
    original=demo_snapshot(AT,21).stocks[0]
    return replace(original,inscode='1',last_price=100,previous_close=100,total_volume=1000,
                   real_buy_volume=900,real_sell_volume=100,real_buy_count=2,real_sell_count=20,
                   average_volume_30d=100,history_sessions=30,history_status='ready',
                   history_last_session='2026-11-02',**kw)


def test_baseline_excludes_today_and_future_and_requires_30_sessions():
    doc=payload()
    doc['closingPriceDaily'].append(dict(doc['closingPriceDaily'][0],dEven=20261104,qTotTran5J=9999999))
    values=baseline(doc,'1',DAY)
    assert values['average_volume_30d']==100
    assert values['history_sessions']==30 and values['history_status']=='ready'
    assert values['history_last_session']=='2026-11-02'
    incomplete=baseline(payload(12),'1',DAY)
    assert incomplete['average_volume_30d'] is None and incomplete['history_status']=='insufficient'


def test_stale_history_is_not_ready():
    assert baseline(payload(),'1',DAY+timedelta(days=30))['history_status']=='stale'


def test_risk_is_a_warning_not_proof_or_probability():
    result=assess(stock())
    assert result.volume_ratio_30d==10 and result.transfer_risk=='high'
    assert result.signal_confirmation=='caution'
    assert 'not_proof' in result.transfer_reason
    normal=assess(replace(stock(),real_buy_count=20,real_sell_volume=800))
    assert normal.transfer_risk=='not_flagged' and normal.signal_confirmation=='supported'
    weak=assess(replace(stock(),average_volume_30d=1000,real_buy_count=20,real_sell_volume=800))
    assert weak.signal_confirmation=='weak_volume'


def test_unknown_invalid_or_missing_history_does_not_become_zero_risk():
    for sample in (replace(stock(),average_volume_30d=None,history_status='pending'),
                   replace(stock(),average_volume_30d=float('nan'))):
        result=assess(sample)
        assert result.volume_ratio_30d is None
        assert result.signal_confirmation!='supported'
    assert assess(stock(),valid=False).transfer_risk=='unknown'
    assert assess(replace(stock(),real_buy_volume=2000)).transfer_risk=='unknown'


class Client:
    def __init__(self):self.calls=0;self.closed=False
    async def get(self,route):
        self.calls+=1
        if route=='ClosingPrice/GetClosingPriceDailyList/1/0':return payload()
        assert route=='ClientType/GetClientTypeHistory/1'
        return {'clientType':[dict(insCode='1',recDate=r['dEven'],buy_I_Volume=70,sell_I_Volume=30,
                                  buy_N_Volume=30,sell_N_Volume=70,buy_I_Count=2,sell_I_Count=4,
                                  buy_N_Count=1,sell_N_Count=1) for r in payload()['closingPriceDaily']]}
    async def close(self):self.closed=True


def test_background_fetch_daily_cache_and_offline_restart(tmp_path):
    async def scenario():
        settings=replace(Settings(),database_path=tmp_path/'test.db',volume_history_interval_seconds=1.0)
        snap=replace(demo_snapshot(AT,21),stocks=[stock()])
        async def no_sleep(delay):pass
        client=Client();service=VolumeHistory(settings,client=client,sleep=no_sleep)
        service.start()
        try:
            pending=service.apply(snap)
            assert pending.stocks[0].history_status=='pending'
            await asyncio.wait_for(service.queue.join(),timeout=1)
            ready=service.apply(snap)
            assert ready.stocks[0].history_status=='ready'
            assert client.calls==2
        finally:await service.close()
        assert client.closed
        offline=VolumeHistory(settings,client=Client())
        try:
            loaded=offline.apply(snap)
            assert loaded.stocks[0].average_volume_30d==100
            assert offline.queue.empty() and offline.client.calls==0
        finally:await offline.close()
    asyncio.run(scenario())


def test_history_failure_retries_after_cooldown_without_faking_values(tmp_path):
    class Failed(Client):
        async def get(self,route):raise ValueError('bad response')
    async def scenario():
        service=VolumeHistory(replace(Settings(),database_path=tmp_path/'test.db'),client=Failed())
        snap=replace(demo_snapshot(AT,21),stocks=[stock()])
        service.start()
        try:
            service.apply(snap)
            await asyncio.wait_for(service.queue.join(),timeout=1)
            result=service.apply(snap)
            assert result.stocks[0].history_status=='unavailable'
            assert result.stocks[0].average_volume_30d==100  # input unchanged; assess rejects unavailable status
            assert service.queue.empty()
        finally:await service.close()
    asyncio.run(scenario())


def test_additive_migration_preserves_old_rows_and_does_not_fabricate_old_checks(tmp_path):
    settings=replace(Settings(),database_path=tmp_path/'test.db')
    db=Database(settings)
    analyzer=Analyzer(settings)
    result=analyzer.analyze(demo_snapshot(AT,21),now=AT)
    db.persist(result);db.close()
    names=('average_volume_30d','volume_ratio_30d','history_sessions','history_last_session',
           'history_status','transfer_risk','transfer_reason','signal_confirmation','assessment_version')
    with sqlite3.connect(settings.database_path) as conn:
        for table in ('stock_metric_logs','buy_signals'):
            for name in names:conn.execute(f'ALTER TABLE {table} DROP COLUMN {name}')
    db=Database(settings)
    try:
        rows=db.read_table('stock_metric_logs')
        assert len(rows)==4
        assert all(r['history_status'] is None for r in rows)
    finally:db.close()


def test_new_checks_are_logged_for_signals_without_changing_existing_rules(tmp_path):
    settings=replace(Settings(),database_path=tmp_path/'test.db')
    analyzer=Analyzer(settings)
    for tick in range(21):
        at=AT-timedelta(seconds=(21-tick)*30)
        analyzer.analyze(demo_snapshot(at,tick),now=at)
    snap=demo_snapshot(AT,21)
    enriched=replace(snap,stocks=[replace(s,average_volume_30d=s.total_volume/2,history_sessions=30,
                          history_last_session='2026-11-02',history_status='ready') for s in snap.stocks])
    result=analyzer.analyze(enriched,now=AT)
    assert sum(s.eligible for s in result.stocks)==3
    db=Database(settings)
    try:
        signals=db.persist(result)
        assert len(signals)==3
        assert all(s['volume_ratio_30d']==2 for s in signals)
        assert all(s['history_status']=='ready' for s in db.read_table('buy_signals'))
        assert all(s['volume_basis']=='base_volume' for s in signals)
    finally:db.close()


def test_cache_is_not_used_for_the_next_trading_day(tmp_path):
    async def scenario():
        service=VolumeHistory(replace(Settings(),database_path=tmp_path/'test.db'),client=Client())
        snap=replace(demo_snapshot(AT,21),stocks=[stock()])
        service.cache[('1',DAY)]=baseline(payload(),'1',DAY)
        next_day=replace(snap,timestamp=AT+timedelta(days=1))
        try:
            result=service.apply(next_day)
            assert result.stocks[0].history_status=='pending'
            assert ('1',DAY+timedelta(days=1)) in service.pending
        finally:await service.close()
    asyncio.run(scenario())
