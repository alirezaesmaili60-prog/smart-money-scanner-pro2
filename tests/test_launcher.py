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

@pytest.mark.parametrize('code', [errno.ECONNREFUSED, 10061])
def test_free_port_accepts_posix_and_windows_refusal(monkeypatch, code):
    import launcher
    def refuse(*args, **kwargs):
        raise OSError(code, 'Connection refused')
    monkeypatch.setattr(launcher.socket, 'create_connection', refuse)
    assert launcher.port_in_use(8501) is False


def test_port_check_keeps_windows_permission_error_visible(monkeypatch):
    import launcher
    def denied(*args, **kwargs):
        raise OSError(10013, 'Permission denied')
    monkeypatch.setattr(launcher.socket, 'create_connection', denied)
    with pytest.raises(RuntimeError, match='10013'):
        launcher.port_in_use(8501)
