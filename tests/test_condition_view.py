"""Pure regressions for independent evidence; no network, scoring or writes."""
from copy import deepcopy
from datetime import timedelta

import pandas as pd
import pytest

from condition_view import CHECKS, NO, UNKNOWN, YES, condition_overview
from config import Settings
from management_view import management_candidates
from test_management_view import AT, row, state, status


def sparse(code='1', **changes):
    values=row(code, eligible=0, level_one_confirmation='insufficient_data', **{
        'entry.status':'unavailable', 'entry.limits_passed':None,
        'entry.coverage_weight':0, 'entry.entry_score':None,
    })
    values.update(changes)
    return values


def daily(**changes):
    return dict({'daily.multiday_confirmation':'supported', 'daily.asof':AT.date().isoformat(),
                 'daily.price_status':'ready', 'daily.flow_status':'ready',
                 'daily.numeric_status':'ok'}, **changes)


def same_time(**changes):
    return dict({'same_time.same_time_confirmation':'supported',
                 'same_time.same_time_asof':AT.date().isoformat(),
                 'same_time.same_time_status':'ready',
                 'same_time.same_time_clock_basis':'symbol_source'}, **changes)


def pattern(kind='accumulation_candidate', confirmation='none', **changes):
    return dict({'accumulation.state':kind, 'accumulation.status':'ready',
                 'accumulation.history_asof':AT.date().isoformat(),
                 'accumulation.asof':AT.isoformat(),
                 'accumulation.confirmation':confirmation}, **changes)


def overview(rows=None, states=None, engine=None, now=AT):
    return condition_overview(pd.DataFrame(rows if rows is not None else [sparse()]),
                              states or [], engine or status(), Settings(), now=now)


def checked(record):
    return {key for key in CHECKS if record['has.'+key]}


@pytest.mark.parametrize('changes,states,expected', [
    ({'entry.status':'ready','entry.limits_passed':True,
      'entry.coverage_weight':100,'entry.entry_score':20.}, [], {'entry'}),
    ({'level_one_confirmation':'confirmed'}, [], {'level_one'}),
    (daily(), [], {'daily'}),
    (same_time(), [], {'same_time'}),
    (pattern(), [], {'accumulation'}),
    (pattern('breakout_confirmed','completed_daily_close_and_last'), [], {'accumulation','breakout'}),
    ({}, [state()], {'lifecycle'}),
])
def test_each_evidence_group_admits_a_symbol_without_other_confirmations(changes,states,expected):
    original=sparse(**changes)
    result=overview([original],states)
    assert result['blocker'] is None
    assert list(result['rows']['inscode'])==['1']
    assert checked(result['rows'].iloc[0])==expected
    assert result['counts']=={key:int(key in expected) for key in CHECKS}
    assert not bool(result['rows'].iloc[0]['has.all'])
    # A lone independent positive cannot silently become an original buy candidate.
    strict=management_candidates(pd.DataFrame([original]),states,status(),Settings(),now=AT)
    assert strict['rows'].empty


def test_union_is_unique_and_preserves_exact_strict_membership_and_inputs():
    complete=row('1')
    entry_only=sparse('2',**{'entry.status':'ready','entry.limits_passed':True,
        'entry.coverage_weight':100,'entry.entry_score':90.})
    no_evidence=sparse('3')
    frame=pd.DataFrame([entry_only,complete,no_evidence,complete])
    states=[state('1')]
    before_frame=frame.copy(deep=True);before_states=deepcopy(states)
    strict_before=management_candidates(frame,states,status(),Settings(),now=AT)
    result=condition_overview(frame,states,status(),Settings(),now=AT)
    strict_after=management_candidates(frame,states,status(),Settings(),now=AT)
    assert list(result['rows']['inscode'])==['1','2']
    assert set(result['rows'].loc[result['rows']['has.all'],'inscode'])==set(strict_before['rows']['inscode'])
    assert result['counts']['all']==1 and result['counts']['entry']==2
    pd.testing.assert_frame_equal(strict_before['rows'],strict_after['rows'])
    pd.testing.assert_frame_equal(frame,before_frame)
    assert states==before_states


def test_unknown_rejected_and_provisional_cells_remain_distinct():
    current=sparse(level_one_confirmation='confirmed', **{
        'same_time.same_time_confirmation':'weak_volume',
        'entry.status':'caution','accumulation.status':'invalid',
    })
    result=overview([current],[state(state='invalidated')])
    shown=result['rows'].iloc[0]
    assert shown['check.level_one']==YES
    assert shown['check.daily']==UNKNOWN
    assert shown['check.same_time']==NO
    assert shown['check.entry']=='احتیاط'
    assert shown['check.accumulation']=='نامعتبر'
    assert shown['check.lifecycle']=='باطل‌شده'
    assert checked(shown)=={'level_one'}


def test_known_absence_of_accumulation_is_not_reported_as_missing_data():
    current=sparse(level_one_confirmation='confirmed',**pattern('no_pattern'))
    shown=overview([current])['rows'].iloc[0]
    assert shown['check.accumulation']==NO
    assert not shown['has.accumulation']


@pytest.mark.parametrize('kind,confirmation,expected_text', [
    ('accumulation_candidate','none','◐ انباشت احتمالی'),
    ('near_breakout','none','◐ نزدیک شکست'),
    ('breakout_observed','live_provisional','◐ شکست اولیه'),
    ('breakout_retest','completed_daily_close_and_last','◐ بازآزمایی'),
])
def test_watch_states_are_present_but_never_marked_as_daily_break(kind,confirmation,expected_text):
    shown=overview([sparse(**pattern(kind,confirmation))])['rows'].iloc[0]
    assert checked(shown)=={'accumulation'}
    assert shown['check.accumulation']==expected_text
    assert not shown['check.breakout'].startswith('✓')


@pytest.mark.parametrize('kind', ['breakout_confirmed','breakout_observed','breakout_retest'])
def test_wrong_confirmation_cannot_create_accumulation_or_daily_break(kind):
    result=overview([sparse(**pattern(kind,'historical_analysis_only'))])
    assert result['rows'].empty
    assert result['counts']['breakout']==0 and result['counts']['accumulation']==0


@pytest.mark.parametrize('changes', [
    {'accumulation.scope':'historical_only_no_live_entry'},
    {'accumulation.scope':'historical_only'},
    {'accumulation.asof':(AT-timedelta(seconds=91)).isoformat()},
    {'accumulation.asof':(AT+timedelta(seconds=16)).isoformat()},
    {'accumulation.history_asof':(AT-timedelta(days=1)).date().isoformat()},
    {'accumulation.status':'invalid'},
])
def test_historical_stale_future_or_invalid_pattern_never_supplies_current_evidence(changes):
    current=sparse(**pattern('breakout_confirmed','completed_daily_close_and_last',**changes))
    assert overview([current])['rows'].empty


@pytest.mark.parametrize('changes', [
    {'daily.asof':(AT-timedelta(days=1)).date().isoformat()},
    {'daily.price_status':'stale'},
    {'daily.numeric_status':'invalid'},
    {'daily.flow_status':'unavailable'},
])
def test_daily_support_requires_valid_prior_session_context(changes):
    assert overview([sparse(**daily(**changes))])['rows'].empty


@pytest.mark.parametrize('changes', [
    {'same_time.same_time_asof':(AT-timedelta(days=1)).date().isoformat()},
    {'same_time.same_time_status':'approximate_clock'},
    {'same_time.same_time_clock_basis':'snapshot_fallback'},
    {'entry.asof':(AT-timedelta(seconds=91)).isoformat()},
])
def test_same_hour_requires_exact_current_context(changes):
    assert overview([sparse(**same_time(**changes))])['rows'].empty


@pytest.mark.parametrize('engine_changes', [
    {'source':'demo'}, {'source':'unknown'}, {'state':'error'}, {'state':'stopped'},
    {'state':'outside_hours'}, {'error':'poll failed'}, {'last_snapshot':None},
    {'last_snapshot':(AT-timedelta(seconds=91)).isoformat()},
    {'last_snapshot':(AT+timedelta(seconds=16)).isoformat()},
])
def test_noncurrent_source_or_engine_cannot_display_current_union(engine_changes):
    engine=status();engine.update(engine_changes)
    result=overview([row()],[state()],engine)
    assert result['blocker'] and result['rows'].empty
    assert not any(result['counts'].values())


def test_closed_session_and_batch_mismatch_block_even_a_full_stored_candidate():
    later=AT+timedelta(hours=3)
    current=row(timestamp=later,**{'entry.asof':later.isoformat()})
    engine=status();engine['last_snapshot']=later.isoformat()
    result=overview([current],[state(timestamp=later,last_observed_at=later)],engine,now=later)
    assert result['blocker'] and result['rows'].empty
    assert overview([row(timestamp=AT-timedelta(seconds=1))],[state()])['rows'].empty


def test_old_batches_never_fill_newer_failures_and_duplicate_symbols_are_removed():
    entry={'entry.status':'ready','entry.limits_passed':True,
           'entry.coverage_weight':100,'entry.entry_score':90.}
    old=sparse('1',timestamp=AT-timedelta(seconds=30),**entry)
    newest=sparse('1')
    current=sparse('2',**entry)
    result=overview([old,newest,current,current])
    assert list(result['rows']['inscode'])==['2']
    assert result['counts']['entry']==1


@pytest.mark.parametrize('reverse',[False,True])
def test_new_terminal_wave_never_revives_older_confirmed_lifecycle(reverse):
    states=[state(signal_id=1,timestamp=AT+timedelta(seconds=5)),
            state(signal_id=2,state='invalidated')]
    if reverse:states.reverse()
    assert overview([sparse()],states)['rows'].empty
    result=overview([sparse(level_one_confirmation='confirmed')],states)
    assert result['rows'].iloc[0]['check.lifecycle']=='باطل‌شده'
    assert not result['rows'].iloc[0]['has.lifecycle']


@pytest.mark.parametrize('changes', [
    {'source':'demo'}, {'last_observed_at':AT-timedelta(seconds=1)},
    {'timestamp':AT+timedelta(seconds=16)}, {'trading_day':'2026-11-03'},
    {'level_one_confirmation':'unavailable'},
])
def test_lifecycle_alone_needs_the_exact_fresh_live_observation(changes):
    assert overview([sparse()],[state(**changes)])['rows'].empty


@pytest.mark.parametrize('asof', [
    (AT-timedelta(seconds=91)).isoformat(),
    (AT+timedelta(seconds=16)).isoformat(),
    None,
])
def test_lifecycle_current_confirmation_cannot_hide_a_stale_or_unknown_symbol_clock(asof):
    assert overview([sparse(**{'entry.asof':asof})],[state()])['rows'].empty
