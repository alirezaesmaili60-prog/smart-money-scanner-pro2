"""Lossless normalized input snapshots for later local replay; no network code."""
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path

from filelock import FileLock

from config import TEHRAN
from domain import MarketSnapshot, StockSnapshot


def aware_time(value: str) -> datetime:
    at = datetime.fromisoformat(value)
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("Snapshot timestamps must have a timezone")
    return at.astimezone(timezone.utc)


def append_snapshot(root: Path, snapshot: MarketSnapshot, *, recorded_at=None) -> Path:
    recorded_at = recorded_at or datetime.now(timezone.utc)
    aware_time(recorded_at.isoformat())
    if snapshot.source not in {"demo", "live"}:
        raise ValueError("Unsupported snapshot source")
    day = snapshot.timestamp.astimezone(TEHRAN).date().isoformat()
    destination = Path(root) / snapshot.source / f"{day}.jsonl"
    value = asdict(snapshot)
    for key in ("timestamp", "market_received_at", "clients_received_at"):
        aware_time(value[key].isoformat())
        value[key] = value[key].isoformat()
    document = {"schema_version": 1, "recorded_at": recorded_at.isoformat(), "snapshot": value}
    encoded = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(destination) + ".lock", timeout=10):
        with destination.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(encoded + "\n")
    return destination


def read_snapshots(path: Path):
    """Stream complete lines. Truncated final records are errors, never silently lost."""
    previous = None
    with Path(path).open(encoding="utf-8-sig") as handle:
        for number, line in enumerate(handle, 1):
            try:
                value = json.loads(line, parse_constant=lambda x: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))
                if value["schema_version"] != 1:
                    raise ValueError("Unsupported schema version")
                recorded_at = aware_time(value["recorded_at"])
                data = dict(value["snapshot"])
                for key in ("timestamp", "market_received_at", "clients_received_at"):
                    data[key] = aware_time(data[key])
                if data["source"] not in {"live", "demo"}:
                    raise ValueError("Unknown source")
                data["stocks"] = [StockSnapshot(**row) for row in data["stocks"]]
                snapshot = MarketSnapshot(**data)
                if previous is not None and recorded_at < previous:
                    raise ValueError("Recordings are out of chronological order")
                previous = recorded_at
            except (KeyError, ValueError, TypeError) as exc:
                raise ValueError(f"Invalid snapshot at line {number}: {exc}") from exc
            yield recorded_at, snapshot
