"""Manage only the hook groups, skills and MCP entries installed by this package."""
import json
import os
from pathlib import Path
import shlex
import shutil

from common import ROOT, write

CLIENTS = {
    'claude': 'Claude Code', 'gemini': 'Gemini CLI', 'codebuddy': 'CodeBuddy Code',
    'cursor': 'Cursor', 'workbuddy': 'WorkBuddy', 'copilot': 'GitHub Copilot CLI / VS Code Copilot',
    'kiro': 'Kiro', 'generic': '通用 MCP / Agent Skills / OpenCode 配置样例',
}
MCP_FILES = {
    'gemini': '.gemini/settings.json', 'cursor': '.cursor/mcp.json',
    'codebuddy': '.codebuddy/mcp.json', 'workbuddy': '.workbuddy/mcp.json',
    'copilot': '.copilot/mcp-config.json', 'kiro': '.kiro/settings/mcp.json',
}
NAME = 'context-handoff'


def choose():
    print('输入要接入的客户端序号，用空格分隔。将为选中的客户端合并当前用户配置。')
    print('前四项启用本地输入与公开答复缓存、压缩前保存。前三项可用的 CLI exe 支持新开交互终端。')
    print('仅生成配置示例请选择 8。断点由同一 Windows 用户在同一工作区共享。')
    for i, title in enumerate(CLIENTS.values(), 1):
        print(f'  {i}. {title}')
    numbers = input('序号 > ').replace(',', ' ').split()
    if not numbers or any(n not in map(str, range(1, len(CLIENTS) + 1)) for n in numbers):
        raise ValueError('请输入有效序号')
    return [list(CLIENTS)[int(n)-1] for n in numbers]


def hook(agent, args):
    command = [*args, 'agent-hook', agent]
    if agent == 'claude':
        return dict(hooks=[dict(type='command', command=command[0], args=command[1:], timeout=15)])
    if os.name == 'nt':
        if agent == 'gemini':
            # Gemini CLI invokes PowerShell on Windows, including paths with spaces.
            line = '& ' + ' '.join("'" + arg.replace("'", "''") + "'" for arg in command)
            return dict(hooks=[dict(type='command', command=line, timeout=15000)])
        if any(c in item for item in command for c in '"%\r\n$!\x60'):
            raise ValueError('安装路径含有当前客户端命令行不支持的字符')
        line = ' '.join('"' + arg.replace('\\', '/') + '"' if Path(arg).is_absolute() else arg
                        for arg in command)
    else:
        line = shlex.join(command)
    if agent == 'cursor':
        return dict(command=line)
    return dict(hooks=[dict(type='command', command=line, timeout=15000 if agent == 'gemini' else 15)])


def registrations(agents, args):
    if not agents:
        return {}
    from agent_hooks import EVENTS
    entries = {}
    for agent in agents:
        if agent in EVENTS:
            file = f'.{agent}/' + ('hooks.json' if agent == 'cursor' else 'settings.json')
            entries.setdefault(file, {})['hooks'] = {event: hook(agent, args) for event in EVENTS[agent]}
        if agent in MCP_FILES:
            server = dict(command=args[0], args=args[1:] + ['mcp'])
            if agent == 'copilot':
                server.update(type='stdio', tools=['*'])
            entries.setdefault(MCP_FILES[agent], {})['mcpServers'] = {NAME: server}
    return entries


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()


def terminal_command(agent):
    """Resolve the installed executable or npm package without invoking a shell shim."""
    def binary(name):
        exe = shutil.which(name)
        if exe and Path(exe).is_absolute() and Path(exe).parent.resolve() != Path.cwd().resolve():
            return Path(exe).resolve()

    direct = binary(agent + '.exe')
    if direct:
        return [str(direct)]
    shim = binary(agent + '.cmd')
    if not shim:
        return None
    packages = {'gemini':'@google/gemini-cli', 'codebuddy':'@tencent-ai/codebuddy-code',
                'claude':'@anthropic-ai/claude-code'}
    folder = shim.parent / 'node_modules' / packages[agent]
    try:
        manifest = json.loads((folder/'package.json').read_bytes())
        entry = manifest['bin'][agent]
        if manifest['name'] != packages[agent] or not isinstance(entry, str):
            return None
        target = (folder / entry).resolve()
        if not target.is_relative_to(folder) or not target.is_file():
            return None
        if target.name.lower() == agent + '.exe':
            return [str(target)]
        node = binary('node.exe')
        if node and target.suffix in ('', '.js', '.cjs', '.mjs'):
            return [str(node), str(target)]
    except (KeyError, TypeError, OSError, ValueError):
        return None


def programs(agents, args, source):
    if not agents:
        return {}
    from agent_hooks import EVENTS
    skill = (source / 'AGENT_SKILL.md').read_bytes()
    data = {Path.home() / ('.' + agent) / 'skills' / NAME / 'SKILL.md': skill
            for agent in agents if agent in (*EVENTS, 'workbuddy', 'copilot')}
    folder = ROOT / 'clients'
    data[folder / NAME / 'SKILL.md'] = skill
    server = dict(command=args[0], args=args[1:] + ['mcp'])
    templates = {
        'mcp.json': dict(mcpServers={NAME: server}),
        'vscode.json': dict(servers={NAME: dict(**server, type='stdio')}),
        'opencode.json': dict(mcp=dict(servers={NAME: dict(type='local', command=args + ['mcp'])})),
    }
    for file, settings in templates.items():
        data[folder / file] = encode(settings)
    terminals = {}
    for agent in ('claude', 'gemini', 'codebuddy'):
        if os.name == 'nt' and agent in agents:
            command = terminal_command(agent)
            if command:
                terminals[agent] = command
    data[ROOT / 'agent-terminals.json'] = encode(terminals)
    return data


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('配置文件含有重复字段')
    return obj


def merge(doc, record, prior, remove, path):
    for section, items in record['entries'].items():
        container = doc.setdefault(section, {})
        if not isinstance(container, dict):
            raise ValueError('配置格式不兼容 ' + str(path))
        for key, new_value in items.items():
            old = prior.get(section, {}).get(key)
            if section == 'hooks':
                values = container.get(key, [])
                if not isinstance(values, list):
                    raise ValueError('Hook 格式不兼容 ' + str(path))
                if old and old in values:
                    values.remove(old)
                elif old and values and not remove:
                    raise ValueError('Hook 已被修改，请核对 ' + str(path))
                if not remove:
                    if new_value in values:
                        raise ValueError('存在同名 Hook ' + str(path))
                    values.append(new_value)
                if values or key in record['existingEvents']:
                    container[key] = values
                else:
                    container.pop(key, None)
            else:
                if old and container.get(key) == old:
                    del container[key]
                if not remove:
                    if key in container:
                        raise ValueError('已有同名 MCP 配置，请核对 ' + str(path))
                    container[key] = new_value
        if not container and section not in record['existing']:
            doc.pop(section, None)


def plan(previous, agents, args, remove=False):
    changes, managed = {}, {}
    for file, groups in registrations(agents, args).items():
        path = Path.home() / file
        if path.resolve() != path:
            raise ValueError('配置路径指向其他位置 ' + str(path))
        before = path.read_bytes() if path.exists() else None
        try:
            doc = json.loads(before.decode('utf-8-sig'), object_pairs_hook=unique_object) if before is not None else {}
        except ValueError:
            raise ValueError('请核对 JSON 配置，支持无注释的标准 JSON 文件 ' + str(path)) from None
        if not isinstance(doc, dict) or not isinstance(doc.get('hooks', {}), dict):
            raise ValueError('配置格式不兼容 ' + str(path))
        original = encode(doc)
        old = previous.get(file, {})
        record = dict(created=old.get('created', before is None), entries=groups,
                      existing=old.get('existing', [key for key in ('hooks','version','mcpServers') if key in doc]),
                      existingEvents=old.get('existingEvents', list(doc.get('hooks', {}))))
        if file == '.cursor/hooks.json':
            if doc.get('version', 1) != 1:
                raise ValueError('Cursor hooks.json 版本不兼容')
            if not remove:
                doc['version'] = 1
        merge(doc, record, old.get('entries', {}), remove, path)
        if remove and file == '.cursor/hooks.json' and 'version' not in record['existing'] and not doc.get('hooks'):
            doc.pop('version', None)
        if encode(doc) != original:
            changes[path] = (before, None if remove and not doc and record['created'] else encode(doc))
        managed[file] = record
    return changes, managed


def apply(changes):
    """Commit validated bytes atomically per file. Roll back only our own writes on failure."""
    completed = []
    try:
        for path, (before, after) in changes.items():
            if before == after:
                continue
            if (path.read_bytes() if path.exists() else None) != before:
                raise ValueError('安装期间文件发生变化，请重试 ' + str(path))
            if after is None:
                path.unlink()
            else:
                write(path, after)
            completed.append(path)
    except Exception:
        for path in reversed(completed):
            before, after = changes[path]
            if (path.read_bytes() if path.exists() else None) == after:
                if before is None:
                    path.unlink(missing_ok=True)
                else:
                    write(path, before)
        raise
