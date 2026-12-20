#!/usr/bin/env python3
"""把本地 Antigravity CLI 1.6.x 适配补丁应用到 CLIProxyAPI v8.1.32 源码。

包含 4 处修改：
  1) internal/auth/antigravity/constants.go：ClientID / ClientSecret 换成 Antigravity CLI 1.6.x unified client
  2) internal/api/handlers/management/api_tools.go：同上（管理接口用的 OAuth 常量）
  3) internal/runtime/executor/antigravity_executor_request.go：推理请求加 X-Aicode-Account-Track: consumer
  4) sdk/auth/antigravity_models.go：模型目录探测请求加 X-Aicode-Account-Track: consumer

OAuth client 凭据从 --client-id / --client-secret 或环境变量 CPA_PATCH_CLIENT_ID /
CPA_PATCH_CLIENT_SECRET 读取（默认值由 build-cliproxyapi.ps1 从本机 agy 提取后传入），
仓库中不保存任何真实 client secret。

用法：
    python apply_local_patch.py --src C:/path/to/CLIProxyAPI
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path


def replace_once(text: str, pattern: str, repl: str, label: str, flags: int = 0) -> str:
    new, count = re.subn(pattern, repl, text, count=1, flags=flags)
    if count != 1:
        raise RuntimeError(f"{label}: 期望匹配 1 次，实际 {count} 次（上游源码版本可能已变化）")
    return new


def replace_exact(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"{label}: 期望匹配 1 次，实际 {count} 次（上游源码版本可能已变化）")
    return text.replace(old, new, 1)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", required=True, help="CLIProxyAPI 源码根目录")
    ap.add_argument("--client-id", default=os.environ.get("CPA_PATCH_CLIENT_ID", ""))
    ap.add_argument("--client-secret", default=os.environ.get("CPA_PATCH_CLIENT_SECRET", ""))
    args = ap.parse_args()

    if not args.client_id or not args.client_secret:
        print("缺少 OAuth client 凭据：请传 --client-id/--client-secret 或设置 CPA_PATCH_CLIENT_ID/CPA_PATCH_CLIENT_SECRET", file=sys.stderr)
        return 2

    cid_esc = args.client_id.replace("\\", "\\\\").replace('"', '\\"')
    sec_esc = args.client_secret.replace("\\", "\\\\").replace('"', '\\"')
    src = Path(args.src)
    edited: list[str] = []

    def edit(rel: str, fn) -> None:
        p = src / rel
        if not p.is_file():
            raise RuntimeError(f"未找到源码文件：{p}")
        text = p.read_text(encoding="utf-8")
        new_text = fn(text)
        p.write_text(new_text, encoding="utf-8", newline="\n")
        edited.append(rel)

    # 1) internal/auth/antigravity/constants.go
    def patch_constants(text: str) -> str:
        text = replace_once(
            text,
            r'(?m)^(\s*ClientID\s*=\s*)"[^"]*"',
            lambda m: m.group(1) + f'"{cid_esc}"',
            "constants.go ClientID",
        )
        text = replace_once(
            text,
            r'(?m)^(\s*ClientSecret\s*=\s*)"[^"]*"',
            lambda m: m.group(1) + f'"{sec_esc}"',
            "constants.go ClientSecret",
        )
        return text

    edit("internal/auth/antigravity/constants.go", patch_constants)

    # 2) internal/api/handlers/management/api_tools.go
    def patch_api_tools(text: str) -> str:
        text = replace_once(
            text,
            r'(?m)^(\s*antigravityOAuthClientID\s*=\s*)"[^"]*"',
            lambda m: m.group(1) + f'"{cid_esc}"',
            "api_tools.go antigravityOAuthClientID",
        )
        text = replace_once(
            text,
            r'(?m)^(\s*antigravityOAuthClientSecret\s*=\s*)"[^"]*"',
            lambda m: m.group(1) + f'"{sec_esc}"',
            "api_tools.go antigravityOAuthClientSecret",
        )
        return text

    edit("internal/api/handlers/management/api_tools.go", patch_api_tools)

    # 3) internal/runtime/executor/antigravity_executor_request.go
    def patch_request(text: str) -> str:
        old = '\thttpReq.Header.Set("User-Agent", resolveUserAgent(auth, e.cfg))\n'
        new = (
            old
            + '\t// Local patch: mirror agy 1.6.x consumer traffic so v1internal authorizes the caller.\n'
            + '\thttpReq.Header.Set("X-Aicode-Account-Track", "consumer")\n'
        )
        return replace_exact(text, old, new, "antigravity_executor_request.go header")

    edit("internal/runtime/executor/antigravity_executor_request.go", patch_request)

    # 4) sdk/auth/antigravity_models.go
    def patch_probe(text: str) -> str:
        old = (
            '\tprobe := AntigravityCloudCodeProbeRequest{AccessToken: req.AccessToken, ProjectID: req.ProjectID, UserAgent: req.UserAgent}\n'
            '\treturn probe.NewRequest(ctx, AntigravityModelsPath, baseURL+AntigravityModelsPath)\n'
        )
        new = (
            '\tprobe := AntigravityCloudCodeProbeRequest{AccessToken: req.AccessToken, ProjectID: req.ProjectID, UserAgent: req.UserAgent}\n'
            '\thttpReq, errReq := probe.NewRequest(ctx, AntigravityModelsPath, baseURL+AntigravityModelsPath)\n'
            '\tif errReq != nil {\n'
            '\t\treturn nil, errReq\n'
            '\t}\n'
            '\t// Local patch: consumer track header returns the AICode consumer catalog (helium/orchestrator).\n'
            '\thttpReq.Header.Set("X-Aicode-Account-Track", "consumer")\n'
            '\treturn httpReq, nil\n'
        )
        return replace_exact(text, old, new, "antigravity_models.go probe")

    edit("sdk/auth/antigravity_models.go", patch_probe)

    print("已应用 4 个文件的本地补丁：")
    for rel in edited:
        print("  -", rel)
    print(f"OAuth client_id 前缀：{args.client_id.split('-', 1)[0][:20]}...  secret 长度：{len(args.client_secret)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
