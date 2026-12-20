# 重新构建带本地补丁的 CLIProxyAPI（v8.1.32）
# 补丁内容见 patches\apply_local_patch.py：
#   1) OAuth client 改为 Antigravity CLI 1.6.x unified 客户端（用于刷新 agy 的 refresh_token）
#   2) Antigravity 上游请求与模型目录探测请求加 X-Aicode-Account-Track: consumer
#
# 仓库不保存 OAuth client secret。脚本按以下顺序获取：
#   1) -ClientId / -ClientSecret 参数
#   2) 环境变量 AGY_OAUTH_CLIENT_ID / AGY_OAUTH_CLIENT_SECRET
#   3) local\agy-oauth-client.json（由 extract-agy-oauth-client.py 生成，已 gitignore）
#   4) 自动运行 extract-agy-oauth-client.py 从本机 Antigravity CLI 1.6.x（agy.exe）提取并验证
#
# 依赖：PowerShell 7、git、curl、Python 3.10+；脚本会自动下载 Go 1.26.10 与 Go 模块。
# 用法：pwsh -File .\build-cliproxyapi.ps1
# 可选：-Version v8.1.32 -GoVersion 1.26.10 -OutFile .\dist\cli-proxy-api-patched.exe
#       -AgyExe C:\path\to\agy.exe -PythonExe python
param(
    [string]$Version = 'v8.1.32',
    [string]$GoVersion = '1.26.10',
    [string]$OutFile = (Join-Path $PSScriptRoot 'dist\cli-proxy-api-patched.exe'),
    [string]$AgyExe = (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\agy.exe'),
    [string]$ClientId,
    [string]$ClientSecret,
    [string]$PythonExe = 'python'
)

$ErrorActionPreference = 'Stop'

# 0. 找到 Python
$py = $null
foreach ($cand in @($PythonExe, 'python', 'py')) {
    if (-not $cand) { continue }
    try {
        & $cand -c "import sys; print(sys.version)" *> $null
        if ($LASTEXITCODE -eq 0) { $py = $cand; break }
    } catch { }
}
if (-not $py) { throw "未找到 Python 3；请安装 Python 3.10+，或用 -PythonExe 指定路径。" }

# 1. 解析 OAuth client（不把 secret 写入仓库）
if (-not $ClientId) { $ClientId = $env:AGY_OAUTH_CLIENT_ID }
if (-not $ClientSecret) { $ClientSecret = $env:AGY_OAUTH_CLIENT_SECRET }
$localClient = Join-Path $PSScriptRoot 'local\agy-oauth-client.json'
if ((-not $ClientId -or -not $ClientSecret) -and (Test-Path $localClient)) {
    $j = Get-Content $localClient -Raw | ConvertFrom-Json
    $ClientId = $j.client_id
    $ClientSecret = $j.client_secret
}
if (-not $ClientId -or -not $ClientSecret) {
    Write-Host '未找到 OAuth client，尝试从本机 Antigravity CLI 1.6.x 提取 ...'
    & $py (Join-Path $PSScriptRoot 'extract-agy-oauth-client.py') --agy-exe $AgyExe --out $localClient
    if ($LASTEXITCODE -ne 0) { throw "提取 OAuth client 失败（exit $LASTEXITCODE）。可手动设置 AGY_OAUTH_CLIENT_ID / AGY_OAUTH_CLIENT_SECRET。" }
    $j = Get-Content $localClient -Raw | ConvertFrom-Json
    $ClientId = $j.client_id
    $ClientSecret = $j.client_secret
}
if (-not $ClientId -or -not $ClientSecret) { throw 'OAuth client 为空；请检查 AGY_OAUTH_CLIENT_ID / AGY_OAUTH_CLIENT_SECRET。' }

# 2. 拉取 CLIProxyAPI 源码
$src = Join-Path $env:TEMP "cpa-build-src-$Version"
if (-not (Test-Path $src)) {
    Write-Host "克隆 CLIProxyAPI $Version ..."
    & git clone --depth 1 --branch $Version https://github.com/router-for-me/CLIProxyAPI.git $src 2>&1 | Select-Object -Last 2
} else {
    & git -C $src -c core.autocrlf=false reset --hard HEAD | Out-Null
    & git -C $src clean -fdx | Out-Null
}
if ($LASTEXITCODE -ne 0) { throw "获取 CLIProxyAPI 源码失败" }

# 3. 应用本地补丁（通过环境变量传 secret，避免出现在进程命令行）
$env:CPA_PATCH_CLIENT_ID = $ClientId
$env:CPA_PATCH_CLIENT_SECRET = $ClientSecret
try {
    & $py (Join-Path $PSScriptRoot 'patches\apply_local_patch.py') --src $src
    if ($LASTEXITCODE -ne 0) { throw "应用补丁失败（exit $LASTEXITCODE）" }
} finally {
    Remove-Item Env:CPA_PATCH_CLIENT_ID -ErrorAction SilentlyContinue
    Remove-Item Env:CPA_PATCH_CLIENT_SECRET -ErrorAction SilentlyContinue
}

# 4. 准备 Go 工具链
$goRoot = Join-Path $env:TEMP "cpa-build-go-$GoVersion"
$goExe = Join-Path $goRoot 'go\bin\go.exe'
if (-not (Test-Path $goExe)) {
    $zip = Join-Path $env:TEMP "go$GoVersion.windows-amd64.zip"
    if (-not (Test-Path $zip)) {
        Write-Host "下载 Go $GoVersion ..."
        & curl.exe -L --fail --max-time 600 -o $zip "https://dl.google.com/go/go$GoVersion.windows-amd64.zip"
        if ($LASTEXITCODE -ne 0) { throw "下载 Go 失败" }
    }
    New-Item -ItemType Directory -Force -Path $goRoot | Out-Null
    Expand-Archive -Path $zip -DestinationPath $goRoot -Force
}

$gopath = Join-Path $env:TEMP "cpa-build-gopath-$Version"
$env:GOROOT = Split-Path -Parent (Split-Path -Parent $goExe)
$env:GOPATH = $gopath
$env:GOMODCACHE = Join-Path $gopath 'pkg\mod'
$env:GOCACHE = Join-Path $gopath 'cache'
$env:GO111MODULE = 'on'
$env:CGO_ENABLED = '0'

# 5. 编译
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutFile) | Out-Null
Write-Host '开始编译（首次需下载 Go 依赖，约 1-3 分钟）...'
Push-Location $src
try {
    & $goExe build -trimpath -ldflags '-s -w' -o $OutFile ./cmd/server
    if ($LASTEXITCODE -ne 0) { throw "编译失败（exit $LASTEXITCODE）" }
} finally {
    Pop-Location
}

$item = Get-Item $OutFile
$hash = (Get-FileHash $OutFile -Algorithm SHA256).Hash.ToLower()
Write-Host "构建完成：$($item.FullName)  ($([Math]::Round($item.Length/1MB,1)) MB)"
Write-Host "SHA256：$hash"
Write-Host "构建工具缓存位于：$src, $goRoot, $gopath（可自行删除 %TEMP%\cpa-build-*）"
