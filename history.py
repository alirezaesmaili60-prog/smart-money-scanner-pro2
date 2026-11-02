"""Local-only TSETMC daily history acquisition and validated SQLite cache.

Endpoint contracts are covered by synthetic fixtures, not cloud live requests.
Prices are unadjusted rials. Dates are Gregorian exchange session dates.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import math
from pathlib import Path
import random
from urllib.parse import quote

import httpx
from sqlalchemy import Column, MetaData, String, Table, create_engine, event, select
from sqlalchemy.dialects.sqlite import insert

from config import ROOT, Settings, TEHRAN


class HistoryError(ValueError):
    pass


class HistoryCooldown(HistoryError):
    """A global stop signal for batch callers sharing the same official host."""
    def __init__(self, seconds):
        self.seconds = seconds
        super().__init__(f"TSETMC requested a cooldown of {seconds:.0f}s; retry later")


def numeric(row, key, *, integer=False):
    value = row.get(key)
    if isinstance(value, bool) or value is None:
        raise HistoryError(f"Missing numeric field {key}")
    try:
        value = float(value)
    except (ValueError, TypeError) as exc:
        raise HistoryError(f"Invalid numeric field {key}") from exc
    if not math.isfinite(value) or value < 0 or (integer and value != int(value)):
        raise HistoryError(f"Invalid nonnegative field {key}")
    return int(value) if integer else value


def session_date(row):
    def parse(value):
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise HistoryError("Invalid session date type")
        text = str(value).strip()
        try:
            if len(text) == 8 and text.isdigit():
                return date(int(text[:4]), int(text[4:6]), int(text[6:]))
            if len(text) == 10:
                return date.fromisoformat(text)
            return datetime.fromisoformat(text).date()
        except ValueError as exc:
            raise HistoryError("Invalid session date") from exc

    dates = []
    if row.get("dEven") is not None:
        if len(str(row["dEven"])) != 8 or not str(row["dEven"]).isdigit():
            raise HistoryError("Invalid dEven date")
        dates.append(parse(row["dEven"]))
    if row.get("recDate") is not None:
        dates.append(parse(row["recDate"]))
    if not dates or len(set(dates)) != 1:
        raise HistoryError("Missing or contradictory session date")
    return dates[0].isoformat()


@dataclass(frozen=True)
class DailyPrice:
    inscode: str
    trading_date: str
    open_price: float
    high_price: float
    low_price: float
    close_price: float
    last_price: float
    previous_close: float
    volume: float
    turnover_rials: float
    trade_count: int


@dataclass(frozen=True)
class DailyClients:
    inscode: str
    trading_date: str
    real_buy_volume: float
    real_sell_volume: float
    real_buy_count: int
    real_sell_count: int
    institutional_buy_volume: float
    institutional_sell_volume: float
    institutional_buy_count: int
    institutional_sell_count: int


def _rows(payload, key, inscode, *, start=None, end=None):
    if not isinstance(payload, dict) or not isinstance(payload.get(key), list) or not payload[key]:
        raise HistoryError(f"Empty/unsupported {key} history; no data was fabricated")
    seen = set()
    for row in payload[key]:
        if not isinstance(row, dict):
            raise HistoryError("History row must be an object")
        if row.get("insCode") is not None and str(row["insCode"]) != inscode:
            raise HistoryError("History instrument mismatch")
        day = session_date(row)
        # Filter before parsing/validating financial fields from old sessions.
        # Unrelated historical rows must not block the requested date window.
        if (start and date.fromisoformat(day) < start) or (end and date.fromisoformat(day) > end):
            continue
        if day in seen:
            raise HistoryError("Duplicate instrument/date history row")
        seen.add(day)
        yield day, row


def parse_prices(payload, inscode, *, start=None, end=None):
    result = []
    for day, row in _rows(payload, "closingPriceDaily", inscode, start=start, end=end):
        try:
            item = DailyPrice(inscode, day, numeric(row, "priceFirst"), numeric(row, "priceMax"),
                              numeric(row, "priceMin"), numeric(row, "pClosing"), numeric(row, "pDrCotVal"),
                              numeric(row, "priceYesterday"), numeric(row, "qTotTran5J"),
                              numeric(row, "qTotCap"), numeric(row, "zTotTran", integer=True))
            if item.low_price > item.high_price:
                raise HistoryError("priceMin exceeds priceMax")
            if item.volume > 0:
                if item.trade_count <= 0 or item.low_price <= 0 or item.close_price <= 0:
                    raise HistoryError("Traded session requires positive count/minimum/reference close")
                # priceFirst/pDrCotVal are executed trades. pClosing is the TSE
                # reference close, influenced by base volume and yesterday's
                # reference; it need not lie within today's traded price range.
                if not all(item.low_price <= price <= item.high_price for price in
                           (item.open_price, item.last_price)):
                    raise HistoryError("First/last trade outside priceMin..priceMax")
                reference_low = min(item.low_price, item.previous_close) if item.previous_close > 0 else item.low_price
                reference_high = max(item.high_price, item.previous_close)
                if not reference_low <= item.close_price <= reference_high:
                    raise HistoryError("Reference close outside previous-close/traded-price envelope")
        except HistoryError as exc:
            raise HistoryError(f"{inscode} {day}: {exc}") from exc
        result.append(item)
    return sorted(result, key=lambda item: item.trading_date)


def parse_clients(payload, inscode, *, start=None, end=None):
    def count(row, canonical, legacy):
        # Actual daily-history API uses buy_I_Count etc. Earlier synthetic
        # contracts used buy_CountI. Accept both explicitly, reject conflicts.
        names = [name for name in (canonical, legacy) if name in row]
        if not names:
            raise HistoryError(f"Missing numeric field {canonical}")
        values = [numeric(row, name, integer=True) for name in names]
        if len(set(values)) != 1:
            raise HistoryError(f"Conflicting count fields {canonical}/{legacy}")
        return values[0]

    result = []
    for day, row in _rows(payload, "clientType", inscode, start=start, end=end):
        try:
            result.append(DailyClients(inscode, day, numeric(row, "buy_I_Volume"),
                                       numeric(row, "sell_I_Volume"), count(row, "buy_I_Count", "buy_CountI"),
                                       count(row, "sell_I_Count", "sell_CountI"), numeric(row, "buy_N_Volume"),
                                       numeric(row, "sell_N_Volume"), count(row, "buy_N_Count", "buy_CountN"),
                                       count(row, "sell_N_Count", "sell_CountN")))
        except HistoryError as exc:
            raise HistoryError(f"{inscode} {day}: {exc}") from exc
    return sorted(result, key=lambda item: item.trading_date)


class HistoryClient:
    def __init__(self, settings, *, transport=None):
        self.settings = settings
        self.base = settings.history_api_base.rstrip("/")
        self.client = httpx.AsyncClient(trust_env=False, verify=True,
            timeout=settings.timeout_seconds, transport=transport,
            limits=httpx.Limits(max_connections=2, max_keepalive_connections=2),
            headers={"User-Agent": "Mozilla/5.0 TSE-Local-Research/1.0", "Accept": "application/json",
                     "Connection": "keep-alive", "Cache-Control": "no-cache"})

    async def close(self):
        await self.client.aclose()

    async def get(self, route):
        for attempt in range(self.settings.retry_attempts):
            try:
                response = await self.client.get(self.base + "/" + route, follow_redirects=False)
            except httpx.TransportError as exc:
                if attempt + 1 == self.settings.retry_attempts:
                    raise HistoryError(f"Local connection failed: {type(exc).__name__}") from exc
                await asyncio.sleep(self.settings.backoff_seconds * 2 ** attempt + random.random() / 2)
                continue
            if response.status_code in {408, 429, 500, 502, 503, 504}:
                delay = self.settings.backoff_seconds * 2 ** attempt + random.random() / 2
                raw = response.headers.get("Retry-After")
                if raw:
                    try:
                        wait = float(raw)
                    except ValueError:
                        try:
                            wait = (parsedate_to_datetime(raw) - datetime.now(timezone.utc)).total_seconds()
                        except (ValueError, TypeError, OverflowError):
                            wait = 0
                    if math.isfinite(wait):
                        delay = max(delay, wait)
                if delay > 30:
                    raise HistoryCooldown(delay)
                if attempt + 1 < self.settings.retry_attempts:
                    await asyncio.sleep(delay)
                    continue
                if response.status_code == 429:
                    raise HistoryCooldown(delay)
            if response.status_code != 200:
                raise HistoryError(f"Official API HTTP {response.status_code}; check local access/endpoint")
            try:
                return response.json()
            except ValueError as exc:
                raise HistoryError("Official API returned non-JSON content") from exc
        raise HistoryError("History requests exhausted")

    async def search(self, query):
        payload = await self.get("Instrument/GetInstrumentSearch/" + quote(query, safe=""))
        if not isinstance(payload, dict) or not isinstance(payload.get("instrumentSearch"), list):
            raise HistoryError("Unsupported instrumentSearch schema")
        results = []
        for row in payload["instrumentSearch"]:
            if not isinstance(row, dict) or not str(row.get("insCode", "")).isdigit() or not row.get("lVal18AFC"):
                raise HistoryError("Invalid search instrument")
            results.append({"inscode": str(row["insCode"]), "symbol": row["lVal18AFC"],
                            "name": row.get("lVal30") or row.get("lSoc30"),
                            "warning": "Verify instrument/share class and historical identity before selection"})
        return results

    async def download(self, inscode):
        if not inscode.isdigit():
            raise HistoryError("inscode must contain only digits")
        prices = await self.get(f"ClosingPrice/GetClosingPriceDailyList/{inscode}/0")
        await asyncio.sleep(.5)  # bounded local polling, sequential sources
        clients = await self.get(f"ClientType/GetClientTypeHistory/{inscode}")
        return prices, clients


metadata = MetaData()


def history_table(name):
    return Table(name, metadata, Column("inscode", String, primary_key=True),
                 Column("trading_date", String, primary_key=True), Column("data", String, nullable=False),
                 Column("fetched_at", String, nullable=False), Column("source", String, nullable=False))


prices_table = history_table("daily_prices")
clients_table = history_table("daily_clients")


class HistoryStore:
    def __init__(self, path: Path):
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine("sqlite:///" + path.as_posix(), connect_args={"timeout": 30})

        @event.listens_for(self.engine, "connect")
        def setup(connection, _):
            cursor = connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.close()

        metadata.create_all(self.engine)

    def close(self):
        self.engine.dispose()

    def save(self, prices, clients, *, source="tsetmc_daily_api", fetched_at=None):
        at = (fetched_at or datetime.now(timezone.utc)).isoformat()
        if source not in {"tsetmc_daily_api", "synthetic_demo"}:
            raise HistoryError("Unknown history provenance")
        with self.engine.begin() as connection:
            for table in (prices_table, clients_table):
                existing = set(connection.execute(select(table.c.source).distinct()).scalars())
                if existing and existing != {source}:
                    raise HistoryError("Cannot mix real and synthetic history in one database")
            for table, items in ((prices_table, prices), (clients_table, clients)):
                for item in items:
                    row = dict(inscode=item.inscode, trading_date=item.trading_date,
                               data=json.dumps(asdict(item), allow_nan=False), fetched_at=at, source=source)
                    statement = insert(table).values(**row)
                    connection.execute(statement.on_conflict_do_update(
                        index_elements=["inscode", "trading_date"], set_={key: value for key, value in row.items()
                                                                    if key not in {"inscode", "trading_date"}}))

    def load(self, inscode):
        with self.engine.connect() as connection:
            connection.exec_driver_sql("BEGIN")  # Consistent price/client view during local refreshes.
            values = []
            for table, constructor in ((prices_table, DailyPrice), (clients_table, DailyClients)):
                records = connection.execute(select(table).where(table.c.inscode == inscode).order_by(table.c.trading_date)).mappings()
                values.append([constructor(**json.loads(row["data"])) for row in records])
            source = connection.execute(select(prices_table.c.source).where(prices_table.c.inscode == inscode).distinct()).scalars().all()
        return (*values, source)


def save_response(root, inscode, kind, payload):
    at = datetime.now(timezone.utc)
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    path = Path(root) / inscode / f"{at.strftime('%Y%m%dT%H%M%S%f')}_{kind}_{digest[:12]}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"fetched_at": at.isoformat(), "source": "tsetmc_daily_api",
                               "kind": kind, "inscode": inscode, "payload_sha256": digest,
                               "payload": payload}, ensure_ascii=False), encoding="utf-8")
    return path


def cached_responses(root, inscode):
    """Load the latest saved response pair locally; never substitutes network data."""
    values, times = [], []
    for kind in ("prices", "clients"):
        files = sorted((Path(root) / inscode).glob(f"*_{kind}_*.json"))
        if not files:
            raise HistoryError(f"No saved {kind} response for {inscode}; download normally first")
        document = json.loads(files[-1].read_text(encoding="utf-8-sig"))
        if (document.get("source") != "tsetmc_daily_api" or document.get("kind") != kind
                or document.get("inscode") != inscode):
            raise HistoryError(f"Cached {kind} source/identity mismatch")
        payload = document.get("payload")
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if hashlib.sha256(encoded).hexdigest() != document.get("payload_sha256"):
            raise HistoryError(f"Cached {kind} payload checksum mismatch")
        at = datetime.fromisoformat(document["fetched_at"])
        if at.tzinfo is None or at.utcoffset() is None:
            raise HistoryError("Cached response receipt time must have a timezone")
        times.append(at)
        values.append(payload)
    if abs((times[0] - times[1]).total_seconds()) > 60:
        raise HistoryError("Latest saved price/client responses are not a matching acquisition pair; download again")
    return *values, max(times)


async def download_history(args, settings):
    from_cache = getattr(args, "from_cache", False)
    client = None if from_cache else HistoryClient(settings)
    store = None
    try:
        if args.search:
            if from_cache:
                raise HistoryError("--from-cache requires --inscode, not --search")
            return {"matches": await client.search(args.search)}
        store = HistoryStore(args.database)
        reports = []
        today = datetime.now(TEHRAN).date()
        for code in dict.fromkeys(args.inscode):
            fetched_at = None
            if from_cache:
                price_payload, client_payload, fetched_at = cached_responses(args.raw_dir, code)
            else:
                price_payload, client_payload = await client.download(code)
                # Preserve received public payloads even if the schema requires diagnosis.
                save_response(args.raw_dir, code, "prices", price_payload)
                save_response(args.raw_dir, code, "clients", client_payload)
            end = min(args.end, today - timedelta(days=1))
            prices = parse_prices(price_payload, code, start=args.start, end=end)
            clients = parse_clients(client_payload, code, start=args.start, end=end)
            if not prices:
                raise HistoryError(f"No completed price sessions in requested range for {code}")
            store.save(prices, clients, fetched_at=fetched_at)
            pdates, cdates = {p.trading_date for p in prices}, {c.trading_date for c in clients}
            traded_dates = {p.trading_date for p in prices if p.volume > 0 and p.trade_count > 0}
            reports.append({"inscode": code, "price_days": len(prices), "client_days": len(clients),
                            "matched_days": len(pdates & cdates), "price_days_missing_clients": sorted(pdates - cdates),
                            "traded_price_days": len(traded_dates), "non_trading_price_rows": len(pdates - traded_dates),
                            "matched_traded_days": len(traded_dates & cdates),
                            "traded_days_missing_clients": sorted(traded_dates - cdates),
                            "coverage": ("no_traded_sessions" if not traded_dates else "no_overlap" if not traded_dates & cdates
                                         else "partial" if traded_dates - cdates else "matched_traded_price_days"),
                            "oldest": prices[0].trading_date, "newest": prices[-1].trading_date})
            if not from_cache:
                await asyncio.sleep(.5)
        return {"database": str(args.database.resolve()), "source": "tsetmc_daily_api",
                "prices": "unadjusted_rials", "today_excluded": True,
                "from_local_cache": from_cache, "instruments": reports}
    finally:
        if client:
            await client.close()
        if store:
            store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--search", help="Find an instrument by Persian symbol")
    group.add_argument("--inscode", nargs="+", help="One or more reviewed instrument codes")
    parser.add_argument("--ack-local", action="store_true")
    parser.add_argument("--from-cache", action="store_true", help="Offline import of previously saved API response pair")
    today = datetime.now(TEHRAN).date()
    parser.add_argument("--start", type=date.fromisoformat, default=today - timedelta(days=365))
    parser.add_argument("--end", type=date.fromisoformat, default=today - timedelta(days=1))
    parser.add_argument("--database", type=Path, default=ROOT / "data" / "history.sqlite3")
    parser.add_argument("--raw-dir", type=Path, default=ROOT / "data" / "history_raw")
    args = parser.parse_args()
    if not args.ack_local and not args.from_cache:
        parser.error("History API requests run on your local machine only; pass --ack-local")
    if args.from_cache and args.search:
        parser.error("--from-cache requires --inscode")
    if args.start > args.end or (args.inscode and any(not code.isdigit() for code in args.inscode)):
        parser.error("Invalid date range or instrument code")
    try:
        print(json.dumps(asyncio.run(download_history(args, Settings.from_env())), ensure_ascii=False, indent=2))
    except (ValueError, OSError) as exc:
        parser.exit(2, f"History acquisition failed ({type(exc).__name__}): {exc}\n")


if __name__ == "__main__":
    main()
