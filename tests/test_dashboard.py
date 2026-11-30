"""Functional Streamlit smoke test against a real offline engine/database batch."""
import asyncio
import os
from pathlib import Path

from streamlit.testing.v1 import AppTest

from app import run_engine
from config import Settings


def tab_frame(app,label):
    return next(tab for tab in app.tabs if tab.label==label).dataframe[0].value


def test_dashboard_renders_actual_demo_batch(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith("TSE_"):
            monkeypatch.delenv(name)
    database_path = tmp_path / "demo.db"
    status_path = tmp_path / "status.json"
    settings = Settings(database_path=database_path, status_path=status_path, recording_path=tmp_path / "snapshots")
    state = asyncio.run(run_engine(settings, demo=True, cycles=1))
    assert state["signals"] > 0
    monkeypatch.setenv("TSE_STATUS_PATH", str(status_path))
    # The dashboard must follow the engine's actual database recorded in status.
    monkeypatch.setenv("TSE_DATABASE_PATH", str(tmp_path / "unused.db"))
    dashboard_path = Path(__file__).resolve().parents[1] / "dashboard.py"
    app = AppTest.from_file(str(dashboard_path)).run(timeout=20)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    assert len(app.exception) == 0
    assert len(app.dataframe) >= 6
    assert app.tabs[0].label=='داشبورد مدیریتی'
    assert [tab.label for tab in app.tabs][7:]==['وضعیت جاری سیگنال‌ها','ارزیابی سیگنال‌ها','کیفیت نقطه ورود','انباشت و شکست']
    assert len(tab_frame(app,'ورود پول صنایع')) == 4
    assert len(tab_frame(app,'رتبه‌بندی نمادها')) == 4
    assert len(tab_frame(app,'تاریخچه سیگنال‌ها')) == state["signals"]
    assert "نماد" in tab_frame(app,'رتبه‌بندی نمادها').columns
    assert "خالص حقوقی (تومان)" in tab_frame(app,'شاخص‌های ضروری').columns
    assert tab_frame(app,'شاخص‌های ضروری')["خالص حقوقی (تومان)"].notna().any()
    assert "تأیید سطح ۱" in tab_frame(app,'تاریخچه سیگنال‌ها').columns
    assert "وضعیت حجم هم‌ساعت" in tab_frame(app,'حجم هم‌ساعت').columns
    pattern=[frame.value for frame in app.dataframe if 'وضعیت انباشت و شکست' in frame.value.columns and 'خالص حقیقی تومان (۴۰ جلسه)' in frame.value.columns][0]
    assert pattern['کف محدوده (ریال)'].isna().all()
    assert pattern['وضعیت انباشت و شکست'].eq('داده ناکافی').all()
    assert "امتیاز کیفیت ورود (۰–۱۰۰)" in tab_frame(app,'رتبه‌بندی نمادها').columns
    assert "امتیاز کیفیت ورود (۰–۱۰۰)" in tab_frame(app,'تاریخچه سیگنال‌ها').columns
    entry_frames=[frame.value for frame in app.dataframe if "VWAP جلسه (ریال)" in frame.value.columns]
    assert len(entry_frames)==1
    entry=entry_frames[0]
    assert entry["VWAP جلسه (ریال)"].notna().all()
    assert entry["امتیاز کیفیت ورود (۰–۱۰۰)"].isna().all()  # Demo has no prior daily-turnover baseline.
    assert not entry["امتیاز اجزای موجود؛ غیرنهایی"].isna().all()
    assert any("مصنوعی" in warning.value for warning in app.warning)
    assert not (tmp_path / "unused.db").exists()


def test_dashboard_builds_report_on_demand_and_invalidates_changed_costs(tmp_path,monkeypatch):
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    settings=Settings(database_path=tmp_path/'demo.db',status_path=tmp_path/'status.json',
                      recording_path=tmp_path/'snapshots')
    asyncio.run(run_engine(settings,demo=True,cycles=1))
    monkeypatch.setenv('TSE_STATUS_PATH',str(settings.status_path))
    dashboard_path=Path(__file__).resolve().parents[1]/'dashboard.py'
    app=AppTest.from_file(str(dashboard_path)).run(timeout=20)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    assert not app.exception
    assert 'comparative_report' not in app.session_state
    app.button(key='build_comparative_report').click().run(timeout=20)
    assert not app.exception
    assert app.session_state['comparative_report']['report']['protocol']
    assert any(item.proto.label=='دریافت گزارش JSON' for item in app.get('download_button'))
    assert any('هنوز نتیجه قابل ارزیابی نداریم' in item.value or 'هنوز رویداد کافی' in item.value for item in app.info)
    app.number_input(key='evaluation_buy_cost').set_value(41.0).run(timeout=20)
    assert not app.exception
    assert not any(item.proto.label=='دریافت گزارش JSON' for item in app.get('download_button'))
    assert any('هزینه‌های فعلی' in item.value for item in app.caption)


def test_empty_database_has_eleven_tabs_and_reports_unknown_without_zero_success(tmp_path,monkeypatch):
    from database import Database
    from app import write_status
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    settings=Settings(database_path=tmp_path/'empty.db',status_path=tmp_path/'status.json')
    database=Database(settings);database.close()
    write_status(settings.status_path,dict(state='outside_hours',source='live',database_path=str(settings.database_path)))
    monkeypatch.setenv('TSE_STATUS_PATH',str(settings.status_path))
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    assert not app.exception
    assert len(app.tabs)==11
    assert any('این وضعیت‌ها آخرین بررسی ذخیره‌شده‌اند' in item.value for item in app.warning)
    app.button(key='build_comparative_report').click().run(timeout=20)
    assert not app.exception
    assert any('هنوز رویداد کافی' in item.value for item in app.info)
    assert len(app.get('download_button'))==1


def test_entry_view_keeps_legacy_unknown_and_flattens_partial_evidence():
    import json
    import pandas as pd
    from feature_view import expand_context
    frame=pd.DataFrame([dict(symbol='old',entry_quality_json=None),
                        dict(symbol='partial',entry_quality_json=json.dumps(dict(status='partial',
                             vwap_rials=100,entry_score=None,coverage_weight=60,available_points=40,
                             reasons=['history_unavailable'],components={'vwap':dict(weight=30,available=True,points=30)})))])
    view=expand_context(frame)
    assert view.iloc[0]['entry.status']=='not_assessed'
    assert pd.isna(view.iloc[0]['entry.entry_score'])
    assert 'entry.vwap_rials' in view and pd.isna(view.iloc[0]['entry.vwap_rials'])
    assert view.iloc[1]['entry.status']=='partial'
    assert pd.isna(view.iloc[1]['entry.entry_score'])
    assert view.iloc[1]['entry.available_points']==40
    assert view.iloc[1]['entry.component.vwap.points']==30
    assert view.iloc[1]['entry.reasons']=='history_unavailable'


def test_legacy_entry_evidence_stays_unknown_in_dashboard(tmp_path,monkeypatch):
    from database import Database
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    settings=Settings(database_path=tmp_path/'legacy.db',status_path=tmp_path/'status.json',recording_path=tmp_path/'snapshots')
    asyncio.run(run_engine(settings,demo=True,cycles=1))
    database=Database(settings)
    try:
        with database.engine.begin() as connection:
            connection.exec_driver_sql('UPDATE stock_metric_logs SET entry_quality_json=NULL')
            connection.exec_driver_sql('UPDATE buy_signals SET entry_quality_json=NULL')
    finally:database.close()
    monkeypatch.setenv('TSE_STATUS_PATH',str(settings.status_path))
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    app.checkbox(key='show_advanced').check().run(timeout=30)
    assert not app.exception
    entry=[frame.value for frame in app.dataframe if 'VWAP جلسه (ریال)' in frame.value.columns][0]
    assert entry['وضعیت بررسی ورود'].eq('بررسی نشده').all()
    assert entry['امتیاز کیفیت ورود (۰–۱۰۰)'].isna().all()
    assert entry['VWAP جلسه (ریال)'].isna().all()
    assert tab_frame(app,'تاریخچه سیگنال‌ها')['امتیاز کیفیت ورود (۰–۱۰۰)'].isna().all()
