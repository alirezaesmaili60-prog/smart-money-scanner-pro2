import asyncio
from dataclasses import replace
from datetime import datetime, timezone
import json

from filelock import FileLock, Timeout
import pytest

from app import load_metadata, main, run_engine
from config import Settings
from database import Database


def local_settings(tmp_path):
    return replace(Settings(), database_path=tmp_path / "test.db",
                   status_path=tmp_path / "state.json", poll_interval_seconds=0.001,
                   recording_path=tmp_path / "snapshots")


def test_demo_end_to_end_persistence_restart_and_no_network(tmp_path, monkeypatch):
    settings = local_settings(tmp_path)
    settings = replace(settings, telegram_token="never-send", telegram_chat_id="never-send")

    async def forbidden(*args, **kwargs):
        pytest.fail("Demo attempted an HTTP request")

    monkeypatch.setattr("httpx.AsyncClient.send", forbidden)
    result = asyncio.run(run_engine(settings, demo=True, cycles=3))
    assert result["signals"] == 3
    assert result["state"] == "stopped"
    assert result["warming_up"] is False
    db = Database(settings)
    try:
        assert len(db.read_table("stock_metric_logs")) == 12
        assert len(db.read_table("sector_snapshots")) == 12
        signals = db.read_table("buy_signals")
        assert len(signals) == 3
        assert all(s["alert_status"] == "disabled" for s in signals)
        assert all(s["inflow_5m"] > 0 for s in signals)
        assert all(s["per_capita_buy"] >= 50_000_000 for s in signals)
    finally:
        db.close()
    again = asyncio.run(run_engine(settings, demo=True, cycles=1))
    assert again["signals"] == 0
    assert json.loads(settings.status_path.read_text())["source"] == "demo"
    files = list(settings.recording_path.glob("demo/*.jsonl"))
    assert len(files) == 1
    assert len(files[0].read_text(encoding="utf-8").splitlines()) == 4


def test_outside_session_does_not_fetch_or_signal(tmp_path, monkeypatch):
    settings = local_settings(tmp_path)
    monkeypatch.setattr(Settings, "in_trading_session", lambda *a: False)

    async def forbidden(*args):
        pytest.fail("Fetched outside trading session")

    monkeypatch.setattr("app.TSEFetcher.fetch", forbidden)
    result = asyncio.run(run_engine(settings, demo=False, cycles=1))
    assert result["signals"] == 0
    assert result["last_success"] is None


def test_single_engine_lock(tmp_path):
    settings = local_settings(tmp_path)
    with FileLock(str(settings.database_path) + ".engine.lock"):
        with pytest.raises(Timeout):
            asyncio.run(run_engine(settings, demo=True, cycles=1))


def test_live_requires_local_ack():
    with pytest.raises(SystemExit) as exc:
        main(["--live", "--cycles", "1"])
    assert exc.value.code == 2


def test_static_metadata_cannot_fake_live_trading_status(tmp_path):
    path = tmp_path / "metadata.json"
    path.write_text('{"1":{"trading_status":"active"}}')
    with pytest.raises(ValueError):
        load_metadata(path)
    path.write_text('{"1":{"instrument_type":"equity","sector_name":"test"}}')
    assert load_metadata(path)["1"]["instrument_type"] == "equity"
