"""Functional Streamlit smoke test against a real offline engine/database batch."""
import asyncio
import os
from pathlib import Path

from streamlit.testing.v1 import AppTest

from app import run_engine
from config import Settings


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
    assert len(app.exception) == 0
    assert len(app.dataframe) >= 6
    assert [tab.label for tab in app.tabs][-2:]==['وضعیت جاری سیگنال‌ها','ارزیابی سیگنال‌ها']
    assert len(app.dataframe[0].value) == 4  # sector latest batch
    assert len(app.dataframe[1].value) == 4  # stock latest batch
    assert len(app.dataframe[2].value) == state["signals"]
    assert "نماد" in app.dataframe[1].value.columns
    assert "خالص حقوقی (تومان)" in app.dataframe[3].value.columns
    assert app.dataframe[3].value["خالص حقوقی (تومان)"].notna().any()
    assert "تأیید سطح ۱" in app.dataframe[2].value.columns
    assert "وضعیت حجم هم‌ساعت" in app.dataframe[5].value.columns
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
    assert not app.exception
    assert 'comparative_report' not in app.session_state
    app.button(key='build_comparative_report').click().run(timeout=20)
    assert not app.exception
    assert app.session_state['comparative_report']['report']['protocol']
    assert len(app.get('download_button'))==1
    assert any('هنوز نتیجه قابل ارزیابی نداریم' in item.value or 'هنوز رویداد کافی' in item.value for item in app.info)
    app.number_input(key='evaluation_buy_cost').set_value(41.0).run(timeout=20)
    assert not app.exception
    assert len(app.get('download_button'))==0
    assert any('هزینه‌های فعلی' in item.value for item in app.caption)


def test_empty_database_has_eight_tabs_and_reports_unknown_without_zero_success(tmp_path,monkeypatch):
    from database import Database
    from app import write_status
    for name in list(os.environ):
        if name.startswith('TSE_'):monkeypatch.delenv(name)
    settings=Settings(database_path=tmp_path/'empty.db',status_path=tmp_path/'status.json')
    database=Database(settings);database.close()
    write_status(settings.status_path,dict(state='outside_hours',source='live',database_path=str(settings.database_path)))
    monkeypatch.setenv('TSE_STATUS_PATH',str(settings.status_path))
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/'dashboard.py')).run(timeout=20)
    assert not app.exception
    assert len(app.tabs)==8
    assert any('این وضعیت‌ها آخرین بررسی ذخیره‌شده‌اند' in item.value for item in app.warning)
    app.button(key='build_comparative_report').click().run(timeout=20)
    assert not app.exception
    assert any('هنوز رویداد کافی' in item.value for item in app.info)
    assert len(app.get('download_button'))==1
