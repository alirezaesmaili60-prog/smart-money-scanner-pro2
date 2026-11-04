"""Read-only local comparative event study; observations are not executable fills.

Confirmation upgrades enter from their own event time, never from the original
signal time. Daily outcomes may be revised historical API data; this evaluator
is not a blinded out-of-sample experiment or a portfolio simulator.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3

from config import Settings, TEHRAN

UTC = timezone.utc
COHORTS = ('initial', 'confirmed_at_issue', 'confirmed_upgrade')
HORIZONS = ('EOD', '1_session', '3_sessions', '5_sessions')
VERSION = 'comparative-observed-event-returns-v1'


def _stamp(value):
    at = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    # UTCDateTime persists UTC without offset in SQLite. This assumption is explicit.
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)


def _number(value, positive=False):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and (value > 0 if positive else value >= 0))


def _row(value):
    return asdict(value) if is_dataclass(value) else dict(value)


def _session_at(day, clock):
    return datetime.combine(day, time.fromisoformat(clock), TEHRAN).astimezone(UTC)


def _eligible_quote(row):
    if not _number(row.get('last_price'), positive=True):return 'invalid_price'
    if row.get('quality') != 'ok':return 'unverified_observation'
    if row.get('queue_status') != 'clear':return 'queue_or_orderbook_unknown'
    return None


def _daily_index(rows, as_of, settings):
    groups = defaultdict(list)
    seen = set()
    ignored = Counter()
    for raw in rows:
        row = _row(raw)
        code = str(row.get('inscode', ''))
        day = date.fromisoformat(str(row['trading_date']))
        key = (code, day)
        if key in seen:raise ValueError('Duplicate daily instrument/session')
        seen.add(key)
        if _session_at(day, settings.market_close) > as_of:
            ignored['not_completed_as_of'] += 1
            continue
        if (_number(row.get('volume')) and row['volume']==0) and (_number(row.get('trade_count')) and row['trade_count']==0):
            ignored['nontraded_daily_row'] += 1
            continue
        row['_invalid'] = (not all(_number(row.get(k), positive=True) for k in ('last_price','close_price','previous_close','volume','trade_count'))
                           or (isinstance(row.get('trade_count'),(int,float)) and row['trade_count']!=int(row['trade_count'])))
        if row['_invalid']:ignored['invalid_daily_row_retained_in_session_order'] += 1
        row['_day'] = day
        groups[code].append(row)
    for rows in groups.values():rows.sort(key=lambda r:r['_day'])
    return groups, dict(ignored)


def _evidence_error(event):
    raw=event.get('evidence_json') if event else None
    if raw is None:return None
    try:
        evidence=json.loads(raw) if isinstance(raw,str) else raw
    except (ValueError,TypeError):return 'malformed_event_evidence'
    if not isinstance(evidence,dict):return 'malformed_event_evidence'
    if evidence.get('quality')!='ok' or evidence.get('eligible') not in (True,1):return 'unverified_event_evidence'
    if evidence.get('queue_status')!='clear':return 'event_queue_or_orderbook_unknown'
    return None


def _event_rules(event, default='unknown'):
    if not event:return default
    raw=event.get('evidence_json')
    try:
        value=json.loads(raw) if isinstance(raw,str) else raw
    except (ValueError,TypeError):return default
    return str(value.get('rules_version') or default) if isinstance(value,dict) else default


def _events(signals, events, as_of):
    by_signal = {}
    events = [_row(event) for event in events]
    creations = {}
    for event in events:
        if event.get('event_type')=='created':
            signal_id=event.get('signal_id')
            if signal_id in creations:raise ValueError('Duplicate creation event')
            creations[signal_id]=event
    items = []
    ignored = Counter()
    for index, raw in enumerate(signals):
        signal = _row(raw)
        signal_id = signal.get('id', index + 1)
        if signal_id in by_signal:raise ValueError('Duplicate signal identity')
        raw_at = _stamp(signal['timestamp'])
        creation=creations.get(signal_id)
        explicit=signal.get('decision_timestamp')
        at=_stamp(creation['timestamp']) if creation else _stamp(explicit) if explicit is not None else raw_at
        basis='creation_event' if creation else 'explicit_decision_timestamp' if explicit is not None else 'legacy_source_timestamp_only'
        if at<raw_at:raise ValueError('Decision timestamp precedes source signal timestamp')
        signal=dict(signal,_decision_at=at)
        by_signal[signal_id] = signal
        if at > as_of:

            ignored['future_signals'] += 1
            continue
        common = dict(signal_id=signal_id, event_id=None, inscode=str(signal['inscode']),
                      symbol=signal.get('symbol'), sector_code=str(signal.get('sector_code') or 'UNKNOWN'),
                      event_at=at.isoformat(), original_signal_at=raw_at.isoformat(),event_time_basis=basis,
                      source=creation.get('source','unknown') if creation else signal.get('source','unknown'),rules_version=str(signal.get('rules_version') or 'unknown'),
                      _at=at,_timing_unknown=basis=='legacy_source_timestamp_only',
                      _evidence_error=_evidence_error(creation) or ('unverified_signal_evidence' if signal.get('quality') not in (None,'ok') else None))
        items.append(dict(common,cohort='initial'))
        if signal.get('level_one_confirmation') == 'confirmed':
            items.append(dict(common,cohort='confirmed_at_issue'))
    upgrades = sorted((_row(e) for e in events),key=lambda e:(_stamp(e['timestamp']),str(e.get('id',''))))
    used = set()
    for event in upgrades:
        if event.get('state') != 'confirmed' or event.get('event_type') != 'upgrade' or event.get('previous_state') is None:
            continue
        signal_id = event.get('signal_id')
        signal = by_signal.get(signal_id)
        if signal is None:
            ignored['upgrade_without_signal'] += 1
            continue
        at = _stamp(event['timestamp'])
        original_at = signal['_decision_at']
        if at > as_of:
            ignored['future_upgrades'] += 1
            continue
        if at <= original_at:
            ignored['upgrade_not_after_issue'] += 1
            continue
        if signal.get('level_one_confirmation') == 'confirmed':
            ignored['reconfirmation_of_issue_confirmed'] += 1
            continue
        if signal_id in used:
            ignored['later_reconfirmations'] += 1
            continue
        if event.get('level_one_confirmation') not in (None,'confirmed'):
            ignored['unconfirmed_upgrade_evidence'] += 1
            continue
        used.add(signal_id)
        items.append(dict(signal_id=signal_id,event_id=event.get('id'),inscode=str(signal['inscode']),
                          symbol=signal.get('symbol'),sector_code=str(signal.get('sector_code') or 'UNKNOWN'),
                          event_at=at.isoformat(),original_signal_at=_stamp(signal['timestamp']).isoformat(),
                          event_time_basis='upgrade_event',source=event.get('source','unknown'),
                          rules_version=_event_rules(event),_at=at,_timing_unknown=False,
                          _evidence_error=_evidence_error(event),cohort='confirmed_upgrade'))
    return items,dict(ignored)


def _excursions(rows, entry, exit_at, days, settings, max_gap):
    """Only expose sampled excursions when all required session paths are covered."""
    first_day = entry['_at'].astimezone(TEHRAN).date()
    points = [r for r in rows if entry['_at'] <= r['_at'] <= exit_at]
    if not points:return None,None,'no_intraday_path',0
    for day in days:
        start = entry['_at'] if day == first_day else _session_at(day,settings.market_open)
        end = min(exit_at,_session_at(day,settings.market_close))
        daily = [r for r in points if r['_at'].astimezone(TEHRAN).date() == day]
        if not daily:return None,None,'missing_session_path',len(points)
        if any(_eligible_quote(r) for r in daily):return None,None,'invalid_or_queue_path',len(points)
        if (daily[0]['_at']-start).total_seconds()>max_gap or (end-daily[-1]['_at']).total_seconds()>max_gap:
            return None,None,'incomplete_session_path',len(points)
        if any((b['_at']-a['_at']).total_seconds()>max_gap for a,b in zip(daily,daily[1:])):
            return None,None,'intraday_gaps',len(points)
    returns = [(r['last_price']/entry['last_price']-1)*100 for r in points]
    if not all(math.isfinite(v) for v in returns):return None,None,'nonfinite_path',len(points)
    return max(0.,max(returns)),min(0.,min(returns)),'covered_observed_quotes_not_ticks',len(points)


def _outcome(base, horizon, observations, daily, as_of, settings, max_gap, costs, max_calendar_gap_days):
    result = {k:v for k,v in base.items() if not k.startswith('_')}
    result.update(horizon=horizon,status='pending',reason=None,entry_at=None,exit_at=None,
                  entry_price_rials=None,exit_price_rials=None,gross_return_percent=None,net_return_percent=None,
                  max_observed_favorable_return_percent=None,max_observed_adverse_return_percent=None,
                  path_coverage='unavailable',path_observations=0)
    if base.get('_timing_unknown'):
        result.update(status='skipped',reason='legacy_decision_time_unavailable')
        return result
    if base.get('_evidence_error'):
        result.update(status='skipped',reason=base['_evidence_error'])
        return result
    at = base['_at'];day=at.astimezone(TEHRAN).date()
    times=[r['_at'] for r in observations]
    index=bisect_right(times,at)
    if index == len(observations):
        result.update(status='pending' if (as_of-at).total_seconds()<=max_gap else 'skipped',reason='no_later_entry_observation')
        return result
    entry=observations[index]
    if (entry['_at']-at).total_seconds()>max_gap or entry['_at'].astimezone(TEHRAN).date()!=day:
        result.update(status='skipped',reason='entry_data_gap_or_next_session')
        return result
    if not settings.in_trading_session(entry['_at']):
        result.update(status='skipped',reason='entry_outside_session')
        return result
    issue=_eligible_quote(entry)
    if issue:
        result.update(status='skipped',reason='entry_'+issue)
        return result
    result['entry_at']=entry['_at'].isoformat()
    result['entry_observed_price_rials']=entry['last_price']
    days=[day]
    if horizon=='EOD':
        close=_session_at(day,settings.market_close)
        if as_of < close:
            result['reason']='session_not_completed'
            return result
        choices=[r for r in observations if entry['_at']<r['_at']<=close and (close-r['_at']).total_seconds()<=max_gap]
        if not choices:
            result.update(status='skipped',reason='missing_close_window_observation')
            return result
        exit_row=choices[-1]
        issue=_eligible_quote(exit_row)
        if issue:
            result.update(status='skipped',reason='exit_'+issue)
            return result
        exit_at=exit_row['_at'];exit_price=exit_row['last_price'];exit_basis='recorded_close_window_last_price'
    else:
        sessions=int(horizon.split('_')[0])
        expected_source={'live':'tsetmc_daily_api','demo':'synthetic_demo'}.get(base.get('source'))
        if expected_source is None:
            result.update(status='skipped',reason='unknown_signal_history_provenance')
            return result
        prices=[row for row in daily if row.get('source')==expected_source]
        if daily and not prices:
            result.update(status='skipped',reason='daily_signal_source_mismatch')
            return result
        current=next((r for r in prices if r['_day']==day),None)
        future=[r for r in prices if r['_day']>day]
        if len(future)<sessions:
            elapsed=(as_of.astimezone(TEHRAN).date()-day).days
            result.update(status='skipped' if elapsed>max(10,sessions*3) else 'pending',
                          reason='completed_observed_sessions_or_daily_history_not_available')
            return result
        if current is None:
            result.update(status='skipped',reason='missing_signal_session_daily_reference')
            return result
        chain=[current]+future[:sessions]
        if any(row.get('_invalid') for row in chain):
            result.update(status='skipped',reason='invalid_daily_row_in_horizon')
            return result
        for previous,row in zip(chain,chain[1:]):
            if (row['_day']-previous['_day']).days>max_calendar_gap_days:
                result.update(status='skipped',reason='daily_calendar_gap_or_halt')
                return result
            if abs(row['previous_close']/previous['close_price']-1)>.001:
                result.update(status='skipped',reason='corporate_action_or_reference_break')
                return result
        target=chain[-1];days=[r['_day'] for r in chain]
        exit_at=_session_at(target['_day'],settings.market_close)
        exit_price=target['last_price'];exit_basis='completed_observed_session_daily_last_price'
        # Daily rows have no order book. They never establish a sell fill.
        result['exit_liquidity_status']='unverified_daily_quote_not_fill'
        result['daily_history_sources']=sorted({r.get('source','caller_supplied_unverified') for r in chain})
    buy,sell,slippage=costs
    paid=entry['last_price']*(1+slippage/10000)*(1+buy/10000)
    received=exit_price*(1-slippage/10000)*(1-sell/10000)
    gross=(exit_price/entry['last_price']-1)*100
    net=(received/paid-1)*100 if paid>0 else float('nan')
    if not all(math.isfinite(v) for v in (paid,received,gross,net)):
        result.update(status='skipped',reason='nonfinite_return')
        return result
    favorable,adverse,coverage,count=_excursions(observations,entry,exit_at,days,settings,max_gap)
    result.update(status='evaluated',reason=None,exit_at=exit_at.isoformat(),entry_price_rials=paid,
                  exit_price_rials=received,gross_return_percent=gross,net_return_percent=net,
                  exit_observed_price_rials=exit_price,exit_basis=exit_basis,
                  max_observed_favorable_return_percent=favorable,max_observed_adverse_return_percent=adverse,
                  path_coverage=coverage,path_observations=count,
                  elapsed_calendar_seconds=(exit_at-entry['_at']).total_seconds(),
                  execution_status='hypothetical_observation_prices_not_guaranteed_fills')
    return result


def _summaries(results):
    groups=defaultdict(list)
    for result in results:
        for sector in {'ALL',result['sector_code']}:
            groups[(result['cohort'],result['horizon'],sector)].append(result)
    # Empty cohort/horizon cells remain present with null returns, never zeros.
    for cohort in COHORTS:
        for horizon in HORIZONS:groups.setdefault((cohort,horizon,'ALL'),[])
    summaries=[]
    for (cohort,horizon,sector),rows in sorted(groups.items()):
        counts=Counter(r['status'] for r in rows)
        values=[r['net_return_percent'] for r in rows if r['status']=='evaluated']
        summaries.append(dict(cohort=cohort,horizon=horizon,sector_code=sector,events=len(rows),
                              evaluated=counts['evaluated'],pending=counts['pending'],skipped=counts['skipped'],
                              mean_net_return_percent=sum(v/len(values) for v in values) if values else None,
                              win_rate_percent=sum(v>0 for v in values)/len(values)*100 if values else None,
                              reason_counts=dict(Counter(r['reason'] for r in rows if r['reason']))))
    return summaries


def build_report(signals, observations, events=(), daily_prices=(), *, as_of=None,settings=None,
                 buy_cost_bps=40,sell_cost_bps=90,slippage_bps=10,max_gap_seconds=75,max_calendar_gap_days=7):
    settings=settings or Settings()
    at=_stamp(as_of or datetime.now(UTC))
    costs=(buy_cost_bps,sell_cost_bps,slippage_bps)
    for value in costs:
        if not _number(value) or value>=10000:raise ValueError('Costs must be finite nonnegative basis points below10000')
    if not _number(max_gap_seconds,positive=True):raise ValueError('Maximum quote gap must be positive')
    if not isinstance(max_calendar_gap_days,int) or isinstance(max_calendar_gap_days,bool) or max_calendar_gap_days<1:
        raise ValueError('Maximum daily gap must be a positive integer')
    indexed=defaultdict(list);seen=set();future_observations=0
    for raw in observations:
        row=_row(raw);row['_at']=_stamp(row['timestamp']);row['inscode']=str(row['inscode'])
        key=(row['inscode'],row['_at'])
        if key in seen:raise ValueError('Duplicate symbol/timestamp observations')
        seen.add(key)
        if row['_at']>at:
            future_observations+=1
            continue
        indexed[row['inscode']].append(row)
    for rows in indexed.values():rows.sort(key=lambda r:r['_at'])
    daily,daily_ignored=_daily_index(daily_prices,at,settings)
    signals=[_row(signal) for signal in signals]
    candidates,ignored=_events(signals,events,at)
    rules_counts=dict(Counter(event['rules_version'] for event in candidates if event['cohort']=='initial'))
    cohort_rules={name:dict(Counter(event['rules_version'] for event in candidates if event['cohort']==name)) for name in COHORTS}
    known_rules=set(rules_counts)-{'unknown'}
    rule_warnings=[]
    if len(known_rules)>1:rule_warnings.append('Mixed rule versions: aggregate comparisons may combine different policies.')
    if 'unknown' in rules_counts:rule_warnings.append('Some signal rule versions are unknown.')
    if 'unknown' in cohort_rules['confirmed_upgrade']:rule_warnings.append('Some upgrade-event rule versions are unknown.')
    all_policies={version for versions in cohort_rules.values() for version in versions if version!='unknown'}
    if len(all_policies)>1:rule_warnings.append('Event cohorts contain different decision policies; upgrades may use later settings.')
    results=[_outcome(event,horizon,indexed[event['inscode']],daily[event['inscode']],at,settings,
                      max_gap_seconds,costs,max_calendar_gap_days) for event in candidates for horizon in HORIZONS]
    definitions=dict(version=VERSION,evaluator_code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),horizons=list(HORIZONS),buy_cost_bps=buy_cost_bps,sell_cost_bps=sell_cost_bps,
                     slippage_bps_per_side=slippage_bps,max_gap_seconds=max_gap_seconds,max_calendar_gap_days=max_calendar_gap_days,
                     market_open=settings.market_open,market_close=settings.market_close,
                     entry='first_recorded_observation_strictly_after_decision_event_same_session',
                     initial_decision_time='creation_event_or_explicit_decision_timestamp_legacy_source_only_skipped',
                     daily_horizon='observed_traded_sessions_not_certified_exchange_calendar',
                     upgrade='first_upgrade_of_initially_unconfirmed_signal_at_upgrade_timestamp',
                     costs_source='illustrative_assumptions_not_official_rates')
    protocol=dict(definitions,as_of=at.isoformat(),rule_version_counts=rules_counts,cohort_rule_version_counts=cohort_rules,rule_version_warnings=rule_warnings,protocol_sha256=hashlib.sha256(json.dumps(definitions,sort_keys=True).encode()).hexdigest(),
                  limitations=[
                      'Cohorts overlap and are not randomized independent controls; different event times and coverage can confound comparison.',
                      'Confirmed-at-issue is a frozen original-signal subset. Upgrades are evaluated from later timestamps, never retroactively.',
                      'Only first upgrade per initially unconfirmed signal is used; later reconfirmations are counted separately.',
                      'No portfolio allocation, order matching, executable fill guarantee, statistical confidence or false-signal-rate calibration.',
                      'Costs are illustrative nonzero assumptions, not current official brokerage/tax tariffs.',
                      'Daily exits have no verified order book or liquidity; unadjusted reference breaks and long gaps are excluded.',
                      'Future session counts depend on observed daily data, not a certified complete exchange calendar.',
                      'Excursions are sampled observed prices; intraday gaps/invalid observations omit excursions rather than infer full paths.',
                      'Missing or pending outcomes are not zero returns. Historical API corrections and survivor selection may affect results.',
                      'Initial event timing uses creation decision timestamps; legacy source timestamps alone cannot establish a strict decision time.',
                      'Stored naive SQLite timestamps are interpreted as UTC; session boundaries use configured Tehran time.',
                  ])
    return dict(study=VERSION,generated_at=datetime.now(UTC).isoformat(),protocol=protocol,
                cohorts={name:sum(r['cohort']==name for r in candidates) for name in COHORTS},
                results=results,summaries=_summaries(results),coverage=dict(ignored_events=ignored,
                    future_observations_ignored=future_observations,daily_rows_ignored=daily_ignored,
                    observation_symbols=len(indexed),daily_symbols=len(daily)))


def _read_table(connection,name,required=False,columns=None):
    if not connection.execute('SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=?',(name,)).fetchone():
        if required:raise ValueError('Required local table is missing: '+name)
        return []
    available={row[1] for row in connection.execute('PRAGMA table_info("'+name+'")')}
    selected=[column for column in columns if column in available] if columns else None
    projection=','.join('"'+column+'"' for column in selected) if selected else '*'
    return [dict(row) for row in connection.execute('SELECT '+projection+' FROM "'+name+'"')]


def _open_readonly(path):
    path=Path(path).expanduser().resolve()
    if not path.is_file():raise ValueError('Local database does not exist: '+str(path))
    return sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=30)


def from_database(path, *, history_database=None, **kwargs):
    options=dict(kwargs)
    options.setdefault('as_of',datetime.now(UTC))
    # Validate protocol once and freeze the as-of boundary across symbol batches.
    template=build_report([],[],**options)
    daily=[]
    if history_database is not None:
        with closing(_open_readonly(history_database)) as history_connection:
            history_connection.row_factory=sqlite3.Row;history_connection.execute('BEGIN')
            stored=_read_table(history_connection,'daily_prices',True)
            sources={row.get('source') for row in stored}
            if len(sources)>1 or sources-{'tsetmc_daily_api','synthetic_demo'}:
                raise ValueError('Mixed or unsupported local daily-history provenance')
            for item in stored:
                row=json.loads(item['data'])
                if str(row.get('inscode'))!=str(item['inscode']) or row.get('trading_date')!=item['trading_date']:
                    raise ValueError('Daily history identity mismatch')
                row.update(source=item['source'],fetched_at=item['fetched_at'])
                daily.append(row)
    result_rows=[];cohorts=Counter();ignored=Counter();daily_ignored=Counter();rules=Counter()
    cohort_rules={name:Counter() for name in COHORTS}
    future_observations=0;observation_symbols=0;daily_symbols=set()
    with closing(_open_readonly(path)) as connection:
        connection.row_factory=sqlite3.Row;connection.execute('BEGIN')
        signals=_read_table(connection,'buy_signals',True,columns=(
            'id','inscode','symbol','sector_code','timestamp','level_one_confirmation','rules_version','source','quality'))
        events=_read_table(connection,'signal_events',columns=(
            'id','signal_id','timestamp','state','previous_state','event_type','level_one_confirmation','source','evidence_json'))
        # Initial provenance comes from the creation event in _events. A later
        # state/upgrade source must not retroactively label an older decision.
        for signal in signals:
            if signal.get('source') not in {'live','demo'}:signal['source']='unknown'
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='stock_metric_logs'").fetchone():
            raise ValueError('Required local table is missing: stock_metric_logs')
        for code in sorted({str(signal['inscode']) for signal in signals}):
            subset=[signal for signal in signals if str(signal['inscode'])==code]
            ids={signal['id'] for signal in subset}
            observations=[dict(row) for row in connection.execute(
                'SELECT inscode,timestamp,last_price,quality,queue_status FROM stock_metric_logs WHERE inscode=? ORDER BY timestamp',(code,))]
            prices=[row for row in daily if str(row['inscode'])==code]
            report=build_report(subset,observations,[event for event in events if event.get('signal_id') in ids],prices,**options)
            result_rows.extend(report['results']);cohorts.update(report['cohorts'])
            ignored.update(report['coverage']['ignored_events']);daily_ignored.update(report['coverage']['daily_rows_ignored'])
            future_observations+=report['coverage']['future_observations_ignored']
            observation_symbols+=report['coverage']['observation_symbols']
            if report['coverage']['daily_symbols']:daily_symbols.add(code)
            rules.update(report['protocol']['rule_version_counts'])
            for name in COHORTS:cohort_rules[name].update(report['protocol']['cohort_rule_version_counts'][name])
    template.update(results=result_rows,summaries=_summaries(result_rows),cohorts={name:cohorts[name] for name in COHORTS},
                    coverage=dict(ignored_events=dict(ignored),future_observations_ignored=future_observations,
                                  daily_rows_ignored=dict(daily_ignored),observation_symbols=observation_symbols,daily_symbols=len(daily_symbols)))
    template['protocol']['rule_version_counts']=dict(rules)
    template['protocol']['cohort_rule_version_counts']={name:dict(values) for name,values in cohort_rules.items()}
    warnings=[]
    if len(set(rules)-{'unknown'})>1:warnings.append('Mixed rule versions: aggregate comparisons may combine different policies.')
    if 'unknown' in rules:warnings.append('Some signal rule versions are unknown.')
    if 'unknown' in cohort_rules['confirmed_upgrade']:warnings.append('Some upgrade-event rule versions are unknown.')
    all_policies={version for versions in cohort_rules.values() for version in versions if version!='unknown'}
    if len(all_policies)>1:warnings.append('Event cohorts contain different decision policies; upgrades may use later settings.')
    template['protocol']['rule_version_warnings']=warnings
    template['inputs']=dict(database=str(Path(path).resolve()),history_database=str(Path(history_database).resolve()) if history_database else None,
                            signal_source='creation_or_upgrade_event_source_at_decision_legacy_unknown')
    return template


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,required=True)
    parser.add_argument('--history-database',type=Path)
    parser.add_argument('--output',type=Path,default=Path('comparison_report.json'))
    parser.add_argument('--as-of',help='ISO timestamp; naive SQLite timestamps are interpreted as UTC')
    parser.add_argument('--buy-cost-bps',type=float,default=40)
    parser.add_argument('--sell-cost-bps',type=float,default=90)
    parser.add_argument('--slippage-bps',type=float,default=10)
    parser.add_argument('--max-gap-seconds',type=float,default=75)
    args=parser.parse_args(argv)
    report=from_database(args.database,history_database=args.history_database,as_of=args.as_of,
                         buy_cost_bps=args.buy_cost_bps,sell_cost_bps=args.sell_cost_bps,
                         slippage_bps=args.slippage_bps,max_gap_seconds=args.max_gap_seconds)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf-8')
    print('Local comparative report saved:',args.output)
    return 0


if __name__=='__main__':raise SystemExit(main())
