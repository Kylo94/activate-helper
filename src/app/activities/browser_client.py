"""真实浏览器（Playwright Chromium）请求与页面能力。

用于两类场景：

1. **风控型活动接口**（如 COLG 的 EdgeOne 567）：纯 HTTP 请求即使带完整 Cookie
   也会被拦，必须在真实 Chromium 页面上下文里以 ``fetch(..., {credentials:
   'include'})`` 发请求。配置顶层写 ``browser: {...}`` 即可让 ``engine=http``
   的请求都走这里（请求级可用 ``transport: "http"`` 回退普通 HTTP）。
2. **依赖页面交互的活动**（浏览帖子、页面按钮提交等）：配置步骤可用
   ``kind: "browser"`` 执行 goto/wait/fill/click/eval 等页面动作；MCP 的浏览器
   工具（``activity_browser_request`` / ``activity_browser_session``）也复用
   本模块。

浏览器内核复用客户端既有策略：``app.sessions.browser.launch_headless``（优先
内置 Chromium，否则复用本机 Chrome/Edge），Playwright 运行时由
``app.playwright_runtime.ensure_importable`` 按需从用户数据目录加载。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.activities.errors import ActivityError, ErrorKind

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 账号扩展凭证里的 Cookie 字段与站点域名（MCP 默认按此自动选用）
COOKIE_CREDENTIAL_DOMAINS: dict[str, str] = {
    "colg_cookie": "colg.cn",
    "bbs_cookie": "qq.com",
}

# 配置里 ``kind: "browser"`` 步骤支持的页面动作
BROWSER_ACTIONS = frozenset(
    {
        "goto",
        "wait",
        "wait_selector",
        "click",
        "click_text",
        "fill",
        "press",
        "eval",
        "text",
        "title",
        "url",
        "expect_response_click",
        "screenshot",
    }
)

# 只读试跑时允许执行的页面动作（不发业务写请求）
BROWSER_READONLY_ACTIONS = frozenset(
    {"goto", "wait", "wait_selector", "title", "url", "text", "eval", "screenshot"}
)


class BrowserUnavailableError(RuntimeError):
    """浏览器运行时或内核不可用（环境问题，不是活动业务失败）。"""


_FETCH_JS = """async (arg) => {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), arg.timeout || 25000);
  try {
    const opts = {
      method: arg.method,
      credentials: 'include',
      headers: Object.assign({'Accept': 'application/json, text/plain, */*'}, arg.headers || {}),
      signal: ctrl.signal,
    };
    if (arg.form !== null && arg.form !== undefined) {
      const form = new URLSearchParams();
      for (const [k, v] of Object.entries(arg.form)) {
        if (v !== null && v !== undefined) form.append(k, String(v));
      }
      if (!opts.headers['Content-Type'] && !opts.headers['content-type']) {
        opts.headers['Content-Type'] = 'application/x-www-form-urlencoded; charset=UTF-8';
      }
      opts.body = form.toString();
    } else if (arg.json !== null && arg.json !== undefined) {
      if (!opts.headers['Content-Type'] && !opts.headers['content-type']) {
        opts.headers['Content-Type'] = 'application/json';
      }
      opts.body = typeof arg.json === 'string' ? arg.json : JSON.stringify(arg.json);
    }
    const resp = await fetch(arg.url, opts);
    const text = await resp.text();
    return {status: resp.status, text: text, url: resp.url || arg.url};
  } catch (err) {
    return {status: 0, text: '', error: String(err), url: arg.url};
  } finally {
    clearTimeout(timer);
  }
}"""


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def strip_query(url: str) -> str:
    """去掉 URL 查询串（避免把 token 等登录参数写进日志/返回值）。"""
    parts = urlsplit(url or "")
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def append_query(url: str, params: Any) -> str:
    """把 params 合并进 URL 查询串。"""
    if not params:
        return url
    if isinstance(params, str):
        extra = params.lstrip("?")
        if not extra:
            return url
        parts = urlsplit(url)
        query = f"{parts.query}&{extra}" if parts.query else extra
        return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
    if not isinstance(params, dict):
        params = dict(params)
    pairs = [(str(key), "" if value is None else str(value)) for key, value in params.items()]
    if not pairs:
        return url
    parts = urlsplit(url)
    existing = parse_qsl(parts.query, keep_blank_values=True)
    merged = existing + pairs
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(merged, doseq=True), parts.fragment)
    )


def parse_cookie_string(raw: str) -> dict[str, str]:
    """解析 ``k=v; k2=v2`` 或 JSON 对象形式的 Cookie 串。"""
    text = str(raw or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        try:
            loaded = json.loads(text)
        except ValueError:
            loaded = None
        if isinstance(loaded, dict):
            return {
                str(key): str(value)
                for key, value in loaded.items()
                if str(key) and value not in (None, "")
            }
    result: dict[str, str] = {}
    for part in text.split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if name:
            result[name] = value.strip()
    return result


def cookie_domain_for(url: str, explicit: str = "") -> str:
    """Cookie 归属域：显式指定优先（自动补前导点），否则取目标主机后两段。"""
    text = str(explicit or "").strip()
    if text:
        return text if text.startswith(".") else "." + text
    host = urlsplit(url or "").hostname or ""
    if not host:
        return ""
    if host.replace(".", "").isdigit():
        return host
    parts = host.split(".")
    if len(parts) >= 2:
        return "." + ".".join(parts[-2:])
    return host


def default_cookie_credentials(url: str, credentials: dict[str, str]) -> list[str]:
    """按目标 URL 主机自动选出可用的 Cookie 凭证键（只看域名匹配且有值）。"""
    host = (urlsplit(url or "").hostname or "").lower()
    keys: list[str] = []
    for key, suffix in COOKIE_CREDENTIAL_DOMAINS.items():
        if not (host == suffix or host.endswith("." + suffix)):
            continue
        if str((credentials or {}).get(key) or "").strip():
            keys.append(key)
    return keys


def credential_cookie_domain(key: str) -> str:
    """Cookie 凭证键对应的站点域名（未知返回空串）。"""
    return COOKIE_CREDENTIAL_DOMAINS.get(str(key), "")


def browser_cookies_from_credentials(
    credentials: dict[str, str], keys: list[str] | None
) -> list[dict[str, str]]:
    """把多个 Cookie 凭证字段展开成 Playwright add_cookies 所需的 name/value 列表。"""
    entries: list[dict[str, str]] = []
    for key in keys or []:
        for name, value in parse_cookie_string(str((credentials or {}).get(key) or "")).items():
            entries.append({"name": name, "value": value})
    return entries


def _click_first(page: Any, text: str) -> dict[str, Any]:
    """按可见按钮/文本点击第一个匹配项（与录制器一致的宽松策略）。"""
    import re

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
            except Exception:  # noqa: BLE001
                seen += 1
                continue
    return {"text": text, "clicked": False, "reason": f"未找到可点击元素（尝试 {seen} 次）"}


class BrowserTransport:
    """在真实 Chromium 页面上下文里执行 fetch 与页面动作的传输层。

    与 ``app.http.client.HttpClient`` 同形的请求方法（get_json/get_text/
    post_form/post_form_text/post_json）使 ``ConfiguredHttpClient`` 可以无缝把
    传输层换成浏览器；另提供 ``page_action`` 供配置的 browser 步骤与 MCP 工具
    做页面交互。
    """

    def __init__(
        self,
        *,
        page_url: str = "",
        cookies: list[dict[str, Any]] | None = None,
        cookie_domain: str = "",
        user_agent: str = "",
        viewport: dict[str, int] | None = None,
        headless: bool = True,
        wait_after_load_ms: int = 1000,
        blocked_retries: int = 2,
        blocked_wait_ms: int = 1200,
        reload_on_block: bool = True,
        timeout_ms: int = 25000,
        page_load_timeout_ms: int = 60000,
        goto_page: bool = True,
    ) -> None:
        self.page_url = str(page_url or "")
        self.cookies = list(cookies or [])
        self.cookie_domain = str(cookie_domain or "")
        self.user_agent = str(user_agent or "")
        self.viewport = viewport or {"width": 1440, "height": 900}
        self.headless = bool(headless)
        self.wait_after_load_ms = int(wait_after_load_ms)
        self.blocked_retries = max(0, int(blocked_retries))
        self.blocked_wait_ms = max(0, int(blocked_wait_ms))
        self.reload_on_block = bool(reload_on_block)
        self.timeout_ms = int(timeout_ms)
        self.page_load_timeout_ms = int(page_load_timeout_ms)
        self.goto_page = bool(goto_page)

        self._pw_cm: Any = None
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None

    # ---------- 生命周期 ----------

    def start(self) -> BrowserTransport:
        if self._page is not None:
            return self
        try:
            from app import playwright_runtime

            playwright_runtime.ensure_importable()
        except Exception:  # noqa: BLE001  旧版客户端没有该模块时直接尝试导入
            pass
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise BrowserUnavailableError(
                "Playwright 运行时不可用：请回到启动器的「诊断 → 浏览器内核」安装内核"
                f"（或执行 python -m app.cli browser-kernel --install）；{exc}"
            ) from exc

        from app.sessions.browser import BrowserKernelMissing, launch_headless

        try:
            self._pw_cm = sync_playwright().start()
            self._pw = self._pw_cm
            self._browser = launch_headless(self._pw)
        except BrowserKernelMissing as exc:
            self.close()
            raise BrowserUnavailableError(
                f"未检测到可用浏览器内核：{exc}"
            ) from exc
        except Exception as exc:  # noqa: BLE001
            self.close()
            raise BrowserUnavailableError(f"启动浏览器失败：{exc}") from exc

        try:
            self._context = self._browser.new_context(
                user_agent=self.user_agent or DEFAULT_UA,
                viewport=self.viewport,
            )
            if self.cookies:
                domain = cookie_domain_for(self.page_url, self.cookie_domain)
                entries = []
                for item in self.cookies:
                    entry = {
                        "name": str(item.get("name") or ""),
                        "value": str(item.get("value") or ""),
                        "path": str(item.get("path") or "/"),
                        "domain": str(item.get("domain") or domain),
                    }
                    if entry["name"] and entry["domain"]:
                        entries.append(entry)
                if entries:
                    try:
                        self._context.add_cookies(entries)
                    except Exception:  # noqa: BLE001  个别非法 Cookie 逐条尝试
                        for entry in entries:
                            try:
                                self._context.add_cookies([entry])
                            except Exception:  # noqa: BLE001
                                continue
            self._page = self._context.new_page()
            self._page.set_default_timeout(15000)
            if self.page_url and self.goto_page:
                self.goto(self.page_url)
                if self.wait_after_load_ms > 0:
                    self._page.wait_for_timeout(self.wait_after_load_ms)
        except BrowserUnavailableError:
            self.close()
            raise
        except Exception as exc:  # noqa: BLE001
            self.close()
            raise BrowserUnavailableError(f"初始化浏览器页面失败：{exc}") from exc
        return self

    def close(self) -> None:
        closers: tuple[Callable[[], Any], ...] = (
            lambda: self._context.close() if self._context is not None else None,
            lambda: self._browser.close() if self._browser is not None else None,
            lambda: self._pw.stop() if self._pw is not None else None,
        )
        for closer in closers:
            try:
                closer()
            except Exception:  # noqa: BLE001
                pass
        self._page = None
        self._context = None
        self._browser = None
        self._pw = None
        self._pw_cm = None

    def __enter__(self) -> BrowserTransport:
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _ensure_started(self) -> Any:
        if self._page is None:
            raise ActivityError("浏览器尚未启动，请先调用 start()", kind=ErrorKind.INTERNAL)
        return self._page

    # ---------- 页面动作 ----------

    def goto(
        self,
        url: str,
        *,
        wait_until: str = "domcontentloaded",
        timeout_ms: int | None = None,
        wait_ms: int = 0,
    ) -> dict[str, Any]:
        page = self._ensure_started()
        if not url:
            raise ActivityError("goto 缺少 url", kind=ErrorKind.SERVER)
        try:
            page.goto(
                url,
                wait_until=wait_until or "domcontentloaded",
                timeout=int(timeout_ms or self.page_load_timeout_ms),
            )
        except Exception as exc:  # noqa: BLE001
            raise ActivityError(f"打开页面失败：{exc}", kind=ErrorKind.NETWORK) from exc
        if wait_ms > 0:
            page.wait_for_timeout(int(wait_ms))
        return {"url": strip_query(page.url)}

    def _reload_page(self) -> None:
        if not self.page_url:
            return
        try:
            self.goto(self.page_url)
            if self.blocked_wait_ms > 0:
                self._page.wait_for_timeout(self.blocked_wait_ms)
        except Exception:  # noqa: BLE001  刷新失败交给下一次请求报错
            pass

    def page_action(self, action: str, params: dict[str, Any] | None = None) -> Any:
        """执行页面动作（配置的 browser 步骤 / MCP 浏览器会话共用）。"""
        page = self._ensure_started()
        p = params or {}
        act = str(action or "").strip().lower()
        timeout_ms = _as_int(p.get("timeout_ms"), 15000)
        if act == "goto":
            return self.goto(
                str(p.get("url") or ""),
                wait_until=str(p.get("wait_until") or "domcontentloaded"),
                timeout_ms=p.get("timeout_ms"),
                wait_ms=_as_int(p.get("wait_ms"), 0),
            )
        if act == "wait":
            ms = max(0, _as_int(p.get("ms"), 500))
            page.wait_for_timeout(ms)
            return {"waited_ms": ms}
        if act == "wait_selector":
            selector = str(p.get("selector") or "")
            page.wait_for_selector(selector, timeout=timeout_ms)
            return {"selector": selector, "found": True}
        if act == "click":
            selector = str(p.get("selector") or "")
            page.locator(selector).first.click(
                timeout=timeout_ms, force=bool(p.get("force"))
            )
            return {"selector": selector, "clicked": True}
        if act == "click_text":
            return _click_first(page, str(p.get("text") or ""))
        if act == "fill":
            selector = str(p.get("selector") or "")
            value = str(p.get("value") or "")
            box = page.locator(selector).first
            try:
                box.click(timeout=timeout_ms)
            except Exception:  # noqa: BLE001  某些隐藏输入框不能点击，直接 fill
                pass
            box.fill(value)
            return {"selector": selector, "filled": True}
        if act == "press":
            selector = str(p.get("selector") or "")
            key = str(p.get("key") or "Enter")
            page.press(selector, key)
            return {"selector": selector, "key": key}
        if act == "eval":
            script = str(p.get("script") or p.get("value") or "")
            return page.evaluate(script, p.get("arg"))
        if act == "text":
            selector = str(p.get("selector") or "body")
            value = page.locator(selector).first.inner_text(timeout=timeout_ms)
            return str(value)[:4000]
        if act == "title":
            return page.title()
        if act == "url":
            return page.url
        if act == "expect_response_click":
            return self._expect_response_click(p)
        if act == "screenshot":
            path = str(p.get("path") or "")
            if not path:
                raise ActivityError("screenshot 缺少 path", kind=ErrorKind.SERVER)
            from pathlib import Path

            target = Path(path).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(target), full_page=bool(p.get("full_page")))
            return {"path": str(target)}
        raise ActivityError(f"不支持的浏览器页面动作: {action}", kind=ErrorKind.SERVER)

    def _expect_response_click(self, p: dict[str, Any]) -> dict[str, Any]:
        """点击（或执行脚本点击）并等待匹配 URL 的响应，返回其状态与摘要。"""
        page = self._ensure_started()
        url_contains = str(p.get("url_contains") or "")
        selector = str(p.get("selector") or "")
        text = str(p.get("text") or "")
        script = str(p.get("script") or "")
        timeout_ms = _as_int(p.get("timeout_ms"), 20000)

        def _matches(response: Any) -> bool:
            try:
                return (not url_contains) or (url_contains in str(response.url))
            except Exception:  # noqa: BLE001
                return False

        with page.expect_response(_matches, timeout=timeout_ms) as info:
            if script:
                clicked = page.evaluate(script)
                if clicked is False:
                    raise ActivityError("未找到可点击元素（脚本返回 false）", kind=ErrorKind.SERVER)
            elif selector:
                page.locator(selector).first.click(timeout=timeout_ms)
            elif text:
                result = _click_first(page, text)
                if not result.get("clicked"):
                    raise ActivityError(f"未找到可点击元素：{text}", kind=ErrorKind.SERVER)
            else:
                raise ActivityError(
                    "expect_response_click 缺少 selector/text/script", kind=ErrorKind.SERVER
                )
        response = info.value
        body = ""
        try:
            body = str(response.text())[:600]
        except Exception:  # noqa: BLE001
            pass
        return {
            "status": _as_int(getattr(response, "status", 0)),
            "url": strip_query(str(getattr(response, "url", ""))),
            "body_preview": body,
        }

    # ---------- fetch 传输（与 HttpClient 同形） ----------

    def fetch_raw(
        self,
        method: str,
        url: str,
        *,
        params: Any = None,
        form: Any = None,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        timeout_ms: int | None = None,
    ) -> dict[str, Any]:
        """在页面里发一次 fetch，返回原始 {status, text, url, error}。"""
        self._ensure_started()
        target = append_query(url, params) if params else url
        form_payload: Any = None
        if isinstance(form, dict):
            form_payload = {
                str(key): "" if value is None else str(value) for key, value in form.items()
            }
        elif form is not None:
            form_payload = form
        payload = {
            "method": str(method or "GET").upper(),
            "url": target,
            "form": form_payload,
            "json": json_body,
            "headers": {str(k): str(v) for k, v in (headers or {}).items()},
            "timeout": int(timeout_ms or self.timeout_ms),
        }
        try:
            result = self._page.evaluate(_FETCH_JS, payload)
        except Exception as exc:  # noqa: BLE001
            return {"status": 0, "text": "", "url": url, "error": str(exc)}
        if not isinstance(result, dict):
            return {"status": 0, "text": str(result), "url": url, "error": "页面 fetch 返回异常"}
        result.setdefault("url", url)
        return result

    def _json_request(
        self,
        method: str,
        url: str,
        *,
        params: Any = None,
        form: Any = None,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        attempts = max(1, self.blocked_retries + 1)
        last_detail = ""
        for attempt in range(attempts):
            res = self.fetch_raw(
                method,
                url,
                params=params,
                form=form,
                json_body=json_body,
                headers=headers,
            )
            status = _as_int(res.get("status"))
            text = str(res.get("text") or "")
            if status == 0:
                last_detail = f"网络错误（{res.get('error') or '未知'}）"
                if attempt + 1 < attempts and self.reload_on_block:
                    self._reload_page()
                    continue
                raise ActivityError(f"浏览器请求失败：{last_detail}", kind=ErrorKind.NETWORK)
            stripped = text.lstrip()
            if status != 200 or not stripped.startswith("{"):
                last_detail = f"HTTP {status}" if status != 200 else "响应不是 JSON"
                if attempt + 1 < attempts and self.reload_on_block:
                    self._reload_page()
                    continue
                kind = (
                    ErrorKind.RISK_CONTROL if status in (403, 429, 567) else ErrorKind.NETWORK
                )
                raise ActivityError(
                    f"浏览器接口被拦截或异常（{last_detail}）", kind=kind
                )
            try:
                parsed = json.loads(stripped)
            except ValueError as exc:
                last_detail = f"响应不是合法 JSON：{exc}"
                if attempt + 1 < attempts and self.reload_on_block:
                    self._reload_page()
                    continue
                raise ActivityError(
                    f"浏览器接口响应异常：{last_detail}", kind=ErrorKind.NETWORK
                ) from exc
            if not isinstance(parsed, dict):
                raise ActivityError("浏览器接口响应结构异常", kind=ErrorKind.NETWORK)
            return parsed
        raise ActivityError(
            f"浏览器请求重试后仍失败：{last_detail}", kind=ErrorKind.NETWORK
        )

    def _text_request(
        self,
        method: str,
        url: str,
        *,
        params: Any = None,
        form: Any = None,
        headers: dict[str, str] | None = None,
    ) -> str:
        attempts = max(1, self.blocked_retries + 1)
        last_detail = ""
        for attempt in range(attempts):
            res = self.fetch_raw(
                method, url, params=params, form=form, headers=headers
            )
            status = _as_int(res.get("status"))
            text = str(res.get("text") or "")
            if status == 200:
                return text
            if status == 0:
                last_detail = f"网络错误（{res.get('error') or '未知'}）"
            else:
                last_detail = f"HTTP {status}"
            if attempt + 1 < attempts and self.reload_on_block:
                self._reload_page()
                continue
            kind = (
                ErrorKind.RISK_CONTROL
                if status in (403, 429, 567)
                else ErrorKind.NETWORK
            )
            raise ActivityError(
                f"浏览器接口被拦截或异常（{last_detail}）", kind=kind
            )
        raise ActivityError(
            f"浏览器请求重试后仍失败：{last_detail}", kind=ErrorKind.NETWORK
        )

    def get_json(
        self, url: str, *, params: Any = None, headers: dict[str, str] | None = None, **_: Any
    ) -> dict[str, Any]:
        return self._json_request("GET", url, params=params, headers=headers)

    def get_text(
        self, url: str, *, params: Any = None, headers: dict[str, str] | None = None, **_: Any
    ) -> str:
        return self._text_request("GET", url, params=params, headers=headers)

    def post_form(
        self,
        url: str,
        data: Any = None,
        *,
        params: Any = None,
        headers: dict[str, str] | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        return self._json_request(
            "POST", url, form=data or {}, params=params, headers=headers
        )

    def post_form_text(
        self,
        url: str,
        data: Any = None,
        *,
        params: Any = None,
        headers: dict[str, str] | None = None,
        **_: Any,
    ) -> str:
        return self._text_request(
            "POST", url, form=data or {}, params=params, headers=headers
        )

    def post_json(
        self,
        url: str,
        *,
        json: Any = None,
        params: Any = None,
        headers: dict[str, str] | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        return self._json_request(
            "POST", url, params=params, json_body=json, headers=headers
        )


def build_transport_from_config(config: dict[str, Any], ctx: Any) -> BrowserTransport:
    """按活动配置的 ``browser`` 块与账号凭证构造 BrowserTransport（未启动）。"""
    spec = config.get("browser") if isinstance(config, dict) else None
    if not isinstance(spec, dict):
        raise ActivityError("活动配置缺少 browser 配置块", kind=ErrorKind.INTERNAL)
    page_url = str(spec.get("page_url") or config.get("url") or "")
    creds = getattr(ctx, "credentials", {}) or {}
    keys = spec.get("cookie_credentials")
    key_list = [str(item) for item in keys] if isinstance(keys, list) else []
    cookies = browser_cookies_from_credentials(creds, key_list)
    if spec.get("cookies_from_ctx") and getattr(ctx, "cookies", ""):
        for name, value in parse_cookie_string(str(ctx.cookies)).items():
            cookies.append({"name": name, "value": value})
    domain = str(spec.get("cookie_domain") or "")
    if not domain:
        for key in key_list:
            domain = credential_cookie_domain(key)
            if domain:
                break
    viewport = spec.get("viewport")
    return BrowserTransport(
        page_url=page_url,
        cookies=cookies,
        cookie_domain=domain,
        user_agent=str(spec.get("user_agent") or ""),
        viewport=viewport if isinstance(viewport, dict) else None,
        headless=bool(spec.get("headless", True)),
        wait_after_load_ms=_as_int(spec.get("wait_after_load_ms"), 1000),
        blocked_retries=_as_int(spec.get("blocked_retries"), 2),
        blocked_wait_ms=_as_int(spec.get("blocked_wait_ms"), 1200),
        reload_on_block=bool(spec.get("reload_on_block", True)),
        timeout_ms=_as_int(spec.get("timeout_ms"), 25000),
        page_load_timeout_ms=_as_int(spec.get("page_load_timeout_ms"), 60000),
        goto_page=bool(spec.get("goto_page", True)),
    )
