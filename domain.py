"""Transport-neutral snapshots. Prices are rials; all timestamps must be aware."""
from dataclasses import dataclass
from datetime import datetime

# Common-share families in the observed full MarketWatch contract. Rights,
# derivatives, bonds and funds use other YVal/identifier combinations.
EQUITY_ID_PREFIXES = {"300":"IRO1", "303":"IRO3", "309":"IRO7"}


@dataclass(frozen=True)
class StockSnapshot:
    inscode: str
    symbol: str
    sector_code: str
    sector_name: str
    last_price: float
    previous_close: float
    total_volume: float
    base_volume: float
    real_buy_volume: float
    real_buy_count: int
    real_sell_volume: float
    real_sell_count: int
    turnover_rials: float | None = None
    upper_limit: float | None = None
    best_ask_volume: float | None = None
    best_bid_volume: float | None = None
    instrument_type: str | None = None
    trading_status: str | None = None
    best_bid_price: float | None = None
    best_ask_price: float | None = None
    average_volume_30d: float | None = None
    history_sessions: int = 0
    history_last_session: str | None = None
    history_status: str = "unavailable"
    institutional_buy_volume: float | None = None
    institutional_sell_volume: float | None = None
    institutional_buy_count: int | None = None
    institutional_sell_count: int | None = None
    trade_count: int | None = None
    shares_outstanding: float | None = None
    free_float_shares: float | None = None
    source_timestamp: str | None = None
    day_high_price: float | None = None
    day_low_price: float | None = None
    accumulation_context: dict | None = None
    daily_context: dict | None = None
    same_time_context: dict | None = None


@dataclass(frozen=True)
class MarketSnapshot:
    timestamp: datetime
    stocks: list[StockSnapshot]
    market_received_at: datetime
    clients_received_at: datetime
    source: str = "live"
    clock_info: dict | None = None
