"""Durable checkpoints and one-shot workers. Never send a second ambiguous turn."""
import contextlib,html,os,re,subprocess,sys,time,urllib.parse
from pathlib import Path
import briefing,bridge,journal,sources
from common import (ROOT,MARK,SECRET,beat,brief,clean,config,digest,ident,index,job,jobpath,locked,
    mdpath,now,original,pagepath,parent_job,rawpath,read,safeenv,track,update,workspace,write)

def shortcut(j):
    return '$context-handoff 恢复断点 '+j['id']+('，先待命' if j['mode']=='standby' else '，核对原文并确认是否仍需执行')
def link(j):
    if j['state'] in ('created','sending','waiting','working','preparing','queued'):return pagepath(j['id']).as_uri()
    if j.get('target') and j['state']!='failed':return 'codex://threads/'+ident(j['target'])
    return 'codex://threads/new?'+urllib.parse.urlencode(dict(path=j['workspace'],prompt=shortcut(j)),quote_via=urllib.parse.quote)
def landing(j):
    waiting=j['state'] in ('waiting','queued','working','created','sending','preparing')
    address=link(j)
    content='''<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">'''
    if waiting:content+='<meta http-equiv="refresh" content="4">'
    content+='''<title>Context Handoff · 本机接力</title>
<style>body{margin:12vh auto;max-width:42em;padding:1.5em;font:17px/1.75 system-ui;color:#1a3344;background:#f6faf9}
a{display:inline-block;background:#125f55;color:white;padding:.5em 1em;border-radius:9px;text-decoration:none}
code{overflow-wrap:anywhere;background:#e0ecea}small{color:#42615c}</style><small>CONTEXT HANDOFF</small>'''
    content+='<h1>'+html.escape(j.get('title') or '本机交接')+'</h1><p>'+html.escape(j['state'])+' · '+html.escape(j['mode'])+'</p>'
    if waiting:content+='<p>接力处理中，此页会自动刷新。请勿重复发送。</p>'
    if j['state'] in ('uncertain','failed','aborted'):
        content+='<p>没有确认完成。请先核对会话状态，避免重复执行。</p>'
    if j['state']=='desktop_queued':
        content+='<p>已交给桌面队列。可直接打开此页接管，尚未确认首轮结束，请勿重发。</p>'
    if j['state']=='interrupted':content+='<p>桌面首轮已中断，未重发。</p>'
    if not waiting and (j.get('target') or mdpath(j['id']).exists()):
        content+='<a href="'+html.escape(address,quote=True)+'">'+('打开接力会话' if j.get('target') and j['state']!='failed' else '新建并预填恢复指令')+'</a>'
    if not waiting and mdpath(j['id']).exists():content+='<p>在同一工作区恢复</p><code>'+html.escape(shortcut(j))+'</code>'
    write(pagepath(j['id']),content+'</html>')
def clipboard(text):
    if os.name!='nt':return False
    # Only a short pointer, never the transcript or raw prompt.
    import ctypes
    from ctypes import wintypes
    user=ctypes.windll.user32
    krn=ctypes.windll.kernel32
    krn.GlobalAlloc.argtypes=[wintypes.UINT,ctypes.c_size_t]
    krn.GlobalAlloc.restype=ctypes.c_void_p
    krn.GlobalLock.argtypes=[ctypes.c_void_p]
    krn.GlobalLock.restype=ctypes.c_void_p
    krn.GlobalUnlock.argtypes=[ctypes.c_void_p]
    krn.GlobalFree.argtypes=[ctypes.c_void_p]
    user.SetClipboardData.argtypes=[wintypes.UINT,ctypes.c_void_p]
    user.SetClipboardData.restype=ctypes.c_void_p
    body=text.encode('utf-16-le')+b'\x00\x00'
    if not user.OpenClipboard(None):return False
    h=None
    try:
        h=krn.GlobalAlloc(2,len(body))
        if not h:return False
        ptr=krn.GlobalLock(h)
        if not ptr:return False
        ctypes.memmove(ptr,body,len(body))
        krn.GlobalUnlock(h)
        user.EmptyClipboard()
        if user.SetClipboardData(13,h):
            h=None
            return True
        return False
    finally:
        if h:krn.GlobalFree(h)
        user.CloseClipboard()
def announce(j,c):
    landing(j)
    if c['copyFallback'] and j['state'] in ('saved','failed') and not j.get('target') and j['kind']!='checkpoint':
        with contextlib.suppress(Exception):clipboard(shortcut(j))
    if os.name=='nt' and j['state']=='desktop_queued':
        # Navigation and wake both resume the existing desktop queue. Neither submits text.
        try:
            os.startfile(link(j) if c['openNew'] else 'codex://threads/wake/'+ident(j['target']))
        except OSError:
            j.update(update(j['id'],warning='desktop-open-failed'))
            landing(j)
    elif c['openNew'] and os.name=='nt' and j['state'] in ('failed','uncertain'):
        with contextlib.suppress(OSError):os.startfile(link(j) if j.get('target') and j['state']!='failed' else str(pagepath(j['id'])))
def spawn(hid,action='worker'):
    args=[sys.executable,'-I','-B','-X','utf8',str(Path(__file__).with_name('handoff.py')),action,ident(hid)]
    flags=getattr(subprocess,'CREATE_NO_WINDOW',0)
    return subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
        close_fds=True,env=safeenv(),creationflags=flags,start_new_session=os.name!='nt',cwd=str(Path(sys.executable).parent))
def inherited(j):
    prev=parent_job(j)
    if prev:return brief(prev).split('\n\n---\n')[0]
    return ''
def material(j,quick=False):
    path=Path(j['log'])
    msgs,changes=journal.evidence(path,until=j['turn'],quick=quick)
    parent=inherited(j)
    if parent:msgs.insert(0,('assistant','上一页简报 '+parent))
    if j['kind']=='manual':
        progress=journal.progress(path,j['turn'])
        if progress:msgs.append(('assistant','本轮进度更新（非最终结论） '+progress))
    snap=journal.snapshot(j['workspace'],changes,msgs)
    return msgs,snap
def publish(j,body,snap,state,kind,*,already_locked=False):
    if not 600<=len(body)<=1800:raise ValueError('简报长度不合格')
    text=body+journal.snapshot_md(snap)+sources.note(j)
    write(mdpath(j['id']),text)
    j.update(briefHash=digest(text.encode()),briefType=kind,state=state)
    with contextlib.nullcontext() if already_locked else locked():index(j)
    landing(j)
    return j
def create(sid,turn,hid,step,path,cwd,model,kind,mode,raw=None,confirm=False):
    j=dict(id=hid,time=now(),source=sid,turn=turn,step=step,workspace=workspace(cwd),
        model=model,mode=mode,kind=kind,log=str(path),sourceBytes=Path(path).stat().st_size,
        state='waiting' if kind=='auto' else 'preparing')
    if raw is not None:
        if not raw.strip() or SECRET.search(raw):raise ValueError('原文为空或疑似包含访问凭据，未将其写入接力目录')
        b=raw.encode('utf-8')
        write(rawpath(hid),b)
        j['rawHash']=digest(b)
        if original(j)!=raw:raise ValueError('原文校验失败')
    write(jobpath(hid),j)
    if kind!='auto':
        msgs,snap=material(j,quick=(kind=='emergency'))
        state='pending' if confirm else 'queued'
        publish(j,briefing.extract(j,msgs,snap),snap,state,'local')
    else:landing(j)
    return j
def finished(j,seconds=50):
    end=time.monotonic()+seconds
    while True:
        b=journal.completion(Path(j['log']),j['turn'])
        if b is not None:return b
        if time.monotonic()>=end:return False
        time.sleep(.35)
def run(hid,server_factory=None):
    with locked():
        j=job(hid)
        if j['state'] not in ('waiting','queued'):return j
        j['state']='working'
        write(jobpath(hid),j)
    c=config()
    if j['kind']=='auto':
        if not finished(j):
            j['state']='aborted'
            write(jobpath(hid),j)
            landing(j)
            with locked():
                s=read(track(j['source']),{})
                if s.get('active')==hid:
                    s.pop('active',None)
                    write(track(j['source']),s)
            return j
    try:
        msgs,snap=material(j)
        # Never scan attachments in a synchronous prompt hook.
        new_archive='archive' not in j
        if new_archive:
            try:
                j['archive']=sources.capture(j) if c['archiveSources'] else dict(state='off')
            except Exception as exc:
                j['archive']=dict(state='failed',error=type(exc).__name__)
        if j['kind']=='auto' and (c['mode']=='manual' or c['mode']=='confirm' and not j.get('approved')):
            return publish(j,briefing.extract(j,msgs,snap),snap,'pending','local')
        if new_archive or not j.get('briefHash'):publish(j,briefing.extract(j,msgs,snap),snap,'working','local')
        deliver=j['kind']!='checkpoint' and (c['autoOpen'] or j['kind']=='manual' or j.get('approved'))
        if deliver or c['smartBrief']:
            server_factory=server_factory or bridge.Server
            with server_factory(j['workspace']) as srv:
                # Only automatic jobs running under the originating account may issue a turn.
                source=srv.source(j['source'])
                if source.get('id')!=j['source'] or workspace(source['cwd'])!=j['workspace']:
                    raise ValueError('原会话或工作区不匹配')
                j.update(sourceTitle=clean(source.get('name') or source.get('preview','')[:65] or '上下文接力'))
                j['model']=j.get('model') or source.get('model')
                models=srv.models()
                if c['smartBrief'] and j.get('briefType')!='model':
                    try:
                        request=briefing.summary_request(j,msgs,snap)
                        choice=bridge.ladder(models,j.get('model'),c)[0]
                        j['summaryFallback']=None
                        for attempt in (1,2):
                            j['summaryAttempts']=attempt
                            result=srv.summarize(request,choice)
                            try:
                                body=briefing.polished(j,result)
                                break
                            except ValueError as err:
                                reason=str(err)
                                if reason not in ('json','section_count','empty_section','incomplete_section','duplicate_sections','sensitive'):raise
                                j['summaryValidation']=reason
                                if attempt==2 or reason=='sensitive':raise
                                request+='\\n上次响应校验失败（'+reason+'）。请重新生成七个完整字符串，严格输出 JSON 数组。'
                        publish(j,body,snap,'working','model')
                    except Exception as exc:
                        j['summaryFallback']=type(exc).__name__
                update(hid,sourceTitle=j['sourceTitle'],model=j['model'],summaryFallback=j.get('summaryFallback'),
                       summaryAttempts=j.get('summaryAttempts'),summaryValidation=j.get('summaryValidation'))
                if deliver:
                    text=briefing.message(j)
                    page=bridge.create_page(srv,j,source,models,c)
            # __exit__ joins/kills the creating server before the target is published.
            if deliver:
                j=update(hid,**page,state='created',delivery='desktop',archiveAfter=c['archiveOld'] and j['kind']=='auto')
                write(ROOT/'inbox'/(j['target']+'.json'),dict(id=hid,mode=j['mode']))
                if j['mode']=='standby':write(bridge.fence(j['target']),dict(id=hid))
                with server_factory(j['workspace']) as queue_server:
                    qid=bridge.enqueue(queue_server,j,text,lambda:update(hid,state='sending'))
                j=update(hid,state='desktop_queued',queueId=qid)
        if not deliver:j=update(hid,state='saved')
    except Exception as exc:
        j=job(hid)
        if j.get('briefHash'):
            if j['state']!='sent':
                state='uncertain' if j['state']=='sending' else ('saved' if j['kind']=='checkpoint' else 'failed')
                if j['state']=='created' and j.get('target'):
                    (ROOT/'inbox'/(j['target']+'.json')).unlink(missing_ok=True)
                    bridge.fence(j['target']).unlink(missing_ok=True)
                j=update(hid,state=state,error=type(exc).__name__)
        else:
            j.update(state='failed',error=type(exc).__name__)
            write(jobpath(hid),j)
    announce(j,c)
    return j
def approve(hid):
    with locked():
        j=job(hid)
        if j['state']!='pending':raise ValueError('只有待确认的断点能执行 confirm')
        j.update(state='queued',approved=True)
        index(j)
    try:spawn(hid)
    except Exception:
        update(hid,state='pending',approved=False)
        raise
    return j


def settle(hid,seconds=12,server_factory=None):
    """Observe the exact first turn in the local log, never resume the target."""
    j=job(hid)
    if j.get('delivery')!='desktop' or j['state'] not in ('desktop_queued','uncertain'):return j
    tid=j['target']
    path=journal.locate(tid)
    meta=journal.meta(path)
    if meta.get('id')!=tid or workspace(meta['cwd'])!=j['workspace']:return j
    end=time.monotonic()+seconds
    while True:
        inbox=read(ROOT/'inbox'/(tid+'.json'),{})
        turn=inbox.get('turn') if inbox.get('id')==hid else None
        if turn:done=journal.completion(path,turn)
        else:turn,done=journal.delivery_result(path,MARK+' '+j['mode']+' '+hid)
        if done is not None:break
        if time.monotonic()>=end:return j
        time.sleep(.4)
    with locked():
        j=job(hid)
        if j['state'] not in ('desktop_queued','uncertain'):return j
        j.update(state='sent' if done else 'interrupted',desktopTurn=turn)
        index(j)
    (ROOT/'inbox'/(tid+'.json')).unlink(missing_ok=True)
    fence=bridge.fence(tid)
    if read(fence,{}).get('id')==hid:fence.unlink(missing_ok=True)
    landing(j)
    if done and j.get('archiveAfter') and config()['archiveOld'] and j['kind']=='auto' and j['source']!=tid:
        try:
            with (server_factory or bridge.Server)(j['workspace']) as server:
                src=server.source(j['source'])
                if src['id']!=j['source'] or workspace(src['cwd'])!=j['workspace']:raise ValueError()
                server.call('thread/archive',dict(threadId=j['source']))
        except Exception:j=update(hid,warning='archive-failed')
    return j
