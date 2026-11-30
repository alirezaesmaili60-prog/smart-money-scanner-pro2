"""All-symbol defaults, >500 coverage and incremental refresh without any HTTP."""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import os
import json

import pandas as pd
import pytest
from sqlalchemy import insert
from streamlit.testing.v1 import AppTest

from config import Settings
from analyzer import Analyzer
from demo import demo_snapshot
from database import Database,StockMetricLog
from app import write_status
from history_request import submit_request,read_request,update_request
from accumulation_history import historical_report,merge_reports
from test_accumulation import AT,DAY
from ui_helpers import finish_history


def seed_logs(settings,count=650):
    result=Analyzer(settings).analyze(demo_snapshot(AT,21),now=AT)
    values=Database._values(result.stocks[0],StockMetricLog)
    db=Database(settings)
    try:
        with db.engine.begin() as conn:
            conn.execute(insert(StockMetricLog),[dict(values,inscode=str(i),symbol='نماد'+str(i)) for i in range(1,count+1)])
    finally:db.close()


def test_catalog_includes_symbols_absent_from_latest_batch_and_has_latest_metadata(tmp_path):
    s=replace(Settings(),database_path=tmp_path/'main.db')
    seed_logs(s,3)
    db=Database(s)
    try:
        original=db.read_table('stock_metric_logs')[0]
        original.pop('id')
        original.update(timestamp=AT+timedelta(minutes=1),symbol='نام تازه')
        with db.engine.begin() as conn:conn.execute(insert(StockMetricLog),original)
        rows=db.known_symbols()
        assert len(rows)==3 and {r['inscode'] for r in rows}=={'1','2','3'}
        assert next(r['symbol'] for r in rows if r['inscode']==original['inscode'])=='نام تازه'
    finally:db.close()


def test_more_than_500_symbols_can_be_analyzed_and_requested_without_truncation(tmp_path):
    s=replace(Settings(),database_path=tmp_path/'main.db')
    symbols=[dict(inscode=str(i)) for i in range(1,651)]
    report=historical_report(s,symbols,as_of=DAY)
    assert report['checked']==650 and len(report['missing_codes'])==650
    job=submit_request(s.database_path,report['missing_codes'])
    assert read_request(s.database_path)['codes']==job['codes']
    assert len(job['codes'])==650
    extended=submit_request(s.database_path,['651'],extend=True)
    assert extended['id']==job['id'] and len(extended['codes'])==651
    assert submit_request(s.database_path,['651'],extend=True)['codes'].count('651')==1


def test_incremental_result_updates_only_expected_codes_and_preserves_total(tmp_path):
    s=replace(Settings(),database_path=tmp_path/'main.db')
    original=historical_report(s,[dict(inscode='1'),dict(inscode='2')],as_of=DAY)
    update=historical_report(s,[dict(inscode='2')],as_of=DAY)
    pattern=json.loads(update['rows'][0]['accumulation_json']);pattern['status']='ready'
    update['rows'][0]['accumulation_json']=json.dumps(pattern)
    merged=merge_reports(original,update)
    assert merged['checked']==2 and merged['ready']==1 and merged['missing_codes']==['1']
    assert merged['rows'][0]==original['rows'][0]
    assert original['ready']==0  # immutable prior report
    with pytest.raises(ValueError):merge_reports(original,dict(update,cutoff='2000-01-01'))
    with pytest.raises(ValueError):merge_reports(original,historical_report(s,[dict(inscode='3')],as_of=DAY))


def test_dashboard_automatically_checks_all_and_refreshes_only_downloaded_symbol(tmp_path,monkeypatch):
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    s=replace(Settings(),database_path=tmp_path/'main.db',status_path=tmp_path/'status.json')
    seed_logs(s)
    write_status(s.status_path,dict(source='live',state='outside_hours',database_path=str(s.database_path),history_enabled=True))
    monkeypatch.setenv('TSE_STATUS_PATH',str(s.status_path))
    import accumulation_history as module
    calls=[];original=module.historical_report
    def spy(settings,symbols,**kwargs):
        symbols=list(symbols);calls.append([r['inscode'] for r in symbols]);return original(settings,symbols,**kwargs)
    monkeypatch.setattr(module,'historical_report',spy)
    async def forbidden(*a,**k):raise AssertionError('UI attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=30)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    finish_history(app)
    assert not app.exception
    assert app.checkbox(key='accumulation_all_symbols').value is True
    assert len(calls)==1 and len(calls[0])==650
    assert app.session_state['accumulation_history_result']['report']['checked']==650
    app.run(timeout=30)
    assert len(calls)==1  # normal reruns do not repeat the whole study
    app.checkbox(key='accumulation_fetch_missing').check().run(timeout=30)
    assert not app.exception
    job=read_request(s.database_path)
    assert len(job['codes'])==650
    update_request(s.database_path,job['id'],dict(status='running',downloaded=['1'],failed=[]))
    app.run(timeout=30)
    finish_history(app)
    assert not app.exception and calls[-1]==['1']
    assert app.session_state['accumulation_history_result']['report']['checked']==650
    saved=app.session_state['accumulation_history_result']
    saved['calculated_at']=0
    app.run(timeout=30)
    finish_history(app)
    assert len(calls[-1])==650
    assert read_request(s.database_path)['id']==job['id']  # no duplicate job every5minutes
    app.checkbox(key='accumulation_all_symbols').uncheck().run(timeout=30)
    assert not app.exception
    assert len(app.multiselect(key='accumulation_history_symbols').value)==20


def test_large_market_request_and_progress_fit_mailbox_without_old_size_truncation(tmp_path):
    s=replace(Settings(),database_path=tmp_path/'main.db')
    codes=[str(10**30+i) for i in range(6000)]
    job=submit_request(s.database_path,codes)
    assert len(read_request(s.database_path)['codes'])==6000
    assert update_request(s.database_path,job['id'],dict(status='running',downloaded=codes[:3000],failed=[]))
    loaded=read_request(s.database_path)
    assert loaded['codes']==codes and len(loaded['downloaded'])==3000


def test_newly_received_symbols_are_not_hidden_by_initial_empty_catalog_cache(tmp_path,monkeypatch):
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    s=replace(Settings(),database_path=tmp_path/'main.db',status_path=tmp_path/'status.json')
    db=Database(s);db.close()
    write_status(s.status_path,dict(source='live',state='outside_hours',database_path=str(s.database_path)))
    monkeypatch.setenv('TSE_STATUS_PATH',str(s.status_path))
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    assert not app.exception
    seed_logs(s,count=3)
    app.run(timeout=20)
    finish_history(app)
    assert not app.exception
    assert app.session_state['accumulation_history_result']['report']['checked']==3
