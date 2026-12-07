<#
.SYNOPSIS
    dsh-search skill 安装脚本（Windows / PowerShell）

.DESCRIPTION
    把 dsh-search skill 安装到用户级 skill 目录，并根据选择配置 Python 运行时：
      - venv  ：在技能目录下创建 .venv（默认）
      - system：使用系统 Python
      - 路径  ：使用你指定的 Python 解释器

.PARAMETER Python
    运行时来源：venv | system | <Python 解释器绝对路径>。默认 venv。

.PARAMETER Dest
    安装目标目录。默认 $env:USERPROFILE\.dsh\skills\dsh-search

.PARAMETER Force
    目标目录已存在时直接覆盖（默认会先备份再覆盖）。

.PARAMETER NoLog
    安装完成后把 runtime.conf 的 Log 置为 false。

.PARAMETER SkipVerify
    跳过安装后的自检（--version + 单元测试）。

.EXAMPLE
    .\install.ps1
    默认：装到用户级目录，在技能目录下建 .venv

.EXAMPLE
    .\install.ps1 -Python system
    使用系统 Python，不创建 venv

.EXAMPLE
    .\install.ps1 -Python "C:\Python\python.exe"
    使用指定的 Python 解释器

.EXAMPLE
    .\install.ps1 -Dest "D:\mytools\dsh-search" -Force
    装到自定义目录并覆盖已有安装
#>
[CmdletBinding()]
param(
    [string]$Python = "venv",
    [string]$Dest,
    [ValidateSet("api", "tools")]
    [string]$Mode = "api",
    [string]$SearchApiBaseUrl = "",
    [switch]$Force,
    [switch]$NoLog,
    [switch]$SkipVerify
)

$ErrorActionPreference = "Stop"

# ---------- 输出辅助 ----------
function Write-Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "    [OK] $msg" -ForegroundColor Green }
function Write-Warn2($msg){ Write-Host "    [警告] $msg" -ForegroundColor Yellow }
function Write-Err2($msg) { Write-Host "    [错误] $msg" -ForegroundColor Red }

function Fail($msg) {
    Write-Err2 $msg
    exit 1
}

# ---------- 定位源目录 ----------
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not (Test-Path (Join-Path $ScriptDir "SKILL.md"))) {
    Fail "找不到 SKILL.md，install.ps1 必须放在 skill 根目录（与 SKILL.md 同级）"
}

Write-Host "dsh-search 安装程序" -ForegroundColor White
Write-Host "源目录: $ScriptDir"

# ---------- 解析目标目录 ----------
if (-not $Dest) {
    $Dest = Join-Path $env:USERPROFILE ".dsh\skills\dsh-search"
}
Write-Host "目标目录: $Dest"

# ---------- 解析 Python 解释器 ----------
Write-Step "解析 Python 运行时"

function Resolve-SystemPython {
    # Windows 上 python3 常是应用商店占位别名，优先用 python
    foreach ($candidate in @("python", "python3", "py")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        # 跳过应用商店占位别名
        if ($cmd.Source -and $cmd.Source -match "WindowsApps") { continue }
        try {
            $ver = & $cmd.Source -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($LASTEXITCODE -eq 0 -and $ver) {
                return @{ Path = $cmd.Source; Version = $ver.Trim() }
            }
        } catch { }
    }
    return $null
}

$useVenv = $false
$pyExe = $null

if ($Python -eq "venv") {
    $useVenv = $true
    Write-Ok "选择：在技能目录下创建 .venv"
} elseif ($Python -eq "system") {
    $sys = Resolve-SystemPython
    if (-not $sys) {
        Fail @"
未检测到可用的系统 Python。

请任选其一：
  1. 安装 Python 后重试
  2. 改用 venv 模式：  .\install.ps1 -Python venv
  3. 指定解释器路径：  .\install.ps1 -Python "C:\path\to\python.exe"
"@
    }
    $pyExe = $sys.Path
    $ver = $sys.Version
    Write-Ok "使用系统 Python：$pyExe（$($sys.Version)）"
} else {
    if (-not (Test-Path $Python)) {
        Fail "指定的 Python 不存在：$Python"
    }
    $ver = & $Python -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Fail "指定的 Python 无法执行：$Python"
    }
    $pyExe = (Resolve-Path $Python).Path
    Write-Ok "使用指定 Python：$pyExe（$($ver.Trim())）"
}

# 版本检查（需要 3.10+：代码用到 `str | None` 等语法）
if ($useVenv) {
    $base = Resolve-SystemPython
    if (-not $base) {
        $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
        if (-not $uvCmd) {
            Fail @"
未检测到 uv，也没有可用的系统 Python，无法创建 venv。

请任选其一：
  1. 安装 uv：  winget install astral-sh.uv
  2. 安装 Python 3.10+
  3. 改用系统已装的 Python：  .\install.ps1 -Python system
"@
        }
    }
} else {
    $majorMinor = [version]($ver.Trim())
    if ($majorMinor -lt [version]"3.10") {
        Fail "dsh-search 需要 Python 3.10 及以上，当前为 $($ver.Trim())"
    }
}

# ---------- 准备目标目录 ----------
Write-Step "准备目标目录"

if (Test-Path $Dest) {
    if (-not $Force) {
        # 自动备份，避免误覆盖。
        # 备份不能放成 $Dest 的兄弟目录：技能根目录下任何含 SKILL.md 的子目录都会被
        # DSH 当作候选技能扫到，旧副本会和正式版撞名（靠名字去重才没被注册）。
        # 统一放进 <父目录>/.backups/：扫描只读一层、不递归，那里不会被发现。
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $destParent = Split-Path $Dest -Parent
        if (-not $destParent) { $destParent = "." }
        $backupDir = Join-Path $destParent ".backups"
        $backup = Join-Path $backupDir "$(Split-Path $Dest -Leaf).bak-$stamp"
        try {
            New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
            Copy-Item $Dest $backup -Recurse -Force
            Write-Warn2 "目标已存在，已备份到：$backup"
        } catch {
            Fail "目标目录已存在且备份失败：$_`n可用 -Force 跳过备份直接覆盖（不推荐）"
        }
    } else {
        Write-Warn2 "目标已存在，-Force 指定直接覆盖（无备份）"
    }
}

# 已有 .env 要先暂存：目录整体重建会把它一起删掉，而用户凭据不该被覆盖
$preservedEnv = $null
$existingEnv = Join-Path $Dest ".env"
if (Test-Path $existingEnv) {
    $preservedEnv = Join-Path $env:TEMP "dsh-search-preserve-env-$([guid]::NewGuid().ToString('N')).tmp"
    Copy-Item $existingEnv $preservedEnv -Force
}

if (Test-Path $Dest) {
    Remove-Item $Dest -Recurse -Force
}

New-Item -ItemType Directory -Path $Dest -Force | Out-Null
Write-Ok "已创建：$Dest"

if ($preservedEnv) {
    Copy-Item $preservedEnv $existingEnv -Force
    Remove-Item $preservedEnv -Force
    Write-Ok "已保留原有 .env"
}

# ---------- 复制文件 ----------
Write-Step "复制文件"

$files = @("SKILL.md", "README.md", "runtime.conf")
foreach ($f in $files) {
    $src = Join-Path $ScriptDir $f
    if (Test-Path $src) {
        Copy-Item $src $Dest -Force
        Write-Ok $f
    } else {
        Write-Warn2 "缺少 $f（跳过）"
    }
}

$scriptsSrc = Join-Path $ScriptDir "scripts"
if (-not (Test-Path $scriptsSrc)) {
    Fail "缺少 scripts 目录"
}
$scriptsDst = Join-Path $Dest "scripts"
New-Item -ItemType Directory -Path $scriptsDst -Force | Out-Null
Get-ChildItem $scriptsSrc -File -Filter "*.py" | ForEach-Object {
    Copy-Item $_.FullName $scriptsDst -Force
    Write-Ok "scripts\$($_.Name)"
}

# ---------- 处理 .env ----------
Write-Step "处理网关凭据 .env"

$envDst = Join-Path $Dest ".env"
$envSrc = Join-Path $ScriptDir ".env"

if (Test-Path $envDst) {
    Write-Ok ".env 已存在，保留不动"
} elseif (Test-Path $envSrc) {
    Copy-Item $envSrc $envDst -Force
    Write-Ok "已从源目录复制 .env"
} else {
    @"
# dsh-search 网关凭据
# 从 newapi 获取，必填（tools 模式用；api 模式仅用 SEARCH_API_KEY 时可不填 BASE_URL）
BASE_URL=
API_KEY=
# api 模式的 Search API key，留空回落到 API_KEY
# SEARCH_API_KEY=
# 可选，缺省 deepseek-v4-flash（仅 tools 模式）
# MODEL=deepseek-v4-flash
"@ | Set-Content $envDst -Encoding utf8
    Write-Warn2 "已生成 .env 模板，请填写 BASE_URL 与 API_KEY"
}

# ---------- 创建 venv ----------
$cliPath = Join-Path $scriptsDst "dsh_search_cli.py"

if ($useVenv) {
    Write-Step "创建虚拟环境"
    $venvDir = Join-Path $Dest ".venv"

    $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($uvCmd) {
        Write-Ok "使用 uv 创建 venv"
        & $uvCmd.Source venv $venvDir 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { Fail "uv venv 创建失败" }
    } else {
        Write-Ok "使用 python -m venv 创建"
        & $pyExe -m venv $venvDir
        if ($LASTEXITCODE -ne 0) { Fail "python -m venv 创建失败" }
    }

    $pyExe = Join-Path $venvDir "Scripts\python.exe"
    if (-not (Test-Path $pyExe)) {
        Fail "venv 创建后找不到解释器：$pyExe"
    }
    Write-Ok "venv 就绪：$pyExe"
}

# ---------- 生成 runtime.conf ----------
Write-Step "生成 runtime.conf"

$logLine = if ($NoLog) { "Log: false" } else { "Log: true" }
$conf = @"
Runtime: python
Command: $pyExe $cliPath
Mode: $Mode
SearchApiBaseURL: $SearchApiBaseUrl
$logLine
LogDir: logs
LogQuery: true
"@
$conf | Set-Content (Join-Path $Dest "runtime.conf") -Encoding utf8
Write-Ok "已写入 runtime.conf"

# ---------- 自检 ----------
if (-not $SkipVerify) {
    Write-Step "安装自检"

    try {
        $ver = & $pyExe $cliPath --version 2>&1
        if ($LASTEXITCODE -eq 0) {
            Write-Ok "版本：$ver"
        } else {
            Write-Warn2 "--version 返回非 0：$ver"
        }
    } catch {
        Write-Warn2 "无法执行 --version：$_"
    }

    $testFile = Join-Path $scriptsDst "test_dsh_search_cli.py"
    if (Test-Path $testFile) {
        $out = & $pyExe -m unittest discover -s $scriptsDst -p "test_dsh_search_cli.py" 2>&1
        $summary = ($out | Select-String -Pattern "^Ran \d+ tests" | Select-Object -First 1)
        $status = ($out | Select-String -Pattern "^OK|^FAILED" | Select-Object -First 1)
        if ($summary -and "$status" -match "OK") {
            Write-Ok "单元测试：$($summary.Line.Trim()) $($status.Line.Trim())"
        } else {
            Write-Warn2 "单元测试未全部通过"
            $out | Select-Object -Last 15 | ForEach-Object { Write-Host "        $_" }
        }
    }
}

# ---------- 完成 ----------
$confPath = Join-Path $Dest "runtime.conf"

Write-Host "`n安装完成" -ForegroundColor Green
Write-Host "  技能目录 : $Dest"
Write-Host "  解释器   : $pyExe"
Write-Host "  配置     : $confPath"

if (-not (Test-Path $envDst) -or -not (Select-String -Path $envDst -Pattern "^API_KEY=.+" -Quiet)) {
    Write-Host "`n下一步：编辑 $(Join-Path $Dest '.env') 填入 BASE_URL 与 API_KEY" -ForegroundColor Yellow
}

Write-Host "`n用法：" -ForegroundColor White
Write-Host "  `$cmd = (Get-Content '$confPath' | Where-Object { `$_ -match '^Command:' }) -replace '^Command:\s*', ''"
Write-Host "  Invoke-Expression `"`$cmd search '查询内容' --pretty`""
