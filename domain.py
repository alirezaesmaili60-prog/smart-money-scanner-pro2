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


@dataclass(frozen=True)
class MarketSnapshot:
    timestamp: datetime
    stocks: list[StockSnapshot]
    market_received_at: datetime
    clients_received_at: datetime
    source: str = "live"
    clock_info: dict | None = None
