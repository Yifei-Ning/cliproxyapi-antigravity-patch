#!/usr/bin/env python3
"""从 Windows 凭据管理器里的 Antigravity CLI 1.6.x 登录态导入/刷新 CLIProxyAPI 凭据。

读取目标 `gemini:antigravity-unified`（agy 1.6.1 登录后写入），用 Antigravity CLI 1.6.1
的 unified OAuth client（可用环境变量 AGY_OAUTH_CLIENT_ID / AGY_OAUTH_CLIENT_SECRET 覆盖）刷新 access_token，
并写入 <auth-dir>/antigravity-<email>.json，
带上 v1internal 直连所需的 project_id / user_agent / aicode_scope_granted。

需要 Python 3.10+ 与 httpx（`python -m pip install httpx`）。
OAuth client 凭据按以下顺序获取：环境变量 AGY_OAUTH_CLIENT_ID / AGY_OAUTH_CLIENT_SECRET →
local/agy-oauth-client.json → 自动运行 extract-agy-oauth-client.py 从本机 agy 1.6.x 提取。

用法：
    python import-agy-auth.py
重新登录 agy 后（`agy login`）执行一次；CLIProxyAPI 会自动热加载。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
AUTH_DIR = ROOT / "auths"
CONFIG = ROOT / "config.yaml"

SCOPES = " ".join([
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/cclog",
    "https://www.googleapis.com/auth/experimentsandconfigs",
    "https://www.googleapis.com/auth/aicode",
])
PROJECT_ID = "aicode-consumers"
USER_AGENT = "antigravity/cli/1.6.1 (aidev_client; os_type=windows; arch=amd64; cl=1048171266; auth_method=consumer)"
TARGET = "gemini:antigravity-unified"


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
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.CredReadW.restype = wt.BOOL
    advapi32.CredFree.argtypes = [ctypes.c_void_p]
    ptr = ctypes.c_void_p()
    if not advapi32.CredReadW(target, 1, 0, ctypes.byref(ptr)):
        raise RuntimeError(f"CredRead {target} 失败: {ctypes.get_last_error()}")
    try:
        cred = ctypes.cast(ptr, ctypes.POINTER(CREDENTIALW)).contents
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        return blob.decode("utf-8")
    finally:
        advapi32.CredFree(ptr)


def config_proxy_and_authdir() -> tuple[str | None, Path]:
    proxy = None
    auth_dir = AUTH_DIR
    if CONFIG.exists():
        text = CONFIG.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'^\s*proxy-url:\s*"([^"]+)"', text, re.M)
        if m:
            proxy = m.group(1).strip() or None
        m = re.search(r'^\s*auth-dir:\s*"([^"]+)"', text, re.M)
        if m:
            auth_dir = Path(m.group(1).strip())
    return proxy, auth_dir



def load_oauth_client() -> tuple[str, str]:
    """按 环境变量 → local/agy-oauth-client.json → 自动提取 的顺序加载 agy 1.6.x unified OAuth client。"""
    cid = (os.environ.get("AGY_OAUTH_CLIENT_ID") or "").strip()
    sec = (os.environ.get("AGY_OAUTH_CLIENT_SECRET") or "").strip()
    if cid and sec:
        return cid, sec
    local_file = ROOT / "local" / "agy-oauth-client.json"
    if not local_file.exists():
        print("未找到 local/agy-oauth-client.json，自动从本机 agy 1.6.x 提取 OAuth client ...")
        import subprocess
        rc = subprocess.call([sys.executable, str(ROOT / "extract-agy-oauth-client.py"), "--out", str(local_file)])
        if rc != 0:
            raise RuntimeError("提取 OAuth client 失败；可手动设置 AGY_OAUTH_CLIENT_ID / AGY_OAUTH_CLIENT_SECRET")
    data = json.loads(local_file.read_text(encoding="utf-8"))
    return data["client_id"], data["client_secret"]


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    raw = read_credential(TARGET)
    cred = json.loads(raw)
    token = cred.get("token") or {}
    refresh_token = (token.get("refresh_token") or "").strip()
    email_hint = (cred.get("id_token_email") or "").strip()
    if not refresh_token:
        print("凭据里没有 refresh_token；请先执行 agy login 登录 Antigravity CLI 1.6.1。", file=sys.stderr)
        return 1

    client_id, client_secret = load_oauth_client()
    proxy, auth_dir = config_proxy_and_authdir()
    proxy = proxy or os.environ.get("HTTPS_PROXY")
    with httpx.Client(timeout=60, proxy=proxy, trust_env=False) as client:
        resp = client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "scope": SCOPES,
            },
        )
        if resp.status_code != 200:
            body = resp.json() if resp.content else {}
            print(f"刷新失败 HTTP {resp.status_code}: {body.get('error')} {str(body.get('error_description'))[:160]}", file=sys.stderr)
            return 1
        tok = resp.json()
        access_token = tok.get("access_token", "")
        if not access_token:
            print("刷新响应缺少 access_token", file=sys.stderr)
            return 1
        scope = tok.get("scope") or ""
        expires_in = int(tok.get("expires_in") or 3599)
        if tok.get("refresh_token"):
            refresh_token = tok["refresh_token"]

        userinfo = client.get(
            "https://www.googleapis.com/oauth2/v2/userinfo?alt=json",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        email = (userinfo.json().get("email") if userinfo.status_code == 200 else "") or email_hint or "antigravity"

    now = dt.datetime.now().astimezone()
    expired = (now + dt.timedelta(seconds=expires_in - 30)).isoformat(timespec="seconds")
    record = {
        "type": "antigravity",
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_in": expires_in,
        "timestamp": int(now.timestamp() * 1000),
        "expired": expired,
        "email": email,
        "project_id": PROJECT_ID,
        "user_agent": USER_AGENT,
        "scope": scope,
        "aicode_scope_granted": "https://www.googleapis.com/auth/aicode" in scope,
        "disabled": False,
    }
    # 与 CLIProxyAPI 的 CredentialFileName 规则一致：@ 和 . 都替换为下划线，避免生成重复凭据文件
    safe_email = re.sub(r"[^A-Za-z0-9_-]", "_", email)
    auth_dir.mkdir(parents=True, exist_ok=True)
    out = auth_dir / f"antigravity-{safe_email}.json"
    tmp = out.with_suffix(".json.tmpwrite")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    os.replace(tmp, out)
    print(f"已写入 {out}  (email={email}, expires={expired}, aicode_scope={'auth/aicode' in scope})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
