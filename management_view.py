"""Read-only intersection of existing signal evidence for the management tab.

No scoring, persistence, network, or new numeric thresholds. Inputs are the
expanded latest stock batch and lifecycle rows from the same local database.
"""
from datetime import datetime, timezone
import math

import pandas as pd

from config import TEHRAN


GROUPS = {
    'flow': 'ورود پول و کیفیت ورود تأییدشده',
    'breakout_observed': 'همراه شکست اولیه داخل روز',
    'breakout_confirmed': 'همراه شکست تأییدشده روزانه',
    'breakout_retest': 'همراه بازآزمایی شکست روزانه',
}
COLUMNS = {
    'symbol': 'نماد', 'sector_name': 'صنعت', 'management_group': 'نوع تأیید',
    'last_price': 'آخرین قیمت (ریال)', 'smart_score': 'امتیاز ورود پول',
    'entry.entry_score': 'امتیاز کیفیت ورود',
    'net_real_inflow': 'خالص ورود حقیقی (تومان)',
    'inflow_5m': 'ورود پول ۵ دقیقه (تومان)', 'buyer_power': 'قدرت خریدار',
    'per_capita_buy': 'سرانه خرید (تومان)',
    'same_time.same_time_rvol': 'حجم / میانگین هم‌ساعت',
    'daily.net_real_inflow_5d': 'خالص ورود ۵ جلسه (تومان)',
    'entry.asof': 'زمان داده نماد (تهران)',
}
DETAIL_COLUMNS = {
    'volume_ratio': 'حجم / حجم مبنا',
    'volume_ratio_30d': 'حجم / میانگین ۳۰ جلسه',
    'change_percent': 'تغییر قیمت ٪',
    'essential.price_return_5m_percent': 'روند قیمت ۵ دقیقه ٪',
    'essential.sustained_inflow_seconds': 'تداوم ورود داخل روز (ثانیه)',
    'daily.net_real_inflow_10d': 'خالص ورود ۱۰ جلسه (تومان)',
    'daily.net_real_inflow_20d': 'خالص ورود ۲۰ جلسه (تومان)',
    'same_time.same_time_samples': 'جلسات مبنای حجم هم‌ساعت',
    'entry.reference_order_tomans': 'مبلغ مرجع سفارش (تومان)',
    'entry.vwap_rials': 'VWAP جلسه (ریال)',
    'entry.vwap_deviation_percent': 'فاصله قیمت از VWAP ٪',
    'entry.spread_bps': 'فاصله خریدوفروش (واحد پایه)',
    'entry.daily_participation_ratio': 'سفارش / میانگین ارزش روزانه',
    'entry.window_participation_ratio': 'سفارش / ارزش ۵ دقیقه',
    'entry.ask_coverage_ratio': 'بهترین عرضه / مبلغ مرجع',
}
BLOCKERS = {
    'source': 'نمایش خرید فعلی به داده زنده نیاز دارد؛ حالت نمایشی یا منبع نامشخص تأیید خرید نیست.',
    'engine': 'موتور در وضعیت دریافت موفق زنده نیست؛ فعلاً خرید فعلی نمایش داده نمی‌شود.',
    'session': 'خارج از ساعت معاملات است؛ سیگنال خرید فعلی نمایش داده نمی‌شود. سوابق در تب‌های قبلی محفوظ‌اند.',
    'snapshot': 'زمان آخرین داده موتور نامشخص، کهنه یا ناسازگار است؛ خرید فعلی قابل تأیید نیست.',
}


def _stamp(value):
    """Reject naive/malformed dates instead of silently assuming a timezone."""
    try:
        stamp = pd.Timestamp(value)
        if pd.isna(stamp) or stamp.tzinfo is None:
            return None
        return stamp.tz_convert('UTC')
    except (ValueError, TypeError, OverflowError):
        return None


def _fresh(value, now, settings):
    stamp = _stamp(value)
    return bool(stamp is not None
                and stamp.tz_convert(TEHRAN).date() == now.astimezone(TEHRAN).date()
                and -settings.max_source_skew_seconds <= (now - stamp).total_seconds()
                <= settings.max_data_age_seconds)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _true(value):
    # SQLite stores eligible as 0/1; string 'true' and NaN must not pass.
    return isinstance(value, (bool, int, float)) and value == 1


def management_candidates(stocks, states, status, settings, *, now=None):
    """Return current candidates and funnel counts; missing evidence never passes.

    The newest signal id per symbol wins before checking its state, preventing
    an older confirmed wave from reviving a terminal newer wave. Historical
    accumulation is never joined into current eligibility.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Management clock must include a timezone')
    counts = dict(checked=len(stocks), eligible=0, level_one=0, entry_ready=0, current=0)
    output = dict(rows=pd.DataFrame(), counts=counts, blocker=None)
    if status.get('source') != 'live':
        output['blocker'] = BLOCKERS['source']
    elif status.get('state') != 'running' or status.get('error'):
        output['blocker'] = BLOCKERS['engine']
    elif not settings.in_trading_session(now):
        output['blocker'] = BLOCKERS['session']
    elif not _fresh(status.get('last_snapshot'), now, settings):
        output['blocker'] = BLOCKERS['snapshot']

    latest = {}
    for state in states:
        code = str(state.get('inscode', ''))
        signal_id = state.get('signal_id')
        if not _number(signal_id) or signal_id <= 0:
            continue
        if code not in latest or signal_id > latest[code]['signal_id']:
            latest[code] = state

    # Defensively select the newest batch even if a caller supplies history.
    records = stocks.to_dict('records')
    stamps = [_stamp(row.get('timestamp')) for row in records]
    newest = max((stamp for stamp in stamps if stamp is not None), default=None)
    rows = []
    seen = set()
    for row, stamp in zip(records, stamps):
        code = str(row.get('inscode', ''))
        if stamp is None or stamp != newest or not code or code in seen:
            continue
        seen.add(code)
        if not (_true(row.get('eligible')) and row.get('quality') == 'ok'):
            continue
        counts['eligible'] += 1
        if row.get('level_one_confirmation') != 'confirmed':
            continue
        counts['level_one'] += 1
        score = row.get('entry.entry_score')
        if not (row.get('entry.status') == 'ready' and _true(row.get('entry.limits_passed'))
                and row.get('entry.coverage_weight') == 100
                and _number(score) and 0 <= score <= 100):
            continue
        counts['entry_ready'] += 1
        if output['blocker']:
            continue
        if not all(_fresh(row.get(name), now, settings) for name in ('timestamp', 'entry.asof')):
            continue
        # Require this exact batch, not a status file left over from another run.
        if stamp != _stamp(status.get('last_snapshot')):
            continue
        state = latest.get(code, {})
        if not (state.get('state') == 'confirmed' and state.get('source') == 'live'
                and state.get('level_one_confirmation') == 'confirmed'
                and state.get('trading_day') == now.astimezone(TEHRAN).date().isoformat()
                and _stamp(state.get('last_observed_at')) == stamp
                and _fresh(state.get('timestamp'), now, settings)):
            continue
        row = dict(row)
        group = 'flow'
        pattern = row.get('accumulation.state')
        pattern_current = (row.get('accumulation.status') == 'ready'
                and row.get('accumulation.scope') not in {'historical_only_no_live_entry', 'historical_only'}
                and row.get('accumulation.history_asof') == now.astimezone(TEHRAN).date().isoformat()
                and _fresh(row.get('accumulation.asof'), now, settings))
        if (pattern_current and pattern in GROUPS
                and ((pattern == 'breakout_observed' and row.get('accumulation.confirmation') == 'live_provisional')
                     or (pattern in {'breakout_confirmed', 'breakout_retest'}
                         and row.get('accumulation.confirmation') == 'completed_daily_close_and_last'))):
            group = pattern
        row.update(management_group=GROUPS[group], management_group_code=group,
                   management_pattern_current=pattern_current)
        rows.append(row)
    counts['current'] = len(rows)
    if rows:
        output['rows'] = pd.DataFrame(rows).sort_values(
            ['smart_score', 'entry.entry_score', 'inscode'], ascending=[False, False, True], kind='stable')
    return output
