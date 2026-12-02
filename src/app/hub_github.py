"""GitHub / raw.githubusercontent.com 的真实网络实现。

与 ``app.hub`` 的解耦：核心逻辑只接收可注入的 fetch 函数，这里提供基于 requests 的实现。
"""

from __future__ import annotations

from typing import Any

import requests

from app.hub import HubError


def fetch_text(url: str, *, token: str = "", timeout: float = 20.0) -> str:
    headers = {"User-Agent": "activate-helper-hub/1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = requests.get(url, headers=headers, timeout=timeout)
    response.raise_for_status()
    return response.text


def fetch_json(url: str, *, token: str = "", timeout: float = 20.0) -> Any:
    headers = {
        "User-Agent": "activate-helper-hub/1",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = requests.get(url, headers=headers, timeout=timeout)
    if response.status_code == 404:
        raise HubError("文件不存在")
    response.raise_for_status()
    return response.json()


def put_json(
    url: str,
    body: dict[str, Any],
    *,
    token: str = "",
    timeout: float = 20.0,
) -> Any:
    if not token:
        raise HubError("推送需要 token（contents:write 权限）")
    headers = {
        "User-Agent": "activate-helper-hub/1",
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
    }
    response = requests.put(url, headers=headers, json=body, timeout=timeout)
    response.raise_for_status()
    return response.json()
