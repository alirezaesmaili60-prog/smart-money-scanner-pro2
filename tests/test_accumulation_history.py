"""Read-only historical report and bounded local-engine history requests."""
import asyncio
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
import sqlite3
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from test_accumulation import DAY,AT,payloads
from accumulation_history import historical_report
from ui_helpers import finish_history
from history import HistoryStore,parse_prices,parse_clients
from config import Settings
from app import write_status
from database import Database
from analyzer import Analyzer
from demo import demo_snapshot
from history_request import submit_request,read_request,MAX_HISTORY_SYMBOLS
from volume_history import VolumeHistory


def settings(tmp_path):return replace(Settings(),database_path=tmp_path/'main.db',status_path=tmp_path/'status.json')


def seed_store(s):
    p,c=payloads()
    store=HistoryStore(s.database_path.parent/'data'/'history.sqlite3')
    try:store.save(parse_prices(p,'1'),parse_clients(c,'1'),source='tsetmc_daily_api')
    finally:store.close()


def test_offline_history_without_live_quote_works_afterhours_and_is_readonly(tmp_path,monkeypatch):
    s=settings(tmp_path);seed_store(s)
    async def forbidden(*a,**k):raise AssertionError('Report attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    db=Database(s);db.close()
    before=s.database_path.read_bytes()
    report=historical_report(s,[dict(inscode='1',symbol='نمونه')],as_of=DAY)
    pattern=json.loads(report['rows'][0]['accumulation_json'])
    assert pattern['state']=='accumulation_candidate' and pattern['window']==40
    assert report['ready']==1 and report['missing_codes']==[]
    assert 'last_price' not in report['rows'][0]
    assert report['rows'][0]['historical_close_rials']==100
    assert report['scope']=='historical_only_no_live_entry'
    assert s.database_path.read_bytes()==before
    with sqlite3.connect(s.database_path) as db:assert db.execute('select count(*) from buy_signals').fetchone()[0]==0


def test_old_raw_cache_can_compute_without_migrating_signals(tmp_path):
    s=settings(tmp_path);p,c=payloads()
    path=tmp_path/'data'/'volume_history'/DAY.isoformat()/'1.json';path.parent.mkdir(parents=True)
    path.write_text(json.dumps(dict(inscode='1',asof=DAY.isoformat(),payload=p,clients_payload=c)),encoding='utf-8')
    report=historical_report(s,[dict(inscode='1')],as_of=DAY)
    assert report['ready']==1 and not s.database_path.exists()
    assert json.loads(report['rows'][0]['accumulation_json'])['data_origin']=='local_api_cache'


def test_missing_or_partial_history_stays_unknown_and_sources_never_mix(tmp_path):
    s=settings(tmp_path)
    report=historical_report(s,[dict(inscode='1'),dict(inscode='2')],as_of=DAY)
    assert report['ready']==0 and report['missing_codes']==['1','2']
    seed_store(s)
    assert historical_report(s,[dict(inscode='1')],as_of=DAY,source='demo')['ready']==0
    assert historical_report(s,[dict(inscode='1')],as_of=DAY)['ready']==1


def test_historical_report_respects_cutoff_and_detects_completed_failure(tmp_path):
    s=settings(tmp_path);p,c=payloads(break_at=62,fail_at=64)
    store=HistoryStore(tmp_path/'data'/'history.sqlite3')
    try:store.save(parse_prices(p,'1'),parse_clients(c,'1'))
    finally:store.close()
    now=historical_report(s,[dict(inscode='1')],as_of=DAY)
    assert json.loads(now['rows'][0]['accumulation_json'])['state']=='breakout_failed'
    earlier=historical_report(s,[dict(inscode='1')],as_of=DAY-timedelta(days=3))
    assert json.loads(earlier['rows'][0]['accumulation_json'])['state']=='accumulation_candidate'


def test_explicit_history_request_is_serviced_while_market_is_closed(tmp_path,monkeypatch):
    s=settings(tmp_path);p,c=payloads()
    class Frozen(datetime):
        @classmethod
        def now(cls,tz=None):return AT
    monkeypatch.setattr('volume_history.datetime',Frozen)
    monkeypatch.setattr(Settings,'in_trading_session',lambda *a:False)
    class Client:
        def __init__(self):self.calls=[]
        async def get(self,route):
            self.calls.append(route)
            return c if route.startswith('ClientType/') else p
        async def close(self):pass
    async def no_wait(_):pass
    async def scenario():
        client=Client();service=VolumeHistory(s,client=client,sleep=no_wait)
        job=submit_request(s.database_path,['1'])
        try:
            service.process_history_request()
            assert read_request(s.database_path)['status']=='running'
            service.start()
            await asyncio.wait_for(service.queue.join(),timeout=1)
            service.process_history_request()
            done=read_request(s.database_path)
            assert done['id']==job['id'] and done['status']=='completed'
            assert done['downloaded']==['1'] and done['failed']==[]
            assert len(client.calls)==2
            assert historical_report(s,[dict(inscode='1')],as_of=DAY)['ready']==1
        finally:await service.close()
    asyncio.run(scenario())


def test_failed_history_job_reports_failure_not_fake_completion(tmp_path,monkeypatch):
    s=settings(tmp_path)
    class Client:
        async def get(self,route):raise ValueError('Invalid response')
        async def close(self):pass
    async def scenario():
        service=VolumeHistory(s,client=Client())
        submit_request(s.database_path,['1'])
        try:
            service.process_history_request();service.start()
            await asyncio.wait_for(service.queue.join(),timeout=1)
            service.process_history_request()
            job=read_request(s.database_path)
            assert job['status']=='completed_with_errors' and job['failed']==['1'] and job['downloaded']==[]
        finally:await service.close()
    asyncio.run(scenario())


def test_job_bounds_identity_and_queue_rate_limit(tmp_path):
    s=settings(tmp_path)
    for codes in ([],['../1'],['x'],[str(n) for n in range(MAX_HISTORY_SYMBOLS+1)]):
        with pytest.raises(ValueError):submit_request(s.database_path,codes)
    service=VolumeHistory(s,client=object())
    job=submit_request(s.database_path,[str(n) for n in range(1,20)])
    assert submit_request(s.database_path,job['codes'])['id']==job['id']
    with pytest.raises(ValueError):submit_request(s.database_path,['999'])
    service.process_history_request()
    assert service.queue.qsize()==s.volume_history_max_per_cycle
    service.process_history_request()
    assert service.queue.qsize()==s.volume_history_max_per_cycle


def test_dashboard_button_computes_old_unassessed_rows_without_fetch(tmp_path,monkeypatch):
    for name in list(__import__('os').environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    s=settings(tmp_path);seed_store(s)
    analyzer=Analyzer(s)
    snapshot=demo_snapshot(AT,21)
    snapshot=replace(snapshot,stocks=[replace(snapshot.stocks[0],inscode='1')])
    result=analyzer.analyze(snapshot,now=AT)
    db=Database(s)
    try:
        db.persist(result)
        with db.engine.begin() as conn:conn.exec_driver_sql('UPDATE stock_metric_logs SET accumulation_json=NULL')
    finally:db.close()
    write_status(s.status_path,dict(state='outside_hours',source='live',database_path=str(s.database_path),history_enabled=True))
    monkeypatch.setenv('TSE_STATUS_PATH',str(s.status_path))
    async def forbidden(*a,**k):raise AssertionError('UI attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    assert not app.exception
    app.date_input(key='accumulation_history_cutoff').set_value(DAY).run(timeout=20)
    app.button(key='calculate_accumulation_history').click().run(timeout=20)
    finish_history(app)
    assert not app.exception
    frames=[f.value for f in app.dataframe if 'پایانی آخرین جلسه سابقه (ریال)' in f.value.columns]
    assert len(frames)==1
    assert frames[0]['وضعیت انباشت و شکست'].eq('انباشت احتمالی').all()
    assert not read_request(s.database_path)
    db=Database(s)
    try:assert all(r['accumulation_json'] is None for r in db.read_table('stock_metric_logs'))
    finally:db.close()


def test_dashboard_fetch_option_only_enqueues_local_request_not_http(tmp_path,monkeypatch):
    for name in list(__import__('os').environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    s=settings(tmp_path)
    snapshot=demo_snapshot(AT,21)
    snapshot=replace(snapshot,stocks=[replace(snapshot.stocks[0],inscode='1')])
    result=Analyzer(s).analyze(snapshot,now=AT)
    db=Database(s)
    try:db.persist(result)
    finally:db.close()
    write_status(s.status_path,dict(state='outside_hours',source='live',database_path=str(s.database_path),history_enabled=True))
    monkeypatch.setenv('TSE_STATUS_PATH',str(s.status_path))
    async def forbidden(*a,**k):raise AssertionError('Dashboard attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    app.checkbox(key='accumulation_fetch_missing').check().run(timeout=20)
    app.button(key='calculate_accumulation_history').click().run(timeout=20)
    finish_history(app)
    assert not app.exception
    job=read_request(s.database_path)
    assert job['status']=='requested' and job['codes']==['1']
    report=app.session_state['accumulation_history_result']['report']
    assert report['ready']==0 and report['missing_codes']==['1']


def test_latest_incomplete_history_is_not_replaced_by_older_positive_cache(tmp_path):
    s=settings(tmp_path);p,c=payloads()
    store=HistoryStore(tmp_path/'data'/'history.sqlite3')
    try:store.save(parse_prices(p,'1'),parse_clients({'clientType':c['clientType'][:-3]},'1'))
    finally:store.close()
    vintage=DAY-timedelta(days=3)
    path=tmp_path/'data'/'volume_history'/vintage.isoformat()/'1.json';path.parent.mkdir(parents=True)
    path.write_text(json.dumps(dict(inscode='1',asof=vintage.isoformat(),payload={'closingPriceDaily':p['closingPriceDaily'][:-3]},
                                   clients_payload={'clientType':c['clientType'][:-3]})),encoding='utf-8')
    report=historical_report(s,[dict(inscode='1')],as_of=DAY)
    pattern=json.loads(report['rows'][0]['accumulation_json'])
    assert pattern['last_session']==(DAY-timedelta(days=1)).isoformat()
    assert pattern['data_origin']=='history_database'
    assert pattern['state']=='unavailable' and report['ready']==0
