"""Lifecycle persistence uses synthetic metrics only, never network traffic."""
from datetime import datetime,timedelta,timezone
import json
from types import SimpleNamespace

import pytest

from database import Database
from lifecycle import decide_state

AT=datetime(2026,11,4,7,tzinfo=timezone.utc)


def settings(path):
    return SimpleNamespace(database_path=path,second_wave_minutes=30,second_wave_growth=.5,
                           second_wave_min_increment=1e9,retention_days=30,max_data_age_seconds=90)


def batch(at=AT, *, level='insufficient_data', eligible=True, flow=1e9, quality='ok', queue='clear', inflow=5e9,code='1'):
    metric=SimpleNamespace(timestamp=at,inscode=code,symbol='نمونه',sector_code='27',sector_name='نمونه',
        last_price=10000.,buyer_power=3.,per_capita_buy=60e6,volume_ratio=2.,net_real_inflow=inflow,
        smart_score=88.,net_real_volume=inflow*10/10000,inflow_5m=flow,inflow_10m=flow,
        change_percent=1.,queue_status=queue,quality=quality,eligible=eligible,reason='thresholds',
        level_one_confirmation=level,level_one_reasons='sample_reason')
    return SimpleNamespace(stocks=[metric],sectors=[])


def test_creation_upgrade_frozen_original_restart_and_outbox(tmp_path):
    config=settings(tmp_path/'test.db');db=Database(config)
    original=db.persist(batch(),source='live')[0]
    assert db.latest_signal_states()[0]['state']=='initial'
    assert db.signal_events()[0]['alert_status']=='disabled'
    assert db.pending_signal_events()==[]
    upgraded=batch(AT+timedelta(seconds=30),level='confirmed')
    assert db.persist(upgraded,source='live')==[]
    events=db.signal_events()
    assert [e['event_type'] for e in events]==['upgrade','created']
    assert events[0]['previous_state']=='initial'
    assert events[0]['state']=='confirmed' and events[0]['alert_status']=='pending'
    assert json.loads(events[0]['evidence_json'])['level_one_confirmation']=='confirmed'
    saved=db.read_table('buy_signals')[0]
    assert saved['timestamp']==original['timestamp']
    assert saved['level_one_confirmation']=='insufficient_data'
    db.close();db=Database(config)
    assert db.persist(upgraded,source='live')==[]
    assert len(db.signal_events())==2
    assert len(db.pending_signal_events())==1
    event=db.pending_signal_events()[0]
    db.set_event_alert_status(event['id'],'sent')
    assert db.pending_signal_events()==[]
    db.close()


def test_created_confirmed_does_not_duplicate_original_telegram(tmp_path):
    db=Database(settings(tmp_path/'test.db'))
    assert len(db.persist(batch(level='confirmed')))==1
    event=db.signal_events()[0]
    assert event['state']=='confirmed' and event['event_type']=='created'
    assert event['alert_status']=='disabled' and db.pending_signal_events()==[]
    db.close()


def test_weakening_reconfirmation_invalidation_terminal_and_zero_flow(tmp_path):
    db=Database(settings(tmp_path/'test.db'))
    db.persist(batch(level='confirmed'))
    db.persist(batch(AT+timedelta(seconds=30),eligible=False,flow=0))
    assert db.latest_signal_states()[0]['state']=='weakened'  # zero is not negative
    db.persist(batch(AT+timedelta(seconds=60),level='confirmed'))
    assert db.latest_signal_states()[0]['state']=='confirmed'
    db.persist(batch(AT+timedelta(seconds=90),eligible=False,flow=-1))
    assert db.latest_signal_states()[0]['state']=='invalidated'
    count=len(db.signal_events())
    db.persist(batch(AT+timedelta(seconds=120),level='confirmed'))
    assert db.latest_signal_states()[0]['state']=='invalidated'
    assert len(db.signal_events())==count
    db.close()


def test_unknown_quality_is_not_observed_negative_evidence(tmp_path):
    db=Database(settings(tmp_path/'test.db'))
    db.persist(batch(level='confirmed'))
    db.persist(batch(AT+timedelta(seconds=30),eligible=False,flow=-10,quality='stale_data',queue='locked'))
    row=db.latest_signal_states()[0]
    assert row['state']=='weakened' and row['reason'].startswith('data_unavailable')
    db.close()


def test_missing_stale_and_expiry_keep_observation_time(tmp_path):
    db=Database(settings(tmp_path/'test.db'))
    db.persist(batch(level='confirmed'))
    db.expire_signal_states(AT+timedelta(seconds=91))
    row=db.latest_signal_states()[0]
    assert row['state']=='weakened' and row['last_observed_at']==AT
    assert row['level_one_confirmation']=='unavailable'
    assert row['timestamp']==AT+timedelta(seconds=91)
    assert json.loads(row['evidence_json'])['no_new_market_observation'] is True
    count=len(db.signal_events())
    db.expire_signal_states(AT+timedelta(seconds=100))
    assert len(db.signal_events())==count
    # New source timestamp can lag assessment time and still recover.
    db.persist(batch(AT+timedelta(seconds=95),level='confirmed'),assessment_at=AT+timedelta(seconds=101))
    row=db.latest_signal_states()[0]
    assert row['state']=='confirmed' and row['last_observed_at']==AT+timedelta(seconds=95)
    db.expire_signal_states(AT+timedelta(hours=3),close_session=True)
    assert db.latest_signal_states()[0]['state']=='expired'
    db.close()


def test_absent_symbol_and_day_rollover(tmp_path):
    db=Database(settings(tmp_path/'test.db'))
    db.persist(batch(level='confirmed'))
    db.persist(batch(AT+timedelta(seconds=91),code='2'))
    old=next(s for s in db.latest_signal_states() if s['inscode']=='1')
    assert old['state']=='weakened' and old['reason']=='data_unavailable:missing_symbol'
    db.expire_signal_states(AT+timedelta(days=1))
    assert all(row['state']=='expired' for row in db.latest_signal_states())
    db.close()


def test_wave2_gets_own_state_and_supersedes_previous_active_wave(tmp_path):
    db=Database(settings(tmp_path/'test.db'))
    first=db.persist(batch(level='confirmed'))[0]
    second=db.persist(batch(AT+timedelta(minutes=31),level='confirmed',inflow=8e9))[0]
    assert second['wave']==2
    rows={s['signal_id']:s for s in db.latest_signal_states()}
    assert rows[first['id']]['state']=='expired'
    assert rows[first['id']]['reason']=='superseded_by_new_wave'
    assert rows[second['id']]['state']=='confirmed'
    db.close()


def test_legacy_signal_is_not_backdated_and_out_of_order_does_not_mutate(tmp_path):
    db=Database(settings(tmp_path/'test.db'))
    original=db.persist(batch())[0]
    with db.engine.begin() as conn:
        conn.exec_driver_sql('DELETE FROM signal_events')
        conn.exec_driver_sql('DELETE FROM signal_states')
    new=AT+timedelta(seconds=30)
    db.persist(batch(new,level='confirmed'))
    event=db.signal_events()[0]
    assert event['event_type']=='legacy_observed' and event['timestamp']==new
    assert event['alert_status']=='disabled' and event['signal_id']==original['id']
    rows=db.latest_signal_states();events=db.signal_events()
    db.persist(batch(AT+timedelta(seconds=10),eligible=False,flow=-1))
    assert db.latest_signal_states()==rows and db.signal_events()==events
    db.close()


def test_cleanup_cascades_but_preserves_pending_upgrade(tmp_path):
    db=Database(settings(tmp_path/'test.db'))
    original=db.persist(batch())[0]
    db.set_alert_status(original['id'],'sent')
    db.persist(batch(AT+timedelta(seconds=30),level='confirmed'))
    db.cleanup(AT+timedelta(days=31))
    assert len(db.read_table('buy_signals'))==1
    pending=db.pending_signal_events()[0]
    db.set_event_alert_status(pending['id'],'sent')
    db.cleanup(AT+timedelta(days=31))
    assert db.read_table('buy_signals')==[]
    assert db.latest_signal_states()==[] and db.signal_events()==[]
    with pytest.raises(ValueError):db.set_event_alert_status(1,'nope')
    db.close()


def test_legacy_bootstrap_requires_new_valid_observation(tmp_path):
    db=Database(settings(tmp_path/'test.db'))
    db.persist(batch())
    with db.engine.begin() as conn:
        conn.exec_driver_sql('DELETE FROM signal_events')
        conn.exec_driver_sql('DELETE FROM signal_states')
    db.persist(batch(level='confirmed'))
    assert db.latest_signal_states()==[]
    db.persist(batch(AT+timedelta(seconds=30),level='confirmed',quality='stale_data',eligible=False))
    assert db.latest_signal_states()==[]
    db.persist(batch(AT+timedelta(seconds=60),level='confirmed'))
    assert db.signal_events()[0]['event_type']=='legacy_observed'
    assert db.signal_events()[0]['timestamp']==AT+timedelta(seconds=60)
    db.close()


def test_alert_guard_rejects_missing_demo_stale_and_outside_session(tmp_path):
    from config import Settings
    db=Database(Settings(database_path=tmp_path/'test.db'))
    assert db.alert_is_current(1,now=AT) is False
    signal=db.persist(batch(),source='live')[0]
    assert db.alert_is_current(signal['id'],now=AT+timedelta(seconds=30)) is True
    assert db.alert_is_current(signal['id'],now=AT+timedelta(seconds=91)) is False
    assert db.alert_is_current(signal['id'],now=AT-timedelta(seconds=16)) is False
    assert db.alert_is_current(signal['id'],now=AT+timedelta(hours=3)) is False
    assert db.alert_is_current(signal['id'],now=AT+timedelta(days=1)) is False
    db.close()
    demo=Database(Settings(database_path=tmp_path/'demo.db'))
    signal=demo.persist(batch(),source='demo')[0]
    assert demo.alert_is_current(signal['id'],now=AT) is False
    demo.close()


@pytest.mark.parametrize('terminal',['invalidated','expired','weakened'])
def test_alert_guard_rejects_nonactionable_state_even_with_fresh_observation(tmp_path,terminal):
    from config import Settings
    db=Database(Settings(database_path=tmp_path/'test.db'))
    signal=db.persist(batch(level='confirmed'),source='live')[0]
    if terminal=='invalidated':
        db.persist(batch(AT+timedelta(seconds=30),eligible=False,flow=-1),source='live')
    elif terminal=='weakened':
        db.persist(batch(AT+timedelta(seconds=30),eligible=False,quality='stale_data'),source='live')
    else:
        db.expire_signal_states(AT+timedelta(seconds=30),close_session=True)
    assert db.latest_signal_states()[0]['state']==terminal
    assert db.alert_is_current(signal['id'],now=AT+timedelta(seconds=31)) is False
    db.close()


def test_old_pending_upgrade_suppressed_after_reconfirmation_and_settled_event(tmp_path):
    from config import Settings
    db=Database(Settings(database_path=tmp_path/'test.db'))
    signal=db.persist(batch(),source='live')[0]
    db.persist(batch(AT+timedelta(seconds=30),level='confirmed'),source='live')
    first=db.pending_signal_events()[0]
    assert db.alert_is_current(signal['id'],event_id=first['id'],now=AT+timedelta(seconds=31))
    db.persist(batch(AT+timedelta(seconds=60),eligible=False,flow=0),source='live')
    assert not db.alert_is_current(signal['id'],event_id=first['id'],now=AT+timedelta(seconds=61))
    db.persist(batch(AT+timedelta(seconds=90),level='confirmed'),source='live')
    events=db.pending_signal_events()
    latest=next(event for event in events if event['id']!=first['id'])
    assert len(events)==2  # Read-only check never mutates the durable outbox.
    assert not db.alert_is_current(signal['id'],event_id=first['id'],now=AT+timedelta(seconds=91))
    assert db.alert_is_current(signal['id'],event_id=latest['id'],now=AT+timedelta(seconds=91))
    assert not db.alert_is_current(signal['id']+1,event_id=latest['id'],now=AT+timedelta(seconds=91))
    db.set_event_alert_status(latest['id'],'sent')
    assert not db.alert_is_current(signal['id'],event_id=latest['id'],now=AT+timedelta(seconds=91))
    db.close()
