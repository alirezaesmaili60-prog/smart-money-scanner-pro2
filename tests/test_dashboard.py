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
    assert len(app.dataframe) == 6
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
