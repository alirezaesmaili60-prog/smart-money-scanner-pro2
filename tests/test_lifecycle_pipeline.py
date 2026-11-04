"""Synthetic local pipeline: immutable initial alerts, upgrade outbox, history export."""
import asyncio
from dataclasses import replace
from datetime import date,datetime,timedelta,timezone
import json

from analyzer import Analyzer
from app import run_engine
from config import Settings
from database import Database
from demo import demo_snapshot
from history import HistoryStore
from volume_history import VolumeHistory

AT=datetime(2026,11,4,7,tzinfo=timezone.utc)


def test_engine_upgrade_preserves_original_signals_and_disables_demo_event_alerts(tmp_path,monkeypatch):
    import app
    class ConfirmLater(Analyzer):
        def __init__(self,settings):super().__init__(settings);self.seen=0
        def analyze(self,snapshot,**kwargs):
            self.seen+=1
            result=super().analyze(snapshot,**kwargs)
            for stock in result.stocks:
                stock.level_one_confirmation='confirmed' if self.seen>=23 else 'insufficient_data'
                stock.level_one_reasons='synthetic_confirmation_fixture'
            return result
    monkeypatch.setattr(app,'Analyzer',ConfirmLater)
    async def no_http(*args,**kwargs):raise AssertionError('Demo attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',no_http)
    settings=replace(Settings(),database_path=tmp_path/'demo.db',status_path=tmp_path/'status.json',
                     recording_path=tmp_path/'snapshots',poll_interval_seconds=.001)
    state=asyncio.run(run_engine(settings,demo=True,cycles=2))
    assert state['signals']==3
    db=Database(settings)
    try:
        assert all(s['level_one_confirmation']=='insufficient_data' for s in db.read_table('buy_signals'))
        states=db.latest_signal_states()
        assert len(states)==3 and all(s['state']=='confirmed' for s in states)
        events=db.signal_events()
        upgrades=[e for e in events if e.get('previous_state') is not None and e['state']=='confirmed']
        assert len(upgrades)==3
        assert all(e['alert_status']=='disabled' for e in upgrades)
        assert db.pending_signal_events()==[]
    finally:db.close()


def price_payload():
    rows=[]
    for i in range(32):
        day=AT.date()-timedelta(days=i)
        rows.append(dict(insCode='1',dEven=int(day.strftime('%Y%m%d')),priceFirst=100,
                         priceMax=110,priceMin=90,pClosing=100,pDrCotVal=100,priceYesterday=100,
                         qTotTran5J=100,qTotCap=10000,zTotTran=10))
    return {'closingPriceDaily':rows}


def test_cached_daily_inputs_are_exported_locally_without_http_or_today(tmp_path):
    class Client:
        async def get(self,route):raise AssertionError('Cache export attempted HTTP')
        async def close(self):pass
    settings=replace(Settings(),database_path=tmp_path/'live.db')
    service=VolumeHistory(settings,client=Client())
    key=('1',AT.date())
    path=service._path(*key);path.parent.mkdir(parents=True)
    path.write_text(json.dumps(dict(inscode='1',asof=AT.date().isoformat(),payload=price_payload())),encoding='utf-8')
    sample=replace(demo_snapshot(AT,21),stocks=[replace(demo_snapshot(AT,21).stocks[0],inscode='1')])
    try:
        service.apply(sample)  # queues clients, but no background worker is started.
        store=HistoryStore(tmp_path/'data'/'history.sqlite3')
        try:
            prices,clients,sources=store.load('1')
            assert len(prices)==31
            assert all(date.fromisoformat(p.trading_date)<AT.date() for p in prices)
            assert clients==[] and sources==['tsetmc_daily_api']
        finally:store.close()
    finally:asyncio.run(service.close())
