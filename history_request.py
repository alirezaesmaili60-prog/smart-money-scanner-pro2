"""Small local history-download request mailbox; no network or executable input."""
from datetime import datetime,timezone
from pathlib import Path
import json
import uuid
from filelock import FileLock

MAX_HISTORY_SYMBOLS=10_000
MAX_REQUEST_BYTES=4*1024*1024
ACTIVE={'requested','running'}


def request_path(database):
    path=Path(database).expanduser().resolve()
    return path.parent/'.runtime'/(path.name+'.history-request.json')


def read_request(database):
    path=request_path(database)
    try:
        if path.stat().st_size>MAX_REQUEST_BYTES:return {}
        value=json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}


def _write(path,value):
    temp=path.with_suffix('.tmp')
    temp.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    temp.replace(path)


def submit_request(database,codes,*,extend=False):
    codes=list(dict.fromkeys(str(code) for code in codes))
    if not codes or len(codes)>MAX_HISTORY_SYMBOLS or any(not c.isdigit() or len(c)>40 for c in codes):
        raise ValueError('Too many or invalid instrument codes')
    path=request_path(database);path.parent.mkdir(parents=True,exist_ok=True)
    with FileLock(str(path)+'.lock',timeout=5):
        old=read_request(database)
        if old.get('status') in ACTIVE:
            if set(old.get('codes',[]))==set(codes):return old
            if extend:
                combined=list(dict.fromkeys(old.get('codes',[])+codes))
                if len(combined)>MAX_HISTORY_SYMBOLS:raise ValueError('History request limit exceeded')
                old['codes']=combined
                _write(path,old)
                return old
            raise ValueError('A previous history request is still active')
        value=dict(id=uuid.uuid4().hex,database=str(Path(database).resolve()),codes=codes,
                   created_at=datetime.now(timezone.utc).isoformat(),status='requested',downloaded=[],failed=[])
        _write(path,value)
    return value


def update_request(database,job_id,values):
    path=request_path(database)
    with FileLock(str(path)+'.lock',timeout=5):
        old=read_request(database)
        if old.get('id')!=job_id or old.get('status') not in ACTIVE:return False
        old.update(values,updated_at=datetime.now(timezone.utc).isoformat())
        _write(path,old)
        return True
