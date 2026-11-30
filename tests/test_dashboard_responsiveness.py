"""Local regression: a deliberately blocked history study cannot block live UI."""
from concurrent.futures import CancelledError
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import os

import pytest
from streamlit.testing.v1 import AppTest

from accumulation_history import historical_report
from app import write_status
from config import Settings
from database import Database
from test_management_view import seed,row,AT
from ui_helpers import finish_history


def test_live_refresh_and_signal_history_continue_while_history_is_busy(tmp_path,monkeypatch):
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    s=replace(Settings(),database_path=tmp_path/'live.db',status_path=tmp_path/'status.json')
    seed(s)
    write_status(s.status_path,dict(source='live',state='running',database_path=str(s.database_path),
                                   last_snapshot=AT.isoformat()))
    monkeypatch.setenv('TSE_STATUS_PATH',str(s.status_path))
    started=Event();release=Event();calls=[]
    import accumulation_history
    original=accumulation_history.historical_report
    def slow(*args,**kwargs):
        calls.append(1);started.set()
        assert release.wait(timeout=15),'Test did not release study'
        return original(*args,**kwargs)
    monkeypatch.setattr(accumulation_history,'historical_report',slow)
    real_init=Database.__init__;initialized=[]
    def count_init(self,*args,**kwargs):
        initialized.append(1);real_init(self,*args,**kwargs)
    monkeypatch.setattr(Database,'__init__',count_init)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py'))
    app.session_state['show_advanced']=True
    try:
        app.run(timeout=4)
        assert not app.exception and started.wait(timeout=1)
        assert not app.session_state['accumulation_history_task']['future'].done()
        assert len(initialized)==1  # Catalog and snapshots share one initialized reader.
        assert len(app.tabs[3].dataframe[0].value)==2
        app.run(timeout=4)
        assert not app.exception and len(calls)==1 and len(initialized)==1
        assert any('پس‌زمینه' in item.value for item in app.info)
        # A genuinely new issued signal must appear while the unrelated study is blocked.
        db=Database(s)
        try:
            frozen=db.read_table('buy_signals')
            metric=SimpleNamespace(**row('3',timestamp=AT+timedelta(seconds=30)))
            db.persist(SimpleNamespace(stocks=[metric],sectors=[]),source='live')
            saved=db.read_table('buy_signals')
            assert all(old in saved for old in frozen)
        finally:db.close()
        app.run(timeout=4)
        assert not app.exception and len(app.tabs[3].dataframe[0].value)==3
        assert not app.session_state['accumulation_history_task']['future'].done()
    finally:
        release.set()
        finish_history(app)


def test_historical_report_cooperatively_cancels_without_rewriting_data(tmp_path):
    s=Settings(database_path=tmp_path/'not-created.db')
    with pytest.raises(CancelledError):
        historical_report(s,[dict(inscode='1')],cancelled=lambda:True)
    assert not s.database_path.exists()
