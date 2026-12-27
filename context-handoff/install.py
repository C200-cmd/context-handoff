"""Install/remove only this package's registered entries; never grant trust."""
import argparse,json,os,shutil,subprocess,sys
from pathlib import Path
BASE=Path(__file__).resolve().parent
sys.path.insert(0,str(BASE/'scripts'))
from common import CODEX,ROOT,DEFAULTS,locked,read,write,config,digest

EVENTS={'UserPromptSubmit':12,'Stop':8,'PostModelRequest':6,'PreCompact':6,'PreToolUse':4}
SKILL=CODEX/'skills/context-handoff'
HOOKS=CODEX/'hooks.json'
MODULES=('bridge','briefing','common','handoff','hooks','jobs','journal','sources')

def install(remove=False):
    programs={ROOT/'bin'/(m+'.py'):BASE/'scripts'/(m+'.py') for m in MODULES}
    programs.update({SKILL/p:BASE/p for p in ('SKILL.md','agents/openai.yaml')})
    if not remove:
        missing=[str(p.relative_to(BASE)) for p in programs.values() if not p.is_file()]
        if missing:raise ValueError('安装包不完整，请重新解压。缺少 '+', '.join(missing))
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
                if not path.exists():continue
                if digest(path.read_bytes())==prev.get('installed',{}).get(str(path)):
                    path.unlink()
                else:
                    print('已保留手动修改过的文件：',path)
            (ROOT/'runtime.json').unlink(missing_ok=True)
            print('已移除本插件注册。简报、原文和配置仍保存在本机。')
            return
        config()
        for path in [*programs,ROOT/'handoff.cmd']:
            if path.exists() and digest(path.read_bytes())!=prev.get('installed',{}).get(str(path)):
                raise FileExistsError('已有用户文件，未覆盖 '+str(path))
        for p,src in programs.items():write(p,src.read_bytes())
        launcher=subprocess.list2cmdline(args)
        if os.name=='nt' and exe==ROOT/'python-private/python.exe':
            # Keep this batch file ASCII even for non-ASCII Windows profiles.
            launcher=r'"%~dp0python-private\python.exe" -I -B -X utf8 "%~dp0bin\handoff.py"'
        write(ROOT/'handoff.cmd','@echo off\r\n'+launcher+' %*\r\n')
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
def desktop_cli():
    """Explorer usually lacks the CLI path inherited by commands inside Codex."""
    candidates=[os.getenv('CODEX_APP_RUNTIME_CLI_PATH'),shutil.which('codex.exe'),
                read(ROOT/'runtime.json',{}).get('cli')]
    for candidate in candidates:
        if candidate and Path(candidate).is_absolute() and Path(candidate).is_file():
            return candidate
    ps=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    command=("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);"
             "Get-AppxPackage -Name OpenAI.Codex | Select-Object -ExpandProperty InstallLocation")
    try:
        result=subprocess.run([str(ps),'-NoProfile','-NonInteractive','-Command',command],
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=12,check=True)
        for folder in result.stdout.decode('utf8','replace').splitlines():
            candidate=Path(folder)/'app/resources/codex.exe'
            if candidate.is_absolute() and candidate.is_file():return str(candidate)
    except (OSError,subprocess.SubprocessError):
        pass
    return None

def desktop(action):
    print('Python',sys.version.split()[0],sys.executable,flush=True)
    runtime=ROOT/'runtime.json'
    if action=='uninstall':
        if not runtime.is_file():
            print('当前用户没有安装记录，无需卸载。已有资料保持不变。')
            return 0
        install(True)
        print('[完成] 卸载完成。请重新打开 Codex 会话。')
        return 0
    if action=='check' and not runtime.is_file():
        raise ValueError('未检测到安装记录，请先双击“一键安装.cmd”。')
    print('正在查找 Codex CLI ...',flush=True)
    cli=desktop_cli()
    if not cli:
        raise ValueError('未找到 codex.exe。请安装或更新 Codex 桌面端，打开并登录后重试。')
    os.environ['CODEX_APP_RUNTIME_CLI_PATH']=cli
    print('Codex CLI',cli,flush=True)
    if action=='install':
        install()
        print('[完成] 安装文件已就位。请在 Codex 的“设置 → Hooks”中审核 5 个 Context Handoff Hook。')
        print('打开新会话后，双击“检查安装.cmd”确认状态。无需输入命令。')
        return 0
    state=read(runtime)
    files=[ROOT/'bin'/(m+'.py') for m in MODULES]+[SKILL/'SKILL.md',SKILL/'agents/openai.yaml',ROOT/'handoff.cmd']
    for f in files:
        if not f.is_file() or digest(f.read_bytes())!=state.get('installed',{}).get(str(f)):
            raise ValueError('安装文件缺失或被修改，请核对文件后重新安装。文件 '+str(f))
    args=[sys.executable,'-I','-B','-X','utf8',str(ROOT/'bin/handoff.py'),'doctor']
    result=subprocess.run(args,capture_output=True,timeout=60)
    if result.returncode:raise ValueError('诊断失败。请检查 Codex 是否已登录并支持 Hooks 和 App Server。')
    info=json.loads(result.stdout)
    print('技能：','已启用' if info['skillEnabled'] else '未启用，请在 Codex 中启用 context-handoff。')
    for event in EVENTS:
        hook=info['hooks'].get(event[0].lower()+event[1:])
        status=('未注册' if not hook else '未启用' if not hook['enabled'] else
                '已信任' if hook['trust'] in ('trusted','managed') else '待审核')
        print('  '+event+'  '+status)
    if info['ready']:
        print('[就绪] 可以在 Codex 新会话中发送“$context-handoff 手动接力”。')
        return 0
    print('[待处理] 请检查设置中的技能与 5 个 Hook，审核后重新打开会话，再双击检查安装。')
    return 3

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    group=ap.add_mutually_exclusive_group()
    group.add_argument('--uninstall',action='store_true')
    group.add_argument('--desktop',choices=['install','uninstall','check'])
    args=ap.parse_args()
    if args.desktop:
        try:sys.exit(desktop(args.desktop))
        except Exception as exc:
            print('[错误]',str(exc) or type(exc).__name__)
            print('请检查解压目录、文件权限及 Codex 环境。请勿删除个人断点或其他 Hook。')
            sys.exit(1)
    install(args.uninstall)
