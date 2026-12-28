"""Install/remove only this package's registered entries; never grant trust."""
import argparse,json,os,shutil,subprocess,sys
from pathlib import Path
BASE=Path(__file__).resolve().parent
sys.path.insert(0,str(BASE/'scripts'))
sys.path.insert(1,str(BASE))
from common import CODEX,ROOT,DEFAULTS,locked,read,config,digest
import integrations

EVENTS={'UserPromptSubmit':12,'Stop':8,'PostModelRequest':6,'PreCompact':6,'PreToolUse':4}
SKILL=CODEX/'skills/context-handoff'
HOOKS=CODEX/'hooks.json'
MODULES=('bridge','briefing','common','handoff','hooks','jobs','journal','sources',
         'portable','agent_hooks','mcp_server')

def codex_hooks(previous, command, remove):
    before = HOOKS.read_bytes() if HOOKS.exists() else None
    doc = json.loads(before.decode('utf-8-sig')) if before is not None else {}
    if not isinstance(doc, dict) or not isinstance(doc.get('hooks', {}), dict):
        raise ValueError('hooks.json 格式不兼容')
    groups = doc.setdefault('hooks', {})
    for event, timeout in EVENTS.items():
        def group(cmd):
            item = dict(type='command', command=cmd, timeout=timeout, statusMessage='Context Handoff · '+event)
            if event == 'PostModelRequest':
                item['async'] = True
            return dict(hooks=[item])
        kept = list(groups.get(event, []))
        prior = group(previous.get('command'))
        if previous.get('command') and prior in kept:
            kept.remove(prior)
        if not remove:
            kept.append(group(command))
        if kept:
            groups[event] = kept
        else:
            groups.pop(event, None)
    if remove and doc == {'hooks': {}} and not previous.get('hadHooks'):
        return before, None
    if before is not None and json.loads(before.decode('utf-8-sig')) == doc:
        return before, before
    return before, integrations.encode(doc)


def install(remove=False, agents=None):
    runtime = ROOT / 'runtime.json'
    exe = Path(sys.executable).resolve()
    args = [str(exe), '-I', '-B', '-X', 'utf8', str(ROOT / 'bin/handoff.py')]
    cmd = subprocess.list2cmdline([*args, 'hook'])
    if os.name != 'nt':
        import shlex
        cmd = shlex.join([*args, 'hook'])
    with locked(timeout=8):
        prior_bytes = runtime.read_bytes() if runtime.exists() else None
        prev = json.loads(prior_bytes) if prior_bytes else {}
        if remove and not prev:
            raise ValueError('本机没有此安装记录')
        enabled = sorted(set(prev.get('agents', [])) | set(agents or []))
        codex = prev.get('codex', bool(prev)) or (agents is None and not remove)
        changes, managed = integrations.plan(prev.get('managed', {}), enabled, args, remove)
        if codex:
            changes[HOOKS] = codex_hooks(prev, cmd, remove)
        files = {ROOT/'bin'/(m+'.py'): BASE/'scripts'/(m+'.py') for m in MODULES}
        if codex:
            files.update({SKILL/p: BASE/p for p in ('SKILL.md', 'agents/openai.yaml')})
        if not remove:
            missing = [str(p.relative_to(BASE)) for p in files.values() if not p.is_file()]
            if missing:
                raise ValueError('安装包不完整，请重新解压。缺少 '+', '.join(missing))
            config()
        programs = {p: None if remove else source.read_bytes() for p, source in files.items()}
        programs.update(integrations.programs(enabled, args, BASE))
        launcher = subprocess.list2cmdline(args)
        if os.name == 'nt' and exe == ROOT/'python-private/python.exe':
            launcher = r'"%~dp0python-private\python.exe" -I -B -X utf8 "%~dp0bin\handoff.py"'
        programs[ROOT/'handoff.cmd'] = ('@echo off\r\n'+launcher+' %*\r\n').encode()
        owned = {}
        for path, data in programs.items():
            if path.resolve() != path:
                raise ValueError('安装路径指向其他位置 '+str(path))
            before = path.read_bytes() if path.exists() else None
            if before is not None and digest(before) != prev.get('installed', {}).get(str(path)):
                if remove:
                    print('已保留手动修改过的文件：', path)
                    continue
                raise FileExistsError('已有用户文件，未覆盖 '+str(path))
            owned[path] = (before, None if remove else data)
        if remove:
            integrations.apply({**changes, **owned, runtime: (prior_bytes, None)})
            print('已移除本插件注册。简报、原文和配置仍保存在本机。')
            return
        for file, initial in [('config.json', DEFAULTS), ('chains.json', {'chains':{},'sessions':{}}),
                              ('latest-by-workspace.json', {}), ('heartbeat.json', {'event':'installed','observed':False})]:
            if not (ROOT/file).exists():
                owned[ROOT/file] = (None, integrations.encode(initial))
        for name in ('handoffs','carryover','jobs','links','monitor','ledger','standby','sources','objects'):
            (ROOT/name).mkdir(exist_ok=True)
        state = dict(codex=codex, agents=enabled, managed=managed,
                     hadHooks=prev.get('hadHooks', HOOKS.exists()) if prev.get('codex', True) else HOOKS.exists(),
                     cli=os.getenv('CODEX_APP_RUNTIME_CLI_PATH') or prev.get('cli') or shutil.which('codex'),
                     command=cmd if codex else None,
                     installed={str(p):digest(data) for p,data in programs.items()})
        integrations.apply({**owned, **changes, runtime: (prior_bytes, integrations.encode(state))})
        if agents is None:
            print('安装完成。请在设置的 Hooks 中审核 Context Handoff 定义。')
        if enabled:
            print('已接入', ', '.join(integrations.CLIENTS[a] for a in enabled))
            print('重启对应客户端并按提示审核 Hook 或 MCP。通用配置示例位于', ROOT/'clients')
        print(ROOT/'handoff.cmd')


def check_agents(state):
    for path, expected in state['installed'].items():
        if not Path(path).is_file() or digest(Path(path).read_bytes()) != expected:
            raise ValueError('安装文件缺失或被修改 '+path)
    for file, record in state['managed'].items():
        doc = read(Path.home()/file, {})
        for section, items in record['entries'].items():
            for key, expected in items.items():
                actual = doc.get(section, {}).get(key)
                if (expected not in (actual or []) if section == 'hooks' else actual != expected):
                    raise ValueError('客户端配置缺失或已修改 '+file+' '+key)
    print('[就绪] 已核对本机注册和程序文件', ', '.join(state['agents']))
    print('请在目标客户端确认授权，并在同一工作区试用“保存交接断点”和“继续上次的上下文”。')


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
        print('[完成] 卸载完成。请重新打开相关客户端。')
        return 0
    if action=='agents':
        install(agents=integrations.choose())
        return 0
    if action=='check' and not runtime.is_file():
        raise ValueError('未检测到安装记录，请先双击“一键安装.cmd”。')
    if action=='check' and read(runtime).get('agents'):
        state=read(runtime)
        check_agents(state)
        if not state.get('codex'):return 0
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
    group.add_argument('--desktop',choices=['install','uninstall','check','agents'])
    group.add_argument('--agents',nargs='+',choices=integrations.CLIENTS)
    args=ap.parse_args()
    if args.desktop:
        try:sys.exit(desktop(args.desktop))
        except Exception as exc:
            print('[错误]',str(exc) or type(exc).__name__)
            print('请检查解压目录、文件权限及 Codex 环境。请勿删除个人断点或其他 Hook。')
            sys.exit(1)
    install(args.uninstall,agents=args.agents)
