"""Cache, analyzer, immutable storage, replay and presentation integration offline."""
import asyncio
from dataclasses import replace
from datetime import timedelta
import json
import sqlite3
import pandas as pd

from test_accumulation import DAY,AT,payloads,history,live
from accumulation import assess_accumulation
from analyzer import Analyzer
from alert import _accumulation_summary
from config import Settings
from database import Database
from demo import demo_snapshot
from feature_view import expand_context
from recording import append_snapshot,read_snapshots
from volume_history import VolumeHistory


def scaled_payloads():
    prices,clients=payloads()
    for row in prices['closingPriceDaily']:
        for name in ('priceFirst','priceMax','priceMin','pClosing','pDrCotVal','priceYesterday'):row[name]*=100
        row['qTotTran5J']*=1000;row['qTotCap']*=100000
    for row in clients['clientType']:
        for name in ('buy_I_Volume','sell_I_Volume','buy_N_Volume','sell_N_Volume'):row[name]*=1000
    return prices,clients


def test_cached_history_reaches_metrics_signal_and_events_without_network(tmp_path):
    class Offline:
        async def get(self,route):raise AssertionError('Unexpected network')
        async def close(self):pass
    settings=replace(Settings(),database_path=tmp_path/'test.db')
    service=VolumeHistory(settings,client=Offline());analyzer=Analyzer(settings)
    prices,clients=scaled_payloads()
    service._cache_document(('1',DAY),dict(inscode='1',asof=DAY.isoformat(),payload=prices,clients_payload=clients))
    try:
        for tick in range(22):
            at=AT-timedelta(seconds=(21-tick)*30)
            raw=demo_snapshot(at,tick)
            sample=replace(raw,stocks=[replace(raw.stocks[0],inscode='1',day_high_price=10100)])
            enriched=service.apply(sample)
            result=analyzer.analyze(enriched,now=at)
        metric=result.stocks[0]
        pattern=json.loads(metric.accumulation_json)
        assert pattern['state']=='near_breakout' and pattern['window']==40
        assert metric.eligible
        db=Database(settings)
        try:
            created=db.persist(result,source='demo',assessment_at=AT)
            assert len(created)==1
            assert json.loads(created[0]['accumulation_json'])['state']=='near_breakout'
            evidence=json.loads(db.signal_events()[0]['evidence_json'])
            assert json.loads(evidence['accumulation_json'])==pattern
            assert 'near_breakout' in _accumulation_summary(created[0])
            view=expand_context(pd.DataFrame(db.read_table('stock_metric_logs')))
            assert view.iloc[0]['accumulation.profile40.qualified']==True
            metric.accumulation_json='{}'
            assert json.loads(db.read_table('buy_signals')[0]['accumulation_json'])==pattern
        finally:db.close()
        path=append_snapshot(tmp_path/'snapshots',enriched,recorded_at=AT)
        _,loaded=next(read_snapshots(path))
        assert loaded==enriched
        again=Analyzer(settings).analyze(loaded,now=AT)
        assert json.loads(again.stocks[0].accumulation_json)['state']=='near_breakout'
    finally:asyncio.run(service.close())


def test_old_database_column_upgrade_and_old_recording_context_remain_unknown(tmp_path):
    settings=replace(Settings(),database_path=tmp_path/'old.db')
    analyzer=Analyzer(settings)
    for tick in range(22):
        at=AT-timedelta(seconds=(21-tick)*30)
        result=analyzer.analyze(demo_snapshot(at,tick),now=at)
    db=Database(settings);db.persist(result);db.close()
    with sqlite3.connect(settings.database_path) as conn:
        for table in ('stock_metric_logs','buy_signals'):conn.execute(f'ALTER TABLE {table} DROP COLUMN accumulation_json')
    db=Database(settings)
    try:
        assert len(db.read_table('buy_signals'))==3
        assert all(row['accumulation_json'] is None for row in db.read_table('buy_signals'))
        view=expand_context(pd.DataFrame(db.read_table('buy_signals')))
        assert view['accumulation.state'].eq('not_assessed').all()
    finally:db.close()


def test_no_change_to_original_money_score_or_candidate_conditions():
    ctx=history();a=Analyzer(Settings());b=Analyzer(Settings())
    for tick in range(22):
        at=AT-timedelta(seconds=(21-tick)*30)
        raw=demo_snapshot(at,tick)
        ra=a.analyze(raw,now=at)
        rb=b.analyze(replace(raw,stocks=[replace(s,accumulation_context=ctx) for s in raw.stocks]),now=at)
    assert [(s.inscode,s.smart_score,s.eligible,s.reason) for s in ra.stocks]==[(s.inscode,s.smart_score,s.eligible,s.reason) for s in rb.stocks]


def test_live_negative_flow_is_pressure_not_a_new_positive_confirmation():
    ctx=history(break_at=62)
    sample=replace(live(ctx,price=104),real_buy_volume=200,real_sell_volume=800)
    out=assess_accumulation(sample,timestamp=AT,quality_ok=True,queue_status='clear')
    assert out['state']=='breakout_under_pressure'
