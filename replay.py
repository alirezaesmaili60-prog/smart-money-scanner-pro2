"""Re-run the intraday rules against locally recorded raw input snapshots."""
import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path

from analyzer import Analyzer
from config import Settings
from database import Database
from recording import read_snapshots
from source_clock import snapshot_business_time


def replay(path: Path, output_database: Path, settings: Settings | None = None):
    path, output_database = Path(path), Path(output_database)
    if not path.is_file():
        raise ValueError("Recording does not exist")
    if output_database.exists():
        raise ValueError("Replay output already exists; use a new output database")
    if Path(path).resolve() == output_database.resolve():
        raise ValueError("Input and output must differ")
    settings = replace(settings or Settings(), database_path=output_database, recording_enabled=False)
    output_database.parent.mkdir(parents=True, exist_ok=True)
    manifest_path = output_database.with_suffix(".manifest.json")
    if manifest_path.exists():
        raise ValueError("Replay manifest already exists; select a fresh output name")
    manifest_path.write_text(json.dumps({"status": "incomplete", "input": str(path.resolve())}), encoding="utf-8")
    def file_hash():
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    before_hash = file_hash()
    analyzer = Analyzer(settings)
    database = Database(settings)
    count = signals = 0
    source = None
    try:
        for at, snapshot in read_snapshots(path):
            if source is not None and source != snapshot.source:
                raise ValueError("Cannot mix live and synthetic recordings")
            source = snapshot.source
            result = analyzer.analyze(snapshot, now=at)
            if source == "live" and (not settings.in_trading_session(at)
                                     or not settings.in_trading_session(snapshot_business_time(snapshot,at))):
                for metric in result.stocks:
                    metric.eligible = False
                    metric.reason += ";outside_trading_session"
            signals += len(database.persist(result))
            count += 1
        if not count:
            raise ValueError("Recording is empty")
    finally:
        database.close()
    # Only publish a success manifest after the complete input is validated.
    after_hash = file_hash()
    if after_hash != before_hash:
        raise ValueError("Input changed during replay: copy/stop the recording before replaying")
    result = {"source": source, "snapshots": count, "signals": signals,
              "input_sha256": after_hash, "output_database": str(output_database.resolve()),
              "status": "complete", "rules_settings": {key: getattr(settings, key) for key in (
                  "buyer_power_min", "per_capita_min", "volume_ratio_min", "price_change_min",
                  "price_change_max", "strict_queue", "universe_strict", "score_weights",
                  "exceptional_inflow_min", "exceptional_percentile", "max_data_age_seconds",
                  "max_source_skew_seconds", "window_tolerance_seconds", "second_wave_minutes",
                  "second_wave_growth", "second_wave_min_increment", "market_open", "market_close", "trading_weekdays")}}
    manifest_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output-database", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(replay(args.input, args.output_database, Settings.from_env()), indent=2))
    except Exception as exc:
        parser.exit(2, f"Replay failed ({type(exc).__name__}): {exc}. Any partial output must not be used.\n")


if __name__ == "__main__":
    main()
