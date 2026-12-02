"""Local SQLite persistence and restart-safe, per-trading-day signal gating."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from filelock import FileLock

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, UniqueConstraint, create_engine, delete, event, select, update, func
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from lifecycle import TERMINAL, decide_state, evidence, event_type, finite, initial_state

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
    entry_quality_json: Mapped[str | None] = mapped_column(String, nullable=True)
    accumulation_json: Mapped[str | None] = mapped_column(String, nullable=True)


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
    entry_quality_json: Mapped[str | None] = mapped_column(String, nullable=True)
    accumulation_json: Mapped[str | None] = mapped_column(String, nullable=True)


class SignalState(Base):
    __tablename__ = "signal_states"
    id: Mapped[int] = mapped_column(primary_key=True)
    signal_id: Mapped[int] = mapped_column(ForeignKey("buy_signals.id", ondelete="CASCADE"), unique=True, index=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    state_timestamp: Mapped[datetime] = mapped_column(UTCDateTime())
    last_observed_at: Mapped[datetime] = mapped_column(UTCDateTime())
    trading_day: Mapped[str] = mapped_column(String(10), index=True)
    source: Mapped[str] = mapped_column(String(30))
    symbol: Mapped[str] = mapped_column(String(100))
    inscode: Mapped[str] = mapped_column(String(40), index=True)
    sector_code: Mapped[str] = mapped_column(String(30))
    state: Mapped[str] = mapped_column(String(30), index=True)
    reason: Mapped[str] = mapped_column(String(2000))
    trigger_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    level_one_confirmation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    evidence_json: Mapped[str] = mapped_column(String)


class SignalEvent(Base):
    __tablename__ = "signal_events"
    __table_args__ = (UniqueConstraint("signal_id", "timestamp", "state", "event_type"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    signal_id: Mapped[int] = mapped_column(ForeignKey("buy_signals.id", ondelete="CASCADE"), index=True)
    timestamp: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    trading_day: Mapped[str] = mapped_column(String(10), index=True)
    source: Mapped[str] = mapped_column(String(30))
    symbol: Mapped[str] = mapped_column(String(100))
    inscode: Mapped[str] = mapped_column(String(40), index=True)
    sector_code: Mapped[str] = mapped_column(String(30))
    previous_state: Mapped[str | None] = mapped_column(String(30), nullable=True)
    state: Mapped[str] = mapped_column(String(30))
    event_type: Mapped[str] = mapped_column(String(30), index=True)
    reason: Mapped[str] = mapped_column(String(2000))
    trigger_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    level_one_confirmation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    evidence_json: Mapped[str] = mapped_column(String)
    alert_status: Mapped[str] = mapped_column(String(30), index=True)


class Database:
    def __init__(self, settings):
        self.settings = settings
        weights = getattr(settings, "score_weights", (25, 25, 20, 20, 10))
        self._score_weights = json.dumps(weights, separators=(",", ":"), sort_keys=True)
        rule_names = ("buyer_power_min", "per_capita_min", "volume_ratio_min",
                      "price_change_min", "price_change_max", "exceptional_inflow_min",
                      "exceptional_percentile", "strict_queue", "universe_strict",
                      "second_wave_minutes", "second_wave_growth", "second_wave_min_increment",
                      "max_data_age_seconds", "max_source_skew_seconds", "window_tolerance_seconds",
                      "confirmation_cycles", "continuity_max_gap_seconds", "same_time_min_sessions",
                      "same_time_lookback_sessions", "same_time_tolerance_seconds")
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
                                 "same_time_json", "level_one_confirmation", "level_one_reasons", "entry_quality_json", "accumulation_json"):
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

    def persist(self, result, *, source="unknown", assessment_at=None, latest_only=False) -> list[dict[str, Any]]:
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
            self._observe_lifecycle(connection, result.stocks, {item["id"] for item in created}, source,
                                    assessment_at=utc(assessment_at) if assessment_at is not None else None)
            if latest_only:
                # Public cloud retains full current tables and issued signals,
                # without accumulating every raw polling batch. This is in the
                # same transaction: readers never observe a half-pruned batch.
                newest=select(func.max(StockMetricLog.timestamp)).scalar_subquery()
                connection.execute(delete(StockMetricLog).where(StockMetricLog.timestamp<newest))
                connection.execute(delete(SectorSnapshot).where(SectorSnapshot.timestamp!=newest))
        return created

    @staticmethod
    def _event(connection, row, *, previous_state, kind):
        names=("signal_id","timestamp","trading_day","source","symbol","inscode","sector_code",
               "state","reason","trigger_price","level_one_confirmation","evidence_json")
        values={name:row[name] for name in names}
        values.update(previous_state=previous_state,event_type=kind,
                      alert_status="pending" if kind=="upgrade" else "disabled")
        connection.execute(insert(SignalEvent).values(**values).on_conflict_do_nothing())

    def _change(self, connection, row, *, state, reason, at, observed_at=None,
                metric=None, source=None, kind=None):
        if metric is not None:
            if observed_at is None or observed_at<=row["last_observed_at"]:return
            at=max(at,row["timestamp"])
        elif at<=row["timestamp"]:
            return
        values={key:row[key] for key in ("signal_id","trading_day","source","symbol","inscode",
                                        "sector_code","trigger_price","level_one_confirmation","evidence_json")}
        values.update(timestamp=at,state=state,reason=reason[:2000],
                      state_timestamp=at if state!=row["state"] else row["state_timestamp"],
                      last_observed_at=observed_at or row["last_observed_at"])
        if source is not None:values["source"]=source
        if metric is not None:
            price=getattr(metric,"last_price",None)
            values.update(trigger_price=price if finite(price) else None,
                          level_one_confirmation=getattr(metric,"level_one_confirmation",None),
                          evidence_json=evidence(metric,source=values["source"],rules_version=self._rules_version))
        else:
            values["level_one_confirmation"]="unavailable"
            values["evidence_json"]=json.dumps({"rules_version":self._rules_version,"reason":reason,"last_observed_at":row["last_observed_at"].isoformat(),
                                                  "last_observed_level_one_confirmation":row["level_one_confirmation"],
                                                  "no_new_market_observation":True},ensure_ascii=False)
        connection.execute(update(SignalState).where(SignalState.id==row["id"]).values(**values))
        if state!=row["state"]:
            self._event(connection,values,previous_state=row["state"],kind=kind or event_type(row["state"],state))

    def _observe_lifecycle(self, connection, metrics, created_ids, source, *, assessment_at=None):
        if not metrics:return
        observed_batch=max(utc(metric.timestamp) for metric in metrics)
        at=max(observed_batch,assessment_at) if assessment_at is not None else observed_batch
        day=observed_batch.astimezone(TEHRAN).date().isoformat()
        # Only day rollover here. Aging supplied symbols before observing them
        # would create transient downgrade/upgrade events on every slow cycle.
        self._expire_states(connection,at,close_session=False,check_stale=False)
        by_code={metric.inscode:metric for metric in metrics
                 if utc(metric.timestamp).astimezone(TEHRAN).date().isoformat()==day}
        signals=connection.execute(select(BuySignal.__table__).where(
            BuySignal.trading_day==day,BuySignal.inscode.in_(by_code)).order_by(BuySignal.wave.desc(),BuySignal.id.desc())).mappings().all()
        latest={}
        for signal in signals:latest.setdefault(signal["inscode"],signal)
        for code,signal in latest.items():
            metric=by_code[code];observed=utc(metric.timestamp)
            if observed<signal["timestamp"]:continue
            row=connection.execute(select(SignalState.__table__).where(SignalState.signal_id==signal["id"])).mappings().first()
            if row is None:
                if signal["id"] not in created_ids and (observed<=signal["timestamp"] or getattr(metric,"quality",None)!="ok"):
                    # A legacy row has no lifecycle history. Neither repeating its
                    # old timestamp nor invalid new data establishes one.
                    continue
                if signal["id"] in created_ids:
                    target,reason=initial_state(metric);kind="created"
                else:
                    target,reason=decide_state({"state":"initial","reason":"legacy_unassessed"},metric)
                    kind="legacy_observed"
                    reason="legacy_current_observation;"+reason
                price=getattr(metric,"last_price",None)
                values=dict(signal_id=signal["id"],timestamp=at,state_timestamp=at,last_observed_at=observed,
                            trading_day=day,source=source,symbol=signal["symbol"],inscode=code,sector_code=signal["sector_code"],
                            state=target,reason=reason[:2000],trigger_price=price if finite(price) else None,
                            level_one_confirmation=getattr(metric,"level_one_confirmation",None),evidence_json=evidence(metric,source=source,rules_version=self._rules_version))
                connection.execute(insert(SignalState).values(**values))
                self._event(connection,values,previous_state=None,kind=kind)
            elif row["state"] not in TERMINAL and observed>row["last_observed_at"]:
                target,reason=decide_state(row,metric)
                self._change(connection,row,state=target,reason=reason,at=at,
                             observed_at=observed,metric=metric,source=source)
            older=connection.execute(select(SignalState.__table__).join(BuySignal,SignalState.signal_id==BuySignal.id).where(
                BuySignal.trading_day==day,BuySignal.inscode==code,BuySignal.id!=signal["id"],
                SignalState.state.not_in(TERMINAL))).mappings().all()
            for old in older:
                self._change(connection,old,state="expired",reason="superseded_by_new_wave",at=at)
        # A symbol absent from this batch cannot keep a reassuring active state forever.
        rows=connection.execute(select(SignalState.__table__).where(
            SignalState.trading_day==day,SignalState.state.not_in(TERMINAL))).mappings().all()
        max_age=getattr(self.settings,"max_data_age_seconds",90)
        for row in rows:
            if row["inscode"] not in by_code and (at-row["last_observed_at"]).total_seconds()>max_age:
                self._change(connection,row,state="weakened",reason="data_unavailable:missing_symbol",at=at)

    def _expire_states(self, connection, now, *, close_session, check_stale=True):
        day=now.astimezone(TEHRAN).date().isoformat()
        rows=connection.execute(select(SignalState.__table__).where(SignalState.state.not_in(TERMINAL))).mappings().all()
        max_age=getattr(self.settings,"max_data_age_seconds",90)
        for row in rows:
            if row["trading_day"]<day or (close_session and row["trading_day"]==day):
                self._change(connection,row,state="expired",reason="session_ended",at=now)
            elif check_stale and (now-row["last_observed_at"]).total_seconds()>max_age:
                self._change(connection,row,state="weakened",reason="data_unavailable:stale_observation",at=now)

    def expire_signal_states(self, now, *, close_session=False):
        """Age stale evidence/close sessions even when no market poll succeeded."""
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            self._expire_states(connection,utc(now),close_session=close_session)

    def latest_signal_states(self, limit=1000):
        return self.read_table("signal_states",limit=limit)

    def signal_events(self, limit=1000):
        return self.read_table("signal_events",limit=limit)

    def alert_is_current(self, signal_id, *, event_id=None, now=None):
        """Read-only delivery guard; outbox persistence does not imply current validity.

        Check immediately before delivery (and retries). This is an observed-state
        gate, not an atomic guarantee about a market move during an HTTP request.
        """
        now = now or datetime.now(UTC)
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            return False
        now=utc(now)
        session_check=getattr(self.settings,"in_trading_session",None)
        if not callable(session_check) or not session_check(now):
            return False
        with self.engine.connect() as connection:
            row=connection.execute(select(SignalState.__table__).where(SignalState.signal_id==signal_id)).mappings().first()
            if row is None or row["source"]!="live" or row["state"] not in {"initial","confirmed"}:
                return False
            if row["trading_day"]!=now.astimezone(TEHRAN).date().isoformat():
                return False
            age=(now-row["last_observed_at"]).total_seconds()
            skew=getattr(self.settings,"max_source_skew_seconds",15)
            if not -skew<=age<=getattr(self.settings,"max_data_age_seconds",90):
                return False
            if (row["timestamp"]-now).total_seconds()>skew:
                return False
            if event_id is None:
                return True
            if row["state"]!="confirmed":
                return False
            event_row=connection.execute(select(SignalEvent.__table__).where(
                SignalEvent.id==event_id,SignalEvent.signal_id==signal_id)).mappings().first()
            return bool(event_row is not None and event_row["state"]=="confirmed"
                        and event_row["event_type"]=="upgrade" and event_row["alert_status"]=="pending"
                        and event_row["timestamp"]==row["state_timestamp"])

    def pending_signal_events(self, limit=100):
        if not 1<=limit<=100000:raise ValueError("Invalid limit")
        with self.engine.connect() as connection:
            rows=connection.execute(select(SignalEvent.__table__).where(
                SignalEvent.alert_status=="pending").order_by(SignalEvent.id).limit(limit)).mappings()
            return [dict(row) for row in rows]

    def set_event_alert_status(self, event_id, status):
        if status not in {"pending","sent","failed","disabled"}:raise ValueError("Unsupported alert status")
        with self.engine.begin() as connection:
            connection.execute(update(SignalEvent).where(SignalEvent.id==event_id).values(alert_status=status))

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
                  for model in (SectorSnapshot, StockMetricLog, BuySignal, SignalState, SignalEvent)}
        if name not in tables:
            raise ValueError("Unsupported table")
        if not 1 <= limit <= 100_000:
            raise ValueError("Limit must be between 1 and 100000")
        table = tables[name]
        with self.engine.connect() as connection:
            rows = connection.execute(select(table).order_by(table.c.timestamp.desc(), table.c.id.desc()).limit(limit))
            return [dict(row) for row in rows.mappings()]

    def latest_snapshot(self, name: str) -> list[dict[str, Any]]:
        """Read exactly the newest complete stored batch without a history limit.

        Filtering in SQL avoids decoding historical JSON every dashboard refresh;
        a large latest batch is never silently truncated to a display limit.
        """
        tables = {model.__tablename__: model.__table__ for model in (StockMetricLog, SectorSnapshot)}
        if name not in tables:
            raise ValueError("Unsupported snapshot table")
        table = tables[name]
        newest = select(func.max(table.c.timestamp)).scalar_subquery()
        query = select(table).where(table.c.timestamp == newest).order_by(table.c.id)
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(query).mappings()]

    def management_signal_states(self, trading_day: str) -> list[dict[str, Any]]:
        """Latest wave guards for one day, without heavy historical evidence.

        Select the newest issued signal before joining state: a missing/terminal
        new wave must never fall back to an older reassuring confirmed state.
        """
        if not isinstance(trading_day, str) or date.fromisoformat(trading_day).isoformat() != trading_day:
            raise ValueError("Trading day must use YYYY-MM-DD")
        newest = select(BuySignal.inscode, func.max(BuySignal.id).label("signal_id")).where(
            BuySignal.trading_day == trading_day).group_by(BuySignal.inscode).subquery()
        names = ("inscode", "signal_id", "timestamp", "last_observed_at", "trading_day",
                 "source", "state", "level_one_confirmation")
        query = select(*(getattr(SignalState, name) for name in names)).join(
            newest, SignalState.signal_id == newest.c.signal_id).where(
                SignalState.trading_day == trading_day).order_by(SignalState.inscode)
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(query).mappings()]

    def observation_summary(self, now: datetime) -> dict[str, Any]:
        """Aggregate data receipt and immutable signal issuance separately."""
        today = utc(now).astimezone(TEHRAN).date().isoformat()
        query = select(
            select(func.max(StockMetricLog.timestamp)).scalar_subquery().label("latest_stock_timestamp"),
            select(func.max(BuySignal.timestamp)).scalar_subquery().label("last_signal_timestamp"),
            select(func.count()).select_from(BuySignal).where(
                BuySignal.trading_day == today).scalar_subquery().label("signals_today"))
        with self.engine.connect() as connection:
            return dict(connection.execute(query).mappings().one())

    def known_symbols(self):
        """Latest metadata for every retained instrument, not just the newest batch."""
        latest=select(StockMetricLog.inscode,func.max(StockMetricLog.timestamp).label('at')).group_by(StockMetricLog.inscode).subquery()
        query=select(StockMetricLog.inscode,StockMetricLog.symbol,StockMetricLog.sector_name).join(
            latest,(StockMetricLog.inscode==latest.c.inscode)&(StockMetricLog.timestamp==latest.c.at)).order_by(StockMetricLog.inscode)
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(query).mappings()]

    def cleanup(self, now: datetime) -> None:
        cutoff = utc(now) - timedelta(days=self.settings.retention_days)
        with self.engine.begin() as connection:
            for model in (SectorSnapshot, StockMetricLog, BuySignal):
                # Retain undelivered alerts for explicit inspection/recovery.
                condition = model.timestamp < cutoff
                if model is BuySignal:
                    condition &= BuySignal.alert_status != "pending"
                    condition &= ~BuySignal.id.in_(select(SignalEvent.signal_id).where(SignalEvent.alert_status == "pending"))
                connection.execute(delete(model).where(condition))

    def close(self) -> None:
        self.engine.dispose()
