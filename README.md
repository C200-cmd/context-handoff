# Context Handoff for Windows

让 Codex 桌面端在长对话快用完上下文时，把目标、进度、约束和下一步带到新会话。你也可以手动保存断点，在同一台电脑上切换账号后继续。

**[下载 Windows 安装包（ZIP）](https://github.com/C200-cmd/context-handoff/releases/latest/download/Context-Handoff-Windows.zip)** · [发行说明](https://github.com/C200-cmd/context-handoff/releases/latest) · [SHA-256 校验文件](https://github.com/C200-cmd/context-handoff/releases/latest/download/Context-Handoff-Windows.zip.sha256) · [完整使用指南](使用与验证.md)

> 安装包包含 Python 安装脚本、Codex 技能和 5 个 Hook，无需克隆仓库或安装第三方 Python 库。请选择 **Context-Handoff-Windows.zip**。GitHub 自动生成的 Source code 压缩包目录不同。

## 安装前

- **Windows**，已登录的 Codex 桌面端，以及支持 Hooks 和原生会话队列的 Codex CLI。
- **[Python 3.10 或更高版本](https://www.python.org/downloads/windows/)**。安装后请保留该 Python 环境，Hook 会使用它的完整路径。
- 在 PowerShell 中运行下面两条命令，确认都能显示版本号。

```powershell
python --version
codex --version
```

如果只有 `py` 命令可用，先用 `py -3 --version` 确认版本，再将下文的 `python` 换成 `py -3`。如果找不到 `codex`，请先看[常见问题](#常见问题)。

> **隐私提示**　默认会在本机以明文保存简报、用户原文和可归档的附件。智能摘要会把选取的资料交给当前登录的模型处理并消耗额度。不要把密钥粘贴到会话里。下方提供关闭相关功能的方法。

## 从下载到首次接力

### 1. 解压并安装

如需校验，先将 ZIP 和 SHA-256 校验文件下载到同一目录，在该目录的 PowerShell 中运行以下命令。两行哈希值应一致，大小写可忽略。

```powershell
(Get-FileHash .\Context-Handoff-Windows.zip -Algorithm SHA256).Hash
(Get-Content .\Context-Handoff-Windows.zip.sha256).Split(" ")[0]
```

右键 ZIP，选择 **全部解压**。打开能同时看到 `context-handoff` 文件夹和 `使用与验证.md` 的目录，在地址栏输入 `powershell` 并回车。

```powershell
python -I -B -X utf8 .\context-handoff\install.py
```

安装器会为当前用户注册技能和 Hook。此时新 Hook 尚未受信任，完成下一步后才会生效。请保留解压目录，便于以后卸载。

### 2. 审核 Hook 并检查安装

在 Codex 桌面端打开 **设置 → Hooks**，核对并信任以下 5 个标有 **Context Handoff** 的 Hook。安装脚本不会替你授予信任。

| Hook | 用途 |
| --- | --- |
| `UserPromptSubmit` | 上下文接近上限时，先保存本轮输入再结转 |
| `PostModelRequest` | 记录本轮上下文用量 |
| `PreCompact` | 记录压缩前的上下文峰值 |
| `Stop` | 轮次结束时判断是否需要接力，核对续页完成状态 |
| `PreToolUse` | 阻止待命页首轮调用工具 |

打开一个新会话，然后在 PowerShell 运行以下命令。

```powershell
& "$env:LOCALAPPDATA\ContextHandoff\handoff.cmd" doctor
```

看到 **`"ready": true`** 表示技能已启用，5 个 Hook 已启用并受信任。先确认这一步成功，再尝试接力。

### 3. 试一下手动接力

在 Codex 的测试项目中先聊一轮，例如发送“本次目标是写一份周报，已完成数据核对，下一步整理图表”。等回复结束，在**同一会话输入框**发送以下内容。

```text
$context-handoff 手动接力
```

新页会用 3–5 条要点复述进度并等待确认。检查内容后回复“继续”即可。默认保留旧页。桌面端负责运行续页任务，可以在新页继续输入或停止任务。

## 日常用法

以下内容发到 **Codex 聊天框**。如果自然语言没有触发技能，请保留开头的 `$context-handoff`。

| 你想做什么 | 可直接发送的示例 |
| --- | --- |
| 新建续页，先等确认 | `$context-handoff 手动接力` |
| 在新页直接继续一项任务 | `$context-handoff 新建页面并继续做单元测试` |
| 保存断点，暂不开新页 | `$context-handoff 保存交接断点准备切号` |
| 从最近的断点恢复 | `$context-handoff 继续上次的上下文` |
| 核对历史资料 | `$context-handoff 查上次接力的原始需求和截图` |

**切换账号**时，先等旧页返回 `saved` 和断点编号。切换后在同一 Windows 用户下打开相同工作区，再发送恢复指令。同一目录有多个任务时，用 `$context-handoff 恢复断点 你的断点编号` 指定记录。恢复依赖本机文件，不会自动同步到其他电脑。

## 自动接力与设置

默认启用 `auto`。阈值按客户端报告的上下文用量计算。

| 默认阈值 | 行为 |
| --- | --- |
| 72% | 提醒上下文即将用满 |
| 82% | 本轮正常结束后生成简报，创建待命续页 |
| 92% | 下一次提交时先保存并校验原文，再将这条输入转至新页执行 |

要改成仅手动接力，在 **PowerShell** 运行以下命令。

```powershell
& "$env:LOCALAPPDATA\ContextHandoff\handoff.cmd" set mode manual
```

将 `manual` 换成 `confirm` 可在建页前确认，换成 `auto` 可恢复自动模式。更多可选设置见[完整使用指南](使用与验证.md)。

<details>
<summary>关闭智能摘要、原文归档或自动建页</summary>

按需选择命令，使用 `true` 重新开启对应选项。

```powershell
$ch = "$env:LOCALAPPDATA\ContextHandoff\handoff.cmd"
& $ch set smartBrief false
& $ch set archiveSources false
& $ch set autoOpen false
```

关闭智能摘要后改用本地摘录。关闭原文归档不会删除旧资料，紧急结转和明确继续仍需保存本轮输入。关闭自动建页后仍可手动建页。将简报交给新会话时，所选模型仍会处理简报内容。

</details>

## 常见问题

**提示找不到 `codex`？**

确认 Codex CLI 已安装且所在目录已加入 PATH，重新打开 PowerShell。若已知 `codex.exe` 的完整路径，也可以在安装前用 `$env:CODEX_APP_RUNTIME_CLI_PATH` 指向它，在同一窗口安装并运行 `doctor`。

**提示找不到 `install.py`？**

在 PowerShell 执行 `Test-Path .\context-handoff\install.py`。返回 `False` 时请检查是否已解压，并进入包含 `context-handoff` 文件夹的那一层。

**`ready` 为 `false`？**

查看输出里的 `skillEnabled` 和 `hooks`，检查技能是否启用、5 个 Hook 是否受信任。重新打开会话，仍未刷新时重启桌面客户端。

**续页没打开，或者提示已在另一个应用中打开？**

先检查旧页的进度链接。也可在 PowerShell 中查询，按提示粘贴断点编号。

```powershell
$id = Read-Host "断点编号"
& "$env:LOCALAPPDATA\ContextHandoff\handoff.cmd" show $id
```

`desktop_queued` 表示已入队，可通过返回的目标链接打开同一页。`sent` 表示已核实新页首轮完成。`uncertain` 表示结果未确认，请先核对目标页，避免重发。如果另一个客户端仍在使用该页，请先在那个客户端结束占用。不要手动删除会话锁文件。

## 更新与卸载

**更新**时下载并解压新版，重新运行安装命令，再用 `doctor` 检查。安装器会保留配置，若检测到本机安装文件被手动改动，会停止覆盖。

**卸载**时，在解压目录打开 PowerShell 运行以下命令。

```powershell
python -I -B -X utf8 .\context-handoff\install.py --uninstall
```

卸载保留本地配置、断点、原文和附件。默认数据目录为 `%LOCALAPPDATA%\ContextHandoff`，请勿将其提交到公开仓库。

## 验证与反馈

在解压目录或仓库根目录运行以下命令。集成测试使用独立临时目录、真实 Codex CLI 和本地模拟模型。

```powershell
python -I -B -X utf8 .\context-handoff\tests\test_handoff.py
python -I -B -X utf8 .\context-handoff\tests\appserver_smoke.py
```

本项目为社区工具。已测试 Windows 桌面端 26.1218.6710.0 和 Codex CLI 0.180.0-alpha.5.1。其他版本的 Hook、菜单或队列接口可能不同。

遇到问题可[提交 Issue](https://github.com/C200-cmd/context-handoff/issues/new)。请附上系统、Python、Codex 版本和已脱敏的错误信息，移除个人路径、凭据、聊天原文和附件。
