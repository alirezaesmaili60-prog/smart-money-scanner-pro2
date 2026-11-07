"""Read-only historical accumulation report, independent of live quotes/session.

Never upgrades a stored signal or claims a fresh tradable quote. Optional network
acquisition is a separate explicit request handled by the local engine.
"""
from contextlib import closing
from concurrent.futures import CancelledError
from datetime import date,datetime,timezone
from pathlib import Path
import json
import sqlite3
import math

from accumulation import VERSION,build_accumulation_history
from config import TEHRAN
from history_request import MAX_HISTORY_SYMBOLS


def _payloads(prices,clients):
    p=[];c=[]
    for r in prices:
        p.append(dict(insCode=r['inscode'],dEven=int(r['trading_date'].replace('-','')),
            priceFirst=r['open_price'],priceMax=r['high_price'],priceMin=r['low_price'],
            pClosing=r['close_price'],pDrCotVal=r['last_price'],priceYesterday=r['previous_close'],
            qTotTran5J=r['volume'],qTotCap=r['turnover_rials'],zTotTran=r['trade_count']))
    for r in clients:
        c.append(dict(insCode=r['inscode'],dEven=int(r['trading_date'].replace('-','')),
            buy_I_Volume=r['real_buy_volume'],sell_I_Volume=r['real_sell_volume'],
            buy_I_Count=r['real_buy_count'],sell_I_Count=r['real_sell_count'],
            buy_N_Volume=r['institutional_buy_volume'],sell_N_Volume=r['institutional_sell_volume'],
            buy_N_Count=r['institutional_buy_count'],sell_N_Count=r['institutional_sell_count']))
    return {'closingPriceDaily':p},{'clientType':c} if c else None


def _db_history(path,code,source):
    if not path.is_file():return None
    expected='synthetic_demo' if source=='demo' else 'tsetmc_daily_api'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=30)) as db:
        db.row_factory=sqlite3.Row;db.execute('BEGIN')
        values=[]
        for table in ('daily_prices','daily_clients'):
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                if table=='daily_prices':return None
                values.append([]);continue
            rows=db.execute('SELECT data,source FROM '+table+' WHERE inscode=? ORDER BY trading_date',(code,)).fetchall()
            # An unknown/mixed provenance is not silently relabeled as live.
            if any(r['source']!=expected for r in rows):return None
            values.append([json.loads(r['data']) for r in rows])
    if not values[0]:return None
    return _payloads(*values)


def historical_report(settings,symbols,*,as_of=None,source='live',cancelled=None):
    day=as_of or datetime.now(timezone.utc).astimezone(TEHRAN).date()
    if not isinstance(day,date) or isinstance(day,datetime):raise ValueError('Historical cutoff must be a date')
    if day>datetime.now(timezone.utc).astimezone(TEHRAN).date():raise ValueError('Future historical cutoff is not allowed')
    if source not in {'live','demo'}:raise ValueError('Unknown source')
    items=list(symbols)
    if len(items)>MAX_HISTORY_SYMBOLS:raise ValueError('Historical report symbol limit exceeded')
    database=Path(settings.database_path).resolve()
    history_path=Path(getattr(settings,'evaluation_history_path',None) or database.parent/'data'/'history.sqlite3').expanduser().resolve()
    cache=database.parent/'data'/'volume_history'
    rows=[];missing=[];seen=set();now=datetime.now(timezone.utc).isoformat()
    for item in items:
        if cancelled is not None and cancelled():raise CancelledError()
        code=str(item['inscode'])
        if code in seen:continue
        seen.add(code)
        candidates=[];errors=[]
        try:
            data=_db_history(history_path,code,source)
            if data is not None:candidates.append((build_accumulation_history(*data,code,day,settings),'history_database'))
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):errors.append('invalid_local_history')
        if source=='live' and code.isdigit():
            # Cache filenames cannot traverse directories. Only current/past cache vintages.
            paths=sorted((p for p in cache.glob('*/'+code+'.json') if p.parent.name<=day.isoformat()),reverse=True)
            for path in paths:
                try:
                    date.fromisoformat(path.parent.name)
                    doc=json.loads(path.read_text(encoding='utf-8'))
                    if str(doc['inscode'])!=code or doc['asof']!=path.parent.name:continue
                    result=build_accumulation_history(doc['payload'],doc.get('clients_payload'),code,day,settings)
                    candidates.append((result,'local_api_cache'))
                    # Latest complete raw client response is enough; no request made.
                    if doc.get('clients_payload') is not None:break
                except (OSError,ValueError,KeyError,TypeError):errors.append('invalid_local_cache')
        def rank(pair):
            ctx,_=pair
            return (ctx.get('last_session') or '',sum(p.get('status')=='ready' for p in ctx.get('profiles',[])),ctx.get('status')=='ready')
        if candidates:ctx,origin=max(candidates,key=rank)
        else:ctx=dict(status='unavailable',profiles=[],reasons=errors or ['history_unavailable'],last_session=None);origin='missing'
        anchor=ctx.get('anchor');episode=ctx.get('episode')
        state='unavailable';confirmation='historical_analysis_only';chosen=None
        if ctx.get('status')=='ready':
            if anchor:state='accumulation_candidate';chosen=anchor
            elif episode:
                state=episode['state'] if episode['state']!='invalid_history' else 'unavailable';chosen=episode
                confirmation=episode['confirmation_basis'] if state=='breakout_confirmed' else 'historical_analysis_only'
            else:state='no_pattern'
        reason=ctx.get('reasons',[])
        pattern_status=ctx['status']
        if ctx.get('status')=='ready':
            if anchor:reason=['qualified_prior_accumulation']
            elif episode:
                reason=[episode.get('reason','episode_reference_break')]
                if episode['state']=='invalid_history':pattern_status='invalid'
            else:reason=['no_qualified_accumulation_range']
        pattern=dict(version=VERSION,status=pattern_status,state=state,confirmation=confirmation,
                     asof=now,history_asof=day.isoformat(),last_session=ctx.get('last_session'),
                     profiles=ctx.get('profiles',[]),reasons=reason,scope='historical_only_no_live_entry',
                     settings=ctx.get('settings',{}),data_origin=origin,data_warnings=errors)
        if chosen:
            pattern.update(window=chosen['window'],range_low=chosen['range_low'],range_high=chosen['range_high'],
                           range_start_session=chosen.get('start_session',chosen.get('range_start_session')),
                           range_end_session=chosen.get('end_session',chosen.get('range_end_session')))
            if anchor:
                params=ctx['settings'];pattern.update(breakout_level=chosen['range_high']*(1+params['accumulation_break_buffer_percent']/100),
                                      failure_level=chosen['range_high']*(1-params['accumulation_fail_buffer_percent']/100))
            else:
                for key in ('breakout_level','failure_level','breakout_session','age_sessions','volume_ratio_at_break'):
                    pattern[key]=chosen.get(key)
        for key in ('range_low','range_high','breakout_level','failure_level'):
            value=pattern.get(key)
            if isinstance(value,float) and not math.isfinite(value):
                pattern.update(status='invalid',state='unavailable',reasons=['invalid_numeric_result'])
                for name in ('range_low','range_high','breakout_level','failure_level'):pattern[name]=None
                break
        if pattern['status']!='ready':missing.append(code)
        row=dict(inscode=code,symbol=item.get('symbol',code),sector_name=item.get('sector_name',''),
                 historical_close_rials=ctx.get('last_reference_close'),accumulation_json=json.dumps(pattern,ensure_ascii=False,allow_nan=False))
        rows.append(row)
    return dict(version=VERSION,generated_at=now,cutoff=day.isoformat(),scope='historical_only_no_live_entry',source=source,
                database=str(database),history_database=str(history_path),rows=rows,missing_codes=missing,
                checked=len(rows),ready=sum(json.loads(r['accumulation_json'])['status']=='ready' for r in rows),
                limitations=['No fresh quote or live entry confirmation is inferred. Original database rows and signals are unchanged.',
                             'Observed sessions and historical revisions are not a certified point-in-time exchange calendar.'])


def merge_reports(previous,updated):
    """Refresh changed symbols only; never recompute the entire universe per download."""
    if any(previous.get(k)!=updated.get(k) for k in ('cutoff','source','database','history_database')):
        raise ValueError('Historical report sources do not match')
    changes={row['inscode']:row for row in updated['rows']}
    merged=dict(previous)
    merged['rows']=[changes.pop(row['inscode'],row) for row in previous['rows']]
    if changes:raise ValueError('Unexpected symbols in incremental report')
    merged['generated_at']=updated['generated_at']
    merged['missing_codes']=[row['inscode'] for row in merged['rows'] if json.loads(row['accumulation_json'])['status']!='ready']
    merged['ready']=len(merged['rows'])-len(merged['missing_codes'])
    return merged
