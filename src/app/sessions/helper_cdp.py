"""通过 Android WebView DevTools 自动读取 DNF 助手编年史 URL 中的票据。

原理：助手 App 的 WebView 开启了 DevTools 远程调试，在 /proc/net/unix 里暴露
``@webview_devtools_remote_<pid>``。用 ``adb forward`` 映射到本机后，CDP 的
``/json/list`` 会给出每个页面的完整 URL。编年史 H5 URL 自带 userId/token/
uniqueRoleId/openid/access_token/uin，比「三国谋定天下」分享链接信息更全。

用户只需在 App 里打开编年史页，不需要手动复制链接、不需要 root、不需要 Hook。
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlparse

import requests

_TARGET_PATH = "/fe/dnf/calculation4.0"
_SOCKET_RE = re.compile(r"@(?:browser_)?webview_devtools_remote_(\d+)")
# 必须从 H5 URL 提取的助手三件套
_WANTED = ("userId", "token", "uniqueRoleId")
_CREDENTIAL_KEYS = {
    "userId": "helper_userId",
    "token": "helper_token",
    "uniqueRoleId": "helper_roleId",
}


class CDPUnavailable(RuntimeError):
    """adb / WebView 调试通道不可用。"""


class CDPTargetNotFound(RuntimeError):
    """WebView 里没有打开编年史 H5 页面。"""


@dataclass(frozen=True)
class CapturedPage:
    """CDP 页面列表里的一条记录（只保留需要的字段）。"""

    url: str
    title: str


@dataclass(frozen=True)
class HelperTickets:
    """从 H5 URL 解析出的凭证，以及用于账号一致性校验的 QQ 号。"""

    credentials: dict[str, str]
    uin: str
    nickname: str


def find_adb() -> str:
    """找 adb：PATH → 环境变量 → 各平台默认 SDK 路径。"""
    found = shutil.which("adb")
    if found:
        return found
    candidates = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        str(Path.home() / "Library/Android/sdk/platform-tools/adb"),  # macOS
        str(Path.home() / "Android/Sdk/platform-tools/adb"),  # Windows 默认
        "/opt/android-sdk/platform-tools/adb",
        "/usr/local/bin/adb",
        "/opt/homebrew/bin/adb",
    ]
    for base in candidates:
        if not base:
            continue
        path = Path(base) / "adb" if Path(base).is_dir() else Path(base)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    raise CDPUnavailable(
        "未找到 adb。请安装 Android SDK platform-tools，"
        "或设 ANDROID_HOME，或用 --adb 指定绝对路径"
    )


def _run_adb(*args: str, timeout: float = 15.0, adb: str | None = None) -> str:
    adb = adb or find_adb()
    try:
        proc = subprocess.run(
            [adb, *args], capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CDPUnavailable(f"adb 执行失败: {exc}") from exc
    if proc.returncode != 0:
        raise CDPUnavailable(f"adb {' '.join(args)} 失败: {proc.stderr.strip()[:200]}")
    return proc.stdout


def discover_webview_sockets(*, adb: str | None = None) -> list[str]:
    """列出设备上所有 WebView DevTools socket 名（不含 @ 前缀）。"""
    out = _run_adb("shell", "cat", "/proc/net/unix", adb=adb)
    names: list[str] = []
    for line in out.splitlines():
        match = re.search(r"@((?:browser_)?webview_devtools_remote_\d+)", line)
        if match and match.group(1) not in names:
            names.append(match.group(1))
    return names


def device_online() -> bool:
    """是否有已授权的 adb 设备。"""
    online, _ = device_status()
    return online


def device_status(*, adb: str | None = None) -> tuple[bool, str]:
    """返回 (是否在线, 诊断信息)。失败时诊断信息含 adb 路径与 devices 原始输出。"""
    try:
        adb = adb or find_adb()
        out = _run_adb("devices", adb=adb)
    except CDPUnavailable as exc:
        return False, str(exc)
    lines = [line.strip() for line in out.splitlines()[1:] if line.strip()]
    online = any(line.endswith("\tdevice") for line in lines)
    if online:
        return True, f"adb={adb}; devices={', '.join(lines)}"
    if not lines:
        return False, f"adb={adb}; devices 无输出（手机未连接或 adb server 未启动）"
    detail = "; ".join(lines)
    if any("unauthorized" in line for line in lines):
        detail += "；请在手机上点「允许 USB 调试授权」"
    return False, f"adb={adb}; devices={detail}"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def list_pages(local_port: int) -> list[CapturedPage]:
    """读取 CDP /json/list，返回页面 URL 与标题。"""
    url = f"http://127.0.0.1:{local_port}/json/list"
    try:
        resp = requests.get(url, timeout=5)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        raise CDPUnavailable(f"读取 CDP 页面列表失败: {exc}") from exc
    if not isinstance(data, list):
        raise CDPUnavailable("CDP 页面列表格式异常")
    pages: list[CapturedPage] = []
    for item in data:
        if isinstance(item, dict) and item.get("url"):
            pages.append(
                CapturedPage(url=str(item["url"]), title=str(item.get("title", "")))
            )
    return pages


def parse_h5_url(url: str) -> HelperTickets:
    """从编年史 H5 URL 解析助手三件套；不是目标页或缺参数返回空凭证。

    兼容多层 URL 编码（App 分享与复制时常见）。
    """
    empty = HelperTickets(credentials={}, uin="", nickname="")
    text = (url or "").strip()
    if not text:
        return empty

    found: dict[str, str] = {}
    for _ in range(5):
        parsed = urlparse(text)
        if _TARGET_PATH in parsed.path:
            for key, value in parse_qsl(parsed.query, keep_blank_values=False):
                if key in (*_WANTED, "uin", "toUin", "nickname") and value:
                    found.setdefault(key, unquote(value))
            if all(found.get(key) for key in _WANTED):
                credentials = {
                    _CREDENTIAL_KEYS[key]: found[key] for key in _WANTED
                }
                return HelperTickets(
                    credentials=credentials,
                    uin=found.get("uin") or found.get("toUin") or "",
                    nickname=found.get("nickname", ""),
                )
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    return empty


def capture_helper_tickets(
    *, timeout: float = 120.0, poll_interval: float = 1.0, adb: str | None = None
) -> HelperTickets:
    """等待用户在 App 里打开编年史页，自动抓取 URL 并解析凭证。

    只做只读的 adb forward，抓取后立即移除端口映射。
    timeout 内没找到目标页抛 CDPTargetNotFound。
    """
    online, diag = device_status(adb=adb)
    if not online:
        raise CDPUnavailable(f"没有已授权的 adb 设备。诊断：{diag}")
    sockets = discover_webview_sockets(adb=adb)
    if not sockets:
        raise CDPUnavailable(
            "未发现 WebView DevTools 通道，请打开 DNF 助手 App 的编年史页面后重试"
        )

    port = _free_port()
    forwarded_to: str | None = None
    deadline = time.monotonic() + timeout
    seen: dict[str, str] = {}
    last_error = ""
    try:
        while time.monotonic() < deadline:
            # socket 会随 WebView 进程重建而变化，每轮重新发现并按需换端口映射
            current = discover_webview_sockets(adb=adb)
            if not current:
                last_error = "WebView DevTools 通道消失，请保持助手 App 在前台"
                time.sleep(poll_interval)
                continue
            target = current[0]
            if target != forwarded_to:
                if forwarded_to:
                    try:
                        _run_adb("forward", "--remove", f"tcp:{port}", adb=adb)
                    except CDPUnavailable:
                        pass
                try:
                    _run_adb(
                        "forward", f"tcp:{port}", f"localabstract:{target}", adb=adb
                    )
                    forwarded_to = target
                except CDPUnavailable as exc:
                    last_error = str(exc)
                    time.sleep(poll_interval)
                    continue
            try:
                pages = list_pages(port)
            except CDPUnavailable as exc:
                last_error = str(exc)
                time.sleep(poll_interval)
                continue
            for page in pages:
                seen[page.url[:120]] = page.title
                tickets = parse_h5_url(page.url)
                if tickets.credentials:
                    return tickets
            time.sleep(poll_interval)
    finally:
        if forwarded_to:
            try:
                _run_adb("forward", "--remove", f"tcp:{port}", adb=adb)
            except CDPUnavailable:
                pass
    pages_seen = ", ".join(f"{url} ({title})" for url, title in seen.items()) or "无"
    raise CDPTargetNotFound(
        f"未在 WebView 中找到编年史页面（{_TARGET_PATH}）。"
        f"当前看到的页面：{pages_seen}。"
        + (f" 最近错误：{last_error}。" if last_error else "")
        + " 请在 DNF 助手 App 里打开「编年有礼 / 编年史」页面后重试。"
    )


def check_uin_matches(tickets: HelperTickets, expected_uin: str) -> None:
    """校验抓到的 H5 票据属于目标账号，防止多账号串号。"""
    if not expected_uin or not tickets.uin:
        return
    from app.http.tencent import qq_number

    if qq_number(tickets.uin) != qq_number(expected_uin):
        raise ValueError(
            f"抓到的助手票据属于 QQ {tickets.uin}，与账号的 {expected_uin} 不一致，"
            "请切换到对应账号后再抓取"
        )
