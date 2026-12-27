"""Lifecyle adapter. Only a durably stored emergency may reject a user prompt."""
import contextlib,os,re
from pathlib import Path
import bridge,jobs,journal
from common import (MARK,ROOT,beat,config,digest,ident,job,jobpath,ledger,locked,mdpath,now,pagepath,
                    rawpath,read,release,reserve,track,update,workspace,write)
CONTROL=re.compile(r'^(?:\$context-handoff\b|继续上次的上下文|保存(?:交接)?断点准备切号|确认接力|恢复断点|新建页面并继续|手动接力)')
def note(msg):
    return {'systemMessage':msg}
def landing_link(hid):
    return '[查看接力进度与跳转入口]('+pagepath(hid).as_uri()+')'
def event(h):
    name=h['hook_event_name']
    sid=ident(h['session_id'])
    turn=h.get('turn_id')
    if name=='PreToolUse':
        if bridge.fence(sid).exists():
            return {'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'deny','permissionDecisionReason':'Context Handoff 待命首轮不允许调用工具。'}}
        return {}
    if name not in ('UserPromptSubmit','Stop','PostModelRequest','PreCompact') or journal.sub(h):return {}
    if name=='PostModelRequest' and h.get('status')!='completed':return {}
    prompt=h.get('prompt') or ''
    if name=='UserPromptSubmit' and prompt.lstrip().startswith(MARK):
        if turn:
            with locked():
                s=read(track(sid),{})
                s.update(skip=turn,skipMarker=turn)
                inbox=ROOT/'inbox'/(sid+'.json')
                item=read(inbox,{})
                if item and not item.get('turn') and prompt.strip().splitlines()[0]==MARK+' '+item['mode']+' '+item['id']:
                    write(inbox,dict(item,turn=ident(turn)))
                write(track(sid),s)
        return {}
    if not turn or h.get('stop_hook_active'):return {}
    ident(turn)
    path=journal.locate(sid,h.get('transcript_path'))
    m=journal.meta(path)
    if m['id']!=sid or journal.sub(m) or m.get('thread_source') in ('review','compact','memory'):return {}
    cwd=h.get('cwd') or m['cwd']
    if not cwd or not Path(cwd).is_dir():return {}
    c=config()
    prior=read(track(sid),{})
    incoming=read(ROOT/'inbox'/(sid+'.json'),{})
    if name=='Stop' and incoming and (prior.get('skipMarker')==turn or journal.inspect_log(path,c,h,prior)['marker']):
        jobs.spawn(incoming['id'],'settle')
        return {}
    if prior.get('skip')==turn:return {}
    if bridge.fence(sid).exists():
        if name=='UserPromptSubmit' and (incoming or prior.get('skipMarker')) and prior.get('skipMarker')!=turn:
            bridge.fence(sid).unlink(missing_ok=True)
        else:return {}
    data=journal.inspect_log(path,c,h,prior)
    if (name=='Stop' or incoming and name!='UserPromptSubmit') and data['marker'] and data['turn']==turn:return {}
    if name=='PostModelRequest' and data.get('model') and h.get('model') and h['model']!=data['model']:return {}
    pct=data['percent']
    with locked():
        s=read(track(sid),{})
        if s.get('skip')==turn:return {}
        if name=='UserPromptSubmit' and CONTROL.match(prompt.strip()):
            s['skip']=turn
        if s.get('peakTurn')!=turn and name!='PostModelRequest':
            s.update(peak=0,peakTurn=turn)
        if name=='PostModelRequest' and s.get('ended')==turn:return {}
        if name=='PostModelRequest' and s.get('peakTurn')!=turn:
            if data['turn'] and data['turn']!=turn:return {}
            s.update(peak=0,peakTurn=turn)
        s.update(data)
        s['peak']=max(s.get('peak',0),pct or 0)
        s['updated']=now()
        if name=='Stop':s['ended']=turn
        if pct is not None and pct<c['warn'] and s['peak']<c['warn']:
            s.pop('warned',None)
            s.pop('active',None)
        peak=s['peak']
        warn=c['showWarnBanner'] and peak>=c['warn'] and not s.get('warned') and name in ('UserPromptSubmit','Stop','PreCompact')
        if warn:s['warned']=True
        write(track(sid),s)
        beat(event=name,session=sid,turn=turn,mode=c['mode'],**{k:data[k] for k in ('model','used','limit','windowSource','percent')},peak=peak)
    if s.get('skip')==turn:return {}
    advisory=note('上下文已用约 %.1f%%，自动接力阈值 %d%%。当前模式 %s。'%(peak,c['handoff'],c['mode'])) if warn else {}
    if c['mode']=='manual':return advisory
    emergency=name=='UserPromptSubmit' and (pct or 0)>=c['emergency'] and bool(prompt.strip())
    regular=name=='Stop' and peak>=c['handoff'] and not s.get('active') and bool((h.get('last_assistant_message') or '').strip())
    if regular:
        claims=read(ledger(sid),{}).get('turns',{}).get(turn,{})
        if any(k in claims for k in ('handoff','continue','checkpoint')):return advisory
    if not (emergency or regular):return advisory
    kind='emergency' if emergency else 'auto'
    claim=turn+'_'+digest(prompt.encode())[:18] if emergency else turn
    hid,step,new=reserve(sid,claim,kind)
    if not new:
        if emergency:
            existing=job(hid)
            if existing.get('briefHash') and existing.get('state') not in ('failed','aborted'):
                return {'decision':'block','reason':'该输入已结转，请勿重复执行。'+landing_link(hid)}
        return {}
    confirmed=c['mode']=='confirm'
    try:
        j=jobs.create(sid,turn,hid,step,path,cwd,data['model'],kind,'carryover' if emergency else 'standby',
                      raw=prompt if emergency else None,confirm=confirmed)
        with locked():
            state=read(track(sid),{})
            state['active']=hid
            if emergency:state['carried']=turn
            write(track(sid),state)
        if not emergency or not confirmed:jobs.spawn(hid)
    except Exception:
        with contextlib.suppress(Exception):
            release(sid,claim,kind,hid)
            with locked():
                state=read(track(sid),{})
                if state.get('active')==hid:state.pop('active',None)
                write(track(sid),state)
            if jobpath(hid).exists() and job(hid).get('briefHash'):update(hid,state='failed',error='schedule')
        raise
    info=landing_link(hid)+' · '+hid
    if confirmed:info+='。请说「确认接力 '+hid+'」后再建页。'
    if emergency:
        return {'decision':'block','reason':'已将本条输入按 UTF-8 原文保存，旧页停止本条任务。'+info}
    return note('本轮上下文峰值 %.1f%%。正常结束后生成交接简报。'%peak+info)

def dispatch(h):
    try:return event(h)
    except Exception as exc:
        with contextlib.suppress(Exception):
            beat(event='fail-open',error=type(exc).__name__,hook=h.get('hook_event_name') if isinstance(h,dict) else None)
        return {}

