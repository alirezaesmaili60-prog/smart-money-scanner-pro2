"""Archived comparison survives closed/stopped sessions without live buy flags."""
from copy import deepcopy
from datetime import timedelta

import pandas as pd
import pytest

from condition_view import CHECKS, NO, RECORDED_YES, UNKNOWN, condition_overview
from config import Settings
from management_view import management_candidates
from test_condition_view import daily, pattern, same_time, sparse
from test_management_view import AT, row, state, status


def stored(rows=None, states=None, engine=None, *, now=None, include_unmatched=False):
    return condition_overview(pd.DataFrame([row()] if rows is None else rows),
        [] if states is None else states, status() if engine is None else engine,
        Settings(), now=now or AT+timedelta(hours=3), mode='stored',
        include_unmatched=include_unmatched)


@pytest.mark.parametrize('changes', [
    {'state':'outside_hours'}, {'state':'stopped'},
    {'state':'error','error':'poll failed'}, {'last_snapshot':None},
    {'last_snapshot':(AT-timedelta(days=1)).isoformat()},
])
def test_stored_comparison_reads_db_observation_without_healthy_engine(changes):
    engine=status();engine.update(changes)
    result=stored(engine=engine)
    assert result['blocker'] is None and result['mode']=='stored'
    assert result['current_blocker']
    assert result['observed_at']==AT and result['source']=='live'
    assert list(result['rows']['inscode'])==['1']
    shown=result['rows'].iloc[0]
    assert shown['has.entry'] and shown['check.entry']==RECORDED_YES
    assert shown['has.level_one'] and shown['check.level_one']==RECORDED_YES
    assert not shown['has.all'] and not shown['has.lifecycle']
    assert result['counts']['all']==0 and result['counts']['lifecycle']==0


def test_stored_components_use_observed_tehran_day_on_weekend_not_wall_clock_day():
    current=row(**{**daily(),**same_time(),
        **pattern('breakout_confirmed','completed_daily_close_and_last')})
    # Friday is outside the configured Saturday-Wednesday session, and two days
    # after this recorded Wednesday observation.
    result=stored([current],[state()],now=AT+timedelta(days=2))
    shown=result['rows'].iloc[0]
    assert result['observed_at']==AT and result['current_blocker']
    for key in ('level_one','daily','same_time','entry','accumulation','breakout'):
        assert shown['has.'+key] and shown['check.'+key]==RECORDED_YES
    assert not shown['has.all'] and not shown['has.lifecycle']
    assert shown['check.lifecycle']=='ثبت قبلی؛ نه تأیید جاری'
    assert not any(str(shown['check.'+key]).startswith('✓') for key in CHECKS)


def test_stored_mode_never_grants_live_flags_even_when_engine_and_clock_are_current():
    result=stored(states=[state()],now=AT)
    shown=result['rows'].iloc[0]
    assert result['current_blocker'] is None  # Original current gate could pass.
    assert shown['has.entry'] and shown['has.level_one']
    assert not shown['has.all'] and not shown['has.lifecycle']
    assert shown['check.all']=='فقط در نمای زنده'


@pytest.mark.parametrize('kind,confirmation', [
    ('accumulation_candidate','none'), ('near_breakout','none'),
    ('breakout_observed','live_provisional'),
    ('breakout_retest','completed_daily_close_and_last'),
])
def test_stored_watch_stages_stay_explicitly_recorded_and_not_daily_break(kind,confirmation):
    result=stored([sparse(**pattern(kind,confirmation))])
    shown=result['rows'].iloc[0]
    assert shown['has.accumulation'] and not shown['has.breakout']
    assert shown['check.accumulation'].startswith('◷')
    assert 'ثبت‌شده' in shown['check.accumulation']
    assert not shown['check.breakout'].startswith('✓')


@pytest.mark.parametrize('source', ['live','demo'])
def test_stored_source_is_preserved_and_never_relabelled_live(source):
    engine=status();engine.update(source=source,state='stopped')
    result=stored(engine=engine)
    assert result['source']==source
    assert result['rows'].iloc[0]['check.entry']==RECORDED_YES
    assert not result['rows'].iloc[0]['has.all']


@pytest.mark.parametrize('source', [None,'unknown','external'])
def test_unknown_source_can_show_rows_but_cannot_grant_any_confirmations(source):
    engine=status();engine.update(source=source,state='stopped')
    assert stored(engine=engine)['rows'].empty
    result=stored(engine=engine,include_unmatched=True)
    shown=result['rows'].iloc[0]
    assert result['source']==source
    assert not any(shown['has.'+key] for key in CHECKS)
    assert all(shown['check.'+key]=='منبع نامشخص' for key in CHECKS)


def test_no_positive_data_can_display_all_latest_rows_without_counterfeit_evidence():
    rows=[sparse('1'),sparse('2',level_one_confirmation='not_confirmed'),
          sparse('3',**{'entry.status':'invalid'})]
    assert stored(rows)['rows'].empty
    result=stored(rows,include_unmatched=True)
    assert set(result['rows']['inscode'])=={'1','2','3'}
    assert not any(result['counts'].values())
    assert not result['rows'][['has.'+key for key in CHECKS]].to_numpy().any()
    first=result['rows'].loc[result['rows']['inscode']=='1'].iloc[0]
    second=result['rows'].loc[result['rows']['inscode']=='2'].iloc[0]
    assert first['check.level_one']==UNKNOWN
    assert second['check.level_one']==NO


def test_all_rows_still_means_latest_complete_batch_without_duplicates_or_old_fallback():
    rows=[row('1',timestamp=AT-timedelta(seconds=30)),sparse('1'),sparse('2'),sparse('2')]
    result=stored(rows,include_unmatched=True)
    assert set(result['rows']['inscode'])=={'1','2'} and len(result['rows'])==2
    assert not any(result['counts'].values())
    assert result['rows']['timestamp'].eq(AT).all()


@pytest.mark.parametrize('offset', [-91,16])
def test_symbol_clock_invalid_at_recording_cannot_be_rescued_by_archival_mode(offset):
    current=row(**{'entry.asof':(AT+timedelta(seconds=offset)).isoformat()})
    result=stored([current],include_unmatched=True)
    shown=result['rows'].iloc[0]
    assert not shown['has.entry'] and not shown['has.level_one'] and not shown['has.same_time']
    assert not any(shown['has.'+key] for key in CHECKS)


def test_future_db_batch_is_rejected_even_if_status_is_missing_or_unrelated():
    future=AT+timedelta(seconds=16)
    current=row(timestamp=future,**{'entry.asof':future.isoformat()})
    engine=status();engine.update(state='stopped',last_snapshot=None)
    result=stored([current],engine=engine,now=AT,include_unmatched=True)
    assert result['blocker'] and result['rows'].empty
    assert not any(result['counts'].values())


@pytest.mark.parametrize('changes', [
    {'accumulation.scope':'historical_only_no_live_entry'},
    {'accumulation.scope':'historical_only'},
    {'accumulation.asof':(AT-timedelta(seconds=91)).isoformat()},
    {'accumulation.asof':(AT+timedelta(seconds=16)).isoformat()},
    {'accumulation.history_asof':(AT-timedelta(days=1)).date().isoformat()},
])
def test_standalone_historical_or_invalid_overlay_is_not_archived_as_valid_live_evidence(changes):
    current=sparse(**pattern('breakout_confirmed','completed_daily_close_and_last',**changes))
    result=stored([current],include_unmatched=True)
    shown=result['rows'].iloc[0]
    assert not shown['has.accumulation'] and not shown['has.breakout']


@pytest.mark.parametrize('terminal', ['invalidated','expired'])
@pytest.mark.parametrize('reverse', [False,True])
def test_stored_lifecycle_preserves_terminal_new_wave_and_cannot_revive_old_confirmation(terminal,reverse):
    states=[state(signal_id=1),state(signal_id=2,state=terminal,timestamp=AT+timedelta(hours=2))]
    if reverse:states.reverse()
    result=stored(states=states)
    shown=result['rows'].iloc[0]
    assert shown['check.lifecycle']=={'invalidated':'باطل‌شده','expired':'منقضی‌شده'}[terminal]
    assert not shown['has.lifecycle'] and not shown['has.all']


def test_stored_mode_does_not_mutate_input_or_original_current_buy_result():
    frame=pd.DataFrame([row()]);states=[state()];engine=status()
    before=frame.copy(deep=True);before_states=deepcopy(states);before_engine=deepcopy(engine)
    strict=management_candidates(frame,states,engine,Settings(),now=AT)
    archive=condition_overview(frame,states,engine,Settings(),now=AT,mode='stored')
    after=management_candidates(frame,states,engine,Settings(),now=AT)
    pd.testing.assert_frame_equal(strict['rows'],after['rows'])
    pd.testing.assert_frame_equal(frame,before)
    assert states==before_states and engine==before_engine
    assert not archive['rows']['has.all'].any()
    assert list(after['rows']['inscode'])==['1']


def test_current_mode_still_blocks_closed_session_and_unsupported_modes_are_rejected():
    frame=pd.DataFrame([row()]);engine=status();engine['state']='outside_hours'
    current=condition_overview(frame,[state()],engine,Settings(),now=AT+timedelta(hours=3))
    assert current['mode']=='current' and current['blocker'] and current['rows'].empty
    with pytest.raises(ValueError):
        condition_overview(frame,[],engine,Settings(),now=AT,mode='fabricated')
