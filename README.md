# Context Handoff for Windows · v1.3.0

在同一台 Windows 电脑上，把工作进度从一个 Agent 交给另一个。比如在 Codex 保存断点，在 Claude Code 或 Gemini CLI 打开同一项目，发送 `恢复断点 编号`。新会话先复述目标、进度、约束和下一步，等你确认后再继续。

**[下载 Windows 安装包（ZIP）](https://github.com/C200-cmd/context-handoff/releases/latest/download/Context-Handoff-Windows.zip)** · [发行说明](https://github.com/C200-cmd/context-handoff/releases/latest) · [SHA-256 校验文件](https://github.com/C200-cmd/context-handoff/releases/latest/download/Context-Handoff-Windows.zip.sha256) · [完整使用指南](使用与验证.md)

## 下载后怎么选

下载上方 ZIP，右键选择 **全部解压**。用同一个 Windows 用户打开项目。安装器支持自动准备 Python，无需管理员权限。

| 你的使用场景 | 双击的文件 | 操作 |
| --- | --- | --- |
| 只用 Codex，或首次为 Codex 安装 | [一键安装.cmd](一键安装.cmd) | 安装后在 Codex 中审核 5 个 Hook |
| 只用其他 Agent，或给现有 Codex 加装适配器 | [多Agent安装.cmd](多Agent安装.cmd) | 输入序号，可多选。例如 `1 2 5` 对应 Claude Code、Gemini CLI 和 WorkBuddy |
| 导入其他本地 MCP 客户端 | [多Agent安装.cmd](多Agent安装.cmd) | 选择 `8`，生成通用配置和技能 |
| 检查安装或卸载 | [检查安装.cmd](检查安装.cmd) / [一键卸载.cmd](一键卸载.cmd) | 检查注册和程序，或移除插件并保留已有断点 |

从 v1.2.0 升级可以直接在新解压目录运行相应安装程序。第一次同时接入 Codex 和其他客户端时，依次运行两个安装入口。重启选中的客户端，按提示审核 Hook、技能或 MCP。

## 在两个 Agent 之间接力

1. 在来源会话完成一轮工作，发送 `保存交接断点准备切号`。在 Codex 可加 `$context-handoff` 前缀。
2. 看到 `saved` 或“已保存断点”后，复制编号。切换账号或 Agent，打开**原项目的同一目录**。
3. 发送 `恢复断点 编号`，将“编号”替换成实际值。核对简报后回复 `继续`。同一项目有多个任务时，按编号选择可以避免恢复到另一条任务。

**资料范围**　启用 Hook 后，插件会在当前 Windows 用户目录保存明文资料。MCP 接入只归档 Agent 提交的消息与明确提供的附件。恢复时，目标客户端的模型会收到简报。[查看数据范围和关闭方法](使用与验证.md#多-agent-接力)

## 各客户端支持的功能

| 入口 | 自动处理 | 手动操作 |
| --- | --- | --- |
| Codex Windows 桌面端 | 用量阈值、原生续页队列、紧急结转、模型回退 | 保存、接力、恢复、回查 |
| Claude Code、CodeBuddy Code | 压缩前保存，恢复首轮拦截工具，识别到 CLI 时可启动交互终端 | 发送“手动接力”或“继续上次的上下文” |
| Gemini CLI | 自动压缩预检查后在本轮结束时静默保存，恢复首轮拦截工具 | 发送“手动接力”尝试打开交互终端 |
| Cursor | 单根工作区记录输入和最终答复，压缩前保存 | 通过 MCP 或技能恢复 |
| WorkBuddy、GitHub Copilot CLI / VS Code Copilot、Kiro | 在客户端注册本地 MCP 服务 | 通过 MCP 保存、恢复和回查 |
| OpenCode、其他支持本地 stdio MCP 或 Agent Skills 的客户端 | 选择第 8 项生成配置示例和技能 | 导入后由 Agent 调用工具或本机命令 |

通用示例位于 `%LOCALAPPDATA%\ContextHandoff\clients`。如果 MCP 启动目录与项目不同，用 `handoff_history` 查看实际工作区，按[接入说明](使用与验证.md#其他-agent-接入)指定目录。桌面队列和 92% 紧急结转由 Codex 提供。

## Codex 双击安装

**不用预装 Python，也不用配置 PATH。** 先安装并登录支持 Hooks 和原生会话队列的 Codex Windows 桌面端。缺少 Python 时，首次安装需要联网下载约 11–12 MB 的官方运行时。

1. 从上方下载 **Context-Handoff-Windows.zip**，右键选择 **全部解压**。不要在压缩包预览里运行脚本。
2. 打开解压出的文件夹，双击 **一键安装.cmd**，等待自动检测和安装，直到窗口显示“安装文件已就位”。无需管理员权限，也不用输入命令。
3. 在 Codex 桌面端打开 **设置 → Hooks**，审核并信任标有 **Context Handoff** 的 5 个 Hook。安装器不会代替你授予信任。
4. 新开一个 Codex 会话，双击 **检查安装.cmd**。显示“就绪”后就可以试用。若状态没有刷新，请重启 Codex 再检查。

请保留完整解压目录。上表中的脚本链接供查看源码，安装时需要 ZIP 中的全部文件。

<details>
<summary>安装时会下载什么？能否离线安装？</summary>

首次安装优先使用已有的 Python 3.10+，包括常见的 Codex 自带运行环境。如果没有可用版本，脚本调用 Windows PowerShell，从 [Python 官网](https://www.python.org/downloads/release/python-31411/) 获取适合当前处理器的 **Python 3.14.11 嵌入包**，先核对 ZIP 的 SHA-256，再核对解压后的文件。校验失败会停止，不会运行该副本。

插件专用 Python 默认放在 `%LOCALAPPDATA%\ContextHandoff\python-private`，仅供插件使用。已有专用副本时会优先校验并复用，无需再次联网。脚本不修改系统 PATH、默认 Python 或持久 PowerShell 策略，也不安装 pip 和第三方库。已使用系统 Python 的用户请保留原环境。

如果安装电脑无法访问 python.org，可以在另一台电脑上下载对应的官方 ZIP，保留原名，**不要解压 Python ZIP**，把它放在 `一键安装.cmd` 旁边再双击安装。离线包与联网下载使用相同的校验规则。

| Windows 架构 | 官方嵌入包 |
| --- | --- |
| x64（大多数 Intel 和 AMD 电脑） | [python-3.14.11-embed-amd64.zip](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip) |
| ARM64 | [python-3.14.11-embed-arm64.zip](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-arm64.zip) |
| x86（32 位） | [python-3.14.11-embed-win32.zip](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-win32.zip) |

此表仅说明 Python 包的选择，Codex 桌面端仍需支持本机系统。运行时版本和校验值见 [runtime.ps1](context-handoff/runtime.ps1)。

</details>

> **隐私提示**　默认会在本机以明文保存简报、用户原文和可归档的附件。智能摘要会把选取的资料交给当前登录的模型处理并消耗额度。不要把密钥粘贴到会话里。下方提供关闭相关功能的方法。

<details>
<summary>查看 5 个 Hook 的用途及可选的安装包校验步骤</summary>

| Hook | 用途 |
| --- | --- |
| `UserPromptSubmit` | 上下文接近上限时，先保存本轮输入再结转 |
| `PostModelRequest` | 记录本轮上下文用量 |
| `PreCompact` | 记录压缩前的上下文峰值 |
| `Stop` | 轮次结束时判断是否需要接力，核对续页完成状态 |
| `PreToolUse` | 阻止待命页首轮调用工具 |

如需校验，请把 ZIP 和 SHA-256 校验文件下载到同一目录，在该目录的 PowerShell 中比较以下两行的输出。大小写可以忽略。

```powershell
(Get-FileHash .\Context-Handoff-Windows.zip -Algorithm SHA256).Hash
(Get-Content .\Context-Handoff-Windows.zip.sha256).Split(" ")[0]
```

</details>

## Codex 第一次使用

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

## Codex 自动接力与设置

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

**双击后显示“安装包不完整”或找不到文件？**

请下载完整的 Windows ZIP，解压到本地文件夹。四个脚本需要与 `context-handoff` 文件夹放在同一层。请勿只复制脚本，也不要单独运行子目录里的 `setup.cmd`。

**找不到 Codex CLI？**

请先安装或更新 Codex 桌面端并登录。脚本会查找 `codex.exe`，包括 Windows 桌面版常见的安装位置。自动下载仅用于缺少的 Python 环境。

**下载失败或校验失败？**

网络中断会自动重试。仍然失败时，请检查网络或使用上方离线包。校验失败时请重新获取官方原包。如果提示已安装的专用运行时内容变化，请检查该目录，备份需要的文件后将该目录移走，再双击安装。受管理的电脑若禁止运行脚本，请联系管理员，不必修改系统执行策略。

**检查结果显示“待处理”？**

检查技能是否启用，逐项审核 5 个 Hook，再打开新会话。更新 Python 或更改安装位置后，重新双击“一键安装”，按提示复查信任状态。

**续页没打开，或者提示已在另一个应用中打开？**

先检查旧页的进度链接。也可在 PowerShell 中查询，按提示粘贴断点编号。

```powershell
$id = Read-Host "断点编号"
& "$env:LOCALAPPDATA\ContextHandoff\handoff.cmd" show $id
```

`desktop_queued` 表示已入队，可通过返回的目标链接打开同一页。`sent` 表示已核实新页首轮完成。`uncertain` 表示结果未确认，请先核对目标页，避免重发。如果另一个客户端仍在使用该页，请先在那个客户端结束占用。不要手动删除会话锁文件。

## 更新与卸载

**更新**时全部解压新版，Codex 用户双击 **一键安装.cmd**，其他用户双击 **多Agent安装.cmd**。已接入的客户端会一并更新。最后运行 **检查安装.cmd**。安装器遇到手动修改的文件会停止覆盖。

**卸载**时双击 **一键卸载.cmd**，然后重启相关客户端。若原解压目录已删除，可重新下载完整安装包并解压。手动导入的示例配置请在对应客户端移除。

卸载会清理本插件创建且文件完整的专用 Python，保留系统 Python、Codex 自带环境、本地配置、断点、原文和附件。默认数据目录为 `%LOCALAPPDATA%\ContextHandoff`，请勿将其提交到公开仓库。

## 验证与反馈

在解压目录或仓库根目录运行以下命令。集成测试使用独立临时目录、真实 Codex CLI 和本地模拟模型。

```powershell
python -I -B -X utf8 .\context-handoff\tests\test_handoff.py
python -I -B -X utf8 .\context-handoff\tests\test_agents.py
python -I -B -X utf8 .\context-handoff\tests\appserver_smoke.py
python -I -B -X utf8 .\context-handoff\tests\test_windows_setup.py
```

Windows 脚本测试默认不联网下载 Python。在 x64 测试机上设置 `$env:CH_TEST_PYTHON_DOWNLOAD = "1"` 后再运行脚本测试，可验证无 Python 环境的真实下载流程。

v1.3.0 的验证包括 Codex App Server、Claude Code 2.1.358 和 Gemini CLI 0.74.1 的本地模拟模型测试，以及 Python、TypeScript 两种 MCP 客户端的调用。其他适配器的验证以配置检查和事件回放为主。真实跨账号切换、其他客户端的前台交互以及 ARM64 真机仍待验证。[完整验证范围](使用与验证.md#多-agent-验证范围)

遇到问题可[提交 Issue](https://github.com/C200-cmd/context-handoff/issues/new)。请附上系统、Python、Codex 版本和已脱敏的错误信息，移除个人路径、凭据、聊天原文和附件。
