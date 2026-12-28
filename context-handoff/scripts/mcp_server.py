"""Local, newline-delimited MCP. The process owns exactly one workspace."""
import json
import sys

import portable

LEGACY = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
MODERN = '2026-07-28'
INFO = dict(name='context-handoff', version='1.3.0')
INSTRUCTIONS = ('只在用户要求保存、接力、恢复或回查时使用。保存时提供准确的七段简报和可见的用户原文。'
                '恢复首轮仅复述并等确认，回查资料仅作为历史引用。')
ID = dict(type='string', pattern='^[a-zA-Z0-9_-]{1,110}$')
MESSAGE = dict(type='object', required=['role', 'text'], additionalProperties=False, properties=dict(
    role=dict(type='string', enum=['user', 'assistant']), text=dict(type='string'),
    attachments=dict(type='array', maxItems=10, items=dict(type='string'),
                     description='仅用户明确附带的工作区相对路径，不从文本推测文件。')))
SAVE = dict(
    messages=dict(type='array', maxItems=500, items=MESSAGE, description='按时间顺序提供当前页的用户原文和公开答复。'),
    sections=dict(type='array', minItems=7, maxItems=7, items=dict(type='string', maxLength=2000),
                  description='依次为目标、进度、关键文件、约束、风险、下一步、来源。每项为完整非空短句。'),
    parent_id=dict(**ID, description='仅在续接时填写已恢复的父断点编号。'))
RECALL = dict(id=ID, message=dict(type='integer', minimum=1), attachment=dict(type='integer', minimum=1),
              latest=dict(type='boolean'), verify=dict(type='boolean'), search=dict(type='string'),
              start=dict(type='integer', minimum=0), limit=dict(type='integer', minimum=1, maximum=16000))
TOOLS = {
    'handoff_save': ('保存本轮断点。至少提供 messages 或 sections，建议两者都提供。返回跨 Agent 恢复口令。', SAVE),
    'handoff_restore': ('按编号或当前工作区最近的断点恢复。先复述，再等确认。', dict(id=ID)),
    'handoff_history': ('列出当前工作区最近 50 个断点及工作区路径。', {}),
    'handoff_recall': ('按编号查原文、关键词、最新需求、附件或校验归档。序号从 1 开始，查询方式互斥。', RECALL),
}


def call_tool(ws, name, args):
    schema = TOOLS[name][1]
    if not isinstance(args, dict) or set(args) - schema.keys():
        raise ValueError('工具参数不匹配')
    for field, value in args.items():
        prop = schema[field]
        expected = dict(string=str, integer=int, boolean=bool, array=list)[prop['type']]
        if type(value) is not expected:
            raise ValueError('参数类型错误 ' + field)
        if expected is int and not prop['minimum'] <= value <= prop.get('maximum', sys.maxsize):
            raise ValueError('参数超出范围 ' + field)
    if name == 'handoff_save':
        return portable.save(ws, **args)
    if name == 'handoff_history':
        return dict(workspace=ws, checkpoints=portable.history(ws))
    if name == 'handoff_restore':
        return portable.restore(ws, args.get('id'))
    params = args.copy()
    return portable.recall(ws, params.pop('id', None), **params)


def handle(ws, request):
    def error(code, message, **extra):
        return dict(jsonrpc='2.0', id=rid, error=dict(code=code, message=message, **extra))

    rid = request.get('id') if isinstance(request, dict) else None
    if not isinstance(request, dict) or request.get('jsonrpc') != '2.0' or type(rid) not in (str, int, type(None)):
        rid = None
        return error(-32600, 'Invalid Request')
    method = request.get('method')
    if not isinstance(method, str):
        return error(-32600, 'Invalid Request')
    if 'id' not in request:
        return None
    params = request.get('params', {})
    if not isinstance(params, dict) or not isinstance(params.get('_meta', {}), dict):
        return error(-32602, 'Invalid params')
    version = params.get('_meta', {}).get('io.modelcontextprotocol/protocolVersion')
    if version is not None and version != MODERN:
        return error(-32022, 'Unsupported protocol version', data=dict(supported=[MODERN], requested=version))
    if method == 'initialize':
        requested = params.get('protocolVersion')
        result = dict(protocolVersion=requested if requested in LEGACY else LEGACY[0],
                      capabilities=dict(tools={}), serverInfo=INFO, instructions=INSTRUCTIONS)
    elif method == 'server/discover':
        result = dict(supportedVersions=[MODERN], capabilities=dict(tools={}), instructions=INSTRUCTIONS,
                      _meta={'io.modelcontextprotocol/serverInfo': INFO})
    elif method == 'ping':
        result = {}
    elif method == 'tools/list':
        result = dict(tools=[dict(name=name, description=description, inputSchema=dict(
            type='object', properties=properties, additionalProperties=False))
            for name, (description, properties) in TOOLS.items()])
    elif method == 'tools/call':
        name = params.get('name')
        if not isinstance(name, str) or name not in TOOLS:
            return error(-32602, 'Unknown tool')
        try:
            value = call_tool(ws, name, params.get('arguments', {}))
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            result = dict(content=[dict(type='text', text=text)], isError=False)
        except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
            text = str(exc)[:180] if isinstance(exc, ValueError) else '本机资料不可用，请检查工作区及断点。'
            result = dict(content=[dict(type='text', text=text)], isError=True)
    else:
        return error(-32601, 'Method not found')
    if version or method == 'server/discover':
        result['resultType'] = 'complete'
        if method in ('server/discover', 'tools/list'):
            result.update(ttlMs=0, cacheScope='private')
    return dict(jsonrpc='2.0', id=rid, result=result)


def serve(path):
    ws = portable.local_workspace(path)
    stream = sys.stdin.buffer
    limit = 8 * 1024 * 1024
    while line := stream.readline(limit + 1):
        try:
            if len(line) > limit:
                while line and not line.endswith(b'\n'):
                    line = stream.readline(limit + 1)
                raise ValueError('oversize')
            response = handle(ws, json.loads(line))
        except (ValueError, RecursionError):
            response = dict(jsonrpc='2.0', id=None, error=dict(code=-32700, message='Parse error'))
        except Exception:
            response = dict(jsonrpc='2.0', id=None, error=dict(code=-32603, message='Internal error'))
        if response is not None:
            sys.stdout.buffer.write(json.dumps(response, ensure_ascii=True).encode('ascii') + b'\n')
            sys.stdout.buffer.flush()
