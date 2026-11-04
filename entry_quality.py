"""Independent, local entry-context heuristics; never an order or profit estimate.

VWAP uses session turnover/volume, spread uses the observed best quotes, and
liquidity is measured against an explicit nominal order budget. No partial
coverage is rescaled to 100. The caller supplies validated source freshness.
"""
from datetime import datetime
import math
from zoneinfo import ZoneInfo

VERSION = 'entry-context-v1'
TEHRAN = ZoneInfo('Asia/Tehran')
WEIGHTS = {'vwap': 30, 'spread': 30, 'daily_liquidity': 15,
           'window_liquidity': 15, 'ask_depth': 10}
DEFAULTS = {'entry_order_tomans': 100_000_000.0,
            'entry_spread_max_bps': 50.0,
            'entry_vwap_max_premium_percent': 1.5,
            'entry_daily_participation_max': .01,
            'entry_window_participation_max': .10}


def _number(value, *, positive=False):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and (value > 0 if positive else value >= 0))


def _ratio(numerator, denominator):
    try:
        value = numerator / denominator
    except (TypeError, ZeroDivisionError, OverflowError):
        return None
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None


def _settings(settings):
    result = {name: getattr(settings, name, value) for name, value in DEFAULTS.items()}
    for name, value in result.items():
        if not _number(value, positive=True):
            raise ValueError(name + ' must be finite and positive')
    for name in ('entry_daily_participation_max', 'entry_window_participation_max'):
        if result[name] > 1:
            raise ValueError(name + ' must not exceed 1')
    return result


def assess_entry(stock, *, timestamp, quality_ok, queue_status, turnover_5m, settings):
    """Return immutable-input, JSON-safe evidence and a complete-coverage score.

    Raw metrics can remain visible while an unknown/locked/invalid book prevents
    an entry score. ``ready`` means computable evidence, never a recommendation
    or an executable-fill guarantee. Monetary liquidity values are in tomans;
    quote prices and VWAP are rials. Participation and depth values are fractions.
    """
    if (not isinstance(timestamp, datetime) or timestamp.tzinfo is None
            or timestamp.utcoffset() is None):
        raise ValueError('Entry timestamp must include a timezone')
    params = _settings(settings)
    order = params['entry_order_tomans']
    reasons = []
    invalid = []
    blocked = []
    mandatory_unknown = []
    components = {name: dict(weight=weight, available=False, points=None, reason='unavailable')
                  for name, weight in WEIGHTS.items()}
    out = dict(version=VERSION, status='unavailable', reasons=reasons,
               asof=timestamp.isoformat(), reference_order_tomans=order,
               vwap_rials=None, vwap_deviation_percent=None,
               spread_rials=None, spread_bps=None, best_ask_value_tomans=None,
               estimated_order_shares=None, average_turnover_30d=None,
               turnover_5m=None, daily_participation_ratio=None,
               window_participation_ratio=None, ask_coverage_ratio=None,
               components=components, coverage_weight=0, available_points=None,
               entry_score=None, limits_passed=None, settings=params,
               basis='observed_session_turnover_and_best_level_quotes',
               limitations=['heuristic_not_probability', 'best_level_only_not_fill_guarantee',
                            'historical_and_window_turnover_are_observed_not_guaranteed_capacity',
                            'reference_budget_is_nominal_before_fees',
                            'vwap_uses_total_reported_session_turnover_not_trade_classification'])

    def unavailable(name, reason):
        components[name]['reason'] = reason
        reasons.append(reason)

    def available(name, points, reason):
        if not _number(points):
            invalid.append('nonfinite_result')
            unavailable(name, 'nonfinite_result')
            return
        components[name].update(available=True, points=round(min(WEIGHTS[name], points), 6), reason=reason)

    if quality_ok is not True:
        invalid.append('invalid_live_data')
    instrument = str(getattr(stock, 'instrument_type', '') or '').lower()
    trading = str(getattr(stock, 'trading_status', '') or '').lower()
    if instrument not in {'equity', 'stock', 'common_stock'}:
        mandatory_unknown.append('instrument_unverified')
    if trading not in {'a', 'active', 'trading'}:
        if trading in {'halted', 'suspended', 'closed'}:
            blocked.append('observed_not_tradable')
        else:
            mandatory_unknown.append('tradability_unverified')
    if queue_status == 'locked':
        blocked.append('locked_buy_queue')
    elif queue_status != 'clear':
        mandatory_unknown.append('queue_unknown')

    price = getattr(stock, 'last_price', None)
    volume = getattr(stock, 'total_volume', None)
    turnover = getattr(stock, 'turnover_rials', None)
    core_ok = _number(price, positive=True) and _number(volume, positive=True) and _number(turnover, positive=True)
    if not core_ok:
        if any(value is not None and not _number(value) for value in (price, volume, turnover)) or price == 0:
            invalid.append('invalid_session_values')
        else:
            mandatory_unknown.append('session_trades_unavailable')
        unavailable('vwap', 'session_vwap_unavailable')
    else:
        vwap = _ratio(turnover, volume)
        relative = _ratio(price, vwap) if vwap is not None and vwap > 0 else None
        deviation = (relative - 1) * 100 if relative is not None else None
        if not _number(vwap, positive=True) or deviation is None or not math.isfinite(deviation):
            invalid.append('nonfinite_result')
            unavailable('vwap', 'session_vwap_unavailable')
        else:
            out.update(vwap_rials=vwap, vwap_deviation_percent=deviation)
            distance = abs(deviation)
            available('vwap', WEIGHTS['vwap'] * max(0., 1 - distance / params['entry_vwap_max_premium_percent']),
                      'near_vwap' if distance <= params['entry_vwap_max_premium_percent'] else 'far_from_vwap')
            if distance > params['entry_vwap_max_premium_percent']:
                reasons.append('far_from_vwap')

    bid = getattr(stock, 'best_bid_price', None)
    ask = getattr(stock, 'best_ask_price', None)
    bid_volume = getattr(stock, 'best_bid_volume', None)
    ask_volume = getattr(stock, 'best_ask_volume', None)
    upper = getattr(stock, 'upper_limit', None)
    book_ok = all(_number(v, positive=True) for v in (bid, ask, bid_volume, ask_volume))
    if not book_ok:
        if any(value is not None and not _number(value) for value in (bid, ask, bid_volume, ask_volume)):
            invalid.append('invalid_book_values')
        mandatory_unknown.append('two_sided_book_unavailable')
        unavailable('spread', 'two_sided_book_unavailable')
        unavailable('ask_depth', 'executable_ask_unavailable')
    elif bid > ask:
        invalid.append('crossed_book')
        unavailable('spread', 'crossed_book')
        unavailable('ask_depth', 'crossed_book')
    elif not _number(upper, positive=True):
        mandatory_unknown.append('price_limit_unavailable')
        unavailable('spread', 'price_limit_unavailable')
        unavailable('ask_depth', 'price_limit_unavailable')
    elif bid > upper + .5 or ask > upper + .5:
        blocked.append('quote_above_upper_limit')
        unavailable('spread', 'quote_above_upper_limit')
        unavailable('ask_depth', 'quote_above_upper_limit')
    else:
        spread = ask - bid
        midpoint = bid / 2 + ask / 2
        fraction = _ratio(spread, midpoint)
        spread_bps = fraction * 10000 if fraction is not None else None
        ask_value = ask * (ask_volume / 10)
        shares = _ratio(order, ask / 10)
        depth_ratio = _ratio(ask_value, order) if _number(ask_value, positive=True) else None
        if spread_bps is None or not math.isfinite(spread_bps):
            invalid.append('nonfinite_result')
            unavailable('spread', 'nonfinite_result')
        else:
            out.update(spread_rials=spread, spread_bps=spread_bps)
            available('spread', WEIGHTS['spread'] * max(0., 1 - spread_bps / params['entry_spread_max_bps']),
                      'spread_within_limit' if spread_bps <= params['entry_spread_max_bps'] else 'wide_spread')
            if spread_bps > params['entry_spread_max_bps']:
                reasons.append('wide_spread')
        if depth_ratio is None or shares is None or not math.isfinite(shares):
            invalid.append('nonfinite_result')
            unavailable('ask_depth', 'nonfinite_result')
        else:
            out.update(best_ask_value_tomans=ask_value, estimated_order_shares=math.floor(shares),
                       ask_coverage_ratio=depth_ratio)
            if math.floor(shares) < 1:
                mandatory_unknown.append('reference_order_below_one_share')
            available('ask_depth', WEIGHTS['ask_depth'] * min(1., depth_ratio),
                      'reference_order_within_best_ask' if depth_ratio >= 1 else 'insufficient_top_ask_depth')
            if depth_ratio < 1:
                reasons.append('insufficient_top_ask_depth')

    context = getattr(stock, 'daily_context', None)
    context = context if isinstance(context, dict) else {}
    windows = context.get('window_status')
    windows = windows if isinstance(windows, dict) else {}
    history_asof = timestamp.astimezone(TEHRAN).date().isoformat()
    historical_mean = context.get('average_turnover_30d')
    history_ok = (context.get('price_status') == 'ready' and context.get('numeric_status') != 'invalid'
                  and windows.get('volume_30') == 'ready' and context.get('asof') == history_asof
                  and _number(historical_mean, positive=True))
    if history_ok:
        participation = _ratio(order, historical_mean)
        if participation is None or participation <= 0:
            invalid.append('nonfinite_result')
            unavailable('daily_liquidity', 'nonfinite_result')
        else:
            out.update(average_turnover_30d=historical_mean, daily_participation_ratio=participation)
            available('daily_liquidity', WEIGHTS['daily_liquidity'] * min(1., params['entry_daily_participation_max'] / participation),
                      'daily_participation_within_limit' if participation <= params['entry_daily_participation_max'] else 'large_relative_to_daily_turnover')
            if participation > params['entry_daily_participation_max']:
                reasons.append('large_relative_to_daily_turnover')
    else:
        unavailable('daily_liquidity', 'daily_turnover_history_unavailable')

    if not _number(turnover_5m, positive=True):
        unavailable('window_liquidity', 'recent_turnover_unavailable')
    elif core_ok and turnover_5m > turnover / 10 + max(1., turnover / 10 * 1e-6):
        invalid.append('window_turnover_exceeds_session')
        unavailable('window_liquidity', 'window_turnover_exceeds_session')
    else:
        participation = _ratio(order, turnover_5m)
        if participation is None or participation <= 0:
            invalid.append('nonfinite_result')
            unavailable('window_liquidity', 'nonfinite_result')
        else:
            out.update(turnover_5m=turnover_5m, window_participation_ratio=participation)
            available('window_liquidity', WEIGHTS['window_liquidity'] * min(1., params['entry_window_participation_max'] / participation),
                      'window_participation_within_limit' if participation <= params['entry_window_participation_max'] else 'large_relative_to_recent_turnover')
            if participation > params['entry_window_participation_max']:
                reasons.append('large_relative_to_recent_turnover')

    weight = sum(component['weight'] for component in components.values() if component['available'])
    points = sum(component['points'] for component in components.values() if component['available'])
    out.update(coverage_weight=weight, available_points=round(points, 6) if weight else None)
    if invalid:
        out['status'] = 'invalid'
    elif blocked:
        out['status'] = 'blocked'
    elif mandatory_unknown:
        out['status'] = 'unavailable'
    elif weight < 100:
        out['status'] = 'partial'
    else:
        risk_flags={'far_from_vwap','wide_spread','insufficient_top_ask_depth',
                    'large_relative_to_daily_turnover','large_relative_to_recent_turnover'}
        limits_passed=not bool(risk_flags.intersection(reasons))
        out.update(status='ready' if limits_passed else 'caution', entry_score=round(points, 2),
                   limits_passed=limits_passed)
    out['reasons'] = list(dict.fromkeys(invalid + blocked + mandatory_unknown + reasons))
    return out
