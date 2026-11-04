"""Entirely local synthetic studies; no API acquisition or inferred fills."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime,timedelta,timezone
import json
import sqlite3

import pytest

from config import Settings,TEHRAN
from evaluation_report import build_report,from_database,main

UTC=timezone.utc
AT=datetime(2026,11,2,6,tzinfo=UTC)  # 09:30 Tehran, Monday
CLOSE=datetime(2026,11,2,9,tzinfo=UTC)


def signal(confirmed=False):
    return dict(id=1,inscode='1',symbol='نمونه',sector_code='27',timestamp=AT.isoformat(),
                trigger_price=9999,decision_timestamp=AT.isoformat(),level_one_confirmation='confirmed' if confirmed else 'insufficient_data',source='live')


def quote(at,price=100,**kwargs):
    return dict(inscode='1',timestamp=at.isoformat(),last_price=price,quality='ok',queue_status='clear',**kwargs)


def daily(day,price=110,previous=100):
    return dict(inscode='1',trading_date=day.isoformat(),last_price=price,close_price=price,
                previous_close=previous,volume=100,trade_count=5,source='tsetmc_daily_api')


def cell(report,cohort='initial',horizon='EOD'):
    return next(row for row in report['results'] if row['cohort']==cohort and row['horizon']==horizon)


def eod_report(signals=None,rows=None,**kwargs):
    return build_report(signals or [signal()],rows or [quote(AT,1),quote(AT+timedelta(seconds=30),100),quote(CLOSE-timedelta(seconds=30),110)],
                        as_of=CLOSE+timedelta(minutes=1),**kwargs)


def test_entry_strictly_after_event_and_costs_are_nonzero_explicit_assumptions():
    result=eod_report()
    row=cell(result)
    assert row['status']=='evaluated'
    assert row['entry_observed_price_rials']==100
    assert row['entry_price_rials']>100
    assert row['gross_return_percent']==pytest.approx(10)
    assert row['net_return_percent']<10
    assert result['protocol']['costs_source']=='illustrative_assumptions_not_official_rates'
    assert row['max_observed_adverse_return_percent'] is None  # path gap never fabricatesMAE
    assert row['path_coverage']=='intraday_gaps'


def test_frozen_issue_cohort_and_upgrade_are_not_backdated_or_reselected():
    original=signal()
    upgrade_at=AT+timedelta(minutes=2)
    event=dict(id=1,signal_id=1,timestamp=upgrade_at.isoformat(),state='confirmed',previous_state='initial',
               event_type='upgrade',level_one_confirmation='confirmed',source='live')
    rows=[quote(AT+timedelta(seconds=30),100),quote(upgrade_at+timedelta(seconds=30),200),quote(CLOSE,220)]
    report=eod_report(rows=rows,events=[event])
    assert report['cohorts']==dict(initial=1,confirmed_at_issue=0,confirmed_upgrade=1)
    assert cell(report,'confirmed_upgrade')['entry_observed_price_rials']==200
    assert cell(report)['entry_observed_price_rials']==100
    assert cell(report,'confirmed_upgrade')['gross_return_percent']==pytest.approx(10)
    before=build_report([original],rows,events=[event],as_of=upgrade_at-timedelta(seconds=1))
    assert before['cohorts']['confirmed_upgrade']==0
    assert before['coverage']['ignored_events']['future_upgrades']==1
    assert cell(before)['status']=='pending'
    # Original signal remains immutable and was never reclassified at its oldtimestamp.
    assert original['level_one_confirmation']=='insufficient_data'


def test_created_confirmed_and_reconfirmations_do_not_duplicate_upgrade_cohort():
    event=dict(id=1,signal_id=1,timestamp=(AT+timedelta(minutes=1)).isoformat(),state='confirmed',
               previous_state=None,event_type='created')
    report=eod_report(signals=[signal(True)],events=[event])
    assert report['cohorts']['confirmed_at_issue']==1 and report['cohorts']['confirmed_upgrade']==0
    first=dict(event,previous_state='initial',event_type='upgrade')
    second=dict(first,id=2,timestamp=(AT+timedelta(minutes=2)).isoformat())
    report=eod_report(events=[first,second])
    assert report['cohorts']['confirmed_upgrade']==1
    assert report['coverage']['ignored_events']['later_reconfirmations']==1


def test_eod_requires_completed_close_window_and_next_observation_must_be_valid():
    rows=[quote(AT+timedelta(seconds=30)),quote(CLOSE-timedelta(seconds=100))]
    assert cell(eod_report(rows=rows))['reason']=='missing_close_window_observation'
    assert cell(build_report([signal()],rows,as_of=CLOSE-timedelta(seconds=1)))['status']=='pending'
    bad=dict(rows[0],queue_status='locked')
    assert cell(eod_report(rows=[bad,quote(AT+timedelta(seconds=60)),quote(CLOSE)]))['reason']=='entry_queue_or_orderbook_unknown'


def test_complete_observed_path_has_sampled_excursions_and_sector_summary():
    at=CLOSE-timedelta(minutes=2)
    s=dict(signal(),timestamp=at.isoformat(),decision_timestamp=at.isoformat())
    rows=[quote(at+timedelta(seconds=30),100),quote(at+timedelta(seconds=60),90),
          quote(at+timedelta(seconds=90),120),quote(CLOSE,110)]
    report=eod_report(signals=[s],rows=rows)
    row=cell(report)
    assert row['max_observed_favorable_return_percent']==pytest.approx(20)
    assert row['max_observed_adverse_return_percent']==pytest.approx(-10)
    assert row['path_coverage']=='covered_observed_quotes_not_ticks'
    assert any(s['sector_code']=='27' and s['evaluated']==1 for s in report['summaries'])


def test_completed_daily_horizons_and_reference_breaks_and_no_future_data():
    days=[AT.date()+timedelta(days=i) for i in range(6)]
    prices=[daily(day,100+i*10,100+max(0,i-1)*10) for i,day in enumerate(days)]
    rows=[quote(AT+timedelta(seconds=30)),quote(CLOSE)]
    report=build_report([signal()],rows,daily_prices=prices,as_of=CLOSE+timedelta(days=5,minutes=1))
    assert cell(report,horizon='1_session')['exit_observed_price_rials']==110
    assert cell(report,horizon='5_sessions')['exit_observed_price_rials']==150
    assert cell(report,horizon='3_sessions')['max_observed_favorable_return_percent'] is None
    prices[1]['previous_close']=50
    broken=build_report([signal()],rows,daily_prices=prices,as_of=CLOSE+timedelta(days=5,minutes=1))
    assert cell(broken,horizon='1_session')['reason']=='corporate_action_or_reference_break'
    pending=build_report([signal()],rows,daily_prices=prices,as_of=CLOSE-timedelta(seconds=1))
    assert pending['coverage']['daily_rows_ignored']['not_completed_as_of']==6
    assert cell(pending,horizon='1_session')['status']=='pending'


def test_invalid_daily_middle_row_is_not_silently_skipped_to_later_session():
    prices=[daily(AT.date(),100),daily(AT.date()+timedelta(days=1),0),daily(AT.date()+timedelta(days=2),120)]
    report=build_report([signal()],[quote(AT+timedelta(seconds=30))],daily_prices=prices,as_of=CLOSE+timedelta(days=2,minutes=1))
    assert cell(report,horizon='1_session')['reason']=='invalid_daily_row_in_horizon'


def test_source_isolation_unknown_and_demo_never_use_real_history():
    prices=[daily(AT.date(),100),daily(AT.date()+timedelta(days=1),110)]
    for source,reason in [('unknown','unknown_signal_history_provenance'),('demo','daily_signal_source_mismatch')]:
        report=build_report([dict(signal(),source=source)],[quote(AT+timedelta(seconds=30))],daily_prices=prices,as_of=CLOSE+timedelta(days=1))
        assert cell(report,horizon='1_session')['reason']==reason


def test_empty_cohort_null_returns_duplicate_observations_and_no_mutation():
    s=[signal()];rows=[quote(AT+timedelta(seconds=30)),quote(CLOSE)]
    frozen=deepcopy((s,rows))
    report=eod_report(signals=s,rows=rows)
    assert (s,rows)==frozen
    summary=next(r for r in report['summaries'] if r['cohort']=='confirmed_at_issue' and r['horizon']=='EOD')
    assert summary['events']==0 and summary['mean_net_return_percent'] is None
    with pytest.raises(ValueError,match='Duplicate'):eod_report(rows=[rows[0],rows[0]])
    json.dumps(report,allow_nan=False)


def test_from_database_readonly_and_cli_and_connection_closed(tmp_path,monkeypatch):
    path=tmp_path/'signals.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE buy_signals(id INTEGER, inscode TEXT, symbol TEXT, sector_code TEXT, timestamp TEXT, level_one_confirmation TEXT)')
        db.execute('INSERT INTO buy_signals VALUES(?,?,?,?,?,?)',(1,'1','نمونه','27',AT.isoformat(),'confirmed'))
        db.execute('CREATE TABLE stock_metric_logs(inscode TEXT,timestamp TEXT,last_price REAL,quality TEXT,queue_status TEXT)')
        db.executemany('INSERT INTO stock_metric_logs VALUES(?,?,?,?,?)',[('1',q['timestamp'],q['last_price'],'ok','clear') for q in [quote(AT+timedelta(seconds=30)),quote(CLOSE,110)]])
    original=path.read_bytes()
    connections=[];connect=sqlite3.connect
    def capture(*args,**kwargs):
        assert 'mode=ro' in args[0]
        db=connect(*args,**kwargs);connections.append(db);return db
    monkeypatch.setattr('evaluation_report.sqlite3.connect',capture)
    report=from_database(path,as_of=CLOSE+timedelta(minutes=1))
    assert report['cohorts']['confirmed_at_issue']==1
    assert path.read_bytes()==original
    for db in connections:
        with pytest.raises(sqlite3.ProgrammingError):db.execute('select1')
    output=tmp_path/'report.json'
    assert main(['--database',str(path),'--as-of',(CLOSE+timedelta(minutes=1)).isoformat(),'--output',str(output)])==0
    assert json.loads(output.read_text())['study']==report['study']
    with pytest.raises(ValueError):from_database(tmp_path/'missing.db')


@pytest.mark.parametrize('kwargs',[dict(buy_cost_bps=-1),dict(slippage_bps=float('nan')),dict(sell_cost_bps=10000),dict(max_gap_seconds=0)])
def test_invalid_costs_and_gap_rejected(kwargs):
    with pytest.raises(ValueError):eod_report(**kwargs)


def test_creation_decision_time_prevents_entry_before_actual_decision():
    source=signal(True)
    source.pop('decision_timestamp')
    decision=AT+timedelta(minutes=3)
    created=dict(id=1,signal_id=1,timestamp=decision.isoformat(),state='confirmed',previous_state=None,
                 event_type='created',source='live')
    rows=[quote(AT+timedelta(seconds=30),50),quote(decision+timedelta(seconds=30),100),quote(CLOSE,110)]
    report=eod_report(signals=[source],rows=rows,events=[created])
    row=cell(report)
    assert row['entry_observed_price_rials']==100
    assert row['event_at']==decision.isoformat()
    assert row['original_signal_at']==AT.isoformat()
    assert row['event_time_basis']=='creation_event'
    legacy=eod_report(signals=[source],rows=rows)
    assert cell(legacy)['reason']=='legacy_decision_time_unavailable'


def test_rule_version_mixing_is_reported_not_hidden():
    first=dict(signal(),rules_version='policy1')
    second=dict(signal(),id=2,rules_version='policy2')
    report=eod_report(signals=[first,second])
    assert report['protocol']['rule_version_counts']=={'policy1':1,'policy2':1}
    assert report['protocol']['rule_version_warnings']


def test_bad_creation_evidence_cannot_be_assumed_valid_from_state_label():
    event=dict(id=1,signal_id=1,timestamp=AT.isoformat(),event_type='created',state='confirmed',
               evidence_json=json.dumps(dict(quality='stale',eligible=True,queue_status='clear')))
    report=eod_report(events=[event])
    assert cell(report)['reason']=='unverified_event_evidence'


def test_known_inconsistent_zero_volume_middle_row_does_not_move_horizon():
    bad=dict(daily(AT.date()+timedelta(days=1)),volume=0,trade_count=1)
    prices=[daily(AT.date(),100),bad,daily(AT.date()+timedelta(days=2),120)]
    report=build_report([signal()],[quote(AT+timedelta(seconds=30))],daily_prices=prices,as_of=CLOSE+timedelta(days=2))
    assert cell(report,horizon='1_session')['reason']=='invalid_daily_row_in_horizon'


def test_upgrade_uses_policy_frozen_at_upgrade_not_original_policy():
    event=dict(id=1,signal_id=1,timestamp=(AT+timedelta(minutes=1)).isoformat(),event_type='upgrade',
               state='confirmed',previous_state='initial',source='live',evidence_json=json.dumps(
                   dict(rules_version='new-policy',quality='ok',eligible=True,queue_status='clear')))
    report=eod_report(signals=[dict(signal(),rules_version='old-policy')],events=[event])
    assert report['protocol']['cohort_rule_version_counts']['confirmed_upgrade']=={'new-policy':1}
    assert report['protocol']['cohort_rule_version_counts']['initial']=={'old-policy':1}
    assert report['protocol']['rule_version_warnings']


def test_future_creation_is_not_a_known_initial_decision_at_earlier_asof():
    future=AT+timedelta(minutes=3)
    event=dict(id=1,signal_id=1,timestamp=future.isoformat(),event_type='created',state='confirmed',source='live')
    report=build_report([signal(True)],[quote(AT+timedelta(seconds=30))],events=[event],as_of=future-timedelta(seconds=1))
    assert report['cohorts']['initial']==0
    assert report['cohorts']['confirmed_at_issue']==0
    assert report['protocol']['rule_version_counts']=={}
    assert len(report['protocol']['evaluator_code_sha256'])==64


def test_creation_source_wins_and_later_live_source_does_not_relabel_initial_demo():
    created=dict(id=1,signal_id=1,timestamp=AT.isoformat(),event_type='created',state='initial',source='demo')
    upgrade=dict(id=2,signal_id=1,timestamp=(AT+timedelta(minutes=2)).isoformat(),event_type='upgrade',
                 previous_state='initial',state='confirmed',source='live')
    rows=[quote(AT+timedelta(seconds=30)),quote(AT+timedelta(minutes=2,seconds=30)),quote(CLOSE)]
    prices=[daily(AT.date(),100),daily(AT.date()+timedelta(days=1),110)]
    report=build_report([signal()],rows,events=[created,upgrade],daily_prices=prices,as_of=CLOSE+timedelta(days=1))
    assert cell(report,horizon='1_session')['reason']=='daily_signal_source_mismatch'
    assert cell(report,'confirmed_upgrade','1_session')['status']=='evaluated'
