from datetime import datetime, timedelta, timezone
import sqlite3
import pytest
from backtest import evaluate, synthetic_database, from_database


def sample():
    at = datetime(2026, 11, 2, 6, tzinfo=timezone.utc)
    signals = [dict(id=1,inscode="1",timestamp=at.isoformat())]
    rows = [dict(inscode="1", timestamp=(at+timedelta(seconds=seconds)).isoformat(),
                 last_price=price,quality="ok",queue_status="clear")
            for seconds,price in [(0,1),(30,100),(630,110)]]
    return signals,rows


def test_entry_is_strictly_after_signal_not_signal_price():
    result=evaluate(*sample())
    assert result["evaluated"] == 1
    assert result["trades"][0]["entry_price_rials"] == 100
    assert result["mean_net_return_percent"] == pytest.approx(10)


def test_fees_and_slippage_reduce_return():
    report=evaluate(*sample(),buy_cost_bps=100,sell_cost_bps=100,slippage_bps=100)
    assert report["mean_net_return_percent"] < 10


def test_no_exit_and_no_entry_are_skipped_not_zero_returns():
    signals,rows=sample()
    report=evaluate(signals,rows[:2])
    assert report["evaluated"] == 0
    assert report["mean_net_return_percent"] is None
    assert report["skipped"][0]["reason"] == "no_exit_observation"
    assert evaluate(signals,rows[:1])["skipped_count"] == 1


def test_unverified_or_locked_observation_cannot_be_filled():
    signals, rows=sample()
    rows[1]["queue_status"]="locked"
    assert evaluate(signals,rows)["evaluated"] == 0


def test_full_synthetic_study_and_missing_db(tmp_path):
    path=tmp_path/'synthetic.db'
    synthetic_database(path)
    result=from_database(path)
    assert result["signals"] > 0 and result["evaluated"] > 0
    with pytest.raises(ValueError):
        from_database(tmp_path/'missing.db')


@pytest.mark.parametrize("broken_schema", [False, True])
def test_database_connection_closed_on_success_and_error(tmp_path, monkeypatch, broken_schema):
    path = tmp_path / "closing.db"
    if broken_schema:
        path.touch()
    else:
        synthetic_database(path)
    original_connect = sqlite3.connect
    connections = []

    def capture(*args, **kwargs):
        connection = original_connect(*args, **kwargs)
        connections.append(connection)
        return connection

    monkeypatch.setattr("backtest.sqlite3.connect", capture)
    if broken_schema:
        with pytest.raises(sqlite3.OperationalError):
            from_database(path)
    else:
        assert from_database(path)["evaluated"] > 0
    assert len(connections) == 1
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connections[0].execute("SELECT 1")
