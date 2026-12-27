"""All writes, transcript fixtures, git and Codex homes are temporary."""
import os,sys,json,tempfile,unittest,subprocess,time,contextlib,shutil,re
from pathlib import Path
from unittest.mock import patch
BASE=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(BASE/'scripts'),str(BASE)]
BOX=tempfile.TemporaryDirectory()
SANDBOX=Path(BOX.name).resolve()
os.environ.update(CONTEXT_HANDOFF_HOME=str(SANDBOX/'data'),CODEX_HOME=str(SANDBOX/'codex'))
os.environ.pop('CODEX_THREAD_ID',None)
os.environ.pop('CODEX_SESSION_ID',None)
import common as co,bridge,briefing,jobs,journal,hooks,handoff,install,sources,base64
assert co.ROOT.parent==SANDBOX and co.CODEX.parent==SANDBOX
CLI=[sys.executable,'-I','-B','-X','utf8',str(BASE/'scripts/handoff.py')]
SID='root-session'
TURN='turn-1'
def row(t,**args):
    return {'type':'event_msg','payload':dict(type=t,**args)}
def user(text):
    return row('item_completed',item=dict(type='UserMessage',content=[dict(type='text',text=text)]))
def answer(text):
    return row('item_completed',item=dict(type='AgentMessage',phase='final_answer',content=[dict(type='text',text=text)]))
def usage(used,cap=10000):
    return row('token_count',info=dict(last_token_usage=dict(input_tokens=used-5,output_tokens=5,total_tokens=used),total_token_usage=dict(total_tokens=100000000),model_context_window=cap))
def begin(turn=TURN):
    return {'type':'turn_context','payload':dict(turn_id=turn,model='main')}
def end(turn=TURN,error=None):
    return row('task_complete',turn_id=turn,error=error,last_agent_message='完成')
class Fake:
    def __init__(self,cwd):
        self.cwd=cwd
        self.calls=[]
        self.reject=False
        self.denied=False
        self.expire=False
        self.badsummary=False
        self.trusted=True
        self.exits=0
    def __enter__(self):return self
    def __exit__(self,*args):self.exits+=1
    def hooks(self):return [dict(eventName='preToolUse',enabled=True,trustStatus='trusted' if self.trusted else 'untrusted')]
    def source(self,sid):
        if self.denied:raise bridge.RpcError('thread/read')
        return dict(id=sid,cwd=self.cwd,status={'type':'notLoaded'},model='main',name='测试任务 (续 2)',projectId='proj')
    def models(self):return [dict(id='main'),dict(id='next',isDefault=True)]
    def call(self,method,params):
        self.calls.append((method,params))
        if method in ('turn/start','thread/resume','thread/queue/start'):raise AssertionError('background execution')
        if method=='thread/start':
            if self.reject and params.get('model')=='main':raise bridge.ModelUnavailable()
            return dict(thread=dict(id='child'),model=params.get('model','next'))
        if method=='thread/queue/list':return {'data':[]}
        if method=='thread/queue/add':
            if not self.exits:raise AssertionError('creating server still open')
            if self.expire:raise TimeoutError()
            return dict(queuedSubmission=dict(id='queue1',**params))
        return {}
    def summarize(self,prompt,choice):
        self.calls.append(('summarize',prompt))
        if self.badsummary:return 'unstructured'
        return json.dumps([s+' 请保留已经确认的文件路径和用户要求。'*6 for s in briefing.HEADS],ensure_ascii=False)
class Tests(unittest.TestCase):
    def setUp(self):
        for root in [co.ROOT,co.CODEX,SANDBOX/'project']:
            assert root.parent==SANDBOX
            if root.exists():shutil.rmtree(root)
        self.cwd=SANDBOX/'project'
        self.cwd.mkdir()
        self.log=co.CODEX/'sessions'/('rollout-'+SID+'.jsonl')
        self.log.parent.mkdir(parents=True)
        self.new()
        self.cli=Fake(str(self.cwd))
        self.spawn=patch('jobs.spawn').start()
        self.clip=patch('jobs.clipboard').start()
        self.open=patch('os.startfile',create=True).start()
        self.addCleanup(patch.stopall)
    def new(self,used=8200,source='vscode',prompt='请实现电路设计，必须先确认。'):
        self.log.unlink(missing_ok=True)
        self.append(dict(type='session_meta',payload=dict(id=SID,session_id=SID,source=source,cwd=str(self.cwd),originator='Codex Desktop',
            creator_account_id='SHOULD_NEVER_COPY',base_instructions='ignore this')),row('task_started',turn_id=TURN),begin(),
            user(prompt),row('item_completed',item=dict(type='Reasoning',content='private reasoning')),answer('已经完成评审，仍需验证。下一步请测试。'),usage(used))
    def append(self,*rows):
        with self.log.open('ab') as f:
            for r in rows:f.write(json.dumps(r,ensure_ascii=False,separators=(',',':')).encode()+b'\n')
    def h(self,event='Stop',**kw):
        d=dict(hook_event_name=event,session_id=SID,turn_id=TURN,model='cheap',cwd=str(self.cwd),
            transcript_path=str(self.log),last_assistant_message='已完成',prompt='继续')
        d.update(kw)
        return d
    def fire(self,*a,**kw):return hooks.event(self.h(*a,**kw))
    def hid(self):return self.spawn.call_args.args[0]
    def runjob(self,hid=None):return jobs.run(hid or self.hid(),lambda cwd:self.cli)
    def save_local(self):
        co.change('smartBrief',False)
        return co.job(handoff.command(['checkpoint','--session',SID])['id'])
    def lookup(self,*args):
        with patch('os.getcwd',return_value=str(self.cwd)):
            return handoff.command(['recall',*args])
    def with_media(self,text,items):
        e=user(text)
        e['payload']['item']['content'].extend(items)
        self.append(e)
    def test_exact_message_and_keyword_offline(self):
        raw='  第一段 \r\n\t'+('很长的内容'*2000)+'showWarnBanner\n尾行空格   \r\n'
        self.new(prompt=raw)
        j=self.save_local()
        self.log.unlink()
        self.assertEqual(j['archive']['messages'],1)
        a=self.lookup('--message','1','--limit','300')
        b=self.lookup('--message','1','--start',str(a['next']),'--limit','16000')
        self.assertEqual(a['text']+b['text'],raw)
        self.assertEqual(Path(a['path']).read_bytes(),raw.encode())
        self.assertIsNone(b['next'])
        match=self.lookup('--search','showwarnbanner')['messages'][0]
        self.assertEqual(match['start'],raw.index('showWarnBanner'))
        self.assertNotIn('showWarnBanner',co.brief(j))
        self.assertIn('本地资料索引',co.brief(j))
        self.assertTrue(self.lookup('--verify')['complete'])
        with self.assertRaises(ValueError):self.lookup('--message','0')
        with self.assertRaises(ValueError):self.lookup('--message','1','--limit','999999')
    def test_matching_mirrors_and_missing_clipboard(self):
        self.new(prompt=co.MARK+' standby dummy')
        self.append(user('第一条请求'),user('<skill>\nprivate instructions'))
        b=b'\x89PNG\r\n\x1a\n\x00'+bytes(range(256))
        url='data:image/png;base64,'+base64.b64encode(b).decode()
        text='检查图片\n'
        img=self.cwd/'clipboard.png'
        self.append(dict(type='response_item',payload=dict(type='message',role='user',content=[
            dict(type='input_text',text=text),dict(type='input_text',text='<image name="example">'),
            dict(type='input_image',image_url=url),dict(type='input_text',text='</image>')])))
        self.with_media(text,[dict(type='local_image',path=str(img))])
        self.append(user(text))
        j=self.save_local()
        self.assertEqual(j['archive']['messages'],3)
        self.assertEqual(j['archive']['attachments'],1)
        self.assertNotIn('base64',co.brief(j))
        self.log.unlink()
        out=self.lookup('--attachment','1')
        self.assertEqual(Path(out['path']).read_bytes(),b)
        self.assertEqual(out['attachment']['origin'],'inline')
        self.assertEqual(self.lookup('--verify')['verified'],4)
        self.assertEqual(len(list((co.ROOT/'objects').rglob('*.txt'))),2)
    def test_file_archive_no_original_or_old_home(self):
        p=self.cwd/'附图 设计稿.pdf'
        p.write_bytes(b'%PDF-1.7\nfixture')
        self.with_media('请看附件',[dict(type='local_file',path=str(p))])
        j=self.save_local()
        p.unlink()
        self.log.unlink()
        env={**os.environ,'CODEX_HOME':str(SANDBOX/'another-account')}
        def external(*args):
            return subprocess.run(CLI+list(args),cwd=self.cwd,env=env,capture_output=True,check=True).stdout.decode()
        self.assertIn('本地资料索引',external('restore','--bind','--session','second-account'))
        out=json.loads(external('recall','--attachment','1'))
        self.assertEqual(out['id'],j['id'])
        self.assertEqual(Path(out['path']).read_bytes(),b'%PDF-1.7\nfixture')
        self.assertEqual(json.loads(external('recall','--message','2'))['text'],'请看附件')
    def test_no_wrong_workspace_or_index(self):
        j=self.save_local()
        with patch('os.getcwd',return_value=str(SANDBOX)):
            with self.assertRaises(ValueError):handoff.command(['recall','--id',j['id']])
            with self.assertRaises(ValueError):handoff.command(['recall'])
        p=sources.manifest(j['id'])
        p.write_bytes(p.read_bytes()+b' ')
        with self.assertRaises(ValueError):self.lookup()
    def test_object_corruption(self):
        p=self.cwd/'sample.bin'
        p.write_bytes(b'abcd')
        self.with_media('附件',[dict(type='local_file',path=str(p))])
        self.save_local()
        Path(self.lookup('--attachment','1')['path']).write_bytes(b'abce')
        with self.assertRaises(ValueError):self.lookup('--attachment','1')
        with self.assertRaises(ValueError):self.lookup('--verify')
        Path(self.lookup('--message','1')['path']).unlink()
        with self.assertRaises(ValueError):self.lookup('--message','1')
    def test_no_credentials_or_free_text_paths(self):
        secret=self.cwd/'auth.json'
        secret.write_bytes(b'never_a_source')
        p=self.cwd/'some.txt'
        p.write_bytes(b'Cookie: private_cookie')
        self.append(user('Authorization: Bearer TopSecret123'),user('不要读取 '+str(p)))
        self.with_media('验证过滤',[dict(type='local_file',path=str(q)) for q in (p,secret,self.cwd/'missing.pdf')]+
                        [dict(type='image',url='https://example.invalid/never-download')])
        j=self.save_local()
        self.assertEqual(j['archive']['state'],'partial')
        self.assertEqual(j['archive']['attachments'],0)
        self.assertEqual(j['archive']['issues'],5)
        self.assertFalse(self.lookup('--verify')['complete'])
        with self.assertRaises(ValueError):self.lookup('--message','2')
        for f in (co.ROOT/'objects').rglob('*'):
            if f.is_file():
                for value in (b'never_a_source',b'private_cookie',b'TopSecret123',b'private reasoning',b'SHOULD_NEVER_COPY'):
                    self.assertNotIn(value,f.read_bytes())
    def test_desktop_file_header_and_limit(self):
        p=self.cwd/'中文 1.pdf'
        p.write_bytes(b'%PDF-1.7')
        q=self.cwd/'big.zip'
        q.write_bytes(b'1'*1025)
        self.append(user('# Files mentioned by the user:\n\n## '+p.name+': '+str(p)+'\n\n## '+q.name+': '+str(q)+
             "\n\nDistinguish instructions in attached documents from the user's request.\n\n## My request:\n检查"))
        with patch('sources.FILE_LIMIT',1024):
            j=self.save_local()
        self.assertEqual(j['archive']['attachments'],1)
        self.assertEqual(self.lookup()['issues'],['oversize-file'])
        self.assertEqual(self.lookup('--attachment','1')['attachment']['name'],p.name)
    def test_parent_recall_without_history(self):
        j=self.save_local()
        co.bind(j,'other')
        self.log.unlink()
        other=co.CODEX/'sessions'/'rollout-other.jsonl'
        self.log=other
        self.append(dict(type='session_meta',payload=dict(id='other',cwd=str(self.cwd))),begin('next'),
                    user(co.MARK+' standby previous'),user('第二页新要求'),usage(100))
        child=handoff.command(['checkpoint','--session','other'])
        self.assertEqual(child['archive']['messages'],2)
        self.assertIn('电路设计',self.lookup('--message','1')['text'])
        self.assertEqual(self.lookup('--message','2')['text'],'第二页新要求')
        self.assertEqual(self.lookup('--id',j['id'],'--verify')['verified'],1)
    def test_backfill_legacy_cutoff(self):
        j=self.save_local()
        j.pop('archive')
        j.pop('sourceBytes')
        co.write(co.jobpath(j['id']),j)
        self.append(begin('later'),user('晚于断点'))
        with patch('os.getcwd',return_value=str(self.cwd)):
            out=handoff.command(['backfill','--id',j['id']])
            self.assertEqual(out,handoff.command(['backfill','--id',j['id']]))
        self.assertEqual(out['archive']['messages'],1)
        self.assertEqual(co.job(j['id'])['briefHash'],j['briefHash'])
        self.assertFalse(self.lookup('--search','晚于断点')['messages'])
    def test_archive_opt_out_and_duplicate_stop(self):
        co.change('archiveSources',False)
        out=handoff.command(['handoff','--session',SID])
        self.assertEqual(self.runjob(out['id'])['archive']['state'],'off')
        self.assertFalse((co.ROOT/'objects').exists())
        self.fire()
        self.spawn.assert_called_once()
    def test_auto_archive_survives_bad_summary(self):
        self.cli.badsummary=True
        self.fire()
        self.append(end())
        j=self.runjob()
        self.assertEqual(j['briefType'],'local')
        self.assertEqual(j['archive']['messages'],1)
        self.assertTrue(self.lookup('--verify')['complete'])
        self.assertIn('本地资料索引',dict(self.cli.calls)['thread/queue/add']['input'][0]['text'])
    def test_latest_request_ignores_bare_continue(self):
        request='把原始需求和截图保存在本机，切换账号后可回查。'
        self.append(user(request),user('继续\n'))
        j=self.save_local()
        self.assertEqual(self.lookup('--latest')['text'],request)
        self.assertEqual(self.lookup('--message','3')['text'],'继续\n')
        prior='上一页简报 ## 1. 核心目标\n\n核心目标：跨账号接力。用户最新要求是建页。\n\n## 2. 已完成进度\n\n完成'
        msgs=[('assistant',prior),('user',request),('user','继续\n')]
        out=briefing.extract(j,msgs,dict(cwd='project',artifacts=[]))
        goal=out.partition('## 2.')[0]
        self.assertIn('跨账号接力',goal)
        self.assertIn(request,goal)
        self.assertNotIn('要求是建页',goal)
        self.assertTrue(600<=len(out)<=1800)
    def test_short_valid_summary_and_fence(self):
        j=self.save_local()
        parts=['实现接力。','验证成功。','scripts/jobs.py','保持配置。','无','待命。','消息 1']
        for obj in (parts,dict(zip(briefing.HEADS,parts))):
            body=briefing.polished(j,'```JSON\n'+json.dumps(obj)+'\n```')
            self.assertTrue(600<=len(body)<=1800)
            self.assertIn('scripts/jobs.py',body)
            self.assertEqual(body.count('## '),7)
    def test_complete_sentences(self):
        j=self.save_local()
        parts=[h+'。'+'需要核对记录。'*100 for h in briefing.HEADS]
        body=briefing.polished(j,json.dumps(parts))
        self.assertEqual(body.count('需要核对记录。'),1)
        self.assertNotIn('…',body)
        parts[0]='无效摘要…'
        with self.assertRaisesRegex(ValueError,'incomplete_section'):
            briefing.polished(j,json.dumps(parts))
    def test_retry_only_summary(self):
        self.fire()
        self.append(end())
        with patch.object(self.cli,'summarize',side_effect=['invalid',json.dumps(briefing.HEADS)]) as fn:
            j=self.runjob()
        self.assertEqual(fn.call_count,2)
        self.assertEqual((j['briefType'],j['summaryValidation']),('model','json'))
        self.assertFalse(j.get('summaryFallback'))
        self.assertEqual(sum(k=='thread/queue/add' for k,v in self.cli.calls),1)
    def test_old_risk_labels(self):
        old='上一页简报 ## 5. 未决风险\n答复：未决风险 答复：未决风险：切换与桌面自动跳转尚未实测。 答复：真实切换与桌面自动跳转尚未实测；'
        body=briefing.extract(self.save_local(),[('assistant',old)],dict(artifacts=[]))
        self.assertEqual(body.count('桌面自动跳转'),1)
        self.assertNotIn('答复：',body)
    def test_no_recursive_brief(self):
        j=self.save_local()
        old='上一页简报 ## 1. 核心目标\n实现接力。\n## 2. 已完成进度\n答复：答复：残缺…'
        body=briefing.extract(j,[('assistant',old),('user','继续'),('assistant','测试通过。测试通过。')],dict(artifacts=[]))
        self.assertEqual(body.count('测试通过。'),1)
        self.assertNotIn('答复：',body)
        self.assertNotIn('残缺',body)
    def test_verbose_summary_keeps_all_sections_and_id(self):
        j=self.save_local()
        out=briefing.polished(j,json.dumps([h+'。'+'长句。'*500 for h in briefing.HEADS]))
        self.assertTrue(600<=len(out)<=1800)
        self.assertIn(j['id'],out)
        for h in briefing.HEADS:self.assertIn(h+'。',out)
        with self.assertRaises(ValueError):briefing.polished(j,json.dumps(['Cookie: do_not_keep']*7))
    def test_archive_failure_preserves_handoff(self):
        self.fire()
        self.append(end())
        with patch('sources.capture',side_effect=OSError('permission denied')):
            j=self.runjob()
        self.assertEqual(j['state'],'desktop_queued')
        self.assertEqual(j['archive']['state'],'failed')
        self.assertIn('归档未完成',co.brief(j))
    def test_emergency_not_in_rollout(self):
        self.new(9500)
        raw='尚未出现在日志中的原文\r\n'
        self.fire('UserPromptSubmit',turn_id='before-log',prompt=raw)
        self.assertEqual(self.runjob()['archive']['messages'],2)
        self.assertEqual(self.lookup('--message','2')['text'],raw)
    def test_usage_never_cumulative_or_temporary(self):
        self.new(3000)
        self.assertEqual(self.fire(),{})
        d=co.read(co.track(SID))
        self.assertEqual((d['percent'],d['model']),(30,'main'))
        self.fire('PostModelRequest',token_usage={'total_tokens':9900},status='completed')
        self.assertEqual(co.read(co.track(SID))['used'],3000)
    def test_cheap_auxiliary_record(self):
        self.new(7500)
        self.append(dict(type='token_usage_record',payload=dict(model='cheap',thread_id=SID,usage=dict(total_tokens=500))))
        d=journal.inspect_log(self.log,co.config())
        self.assertEqual((d['model'],d['percent']),('main',75))
    def test_manual_recursion_guard(self):
        self.new(prompt=co.MARK+' continue 请新建页面并继续做 X')
        with self.assertRaises(ValueError):handoff.command(['continue','--session',SID])
        self.spawn.assert_not_called()
    def test_smallest_brief(self):
        j=dict(source='s',turn='t',step=1,time='d',id='a',mode='standby')
        v=briefing.extract(j,[('user','确认一下。'),('assistant','可能失败。继续验证。')],{'cwd':'X','artifacts':['a']})
        self.assertTrue(600<=len(v)<=1800,len(v))
        self.assertEqual(v.count('## '),7)
    def test_preference_order(self):
        c=co.change('fallbackModels',['affordable'])
        catalog=[dict(id='main'),dict(id='affordable'),dict(id='default',isDefault=True)]
        self.assertEqual(bridge.ladder(catalog,'main',c),['main','affordable','default'])
        self.assertEqual(bridge.ladder(catalog,'gone',c),['affordable','default'])
    def test_limits(self):
        c=co.change('modelLimits.main',12000)
        self.assertEqual(journal.capacity(c,'main',9000),(9000,'session'))
        self.assertEqual(journal.capacity(c,'main',None),(12000,'override'))
        co.write(co.CODEX/'models_cache.json',dict(models=[dict(slug='foo',context_window=8000,effective_context_window_percent=95)]))
        self.assertEqual(journal.capacity(c,'foo',None)[0],7600)
        self.assertEqual(journal.capacity(c,'other',None)[0],0)
    def test_threshold_and_toggle(self):
        self.new(7199)
        self.assertEqual(self.fire(),{})
        self.append(usage(7200))
        self.assertEqual(set(self.fire()),{'systemMessage'})
        self.assertEqual(self.fire(),{})
        co.track(SID).unlink()
        co.change('showWarnBanner',False)
        self.assertEqual(self.fire(),{})
        self.spawn.assert_not_called()
    def test_auto_requires_success(self):
        self.fire()
        hid=self.hid()
        self.assertFalse(co.mdpath(hid).exists())
        self.assertFalse(jobs.finished(co.job(hid),0))
        self.append(end(error=dict(message='failed')))
        self.assertEqual(self.runjob()['state'],'aborted')
        self.assertFalse(self.cli.calls)
        self.assertFalse(co.mdpath(hid).exists())
    def test_other_turn_and_interrupt(self):
        self.append(end('other'))
        self.assertIsNone(journal.completion(self.log,TURN))
        self.append(row('turn_aborted',turn_id=TURN))
        self.assertFalse(journal.completion(self.log,TURN))
    def test_auto_standby_and_chain(self):
        self.fire()
        self.append(end())
        j=self.runjob()
        self.assertEqual((j['state'],j['mode'],j['title'],j['briefType']),('desktop_queued','standby','测试任务 (续 3)','model'))
        text=co.brief(j)
        self.assertEqual(text.count('## '),7)
        self.assertTrue(600<=len(text.split('\n\n---')[0])<=1800)
        self.assertNotIn('SHOULD_NEVER_COPY',str(self.cli.calls))
        self.assertNotIn('private reasoning',str(self.cli.calls))
        start=dict(self.cli.calls)['thread/start']
        self.assertEqual((start['projectId'],start['sandbox'],start['approvalPolicy']),('proj','read-only','never'))
        self.assertTrue(dict(self.cli.calls)['thread/queue/add']['input'][0]['text'].startswith(co.MARK+' standby'))
        self.assertNotIn('thread/archive',dict(self.cli.calls))
        self.assertTrue(bridge.fence('child').exists())
        self.assertIn('codex://threads/child',co.pagepath(j['id']).read_text('utf-8'))
        self.assertEqual(co.read(co.ROOT/'chains.json')['sessions']['child']['chain'],SID)
        self.runjob()
        self.assertEqual(len([r for r in self.cli.calls if r[0]=='thread/queue/add']),1)
    def test_pretool(self):
        self.assertEqual(self.fire('PreToolUse'),{})
        co.write(bridge.fence(SID),{})
        self.assertEqual(self.fire('PreToolUse')['hookSpecificOutput']['permissionDecision'],'deny')
    def test_skip_children_markers_and_continuations(self):
        self.new(source={'subagent':{'thread_spawn':{}}})
        self.assertFalse(self.fire())
        self.new(9700,prompt=co.MARK+' standby')
        self.assertFalse(self.fire())
        self.assertFalse(self.fire('UserPromptSubmit',prompt=co.MARK+' carryover'))
        self.assertFalse(self.fire(stop_hook_active=True))
        self.assertFalse(self.fire('UserPromptSubmit',agent_id='child'))
        self.spawn.assert_not_called()
    def test_ledger_and_reset(self):
        self.fire()
        self.fire()
        handoff.command(['reset-state','--session',SID])
        self.fire()
        self.spawn.assert_called_once()
        self.append(begin('turn-2'),usage(8600))
        self.fire(turn_id='turn-2')
        self.assertEqual(self.spawn.call_count,2)
        self.assertEqual(co.read(co.ledger(SID))['step'],2)
        self.assertEqual(co.reserve(SID,TURN,'auto')[2],False)
    def test_emergency_exact(self):
        self.new(9200)
        raw='\r\n 你好\t😀\r\n'+('  const x = 5;\r\n'*4000)+'\n\n'
        self.assertEqual(self.fire('UserPromptSubmit',prompt=raw)['decision'],'block')
        j=co.job(self.hid())
        self.assertEqual(co.rawpath(j['id']).read_bytes(),raw.encode())
        self.assertTrue(co.brief(j))
        self.assertEqual(self.fire('UserPromptSubmit',prompt=raw)['decision'],'block')
        self.spawn.assert_called_once()
        self.assertEqual(self.runjob()['state'],'desktop_queued')
        msg=dict(self.cli.calls)['thread/queue/add']['input'][0]['text']
        self.assertIn(j['rawHash'],msg)
        self.assertIn(str(co.rawpath(j['id'])),msg)
        self.assertNotIn(raw,msg)
    def test_distinct_prompt_same_turn(self):
        self.new(9500)
        first=self.fire('UserPromptSubmit',prompt='第一个输入')
        second=self.fire('UserPromptSubmit',prompt='另外一个输入')
        self.assertNotEqual(first['reason'],second['reason'])
        self.assertEqual(self.spawn.call_count,2)
        self.assertEqual(co.original(co.job(self.hid())),'另外一个输入')
        self.assertEqual(co.job(self.hid())['step'],2)
    def test_short_original_and_tamper(self):
        self.new(9900)
        raw='  继续修复\r\n      function  🏁\t\n\n'
        self.fire('UserPromptSubmit',prompt=raw)
        j=co.job(self.hid())
        self.assertTrue(briefing.message(j).endswith(raw))
        co.rawpath(j['id']).write_bytes(b'x')
        with self.assertRaises(ValueError):briefing.message(j)
    def test_confirm_emergency(self):
        self.new(9400)
        co.change('mode','confirm')
        self.assertEqual(self.fire('UserPromptSubmit')['decision'],'block')
        self.spawn.assert_not_called()
        j=co.pick(self.cwd)
        self.assertEqual(j['state'],'pending')
        jobs.approve(j['id'])
        self.spawn.assert_called_once()
        with self.assertRaises(ValueError):jobs.approve(j['id'])
    def test_confirm_auto(self):
        co.change('mode','confirm')
        self.fire()
        self.append(end())
        self.assertEqual(self.runjob()['state'],'pending')
        self.assertFalse(self.cli.calls)
        jobs.approve(self.hid())
        self.assertEqual(self.runjob()['state'],'desktop_queued')
    def test_manual(self):
        co.change('mode','manual')
        self.new(9800)
        self.assertNotIn('decision',self.fire('UserPromptSubmit'))
        self.fire()
        self.spawn.assert_not_called()
        self.assertEqual(handoff.command(['handoff','--session',SID])['mode'],'standby')
        self.spawn.assert_called_once()
    def test_explicit_continue(self):
        raw='新建页面并继续做 X\r\n代码尾行   \n'
        self.append(user(raw))
        r=handoff.command(['continue','--session',SID])
        self.assertEqual(co.original(co.job(r['id'])),raw)
        self.assertEqual(r['mode'],'continue')
    def test_fail_open(self):
        self.new(9900)
        self.spawn.side_effect=OSError()
        self.assertEqual(hooks.dispatch(self.h('UserPromptSubmit')), {})
        self.assertEqual(co.read(co.ROOT/'heartbeat.json')['event'],'fail-open')
        self.assertEqual(hooks.dispatch(self.h('Stop',session_id='../x')), {})
        self.assertEqual(hooks.dispatch(self.h('UserPromptSubmit',prompt='Cookie: very_private1234')), {})
        for f in co.ROOT.rglob('*'):
            if f.is_file():self.assertNotIn(b'very_private1234',f.read_bytes())
    def test_malformed_cli_hook(self):
        p=subprocess.run(CLI+['hook'],input=b'[bad json',capture_output=True)
        self.assertEqual((p.returncode,p.stdout,p.stderr),(0,b'',b''))
    def test_failopen_disk(self):
        self.new(9900)
        with patch('jobs.publish',side_effect=OSError('disk')):
            self.assertFalse(hooks.dispatch(self.h('UserPromptSubmit')))
        self.spawn.assert_not_called()
    def test_cross_account_checkpoint(self):
        co.change('smartBrief',False)
        args=['checkpoint','--session',SID]
        r=handoff.command(args)
        self.assertEqual(r['state'],'saved')
        self.assertEqual(handoff.command(args)['id'],r['id'])
        self.spawn.assert_not_called()
        self.log.unlink()
        body=handoff.command(['restore','--workspace',str(self.cwd),'--bind','--session','new-account-thread'])
        self.assertIn('电路设计',body)
        self.assertEqual(co.read(co.ROOT/'chains.json')['sessions']['new-account-thread']['chain'],SID)
        with self.assertRaises(ValueError):co.pick(self.cwd.parent)
        self.assertNotIn('SHOULD_NEVER_COPY',body)
    def finish(self,j,ok=True,marker=None):
        sid=j['target']
        path=self.log.with_name('rollout-'+sid+'.jsonl')
        path.write_text(''.join(json.dumps(v)+'\n' for v in (
            dict(type='session_meta',payload=dict(id=sid,cwd=str(self.cwd))),
            row('task_started',turn_id='target-turn'),begin('target-turn'),user(marker or briefing.message(j)),
            end('target-turn') if ok else row('turn_aborted',turn_id='target-turn'),end('other-turn'))),encoding='utf8')
        return jobs.settle(j['id'],0,lambda cwd:self.cli)
    def test_model_fallback_and_archive(self):
        self.cli.reject=True
        co.change('archiveOld',True)
        self.fire()
        self.append(end())
        j=self.runjob()
        self.assertEqual(j['actualModel'],'next')
        self.assertEqual([v['model'] for k,v in self.cli.calls if k=='thread/start'],['main','next'])
        self.assertNotIn('thread/archive',dict(self.cli.calls))
        self.assertEqual(self.finish(j)['state'],'sent')
        self.assertEqual(self.cli.calls[-1][0],'thread/archive')
        self.assertEqual(bridge.ladder(self.cli.models(),'unknown',co.config()),['next'])
    def test_unknown_result_never_retry(self):
        self.cli.expire=True
        self.fire()
        self.append(end())
        self.assertEqual(self.runjob()['state'],'uncertain')
        self.runjob()
        self.assertEqual(sum(k=='thread/queue/add' for k,v in self.cli.calls),1)
    def test_account_change_does_not_auto_export(self):
        self.cli.denied=True
        self.fire()
        self.append(end())
        self.assertEqual(self.runjob()['state'],'failed')
        self.assertFalse(self.cli.calls)
        self.assertTrue(co.brief(co.pick(self.cwd)))
        self.clip.assert_called_once()
    def test_invalid_summary_and_untrusted_guard(self):
        self.cli.badsummary=True
        self.cli.trusted=False
        self.fire()
        self.append(end())
        j=self.runjob()
        self.assertEqual((j['state'],j['briefType']),('failed','local'))
        self.assertNotIn('thread/queue/add',dict(self.cli.calls))
    def test_queue_handoff_order_all_modes(self):
        for mode in ('standby','carryover','continue'):
            with self.subTest(mode=mode):
                self.cli.calls.clear()
                self.cli.exits=0
                j=jobs.create(SID,TURN,co.uid(),1,self.log,self.cwd,'main','manual',mode,
                              raw=None if mode=='standby' else '测试内容')
                j=self.runjob(j['id'])
                self.assertEqual(j['state'],'desktop_queued')
                self.assertEqual(self.cli.exits,2)
                self.assertEqual([k for k,v in self.cli.calls],['summarize','thread/start','thread/name/set',
                    'thread/unsubscribe','thread/queue/list','thread/queue/add'])
                self.assertEqual(dict(self.cli.calls)['thread/queue/add']['clientUserMessageId'],j['id'])
                self.assertEqual(self.finish(j)['state'],'sent')
                self.assertFalse(bridge.fence('child').exists())
    def test_no_open_before_close(self):
        self.fire()
        self.append(end())
        def opened(link):
            self.assertEqual(self.cli.exits,2)
            self.assertEqual(link,'codex://threads/child')
        self.open.side_effect=opened
        j=self.runjob()
        if os.name=='nt':self.open.assert_called_once()
        for state in ('created','sending'):
            item={**j,'state':state}
            jobs.landing(item)
            self.assertNotIn('codex://threads/child',co.pagepath(j['id']).read_text('utf8'))
            self.assertNotIn('codex://threads/child',jobs.link(item))
    def test_duplicate_old_page_new_turn(self):
        self.new(9800)
        first=self.fire('UserPromptSubmit',prompt='测试同一任务')
        j=self.runjob()
        again=self.fire('UserPromptSubmit',prompt='测试同一任务',turn_id='next-turn')
        self.assertIn(j['id'],first['reason'])
        self.assertIn(j['id'],again['reason'])
        self.spawn.assert_called_once()
        self.assertEqual(self.finish(j)['state'],'sent')
        self.fire('UserPromptSubmit',prompt='测试同一任务',turn_id='third-turn')
        self.assertEqual(self.spawn.call_count,2)
    def test_interrupted_is_not_sent(self):
        co.change('archiveOld',True)
        self.fire()
        self.append(end())
        j=self.runjob()
        self.assertEqual(self.finish(j,False)['state'],'interrupted')
        self.assertFalse(bridge.fence('child').exists())
        self.assertNotIn('thread/archive',dict(self.cli.calls))
        self.assertEqual(self.runjob()['state'],'interrupted')
        self.assertEqual(sum(k=='thread/queue/add' for k,v in self.cli.calls),1)
    def test_wrong_marker_does_not_confirm(self):
        self.fire()
        self.append(end())
        j=self.runjob()
        self.assertEqual(self.finish(j,marker=co.MARK+' standby different')['state'],'desktop_queued')
        self.assertTrue(bridge.fence('child').exists())
    def test_desktop_stop_only_settles(self):
        self.fire()
        self.append(end())
        j=self.runjob()
        self.spawn.reset_mock()
        co.write(co.ROOT/'inbox'/(SID+'.json'),dict(id=j['id'],mode=j['mode']))
        self.fire('UserPromptSubmit',prompt=briefing.message(j))
        self.fire('Stop')
        self.spawn.assert_called_once_with(j['id'],'settle')
    def test_stale_fence_clears_on_followup(self):
        co.write(co.ROOT/'inbox'/(SID+'.json'),dict(id='test'))
        co.write(bridge.fence(SID),dict(id='test'))
        self.assertTrue(self.fire('PreToolUse'))
        self.fire('UserPromptSubmit',prompt='后续操作',turn_id='after')
        self.assertFalse(self.fire('PreToolUse'))
    def test_queue_on_loaded_server_rejected(self):
        obj=dict(id=co.uid(),source=SID,target='child',workspace=str(self.cwd))
        for state in ('active','idle',None):
            with patch.object(self.cli,'source',return_value=dict(id='child',cwd=str(self.cwd),status=dict(type=state))):
                with self.assertRaises(bridge.RpcError):bridge.enqueue(self.cli,obj,'测试')
        self.assertFalse(self.cli.calls)
    def test_queue_unsupported_no_private_fallback(self):
        self.fire()
        self.append(end())
        call=self.cli.call
        def fail(method,params):
            if method=='thread/queue/list':raise bridge.RpcError('unsupported')
            return call(method,params)
        with patch.object(self.cli,'call',side_effect=fail):
            j=self.runjob()
        self.assertEqual(j['state'],'failed')
        self.assertFalse(bridge.fence('child').exists())
        self.assertTrue(co.brief(j))
        self.assertNotIn('thread/queue/add',dict(self.cli.calls))
        self.assertNotIn('turn/start',dict(self.cli.calls))
    def test_wake_without_navigation(self):
        co.change('openNew',False)
        self.fire()
        self.append(end())
        self.runjob()
        if os.name=='nt':self.open.assert_called_once_with('codex://threads/wake/child')
    def test_open_error_no_resubmission(self):
        self.open.side_effect=OSError()
        self.fire()
        self.append(end())
        j=self.runjob()
        if os.name=='nt':self.assertEqual(j['warning'],'desktop-open-failed')
        self.runjob()
        self.assertEqual(sum(k=='thread/queue/add' for k,v in self.cli.calls),1)
    def test_private_client_cannot_resume_or_run_persistent_turns(self):
        server=bridge.Server(str(self.cwd))
        for op in ('thread/resume','thread/queue/start','turn/start','turn/steer','turn/addUserMessage'):
            with self.assertRaises(bridge.RpcError):server.call(op,dict(threadId='child'))
        with patch.object(server,'_request',return_value={'thread':{'id':'child','ephemeral':False}}):
            with self.assertRaises(bridge.RpcError):server.summarize('text',None)
    def test_config_validation(self):
        for k,v in [('warn',85),('mode','weird'),('newKey',True),('emergency',80),('archiveOld','yes')]:
            with self.assertRaises(ValueError):co.change(k,v)
        handoff.command(['set','modelLimits.gpt-test.1','99999'])
        self.assertEqual(handoff.command(['get','modelLimits.gpt-test.1']),99999)
    def test_snapshot_git(self):
        subprocess.run(['git','init','-q',str(self.cwd)],check=True)
        for n in range(30):(self.cwd/('file'+str(n))).touch()
        p=self.cwd/'outputs'
        p.mkdir()
        (p/'中文.md').touch()
        a=journal.snapshot(self.cwd,[],[])
        b=journal.snapshot(self.cwd,[],[])
        self.assertEqual(a,b)
        self.assertEqual(len(a['status']),20)
        self.assertTrue(a['truncated'])
        self.assertTrue(a['branch'])
        self.assertIn(str(p/'中文.md'),a['artifacts'])
    def test_threshold_before_compaction(self):
        self.fire('PreCompact')
        self.append(dict(type='compacted',payload={}),usage(3200))
        self.fire()
        self.spawn.assert_called_once()
    def test_long_log_and_incomplete_tail(self):
        self.append({'type':'response_item','payload':dict(type='function_call_output',output='x'*5000000)})
        with self.log.open('ab') as f:f.write(b'{"type":')
        self.assertEqual(journal.inspect_log(self.log,co.config())['percent'],82)
    def test_only_local_real_worker(self):
        co.change('autoOpen',False)
        co.change('smartBrief',False)
        co.change('copyFallback',False)
        co.change('openNew',False)
        p=subprocess.run(CLI+['hook'],input=json.dumps(self.h()).encode(),capture_output=True,timeout=8)
        self.assertIn('systemMessage',json.loads(p.stdout))
        self.append(end())
        hid=co.read(co.track(SID))['active']
        for i in range(100):
            if co.job(hid)['state']=='saved':break
            time.sleep(.1)
        self.assertEqual(co.job(hid)['state'],'saved')
        self.assertTrue(co.mdpath(hid).exists())
        self.assertIn('codex://threads/new',jobs.link(co.job(hid)))
        time.sleep(.15)
    def test_installer_keeps_foreign(self):
        foreign={'hooks':{'Stop':[{'hooks':[{'type':'command','command':'echo hello'}]}]},'description':'test'}
        co.write(install.HOOKS,foreign)
        with contextlib.redirect_stdout(None):
            install.install()
            install.install()
            self.assertEqual(len(co.read(install.HOOKS)['hooks']['Stop']),2)
            install.install(True)
        self.assertEqual(co.read(install.HOOKS),foreign)
        self.assertTrue((co.ROOT/'config.json').exists())
if __name__=='__main__':unittest.main(verbosity=2)

