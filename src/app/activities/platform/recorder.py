"""带登录态的无头浏览器录制（实验）：给平台向导与 MCP 工具共用。

按平台连接器决定登录态注入方式：

- ``zangyi``（DNF 助手藏易/分享页）：页面前端从 URL 参数读取
  ``token / userId / uin`` 与角色信息；这里用账号已保存的助手凭证与道聚城
  绑定角色拼出「带登录态」的活动链接，页面就会带着 ``Clsq-Verify`` 真实调用接口。
- 其它平台：把本地保存的 QQ 登录 Cookie 注入浏览器上下文，尽量复用网页登录态。

只负责打开页面、按需点击、录 HAR；不解析、不改账号数据。调用方用完 HAR 后
应交给 ``platform.har`` 与 ``platform.wizard`` 处理。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.activities.platform.connectors import Connector, detect

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass
class RecordingResult:
    har_path: str
    page_url: str
    final_url: str
    title: str
    clicks: list[dict[str, Any]] = field(default_factory=list)


def strip_query(url: str) -> str:
    """去掉 URL 查询串，避免把 token 等登录参数带进日志/返回值。"""
    parts = urlsplit(url or "")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _cookies_from_ctx(ctx: Any) -> dict[str, str]:
    raw = getattr(ctx, "cookies", "") or ""
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    try:
        loaded = json.loads(str(raw))
    except (TypeError, ValueError):
        return {}
    if not isinstance(loaded, dict):
        return {}
    return {str(k): str(v) for k, v in loaded.items() if v}


def _resolve_role(ctx: Any) -> Any | None:
    from app.activities.ide import IdeClient
    from app.services.role_binding import RoleBindingService

    probe = IdeClient(
        http=ctx.http,
        activity_id="",
        act_url="",
        uin=ctx.uin,
        skey=ctx.skey,
        device_id=ctx.device_id or "activity-recorder",
        details=[],
    )
    try:
        return RoleBindingService(ctx, probe).resolve_role()
    except Exception:  # noqa: BLE001  角色解析失败时降级为只读录制
        return None


def build_login_url(url: str, connector: Connector, ctx: Any) -> str:
    """给藏易类页面拼出带登录态参数的链接；其它平台原样返回。"""
    if connector.name != "zangyi":
        return url
    creds = ctx.credentials
    user_id = str(creds.get("helper_userId", "")).strip()
    token = str(creds.get("helper_token", "")).strip()
    if not (user_id and token):
        return url
    extra: dict[str, str] = {
        "token": token,
        "userId": user_id,
        "uin": str(ctx.uin),
    }
    role = _resolve_role(ctx)
    if role is not None:
        extra.update(
            {
                "areaId": str(role.service_id),
                "serverId": str(role.service_id),
                "originalRoleId": str(role.role_id),
                "serverName": str(role.service_name),
                "roleName": str(role.role_name),
            }
        )
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.update(extra)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _click_first(page: Any, text: str) -> dict[str, Any]:
    selectors = [
        page.get_by_role("button", name=re.compile(rf"^{re.escape(text)}$")),
        page.get_by_role("button", name=text),
        page.get_by_text(text, exact=True),
    ]
    seen = 0
    for locator in selectors:
        try:
            count = locator.count()
        except Exception:  # noqa: BLE001
            continue
        for index in range(count):
            element = locator.nth(index)
            try:
                if not element.is_visible() or not element.is_enabled():
                    continue
                element.click(timeout=4000)
                return {"text": text, "clicked": True}
            except Exception:  # noqa: BLE001  尝试下一个候选
                seen += 1
                continue
    return {"text": text, "clicked": False, "reason": f"未找到可点击元素（尝试 {seen} 次）"}


def record_page_har(
    url: str,
    *,
    ctx: Any,
    out_path: str | Path,
    click_texts: list[str] | tuple[str, ...] = (),
    wait_seconds: float = 6.0,
    headless: bool = True,
    cookie_credentials: list[str] | tuple[str, ...] = (),
    cookie_domain: str = "",
) -> RecordingResult:
    """打开页面录制 HAR；``ctx`` 为已构建的 ActivityContext，调用方负责关闭。

    ``cookie_credentials`` 可指定账号扩展凭证里的 Cookie 字段（如 ``colg_cookie``），
    用于页面需要独立站点 Cookie 的场景；``cookie_domain`` 显式指定其归属域
    （缺省按目标主机后两段推导）。
    """
    from app import playwright_runtime

    playwright_runtime.ensure_importable()
    from playwright.sync_api import sync_playwright

    from app.activities.browser_client import (
        browser_cookies_from_credentials,
        cookie_domain_for,
    )
    from app.sessions.browser import _launch_target, launch_headless

    connector = detect(url)
    defaults = connector.request_defaults.get("headers") if connector.request_defaults else {}
    ua = str((defaults or {}).get("User-Agent") or _DEFAULT_UA)
    mobile = "Mobile" in ua or connector.name == "zangyi"
    target_url = build_login_url(url, connector, ctx)
    cookies = _cookies_from_ctx(ctx)
    creds = getattr(ctx, "credentials", {}) or {}
    extra_cookies = browser_cookies_from_credentials(creds, list(cookie_credentials or []))
    parts = urlsplit(target_url)
    host = parts.hostname or ""
    base_cookie_domain = ".qq.com" if host.endswith("qq.com") else ("." + host if host else "")
    ws_domain = "." + host if host else ""
    extra_domain = cookie_domain_for(target_url, cookie_domain)

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    clicks: list[dict[str, Any]] = []
    with sync_playwright() as pw:
        if headless:
            browser = launch_headless(pw)
        else:
            browser = pw.chromium.launch(headless=False, **_launch_target(pw, headless=False))
        context = browser.new_context(
            record_har_path=str(out),
            record_har_content="embed",
            user_agent=ua,
            viewport={"width": 420, "height": 900} if mobile else {"width": 1280, "height": 900},
            is_mobile=mobile,
        )
        contexts: list[dict[str, Any]] = []
        if connector.name != "zangyi" and base_cookie_domain:
            for name, value in cookies.items():
                contexts.append(
                    {"name": name, "value": value, "domain": base_cookie_domain, "path": "/"}
                )
            # 页面与页面发起的接口不同站点时，再补一份到目标主机域
            if ws_domain and ws_domain != base_cookie_domain:
                for name, value in cookies.items():
                    contexts.append(
                        {"name": name, "value": value, "domain": ws_domain, "path": "/"}
                    )
        if connector.name != "zangyi" and extra_cookies:
            # 账号扩展凭证里的站点 Cookie（如 colg_cookie）注入到其归属域
            for item in extra_cookies:
                contexts.append(
                    {
                        "name": item["name"],
                        "value": item["value"],
                        "domain": extra_domain,
                        "path": "/",
                    }
                )
        if contexts:
            try:
                context.add_cookies(contexts)
            except Exception:  # noqa: BLE001  个别非法 Cookie 不影响主流程
                for item in contexts:
                    try:
                        context.add_cookies([item])
                    except Exception:  # noqa: BLE001
                        continue
        page = context.new_page()
        page.goto(target_url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(int(wait_seconds * 1000))
        for text in click_texts or ():
            result = _click_first(page, str(text))
            clicks.append(result)
            if result.get("clicked"):
                page.wait_for_timeout(2800)
        title = page.title()
        final_url = strip_query(page.url)
        context.close()
        browser.close()
    return RecordingResult(
        har_path=str(out),
        page_url=strip_query(url),
        final_url=final_url,
        title=title,
        clicks=clicks,
    )
