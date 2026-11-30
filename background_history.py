"""Bounded local-only study workers; never call Streamlit or perform HTTP."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='local-history-study')


def _calculate(*args, **kwargs):
    from accumulation_history import historical_report
    return historical_report(*args, **kwargs)


def start_study(settings, symbols, *, as_of, source):
    stop = Event()
    future = _POOL.submit(_calculate, settings, symbols, as_of=as_of,
                          source=source, cancelled=stop.is_set)
    return dict(future=future, stop=stop)


def cancel_study(task):
    task['stop'].set()
    task['future'].cancel()


def start_comparison(path,settings,**costs):
    from strategy_comparison import compare_recording
    return _POOL.submit(compare_recording,path,settings,**costs)
