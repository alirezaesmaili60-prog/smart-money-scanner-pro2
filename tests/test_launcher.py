import errno
from dataclasses import replace
from pathlib import Path

from filelock import FileLock
import pytest

from config import Settings
from launcher import LocalLauncher


class Process:
    def __init__(self):self.code=None;self.terminated=0;self.killed=0
    def poll(self):return self.code
    def terminate(self):self.terminated+=1;self.code=0
    def kill(self):self.killed+=1;self.code=-9


def manager(tmp_path,*,busy=False,healthy=True,factory=None,clock=None):
    calls=[]
    def spawn(command,**kwargs):
        process=Process()
        calls.append((command,kwargs,process))
        return process
    settings=replace(Settings(),database_path=tmp_path/'live.db',status_path=tmp_path/'status.json')
    launch=LocalLauncher(root=tmp_path,settings=settings,python='python-test',
                         popen=factory or spawn,busy_check=lambda port:busy,
                         health_check=lambda port:healthy,clock=clock)
    return launch,calls


def test_launcher_uses_local_commands_and_stops_only_owned_children(tmp_path):
    launch,calls=manager(tmp_path)
    launch.start(live=True,clock_source='provider')
    assert launch.state=='starting'
    assert '--live' in calls[0][0] and '--ack-local' in calls[0][0]
    assert calls[0][0][-2:]==['--clock-source','provider']
    assert '127.0.0.1' in calls[1][0] and '8501' in calls[1][0]
    assert all('shell' not in kwargs for _,kwargs,_ in calls)
    assert launch.poll()=='running'
    unrelated=Process()
    launch.stop();assert launch.poll()=='idle'
    assert all(p.terminated==1 for _,_,p in calls)
    assert unrelated.poll() is None
    assert all(kwargs['stdout'].closed for _,kwargs,_ in calls)


def test_demo_command_never_starts_live_polling(tmp_path):
    launch,calls=manager(tmp_path)
    launch.start(live=False)
    assert '--demo' in calls[0][0] and '--live' not in calls[0][0]
    launch.stop();launch.poll()


def test_busy_port_or_existing_engine_does_not_spawn_or_kill(tmp_path):
    launch,calls=manager(tmp_path,busy=True)
    with pytest.raises(RuntimeError,match='پورت'):
        launch.start()
    assert calls==[] and launch.state=='error'
    launch,calls=manager(tmp_path)
    with FileLock(str(tmp_path/'live.db')+'.engine.lock'):
        with pytest.raises(RuntimeError,match='موتور دیگری'):
            launch.start()
    assert calls==[]


def test_failed_second_spawn_cleans_up_first_child(tmp_path):
    owned=Process();calls=[]
    def spawn(command,**kwargs):
        calls.append(command)
        if len(calls)==2:raise OSError('synthetic failure')
        return owned
    launch,_=manager(tmp_path,factory=spawn)
    with pytest.raises(RuntimeError):launch.start()
    launch.poll()
    assert owned.terminated==1 and launch.state=='error'


def test_readiness_timeout_and_stubborn_process_are_bounded(tmp_path):
    now=[0]
    launch,calls=manager(tmp_path,healthy=False,clock=lambda:now[0])
    launch.start()
    for _,_,p in calls:p.terminate=lambda:None
    now[0]=46
    assert launch.poll()=='stopping'
    now[0]=62
    launch.poll();assert launch.poll()=='error'
    assert all(p.killed==1 for _,_,p in calls)


def test_second_launcher_does_not_touch_first_instance(tmp_path):
    first,calls=manager(tmp_path)
    second,second_calls=manager(tmp_path)
    first.start()
    try:
        with pytest.raises(RuntimeError):second.start()
        assert second_calls==[]
        assert all(p.poll() is None for _,_,p in calls)
    finally:first.stop();first.poll()

class ProbeSocket:
    def __init__(self, code=None):self.code=code;self.options=[];self.address=None;self.closed=False
    def __enter__(self):return self
    def __exit__(self,*args):self.closed=True
    def setsockopt(self,*args):self.options.append(args)
    def bind(self,address):
        self.address=address
        if self.code is not None:raise OSError(self.code,'bind failed')


def test_free_port_uses_bind_without_connect(monkeypatch):
    import launcher
    probe=ProbeSocket()
    monkeypatch.setattr(launcher.socket,'socket',lambda *args:probe)
    def unexpected(*args,**kwargs):raise AssertionError('must not connect')
    monkeypatch.setattr(launcher.socket,'create_connection',unexpected)
    assert launcher.port_in_use(8501) is False
    assert probe.address==('127.0.0.1',8501) and probe.closed


@pytest.mark.parametrize('code',[errno.EADDRINUSE,10048])
def test_busy_port_bind_codes(monkeypatch,code):
    import launcher
    probe=ProbeSocket(code)
    monkeypatch.setattr(launcher.socket,'socket',lambda *args:probe)
    assert launcher.port_in_use(8501) is True
    assert probe.closed


def test_port_check_keeps_windows_permission_error_visible(monkeypatch):
    import launcher
    probe=ProbeSocket(10013)
    monkeypatch.setattr(launcher.socket,'socket',lambda *args:probe)
    with pytest.raises(RuntimeError,match='10013'):launcher.port_in_use(8501)


def test_windows_probe_uses_exclusive_bind(monkeypatch):
    import launcher
    probe=ProbeSocket()
    monkeypatch.setattr(launcher.os,'name','nt')
    monkeypatch.setattr(launcher.socket,'SO_EXCLUSIVEADDRUSE',-5,raising=False)
    monkeypatch.setattr(launcher.socket,'socket',lambda *args:probe)
    assert launcher.port_in_use(8501) is False
    assert probe.options==[(launcher.socket.SOL_SOCKET,-5,1)]


def test_reference_budget_reaches_both_owned_processes_without_mutating_parent(tmp_path,monkeypatch):
    monkeypatch.setenv('TSE_ENTRY_ORDER_TOMANS','100000000')
    import os
    launch,calls=manager(tmp_path)
    try:
        launch.start(entry_order_tomans=20_000_000)
        assert len(calls)==2
        assert all(kwargs['env']['TSE_ENTRY_ORDER_TOMANS']=='20000000' for _,kwargs,_ in calls)
        assert os.environ['TSE_ENTRY_ORDER_TOMANS']=='100000000'
    finally:launch.stop();launch.poll()


@pytest.mark.parametrize('amount',[0,-1,True,float('nan'),float('inf'),'100'])
def test_bad_reference_budget_spawns_no_processes(tmp_path,amount):
    launch,calls=manager(tmp_path)
    with pytest.raises(ValueError):launch.start(entry_order_tomans=amount)
    assert calls==[]
