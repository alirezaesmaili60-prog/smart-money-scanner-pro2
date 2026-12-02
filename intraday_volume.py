"""Observed same-clock cumulative-volume baselines, entirely local.

Only snapshots recorded by this application are available. Daily OHLCV cannot
reconstruct historical time-of-day volume. Prior observations are matched at or
before the target clock, without interpolation, and live/demo never share data.
"""
from __future__ import annotations

from array import array
from bisect import bisect_right
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import sqlite3

from config import TEHRAN
from source_clock import snapshot_business_time

UTC = timezone.utc


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def _aware(at):
    return isinstance(at, datetime) and at.tzinfo is not None and at.utcoffset() is not None


class IntradayVolume:
    """Persist input observations and attach a past-only same-clock RVOL context.

    Cached histories are compact arrays for at most the configured number of
    prior observed sessions. Each instrument is read once per business day.
    A detected volume-counter reset invalidates that entire observed session,
    including observations persisted before the reset or before a restart.
    """

    def __init__(self, settings, *, clock=None, retention_days=180):
        self.settings = settings
        if isinstance(retention_days,bool) or not isinstance(retention_days,int) or not 1<=retention_days<=365:
            raise ValueError('Invalid intraday retention')
        self.retention_days=retention_days
        self.clock = clock or (lambda: datetime.now(UTC))
        self.minimum = getattr(settings, "same_time_min_sessions", 5)
        self.lookback = getattr(settings, "same_time_lookback_sessions", 20)
        self.tolerance = getattr(settings, "same_time_tolerance_seconds", 75)
        if (not isinstance(self.minimum, int) or isinstance(self.minimum, bool)
                or not isinstance(self.lookback, int) or isinstance(self.lookback, bool)
                or not 1 <= self.minimum <= self.lookback <= 60):
            raise ValueError("Same-time sessions must satisfy 1 <= minimum <= lookback <= 60")
        if not _finite(self.tolerance) or not 0 < self.tolerance <= 300:
            raise ValueError("Same-time tolerance must be in (0,300] seconds")
        self.path = Path(settings.database_path).with_suffix(".intraday.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path, timeout=30)
        self.connection.execute("PRAGMA busy_timeout=30000")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS volume_sessions (
                source TEXT NOT NULL, inscode TEXT NOT NULL, day TEXT NOT NULL,
                valid INTEGER NOT NULL, last_second INTEGER NOT NULL,
                last_volume REAL NOT NULL,
                PRIMARY KEY (source, inscode, day));
            CREATE TABLE IF NOT EXISTS volume_samples (
                source TEXT NOT NULL, inscode TEXT NOT NULL, day TEXT NOT NULL,
                second INTEGER NOT NULL, volume REAL NOT NULL,
                PRIMARY KEY (source, inscode, day, second));
        """)
        # Additive migration: old observations had only the shared snapshot clock.
        session_columns = {r[1] for r in self.connection.execute("PRAGMA table_info(volume_sessions)")}
        sample_columns = {r[1] for r in self.connection.execute("PRAGMA table_info(volume_samples)")}
        if "shares_outstanding" not in session_columns:
            self.connection.execute("ALTER TABLE volume_sessions ADD COLUMN shares_outstanding REAL")
        if "clock_exact" not in sample_columns:
            self.connection.execute("ALTER TABLE volume_samples ADD COLUMN clock_exact INTEGER NOT NULL DEFAULT 0")
        self.connection.commit()
        self._cache_day = None
        self._prior = {}
        self._sessions = {}

    def close(self):
        self.connection.close()

    def _new_day(self, day):
        if day == self._cache_day:
            return
        self._cache_day = day
        self._prior.clear()
        self._sessions.clear()
        cutoff = (day - timedelta(days=self.retention_days)).isoformat()
        with self.connection:
            self.connection.execute("DELETE FROM volume_samples WHERE day < ?", (cutoff,))
            self.connection.execute("DELETE FROM volume_sessions WHERE day < ?", (cutoff,))

    def _history(self, source, code, day):
        key = (source, code)
        if key in self._prior:
            return self._prior[key]
        sessions = self.connection.execute(
            "SELECT day, valid, shares_outstanding FROM volume_sessions WHERE source=? AND inscode=? AND day<? "
            "ORDER BY day DESC LIMIT ?", (source, code, day.isoformat(), self.lookback),
        ).fetchall()
        histories = []
        for session_day, valid, shares in sessions:
            seconds, volumes, exact = array("I"), array("d"), array("B")
            if valid:
                for second, volume, clock_exact in self.connection.execute(
                    "SELECT second,volume,clock_exact FROM volume_samples WHERE source=? AND inscode=? AND day=? ORDER BY second",
                    (source, code, session_day),
                ):
                    seconds.append(second)
                    volumes.append(volume)
                    exact.append(int(clock_exact))
            histories.append((session_day, valid, shares, seconds, volumes, exact))
        self._prior[key] = histories
        return histories

    def _context(self, source, code, day, second, volume, shares, clock_exact):
        histories = self._history(source, code, day)
        matches, dates = [], []
        missing = zeros = invalid = approximate = breaks = unknown_shares = 0
        for session_day, valid, prior_shares, seconds, volumes, exact in histories:
            if not valid:
                invalid += 1
                continue
            if shares is not None and prior_shares is not None and not math.isclose(shares, prior_shares, rel_tol=1e-9):
                breaks += 1
                invalid += 1
                continue
            if shares is None or prior_shares is None:
                unknown_shares += 1
            index = bisect_right(seconds, second) - 1
            if index < 0 or second - seconds[index] > self.tolerance:
                missing += 1
            elif not exact[index]:
                approximate += 1
            elif volumes[index] <= 0:
                zeros += 1
            else:
                matches.append(volumes[index])
                dates.append(session_day)
        ready = len(matches) >= self.minimum
        mean = sum(value / len(matches) for value in matches) if ready else None
        ratio = volume / mean if mean is not None and mean > 0 else None
        if ratio is not None and not math.isfinite(ratio):
            ratio = None
        return {
            "same_time_status": ("approximate_clock" if not clock_exact else "ready" if ready else "insufficient_history"),
            "same_time_rvol": ratio,
            "same_time_average_volume": mean,
            "same_time_samples": len(matches),
            "same_time_observed_sessions": len(histories),
            "same_time_missing_sessions": missing,
            "same_time_zero_sessions": zeros,
            "same_time_invalid_sessions": invalid,
            "same_time_approximate_sessions": approximate,
            "same_time_capital_break_sessions": breaks,
            "same_time_unknown_share_sessions": unknown_shares,
            "same_time_clock_basis": "symbol_source" if clock_exact else "snapshot_fallback",
            "same_time_clock_uncertainty_seconds": 0 if clock_exact else self.settings.max_data_age_seconds,
            "same_time_share_basis": "observed_shares" if not unknown_shares and shares is not None else "unadjusted_incomplete_share_history",
            "same_time_clock": f"{second // 3600:02d}:{second % 3600 // 60:02d}:{second % 60:02d}",
            "same_time_asof": day.isoformat(),
            "same_time_confirmation": ("unavailable" if not clock_exact else
                                       "supported" if ratio is not None and ratio >= self.settings.volume_ratio_min
                                       else "weak_volume" if ratio is not None else "unavailable"),
            "same_time_min_sessions": self.minimum,
            "same_time_lookback_sessions": self.lookback,
            "same_time_baseline_dates": dates,
            "same_time_basis": "prior_observed_sessions_at_or_before_target_clock",
        }

    def _unavailable(self, status):
        return {
            "same_time_status": status, "same_time_rvol": None,
            "same_time_average_volume": None, "same_time_samples": 0,
            "same_time_confirmation": "unavailable",
            "same_time_min_sessions": self.minimum,
            "same_time_lookback_sessions": self.lookback,
            "same_time_basis": "prior_observed_sessions_at_or_before_target_clock",
        }

    @staticmethod
    def _valid_stock(stock):
        if not str(stock.inscode).isdigit():
            return False
        if (stock.instrument_type or "").lower() not in {"equity", "stock", "common_stock"}:
            return False
        values = (stock.total_volume, stock.real_buy_volume, stock.real_sell_volume)
        if not all(_finite(value) for value in values):
            return False
        if max(stock.real_buy_volume, stock.real_sell_volume) > stock.total_volume:
            return False
        # If institutional values were supplied, do not record inconsistent data.
        for name, real in (("institutional_buy_volume", stock.real_buy_volume),
                           ("institutional_sell_volume", stock.real_sell_volume)):
            institution = getattr(stock, name, None)
            if institution is not None and (not _finite(institution) or
                    abs(institution + real - stock.total_volume) > max(1, stock.total_volume * 1e-6)):
                return False
        return True

    def _record(self, source, stock, day, second, shares, clock_exact):
        key = (source, stock.inscode, day.isoformat())
        if key not in self._sessions:
            self._sessions[key] = self.connection.execute(
                "SELECT valid,last_second,last_volume,shares_outstanding FROM volume_sessions WHERE source=? AND inscode=? AND day=?", key,
            ).fetchone()
        previous = self._sessions[key]
        if previous is not None:
            valid, last_second, last_volume, prior_shares = previous
            if not valid:
                return "counter_reset"
            if second == last_second:
                return "duplicate"
            if second < last_second:
                return "out_of_order"
            if (stock.total_volume < last_volume or (shares is not None and prior_shares is not None
                    and not math.isclose(shares, prior_shares, rel_tol=1e-9))):
                self.connection.execute(
                    "UPDATE volume_sessions SET valid=0 WHERE source=? AND inscode=? AND day=?", key,
                )
                self._sessions[key] = (0, second, stock.total_volume, shares)
                return "counter_reset"
        self.connection.execute(
            "INSERT INTO volume_sessions (source,inscode,day,valid,last_second,last_volume,shares_outstanding) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(source,inscode,day) DO UPDATE SET "
            "valid=excluded.valid,last_second=excluded.last_second,last_volume=excluded.last_volume,"
            "shares_outstanding=COALESCE(excluded.shares_outstanding,volume_sessions.shares_outstanding)",
            (*key, 1, second, stock.total_volume, shares),
        )
        self.connection.execute("INSERT INTO volume_samples (source,inscode,day,second,volume,clock_exact) VALUES(?,?,?,?,?,?)",
                                (*key, second, stock.total_volume, int(clock_exact)))
        self._sessions[key] = (1, second, stock.total_volume, shares if shares is not None else previous[3] if previous else None)
        return None

    def apply(self, snapshot):
        now = self.clock()
        times = (snapshot.timestamp, snapshot.market_received_at, snapshot.clients_received_at)
        status = None
        if not _aware(now) or not all(_aware(at) for at in times) or snapshot.source not in {"live", "demo"}:
            status = "invalid_snapshot"
        elif (any((now - at).total_seconds() > self.settings.max_data_age_seconds or
                  (at - now).total_seconds() > self.settings.max_source_skew_seconds for at in times)
              or abs((times[1] - times[2]).total_seconds()) > self.settings.max_source_skew_seconds):
            status = "invalid_snapshot"
        try:
            info = snapshot.clock_info
            if info is not None and (not isinstance(info, dict) or info.get("mode") not in {"local", "provider"}):
                raise ValueError("Invalid clock descriptor")
            business_at = snapshot_business_time(snapshot, snapshot.timestamp) if not status else None
            if business_at is not None and abs((business_at - snapshot.timestamp).total_seconds()) > self.settings.max_clock_offset_seconds:
                raise ValueError("Provider clock offset exceeds configured limit")
            if business_at is not None and not self.settings.in_trading_session(business_at):
                status = "outside_session"
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
            status = "invalid_snapshot"
            business_at = None
        if status:
            return replace(snapshot, stocks=[replace(s, same_time_context=self._unavailable(status)) for s in snapshot.stocks])
        business_day = business_at.astimezone(TEHRAN).date()
        self._new_day(business_day)
        seen, duplicates = set(), set()
        for stock in snapshot.stocks:
            if stock.inscode in seen:
                duplicates.add(stock.inscode)
            seen.add(stock.inscode)
        stocks = []
        try:
            with self.connection:
                for stock in snapshot.stocks:
                    if stock.inscode in duplicates or not self._valid_stock(stock):
                        context = self._unavailable("invalid_stock")
                    else:
                        raw_at = getattr(stock, "source_timestamp", None)
                        clock_exact = raw_at is not None
                        try:
                            source_at = datetime.fromisoformat(raw_at) if clock_exact else snapshot.timestamp
                            if not _aware(source_at):
                                raise ValueError("Naive symbol source clock")
                            if ((now - source_at).total_seconds() > self.settings.max_data_age_seconds
                                    or (source_at - now).total_seconds() > self.settings.max_source_skew_seconds
                                    or any(abs((source_at - received).total_seconds()) > self.settings.max_data_age_seconds
                                           for received in (snapshot.market_received_at, snapshot.clients_received_at))):
                                raise ValueError("Symbol source clock is stale or inconsistent")
                            stock_business_at = snapshot_business_time(snapshot, source_at)
                            local = stock_business_at.astimezone(TEHRAN)
                            day = local.date()
                            if day != business_day or not self.settings.in_trading_session(stock_business_at):
                                raise ValueError("Symbol source clock outside current business session")
                            second = local.hour * 3600 + local.minute * 60 + local.second
                        except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
                            context = self._unavailable("invalid_symbol_clock")
                        else:
                            shares = getattr(stock, "shares_outstanding", None)
                            shares = shares if _finite(shares) and shares > 0 else None
                            issue = self._record(snapshot.source, stock, day, second, shares, clock_exact)
                            context = (self._unavailable(issue) if issue else
                                       self._context(snapshot.source, stock.inscode, day, second, stock.total_volume, shares, clock_exact))
                    stocks.append(replace(stock, same_time_context=context))
        except sqlite3.Error:
            # Keep in-memory session state consistent with a rolled-back transaction.
            self._sessions.clear()
            raise
        return replace(snapshot, stocks=stocks)
