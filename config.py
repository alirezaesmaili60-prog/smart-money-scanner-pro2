"""Validated local configuration; secrets are read only from the process environment."""
from dataclasses import dataclass, field, fields
from datetime import datetime, time
import math
import os
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
TEHRAN = ZoneInfo("Asia/Tehran")


@dataclass(frozen=True)
class Settings:
    database_path: Path = ROOT / "tse_smart_money.db"
    status_path: Path = ROOT / ".runtime" / "status.json"
    metadata_path: Path | None = None
    recording_enabled: bool = True
    recording_path: Path = ROOT / "data" / "snapshots"
    evaluation_history_path: Path | None = None
    history_api_base: str = "https://cdn.tsetmc.com/api"
    poll_interval_seconds: float = 30
    market_url: str = "https://old.tsetmc.com/tsev2/data/MarketWatchPlus.aspx"
    client_url: str = "https://old.tsetmc.com/tsev2/data/ClientTypeAll.aspx"
    timeout_seconds: float = 15
    retry_attempts: int = 3
    confirmation_cycles: int = 3
    continuity_max_gap_seconds: float = 75.0
    same_time_min_sessions: int = 5
    same_time_lookback_sessions: int = 20
    same_time_tolerance_seconds: float = 75.0
    volume_history_enabled: bool = True
    volume_history_max_per_cycle: int = 5
    volume_history_interval_seconds: float = 2.0
    enrichment_enabled: bool = True
    enrichment_max_per_cycle: int = 5
    enrichment_concurrency: int = 2
    enrichment_cache_seconds: float = 30
    backoff_seconds: float = 1
    max_source_skew_seconds: float = 15
    clock_source: str = "local"
    max_clock_offset_seconds: float = 120.
    max_data_age_seconds: float = 90
    window_tolerance_seconds: float = 75
    buyer_power_min: float = 2
    per_capita_min: float = 50_000_000
    volume_ratio_min: float = 1.8
    entry_order_tomans: float = 100_000_000.0
    entry_spread_max_bps: float = 50.0
    entry_vwap_max_premium_percent: float = 1.5
    entry_daily_participation_max: float = 0.01
    entry_window_participation_max: float = 0.10
    opportunity_engine_enabled: bool = True
    accumulation_range_max_percent: float = 20.
    accumulation_drift_max_percent: float = 12.
    accumulation_positive_fraction: float = .60
    accumulation_net_turnover_min: float = .03
    accumulation_near_percent: float = 2.
    accumulation_break_buffer_percent: float = .5
    accumulation_fail_buffer_percent: float = .5
    accumulation_break_volume_min: float = 1.8
    accumulation_tracking_sessions: int = 5
    price_change_min: float = -2
    price_change_max: float = 3
    exceptional_inflow_min: float = 5_000_000_000
    exceptional_percentile: float = 0.95
    strict_queue: bool = True
    universe_strict: bool = True
    score_weights: tuple[float, ...] = (25, 25, 20, 20, 10)
    second_wave_minutes: float = 30
    second_wave_growth: float = 0.5
    second_wave_min_increment: float = 1_000_000_000
    retention_days: int = 30
    telegram_token: str = field(default="", repr=False)
    telegram_chat_id: str = field(default="", repr=False)
    telegram_proxy: str | None = field(default=None, repr=False)
    telegram_queue_size: int = 100
    telegram_retry_attempts: int = 3
    market_open: str = "09:00"
    market_close: str = "12:30"
    trading_weekdays: str = "5,6,0,1,2"  # Python: Saturday through Wednesday
    outside_hours_interval_seconds: float = 300

    def __post_init__(self):
        if self.clock_source not in {"local","provider"}:
            raise ValueError("clock_source must be local or provider")
        if not math.isfinite(self.max_clock_offset_seconds) or not 0<self.max_clock_offset_seconds<=300:
            raise ValueError("max_clock_offset_seconds must be in (0,300]")
        for name in ("confirmation_cycles", "same_time_min_sessions", "same_time_lookback_sessions", "volume_history_max_per_cycle", "retry_attempts", "enrichment_max_per_cycle", "enrichment_concurrency",
                     "retention_days", "telegram_queue_size", "telegram_retry_attempts"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
        positive = ("confirmation_cycles", "continuity_max_gap_seconds", "same_time_min_sessions", "same_time_lookback_sessions", "same_time_tolerance_seconds", "volume_history_max_per_cycle", "volume_history_interval_seconds", "poll_interval_seconds", "timeout_seconds", "retry_attempts",
                    "backoff_seconds", "max_source_skew_seconds", "max_data_age_seconds",
                    "window_tolerance_seconds", "buyer_power_min", "per_capita_min",
                    "volume_ratio_min", "exceptional_inflow_min", "second_wave_minutes",
                    "second_wave_growth", "second_wave_min_increment", "retention_days",
                    "telegram_queue_size", "telegram_retry_attempts", "outside_hours_interval_seconds")
        for name in positive:
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        for name in ("entry_order_tomans","entry_spread_max_bps","entry_vwap_max_premium_percent",
                     "entry_daily_participation_max","entry_window_participation_max"):
            value=getattr(self,name)
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0:
                raise ValueError(f"{name} must be finite and positive")
        if not self.entry_daily_participation_max<=1 or not self.entry_window_participation_max<=1:
            raise ValueError("Entry participation caps must be in (0,1]")
        if self.entry_spread_max_bps>10000 or self.entry_vwap_max_premium_percent>100:
            raise ValueError("Entry spread/distance limits exceed valid ranges")
        for name in ("accumulation_range_max_percent","accumulation_drift_max_percent","accumulation_positive_fraction",
                     "accumulation_net_turnover_min","accumulation_near_percent","accumulation_break_buffer_percent",
                     "accumulation_fail_buffer_percent","accumulation_break_volume_min"):
            value=getattr(self,name)
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0:
                raise ValueError(name+" must be finite and positive")
        if not .5<=self.accumulation_positive_fraction<=1 or self.accumulation_net_turnover_min>1:
            raise ValueError("Invalid accumulation flow fractions")
        if any(getattr(self,k)>100 for k in ("accumulation_range_max_percent","accumulation_drift_max_percent",
               "accumulation_near_percent","accumulation_break_buffer_percent","accumulation_fail_buffer_percent")):
            raise ValueError("Invalid accumulation price limits")
        if isinstance(self.accumulation_tracking_sessions,bool) or not isinstance(self.accumulation_tracking_sessions,int) or not 1<=self.accumulation_tracking_sessions<=20:
            raise ValueError("accumulation_tracking_sessions must be in [1,20]")
        if not 2 <= self.confirmation_cycles <= 100:
            raise ValueError("confirmation_cycles must be in [2,100]")
        if not 2 <= self.same_time_min_sessions <= self.same_time_lookback_sessions <= 60:
            raise ValueError("same-time coverage must satisfy 2 <= min <= lookback <= 60")
        if not 1 <= self.same_time_tolerance_seconds <= 300:
            raise ValueError("same_time_tolerance_seconds must be in [1,300]")
        if not 1 <= self.volume_history_max_per_cycle <= 50:
            raise ValueError("volume_history_max_per_cycle must be in [1,50]")
        if self.volume_history_interval_seconds < 1:
            raise ValueError("volume_history_interval_seconds must be at least 1 second")
        if not 0 < self.enrichment_cache_seconds <= 30:
            raise ValueError("enrichment_cache_seconds must be in (0, 30]")
        if not 1 <= self.enrichment_max_per_cycle <= 50:
            raise ValueError("enrichment_max_per_cycle must be in [1, 50]")
        if not 1 <= self.enrichment_concurrency <= 4:
            raise ValueError("enrichment_concurrency must be in [1, 4]")
        if not 0 < self.exceptional_percentile <= 1:
            raise ValueError("exceptional_percentile must be in (0, 1]")
        if (len(self.score_weights) != 5 or any(not math.isfinite(w) or w < 0 for w in self.score_weights)
                or not math.isclose(sum(self.score_weights), 100)):
            raise ValueError("score_weights must contain five nonnegative weights summing to 100")
        if not (math.isfinite(self.price_change_min) and math.isfinite(self.price_change_max)
                and self.price_change_min < self.price_change_max):
            raise ValueError("Invalid price change range")
        for name in ("market_url", "client_url", "history_api_base"):
            parsed = urlsplit(getattr(self, name))
            if (parsed.scheme != "https" or parsed.username or parsed.password
                    or not parsed.hostname or not (parsed.hostname == "tsetmc.com"
                    or parsed.hostname.endswith(".tsetmc.com"))):
                raise ValueError(f"{name} must use an official HTTPS TSETMC host")
        if self.telegram_proxy:
            p = urlsplit(self.telegram_proxy)
            if p.scheme not in {"http", "https", "socks5", "socks5h"} or not p.hostname:
                raise ValueError("Invalid Telegram proxy URL")
        if bool(self.telegram_token) != bool(self.telegram_chat_id):
            raise ValueError("Both Telegram token and chat ID are required, or neither")
        if time.fromisoformat(self.market_open) >= time.fromisoformat(self.market_close):
            raise ValueError("Market open must precede close")
        days = self.trading_weekdays.split(",")
        if not days or any(x not in {str(n) for n in range(7)} for x in days):
            raise ValueError("trading_weekdays must be comma-separated Python weekday numbers")

    @classmethod
    def from_env(cls):
        defaults = cls()
        values = {}
        for f in fields(cls):
            raw = os.environ.get("TSE_" + f.name.upper())
            if raw is None:
                continue
            default = getattr(defaults, f.name)
            if f.name.endswith("_path"):
                values[f.name] = Path(raw).expanduser().resolve() if raw else None
            elif isinstance(default, bool):
                if raw.lower() not in {"true", "false", "1", "0"}:
                    raise ValueError(f"Invalid boolean: TSE_{f.name.upper()}")
                values[f.name] = raw.lower() in {"true", "1"}
            elif f.name == "score_weights":
                values[f.name] = tuple(float(x) for x in raw.split(","))
            elif isinstance(default, float) or f.name in {
                "poll_interval_seconds", "timeout_seconds", "backoff_seconds",
                "max_source_skew_seconds", "max_data_age_seconds", "window_tolerance_seconds",
                "buyer_power_min", "per_capita_min", "volume_ratio_min", "price_change_min",
                "price_change_max", "exceptional_inflow_min", "second_wave_minutes",
                "second_wave_min_increment", "outside_hours_interval_seconds", "enrichment_cache_seconds"}:
                values[f.name] = float(raw)
            elif isinstance(default, int):
                values[f.name] = int(raw)
            else:
                values[f.name] = raw or None if f.name == "telegram_proxy" else raw
        if any(values.get(name, getattr(defaults, name)) is None for name in ("database_path", "status_path", "recording_path")):
            raise ValueError("Database, status and recording paths cannot be empty")
        return cls(**values)

    def in_trading_session(self, now: datetime) -> bool:
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Session timestamps must be timezone-aware")
        local = now.astimezone(TEHRAN)
        return (local.weekday() in {int(x) for x in self.trading_weekdays.split(",")}
                and time.fromisoformat(self.market_open) <= local.time().replace(tzinfo=None)
                <= time.fromisoformat(self.market_close))
