#!/usr/bin/env python3
"""从本机 Antigravity CLI 1.6.x 中提取 unified OAuth client，并验证它与当前登录态的 refresh_token 匹配。

Windows 下读取凭据管理器 `gemini:antigravity-unified` 的 refresh_token（也可用 --refresh-token
或环境变量 AGY_REFRESH_TOKEN 提供）；扫描 agy 可执行文件中的 client_id 与 GOCSPX-* secret，
逐一调用 Google token 端点尝试刷新，返回 200 的那一组就是 Antigravity CLI 1.6.x 的 unified client。
结果写入 local/agy-oauth-client.json（已 gitignore），供 build-cliproxyapi.ps1 与 import-agy-auth.py 使用。

仅使用 Python 标准库；依赖环境变量 HTTPS_PROXY（如需代理）。
用法：
    python extract-agy-oauth-client.py
    python extract-agy-oauth-client.py --agy-exe "C:/path/to/agy.exe" --out local/agy-oauth-client.json
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TARGET = "gemini:antigravity-unified"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
CLIENT_ID_RE = re.compile(rb"[0-9]{6,}-[a-z0-9]{8,}\.apps\.googleusercontent\.com")
CLIENT_SECRET_RE = re.compile(rb"GOCSPX-[A-Za-z0-9_\-]{28}")


class CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wt.DWORD),
        ("Type", wt.DWORD),
        ("TargetName", wt.LPWSTR),
        ("Comment", wt.LPWSTR),
        ("LastWritten", wt.FILETIME),
        ("CredentialBlobSize", wt.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wt.DWORD),
        ("AttributeCount", wt.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wt.LPWSTR),
        ("UserName", wt.LPWSTR),
    ]


def read_credential(target: str) -> str:
    if os.name != "nt":
        raise RuntimeError("读取 Windows 凭据管理器仅在 Windows 上可用；请用 --refresh-token 或 AGY_REFRESH_TOKEN")
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.CredReadW.restype = wt.BOOL
    advapi32.CredFree.argtypes = [ctypes.c_void_p]
    ptr = ctypes.c_void_p()
    if not advapi32.CredReadW(target, 1, 0, ctypes.byref(ptr)):
        raise RuntimeError(f"CredRead {target} 失败（错误码 {ctypes.get_last_error()}）；请先执行 agy login")
    try:
        cred = ctypes.cast(ptr, ctypes.POINTER(CREDENTIALW)).contents
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        return blob.decode("utf-8")
    finally:
        advapi32.CredFree(ptr)


def get_refresh_token(cli_token: str | None) -> str:
    if cli_token:
        return cli_token.strip()
    env_token = (os.environ.get("AGY_REFRESH_TOKEN") or "").strip()
    if env_token:
        return env_token
    cred = json.loads(read_credential(TARGET))
    rt = ((cred.get("token") or {}).get("refresh_token") or "").strip()
    if not rt:
        raise RuntimeError(f"凭据 {TARGET} 中没有 refresh_token；请先执行 agy login")
    return rt


def default_agy_exe() -> Path:
    local = os.environ.get("LOCALAPPDATA") or ""
    candidates = [
        Path(local) / "Microsoft" / "WinGet" / "Links" / "agy.exe",
        Path(local) / "agy" / "bin" / "agy.exe",
    ]
    for p in candidates:
        if p.is_file():
            return p
    for d in os.environ.get("PATH", "").split(os.pathsep):
        p = Path(d) / "agy.exe"
        if p.is_file():
            return p
    return candidates[0]


def extract_candidates(agy_exe: Path) -> tuple[list[str], list[str]]:
    data = agy_exe.read_bytes()
    ids: list[str] = []
    for m in CLIENT_ID_RE.finditer(data):
        s = m.group(0).decode("ascii")
        if s not in ids:
            ids.append(s)
    secrets: list[str] = []
    for m in CLIENT_SECRET_RE.finditer(data):
        s = m.group(0).decode("ascii")
        if s not in secrets:
            secrets.append(s)
    return ids, secrets


def try_pair(client_id: str, client_secret: str, refresh_token: str, timeout: int) -> tuple[int, dict]:
    body = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
    ).encode("ascii")
    req = urllib.request.Request(
        TOKEN_ENDPOINT,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "antigravity-cli-oauth-client-extractor",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            payload = json.loads(raw) if raw else {}
        except Exception:
            payload = {}
        return e.code, payload


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agy-exe", default=str(default_agy_exe()), help="Antigravity CLI 1.6.x 可执行文件路径")
    ap.add_argument("--out", default=str(ROOT / "local" / "agy-oauth-client.json"), help="输出 JSON 路径")
    ap.add_argument("--refresh-token", default=None, help="直接提供 refresh_token（默认读 Windows 凭据管理器）")
    ap.add_argument("--timeout", type=int, default=20, help="单次 token 请求超时秒数")
    args = ap.parse_args()

    agy_exe = Path(args.agy_exe)
    if not agy_exe.is_file():
        print(f"未找到 agy：{agy_exe}；请用 --agy-exe 指定 Antigravity CLI 1.6.x 路径", file=sys.stderr)
        return 2
    refresh_token = get_refresh_token(args.refresh_token)
    ids, secrets = extract_candidates(agy_exe)
    print(f"from {agy_exe}: {len(ids)} 个 client_id 候选, {len(secrets)} 个 secret 候选")
    if not ids or not secrets:
        print("未在 agy 中找到 OAuth client 候选", file=sys.stderr)
        return 3

    https_proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    if https_proxy:
        print("使用代理：HTTPS_PROXY")

    for client_id in ids:
        for secret in secrets:
            try:
                status, payload = try_pair(client_id, secret, refresh_token, args.timeout)
            except Exception as e:
                print(f"  {client_id[:20]}... + {secret[:10]}... -> 请求异常: {e}")
                continue
            if status == 200 and payload.get("access_token"):
                out = Path(args.out)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(
                    json.dumps({"client_id": client_id, "client_secret": secret}, indent=2) + "\n",
                    encoding="utf-8",
                )
                prefix = client_id.split("-", 1)[0][:20]
                print(f"匹配成功：client_id={prefix}...，secret 长度={len(secret)}；已写入 {out}")
                print("该文件包含 OAuth client 凭据，已加入 .gitignore，请勿提交或分享。")
                return 0
            print(f"  {client_id[:20]}... + {secret[:10]}... -> HTTP {status} {payload.get('error', '')}")
    print("没有匹配的 client 组合；refresh_token 可能已失效，请重新执行 agy login 后再试。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
