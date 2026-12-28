"""Local storage. Only account-neutral fields ever enter the application state."""
import contextlib, hashlib, json, os, re, sys, tempfile, time, uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(os.environ.get('CONTEXT_HANDOFF_HOME') or Path(os.environ.get('LOCALAPPDATA') or Path.home()/'.local/share')/'ContextHandoff').resolve()
CODEX = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex').resolve()
MARK = '[CONTEXT_HANDOFF_V1]'
DEFAULTS = dict(mode='auto', warn=72, handoff=82, emergency=92, showWarnBanner=True,
                autoOpen=True, openNew=True, archiveOld=False, copyFallback=True,
                smartBrief=True, archiveSources=True, modelLimits={}, fallbackModels=[], defaultWindow=0)
def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')
def uid():
    return uuid.uuid4().hex
def ident(value):
    if not isinstance(value,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,110}',value):
        raise ValueError('无效的记录标识')
    return value
def workspace(path):
    if not path or not Path(path).is_absolute():
        raise ValueError('工作区需要绝对路径')
    return os.path.normcase(os.path.realpath(path))
def digest(b):
    return hashlib.sha256(b).hexdigest()
def read(path,default=None):
    # On Windows, a concurrent os.replace can briefly deny readers access.
    for attempt in range(5):
        try:
            return json.loads(Path(path).read_bytes().decode('utf-8-sig'))
        except FileNotFoundError:
            return default
        except PermissionError:
            if attempt==4:raise
            time.sleep(.025)
def write(path,data):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    if not isinstance(data,bytes):
        data = (data if isinstance(data,str) else json.dumps(data,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.writing-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for i in range(5):
            try:
                os.replace(tmp,path)
                return
            except PermissionError:
                if i==4:raise
                time.sleep(.025)
    finally:
        Path(tmp).unlink(missing_ok=True)
@contextlib.contextmanager
def locked(timeout=1.5):
    ROOT.mkdir(parents=True,exist_ok=True)
    with (ROOT/'local.lock').open('a+b') as f:
        if not f.tell():
            f.write(b'0')
            f.flush()
        f.seek(0)
        end=time.monotonic()+timeout
        if os.name=='nt':
            import msvcrt
            acquire=lambda: msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            acquire=lambda: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            try:
                acquire()
                break
            except OSError:
                if time.monotonic()>=end:raise TimeoutError('本地索引正忙')
                time.sleep(.025)
        yield
        # Close releases the lock even on exception or process termination.

def config():
    c={**DEFAULTS,**read(ROOT/'config.json',{})}
    validate(c)
    return c
def validate(c):
    if set(c)!=set(DEFAULTS):raise ValueError('未知配置项')
    for k,v in DEFAULTS.items():
        if type(c[k])!=type(v):raise ValueError('类型错误 '+k)
    if c['mode'] not in ('auto','confirm','manual'):raise ValueError('模式应为 auto / confirm / manual')
    if not 0<c['warn']<c['handoff']<c['emergency']<=100:raise ValueError('必须满足 0 < warn < handoff < emergency ≤ 100')
    for k in [*c['modelLimits'],*c['fallbackModels']]:
        if not isinstance(k,str) or not re.fullmatch(r'[a-zA-Z0-9_.:/-]{1,120}',k):raise ValueError('模型名称无效')
    for n in [*c['modelLimits'].values(), *([c['defaultWindow']] if c['defaultWindow'] else [])]:
        if type(n)!=int or not 1000<=n<=100000000:raise ValueError('窗口上限无效')
def change(k,v):
    with locked():
        c=config()
        if k.startswith('modelLimits.'):
            key=k.split('.',1)[1]
            if v is None:c['modelLimits'].pop(key,None)
            else:c['modelLimits'][key]=v
        else:c[k]=v
        validate(c)
        write(ROOT/'config.json',c)
        return c
def beat(**fields):
    write(ROOT/'heartbeat.json',dict(time=now(),**fields))
def track(sid):
    return ROOT/'monitor'/(ident(sid)+'.json')
def ledger(sid):
    return ROOT/'ledger'/(ident(sid)+'.json')
def reserve(sid,turn,kind):
    """The journal is append-only in meaning; reset-state never clears claims."""
    ident(turn)
    with locked():
        p=ledger(sid)
        d=read(p,{'step':0,'turns':{}})
        row=d['turns'].get(turn)
        # Repeated submissions from a full old tab can arrive with a new turn ID.
        if not row and kind=='emergency':
            active=read(track(sid),{}).get('active')
            if active:
                prev=read(jobpath(active),{})
                if (prev.get('kind')=='emergency' and prev.get('source')==sid
                        and prev.get('state') in ('queued','working','created','sending','desktop_queued','uncertain','pending')
                        and prev.get('rawHash','')[:18]==turn.rsplit('_',1)[-1]
                        and (datetime.now(timezone.utc)-datetime.fromisoformat(prev['time'])).total_seconds()<120):
                    return active,prev['step'],False
        if not row:
            d['step']+=1
            row=d['turns'][turn]={'step':d['step']}
        if kind in row:return row[kind],row['step'],False
        row[kind]=uid()
        write(p,d)
        return row[kind],row['step'],True
def release(sid,turn,kind,hid):
    with locked():
        d=read(ledger(sid))
        row=d['turns'][turn]
        if row.get(kind)==hid:
            del row[kind]
            write(ledger(sid),d)
def jobpath(hid):
    return ROOT/'jobs'/(ident(hid)+'.json')
def mdpath(hid):
    return ROOT/'handoffs'/(ident(hid)+'.md')
def rawpath(hid):
    return ROOT/'carryover'/(ident(hid)+'.txt')
def pagepath(hid):
    return ROOT/'links'/(ident(hid)+'.html')
def job(hid):
    j=read(jobpath(hid))
    if not j:raise ValueError('没有找到该接力记录')
    return j
def index(j):
    # Caller holds local.lock. Latest means checkpoint creation time, never worker finish time.
    path=ROOT/'chains.json'
    chains=read(path,{'chains':{},'sessions':{}})
    source=j['source']
    prev=chains['sessions'].get(source,{})
    chain=j.setdefault('chain',prev.get('chain',source))
    part=j.setdefault('part',prev.get('part',1))
    chains['sessions'].setdefault(source,dict(chain=chain,part=part))
    if j.get('target'):
        chains['sessions'][j['target']]=dict(chain=chain,part=part+1)
    rows=chains['chains'].setdefault(chain,{})
    rows.setdefault(j['id'],{}).update({k:j[k] for k in ('id','time','workspace','source','part','mode','state','model','target','title','actualModel','step','kind','briefType','warning') if k in j})
    write(jobpath(j['id']),j)
    write(path,chains)
    path=ROOT/'latest-by-workspace.json'
    last=read(path,{})
    key=j['workspace']
    if key not in last or last[key]['time']<=j['time']:
        last[key]=dict(id=j['id'],time=j['time'])
        write(path,last)
def update(hid,**fields):
    with locked():
        j=job(hid)
        j.update(fields)
        index(j)
        return j
def pick(ws,hid=None):
    if not hid:
        hid=read(ROOT/'latest-by-workspace.json',{}).get(workspace(ws),{}).get('id')
        if not hid:raise ValueError('本工作区没有断点。用 history 查看，再明确指定 --id。')
    return job(hid)
def parent_job(j):
    """Only the bound predecessor, never another branch's workspace pointer."""
    if 'parentId' in j:
        if not j['parentId']:return None
        parent=job(j['parentId'])
        if parent['workspace']!=j['workspace']:raise ValueError('父断点与当前工作区不匹配')
        return parent
    d=read(ROOT/'chains.json',{})
    s=d.get('sessions',{}).get(j['source'],{})
    previous=s.get('restored') or next((v['id'] for v in d.get('chains',{}).get(s.get('chain'),{}).values()
                                       if v.get('target')==j['source']),None)
    if previous:
        prev=job(previous)
        if prev['workspace']==j['workspace']:return prev
def bind(j,sid):
    if not sid or sid==j['source']:return
    ident(sid)
    with locked():
        path=ROOT/'chains.json'
        d=read(path)
        d['sessions'][sid]=dict(chain=j['chain'],part=j['part']+1,restored=j['id'])
        row=d['chains'][j['chain']][j['id']]
        row['restoredTo']=sid
        write(path,d)
def brief(j):
    data=mdpath(j['id']).read_bytes()
    if digest(data)!=j['briefHash']:raise ValueError('简报校验失败')
    return data.decode('utf-8')
def original(j):
    data=rawpath(j['id']).read_bytes()
    if digest(data)!=j['rawHash']:raise ValueError('原文校验失败')
    return data.decode('utf-8')
SECRET=re.compile(r'(?i)(?:\b(?:authorization|(?:set-)?cookie|(?:access|refresh|id)[_-]token|api[_-]?key|password|secret|session[_-]?token)[\x22\x27]?\s*[:=]\s*\S+|\bbearer\s+\S{8,}|\bsk-[\w-]{12,}|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]+)')
def clean(text):
    return '\n'.join('[已过滤敏感行]' if SECRET.search(line) else line for line in (text or '').splitlines())
def safeenv():
    # Do not propagate credentials or the parent thread's binding to a new CLI.
    return {k:v for k,v in os.environ.items() if
            (not k.upper().startswith('CODEX_') or k.upper() in ('CODEX_HOME','CODEX_APP_RUNTIME_CLI_PATH')) and
            not re.search('TOKEN|COOKIE|PASSWORD|SECRET|API_KEY|AUTHORIZATION',k,re.I)}

