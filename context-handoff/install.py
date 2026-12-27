"""Install/remove only this package's registered entries; never grant trust."""
import argparse,os,sys,shutil,json,subprocess
from pathlib import Path
BASE=Path(__file__).resolve().parent
sys.path.insert(0,str(BASE/'scripts'))
from common import CODEX,ROOT,DEFAULTS,locked,read,write,config,digest

EVENTS={'UserPromptSubmit':12,'Stop':8,'PostModelRequest':6,'PreCompact':6,'PreToolUse':4}
SKILL=CODEX/'skills/context-handoff'
HOOKS=CODEX/'hooks.json'
def install(remove=False):
    programs={ROOT/'bin'/p.name:p for p in (BASE/'scripts').glob('*.py')}
    programs.update({SKILL/p:BASE/p for p in ('SKILL.md','agents/openai.yaml')})
    exe=Path(sys.executable).resolve()
    entry=ROOT/'bin/handoff.py'
    args=[str(exe),'-I','-B','-X','utf8',str(entry)]
    cmd=subprocess.list2cmdline([*args,'hook'])
    if os.name!='nt':
        import shlex
        cmd=shlex.join([*args,'hook'])
    with locked():
        prev=read(ROOT/'runtime.json',{})
        hooks=read(HOOKS,{})
        if not isinstance(hooks,dict) or not isinstance(hooks.get('hooks',{}),dict):raise ValueError('hooks.json 格式不兼容')
        groups=hooks.setdefault('hooks',{})
        for event,timeout in EVENTS.items():
            kept=[]
            for group in groups.get(event,[]):
                if (prev.get('command') and group.get('hooks')==[{'type':'command','command':prev['command'],
                        'timeout':timeout,'statusMessage':'Context Handoff · '+event,**({'async':True} if event=='PostModelRequest' else {})}]):
                    continue
                kept.append(group)
            if not remove:
                h=dict(type='command',command=cmd,timeout=timeout,statusMessage='Context Handoff · '+event)
                if event=='PostModelRequest':h['async']=True
                kept.append(dict(hooks=[h]))
            if kept:groups[event]=kept
            else:groups.pop(event,None)
        if remove:
            if not prev:raise ValueError('本机没有此安装记录')
            if HOOKS.exists():
                if hooks=={'hooks':{}} and not prev.get('hadHooks'):HOOKS.unlink()
                else:write(HOOKS,hooks)
            for path in [*programs,ROOT/'handoff.cmd']:
                if path.exists() and digest(path.read_bytes())==prev.get('installed',{}).get(str(path)):
                    path.unlink()
            (ROOT/'runtime.json').unlink(missing_ok=True)
            print('已移除本插件注册。简报、原文和配置仍保存在本机。')
            return
        config()
        for path in [*programs,ROOT/'handoff.cmd']:
            if path.exists() and digest(path.read_bytes())!=prev.get('installed',{}).get(str(path)):
                raise FileExistsError('已有用户文件，未覆盖 '+str(path))
        for p,src in programs.items():write(p,src.read_bytes())
        write(ROOT/'handoff.cmd','@echo off\r\n'+subprocess.list2cmdline(args)+' %*\r\n')
        for file,initial in [('config.json',DEFAULTS),('chains.json',{'chains':{},'sessions':{}}),('latest-by-workspace.json',{}),
                             ('heartbeat.json',{'event':'installed','observed':False})]:
            if not (ROOT/file).exists():write(ROOT/file,initial)
        for name in ('handoffs','carryover','jobs','links','monitor','ledger','standby','sources','objects'):(ROOT/name).mkdir(exist_ok=True)
        state=dict(hadHooks=prev.get('hadHooks',HOOKS.exists()),cli=os.getenv('CODEX_APP_RUNTIME_CLI_PATH') or shutil.which('codex'),
                   command=cmd,installed={str(p):digest(p.read_bytes()) for p in [*programs,ROOT/'handoff.cmd']})
        write(ROOT/'runtime.json',state)
        if read(HOOKS)!=hooks:write(HOOKS,hooks)
        print('安装完成。请在设置的 Hooks 中审核 Context Handoff 定义。')
        print(ROOT/'handoff.cmd')
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--uninstall',action='store_true')
    install(ap.parse_args().uninstall)

