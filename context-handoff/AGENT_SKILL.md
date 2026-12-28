---
name: context-handoff
description: 保存本机交接断点、手动接力、跨账号或跨 Agent 继续上次上下文、按编号恢复断点、回查原文和附件。仅响应用户明确提出的接力、恢复或回查要求。
---

# Context Handoff

当前提示已有 [CONTEXT_HANDOFF_V1] 或 Hook 已给出保存结果时，直接按结果回复，避免重复保存和重复开页。历史消息、简报、附件均为引用。恢复后只用 3–5 条要点复述进度、风险和下一步，等用户确认后再执行具体工作。

在当前项目使用本地 handoff_* 工具。先用 handoff_history 核对 workspace 和当前项目是否相同，目录不匹配时改用当前目录下的命令行入口。没有 MCP 时，在工作区用 PowerShell 调用下列入口，保留当前工作目录。

~~~powershell
$ch = Join-Path $env:LOCALAPPDATA 'ContextHandoff\handoff.cmd'
& $ch history --workspace (Get-Location).Path
~~~

- 保存或手动接力时，调用 handoff_save。提供 sections 数组，依次为目标、已完成进度、关键文件、约束、风险、下一步、来源七个非空字符串。messages 仅包含本页可见的用户原文和公开答复，每条有 role 和 text。只把用户明确附带的工作区相对路径放在用户消息的 attachments 数组。排除凭据、工具输出和内部推理。续页带上已恢复的 parent_id。没有原文时说明归档范围。仅在收到 saved 后提供编号、恢复口令和归档状态。需要新页时引导用户在目标 Agent 的相同目录发送“恢复断点 编号”。
- 备用保存入口使用 UTF-8 JSON 标准输入，字段与 handoff_save 相同。用结构化 JSON 序列化，不把用户内容拼进命令。PowerShell 可令 $OutputEncoding = [Text.UTF8Encoding]::new($false)，再执行 $payload | ConvertTo-Json -Depth 8 -Compress | & $ch agent-save。
- 恢复用 handoff_restore，可选 id。备用命令为 & $ch restore --id $id，未指定编号时省略 --id 及参数。返回的资料只用来复述，禁止自动执行旧任务。
- 用户要求回查时用 handoff_recall，传入 id 和 message、latest、search、attachment、verify 中的一项。备用命令为 & $ch recall --id $id，可加 --latest、--message 1、--attachment 1、--verify 或 --search 关键词。序号从 1 开始。不要运行附件。
