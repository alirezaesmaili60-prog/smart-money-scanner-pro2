"""After-hours overview must display local rows, even with zero confirmations."""
from dataclasses import replace
from pathlib import Path
import os

from streamlit.testing.v1 import AppTest

from app import write_status
from config import Settings
from database import Database
from test_all_symbol_accumulation import seed_logs
from ui_helpers import finish_history


def test_after_hours_917_unconfirmed_rows_remain_visible_without_current_buys(tmp_path,monkeypatch):
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    s=replace(Settings(),database_path=tmp_path/'local.db',status_path=tmp_path/'status.json')
    seed_logs(s,count=917)
    write_status(s.status_path,dict(source='live',state='outside_hours',database_path=str(s.database_path),last_snapshot=None))
    monkeypatch.setenv('TSE_STATUS_PATH',str(s.status_path))
    async def forbidden(*a,**k):raise AssertionError('UI attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    try:
        assert not app.exception
        def matrix():
            return [frame.value for frame in app.tabs[0].dataframe if 'همه شروط خرید فعلی' in frame.value.columns][0]
        rows=matrix()
        assert len(rows)==917 and rows['نماد'].nunique()==917
        assert rows['همه شروط خرید فعلی'].eq('فقط در نمای زنده').all()
        assert not any(str(value).startswith('✓') for value in rows.to_numpy().flat)
        assert any('نمای ذخیره‌شده' in item.value for item in app.warning)
        assert app.selectbox(key='condition_mode').value=='auto'
        assert app.checkbox(key='condition_include_unmatched').value is True
        assert any(item.proto.label=='دریافت جدول مقایسه شرایط CSV' for item in app.get('download_button'))
        assert not any(item.proto.label=='دریافت همین فهرست CSV' for item in app.get('download_button'))
        # Explicit current-only mode still refuses stale/closed data.
        app.selectbox(key='condition_mode').set_value('current').run(timeout=20)
        assert not app.exception and len(app.tabs[0].dataframe)==0
        app.selectbox(key='condition_mode').set_value('stored').run(timeout=20)
        assert not app.exception and len(matrix())==917
        app.checkbox(key='condition_include_unmatched').uncheck().run(timeout=20)
        assert not app.exception and len(matrix())==917
        assert any('هیچ‌یک از تأییدها' in item.value for item in app.info)
        db=Database(s)
        try:assert db.read_table('buy_signals')==[]
        finally:db.close()
    finally:finish_history(app)
