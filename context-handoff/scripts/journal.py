"""Read only the allowlisted rollout fields. Never read auth or SQLite files."""
import json, os, re, subprocess, shutil, time
from pathlib import Path
from common import CODEX, ROOT, MARK, clean, ident, read, safeenv, workspace

def locate(sid,given=None):
    ident(sid)
    if given:
        path=Path(given).resolve()
        if path.is_file() and path.suffix=='.jsonl':return path
    for folder in ('sessions','archived_sessions'):
        base=CODEX/folder
        for p in base.glob('*/*/*/*-'+sid+'.jsonl'):
            return p
        for p in base.glob('*-'+sid+'.jsonl'):return p
    raise FileNotFoundError('找不到会话 JSONL')
def meta(path):
    with path.open('rb') as f:
        row=json.loads(f.readline(8*1024*1024))
    if row['type']!='session_meta':raise ValueError('会话格式未知')
    d=row['payload']
    return {k:d.get(k) for k in ('id','session_id','cwd','source','thread_source','originator','agent_role','agent_nickname','parent_thread_id','runtime_workspace_roots')}
def sub(d):
    return (any(d.get(k) for k in ('agent_id','agent_type','parent_thread_id','agent_role','agent_nickname','subagent_id')) or
            any('subagent' in str(d.get(k,'')).replace('_','').lower() for k in ('source','thread_source','originator')))
def backwards(path,limit=32*1024*1024):
    # Skip multi-megabyte media/tool records even on 32-bit Python.
    with path.open('rb') as f:
        end=f.seek(0,2)
        pos=end
        carry=b''
        while pos>max(0,end-limit):
            n=min(65536,pos)
            pos-=n
            f.seek(pos)
            parts=f.read(n).split(b'\n')
            if carry is not None:
                parts[-1]+=carry
            else:parts[-1]=None
            carry=parts[0]
            if carry is not None and len(carry)>4*1024*1024:carry=None
            for b in reversed(parts[1:]):
                if b:yield b
        if pos==0 and carry:yield carry
def row(b):
    if not b or not any(x in b[:140] for x in (b'event_msg',b'turn_context',b'compacted',b'token_usage_record',b'response_item')):return None,{}
    if b'response_item' in b[:120] and b'"message"' not in b[:200]:return None,{}
    if b'item_completed' in b[:220] and not any(v in b[:440] for v in (b'UserMessage',b'AgentMessage',b'FileChange')):return None,{}
    try:
        r=json.loads(b)
        d=r.get('payload') or {}
        return (d.get('type') if r['type']=='event_msg' else r['type']),d
    except (ValueError,KeyError,AttributeError,RecursionError):
        return None,{}
def total(u):
    if not isinstance(u,dict):return None
    if 'total_tokens' in u:return u['total_tokens']
    if 'input_tokens' in u:return u['input_tokens']+u.get('output_tokens',0)
    return None
def capacity(c,model,observed):
    if type(observed)==int and observed>0:return observed,'session'
    if model in c['modelLimits']:return c['modelLimits'][model],'override'
    for m in read(CODEX/'models_cache.json',{}).get('models',[]):
        if m.get('slug')==model and m.get('context_window'):
            return int(m['context_window']*(m.get('effective_context_window_percent') or 100)/100),'catalog'
    defaults={'gpt-6.3-astra':258400,'gpt-6.2-astra':258400,'gpt-6.2-sol':475000,'gpt-6.1-terra':475000}
    return c['defaultWindow'] or defaults.get(model,0),'fallback'
def inspect_log(path,c,hook=None,prior=None):
    hook=hook or {}
    prior=prior or {}
    used=win=model=turn=prompt=None
    reset=False
    usage_candidates={}
    for line in backwards(path):
        t,d=row(line)
        if t in ('task_started','turn_context'):
            turn=turn or d.get('turn_id')
            win=win or d.get('model_context_window')
        if t=='turn_context':
            model=model or d.get('model')
        if t=='thread_settings_applied':
            model=model or (d.get('thread_settings') or {}).get('model')
        if t=='token_count':
            info=d.get('info') or {}
            if not reset:used=used if used is not None else total(info.get('last_token_usage'))
            win=win or info.get('model_context_window')
        if t=='token_usage_record' and used is None and not reset:
            if not d.get('thread_id') or d['thread_id']==hook.get('session_id',d['thread_id']):
                usage_candidates.setdefault(d.get('model'),total(d.get('usage')))
        if t in ('compacted','context_compacted') and used is None:reset=True
        if prompt is None and t in ('item_completed','user_message'):
            item=d.get('item',{})
            if t=='user_message':prompt=d.get('message','')[:150]
            if item.get('type')=='UserMessage':prompt=parts(item)[:150]
        if turn and model and win and used is not None and (prompt is not None or hook.get('hook_event_name') in ('PostModelRequest','UserPromptSubmit','PreCompact')):break
    model=model or prior.get('model') or hook.get('model')
    if used is None:used=usage_candidates.get(model,usage_candidates.get(None))
    if hook.get('hook_event_name')=='PostModelRequest' and hook.get('model',model)==model:
        count=total(hook.get('token_usage'))
        if count is not None:used=count
    if prior.get('model')==model and not reset:
        if used is None:used=prior.get('used')
        if not win and prior.get('windowSource')=='session':win=prior.get('limit')
    window,source=capacity(c,model,win)
    pct=round(100*used/window,3) if window and isinstance(used,int) and used>=0 else None
    return dict(model=model,used=used,limit=window,windowSource=source,percent=pct,turn=turn,marker=(prompt or '').lstrip().startswith(MARK))
def completion(path,turn):
    for b in backwards(path,8*1024*1024):
        t,d=row(b)
        if d.get('turn_id')!=turn:continue
        if t in ('turn_aborted','task_failed','turn_cancelled','turn_failed'):return False
        if t in ('task_complete','turn_complete','task_completed'):
            return not d.get('error') and d.get('status','completed')=='completed'
        if t=='task_started':break
    return None
def parts(item):
    data=item.get('content',[])
    if isinstance(data,str):return data
    return '\n'.join(x.get('text','') for x in data if isinstance(x,dict) and x.get('text'))
def generated(s):
    return s.lstrip().startswith(('<environment_context>','<permissions instructions>','# AGENTS.md',
        '<turn_aborted>','<subagent_notification>','<skill>','<skills_instructions>','<system-reminder>'))
def textitem(t,d):
    if t=='item_completed':
        i=d['item']
        if i['type']=='UserMessage':return 'user',parts(i)
        if i['type']=='AgentMessage' and i.get('phase') not in ('commentary','analysis'):return 'assistant',parts(i)
    if t=='user_message':return 'user',d.get('message')
    if t=='agent_message' and d.get('phase')!='commentary':return 'assistant',d.get('message')
    if t=='response_item' and d.get('type')=='message' and d.get('role') in ('assistant','user') and d.get('phase')!='commentary':
        s=parts(d)
        if not generated(s):
            return d['role'],s
    return None,None
def progress(path,turn):
    """Latest public update before a manual handoff, scoped to this turn."""
    last=None
    for line in backwards(path):
        t,d=row(line)
        if t in ('turn_context','task_started'):
            return last if d.get('turn_id')==turn else None
        if t=='response_item' and d.get('role')=='assistant' and d.get('phase')=='commentary' and last is None:
            last=clean(parts(d))[:800]

def evidence(path,until=None,quick=False):
    # Read the original goal and recent user/final messages. No analysis, tool I/O or instructions.
    msgs=[]
    paths=[]
    seen=set()
    def add(role,s):
        if not role or not s or s.lstrip().startswith(MARK) or (role=='user' and generated(s)) or s in seen:return
        if len(s)>5000:s=s[:3000]+'\n…\n'+s[-1900:]
        if s in seen:return
        seen.add(s)
        msgs.append((role,clean(s)))
    skip_to=False
    for b in backwards(path, (6 if quick else 96)*1024*1024):
        t,d=row(b)
        if until and t in ('task_complete','task_started','turn_context') and d.get('turn_id'):
            if d['turn_id']==until:skip_to=False
            elif t=='task_complete' and not msgs:skip_to=True
        if skip_to:continue
        i=d.get('item') or {}
        if t=='item_completed' and i.get('type')=='FileChange':
            changes=i.get('changes',{})
            paths.extend(list(changes) if isinstance(changes,dict) else [x.get('path','') for x in changes if isinstance(x,dict)])
        add(*textitem(t,d))
        if len(msgs)>=34:break
    with path.open('rb') as f:
        while f.tell()<2000000:
            b=f.readline(2100000)
            if not b:break
            role,s=textitem(*row(b))
            if role=='user' and s and not s.lstrip().startswith(MARK):
                add(role,s)
                break
    return list(reversed(msgs)),paths[:50]
def snapshot(cwd,changes,messages):
    git=shutil.which('git')
    def run(*args):
        if not git:return None
        try:
            p=subprocess.run([git,'--no-optional-locks','-c','core.fsmonitor=false','-c','core.quotePath=false',*args],
                cwd=cwd,env=safeenv(),stdin=subprocess.DEVNULL,capture_output=True,timeout=1.8,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if not p.returncode:return clean(p.stdout.decode('utf-8','replace')).rstrip('\r\n')
        except (OSError,subprocess.TimeoutExpired):pass
    branch=run('branch','--show-current')
    if branch=='':branch='detached '+(run('rev-parse','--short','HEAD') or 'HEAD')
    status=run('status','--short')
    lines=status.splitlines() if status else []
    root=Path(cwd)
    candidates=[]
    out=root/'outputs'
    if out.is_dir():
        candidates.extend(str(p) for p in sorted(out.iterdir(),key=lambda x:x.name) if p.is_file())
    candidates.extend(changes)
    for _,msg in reversed(messages):
        candidates.extend(re.findall(r'[\x60(]([^\x60()\n]{1,420}\.\w{1,12})[\x60)]',msg))

    if branch is not None:candidates.extend(l[3:].split(' -> ')[-1] for l in lines[:20])
    artifacts={}
    for s in candidates[:150]:
        if not isinstance(s,str) or not s or '\0' in s or s.startswith(('\\\\','//','http')):continue
        try:
            p=(root/s).resolve()
            if p.is_relative_to(root.resolve()) and p.is_file() and not re.search(r'(?i)(^\.env|cookie|auth\.json|credential|token\.json|\.pem$)',p.name):
                artifacts.setdefault(str(p),None)
        except (OSError,ValueError,RuntimeError):pass
    return dict(cwd=str(root),branch=branch,gitAvailable=status is not None,status=lines[:20],truncated=len(lines)>20,artifacts=list(artifacts)[:20])
def snapshot_md(s):
    return ('\n\n---\n\n**确定性工作区快照**\n\n'+
        '    工作区 '+s['cwd']+'\n    分支 '+(s['branch'] or '非 Git 工作区或不可读取')+
        '\n    git status --short'+(' （仅前 20 行）' if s['truncated'] else '')+
        '\n'+ '\n'.join('    '+x for x in (s['status'] or ['干净' if s['gitAvailable'] else '不可用']))+
        '\n    关键产物\n'+'\n'.join('    '+p for p in (s['artifacts'] or ['没有匹配的文件']))+'\n')


def delivery_result(path,marker):
    """Correlate an exact user marker with the same turn's terminal event."""
    found=False
    endings={}
    for b in backwards(path):
        t,d=row(b)
        turn=d.get('turn_id')
        if t in ('task_complete','turn_complete','task_completed'):
            endings[turn]=not d.get('error') and d.get('status','completed')=='completed'
        elif t in ('turn_aborted','task_failed','turn_cancelled','turn_failed'):
            endings[turn]=False
        if t in ('item_completed','user_message','response_item'):
            role,text=textitem(t,d)
            if role=='user' and (text or '').lstrip().partition('\n')[0].rstrip()==marker:found=True
        if found and t=='task_started' and turn:
            return turn,endings.get(turn)
    return None,None
