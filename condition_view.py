"""Independent evidence union for the dashboard; never changes buy eligibility."""
from datetime import datetime, timezone

import pandas as pd

from config import TEHRAN
from management_view import management_candidates, _fresh, _stamp, _true, _number

CHECKS = {
    'all': 'همه شروط خرید فعلی',
    'level_one': 'تأیید سطح ۱',
    'daily': 'تداوم چندروزه',
    'same_time': 'حجم هم‌ساعت',
    'entry': 'کیفیت ورود',
    'accumulation': 'شواهد انباشت',
    'breakout': 'شکست روزانه',
    'lifecycle': 'سیگنال جاری',
}
COLUMNS = {'symbol': 'نماد', 'sector_name': 'صنعت',
           **{f'check.{key}': label for key, label in CHECKS.items()}}
YES = '✓ تأیید'
RECORDED_YES = '◷ تأیید ثبت‌شده'
UNKNOWN = 'داده ناکافی'
NO = 'تأیید نشد'
INVALID = 'نامعتبر'
PATTERNS = {
    'accumulation_candidate': '◐ انباشت احتمالی',
    'near_breakout': '◐ نزدیک شکست',
    'breakout_observed': '◐ شکست اولیه',
    'breakout_confirmed': '✓ شکست روزانه',
    'breakout_retest': '◐ بازآزمایی',
}


def _label(value):
    if value in {'invalid', 'invalid_snapshot', 'invalid_values'}:return INVALID
    if value in {'not_confirmed', 'mixed', 'weak_volume', 'no_pattern'}:return NO
    if value == 'caution':return 'احتیاط'
    if value == 'blocked':return 'مانع ورود'
    if value in {'warming_up', 'observing', 'insufficient_history'}:return 'در حال تکمیل'
    if value == 'stale':return 'کهنه'
    return UNKNOWN


def condition_overview(stocks, states, status, settings, *, now=None, mode='current', include_unmatched=False):
    """Show a symbol once when ANY independent evidence group is supported.

    Current mode considers only the latest fresh live batch. Stored mode reads
    the latest DB observation independently of engine/session health, evaluates
    components at that observation and never grants current buy/lifecycle flags.
    Accumulation watch states
    are explicitly provisional, and are never substituted for a daily break.
    Missing evidence is unknown, not an observed rejection. No historical study
    is used as a current overlay and no new score/threshold is introduced.
    """
    now = now or datetime.now(timezone.utc)
    if mode not in {'current', 'stored'}:raise ValueError('Unknown overview mode')
    strict = management_candidates(stocks, states, status, settings, now=now)
    counts = {key: 0 for key in CHECKS}
    result = dict(rows=pd.DataFrame(), counts=counts, mode=mode, source=status.get('source','unknown'),
                  current_blocker=strict['blocker'], observed_at=None,
                  blocker=strict['blocker'] if mode=='current' else None)
    if result['blocker']:return result
    records = stocks.to_dict('records')
    stamps = [_stamp(row.get('timestamp')) for row in records]
    newest = max((stamp for stamp in stamps if stamp is not None), default=None)
    result['observed_at']=newest
    if newest is None:
        result['blocker']='هنوز snapshot دارای زمان معتبر در پایگاه ذخیره نشده است.'
        return result
    if mode=='stored' and (newest-now).total_seconds()>settings.max_source_skew_seconds:
        result['blocker']='زمان آخرین snapshot از ساعت فعلی جلوتر است؛ ابتدا ساعت دستگاه و زمان داده را بررسی کنید.'
        return result
    reference = now if mode=='current' else newest.to_pydatetime()
    day = reference.astimezone(TEHRAN).date().isoformat()
    full_codes = (set(strict['rows']['inscode'].astype(str))
                  if mode=='current' and not strict['rows'].empty else set())
    latest = {}
    for state in states:
        code = str(state.get('inscode', ''))
        identifier = state.get('signal_id')
        if not _number(identifier) or identifier <= 0:continue
        if code not in latest or identifier > latest[code]['signal_id']:latest[code] = state
    rows = [];seen = set()
    for row, stamp in zip(records, stamps):
        code = str(row.get('inscode', ''))
        if not code or code in seen or stamp != newest:continue
        if mode=='current' and (stamp != _stamp(status.get('last_snapshot')) or not _fresh(stamp, now, settings)):continue
        seen.add(code)
        flags = {key: False for key in CHECKS}
        labels = {key: UNKNOWN for key in CHECKS}
        valid = row.get('quality') == 'ok'
        symbol_fresh = _fresh(row.get('entry.asof'), reference, settings)
        flags['all'] = code in full_codes
        labels['all'] = ('فقط در نمای زنده' if mode=='stored' else YES if flags['all'] else 'کامل نیست')

        level = row.get('level_one_confirmation')
        flags['level_one'] = valid and symbol_fresh and level == 'confirmed'
        labels['level_one'] = YES if flags['level_one'] else _label(level)
        if level == 'confirmed' and not flags['level_one']:labels['level_one'] = 'غیرجاری / نامعتبر'

        daily = row.get('daily.multiday_confirmation')
        daily_valid = (row.get('daily.asof') == day and row.get('daily.price_status') == 'ready'
                       and row.get('daily.flow_status') in {'ready', 'partial'}
                       and row.get('daily.numeric_status') != 'invalid')
        flags['daily'] = daily_valid and daily == 'supported'
        labels['daily'] = YES if flags['daily'] else _label(daily)
        if daily == 'supported' and not daily_valid:labels['daily'] = 'غیرجاری / نامعتبر'

        same = row.get('same_time.same_time_confirmation')
        same_valid = (row.get('same_time.same_time_asof') == day
                      and row.get('same_time.same_time_status') == 'ready'
                      and row.get('same_time.same_time_clock_basis') == 'symbol_source')
        flags['same_time'] = symbol_fresh and same_valid and same == 'supported'
        labels['same_time'] = YES if flags['same_time'] else _label(same)
        if same == 'supported' and not flags['same_time']:labels['same_time'] = 'غیرجاری / نامعتبر'

        entry = row.get('entry.status');score = row.get('entry.entry_score')
        flags['entry'] = (valid and symbol_fresh and entry == 'ready'
                          and _true(row.get('entry.limits_passed')) and row.get('entry.coverage_weight') == 100
                          and _number(score) and 0 <= score <= 100)
        labels['entry'] = YES if flags['entry'] else _label(entry)

        pattern = row.get('accumulation.state')
        pattern_valid = (valid and row.get('accumulation.status') == 'ready'
                         and row.get('accumulation.scope') not in {'historical_only_no_live_entry', 'historical_only'}
                         and row.get('accumulation.history_asof') == day
                         and _fresh(row.get('accumulation.asof'), reference, settings))
        pattern_supported = (pattern_valid and pattern in PATTERNS
            and (pattern in {'accumulation_candidate', 'near_breakout'}
                 or pattern == 'breakout_observed' and row.get('accumulation.confirmation') == 'live_provisional'
                 or pattern in {'breakout_confirmed', 'breakout_retest'}
                    and row.get('accumulation.confirmation') == 'completed_daily_close_and_last'))
        flags['accumulation'] = pattern_supported
        flags['breakout'] = (pattern_valid and pattern == 'breakout_confirmed'
                             and row.get('accumulation.confirmation') == 'completed_daily_close_and_last')
        labels['accumulation'] = PATTERNS[pattern] if flags['accumulation'] else _label(row.get('accumulation.status'))
        labels['breakout'] = YES if flags['breakout'] else UNKNOWN
        if pattern_valid and pattern in {'no_pattern', 'accumulation_candidate', 'near_breakout'}:
            labels['breakout'] = 'هنوز شکست ندارد'
            if pattern == 'no_pattern':labels['accumulation'] = NO
        elif pattern_valid and pattern == 'breakout_observed':labels['breakout'] = '◐ فقط اولیه'
        elif pattern_valid and pattern == 'breakout_retest':labels['breakout'] = '◐ بازآزمایی'
        elif pattern_valid and pattern in {'breakout_failed', 'failed_attempt', 'range_broken_down'}:
            labels['accumulation'] = 'شکست ناموفق';labels['breakout'] = 'شکست ناموفق'
        elif pattern_valid and pattern == 'breakout_under_pressure':
            labels['accumulation'] = 'فشار عرضه';labels['breakout'] = 'فشار عرضه'
        elif pattern_valid and pattern == 'post_breakout':
            labels['accumulation'] = 'دوره پیگیری تمام شده';labels['breakout'] = 'فقط تاریخی'

        state = latest.get(code, {})
        aligned = (valid and symbol_fresh and state.get('source') == 'live' and state.get('trading_day') == day
                   and _stamp(state.get('last_observed_at')) == stamp
                   and _fresh(state.get('timestamp'), reference, settings))
        flags['lifecycle'] = (mode=='current' and aligned and state.get('state') == 'confirmed'
                              and state.get('level_one_confirmation') == 'confirmed')
        labels['lifecycle'] = YES if flags['lifecycle'] else {
            'initial': 'نامزد اولیه', 'weakened': 'تضعیف‌شده',
            'invalidated': 'باطل‌شده', 'expired': 'منقضی‌شده',
        }.get(state.get('state'), 'فاقد سیگنال جاری' if not state else 'غیرجاری / نامعتبر')

        if mode=='stored':
            if state.get('state')=='confirmed':
                labels['lifecycle']='ثبت قبلی؛ نه تأیید جاری'
            for key in CHECKS:
                if flags[key]:
                    labels[key]=(RECORDED_YES if labels[key].startswith('✓')
                                 else labels[key].replace('◐','◷',1)+' (ثبت‌شده)')
            # Source is never fabricated from an arbitrary DB file/status.
            if result['source'] not in {'live','demo'}:
                flags={key:False for key in CHECKS}
                labels={key:'منبع نامشخص' for key in CHECKS}
        if not include_unmatched and not any(flags.values()):continue
        visible = dict(row)
        for key in CHECKS:
            visible['has.' + key] = bool(flags[key])
            visible['check.' + key] = labels[key]
            counts[key] += int(flags[key])
        rows.append(visible)
    if rows:
        result['rows'] = pd.DataFrame(rows).sort_values(
            ['has.all', 'has.breakout', 'has.level_one', 'symbol', 'inscode'],
            ascending=[False, False, False, True, True], kind='stable')
    return result
