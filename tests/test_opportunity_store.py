from dataclasses import replace
from datetime import timedelta
import json

from config import Settings
from opportunities import assess_batch
from opportunity_store import OpportunityStore,read_opportunities
from opportunity_helpers import AT,batch,metric,breakout


def settings(tmp_path):return replace(Settings(),database_path=tmp_path/'test.db',telegram_token='mock-only',telegram_chat_id='mock-only')


def push(store,at=AT,**changes):
    result=assess_batch(batch(at,**changes),store.settings,source='live',now=at)
    store.persist(result);return result


def test_episode_restart_event_dedup_and_immutable_evidence(tmp_path):
    s=settings(tmp_path);store=OpportunityStore(s)
    try:
        push(store)
        initial=store.db.execute('SELECT initial_json FROM opportunity_episodes').fetchone()[0]
        assert len(store.pending_alerts())==1
        first=store.pending_alerts()[0]
        assert first['kind']=='entry' and store.alert_is_current(first['id'],now=AT)
        push(store)
        assert store.db.execute('SELECT COUNT(*) FROM opportunity_events').fetchone()[0]==1
        assert store.db.execute('SELECT COUNT(*) FROM opportunity_cycles').fetchone()[0]==1
    finally:store.close()
    store=OpportunityStore(s)
    try:
        push(store,AT+timedelta(seconds=30))
        assert store.db.execute('SELECT COUNT(*) FROM opportunity_events').fetchone()[0]==1
        assert store.db.execute('SELECT initial_json FROM opportunity_episodes').fetchone()[0]==initial
        assert store.priority_codes(AT)==['1']
    finally:store.close()


def test_missing_status_is_not_invalidation_and_recovery_does_not_repeat_entry_alert(tmp_path):
    store=OpportunityStore(settings(tmp_path))
    try:
        push(store)
        push(store,AT+timedelta(seconds=30),quality='not_verified_tradable')
        row=store.db.execute('SELECT * FROM opportunity_episodes').fetchone()
        assert row['stage']=='watch'
        push(store,AT+timedelta(seconds=60))
        assert store.db.execute('SELECT stage FROM opportunity_episodes').fetchone()[0]=='entry'
        events=store.db.execute('SELECT * FROM opportunity_events').fetchall()
        assert sum(row['kind']=='entry' for row in events)==1
        assert sum(row['notify'] for row in events)==1
        assert events[-1]['kind']=='recovered'
    finally:store.close()


def test_pressure_requires_distinct_observations_and_new_opportunity_after_cooldown(tmp_path):
    store=OpportunityStore(settings(tmp_path))
    try:
        push(store);first_id=store.db.execute('SELECT id FROM opportunity_episodes').fetchone()[0]
        for tick in (1,2):
            push(store,AT+timedelta(seconds=30*tick),inflow_5m=-1)
            assert store.db.execute('SELECT stage FROM opportunity_episodes').fetchone()[0]=='weakened'
        push(store,AT+timedelta(seconds=90),inflow_5m=-1)
        assert store.db.execute('SELECT stage FROM opportunity_episodes').fetchone()[0]=='invalidated'
        assert not store.alert_is_current(store.pending_alerts()[0]['id'],now=AT+timedelta(seconds=90))
        push(store,AT+timedelta(minutes=2))
        assert store.db.execute('SELECT COUNT(*) FROM opportunity_episodes').fetchone()[0]==1
        push(store,AT+timedelta(minutes=32))
        rows=store.db.execute('SELECT * FROM opportunity_episodes ORDER BY id').fetchall()
        assert len(rows)==2 and rows[0]['id']==first_id and rows[0]['stage']=='invalidated'
        assert rows[1]['stage']=='entry' and rows[1]['sequence']==2
        assert len(read_opportunities(store.path,'live')['episodes'])==1
    finally:store.close()


def test_source_day_staleness_and_readonly_legacy_handling(tmp_path):
    s=settings(tmp_path)
    assert not read_opportunities(s.database_path,'live')['available']
    assert not s.database_path.exists()
    store=OpportunityStore(s)
    try:
        push(store)
        assert read_opportunities(store.path,'demo')['episodes']==[]
        store.tick(AT+timedelta(seconds=91),source='live')
        assert store.db.execute('SELECT stage FROM opportunity_episodes').fetchone()[0]=='insufficient_data'
        assert not store.alert_is_current(1,now=AT+timedelta(seconds=91))
        store.tick(AT+timedelta(hours=3),source='live',close_session=True)
        assert store.db.execute('SELECT stage FROM opportunity_episodes').fetchone()[0]=='expired'
        data=read_opportunities(store.path,'live')
        assert data['cycle']['counts']['flow.entry']==1
        assert data['events'][0]['kind']=='expired'
    finally:store.close()


def test_absent_symbol_and_out_of_order_evidence_cannot_keep_or_revive_entry(tmp_path):
    store=OpportunityStore(settings(tmp_path))
    try:
        push(store)
        later=AT+timedelta(seconds=30)
        result=assess_batch(batch(later,metrics=[]),store.settings,source='live',now=later)
        store.persist(result)
        assert store.db.execute('SELECT stage FROM opportunity_episodes').fetchone()[0]=='insufficient_data'
        push(store,later+timedelta(seconds=30),entry={'asof':(AT-timedelta(seconds=1)).isoformat()},inflow_5m=-1)
        assert store.db.execute('SELECT stage FROM opportunity_episodes').fetchone()[0]=='insufficient_data'
    finally:store.close()


def test_breakout_and_flow_are_distinct_episodes_with_independent_failure(tmp_path):
    store=OpportunityStore(settings(tmp_path))
    try:
        push(store,pattern=breakout())
        assert store.db.execute('SELECT COUNT(*) FROM opportunity_episodes').fetchone()[0]==2
        later=AT+timedelta(seconds=30)
        push(store,later,pattern=breakout(later,state='breakout_failed'))
        stages={row['route']:row['stage'] for row in store.db.execute('SELECT * FROM opportunity_episodes')}
        assert stages=={'flow':'entry','breakout':'invalidated'}
        assert 'fixed_breakout_level_lost' in json.loads(store.db.execute("SELECT payload_json FROM opportunity_episodes WHERE route='breakout'").fetchone()[0])['reasons']
    finally:store.close()


def test_detection_alert_then_entry_are_distinct_once_and_policy_change_stales_old_outbox(tmp_path):
    store=OpportunityStore(settings(tmp_path))
    try:
        push(store,entry={'best_ask_value_tomans':None})
        assert store.pending_alerts()[0]['kind']=='flow_confirmed'
        later=AT+timedelta(seconds=30)
        push(store,later)
        assert [row['kind'] for row in store.pending_alerts()]==['flow_confirmed','entry']
        assert store.alert_is_current(store.pending_alerts()[-1]['id'],now=later)
        store.settings=replace(store.settings,buyer_power_min=3.5)
        assert not store.alert_is_current(store.pending_alerts()[-1]['id'],now=later)
    finally:store.close()


def test_cleanup_does_not_reuse_notification_ids(tmp_path):
    store=OpportunityStore(settings(tmp_path))
    try:
        push(store)
        push(store,AT+timedelta(seconds=30),queue_status='locked')
        old_max=store.db.execute('SELECT MAX(id) FROM opportunity_events').fetchone()[0]
        store.db.execute("UPDATE opportunity_events SET alert_status='disabled'")
        later=AT+timedelta(days=31)
        store.cleanup(later)
        assert store.db.execute('SELECT COUNT(*) FROM opportunity_episodes').fetchone()[0]==0
        push(store,later)
        assert store.db.execute('SELECT MIN(id) FROM opportunity_events').fetchone()[0]>old_max
    finally:store.close()
