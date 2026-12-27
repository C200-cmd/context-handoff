# Context Handoff for Windows

为 Codex 桌面端保存本地上下文断点，在新会话中延续任务。支持自动接力、手动交接和切换账号后的本地恢复。

## 快速安装

1. 从 [最新发行版](https://github.com/C200-cmd/context-handoff/releases/latest) 下载 `Context-Handoff-Windows.zip` 并解压。
2. 安装 Python 3.10 或更高版本，确保本机 Codex 桌面客户端和 CLI 可用。
3. 在解压目录打开 PowerShell，执行以下命令。

```powershell
python -I -B -X utf8 .\context-handoff\install.py
```

4. 在客户端的「设置 → Hooks」中审核 Context Handoff 的五个 Hook，然后打开新会话。运行以下命令检查 `ready` 是否为 `true`。

```powershell
& "$env:LOCALAPPDATA\ContextHandoff\handoff.cmd" doctor
```

## 使用

- 输入「手动接力」，在新页查看简报并确认是否继续。
- 输入「保存交接断点准备切号」，保存本地断点。切换账号后在相同工作区输入「继续上次的上下文」。
- 自动接力默认在 72% 提醒、82% 轮次结束后建页、92% 触发紧急结转。

插件创建空白续页后释放连接，再通过原生队列交给桌面端执行。桌面端可以接收后续消息和停止任务。若未能确定入队结果，请先检查目标页，避免重复提交。

## 数据与权限

默认在本机保存简报、用户原文和可归档的附件。智能摘要会将所选上下文交给当前登录的模型处理。请避免在会话里粘贴密钥，不要将本地运行数据目录提交到版本库。

详见 [使用与验证](使用与验证.md)，包括配置选项、原文回查、权限、测试和卸载方法。

## 本地测试

```powershell
python -I -B -X utf8 .\context-handoff\	ests\test_handoff.py
python -I -B -X utf8 .\context-handoff\	ests\appserver_smoke.py
```

集成测试需要 Codex CLI，使用独立的临时目录和本地模拟模型。
