# CLIProxyAPI Antigravity CLI 1.6.x 补丁

让 [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) v8.1.32 直接复用 **Antigravity CLI 1.6.x（`agy`）** 的登录态，通过 Google Cloud Code `v1internal` 原生接口暴露 OpenAI Responses / Chat Completions / Anthropic Messages，支持原生 function calling、返回 `usage`、可并发，不再受 `agy` 单进程模式的 190KB 截断限制。

> **原创性说明**：本项目不是从零重写。核心程序 [CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI) 是 `router-for-me` 的 MIT 开源项目；本仓库只包含针对 Antigravity CLI 1.6.1 的**原创适配补丁**（4 个文件，+13/-5 行）、凭据导入脚本、构建脚本与文档。仓库保留上游 MIT 版权声明，不代表 Google、Antigravity 或 CLIProxyAPI 官方。

## 补丁内容

| 修改 | 文件 | 原因 |
|---|---|---|
| OAuth client 改为 Antigravity CLI 1.6.1 unified 客户端 | `internal/auth/antigravity/constants.go`、`internal/api/handlers/management/api_tools.go` | `agy` 1.6.x 的 refresh_token 绑定到该 OAuth client；用原版旧 client 会报 `401 unauthorized_client` |
| 推理请求加 `X-Aicode-Account-Track: consumer` | `internal/runtime/executor/antigravity_executor_request.go` | 缺此请求头时 `daily-cloudcode-pa.googleapis.com/v1internal:streamGenerateContent` 返回 `403 PERMISSION_DENIED: The caller does not have permission` |
| 模型目录探测请求加 `X-Aicode-Account-Track: consumer` | `sdk/auth/antigravity_models.go` | 带此头才会返回 AICode 消费级目录（含 `gemini-helium-*`、`gemini-pro-orchestrator-*`、`gemini-4-hydrogen-xhigh` 等 40 个上游模型；否则只有 38 个旧目录） |

另外通过**凭据文件元数据**补齐（无需改代码）：

- `"project_id": "aicode-consumers"`：Antigravity CLI 1.6.1 实际发到上游的 `project`（不是本地占位符 `default-cli-project`，CLIProxyAPI 会拒绝/跳过本地占位符上送）。
- `"user_agent": "antigravity/cli/1.6.1 (aidev_client; os_type=windows; arch=amd64; cl=1048171266; auth_method=consumer)"`：与 `agy` 1.6.1 真实 UA 一致。
- `"aicode_scope_granted": true`，`scope` 含 `https://www.googleapis.com/auth/aicode`。
- 配置 `oauth.providers.antigravity.aicode-endpoint-mode: "v1internal"`。

> 上述协议细节来自对 Antigravity CLI 1.6.1 实际网络请求的对照分析（mitmproxy），只针对该版本验证；Google 或 Antigravity 更新协议后可能需要调整。

## 仓库结构

```text
patches/apply_local_patch.py              把 4 个文件的本地补丁应用到 CLIProxyAPI v8.1.32 源码（OAuth client 由外部传入）
extract-agy-oauth-client.py               从本机 agy 1.6.x 提取并验证 unified OAuth client → local/agy-oauth-client.json（已 gitignore）
build-cliproxyapi.ps1                     克隆上游 tag → 应用补丁 → 下载 Go 1.26.10 → 编译
import-agy-auth.py                        Windows：从凭据管理器导入/刷新 agy 1.6.x 登录态
examples/config.yaml                      配置模板（占位符，无真实密钥）
examples/antigravity-auth.example.json    凭据文件结构示例（占位符）

> 仓库**不保存任何真实 OAuth client secret**：`extract-agy-oauth-client.py` 会从本机安装的 `agy.exe` 中提取候选 client_id / secret，并用你的 refresh_token 逐一验证，把匹配结果写入已忽略的 `local/agy-oauth-client.json`；也可以用环境变量 `AGY_OAUTH_CLIENT_ID` / `AGY_OAUTH_CLIENT_SECRET` 手动提供。
```

## 已验证环境与结果

- Windows 11、Antigravity CLI **1.6.1**（WinGet 版）、CLIProxyAPI **v8.1.32**（commit `bdfbde680`）、Google AI Pro 消费级账号。
- `/v1/models` 返回 **46 个**模型（上游 40 个 + 合成的无后缀 Gemini 基础名 + 1 个兼容别名）：`gemini-4-neon-{low,medium,high,xhigh}`、`gemini-4-carbon-{low,medium,high}`、`gemini-4-hydrogen-*`、`gemini-4-argon-*`、`gemini-helium-*`、`gemini-pro-orchestrator-neon` / `gemini-pro-orchestrator-g1-pro`（兼容别名 `gemini-pro-orchestrator`）、`gemini-3.8-flash` 系列、`claude-opus-5-5-{low,medium,high}`、`claude-sonnet-5-5-{low,medium,high}` 等。
- 实测（2026-12-20）：
  - `gemini-4-carbon-high` Responses 流式：200，约 4.2s，返回 `usage`（输入 40 / 输出 110 / reasoning 108）。
  - `claude-opus-5-5-high`：200，约 2.9s，返回 `usage`。
  - 工具往返（扁平 `tools` → `function_call` → `function_call_output` → 最终回答）：Gemini 与 Claude 均正确完成。
  - 55 个工具的 Responses 请求：200，约 4.4s。
  - 4 路并发：全部 200，总墙钟约 4.5s（无串行锁）。
  - 228,831 字符（约 48,455 input tokens）请求末尾暗号正确返回，无截断。
  - 空闲 15 秒后复用同一 TCP 连接仍 200。
  - 强制 token 过期后 CLIProxyAPI 自动用 unified client 刷新成功，`project_id`/`user_agent` 元数据保留。

## 使用方法

### 1. 构建补丁版

需要 PowerShell 7、`git`、`curl`、Python 3.10+；脚本会自动下载 Go 1.26.10 并拉取 CLIProxyAPI `v8.1.32` 源码：

```powershell
pwsh -File .\build-cliproxyapi.ps1
# 产物：dist\cli-proxy-api-patched.exe
```

首次运行会调用 `extract-agy-oauth-client.py` 从本机 Antigravity CLI 1.6.x（`agy.exe`）提取 unified OAuth client 并用当前登录态验证，结果缓存在 `local/agy-oauth-client.json`；也可以预先设置环境变量 `AGY_OAUTH_CLIENT_ID` / `AGY_OAUTH_CLIENT_SECRET`，或传 `-ClientId` / `-ClientSecret` / `-AgyExe`。
可选参数：`-Version v8.1.32 -GoVersion 1.26.10 -OutFile .\dist\cli-proxy-api-patched.exe`。
首次编译需下载 Go 工具链和 Go 模块，约 1–3 分钟（视网络而定）；请确保能访问 GitHub、dl.google.com 与 Go 模块代理。

### 2. 准备配置

```powershell
Copy-Item .\examples\config.yaml .\config.yaml
# 编辑 config.yaml：
#   access.api-keys        → 你自己的随机 API Key
#   oauth.auth-dir         → 本机绝对路径，例如 C:/cliproxyapi/auths
#   requests.proxy-url     → 可为空；需要代理时填 http://127.0.0.1:7890 等
```

### 3. 导入 agy 1.6.x 登录态

先在 Windows 上安装并登录 Antigravity CLI 1.6.x（`agy login`）。脚本会读取 Windows 凭据管理器里的 `gemini:antigravity-unified`，刷新 token，并写入 `auths/antigravity-<email>.json`：

```powershell
python -m pip install httpx
python .\import-agy-auth.py
```

- OAuth client 按 环境变量 `AGY_OAUTH_CLIENT_ID` / `AGY_OAUTH_CLIENT_SECRET` → `local/agy-oauth-client.json` → 自动运行 `extract-agy-oauth-client.py` 提取 的顺序获取。
- 重新 `agy login` 或 token 失效后重新执行一次即可；CLIProxyAPI 运行中会热加载凭据。
- 非 Windows 环境可手动按 `examples/antigravity-auth.example.json` 生成凭据文件。

### 4. 启动并验证

```powershell
.\dist\cli-proxy-api-patched.exe -config .\config.yaml

# 验证
$key = "<你的 API Key>"
(Invoke-RestMethod http://127.0.0.1:8317/v1/models -Headers @{Authorization="Bearer $key"}).data.id
Invoke-WebRequest http://127.0.0.1:8317/healthz -UseBasicParsing
```

端点为 `/v1/responses`、`/v1/chat/completions`、`/v1/messages`、`/v1/models`，鉴权 `Authorization: Bearer <API Key>`。
使用 Eta 等 OpenAI Responses 客户端时：Base URL 填 `http://<主机>:<端口>/v1`，API Key 填同一把，刷新模型目录。

## 注意

- 本仓库**不包含任何真实账号、token、API Key、代理口令或配置文件**；请勿把 `config.yaml`、`auths/` 提交到公开仓库（已加入 `.gitignore`）。
- 仓库不保存任何 OAuth client secret：构建/导入时由 `extract-agy-oauth-client.py` 从本机安装的 Antigravity CLI 1.6.x 中提取并用 refresh_token 验证，结果写入 `local/agy-oauth-client.json`（已 gitignore）；也可用环境变量 `AGY_OAUTH_CLIENT_ID` / `AGY_OAUTH_CLIENT_SECRET` 手动提供。这些凭据来自 Antigravity CLI 1.6.x 客户端本体，仅用于协议兼容。
- 仅针对 CLIProxyAPI v8.1.32 与 Antigravity CLI 1.6.1 验证。上游协议变更或 CLIProxyAPI 升级后，补丁可能需要按新源码上下文调整。
- 请求仍受对应 Google 账号的配额与 Google 的服务条款约束；请自行评估使用方式并自担风险。

## License

MIT。本仓库的补丁与脚本基于 [router-for-me/CLIProxyAPI](https://github.com/router-for-me/CLIProxyAPI)（MIT），保留其版权声明：

- Copyright (c) 2025-2005.9 Luis Pater
- Copyright (c) 2025.9-present Router-For.ME
- Modifications Copyright (c) 2026 Yifei-Ning
