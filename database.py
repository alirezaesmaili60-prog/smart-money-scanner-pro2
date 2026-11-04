"""Local SQLite persistence and restart-safe, per-trading-day signal gating."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from filelock import FileLock

from sqlalchemy import DateTime, Float, Integer, String, UniqueConstraint, create_engine, delete, event, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

UTC = timezone.utc
TEHRAN = ZoneInfo("Asia/Tehran")
RULES_VERSION = "1.0"


def utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamps must include a timezone")
    return value.astimezone(UTC)


class UTCDateTime(TypeDecorator):
    """SQLite stores UTC naively; callers always receive an aware UTC datetime."""
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else utc(value).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    pass


class SectorSnapshot(Base):
    __tablename__ = "sector_snapshots"
    __table_args__ = (UniqueConstraint("timestamp", "sector_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    trading_day: Mapped[str] = mapped_column(String(10), index=True)
    sector_code: Mapped[str] = mapped_column(String(30), index=True)
    sector_name: Mapped[str] = mapped_column(String(200))
    total_turnover: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_real_inflow: Mapped[float | None] = mapped_column(Float, nullable=True)
    momentum_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    inflow_5m: Mapped[float | None] = mapped_column(Float, nullable=True)
    inflow_10m: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality: Mapped[str] = mapped_column(String(200), default="ok")


class StockMetricLog(Base):
    __tablename__ = "stock_metric_logs"
    __table_args__ = (UniqueConstraint("timestamp", "inscode"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    trading_day: Mapped[str] = mapped_column(String(10), index=True)
    inscode: Mapped[str] = mapped_column(String(40), index=True)
    symbol: Mapped[str] = mapped_column(String(100))
    sector_code: Mapped[str] = mapped_column(String(30), index=True)
    sector_name: Mapped[str] = mapped_column(String(200))
    last_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    buyer_power: Mapped[float | None] = mapped_column(Float, nullable=True)
    per_capita_buy: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_real_inflow: Mapped[float | None] = mapped_column(Float, nullable=True)
    smart_score: Mapped[float] = mapped_column(Float)
    net_real_volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    inflow_5m: Mapped[float | None] = mapped_column(Float, nullable=True)
    inflow_10m: Mapped[float | None] = mapped_column(Float, nullable=True)
    change_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    queue_status: Mapped[str] = mapped_column(String(40))
    quality: Mapped[str] = mapped_column(String(200))
    eligible: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(2000))
    volume_basis: Mapped[str] = mapped_column(String(40), default="base_volume")
    scoring_version: Mapped[str] = mapped_column(String(100), default="heuristic-v1")
    score_weights: Mapped[str] = mapped_column(String(300), default="[25,25,20,20,10]")


    average_volume_30d: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_ratio_30d: Mapped[float | None] = mapped_column(Float, nullable=True)
    history_sessions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    history_last_session: Mapped[str | None] = mapped_column(String(10), nullable=True)
    history_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    transfer_risk: Mapped[str | None] = mapped_column(String(30), nullable=True)
    transfer_reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    signal_confirmation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    assessment_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    essential_json: Mapped[str | None] = mapped_column(String, nullable=True)
    daily_context_json: Mapped[str | None] = mapped_column(String, nullable=True)
    same_time_json: Mapped[str | None] = mapped_column(String, nullable=True)
    level_one_confirmation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    level_one_reasons: Mapped[str | None] = mapped_column(String(2000), nullable=True)


class BuySignal(Base):
    __tablename__ = "buy_signals"
    __table_args__ = (UniqueConstraint("trading_day", "inscode", "wave"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    trading_day: Mapped[str] = mapped_column(String(10), index=True)
    inscode: Mapped[str] = mapped_column(String(40), index=True)
    symbol: Mapped[str] = mapped_column(String(100))
    sector_code: Mapped[str] = mapped_column(String(30), index=True)
    trigger_price: Mapped[float] = mapped_column(Float)
    smart_score: Mapped[float] = mapped_column(Float)
    buyer_power: Mapped[float | None] = mapped_column(Float, nullable=True)
    per_capita_buy: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    net_real_inflow: Mapped[float] = mapped_column(Float)
    net_real_volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    inflow_5m: Mapped[float | None] = mapped_column(Float, nullable=True)
    inflow_10m: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(String(2000))
    rules_version: Mapped[str] = mapped_column(String(30))
    wave: Mapped[int] = mapped_column(Integer)
    entry_status: Mapped[str] = mapped_column(String(40))
    alert_status: Mapped[str] = mapped_column(String(30), index=True)
    volume_basis: Mapped[str] = mapped_column(String(40), default="base_volume")
    scoring_version: Mapped[str] = mapped_column(String(100), default="heuristic-v1")
    score_weights: Mapped[str] = mapped_column(String(300), default="[25,25,20,20,10]")

    average_volume_30d: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_ratio_30d: Mapped[float | None] = mapped_column(Float, nullable=True)
    history_sessions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    history_last_session: Mapped[str | None] = mapped_column(String(10), nullable=True)
    history_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    transfer_risk: Mapped[str | None] = mapped_column(String(30), nullable=True)
    transfer_reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    signal_confirmation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    assessment_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    essential_json: Mapped[str | None] = mapped_column(String, nullable=True)
    daily_context_json: Mapped[str | None] = mapped_column(String, nullable=True)
    same_time_json: Mapped[str | None] = mapped_column(String, nullable=True)
    level_one_confirmation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    level_one_reasons: Mapped[str | None] = mapped_column(String(2000), nullable=True)


class Database:
    def __init__(self, settings):
        self.settings = settings
        weights = getattr(settings, "score_weights", (25, 25, 20, 20, 10))
        self._score_weights = json.dumps(weights, separators=(",", ":"), sort_keys=True)
        rule_names = ("buyer_power_min", "per_capita_min", "volume_ratio_min",
                      "price_change_min", "price_change_max", "exceptional_inflow_min",
                      "exceptional_percentile", "strict_queue", "universe_strict",
                      "second_wave_minutes", "second_wave_growth", "second_wave_min_increment",
                      "max_data_age_seconds", "max_source_skew_seconds", "window_tolerance_seconds")
        rule_config = {key: getattr(settings, key, None) for key in rule_names}
        rule_config["score_weights"] = weights
        fingerprint = hashlib.sha256(json.dumps(rule_config, sort_keys=True).encode()).hexdigest()[:12]
        self._rules_version = f"{RULES_VERSION}:{fingerprint}"
        path = Path(settings.database_path).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            "sqlite:///" + path.as_posix(),
            connect_args={"timeout": 30, "check_same_thread": False},
        )

        @event.listens_for(self.engine, "connect")
        def configure_sqlite(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        with FileLock(str(path)+".schema.lock",timeout=30):
            Base.metadata.create_all(self.engine)
            # Additive SQLite migration: preserve existing rows; historical checks stay NULL.
            with self.engine.begin() as connection:
                for table in (StockMetricLog.__table__, BuySignal.__table__):
                    existing={row[1] for row in connection.exec_driver_sql(f'PRAGMA table_info("{table.name}")')}
                    for name in ("average_volume_30d","volume_ratio_30d","history_sessions",
                                 "history_last_session","history_status","transfer_risk","transfer_reason",
                                 "signal_confirmation","assessment_version", "essential_json", "daily_context_json",
                                 "same_time_json", "level_one_confirmation", "level_one_reasons"):
                        if name not in existing:
                            datatype=table.c[name].type.compile(dialect=self.engine.dialect)
                            connection.exec_driver_sql(f'ALTER TABLE "{table.name}" ADD COLUMN "{name}" {datatype}')

    @staticmethod
    def _values(metric, model):
        values = {column.name: getattr(metric, column.name)
                  for column in model.__table__.columns
                  if hasattr(metric, column.name) and column.name != "id"}
        values["timestamp"] = utc(metric.timestamp)
        values["trading_day"] = values["timestamp"].astimezone(TEHRAN).date().isoformat()
        # SQLite cannot represent NaN reliably. Preserve an explicit missing metric.
        for key, value in values.items():
            if isinstance(value, float) and not math.isfinite(value):
                values[key] = None
        return values

    def persist(self, result) -> list[dict[str, Any]]:
        """Atomically save a polling batch and gate initial/second-wave signals."""
        created: list[dict[str, Any]] = []
        with self.engine.begin() as connection:
            # Serializes the read/check/insert sequence across processes too.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            for metric in result.sectors:
                values = self._values(metric, SectorSnapshot)
                connection.execute(insert(SectorSnapshot).values(**values).on_conflict_do_nothing())
            for metric in result.stocks:
                values = self._values(metric, StockMetricLog)
                values["eligible"] = int(metric.eligible)
                values["score_weights"] = self._score_weights
                connection.execute(insert(StockMetricLog).values(**values).on_conflict_do_nothing())
                if not metric.eligible:
                    continue
                previous = connection.execute(
                    select(BuySignal.__table__).where(
                        BuySignal.inscode == metric.inscode,
                        BuySignal.trading_day == values["trading_day"],
                    ).order_by(BuySignal.wave.desc()).limit(1)
                ).mappings().first()
                wave = 1
                if previous:
                    elapsed = values["timestamp"] - previous["timestamp"]
                    required = max(previous["net_real_inflow"] * self.settings.second_wave_growth,
                                   self.settings.second_wave_min_increment)
                    raw_now = values.get("net_real_volume")
                    raw_before = previous["net_real_volume"]
                    # Revaluing yesterday's cumulative volume at a higher last price
                    # is not a new cash wave. Require a confirmed volume increment too.
                    volume_increment_value = (
                        (raw_now - raw_before) * metric.last_price / 10
                        if raw_now is not None and raw_before is not None else None
                    )
                    if (previous["wave"] >= 2
                            or elapsed < timedelta(minutes=self.settings.second_wave_minutes)
                            or metric.net_real_inflow - previous["net_real_inflow"] < required
                            or volume_increment_value is None or volume_increment_value < required):
                        continue
                    wave = 2
                signal = self._values(metric, BuySignal)
                signal.update(trigger_price=metric.last_price, wave=wave,
                              rules_version=self._rules_version, entry_status="candidate",
                              alert_status="pending", score_weights=self._score_weights)
                insertion = connection.execute(insert(BuySignal).values(**signal).on_conflict_do_nothing())
                if insertion.rowcount:
                    signal["id"] = insertion.inserted_primary_key[0]
                    created.append(signal)
        return created

    def pending_alerts(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            rows = connection.execute(select(BuySignal.__table__).where(
                BuySignal.alert_status == "pending").order_by(BuySignal.id).limit(limit))
            return [dict(row) for row in rows.mappings()]

    def set_alert_status(self, signal_id: int, status: str) -> None:
        if status not in {"pending", "sent", "failed", "disabled"}:
            raise ValueError("Unsupported alert status")
        with self.engine.begin() as connection:
            connection.execute(update(BuySignal).where(BuySignal.id == signal_id).values(alert_status=status))

    def read_table(self, name: str, limit: int = 500) -> list[dict[str, Any]]:
        tables = {model.__tablename__: model.__table__
                  for model in (SectorSnapshot, StockMetricLog, BuySignal)}
        if name not in tables:
            raise ValueError("Unsupported table")
        if not 1 <= limit <= 100_000:
            raise ValueError("Limit must be between 1 and 100000")
        table = tables[name]
        with self.engine.connect() as connection:
            rows = connection.execute(select(table).order_by(table.c.timestamp.desc(), table.c.id.desc()).limit(limit))
            return [dict(row) for row in rows.mappings()]

    def cleanup(self, now: datetime) -> None:
        cutoff = utc(now) - timedelta(days=self.settings.retention_days)
        with self.engine.begin() as connection:
            for model in (SectorSnapshot, StockMetricLog, BuySignal):
                # Retain undelivered alerts for explicit inspection/recovery.
                condition = model.timestamp < cutoff
                if model is BuySignal:
                    condition &= BuySignal.alert_status != "pending"
                connection.execute(delete(model).where(condition))

    def close(self) -> None:
        self.engine.dispose()
