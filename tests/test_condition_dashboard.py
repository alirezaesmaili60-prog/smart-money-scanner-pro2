"""Additive overview filters must not change the original strict buy table."""
from dataclasses import replace
from datetime import datetime
import json
import os
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import insert
from streamlit.testing.v1 import AppTest

from app import write_status
from config import Settings
from condition_view import YES
from database import Database, StockMetricLog
from test_management_view import AT, seed, row, status
from ui_helpers import finish_history


def test_union_table_adds_entry_only_stock_and_keeps_old_list_and_filters(tmp_path,monkeypatch):
    import management_view,condition_view
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    s=replace(Settings(),database_path=tmp_path/'live.db',status_path=tmp_path/'status.json')
    seed(s)
    values=row('3',eligible=0,level_one_confirmation='not_confirmed',sector_name='بانک')
    values['entry_quality_json']=json.dumps({key[len('entry.'):]:value for key,value in values.items() if key.startswith('entry.')})
    db=Database(s)
    try:
        frozen=db.read_table('buy_signals')
        with db.engine.begin() as conn:
            conn.execute(insert(StockMetricLog),Database._values(SimpleNamespace(**values),StockMetricLog))
    finally:db.close()
    write_status(s.status_path,dict(status(),database_path=str(s.database_path)))
    monkeypatch.setenv('TSE_STATUS_PATH',str(s.status_path))
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return AT
    monkeypatch.setattr(management_view,'datetime',Clock)
    monkeypatch.setattr(condition_view,'datetime',Clock)
    async def forbidden(*a,**k):raise AssertionError('UI attempted HTTP')
    monkeypatch.setattr('httpx.AsyncClient.send',forbidden)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    try:
        assert not app.exception
        def strict_table():
            return [item.value for item in app.tabs[0].dataframe if 'خالص ورود حقیقی (تومان)' in item.value.columns][0]
        strict=strict_table()
        assert set(strict['نماد'])=={'نماد1','نماد2'}
        def matrix():
            return [item.value for item in app.tabs[0].dataframe if 'همه شروط خرید فعلی' in item.value.columns][0]
        table=matrix()
        assert set(table['نماد'])=={'نماد1','نماد2','نماد3'}
        third=table.loc[table['نماد']=='نماد3'].iloc[0]
        assert third['کیفیت ورود']==YES and third['همه شروط خرید فعلی']=='کامل نیست'
        assert third['تأیید سطح ۱']=='تأیید نشد' and third['سیگنال جاری']=='فاقد سیگنال جاری'
        assert any(item.proto.label=='دریافت همین فهرست CSV' for item in app.get('download_button'))
        assert any(item.proto.label=='دریافت جدول مقایسه شرایط CSV' for item in app.get('download_button'))
        app.selectbox(key='condition_filter').set_value('all').run(timeout=20)
        assert not app.exception and set(matrix()['نماد'])=={'نماد1','نماد2'}
        app.selectbox(key='condition_filter').set_value('entry').run(timeout=20)
        app.selectbox(key='condition_industry').set_value('بانک').run(timeout=20)
        assert not app.exception and list(matrix()['نماد'])==['نماد3']
        assert strict_table().equals(strict)  # independent controls
        app.selectbox(key='condition_filter').set_value('breakout').run(timeout=20)
        assert not app.exception
        assert not any('همه شروط خرید فعلی' in item.value.columns for item in app.tabs[0].dataframe)
        assert strict_table().equals(strict)
        db=Database(s)
        try:assert db.read_table('buy_signals')==frozen
        finally:db.close()
    finally:finish_history(app)
