"""Separate free-cloud profile and one bounded shared collector per app instance.

No local environment paths/Telegram settings are inherited. Public browser input
never selects settings, files or process commands. The engine's existing file
lock also protects against simultaneous collectors after a resource reload.
"""
from dataclasses import dataclass, replace
from datetime import datetime,timezone
import atexit
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from filelock import FileLock,Timeout
from config import ROOT,Settings


@dataclass(frozen=True)
class CloudOptions:
    enabled: bool = True
    demo: bool = False
    poll_seconds: float = 30.
    order_tomans: float = 100_000_000.

    def __post_init__(self):
        if not isinstance(self.enabled,bool) or not isinstance(self.demo,bool):raise ValueError('Invalid cloud boolean')
        if isinstance(self.poll_seconds,bool) or not isinstance(self.poll_seconds,(int,float)) or not math.isfinite(self.poll_seconds) or not 30<=self.poll_seconds<=60:
            raise ValueError('Cloud polling must be between 30 and 60 seconds')
        if isinstance(self.order_tomans,bool) or not isinstance(self.order_tomans,(int,float)) or not math.isfinite(self.order_tomans) or not 0<self.order_tomans<=1e12:
            raise ValueError('Invalid cloud reference order')


def cloud_options(environ=None):
    env=os.environ if environ is None else environ
    def boolean(name,default):
        raw=str(env.get(name,str(default))).lower()
        if raw not in {'true','false','1','0'}:raise ValueError('Invalid '+name)
        return raw in {'true','1'}
    return CloudOptions(enabled=boolean('TSE_CLOUD_ENABLED',True),demo=boolean('TSE_CLOUD_DEMO',False),
        poll_seconds=float(env.get('TSE_CLOUD_POLL_SECONDS',30)),
        order_tomans=float(env.get('TSE_CLOUD_ORDER_TOMANS',100_000_000)))


def cloud_settings(options,root=None):
    folder=Path(root or ROOT/'.runtime'/'public_cloud').resolve()/('demo' if options.demo else 'live')
    return replace(Settings(),database_path=folder/'opportunities.db',status_path=folder/'status.json',
        recording_path=folder/'snapshots',evaluation_history_path=folder/'data'/'history.sqlite3',
        recording_enabled=False,retention_days=3,clock_source='provider',
        poll_interval_seconds=options.poll_seconds,entry_order_tomans=options.order_tomans)


def child_environment(options):
    env={name:value for name,value in os.environ.items() if not name.startswith('TSE_')}
    env.update(PYTHONUNBUFFERED='1',TSE_CLOUD_ENABLED=str(options.enabled).lower(),
        TSE_CLOUD_DEMO=str(options.demo).lower(),TSE_CLOUD_POLL_SECONDS=str(options.poll_seconds),
        TSE_CLOUD_ORDER_TOMANS=str(options.order_tomans))
    return env


def read_cloud_status(settings):
    try:
        value=json.loads(settings.status_path.read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}


class CloudEngine:
    def __init__(self,options,*,root=None,popen=None,clock=None):
        self.options=options
        self.settings=cloud_settings(options,root)
        self._popen=popen or subprocess.Popen
        self._clock=clock or time.monotonic
        self._mutex=threading.Lock()
        self.process=None
        self._next_start=0.
        self._failure=None
        atexit.register(self.close)

    def touch(self):
        with self._mutex:
            if not self.options.enabled:return 'disabled'
            if self.process is not None:
                if self.process.poll() is None:
                    status=read_cloud_status(self.settings)
                    return 'active' if status.get('engine_pid')==self.process.pid else 'starting'
                self.process=None
                self._failure='collector_exited'
                self._next_start=max(self._next_start,self._clock()+300)
            # A surviving child of an old Streamlit resource already owns this
            # isolated database. Never kill or duplicate that collector.
            self.settings.database_path.parent.mkdir(parents=True,exist_ok=True)
            lock=FileLock(str(self.settings.database_path)+'.engine.lock')
            try:lock.acquire(timeout=0)
            except Timeout:return 'shared'
            else:lock.release()
            if self._clock()<self._next_start:return 'backoff'
            try:
                self.process=self._popen([sys.executable,str(ROOT/'cloud_worker.py'),'--root',
                    str(self.settings.database_path.parent.parent)],cwd=str(ROOT),env=child_environment(self.options))
            except OSError:
                self._failure='collector_start_failed';self._next_start=self._clock()+300
                return 'backoff'
            self._failure=None
            return 'starting'

    def close(self):
        with self._mutex:
            child=self.process
            if child is not None and child.poll() is None:
                child.terminate()
                try:child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill();child.wait(timeout=5)
            self.process=None


_registry_lock=threading.Lock()
_engine=None


def shared_cloud_engine(options):
    """Python module state is shared across Streamlit viewers and reruns."""
    global _engine
    with _registry_lock:
        if _engine is None or _engine.options!=options:
            if _engine is not None:_engine.close()
            _engine=CloudEngine(options)
        return _engine
