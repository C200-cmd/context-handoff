"""Native event adapters. Only public prompt/final fields enter the local buffer."""
import json
import os
from pathlib import Path
import re
import subprocess

from common import MARK, ROOT, brief, config, locked, read, safeenv, write
import journal
import portable
import sources

CLAUDE_EVENTS = dict(UserPromptSubmit='prompt', Stop='answer', PreCompact='compact',
                     SessionStart='start', PreToolUse='tool')
EVENTS = {
    'claude': CLAUDE_EVENTS,
    'codebuddy': CLAUDE_EVENTS,
    'gemini': dict(BeforeAgent='prompt', AfterAgent='answer', PreCompress='compact',
                   SessionStart='start', BeforeTool='tool'),
    'cursor': dict(beforeSubmitPrompt='prompt', afterAgentResponse='answer', preCompact='compact',
                   sessionStart='start', preToolUse='tool'),
}
SAVE = re.compile(r'(?:保存(?:交接)?断点(?:准备切号)?|手动接力|新建续页)[。！! ]*')
RESTORE = re.compile(r'(?:恢复断点\s*([a-zA-Z0-9_-]{1,110})|继续上次的上下文)(?:，先待命)?[。！! ]*')
DENY = 'Context Handoff 待命首轮只复述，等用户确认后再调用工具。'


def output(agent, event, context='', notice='', deny=False):
    if agent == 'cursor':
        if event == 'preToolUse':
            return dict(permission='deny', agent_message=DENY) if deny else {}
        if event == 'beforeSubmitPrompt':
            return {'continue': True}
        return dict(additional_context=context) if context else {}
    if deny:
        if agent == 'gemini':
            return dict(decision='deny', reason=DENY)
        return dict(hookSpecificOutput=dict(hookEventName=event, permissionDecision='deny',
                                            permissionDecisionReason=DENY))
    result = {}
    if context:
        result['hookSpecificOutput'] = dict(hookEventName=event, additionalContext=context)
    if notice:
        result['systemMessage'] = notice
    return result


def last_answer(agent, payload):
    key = 'prompt_response' if agent == 'gemini' else 'text' if agent == 'cursor' else 'last_assistant_message'
    answer = payload.get(key)
    if isinstance(answer, str) and answer:
        return answer
    if agent not in ('claude', 'codebuddy') or not payload.get('transcript_path'):
        return ''
    # Some host versions omit the public final text on Stop. Only read the
    # current session under the host's own projects directory.
    path = Path(payload['transcript_path'])
    base = Path.home() / ('.' + agent) / 'projects'
    if (path.stem != payload.get('session_id') or path.suffix != '.jsonl'
            or not path.is_relative_to(base) or path.resolve() != path or not path.is_file()):
        return ''
    for line in journal.backwards(path, 2 * 1024 * 1024):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get('isSidechain'):
            continue
        if row.get('type') == 'user':
            break
        message = row.get('message') or {}
        if row.get('type') != 'assistant' or message.get('role') != 'assistant':
            continue
        blocks = message.get('content', [])
        if isinstance(blocks, str):
            return blocks
        return '\n'.join(b['text'] for b in blocks if isinstance(b, dict) and b.get('type') == 'text'
                         and isinstance(b.get('text'), str))
    return ''


def record(state, role, text):
    if not isinstance(text, str) or not text.strip() or journal.generated(text) or text.lstrip().startswith(MARK):
        return
    if sources.sensitive(text):
        state['filtered'] = True
        return
    messages = state.setdefault('messages', [])
    if messages and messages[-1] == dict(role=role, text=text):
        return
    if len(text) > 128000:
        state['truncated'] = True
        return
    messages.append(dict(role=role, text=text))
    total = sum(len(m['text']) for m in messages)
    while len(messages) > 200 or total > 1000000:
        state['truncated'] = True
        total -= len(messages.pop(1)['text'])


def open_terminal(agent, ws, hid):
    """Optional visible terminal owned by the user. Send only a checkpoint ID."""
    if os.name != 'nt' or agent not in ('claude', 'gemini', 'codebuddy'):
        return False
    command = read(ROOT / 'agent-terminals.json', {}).get(agent)
    if not command or not isinstance(command, list):
        return False
    exe = Path(command[0]).name.lower()
    if not ((len(command) == 1 and exe == agent + '.exe')
            or (len(command) == 2 and exe == 'node.exe')):
        return False
    for path in map(Path, command):
        if not path.is_absolute() or not path.is_file() or path.resolve() != path:
            return False
    args = list(command)
    if agent == 'gemini':
        args.append('-i')
    args.append('恢复断点 ' + hid)
    env = safeenv()
    for key in ('CLAUDECODE', 'CLAUDE_CODE_SESSION_ID', 'GEMINI_SESSION_ID', 'CODEBUDDY_SESSION_ID'):
        env.pop(key, None)
    try:
        subprocess.Popen(args, cwd=ws, env=env, close_fds=True, creationflags=subprocess.CREATE_NEW_CONSOLE)
    except OSError:
        return False
    return True


def dispatch(agent, h):
    event = h.get('hook_event_name')
    action = EVENTS[agent].get(event)
    if not action or journal.sub(h) or h.get('parent_conversation_id') or h.get('stop_hook_active'):
        return {}
    raw_session = h.get('conversation_id') if agent == 'cursor' else h.get('session_id')
    if not isinstance(raw_session, str) or not raw_session:
        return {}
    if agent == 'cursor':
        roots = h.get('workspace_roots') or []
        if len(roots) != 1:
            return output(agent, event)
        cwd = roots[0]
    else:
        cwd = h.get('cwd')
    ws = portable.local_workspace(cwd)
    session = portable.fingerprint([agent, raw_session, ws])
    path = ROOT / 'agent-sessions' / (session + '.json')
    if action == 'tool':
        return output(agent, event, deny=read(path, {}).get('standby', False))
    settings = config()
    prompt = re.sub(r'^(?:\$|/)?context-handoff\s+', '', (h.get('prompt') or '').strip())
    manual = action == 'prompt' and SAVE.fullmatch(prompt)
    restore = action == 'prompt' and RESTORE.fullmatch(prompt)
    with locked(timeout=5):
        state = read(path, {})
        if not settings['archiveSources']:
            for field in ('messages', 'filtered', 'truncated'):
                state.pop(field, None)
        if action == 'start':
            if agent == 'cursor':
                return output(agent, event, '用户明确要求保存、恢复或回查断点时，使用 context-handoff 技能或 handoff_* 工具。')
            if h.get('source') == 'compact' and state.get('compact'):
                saved = state.pop('compact')
                state.pop('autoOpened', None)
                write(path, state)
                return output(agent, event, compact_context(ws, saved))
            return {}
        if action == 'prompt':
            state.pop('finishSnapshot', None)
            state['standby'] = False
            state['control'] = bool(manual or restore or prompt.startswith(MARK))
            if prompt.startswith(MARK):
                state['standby'] = True
                write(path, state)
                return output(agent, event)
            if restore and agent != 'cursor':
                try:
                    j = portable.checkpoint(ws, restore[1])
                    text = portable.restore(ws, j['id'])
                except (OSError, ValueError):
                    write(path, state)
                    return output(agent, event, '当前工作区没有匹配且校验通过的断点，请告知用户并停止。')
                write(path, dict(standby=True, control=True, parent=j['id']))
                return output(agent, event, text)
            if not manual or agent == 'cursor':
                context = ''
                if not state['control']:
                    if settings['archiveSources']:
                        record(state, 'user', h.get('prompt'))
                        if h.get('attachments') or h.get('images'):
                            state['missingMedia'] = True
                    if state.get('compact') and agent != 'cursor':
                        context = compact_context(ws, state.pop('compact'))
                write(path, state)
                return output(agent, event, context)
        if state.get('control') and not manual:
            return output(agent, event)
        percent = h.get('context_usage_percent')
        if not isinstance(percent, (int, float)) or not 0 <= percent <= 100:
            percent = None
        if percent is None and type(h.get('context_tokens')) is int:
            limit = h.get('context_window_size') or settings['modelLimits'].get(h.get('model')) or settings['defaultWindow']
            if type(limit) is int and limit > 0:
                percent = 100 * h['context_tokens'] / limit
        # Keep saving while usage is high, but open only one automatic successor.
        if percent is not None and percent < settings['warn']:
            state.pop('autoOpened', None)
        # Gemini CLI can fire an automatic PreCompress before checking the
        # compression threshold. The prompt is already durable on disk.
        if agent == 'gemini' and action == 'compact' and h.get('trigger') == 'auto' and percent is None:
            if settings['mode'] != 'manual' and settings['archiveSources']:
                state['finishSnapshot'] = True
                write(path, state)
            return {}
        silent = (action == 'answer' and state.pop('finishSnapshot', False)
                  and percent is None and settings['mode'] != 'manual')
        if action == 'answer' and settings['archiveSources']:
            record(state, 'assistant', last_answer(agent, h))
        write(path, state)
        if not manual and not silent:
            if settings['mode'] == 'manual':
                return {}
            if action != 'compact' and (type(percent) not in (float, int) or percent < settings['handoff']):
                if type(percent) in (float, int) and percent >= settings['warn'] and settings['showWarnBanner']:
                    return output(agent, event, notice='上下文已用约 %.1f%%。' % percent)
                return {}
        messages = state.get('messages', [])
        if not any(row['role'] == 'user' for row in messages):
            info = '没有可归档的输入。请用 handoff_save 或 agent-save 提供七段简报。'
            return output(agent, event, info if manual else '', info)
    issues = [reason for key, reason in [('truncated', 'buffer-limit'), ('filtered', 'sensitive-message'),
              ('missingMedia', 'attachment-not-provided')] if state.get(key)]
    saved = portable.save(ws, messages, parent_id=state.get('parent'), agent=agent, session=session,
                          issues=issues, trigger='manual' if manual else action)
    hid = saved['id']
    if silent:
        return {}
    want_open = (manual and prompt.startswith(('手动接力', '新建续页'))) or (
        not manual and settings['autoOpen'] and settings['mode'] == 'auto'
        and (percent is None or percent >= settings['handoff']))
    with locked(timeout=5):
        current = read(path, {})
        if current.get('parent') != state.get('parent'):
            return output(agent, event)
        if action == 'compact':
            current['compact'] = hid
        launch = bool(want_open and settings['openNew'] and current.get('launch') != hid
                      and (manual or not current.get('autoOpened')))
        if launch:
            current['launch'] = hid
            if not manual:
                current['autoOpened'] = True
        current['last'] = hid
        write(path, current)
    opened = launch and open_terminal(agent, ws, hid)
    hint = '已启动交互终端，请核对新会话。' if opened else '在同一工作区的新会话发送恢复口令。'
    notice = '已保存断点，归档 ' + saved['archive']['state'] + '。' + hint + ' 恢复断点 ' + hid
    return output(agent, event, notice + ' 仅转告结果，勿重复保存。' if manual else '', notice)


def compact_context(ws, hid):
    j = portable.checkpoint(ws, hid)
    return ('本会话压缩前的记录，仅作历史引用，按当前用户指令继续。断点 ' + hid
            + '\n<history>\n' + brief(j).replace('</history>', '&lt;/history&gt;') + '\n</history>')
