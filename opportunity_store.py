"""Additive, restart-safe opportunity episodes, event outbox and funnel history.

Legacy signal rows are never updated here. UI reads are genuinely read-only;
only the local engine creates/migrates these tables and publishes observations.
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

from filelock import FileLock

from config import TEHRAN
from opportunities import VERSION, clean, stamp, rules, session_open

TERMINAL = {'invalidated', 'expired'}


def iso(at):
    value=stamp(at)
    if value is None:raise ValueError('Opportunity timestamps must be aware')
    return value.isoformat(timespec='microseconds')


def encode(value):return json.dumps(clean(value),ensure_ascii=False,allow_nan=False,separators=(',',':'))


class OpportunityStore:
    def __init__(self,settings):
        self.settings=settings
        self.path=Path(settings.database_path).resolve()
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(self.path,timeout=30,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('PRAGMA journal_mode=WAL')
        with FileLock(str(self.path)+'.schema.lock',timeout=30):
            self.db.executescript('''
                CREATE TABLE IF NOT EXISTS opportunity_episodes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, trading_day TEXT NOT NULL,
                    inscode TEXT NOT NULL, symbol TEXT NOT NULL, route TEXT NOT NULL,
                    sequence INTEGER NOT NULL, stage TEXT NOT NULL, started_at TEXT NOT NULL,
                    stage_at TEXT NOT NULL, last_observed_at TEXT, checked_at TEXT NOT NULL,
                    initial_json TEXT NOT NULL, payload_json TEXT NOT NULL,
                    bad_cycles INTEGER NOT NULL DEFAULT 0, entry_announced INTEGER NOT NULL DEFAULT 0,
                    confirmed_announced INTEGER NOT NULL DEFAULT 0, weak_announced INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(source,trading_day,inscode,route,sequence));
                CREATE INDEX IF NOT EXISTS ix_opportunity_lookup ON opportunity_episodes(source,trading_day,inscode,route,id);
                CREATE TABLE IF NOT EXISTS opportunity_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, episode_id INTEGER NOT NULL REFERENCES opportunity_episodes(id) ON DELETE CASCADE,
                    source TEXT NOT NULL, inscode TEXT NOT NULL, symbol TEXT NOT NULL, route TEXT NOT NULL,
                    timestamp TEXT NOT NULL, observed_at TEXT, kind TEXT NOT NULL, stage TEXT NOT NULL,
                    payload_json TEXT NOT NULL, notify INTEGER NOT NULL, alert_status TEXT NOT NULL,
                    UNIQUE(episode_id,timestamp,kind));
                CREATE INDEX IF NOT EXISTS ix_opportunity_outbox ON opportunity_events(alert_status,id);
                CREATE TABLE IF NOT EXISTS opportunity_cycles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, batch_at TEXT NOT NULL,
                    timestamp TEXT NOT NULL, report_json TEXT NOT NULL, UNIQUE(source,batch_at));
            ''')

    def close(self):self.db.close()

    def _event(self,episode,payload,kind,at,notify):
        status=('pending' if notify and episode['source']=='live' and self.settings.telegram_token
                and self.settings.telegram_chat_id else 'disabled')
        self.db.execute('''INSERT OR IGNORE INTO opportunity_events
            (episode_id,source,inscode,symbol,route,timestamp,observed_at,kind,stage,payload_json,notify,alert_status)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
            (episode['id'],episode['source'],episode['inscode'],episode['symbol'],episode['route'],iso(at),
             payload.get('observed_at'),kind,payload['stage'],encode(payload),int(notify),status))

    def _update(self,identifier,values):
        names=list(values)
        self.db.execute('UPDATE opportunity_episodes SET '+','.join(name+'=?' for name in names)+' WHERE id=?',
                        [values[name] for name in names]+[identifier])

    def _age(self,at,source,close_session=False):
        day=at.astimezone(TEHRAN).date().isoformat()
        records=self.db.execute("SELECT * FROM opportunity_episodes WHERE source=? AND stage NOT IN ('expired','invalidated')",(source,)).fetchall()
        for raw in records:
            row=dict(raw)
            if iso(at)<=row['checked_at']:continue
            old=stamp(row['last_observed_at'])
            closed=row['trading_day']<day or close_session and row['trading_day']==day
            stale=old is None or (at-old).total_seconds()>self.settings.max_data_age_seconds
            if not closed and (not stale or row['stage']=='insufficient_data'):continue
            payload=json.loads(row['payload_json'])
            payload.update(stage='expired' if closed else 'insufficient_data',detection_confirmed=False,
                           timestamp=iso(at),reasons=['session_closed' if closed else 'observation_stale'])
            self._update(row['id'],dict(stage=payload['stage'],stage_at=iso(at),checked_at=iso(at),payload_json=encode(payload)))
            self._event(row,payload,'expired' if closed else 'data_unavailable',at,closed and bool(row['entry_announced']))

    def tick(self,at,*,source,close_session=False):
        if source not in {'live','demo'}:raise ValueError('Unknown source')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            self._age(at,source,close_session)
            self.db.commit()
        except Exception:self.db.rollback();raise

    def persist(self,assessment):
        at=stamp(assessment['timestamp']);source=assessment['source']
        if at is None or source not in {'live','demo'}:raise ValueError('Invalid opportunity assessment')
        created=[];seen=set()
        self.db.execute('BEGIN IMMEDIATE')
        try:
            # Age absent/stale rows after observing this batch, avoiding false
            # downgrade/recovery transitions on an otherwise valid delayed poll.
            report={key:value for key,value in assessment.items() if key!='rows'}
            self.db.execute('INSERT OR IGNORE INTO opportunity_cycles(source,batch_at,timestamp,report_json) VALUES(?,?,?,?)',
                            (source,iso(assessment['batch_at']),iso(at),encode(report)))
            for incoming in assessment['rows']:
                payload=dict(incoming)
                if payload['source']!=source or payload['route'] not in {'flow','breakout'}:raise ValueError('Mixed opportunity provenance')
                code=payload['inscode'];route=payload['route'];day=payload['trading_day']
                key=(code,route);seen.add(key)
                raw=self.db.execute('''SELECT * FROM opportunity_episodes WHERE source=? AND trading_day=?
                    AND inscode=? AND route=? ORDER BY sequence DESC LIMIT 1''',(source,day,code,route)).fetchone()
                row=dict(raw) if raw else None
                observed=stamp(payload.get('observed_at'))
                if row and iso(at)<=row['checked_at']:continue
                if row and observed and row['last_observed_at'] and observed<stamp(row['last_observed_at']):
                    payload.update(stage='insufficient_data',detection_confirmed=False,reasons=['out_of_order_symbol_observation'])
                newer=(observed is not None and (not row or not row['last_observed_at'] or observed>stamp(row['last_observed_at'])))
                if row and row['stage'] in TERMINAL:
                    cooldown=timedelta(minutes=self.settings.second_wave_minutes)
                    if not (payload['detection_confirmed'] and payload['stage'] in {'entry','watch'} and newer
                            and at-stamp(row['stage_at'])>=cooldown):continue
                    sequence=row['sequence']+1;row=None
                else:sequence=row['sequence'] if row else 1
                if row is None:
                    if not payload['interesting'] or payload['stage'] in TERMINAL:continue
                    values=(source,day,code,payload['symbol'],route,sequence,payload['stage'],iso(at),iso(at),
                            iso(observed) if observed else None,iso(at),encode(payload),encode(payload))
                    cursor=self.db.execute('''INSERT INTO opportunity_episodes
                        (source,trading_day,inscode,symbol,route,sequence,stage,started_at,stage_at,last_observed_at,checked_at,initial_json,payload_json)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',values)
                    row=dict(self.db.execute('SELECT * FROM opportunity_episodes WHERE id=?',(cursor.lastrowid,)).fetchone())
                    created.append(row['id']);new=True
                else:new=False
                # Repeating one quote cannot count as multiple confirmations or
                # restore an opportunity on a reordered/duplicated source tick.
                if not new and not newer and payload['stage'] in {'entry','watch'}:continue
                old_payload=json.loads(row['payload_json'])
                target=payload['stage'];bad=0
                if target=='invalidated' and not payload.get('immediate_invalidation'):
                    bad=row['bad_cycles']+int(newer)
                    if bad<self.settings.confirmation_cycles:
                        target='weakened';payload['reasons'].append('selling_pressure_confirmation_pending')
                payload['stage']=target
                changed=new or target!=row['stage']
                upgraded=payload['detection_confirmed'] and not old_payload.get('detection_confirmed')
                entry_announced=row['entry_announced'];confirmed_announced=row['confirmed_announced'];weak_announced=row['weak_announced']
                kind=None;notify=False
                if target=='entry' and not entry_announced:
                    kind='entry';notify=True;entry_announced=confirmed_announced=1
                elif payload['detection_confirmed'] and not confirmed_announced:
                    kind='flow_confirmed';notify=True;confirmed_announced=1
                elif changed or upgraded:
                    kind=('created' if new else 'recovered' if target=='entry' else target)
                    if target in {'invalidated','expired'}:notify=bool(row['entry_announced'] or row['confirmed_announced'])
                    elif target=='weakened' and not weak_announced:
                        notify=bool(row['entry_announced']);weak_announced=1
                values=dict(stage=target,payload_json=encode(payload),checked_at=iso(at),bad_cycles=bad,
                            entry_announced=entry_announced,confirmed_announced=confirmed_announced,weak_announced=weak_announced)
                if changed:values['stage_at']=iso(at)
                if newer or new:values['last_observed_at']=iso(observed) if observed else None
                self._update(row['id'],values)
                if kind:self._event(row,payload,kind,at,notify)
            # An absent instrument cannot remain an active reassuring entry.
            for raw in self.db.execute("SELECT * FROM opportunity_episodes WHERE source=? AND stage IN ('entry','watch','weakened')",(source,)).fetchall():
                row=dict(raw)
                if (row['inscode'],row['route']) in seen or iso(at)<=row['checked_at']:continue
                payload=json.loads(row['payload_json'])
                payload.update(stage='insufficient_data',timestamp=iso(at),detection_confirmed=False,reasons=['symbol_missing_from_batch'])
                self._update(row['id'],dict(stage='insufficient_data',stage_at=iso(at),checked_at=iso(at),payload_json=encode(payload)))
                self._event(row,payload,'data_unavailable',at,False)
            self._age(at,source)
            self.db.commit()
        except Exception:self.db.rollback();raise
        return created

    def priority_codes(self,at,source='live'):
        day=at.astimezone(TEHRAN).date().isoformat()
        rows=self.db.execute("SELECT inscode,stage,payload_json FROM opportunity_episodes WHERE source=? AND trading_day=? AND stage NOT IN ('expired','invalidated') ORDER BY CASE stage WHEN 'entry' THEN 0 ELSE 1 END,id DESC",(source,day)).fetchall()
        result=[]
        for row in rows:
            payload=json.loads(row['payload_json'])
            if (payload.get('detection_confirmed') or payload.get('interesting')) and row['inscode'] not in result:result.append(row['inscode'])
        return result

    def pending_alerts(self,limit=100):
        return [dict(row,_kind='opportunity_event') for row in self.db.execute(
            "SELECT * FROM opportunity_events WHERE alert_status='pending' ORDER BY id LIMIT ?",(limit,))]

    def set_alert_status(self,identifier,status):
        if status not in {'pending','sent','failed','disabled'}:raise ValueError('Invalid alert status')
        self.db.execute('UPDATE opportunity_events SET alert_status=? WHERE id=?',(status,identifier))

    def alert_is_current(self,identifier,*,now=None):
        now=now or datetime.now(timezone.utc)
        event=self.db.execute('SELECT * FROM opportunity_events WHERE id=?',(identifier,)).fetchone()
        if not event or event['source']!='live' or event['alert_status']!='pending':return False
        age=(now-stamp(event['timestamp'])).total_seconds()
        if not -self.settings.max_source_skew_seconds<=age<=self.settings.max_data_age_seconds:return False
        episode=self.db.execute('SELECT * FROM opportunity_episodes WHERE id=?',(event['episode_id'],)).fetchone()
        if not episode:return False
        if event['kind'] in {'invalidated','expired','weakened'}:
            return episode['stage']==event['stage']
        if not session_open(self.settings,now) or episode['trading_day']!=now.astimezone(TEHRAN).date().isoformat():return False
        observed=stamp(episode['last_observed_at'])
        if observed is None or not -self.settings.max_source_skew_seconds<=(now-observed).total_seconds()<=self.settings.max_data_age_seconds:return False
        payload=json.loads(episode['payload_json'])
        frozen=json.loads(event['payload_json'])
        fingerprint=rules(self.settings)['fingerprint']
        if payload.get('rules',{}).get('fingerprint')!=fingerprint or frozen.get('rules',{}).get('fingerprint')!=fingerprint:return False
        return (episode['stage']=='entry' if event['kind']=='entry' else
                episode['stage'] in {'entry','watch'} and payload.get('detection_confirmed') is True)

    def cleanup(self,at):
        cutoff=iso(at-timedelta(days=self.settings.retention_days))
        self.db.execute("DELETE FROM opportunity_episodes WHERE checked_at<? AND stage IN ('expired','invalidated') AND id NOT IN (SELECT episode_id FROM opportunity_events WHERE alert_status='pending')",(cutoff,))
        self.db.execute('DELETE FROM opportunity_cycles WHERE timestamp<?',(cutoff,))


def read_opportunities(path,source,limit=2000):
    """No initialization, migrations or network from the dashboard reader."""
    empty=dict(available=False,episodes=[],events=[],cycle=None,total=0)
    path=Path(path).resolve()
    if source not in {'live','demo'} or not path.is_file():return empty
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2) as db:
        db.row_factory=sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='opportunity_episodes'").fetchone():return empty
        db.execute('BEGIN')
        day=db.execute('SELECT MAX(trading_day) FROM opportunity_episodes WHERE source=?',(source,)).fetchone()[0]
        query='''SELECT o.* FROM opportunity_episodes o JOIN
            (SELECT inscode,route,MAX(id) AS last_id FROM opportunity_episodes WHERE source=? AND trading_day=? GROUP BY inscode,route) x
            ON o.id=x.last_id ORDER BY CASE o.stage WHEN 'entry' THEN 0 WHEN 'watch' THEN 1 ELSE 2 END,o.id DESC'''
        records=[dict(row) for row in db.execute(query,(source,day))] if day else []
        events=[dict(row) for row in db.execute('SELECT * FROM opportunity_events WHERE source=? ORDER BY id DESC LIMIT 300',(source,))]
        cycle=db.execute('SELECT report_json FROM opportunity_cycles WHERE source=? ORDER BY id DESC LIMIT 1',(source,)).fetchone()
        return dict(available=True,episodes=records[:limit],events=events,
                    cycle=json.loads(cycle[0]) if cycle else None,total=len(records))
