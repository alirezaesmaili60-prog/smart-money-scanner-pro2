import asyncio
from dataclasses import replace
from datetime import datetime,timedelta
import json
import os
from pathlib import Path

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from alert import TelegramDispatcher,_message
from app import run_engine,write_status
from config import Settings
from opportunities import assess_batch
from opportunity_store import OpportunityStore,read_opportunities
from opportunity_view import event_current,rows_for_view
from opportunity_helpers import AT,batch,metric,breakout


@pytest.mark.parametrize('changes',[
    {'instrument_type':'other'}, {'source_timestamp':None},
])
def test_new_route_requires_identity_and_own_clock_even_when_legacy_quality_is_ok(tmp_path,changes):
    from analyzer import Analyzer
    from recording import read_snapshots
    from test_strategy_comparison import recording
    settings=replace(Settings(),universe_strict=False)
    analyzer=Analyzer(settings)
    for at,snapshot in read_snapshots(recording(tmp_path,ticks=32)):
        result=analyzer.analyze(replace(snapshot,stocks=[replace(stock,**changes) for stock in snapshot.stocks]),now=at)
    assert all(row.quality=='ok' for row in result.stocks)
    assessment=assess_batch(result,settings,source='live',now=at)
    assert all(row['stage']!='entry' and not row['detection_confirmed'] for row in assessment['rows'])


def test_engine_persists_new_routes_and_demo_never_sends_even_with_credentials(tmp_path,monkeypatch):
    import app
    class FixtureAnalyzer:
        def __init__(self,settings):self.settings=settings
        def analyze(self,snapshot,**kwargs):
            at=kwargs['now']
            return batch(at,metrics=[metric(at,settings=self.settings,pattern=breakout(at))])
    monkeypatch.setattr(app,'Analyzer',FixtureAnalyzer)
    async def forbidden(*a,**k):raise AssertionError('Demo attempted network')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    settings=replace(Settings(),database_path=tmp_path/'demo.db',status_path=tmp_path/'status.json',
        telegram_token='mock-only',telegram_chat_id='mock-only',recording_enabled=False)
    state=asyncio.run(run_engine(settings,demo=True,cycles=1))
    assert state['signals']==0  # Legacy eligibility deliberately false in fixture.
    assert state['opportunity_funnel']['flow.entry']==1 and state['opportunity_funnel']['breakout.entry']==1
    data=read_opportunities(settings.database_path,'demo')
    assert len(data['episodes'])==2 and all(e['stage']=='entry' for e in data['episodes'])
    assert all(event['alert_status']=='disabled' for event in data['events'])


def test_optional_telegram_delivery_uses_new_outbox_and_rechecks_state(tmp_path):
    settings=replace(Settings(),database_path=tmp_path/'live.db',telegram_token='mock-only',telegram_chat_id='mock-only')
    store=OpportunityStore(settings);sent=[]
    try:
        store.persist(assess_batch(batch(),settings,source='live',now=AT))
        item=store.pending_alerts()[0]
        original=store.alert_is_current
        store.alert_is_current=lambda identifier:original(identifier,now=AT)
        async def scenario():
            dispatcher=TelegramDispatcher(settings,store,transport=httpx.MockTransport(
                lambda request:(sent.append(json.loads(request.content)) or httpx.Response(200,json={'ok':True}))))
            try:
                assert await dispatcher.send_alert(item)
                later=AT+timedelta(seconds=30)
                store.persist(assess_batch(batch(later,queue_status='locked'),settings,source='live',now=later))
                assert not await dispatcher.send_alert(item)
            finally:await dispatcher.close()
        asyncio.run(scenario())
        assert len(sent)==1 and 'تریگر ورود قابل بررسی' in sent[0]['text']
        assert 'مبلغ مرجع بیش از ظرفیت' in sent[0]['text']
        assert item['payload_json'] not in sent[0]['text']
    finally:store.close()


def test_dashboard_simple_default_and_legacy_tools_remain_available(tmp_path,monkeypatch):
    import opportunity_view
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    settings=replace(Settings(),database_path=tmp_path/'live.db',status_path=tmp_path/'status.json')
    store=OpportunityStore(settings)
    try:store.persist(assess_batch(batch(pattern=breakout()),settings,source='live',now=AT))
    finally:store.close()
    write_status(settings.status_path,dict(source='live',state='running',database_path=str(settings.database_path),last_snapshot=AT.isoformat()))
    monkeypatch.setenv('TSE_STATUS_PATH',str(settings.status_path))
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return AT
    monkeypatch.setattr(opportunity_view,'datetime',Clock)
    async def forbidden(*a,**k):raise AssertionError('UI attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    assert not app.exception
    assert [tab.label for tab in app.tabs]==['فرصت‌های فعال','پایش انباشت','هشدارها و ارزیابی']
    assert len(app.tabs[0].dataframe[0].value)==2
    assert app.tabs[0].dataframe[0].value['وضعیت'].eq('ورود قابل بررسی').all()
    assert app.tabs[0].dataframe[0].value['وضعیت مبلغ مرجع'].eq('مبلغ مرجع بیش از ظرفیت').all()
    assert len(app.get('toast'))==2
    app.run(timeout=20)
    assert not app.exception and len(app.get('toast'))==0
    app.selectbox(key='opportunity_route').set_value('flow').run(timeout=20)
    assert not app.exception and len(app.tabs[0].dataframe[0].value)==1
    app.checkbox(key='show_advanced').check().run(timeout=20)
    assert not app.exception and len(app.tabs)==11
    app.checkbox(key='show_advanced').uncheck().run(timeout=20)
    assert not app.exception and len(app.tabs)==3
    # Closing the engine retains recorded evidence but never advertises live entry.
    write_status(settings.status_path,dict(source='live',state='outside_hours',database_path=str(settings.database_path),last_snapshot=AT.isoformat()))
    app.run(timeout=20)
    assert not app.exception
    assert app.tabs[0].dataframe[0].value['وضعیت'].str.contains('ثبت‌شده').all()


def test_current_presentation_and_alerts_cannot_promote_stale_or_other_source_records(tmp_path):
    settings=replace(Settings(),database_path=tmp_path/'live.db')
    store=OpportunityStore(settings)
    try:store.persist(assess_batch(batch(),settings,source='live',now=AT))
    finally:store.close()
    data=read_opportunities(settings.database_path,'live');episode=data['episodes'][0];event=data['events'][0]
    status=dict(source='live',state='running')
    assert rows_for_view(data['episodes'],status,settings,AT)[0]['current']
    assert not rows_for_view(data['episodes'],status,settings,AT+timedelta(seconds=91))[0]['current']
    assert not event_current(dict(event,source='demo'),episode,status,settings,AT)
    assert not event_current(event,episode,status,settings,AT+timedelta(seconds=91))
    assert 'ورود قابل بررسی' in _message(dict(event,_kind='opportunity_event'))


def test_comparison_can_run_from_simple_dashboard_and_is_invalidated_by_cost_changes(tmp_path,monkeypatch):
    from test_strategy_comparison import recording
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    settings=replace(Settings(),database_path=tmp_path/'live.db',status_path=tmp_path/'status.json')
    store=OpportunityStore(settings)
    try:store.persist(assess_batch(batch(),settings,source='live',now=AT))
    finally:store.close()
    path=recording(tmp_path/'snapshots',ticks=32)
    write_status(settings.status_path,dict(source='live',state='outside_hours',database_path=str(settings.database_path),recording_file=str(path)))
    monkeypatch.setenv('TSE_STATUS_PATH',str(settings.status_path))
    async def forbidden(*a,**k):raise AssertionError('Comparison UI attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    assert not app.exception
    app.button(key='opportunity_build_comparison').click().run(timeout=20)
    assert not app.exception
    task=app.session_state['opportunity_comparison_task']
    task['future'].result(timeout=30)
    app.run(timeout=20)
    assert not app.exception
    assert app.session_state['opportunity_comparison_result']['report']['cohort_counts']['new_flow']==4
    assert any(item.proto.label=='دریافت گزارش مقایسه JSON' for item in app.get('download_button'))
    app.number_input(key='opportunity_compare_buy').set_value(41.).run(timeout=20)
    assert not app.exception
    assert not any(item.proto.label=='دریافت گزارش مقایسه JSON' for item in app.get('download_button'))
    assert len(read_opportunities(settings.database_path,'live')['events'])==1
