import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import subprocess

from filelock import FileLock
import pytest
from streamlit.testing.v1 import AppTest

from app import run_engine,write_status
from cloud_runtime import CloudOptions,CloudEngine,cloud_options,cloud_settings,child_environment
from opportunity_store import OpportunityStore,read_opportunities
from opportunities import assess_batch
from opportunity_helpers import AT,batch,metric,breakout


def test_cloud_profile_does_not_read_local_paths_tokens_or_rewrite_local_database(tmp_path,monkeypatch):
    local=tmp_path/'local.db';local.write_bytes(b'keep local history')
    monkeypatch.setenv('TSE_DATABASE_PATH',str(local))
    monkeypatch.setenv('TSE_TELEGRAM_TOKEN','private-token')
    monkeypatch.setenv('TSE_TELEGRAM_CHAT_ID','private-chat')
    monkeypatch.setenv('HTTPS_PROXY','http://proxy.invalid:8080')
    options=cloud_options({});settings=cloud_settings(options,tmp_path/'cloud')
    demo=cloud_settings(CloudOptions(demo=True),tmp_path/'cloud')
    assert settings.database_path!=local and settings.database_path!=demo.database_path
    assert settings.status_path!=demo.status_path and settings.clock_source=='provider'
    assert not settings.telegram_token and not settings.recording_enabled
    env=child_environment(options)
    assert not any(key in env for key in ('TSE_DATABASE_PATH','TSE_TELEGRAM_TOKEN','TSE_TELEGRAM_CHAT_ID'))
    assert env['HTTPS_PROXY']=='http://proxy.invalid:8080'
    assert local.read_bytes()==b'keep local history'


@pytest.mark.parametrize('env',[
    {'TSE_CLOUD_DEMO':'perhaps'}, {'TSE_CLOUD_POLL_SECONDS':'1'},
    {'TSE_CLOUD_POLL_SECONDS':'nan'}, {'TSE_CLOUD_ORDER_TOMANS':'inf'},
])
def test_cloud_settings_reject_unbounded_or_invalid_owner_configuration(env):
    with pytest.raises(ValueError):cloud_options(env)


class Child:
    pid=12345
    def __init__(self):self.code=None;self.terminated=False
    def poll(self):return self.code
    def terminate(self):self.terminated=True;self.code=0
    def wait(self,timeout=None):return self.code


def test_many_viewers_share_collector_and_death_has_restart_backoff(tmp_path):
    created=[];clock=[0.]
    def popen(*a,**kw):
        child=Child();created.append((child,a,kw));return child
    engine=CloudEngine(CloudOptions(),root=tmp_path,popen=popen,clock=lambda:clock[0])
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:list(pool.map(lambda _:engine.touch(),range(20)))
        assert len(created)==1
        assert engine.touch()=='starting'  # Old status cannot certify a new process.
        write_status(engine.settings.status_path,dict(engine_pid=12345,state='running'))
        assert engine.touch()=='active'
        created[0][0].code=2
        assert engine.touch()=='backoff' and len(created)==1
        clock[0]=299.;assert engine.touch()=='backoff'
        clock[0]=301.;assert engine.touch()=='starting' and len(created)==2
        assert 'cloud_worker.py' in created[0][1][0][1]
        assert '--ack-local' not in created[0][1][0]
    finally:engine.close()
    assert created[-1][0].terminated


def test_existing_engine_lock_and_disabled_mode_never_spawn_another_collector(tmp_path):
    def forbidden(*a,**kw):raise AssertionError('Unexpected process')
    engine=CloudEngine(CloudOptions(),root=tmp_path,popen=forbidden)
    engine.settings.database_path.parent.mkdir(parents=True)
    with FileLock(str(engine.settings.database_path)+'.engine.lock'):
        assert engine.touch()=='shared'
    assert CloudEngine(CloudOptions(enabled=False),root=tmp_path,popen=forbidden).touch()=='disabled'


def test_public_cloud_pipeline_keeps_opportunities_and_current_analysis_without_recordings(tmp_path,monkeypatch):
    import app
    class Analyzer:
        def __init__(self,settings):self.settings=settings
        def analyze(self,snapshot,**kwargs):
            at=kwargs['now'];return batch(at,metrics=[metric(at,settings=self.settings,pattern=breakout(at))])
    monkeypatch.setattr(app,'Analyzer',Analyzer)
    async def forbidden(*a,**kw):raise AssertionError('Demo attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    settings=cloud_settings(CloudOptions(demo=True),tmp_path)
    state=asyncio.run(run_engine(settings,demo=True,cycles=1,public_cloud=True))
    data=read_opportunities(settings.database_path,'demo')
    assert len(data['episodes'])==2 and state['opportunity_funnel']['flow.entry']==1
    assert all(event['alert_status']=='disabled' for event in data['events'])
    with sqlite3.connect(settings.database_path) as db:
        assert db.execute('SELECT COUNT(*) FROM stock_metric_logs').fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM buy_signals').fetchone()[0]==0
    assert not settings.recording_path.exists()


def test_public_app_has_no_local_admin_or_path_controls_and_does_not_follow_status_paths(tmp_path,monkeypatch):
    import cloud_runtime,opportunity_view
    settings=cloud_settings(CloudOptions(),tmp_path)
    store=OpportunityStore(settings)
    try:store.persist(assess_batch(batch(pattern=breakout()),settings,source='live',now=AT))
    finally:store.close()
    write_status(settings.status_path,dict(source='live',state='running',engine_pid=1,
        database_path=str(tmp_path/'wrong.db'),last_snapshot=AT.isoformat()))
    class Engine:
        def touch(self):return 'active'
    engine=Engine();engine.settings=settings
    monkeypatch.setattr(cloud_runtime,'shared_cloud_engine',lambda options:engine)
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return AT
    monkeypatch.setattr(opportunity_view,'datetime',Clock)
    async def forbidden(*a,**kw):raise AssertionError('UI attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'cloud_app.py')).run(timeout=20)
    assert not app.exception
    assert len(app.tabs)==3 and len(app.tabs[0].dataframe[0].value)==2
    assert not app.text_input and not app.button
    assert app.checkbox(key='show_advanced')
    app.checkbox(key='show_advanced').check().run(timeout=20)
    assert not app.exception and len(app.tabs)==11
    assert not app.text_input and not app.button
    app.checkbox(key='show_advanced').uncheck().run(timeout=20)
    assert not (tmp_path/'wrong.db').exists()
    app.run(timeout=20)
    assert not app.exception and len(read_opportunities(settings.database_path,'live')['events'])==2


def test_cloud_worker_is_an_explicit_separate_demo_process(tmp_path):
    import sys
    env=child_environment(CloudOptions(demo=True))
    outcome=subprocess.run([sys.executable,'cloud_worker.py','--root',str(tmp_path),'--cycles','1'],
        cwd=str(Path(__file__).resolve().parents[1]),env=env,capture_output=True,text=True,timeout=30)
    assert outcome.returncode==0,outcome.stderr
    settings=cloud_settings(CloudOptions(demo=True),tmp_path)
    status=json.loads(settings.status_path.read_text())
    assert status['source']=='demo' and status['state']=='stopped'
    assert read_opportunities(settings.database_path,'demo')['available']
    assert not settings.recording_path.exists()


def test_cloud_intraday_retention_is_bounded_while_local_default_is_preserved(tmp_path):
    from datetime import date,timedelta
    from intraday_volume import IntradayVolume
    day=date(2026,12,2);old=(day-timedelta(days=60)).isoformat()
    for name,retention,expected in [('cloud',45,0),('local',180,1)]:
        settings=cloud_settings(CloudOptions(),tmp_path/name)
        service=IntradayVolume(settings,retention_days=retention)
        try:
            service.connection.execute('INSERT INTO volume_samples(source,inscode,day,second,volume) VALUES(?,?,?,?,?)',('live','1',old,33000,100.))
            service.connection.commit();service._new_day(day)
            assert service.connection.execute('SELECT COUNT(*) FROM volume_samples').fetchone()[0]==expected
        finally:service.close()
