from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json

import pytest

from analyzer import Analyzer
from backtest import from_database
from config import Settings
from database import Database
from demo import demo_snapshot
from recording import append_snapshot, read_snapshots
from replay import replay

START=datetime(2026,11,2,6,tzinfo=timezone.utc)


def test_record_and_replay_preserves_inputs_and_signals(tmp_path,monkeypatch):
    async def forbidden(*a,**kw):
        pytest.fail("Offline replay attempted a network call")
    monkeypatch.setattr("httpx.AsyncClient.send",forbidden)
    settings=replace(Settings(),database_path=tmp_path/"original.db")
    database=Database(settings)
    analyzer=Analyzer(settings)
    count=0
    try:
        for tick in range(50):
            at=START+timedelta(seconds=tick*30)
            snapshot=demo_snapshot(at,tick)
            path=append_snapshot(tmp_path/"raw",snapshot,recorded_at=at)
            count+=len(database.persist(analyzer.analyze(snapshot,now=at)))
    finally:
        database.close()
    assert next(read_snapshots(path))[1] == demo_snapshot(START,0)
    output=tmp_path/"replayed.db"
    result=replay(path,output)
    assert result["signals"] == count and count>0
    assert result["snapshots"] == 50 and result["source"] == "demo"
    assert from_database(output)["evaluated"]>0
    with pytest.raises(ValueError,match="already exists"):
        replay(path,output)


def test_truncated_recording_marks_output_incomplete(tmp_path):
    path=append_snapshot(tmp_path,demo_snapshot(START,0),recorded_at=START)
    with path.open("a") as handle:
        handle.write('{"snapshot":')
    output=tmp_path/"bad.db"
    with pytest.raises(ValueError,match="line 2"):
        replay(path,output)
    assert json.loads(output.with_suffix(".manifest.json").read_text())["status"] == "incomplete"
    with pytest.raises(ValueError,match="incomplete"):
        from_database(output)


def test_live_and_demo_separated_and_mixed_replay_rejected(tmp_path):
    demo=demo_snapshot(START,0)
    live=replace(demo,source="live")
    first=append_snapshot(tmp_path,demo,recorded_at=START)
    second=append_snapshot(tmp_path,live,recorded_at=START+timedelta(seconds=1))
    assert first.parent.name=="demo" and second.parent.name=="live"
    mixed=tmp_path/"mixed.jsonl"
    mixed.write_text(first.read_text(encoding="utf-8")+second.read_text(encoding="utf-8"),encoding="utf-8")
    with pytest.raises(ValueError,match="mix"):
        replay(mixed,tmp_path/"mixed.db")


def test_naive_dates_or_nan_do_not_enter_archive(tmp_path):
    snapshot=demo_snapshot(START,0)
    with pytest.raises(ValueError,match="timezone"):
        append_snapshot(tmp_path,snapshot,recorded_at=START.replace(tzinfo=None))
    bad=replace(snapshot,stocks=[replace(snapshot.stocks[0],last_price=float("nan"))])
    with pytest.raises(ValueError):
        append_snapshot(tmp_path,bad,recorded_at=START)
