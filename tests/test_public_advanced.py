from dataclasses import replace
from datetime import datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
import hashlib

import pytest
from streamlit.testing.v1 import AppTest

from app import write_status
from cloud_runtime import CloudOptions,cloud_settings
from database import Database
from public_advanced import read_public_analysis,TABS
from test_database import batch

AT=datetime(2026,11,2,7,tzinfo=timezone.utc)


def test_cloud_prunes_only_old_raw_batches_and_preserves_issued_signal_evidence(tmp_path):
    settings=cloud_settings(CloudOptions(),tmp_path)
    db=Database(settings)
    try:
        issued=db.persist(batch(AT),source='live',latest_only=True)
        original=db.read_table('buy_signals')[0]
        for tick in range(1,5):
            db.persist(batch(AT+timedelta(seconds=tick*30)),source='live',latest_only=True)
        stocks=db.read_table('stock_metric_logs');sectors=db.read_table('sector_snapshots')
        assert len(stocks)==len(sectors)==1
        assert stocks[0]['timestamp']==AT+timedelta(minutes=2)
        assert db.read_table('buy_signals')[0]==original
        assert len(db.latest_signal_states())==1 and issued
        # An older observation cannot displace the newest complete raw batch.
        db.persist(batch(AT+timedelta(seconds=15),eligible=False),source='live',latest_only=True)
        assert db.read_table('stock_metric_logs')[0]['timestamp']==AT+timedelta(minutes=2)
    finally:db.close()
    local=Database(replace(settings,database_path=tmp_path/'local.db'))
    try:
        local.persist(batch(AT),source='live')
        local.persist(batch(AT+timedelta(seconds=30)),source='live')
        assert len(local.read_table('stock_metric_logs'))==2
    finally:local.close()


def test_failed_cloud_batch_cannot_destroy_the_previous_snapshot(tmp_path,monkeypatch):
    settings=cloud_settings(CloudOptions(),tmp_path)
    db=Database(settings)
    try:
        db.persist(batch(AT),source='live',latest_only=True)
        before=db.latest_snapshot('stock_metric_logs')
        def fail(*a,**kw):raise RuntimeError('Interrupted transaction')
        monkeypatch.setattr(db,'_observe_lifecycle',fail)
        with pytest.raises(RuntimeError):db.persist(batch(AT+timedelta(seconds=30)),source='live',latest_only=True)
        assert db.latest_snapshot('stock_metric_logs')==before
    finally:db.close()


def test_empty_new_industry_batch_does_not_leave_old_industries_beside_fresh_stocks(tmp_path):
    settings=cloud_settings(CloudOptions(),tmp_path)
    db=Database(settings)
    try:
        db.persist(batch(AT),source='live',latest_only=True)
        current=batch(AT+timedelta(seconds=30));current.sectors=[]
        db.persist(current,source='live',latest_only=True)
        data=read_public_analysis(settings.database_path,'live')
        assert len(data['stocks'])==1 and data['sectors']==[]
    finally:db.close()


def test_reader_is_read_only_complete_and_filters_lifecycle_sources(tmp_path):
    settings=cloud_settings(CloudOptions(),tmp_path)
    assert not read_public_analysis(settings.database_path,'live')['stocks']
    assert not settings.database_path.exists()
    db=Database(settings)
    try:
        first=batch(AT)
        base=vars(first.stocks[0])
        first.stocks=[SimpleNamespace(**dict(base,inscode=str(i),symbol='نماد'+str(i),eligible=i==0)) for i in range(1205)]
        db.persist(first,source='live',latest_only=True)
        data=read_public_analysis(settings.database_path,'live')
        assert len(data['stocks'])==1205 and len(data['sectors'])==1
        assert data['stocks'][0]['timestamp'].tzinfo is not None
        assert len(data['signals'])==1 and len(data['management_states'])==1
        assert not read_public_analysis(settings.database_path,'demo')['signals']
        assert not read_public_analysis(settings.database_path,'unknown')['stocks']
        assert len(db.read_table('buy_signals'))==1
    finally:db.close()
    before=hashlib.sha256(settings.database_path.read_bytes()).digest()
    read_public_analysis(settings.database_path,'live')
    assert hashlib.sha256(settings.database_path.read_bytes()).digest()==before


def test_cloud_advanced_toggle_renders_eleven_populated_tabs_without_admin_actions(tmp_path,monkeypatch):
    import cloud_runtime
    from analyzer import Analyzer
    from demo import demo_snapshot
    settings=cloud_settings(CloudOptions(demo=True),tmp_path)
    analyzer=Analyzer(settings)
    for tick in range(22):
        at=AT+timedelta(seconds=30*tick)
        result=analyzer.analyze(demo_snapshot(at,tick),now=at)
    db=Database(settings)
    try:db.persist(result,source='demo',latest_only=True)
    finally:db.close()
    from opportunities import assess_batch
    from opportunity_store import OpportunityStore
    store=OpportunityStore(settings)
    try:store.persist(assess_batch(result,settings,source='demo',now=at))
    finally:store.close()
    write_status(settings.status_path,dict(source='demo',state='running',last_snapshot=at.isoformat()))
    class Engine:
        def touch(self):return 'active'
    engine=Engine();engine.settings=settings
    monkeypatch.setattr(cloud_runtime,'shared_cloud_engine',lambda options:engine)
    monkeypatch.setenv('TSE_CLOUD_DEMO','true')
    async def forbidden(*a,**kw):raise AssertionError('Public view attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'cloud_app.py')).run(timeout=30)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    assert not app.exception
    assert [tab.label for tab in app.tabs]==TABS
    assert len(app.tabs[1].dataframe[0].value)==4
    assert len(app.tabs[2].dataframe[0].value)==4
    assert len(app.tabs[3].dataframe[0].value)==3
    assert len(app.tabs[4].dataframe[0].value)==4
    assert len(app.tabs[5].dataframe[0].value)==4
    assert len(app.tabs[6].dataframe[0].value)==4
    assert len(app.tabs[7].dataframe[0].value)==3
    assert len(app.tabs[9].dataframe[0].value)==4
    assert len(app.tabs[10].dataframe[0].value)==4
    assert not app.text_input and not app.button
    assert not any('بازده' in column for frame in app.tabs[8].dataframe for column in frame.value.columns)
    app.checkbox(key='show_advanced').uncheck().run(timeout=30)
    assert not app.exception and len(app.tabs)==3
