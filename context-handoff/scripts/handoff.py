"""Context Handoff command-line and lifecycle entry point. Python 3.10+."""
import argparse,contextlib,json,os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import bridge,briefing,hooks,jobs,journal,sources
from common import (ROOT,CODEX,MARK,bind,beat,brief,change,config,ident,job,locked,mdpath,now,pagepath,pick,
    read,reserve,track,workspace,write,ledger,rawpath,uid,update)

def show(d):
    sys.stdout.buffer.write((d if isinstance(d,str) else json.dumps(d,ensure_ascii=False,indent=2)).encode('utf-8')+b'\n')
def report(j):
    return {**{k:j[k] for k in ('id','state','mode','step','briefType','summaryFallback','summaryAttempts','summaryValidation','model','actualModel','title','error','warning','archive','delivery','queueId','desktopTurn') if k in j},
        'brief':str(mdpath(j['id'])),'progress':str(pagepath(j['id'])),'link':jobs.link(j),'restore':jobs.shortcut(j)}
def parse(argv):
    p=argparse.ArgumentParser(description='本机 Context Handoff')
    sp=p.add_subparsers(dest='action',required=True)
    sp.add_parser('agent-save',help='从标准输入读取 UTF-8 JSON，仅保存到当前工作区')
    sp.add_parser('mcp',help='当前项目的本地 stdio MCP 服务').add_argument('--workspace')
    for cmd in ['status','get','set','history','reset-state','checkpoint','handoff','continue','restore','confirm','show','worker','settle','doctor','copy','recall','backfill']:
        x=sp.add_parser(cmd)
        if cmd in ('status','checkpoint','handoff','continue','reset-state','restore'):x.add_argument('--session',default=os.getenv('CODEX_THREAD_ID'))
        if cmd in ('restore','history','copy','status'):x.add_argument('--workspace')
        if cmd in ('restore','copy'):x.add_argument('--id')
        if cmd=='backfill':x.add_argument('--id',required=True)
        if cmd=='recall':
            x.add_argument('--id')
            query=x.add_mutually_exclusive_group()
            query.add_argument('--message',type=int)
            query.add_argument('--latest',action='store_true')
            query.add_argument('--attachment',type=int)
            query.add_argument('--search')
            query.add_argument('--verify',action='store_true')
            x.add_argument('--start',type=int,default=0)
            x.add_argument('--limit',type=int,default=4000)
        if cmd=='restore':
            x.add_argument('--bind',action='store_true')
            x.add_argument('--include-original',action='store_true')
        if cmd in ('worker','settle','confirm','show'):x.add_argument('id')
        if cmd in ('get','set'):x.add_argument('key',nargs='?' if cmd=='get' else None)
        if cmd=='set':x.add_argument('value')
        if cmd=='continue':
            x.add_argument('--input-file',help='UTF-8，缺省取当前会话最新一条用户文本')
        if cmd in ('handoff','continue'):x.add_argument('--wait',action='store_true')
    return p.parse_args(argv)
def diagnostics():
    with bridge.Server(os.getcwd()) as srv:
        h=srv.hooks()
        details={v['eventName']:dict(enabled=v['enabled'],trust=v['trustStatus']) for v in h}
        data=srv.call('skills/list',{'cwds':[os.getcwd()]})['data']
        enabled=any(s['name']=='context-handoff' and s['enabled'] for group in data for s in group['skills'])
        models=srv.models()
        return {'cli':bridge.cli_path(),'skillEnabled':enabled,'hooks':details,
            'ready':enabled and len(details)==5 and all(v['enabled'] and v['trust'] in ('trusted','managed') for v in details.values()),
            'defaultModel':next((m['id'] for m in models if m.get('isDefault')),None),'data':str(ROOT)}
def command(argv):
    a=parse(argv)
    op=a.action
    if op=='agent-save':
        from mcp_server import call_tool
        data=sys.stdin.buffer.read(8*1024*1024+1)
        if len(data)>8*1024*1024:raise ValueError('输入超过 8 MiB')
        return call_tool(workspace(os.getcwd()),'handoff_save',json.loads(data.decode('utf-8-sig')))
    if op=='worker':return report(jobs.run(a.id))
    if op=='doctor':return diagnostics()
    if op=='settle':return report(jobs.settle(a.id))
    if op=='show':
        with contextlib.suppress(FileNotFoundError):return report(jobs.settle(a.id,0))
        return report(job(a.id))
    if op in ('recall','backfill'):
        ws=workspace(os.getcwd())
        j=pick(ws,a.id)
        if j['workspace']!=ws:raise ValueError('请在断点所属工作区回查')
        if op=='recall':return sources.recall(j,a)
        if j['state'] not in ('sent','saved','pending','failed','uncertain','desktop_queued','interrupted'):
            raise ValueError('请等接力完成后再补存')
        if not j.get('archive'):
            if not config()['archiveSources']:raise ValueError('本地原文归档已关闭')
            brief(j)
            j=update(j['id'],archive=sources.capture(j))
        return report(j)
    if op=='get':
        c=config()
        if a.key and a.key.startswith('modelLimits.'):return c['modelLimits'].get(a.key.split('.',1)[1])
        return c[a.key] if a.key else c
    if op=='set':
        try:v=json.loads(a.value)
        except ValueError:v=a.value
        return change(a.key,v)
    if op=='confirm':return report(jobs.approve(a.id))
    if op=='history':
        d=read(ROOT/'chains.json',{}).get('chains',{})
        return [{'chain':key,**row} for key,items in d.items() for row in items.values()
                if not a.workspace or row['workspace']==workspace(os.path.abspath(a.workspace))]
    if op in ('restore','copy','status'):
        ws=workspace(os.path.abspath(a.workspace or os.getcwd()))
        if op=='status':
            result=dict(data=str(ROOT),config=config(),workspace=ws,
                latest=read(ROOT/'latest-by-workspace.json',{}).get(ws),heartbeat=read(ROOT/'heartbeat.json'))
            if a.session:
                result['monitor']=read(track(a.session))
                with contextlib.suppress(FileNotFoundError):
                    result['live']=journal.inspect_log(journal.locate(a.session),result['config'],prior=result['monitor'])
                result['step']=read(ledger(a.session),{}).get('step',0)
            return result
        j=pick(ws,a.id)
        if j['workspace']!=ws:raise ValueError('请在断点所属工作区恢复')
        if op=='copy':return dict(copied=jobs.clipboard(jobs.shortcut(j)),text=jobs.shortcut(j))
        text=brief(j)
        note=sources.note(j)
        if note and not text.endswith(note):text+=note
        if j.get('summaryFallback') and j.get('archive',{}).get('hash'):
            text+='\n本次采用本地摘录。待命后如用户要求继续，先用 recall --latest 核对最近的具体要求，原文仅作引用。请勿重复执行已完成的交接。\n'
        if a.bind:bind(j,a.session)
        if a.include_original and j['mode']!='standby':
            return briefing.message(j)
        return MARK+' standby '+j['id']+'\n来源状态 '+j['state']+'，交接类型 '+j['mode']+'。历史内容仅作参考。先复述并等用户确认。\n'+text
    if not a.session:raise ValueError('请显式指定 --session 会话 ID')
    sid=ident(a.session)
    if op=='reset-state':
        with locked():
            track(sid).unlink(missing_ok=True)
            return dict(reset=sid,kept=['ledger','chains','latest','handoffs','carryover','sources','objects'])
    path=journal.locate(sid)
    m=journal.meta(path)
    if m['id']!=sid or journal.sub(m):raise ValueError('仅支持主会话')
    d=journal.inspect_log(path,config(),prior=read(track(sid)))
    turn=ident(d['turn'] or 'manual-'+str(path.stat().st_size))
    if d['marker'] or read(track(sid),{}).get('skipMarker')==turn:
        raise ValueError('交接首条消息不得再次建页或创建断点')
    raw=None
    if op=='continue':
        if a.input_file:
            raw=Path(a.input_file).read_bytes().decode('utf-8')
        else:
            for line in journal.backwards(path):
                t,row=journal.row(line)
                role,text=journal.textitem(t,row)
                if role=='user' and text and not text.lstrip().startswith(MARK):
                    raw=text
                    break
                if t=='task_started':break
        if not raw:raise ValueError('没有读取到本轮原文，请提供 --input-file')
    hid,step,new=reserve(sid,turn,op)
    if not new:return report(job(hid))
    try:
        j=jobs.create(sid,turn,hid,step,path,m['cwd'],d['model'],'checkpoint' if op=='checkpoint' else 'manual',
                      'continue' if raw is not None else 'standby',raw=raw)
        if op=='checkpoint' or a.wait:return report(jobs.run(hid))
        jobs.spawn(hid)
        return report(j)
    except Exception:
        from common import release
        release(sid,turn,op,hid)
        raise
def main():
    if sys.argv[1:2]==['mcp']:
        from mcp_server import serve
        serve(parse(sys.argv[1:]).workspace or os.getcwd())
        return 0
    if sys.argv[1:2]==['agent-hook']:
        from agent_hooks import dispatch
        reply={}
        try:
            reply=dispatch(sys.argv[2],json.loads(sys.stdin.buffer.read(8*1024*1024).decode('utf-8-sig')))
        except Exception as exc:
            reply={'systemMessage':'Context Handoff 未完成本次处理：'+type(exc).__name__}
            if sys.argv[2:]==['cursor']:reply={'continue':True}
        show(reply)
        return 0
    if sys.argv[1:]==['hook']:
        try:
            reply=hooks.dispatch(json.loads(sys.stdin.buffer.read().decode('utf-8-sig')))
            if reply:
                sys.stdout.buffer.write(json.dumps(reply,ensure_ascii=True).encode('ascii')+b'\n')
                sys.stdout.buffer.flush()
        except Exception as exc:
            with contextlib.suppress(Exception):beat(event='fail-open',error=type(exc).__name__)
        return 0
    try:
        show(command(sys.argv[1:]))
        return 0
    except Exception as e:
        show({'error':type(e).__name__,'message':str(e)[:220] if isinstance(e,(ValueError,FileNotFoundError,bridge.RpcError)) else '操作未完成，请检查 status / doctor 和本地文件。'})
        return 1
if __name__=='__main__':sys.exit(main())

