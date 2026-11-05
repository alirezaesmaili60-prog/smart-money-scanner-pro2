"""Conservative signal lifecycle rules over *observed* evidence, not trade execution.

Original candidate snapshots remain immutable. Invalid/missing data is a loss of
confidence, not proof of selling. An observed invalidation is terminal for that
candidate; a subsequent second-wave candidate has its own lifecycle.
"""
from datetime import datetime
import json
import math

TERMINAL = {'invalidated', 'expired'}


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def evidence(metric, *, source='unknown', rules_version=None):
    values = {name: getattr(metric, name, None) for name in (
        'last_price', 'buyer_power', 'per_capita_buy', 'volume_ratio', 'net_real_inflow',
        'net_real_volume', 'inflow_5m', 'inflow_10m', 'queue_status', 'quality', 'eligible',
        'reason', 'level_one_confirmation', 'level_one_reasons', 'essential_json',
        'daily_context_json', 'same_time_json', 'entry_quality_json', 'accumulation_json')}
    for key, value in values.items():
        if isinstance(value, float) and not math.isfinite(value):
            values[key] = None
    values['source'] = source
    if rules_version is not None:values['rules_version']=rules_version
    return json.dumps(values, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def initial_state(metric):
    if (getattr(metric, 'eligible', False) and getattr(metric, 'quality', None) == 'ok'
            and getattr(metric, 'level_one_confirmation', None) == 'confirmed'):
        return 'confirmed', 'initial_conditions_and_level_one_confirmed'
    return 'initial', 'initial_candidate;level_one_not_confirmed'


def decide_state(current, metric):
    """Return current-evidence state/reason without reviving terminal candidates."""
    state = current['state']
    if state in TERMINAL:
        return state, current['reason']
    if getattr(metric, 'quality', None) != 'ok':
        return 'weakened', 'data_unavailable:quality_not_verified'
    if getattr(metric, 'queue_status', None) == 'locked':
        return 'invalidated', 'observed_locked_buy_queue'
    flow5 = getattr(metric, 'inflow_5m', None)
    daily = getattr(metric, 'net_real_inflow', None)
    if finite(flow5) and flow5 < 0:
        return 'invalidated', 'observed_negative_5m_inflow'
    if finite(daily) and daily <= 0:
        return 'invalidated', 'observed_nonpositive_daily_inflow'
    eligible = bool(getattr(metric, 'eligible', False))
    confirmed = getattr(metric, 'level_one_confirmation', None) == 'confirmed'
    if eligible and confirmed:
        return 'confirmed', 'current_conditions_and_level_one_confirmed'
    if not eligible:
        return 'weakened', 'initial_conditions_no_longer_pass:' + str(getattr(metric, 'reason', '') or 'unspecified')
    if state in {'confirmed', 'weakened'}:
        return 'weakened', 'level_one_no_longer_confirmed:' + str(getattr(metric, 'level_one_confirmation', None) or 'unavailable')
    return 'initial', 'awaiting_level_one_confirmation'


def event_type(previous_state, state):
    if state == 'confirmed' and previous_state != 'confirmed':
        return 'upgrade'
    if state == 'invalidated':
        return 'invalidation'
    if state == 'expired':
        return 'expiration'
    return 'downgrade'
