"""Optional integration test. Real Codex binary, disposable home, loopback model only."""
import json,os,sys,time,tempfile,threading,uuid,subprocess
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE/'scripts'))
area=tempfile.TemporaryDirectory()
where=Path(area.name).resolve()
home=where/'isolated-codex'
work=where/'test-project'
work.mkdir()
home.mkdir()
os.environ.update(CODEX_HOME=str(home),CONTEXT_HANDOFF_HOME=str(where/'local-data'),NO_PROXY='127.0.0.1,localhost')
for k in list(os.environ):
    if k.upper().startswith(('OPENAI_','CHATGPT_','AZURE_','CODEX_')) and k not in ('CODEX_HOME','CODEX_APP_RUNTIME_CLI_PATH'):
        os.environ.pop(k)
import bridge,common,briefing,journal
calls=[]
slow=threading.Event()
release=threading.Event()
class FakeHTTP(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.end_headers()
        self.wfile.write(b'{"models":[],"data":[]}')
    def do_POST(self):
        if not self.path.endswith('/responses') or self.headers.get('Authorization'):
            self.send_error(403)
            return
        raw=self.rfile.read(int(self.headers.get('Content-Length',0)))
        calls.append(raw)
        if len(calls)==3:
            slow.set()
            release.wait(20)
            return
        output='接力测试已收到，等待确认。'
        if b'SUMMARY_ONLY' in raw:
            output=json.dumps([h+' 根据模拟资料保留已经确认的文件范围与测试状态。'*4 for h in briefing.HEADS],ensure_ascii=False)
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.end_headers()
        resp={'id':'resp_'+uuid.uuid4().hex,'object':'response','model':'gpt-6.3-astra','status':'in_progress','output':[]}
        item=dict(id='msg_'+uuid.uuid4().hex,type='message',role='assistant',phase='final_answer',content=[],status='in_progress')
        def emit(typ,**kw):
            self.wfile.write(('event: '+typ+'\ndata: '+json.dumps(dict(type=typ,**kw),ensure_ascii=False)+'\n\n').encode())
            self.wfile.flush()
        emit('response.created',response=resp)
        emit('response.output_item.added',item=item,output_index=0)
        emit('response.output_text.delta',item_id=item['id'],output_index=0,content_index=0,delta=output)
        item.update(status='completed',content=[dict(type='output_text',text=output,annotations=[])])
        emit('response.output_item.done',item=item,output_index=0)
        resp.update(status='completed',output=[item],usage={'input_tokens':100,'output_tokens':15,'total_tokens':115})
        emit('response.completed',response=resp)
class Isolated(bridge.Server):
    def receive(self,end):
        m=super().receive(end)
        if m.get('error'):print('mock session RPC error',str(m['error'])[:600])
        if m.get('method') in ('error','turn/completed') and 'error' in str(m):
            detail=m.get('params',{}).get('error') or m.get('params',{}).get('turn',{}).get('error')
            if detail:print('mock rejected',str(detail)[:600])
        return m
    def call(self,method,params):
        r=super().call(method,params)
        if method=='initialize':
            if not Path(r['codexHome']).samefile(home):raise RuntimeError('拒绝在真实目录测试')
            if (home/'auth.json').exists():raise RuntimeError('测试目录不应包含凭据')
        if method=='thread/start' and r['thread']['modelProvider']!='handoff_mock':
            raise RuntimeError('拒绝使用非模拟提供方')
        return r
    def hooks(self):
        # This test double never grants trust and never changes config trust records.
        return [{'eventName':'preToolUse','enabled':True,'trustStatus':'trusted'}]
class TestDesktop(Isolated):
    # The other side of the connection simulates the foreground client.
    def call(self,method,params):
        if method in ('thread/resume','turn/start'):return self._request(method,params)
        return super().call(method,params)

def deliver(j,src,creator):
    payload=briefing.message(j)
    page=bridge.create_page(creator,j,src,[dict(id=j['model'],isDefault=True)],common.config())
    j.update(page)
    return payload

def queue(j,payload,creator):
    assert creator.proc.poll() is not None
    with Isolated(str(work)) as sender:
        qid=bridge.enqueue(sender,j,payload)
        assert not sender.call('thread/loaded/list',{})['data']
    assert sender.proc.poll() is not None
    print('creator and queue process exited before desktop resume')
    return qid

def take(srv,j,qid):
    tid=j['target']
    pending=srv.call('thread/queue/list',dict(threadId=tid))['data']
    assert len(pending)==1 and pending[0]['id']==qid
    assert srv.source(tid)['name']==j['title']
    srv.call('thread/resume',dict(threadId=tid))
    end=time.monotonic()+15
    while True:
        msg=srv.receive(end)
        if msg.get('method')=='turn/started' and msg['params']['threadId']==tid:
            return msg['params']['turn']['id']

def run():
    with ThreadingHTTPServer(('127.0.0.1',0),FakeHTTP) as http:
        threading.Thread(target=http.serve_forever,daemon=True).start()
        (home/'config.toml').write_text(f'''model_provider = "handoff_mock"
model = "gpt-6.3-astra"
web_search = "disabled"
[analytics]
enabled = false
[model_providers.handoff_mock]
name = "Handoff offline fixture"
base_url = "http://127.0.0.1:{http.server_port}/v1"
wire_api = "responses"
requires_openai_auth = false
request_max_retries = 0
stream_max_retries = 0
''',encoding='utf-8')
        try:
            with Isolated(str(work),timeout=12) as srv:
                model='gpt-6.3-astra'
                j={'id':common.uid(),'source':'simulated-source','part':1,'step':1,'turn':'test-turn','time':common.now(),
                   'model':model,'workspace':str(work),'mode':'standby','kind':'auto'}
                out=srv.summarize(common.MARK+' SUMMARY_ONLY',model)
                print('ephemeral result',len(out))
                body=briefing.polished(j,out)
                common.write(common.mdpath(j['id']),body)
                j['briefHash']=common.digest(body.encode())
                print('seven part brief',len(body))
                payload=deliver(j,{'name':'隔离测试'},srv)
            tid=j['target']
            qid=queue(j,payload,srv)
            assert len(calls)==1
            with TestDesktop(str(work)) as desktop:
                turn=take(desktop,j,qid)
                assert desktop.wait_turn(tid,turn,15)
                assert desktop.call('thread/queue/list',dict(threadId=tid))['data']==[]
                info=desktop.source(tid)
                assert info['name']=='隔离测试 (续 2)' and Path(info['cwd']).samefile(work)
                assert not json.loads(calls[0]).get('tools')
                assert len(calls)==2
                print('desktop completed standby; queue drained once')
            ln=journal.locate(tid)
            assert journal.delivery_result(ln,payload.splitlines()[0])==(turn,True)
            data=journal.inspect_log(ln,common.config())
            assert data['marker'] and data['used']==115
            raw='继续测试。\r\n   保留缩进和行尾空格   \r\n'
            j.update(id=common.uid(),source=tid,mode='carryover',part=2,kind='emergency')
            common.write(common.mdpath(j['id']),body)
            common.write(common.rawpath(j['id']),raw.encode())
            j['rawHash']=common.digest(raw.encode())
            with Isolated(str(work)) as srv:
                payload=deliver(j,info,srv)
            target=j['target']
            qid=queue(j,payload,srv)
            assert target!=tid and len(calls)==2
            with TestDesktop(str(work)) as desktop:
                turn=take(desktop,j,qid)
                assert slow.wait(10) and len(calls)==3
                msg=json.loads(calls[-1])['input']
                assert any(c.get('text','').endswith(raw) for it in msg if it.get('role')=='user' for c in it.get('content',[]))
                desktop.call('turn/interrupt',dict(threadId=target,turnId=turn))
                release.set()
                try:desktop.wait_turn(target,turn,10)
                except bridge.RpcError:pass
                else:raise AssertionError('expected interrupted turn')
                follow=desktop.call('turn/start',dict(threadId=target,input=[dict(type='text',text='test follow up')]))['turn']
                assert desktop.wait_turn(target,follow['id'],15)
                assert len(calls)==4
                print('desktop interrupted slow turn; follow-up completed; CRLF exact')
            assert journal.delivery_result(journal.locate(target),payload.splitlines()[0])==(turn,False)
        finally:
            http.shutdown()
if __name__=='__main__':run()

