"""Replay public host events and installed entrypoints with isolated profiles."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1]
PY = [sys.executable, '-I', '-B', '-X', 'utf8']
CLI = PY + [str(BASE / 'scripts/handoff.py')]
SETUP = PY + [str(BASE / 'install.py')]


def read(path):
    return json.loads(path.read_bytes())


class AgentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='Agent - 测试 ')
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.ws = self.home / 'project'
        self.ws.mkdir()
        self.data = self.home / 'data'
        self.env = dict(os.environ, USERPROFILE=str(self.home), HOME=str(self.home),
                        CODEX_HOME=str(self.home / 'codex'), CONTEXT_HANDOFF_HOME=str(self.data),
                        LOCALAPPDATA=str(self.home / 'local'))
        self.env.pop('CODEX_THREAD_ID', None)
        self.input = dict(messages=[dict(role='user', text='请把菜单改为中文。'),
                                    dict(role='assistant', text='已修改菜单。下一步测试。')])

    def process(self, args, raw=b'', code=0, cwd=None):
        result = subprocess.run(args, cwd=cwd or self.ws, env=self.env, input=raw,
                                capture_output=True, timeout=40)
        self.assertEqual(result.returncode, code, (result.stdout+result.stderr).decode('utf8','replace'))
        return result.stdout.decode('utf8')

    def run_cli(self, *args, value=None, **options):
        raw = json.dumps(value).encode() if value is not None else b''
        return self.process(CLI + list(args), raw, **options)

    def save(self, value=None):
        return json.loads(self.run_cli('agent-save', value=value or self.input))

    def fire(self, agent, event, session='s1', **values):
        h = dict(session_id=session, conversation_id=session, hook_event_name=event,
                 workspace_roots=[str(self.ws)], cwd=str(self.ws))
        h.update(values)
        return json.loads(self.run_cli('agent-hook', agent, value=h))

    def test_standby_fence_parent_and_recall(self):
        msg = '请修改 A，保持兼容。'
        self.fire('claude', 'UserPromptSubmit', prompt=msg)
        self.fire('claude', 'Stop', last_assistant_message='已更新 A。')
        reply = self.fire('claude', 'UserPromptSubmit', prompt='手动接力')
        self.assertIn('恢复断点', reply['hookSpecificOutput']['additionalContext'])
        hid = reply['systemMessage'].split()[-1]
        result = self.fire('gemini', 'BeforeAgent', prompt='恢复断点 '+hid)
        text = result['hookSpecificOutput']['additionalContext']
        self.assertIn(msg, text)
        self.assertIn('已更新 A', text)
        self.assertIn('standby', text)
        self.assertEqual(self.fire('gemini', 'BeforeTool')['decision'], 'deny')
        self.fire('gemini', 'AfterAgent', prompt_response='请确认')
        self.assertEqual(self.fire('gemini', 'PreCompress'), {})
        self.fire('gemini', 'BeforeAgent', prompt='然后修改 B。')
        self.assertEqual(self.fire('gemini', 'BeforeTool'), {})
        self.fire('gemini', 'AfterAgent', prompt_response='已修改 B。')
        self.fire('gemini', 'PreCompress')
        latest = json.loads(self.run_cli('recall', '--verify'))
        self.assertEqual(latest['verified'], 2)
        self.assertEqual(json.loads(self.run_cli('recall','--message','1'))['text'], msg)
        restored = self.run_cli('restore', '--bind', '--session', 'codex-child')
        self.assertIn('已修改 B', restored)
        self.assertEqual(read(self.data/'chains.json')['sessions']['codex-child']['restored'], latest['id'])

    def test_duplicate_compaction_and_injection(self):
        self.fire('claude', 'UserPromptSubmit', prompt='做一次验收。')
        one = self.fire('claude', 'PreCompact')
        two = self.fire('claude', 'PreCompact')
        self.assertEqual(one, two)
        self.assertEqual(len(json.loads(self.run_cli('history'))), 1)
        self.assertEqual(self.fire('claude','SessionStart','unrelated',source='startup'), {})
        restore = self.fire('claude', 'SessionStart', source='compact')
        self.assertIn('做一次验收', restore['hookSpecificOutput']['additionalContext'])
        self.assertEqual(self.fire('claude', 'SessionStart', source='compact'), {})

    def test_gemini_auto_precheck_waits_for_final_and_never_reinjects(self):
        self.fire('gemini','BeforeAgent',prompt='检查输入。')
        self.assertEqual(self.fire('gemini','PreCompress',trigger='auto'), {})
        self.assertEqual(json.loads(self.run_cli('history')), [])
        self.assertEqual(self.fire('gemini','AfterAgent',prompt_response='输入已检查。'), {})
        self.assertIn('输入已检查', self.run_cli('restore'))
        self.assertEqual(self.fire('gemini','BeforeAgent',prompt='处理下一项。'), {})
        self.assertFalse(any('launch' in read(p) for p in (self.data/'agent-sessions').glob('*.json')))

    def test_usage_threshold_and_subagent(self):
        self.assertEqual(self.fire('claude','UserPromptSubmit',prompt='ignore',agent_id='child'), {})
        self.fire('claude','UserPromptSubmit',prompt='验证工作区。')
        warn = self.fire('claude','Stop',context_tokens=7300,context_window_size=10000)
        self.assertIn('73.0%',warn['systemMessage'])
        self.assertEqual(json.loads(self.run_cli('history')), [])
        saved = self.fire('claude','Stop',context_usage_percent=85,last_assistant_message='已验证。')
        self.assertIn('恢复断点',saved['systemMessage'])
        self.assertNotIn('ignore',self.run_cli('restore'))

    def test_cursor_uses_one_root_and_final_text_only(self):
        self.fire('cursor', 'beforeSubmitPrompt', prompt='用户目标', workspace_roots=['a','b'])
        self.fire('cursor', 'beforeSubmitPrompt', prompt='测试产品。')
        self.fire('cursor', 'afterAgentThought', text='hidden')
        self.fire('cursor', 'afterAgentResponse', text='产品已完成。')
        self.fire('cursor', 'preCompact', context_usage_percent=85)
        text = self.run_cli('restore')
        self.assertIn('产品已完成', text)
        self.assertNotIn('hidden', text)
        self.assertEqual(json.loads(self.run_cli('recall','--verify'))['verified'], 1)

    def test_codebuddy_reads_only_matching_public_message(self):
        log = self.home / '.codebuddy/projects/project/s1.jsonl'
        log.parent.mkdir(parents=True)
        log.write_text(json.dumps(dict(type='assistant', message=dict(role='assistant',
            content=[dict(type='thinking', text='private-thought'),dict(type='text', text='已检查源码。')]))))
        self.fire('codebuddy','UserPromptSubmit',prompt='检查项目。')
        self.fire('codebuddy','Stop',transcript_path=str(log))
        self.fire('codebuddy','PreCompact')
        text = self.run_cli('restore')
        self.assertIn('已检查源码', text)
        self.assertNotIn('private-thought',text)

    def test_manual_mode_opt_out_and_filtered_data(self):
        self.run_cli('set','mode','manual')
        self.fire('claude','UserPromptSubmit',prompt='password=UNSAFE_TEST')
        self.fire('claude','UserPromptSubmit',prompt='整理目录。')
        self.assertEqual(self.fire('claude','PreCompact'), {})
        result = self.fire('claude','UserPromptSubmit',prompt='保存交接断点准备切号')
        self.assertIn('partial', result['systemMessage'])
        self.assertNotIn('UNSAFE_TEST', ''.join(p.read_text(encoding='utf8') for p in self.data.rglob('*.json')))
        self.run_cli('set','archiveSources','false')
        self.fire('gemini','BeforeAgent',prompt='DONT_BUFFER')
        self.assertNotIn('DONT_BUFFER',''.join(p.read_text(encoding='utf8') for p in self.data.rglob('*.json')))
        self.assertEqual(self.save()['archive']['state'],'off')

    def test_supplied_summary_attachment_and_corruption(self):
        path = self.ws/'图.txt'
        path.write_bytes(b'test')
        self.input['messages'][0]['attachments'] = [path.name]
        self.input['sections'] = ['项目目标。','已修改。','菜单文件。','保持接口。','待复测。','运行测试。','第一条消息。']
        saved = self.save()
        self.assertEqual(saved['briefType'],'agent')
        self.assertEqual(saved['archive']['attachments'],1)
        path.write_bytes(b'next')
        revised = self.save()
        self.assertNotEqual(saved['id'], revised['id'])
        self.assertEqual(Path(json.loads(self.run_cli('recall','--id',saved['id'],'--attachment','1'))['path']).read_bytes(), b'test')
        path.unlink()
        attachment = json.loads(self.run_cli('recall','--attachment','1'))
        obj = Path(attachment['path'])
        self.assertEqual(obj.read_bytes(), b'next')
        obj.write_bytes(b'bad!')
        self.run_cli('recall','--verify',code=1)

    def test_workspace_boundaries_and_invalid_roles(self):
        hid = self.save()['id']
        another = self.home/'other'
        another.mkdir()
        self.run_cli('restore','--id',hid,code=1,cwd=another)
        self.run_cli('recall','--id',hid,code=1,cwd=another)
        self.run_cli('agent-save',value=dict(self.input,parent_id=hid),code=1,cwd=another)
        for bad in [dict(role='tool',text='tool'),dict(role='user',text='path',attachments=['../x']),
                    dict(role='user',text='api_key=abcdef')]:
            self.run_cli('agent-save',value=dict(messages=[bad]),code=1)

    def test_concurrent_retry(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            ids = list(pool.map(lambda _:self.save()['id'], range(3)))
        self.assertEqual(len(set(ids)),1)
        self.assertEqual(len(json.loads(self.run_cli('history'))),1)

    def test_auto_launch_once_per_high_usage_interval(self):
        def finish(n, pct):
            self.fire('claude', 'UserPromptSubmit', prompt='阶段 '+str(n))
            self.fire('claude', 'Stop', last_assistant_message='执行完毕。', context_usage_percent=pct)
            return read(next((self.data/'agent-sessions').glob('*.json')))

        first = finish(1, 83)
        second = finish(2, 85)
        self.assertNotEqual(first['last'], second['last'])
        self.assertEqual(first['launch'], second['launch'])
        finish(3, 34)
        self.assertNotEqual(first['launch'], finish(4, 90)['launch'])

    def test_snapshot_changed_between_identical_requests(self):
        first = self.save()
        output = self.ws / 'outputs' / 'report.md'
        output.parent.mkdir()
        output.write_text('report')
        second = self.save()
        self.assertNotEqual(first['id'], second['id'])
        self.assertIn(output.name, self.run_cli('restore'))
        self.assertNotIn(output.name, self.run_cli('restore', '--id', first['id']))
        self.assertEqual(self.save()['id'], second['id'])

    def test_attachment_without_caption(self):
        path = self.ws / 'notes.txt'
        path.write_bytes(b'attachment without caption')
        value = dict(messages=[dict(role='user', text='', attachments=[path.name])])
        self.assertEqual(self.save(value)['archive']['attachments'], 1)
        self.assertEqual(json.loads(self.run_cli('recall', '--latest'))['text'], '')
        archived = json.loads(self.run_cli('recall', '--attachment', '1'))
        self.assertEqual(Path(archived['path']).read_bytes(), path.read_bytes())
        self.assertIn('notes.txt', self.run_cli('restore'))

    def test_stdio_legacy_and_modern(self):
        requests = [
            ('initialize',dict(protocolVersion='2025-06-18')), ('notifications/initialized',{}),
            ('tools/list',{}),('tools/call',dict(name='handoff_save',arguments=self.input)),
            ('tools/call',dict(name='handoff_restore')),
            ('tools/call',dict(name='handoff_recall', arguments={'verify':True})),
            ('tools/call',dict(name='handoff_history',arguments={'workspace':'../'})),
            ('server/discover',{}),('tools/list',dict(_meta={'io.modelcontextprotocol/protocolVersion':'2026-07-28'})),
            ('tools/list',dict(_meta={'io.modelcontextprotocol/protocolVersion':'unknown'})),('ping',{})]
        lines = [dict(jsonrpc='2.0',method=k,params=p,id=n) for n,(k,p) in enumerate(requests)]
        del lines[1]['id']
        raw = b'{\n'+b''.join(json.dumps(row).encode()+b'\n' for row in lines)
        replies = {r['id']:r for r in map(json.loads,self.process(CLI+['mcp'],raw).splitlines())}
        self.assertEqual(replies[None]['error']['code'],-32700)
        self.assertNotIn(1,replies)
        self.assertEqual(replies[0]['result']['protocolVersion'],'2025-06-18')
        self.assertEqual(len(replies[2]['result']['tools']),4)
        self.assertIn('standby',replies[4]['result']['content'][0]['text'])
        self.assertEqual(json.loads(replies[5]['result']['content'][0]['text'])['verified'],1)
        self.assertTrue(replies[6]['result']['isError'])
        self.assertIn('2026-07-28',replies[7]['result']['supportedVersions'])
        self.assertEqual(replies[8]['result']['resultType'],'complete')
        self.assertEqual(replies[9]['error']['code'],-32022)
        self.assertEqual(replies[10]['result'],{})

    def test_agent_only_install_merge_remove(self):
        host = self.home/'.gemini/settings.json'
        host.parent.mkdir()
        foreign = dict(hooks=dict(AfterAgent=[dict(hooks=[dict(command='other')])]),mcpServers=dict(other={}))
        host.write_text(json.dumps(foreign))
        agents = ['claude','codebuddy','gemini','cursor','copilot','workbuddy','kiro','generic']
        self.process(SETUP+['--agents',*agents])
        self.assertFalse((self.home/'codex/hooks.json').exists())
        self.assertEqual(len(read(host)['hooks']['AfterAgent']),2)
        raw = host.read_bytes()
        self.process(SETUP+['--agents',*agents])
        self.assertEqual(raw,host.read_bytes())
        self.process(SETUP+['--desktop','check'])
        entry = read(self.home/'.claude/settings.json')['hooks']['UserPromptSubmit'][0]['hooks'][0]
        event = dict(cwd=str(self.ws),session_id='id',hook_event_name='UserPromptSubmit',prompt='test')
        self.process([entry['command'],*entry['args']],json.dumps(event).encode())
        self.assertTrue(any((self.data/'agent-sessions').glob('*.json')))
        self.process(SETUP)
        self.assertEqual(len(read(self.home/'codex/hooks.json')['hooks']),5)
        self.process(SETUP+['--uninstall'])
        self.assertEqual(read(host),foreign)
        self.assertFalse((self.home/'.cursor/hooks.json').exists())
        self.assertFalse((self.home/'.workbuddy/mcp.json').exists())
        self.assertFalse((self.data/'bin/handoff.py').exists())

    def test_registration_conflict_is_atomic(self):
        config = self.home/'.workbuddy/mcp.json'
        config.parent.mkdir()
        config.write_bytes(b'{"mcpServers":{"context-handoff":{"command":"custom"}}}')
        self.process(SETUP+['--agents','claude','workbuddy'],code=1)
        self.assertFalse((self.home/'.claude/settings.json').exists())
        self.assertFalse((self.data/'runtime.json').exists())
        self.assertEqual(read(config)['mcpServers']['context-handoff']['command'],'custom')

    @unittest.skipUnless(os.name == 'nt','Windows only')
    def test_powershell_gemini_command_and_npm_entry(self):
        prefix = self.home / 'npm'
        package = prefix/'node_modules/@google/gemini-cli'
        package.mkdir(parents=True)
        (prefix/'gemini.cmd').write_bytes(b'')
        (prefix/'node.exe').write_bytes(b'')
        (package/'package.json').write_bytes(b'{"name":"@google/gemini-cli","bin":{"gemini":"cli.js"}}')
        js = package/'cli.js'
        js.write_bytes(b'')
        self.env['PATH'] = str(prefix)+os.pathsep+self.env['PATH']
        self.process(SETUP+['--agents','gemini'])
        self.assertEqual(read(self.data/'agent-terminals.json')['gemini'], [str(prefix/'node.exe'),str(js)])
        line = read(self.home/'.gemini/settings.json')['hooks']['BeforeAgent'][0]['hooks'][0]['command']
        event = dict(cwd=str(self.ws), session_id='check', hook_event_name='BeforeAgent', prompt='retained')
        self.process(['powershell.exe','-NoProfile','-NonInteractive','-Command',line],json.dumps(event).encode())
        state = read(next((self.data/'agent-sessions').glob('*.json')))
        self.assertEqual(state['messages'][0]['text'], 'retained')

    @unittest.skipUnless(os.name == 'nt','Windows only')
    def test_double_click_agent_install(self):
        self.env['PATH'] = str(Path(sys.executable).parent)+os.pathsep+self.env['PATH']
        self.process([os.environ['COMSPEC'],'/d','/c','多Agent安装.cmd'],b'1 2 5\r\n\r\n',cwd=BASE.parent)
        self.assertEqual(read(self.data/'runtime.json')['agents'],['claude','gemini','workbuddy'])
        self.assertFalse((self.home/'codex/hooks.json').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
