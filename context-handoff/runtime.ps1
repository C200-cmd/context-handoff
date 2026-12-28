# Windows PowerShell 5.1, invoked only for the plugin's private runtime.
param([Parameter(Mandatory=$true)][ValidateSet('install','agents','check','uninstall')][string]$Action)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$version = '3.14.11'
# https://www.python.org/downloads/release/python-31411/
# SHA256 of official ZIP and of ordinal-sorted "filename:lowercase_sha256\n" records.
$spec = @{
    AMD64 = @('amd64', '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964',
              '813c3cf85f71054cb5fdbd6f651333a414818842422282143344e1cc9eaf49de')
    ARM64 = @('arm64', 'e3468b4af2bec7dd6390a271f347213b1a18658b0bf33a9d2b73554a2fba536e',
              '8d00b79d9886006545ae7ad47c57bde25dd4f4dcf8dc421753c20ad6ac08d1f4')
    x86   = @('win32', 'f1543601436a99754e06c366269424551fe78fd204a17d08b159ff6e64ac0128',
              'ff028dce8d09d2b38e13847888f2bd5037f0cf907b59864a546ac94585641253')
}

function Get-FileDigest([string]$File) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($File)
    try {
        return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
    } finally {
        $stream.Dispose()
        $sha.Dispose()
    }
}

function Get-TextDigest([string]$Text) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $bytes = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text))
        return [BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
    } finally { $sha.Dispose() }
}

function Assert-Tree([string]$Directory, [switch]$PassThru) {
    if ([IO.File]::GetAttributes($Directory) -band [IO.FileAttributes]::ReparsePoint) {
        throw '运行时目录是链接，已停止。'
    }
    $items = @(Get-ChildItem -LiteralPath $Directory -Force)
    if ($items.Count -lt 2) { throw 'Python 运行时文件不完整。' }
    $names = [string[]]@()
    foreach ($item in $items) {
        if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw '发现异常的运行时目录或链接。'
        }
        $names += $item.Name
    }
    [Array]::Sort($names, [StringComparer]::Ordinal)
    $records = foreach ($name in $names) {
        $hash = Get-FileDigest (Join-Path $Directory $name)
        $name + ':' + $hash.ToLowerInvariant() + [char]10
    }
    if ((Get-TextDigest ($records -join '')) -ne $treeHash) {
        throw "私有 Python 文件已改变，未运行或删除。请核对并移走该目录后重试：$Directory"
    }
    if ($PassThru) { return $items }
}

function Remove-PrivateRuntime {
    if (!(Test-Path -LiteralPath $runtime)) { return }
    if (![IO.File]::Exists($marker) -or [IO.File]::ReadAllText($marker) -cne $zipHash) {
        throw '没有对应的安装标记，保留原文件。'
    }
    # Only remove the exact, verified flat file set under our dedicated directory.
    $entries = @(Assert-Tree $runtime -PassThru)
    foreach ($file in $entries) {
        if ($file.DirectoryName -ne $runtime -or $file.PSIsContainer) { throw '路径异常，已停止。' }
    }
    # Avoid partial removal when a Hook still has the interpreter open.
    foreach ($file in $entries) {
        $handle = [IO.File]::Open($file.FullName, 'Open', 'ReadWrite', 'None')
        $handle.Dispose()
    }
    foreach ($file in $entries) { [IO.File]::Delete($file.FullName) }
    [IO.Directory]::Delete($runtime, $false)
    [IO.File]::Delete($marker)
    Write-Host '插件专用 Python 已移除。'
}

function Receive-Runtime([string]$Destination) {
    $url = "https://www.python.org/ftp/python/$version/$archiveName"
    Write-Host "未找到适用的 Python，正在从 Python 官网下载专用运行时 $version ($arch) ..."
    Write-Host $url
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'
    for ($attempt=1; $attempt -le 3; $attempt++) {
        try {
            Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $Destination -TimeoutSec 60 -MaximumRedirection 0
            return
        } catch {
            if ($attempt -eq 3) { throw "无法下载 Python。请检查网络后重试，或将官方 $archiveName 放到一键安装脚本旁边。$($_.Exception.Message)" }
            Write-Host '下载未完成，正在重试 ...'
            Start-Sleep -Seconds $attempt
        }
    }
}

function Move-VerifiedRuntime([string]$Source, [string]$Destination) {
    # Windows can briefly hold newly extracted executables open. Never replace an existing directory.
    for ($attempt = 0; $attempt -le 6; $attempt++) {
        try {
            [IO.Directory]::Move($Source, $Destination)
            return
        } catch [UnauthorizedAccessException], [IO.IOException] {
            $reason = $_.Exception.GetBaseException().HResult -band 0xffff
            if ($reason -notin @(5, 32, 33) -or $attempt -eq 6 -or
                !(Test-Path -LiteralPath $Source -PathType Container) -or (Test-Path -LiteralPath $Destination)) {
                throw
            }
            Start-Sleep -Milliseconds ([Math]::Min(1000, 100 * [Math]::Pow(2, $attempt)))
        }
    }
}

function Install-PrivateRuntime {
    [void][IO.Directory]::CreateDirectory($root)
    $work = Join-Path $root ('python-stage-' + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($work)
    $download = Join-Path $work 'download.zip'
    $stage = Join-Path $work 'unpacked'
    try {
        $offline = Join-Path (Split-Path -Parent $PSScriptRoot) $archiveName
        if ([IO.File]::Exists($offline)) {
            Write-Host '检测到离线运行时包，正在校验 ...'
            [IO.File]::Copy($offline, $download)
        } else {
            Receive-Runtime $download
        }
        if ((Get-FileDigest $download) -ne $zipHash) {
            throw 'Python 压缩包 SHA-256 校验失败，未解压、未执行。请检查网络或离线包来源。'
        }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::ExtractToDirectory($download, $stage)
        Assert-Tree $stage
        Move-VerifiedRuntime $stage $runtime
        Assert-Tree $runtime
        if (![IO.File]::Exists($marker)) { [IO.File]::WriteAllText($marker, $zipHash) }
        Write-Host 'Python 下载包及运行时文件校验通过。'
    } finally {
        # Clean only files created in this invocation's fresh staging area.
        if ([IO.File]::Exists($download)) { [IO.File]::Delete($download) }
        if ([IO.Directory]::Exists($stage)) {
            foreach ($file in [IO.Directory]::GetFiles($stage)) { [IO.File]::Delete($file) }
            [IO.Directory]::Delete($stage, $false)
        }
        [IO.Directory]::Delete($work, $false)
    }
}

function Start-PrivateSetup {
    $cpu = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
    if (!$spec.ContainsKey($cpu)) { throw "未支持该 Windows 处理器架构：$cpu" }
    $arch, $zipHash, $treeHash = $spec[$cpu]
    $archiveName = "python-$version-embed-$arch.zip"
    $base = if ($env:CONTEXT_HANDOFF_HOME) { $env:CONTEXT_HANDOFF_HOME } else { Join-Path $env:LOCALAPPDATA 'ContextHandoff' }
    $root = [IO.Path]::GetFullPath($base)
    $runtime = Join-Path $root 'python-private'
    $marker = Join-Path $root 'python-private.sha256'
    $record = Join-Path $root 'runtime.json'
    if (Test-Path -LiteralPath $marker) {
        $item = Get-Item -LiteralPath $marker -Force
        if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
                $item.Length -ne 64 -or [IO.File]::ReadAllText($marker) -cne $zipHash) {
            throw "安装标记不匹配，已保留现有文件。请检查 $marker"
        }
    }
    $created = $false
    if ($Action -notin @('install','agents') -and ![IO.File]::Exists($record)) {
        if ($Action -eq 'uninstall') {
            Remove-PrivateRuntime
            Write-Host '当前用户没有安装记录，无需卸载。'
            return 0
        }
        throw '未检测到安装记录，请先双击“一键安装.cmd”。'
    }
    if (Test-Path -LiteralPath $runtime) {
        Assert-Tree $runtime
        Write-Host '复用已校验的插件专用 Python。'
    } else {
        if ($Action -eq 'check') { throw '未找到 Python，请双击“一键安装.cmd”修复。' }
        Install-PrivateRuntime
        $created = $true
    }
    try {
        $exe = Join-Path $runtime 'python.exe'
        $installer = Join-Path $PSScriptRoot 'install.py'
        & $exe -I -B -X utf8 $installer --desktop $Action | Out-Host
        $code = $LASTEXITCODE
        if ($Action -eq 'uninstall' -and $code -eq 0) { Remove-PrivateRuntime }
        return $code
    } finally {
        if ($created -and ![IO.File]::Exists($record) -and [IO.Directory]::Exists($runtime)) {
            Remove-PrivateRuntime
        }
    }
}

try {
    $result = Start-PrivateSetup
    exit $result
} catch {
    Write-Host "[错误] $($_.Exception.Message)"
    exit 1
}
