"""Offline, past-only old/new replay comparison. Never fetches or sends alerts.

Forward returns use the first later observation and explicit costs. They are
hypothetical quote outcomes, not fill guarantees or a calibrated live forecast.
"""
import argparse
from collections import Counter,defaultdict
from dataclasses import replace
from datetime import timedelta
import hashlib
import json
import math
from pathlib import Path
import tempfile

import pandas as pd

from analyzer import Analyzer
from config import Settings,TEHRAN
from database import Database
from feature_view import expand_context
from management_view import management_candidates
from opportunities import assess_batch,rules,stamp,session_open
from opportunity_store import OpportunityStore,read_opportunities
from recording import read_snapshots
from source_clock import snapshot_business_time

COHORTS=('legacy_initial','legacy_strict','new_flow','new_breakout')


def outcomes(events,quotes,*,as_of,settings,buy_cost_bps=40,sell_cost_bps=90,slippage_bps=10):
    for value in (buy_cost_bps,sell_cost_bps,slippage_bps):
        if not isinstance(value,(int,float)) or isinstance(value,bool) or not math.isfinite(value) or not 0<=value<10000:
            raise ValueError('Costs must be finite nonnegative basis points below 10000')
    result=[]
    for event in events:
        at=stamp(event['timestamp']);day=at.astimezone(TEHRAN).date()
        rows=quotes.get(event['inscode'],[])
        later=[row for row in rows if row['at']>at]
        for minutes in (5,30):
            out=dict(event,minutes=minutes,status='pending',reason='future_observations_missing',
                     entry_at=None,exit_at=None,net_return_percent=None,observed_drawdown_percent=None)
            if not later:
                result.append(out);continue
            entry=later[0]
            if ((entry['at']-at).total_seconds()>settings.window_tolerance_seconds
                    or entry['at'].astimezone(TEHRAN).date()!=day or not entry['valid']):
                out.update(status='skipped',reason='first_later_quote_invalid_or_gap');result.append(out);continue
            target=entry['at']+timedelta(minutes=minutes)
            if not session_open(settings,target):
                out.update(status='skipped',reason='horizon_crosses_session_close');result.append(out);continue
            if target>as_of:
                result.append(out);continue
            exits=[row for row in rows if row['at']>=target]
            if not exits:
                out.update(status='skipped',reason='exit_quote_missing');result.append(out);continue
            exit_row=exits[0]
            if ((exit_row['at']-target).total_seconds()>settings.window_tolerance_seconds
                    or exit_row['at'].astimezone(TEHRAN).date()!=day or not exit_row['valid']):
                out.update(status='skipped',reason='exit_quote_invalid_or_gap');result.append(out);continue
            path=[row for row in rows if entry['at']<=row['at']<=exit_row['at']]
            if (any(not row['valid'] for row in path) or any((b['at']-a['at']).total_seconds()>settings.window_tolerance_seconds
                    for a,b in zip(path,path[1:]))):
                out.update(status='skipped',reason='invalid_or_incomplete_holding_path');result.append(out);continue
            paid=entry['price']*(1+slippage_bps/10000)*(1+buy_cost_bps/10000)
            received=exit_row['price']*(1-slippage_bps/10000)*(1-sell_cost_bps/10000)
            net=(received/paid-1)*100
            if not math.isfinite(net):
                out.update(status='skipped',reason='nonfinite_outcome');result.append(out);continue
            out.update(status='evaluated',reason=None,entry_at=entry['at'].isoformat(),exit_at=exit_row['at'].isoformat(),
                       net_return_percent=net,observed_drawdown_percent=min(0.,min((row['price']/entry['price']-1)*100 for row in path)))
            result.append(out)
    return result


def compare_recording(path,settings=None,*,buy_cost_bps=40,sell_cost_bps=90,slippage_bps=10):
    path=Path(path).resolve();settings=settings or Settings()
    def digest():
        value=hashlib.sha256()
        with path.open('rb') as f:
            for block in iter(lambda:f.read(1024*1024),b''):value.update(block)
        return value.hexdigest()
    before=digest();source=None;events=[];quotes=defaultdict(list);strict_seen=set();count=0;funnel=Counter();last=None
    with tempfile.TemporaryDirectory(prefix='tse-opportunity-compare-') as root:
        local=replace(settings,database_path=Path(root)/'study.db',telegram_token='',telegram_chat_id='',telegram_proxy=None,
                      recording_enabled=False)
        legacy=Database(local);store=OpportunityStore(local);analyzer=Analyzer(local)
        try:
            for at,snapshot in read_snapshots(path):
                if source is not None and source!=snapshot.source:raise ValueError('Cannot mix live and demo')
                source=snapshot.source;last=at;count+=1
                batch=analyzer.analyze(snapshot,now=at)
                session_ok=source=='demo' or (settings.in_trading_session(at) and settings.in_trading_session(snapshot_business_time(snapshot,at)))
                if not session_ok:
                    for metric in batch.stocks:
                        metric.eligible=False
                        if metric.entry_quality_json:
                            context=json.loads(metric.entry_quality_json)
                            context.setdefault('reasons',[]).append('outside_trading_session')
                            metric.entry_quality_json=json.dumps(context)
                initial=legacy.persist(batch,source=source,assessment_at=at)
                for signal in initial:events.append(dict(cohort='legacy_initial',inscode=signal['inscode'],symbol=signal['symbol'],timestamp=at.isoformat()))
                frame=expand_context(pd.DataFrame([vars(row) for row in batch.stocks]))
                # This reproduces the strict view's actual source/time/session guard.
                strict=management_candidates(frame,legacy.management_signal_states(at.astimezone(TEHRAN).date().isoformat()),
                    dict(source=source,state='running',last_snapshot=snapshot.timestamp.isoformat()),local,now=at)
                codes=set(strict['rows']['inscode']) if not strict['rows'].empty else set()
                for state in legacy.management_signal_states(at.astimezone(TEHRAN).date().isoformat()):
                    if state['inscode'] in codes and state['signal_id'] not in strict_seen:
                        strict_seen.add(state['signal_id']);events.append(dict(cohort='legacy_strict',inscode=state['inscode'],symbol='',timestamp=at.isoformat()))
                assessment=assess_batch(batch,local,source=source,now=at);store.persist(assessment)
                if not session_ok:
                    closed=at.astimezone(TEHRAN).strftime('%H:%M')>=settings.market_close
                    store.tick(at,source=source,close_session=closed)
                funnel.update(assessment['counts'])
                for metric in batch.stocks:
                    context=json.loads(metric.entry_quality_json or '{}');observed=stamp(context.get('asof'))
                    valid=(session_ok and metric.quality=='ok' and metric.queue_status=='clear' and observed is not None
                        and -settings.max_source_skew_seconds<=(at-observed).total_seconds()<=settings.max_data_age_seconds
                        and isinstance(metric.last_price,(int,float)) and math.isfinite(metric.last_price) and metric.last_price>0)
                    quotes[metric.inscode].append(dict(at=at,price=metric.last_price,valid=valid))
            if not count:raise ValueError('Recording is empty')
            for row in store.db.execute("SELECT e.*,o.started_at FROM opportunity_events e JOIN opportunity_episodes o ON e.episode_id=o.id WHERE kind='entry' ORDER BY e.id"):
                events.append(dict(cohort='new_'+row['route'],inscode=row['inscode'],symbol=row['symbol'],timestamp=row['timestamp'],episode_id=row['episode_id'],
                                   seconds_since_first_observation=(stamp(row['timestamp'])-stamp(row['started_at'])).total_seconds()))
        finally:store.close();legacy.close()
    if digest()!=before:raise ValueError('Input changed; stop/copy the recording before comparison')
    results=outcomes(events,quotes,as_of=last,settings=settings,buy_cost_bps=buy_cost_bps,
                     sell_cost_bps=sell_cost_bps,slippage_bps=slippage_bps)
    summaries=[]
    for cohort in COHORTS:
        for minutes in (5,30):
            rows=[row for row in results if row['cohort']==cohort and row['minutes']==minutes]
            values=[row['net_return_percent'] for row in rows if row['status']=='evaluated']
            summaries.append(dict(cohort=cohort,minutes=minutes,events=len(rows),
                statuses=dict(Counter(row['status'] for row in rows)),
                mean_net_return_percent=sum(values)/len(values) if values else None,
                positive_outcome_percent=100*sum(value>0 for value in values)/len(values) if values else None))
    return dict(protocol='offline-old-new-opportunity-comparison-v1',source=source,input_sha256=before,snapshots=count,
        rules=rules(settings),costs_bps=dict(buy=buy_cost_bps,sell=sell_cost_bps,slippage_each_side=slippage_bps),
        cohort_counts=dict(Counter(event['cohort'] for event in events)),funnel_sums_over_observations=dict(funnel),
        summaries=summaries,results=results,limitations=[
            'Hypothetical later observed prices, not executable fills or calibrated probabilities.',
            'Input contexts may contain revised daily history; not a certified point-in-time exchange dataset.',
            'No fitting is done here; run a frozen policy on a separate later holdout to assess generalization.',
            'Demo and live are isolated. The legacy strict view deliberately cannot certify synthetic live signals.'])


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output-report',type=Path,required=True)
    parser.add_argument('--buy-cost-bps',type=float,default=40)
    parser.add_argument('--sell-cost-bps',type=float,default=90)
    parser.add_argument('--slippage-bps',type=float,default=10)
    args=parser.parse_args(argv)
    try:
        if args.output_report.exists():raise ValueError('Output report exists; select a fresh name')
        report=compare_recording(args.input,Settings.from_env(),buy_cost_bps=args.buy_cost_bps,
            sell_cost_bps=args.sell_cost_bps,slippage_bps=args.slippage_bps)
        with args.output_report.open('x',encoding='utf-8') as f:json.dump(report,f,ensure_ascii=False,allow_nan=False,indent=2)
        print(str(args.output_report.resolve()))
    except (ValueError,OSError) as exc:parser.exit(2,f'Comparison failed ({type(exc).__name__}): {exc}\n')


if __name__=='__main__':main()
