"""HTTP 客户端：表单/JSON 请求、重试与错误归一。

一个 ``HttpClient`` 实例持有一个 ``requests.Session``，因此同一活动内的多次请求

复用 TCP/TLS 连接与 cookie jar，也更接近真实客户端的请求特征。使用完毕必须

``close()``（``ActivityContext.close()`` 会代劳）。

"""

import time
from collections.abc import Callable
from types import TracebackType
from typing import Any

import requests


class HttpError(Exception):
    """网络/HTTP 层异常。"""


class HttpClient:
    """带有限重试的 requests 封装（Session 懒创建、可显式关闭）。"""

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        retries: int = 3,
        backoff: float = 0.2,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.timeout = timeout
        self.retries = retries
        # 退避基数（秒）：第 n 次重试等待 backoff * 2^n，指数退避更适合持续限流
        self.backoff = backoff
        self._sleep = sleep or time.sleep
        self._session: requests.Session | None = None

    def _retry_delay(self, attempt: int) -> None:
        """第 attempt 次失败后的等待；最后一次失败不再等待。"""
        if attempt < self.retries - 1:
            self._sleep(self.backoff * (2**attempt))

    def _get_session(self) -> requests.Session:

        if self._session is None:
            self._session = requests.Session()

        return self._session

    def close(self) -> None:
        """关闭底层连接池（幂等）。"""

        if self._session is not None:
            self._session.close()

            self._session = None

    def cookie_names(self) -> list[str]:
        """当前会话已累积的 cookie 名（不返回值，仅用于诊断输出）。"""

        if self._session is None:
            return []

        return sorted({cookie.name for cookie in self._session.cookies})

    def __enter__(self) -> "HttpClient":

        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:

        self.close()

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """以表单格式 POST，返回解析后的 JSON 对象。"""

        return self._do_json(
            lambda session: session.post(
                url,
                data=data,
                params=params,
                cookies=_parse_cookies(cookies),
                headers=headers,
                timeout=self.timeout,
            )
        )

    def post_form_text(
        self,
        url: str,
        data: dict[str, str],
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> str:
        """以表单格式 POST，返回原始文本（Discuz 等返回 HTML 的接口用）。"""

        return self._do_text(
            lambda session: session.post(
                url,
                data=data,
                params=params,
                cookies=_parse_cookies(cookies),
                headers=headers,
                timeout=self.timeout,
            )
        )

    def post_json(
        self,
        url: str,
        *,
        json: Any = None,
        cookies: str = "",
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """以 JSON 格式 POST，返回解析后的 JSON 对象。"""

        return self._do_json(
            lambda session: session.post(
                url,
                json=json,
                params=params,
                cookies=_parse_cookies(cookies),
                headers=headers,
                timeout=self.timeout,
            )
        )

    def post_bytes(
        self,
        url: str,
        payload: bytes,
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
    ) -> str:
        """POST 原始字节（抓包密文回放用），返回响应文本。"""

        return self._do_text(
            lambda session: session.post(
                url,
                data=payload,
                cookies=_parse_cookies(cookies),
                headers=headers,
                timeout=self.timeout,
            )
        )

    def get_json(
        self,
        url: str,
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """GET 并解析 JSON 对象（免登录接口用）。"""

        return self._do_json(
            lambda session: session.get(
                url,
                params=params,
                cookies=_parse_cookies(cookies),
                headers=headers,
                timeout=self.timeout,
            )
        )

    def get_text(
        self,
        url: str,
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        encoding: str | None = None,
    ) -> str:
        """GET 并返回原始文本（JSONP 等场景用）；``encoding`` 可覆盖响应编码。"""

        return self._do_text(
            lambda session: session.get(
                url,
                params=params,
                cookies=_parse_cookies(cookies),
                headers=headers,
                timeout=self.timeout,
            ),
            encoding=encoding,
        )

    def get_redirect_cookies(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, str]:
        """GET（不跟随重定向）并返回 302 响应 Set-Cookie 下发的 cookie。

        用于「跳转接口由服务端下发登录态 cookie」的场景（如小酱油的
        ``xychat_lumen_role`` 加密串）：调用方需要显式收集这些 cookie，
        而不是等 Session 的 domain 匹配隐式带上。
        """

        last_error: Exception | None = None

        session = self._get_session()

        for attempt in range(self.retries):
            try:
                resp = session.get(
                    url,
                    params=params,
                    headers=headers,
                    allow_redirects=False,
                    timeout=self.timeout,
                )

                if resp.status_code in (200, 302, 303, 307, 308):
                    return dict(resp.cookies.get_dict())

                if resp.status_code in (401, 504):
                    self._retry_delay(attempt)

                    last_error = HttpError(f"腾讯接口返回 {resp.status_code}，已重试")

                    continue

                raise HttpError(f"HTTP {resp.status_code}: {resp.text[:200]}")

            except requests.RequestException as exc:
                last_error = HttpError(f"请求异常: {exc}")

                self._retry_delay(attempt)

        raise HttpError(str(last_error) or "请求失败")

    def _do_text(
        self,
        request_fn: Callable[[requests.Session], requests.Response],
        *,
        encoding: str | None = None,
    ) -> str:

        last_error: Exception | None = None

        session = self._get_session()

        for attempt in range(self.retries):
            try:
                resp = request_fn(session)

                if resp.status_code != 200:
                    if resp.status_code in (401, 504):
                        self._retry_delay(attempt)

                        last_error = HttpError(f"腾讯接口返回 {resp.status_code}，已重试")

                        continue

                    raise HttpError(f"HTTP {resp.status_code}: {resp.text[:200]}")

                if encoding:
                    resp.encoding = encoding
                return resp.text

            except requests.RequestException as exc:
                last_error = HttpError(f"请求异常: {exc}")

                self._retry_delay(attempt)

        raise HttpError(str(last_error) or "请求失败")

    def _do_json(
        self, request_fn: Callable[[requests.Session], requests.Response]
    ) -> dict[str, Any]:

        last_error: Exception | None = None

        session = self._get_session()

        for attempt in range(self.retries):
            try:
                resp = request_fn(session)

                if resp.status_code != 200:
                    if resp.status_code in (401, 504):
                        # 腾讯风控常见状态，短暂等待后重试

                        self._retry_delay(attempt)

                        last_error = HttpError(f"腾讯接口返回 {resp.status_code}，已重试")

                        continue

                    raise HttpError(f"HTTP {resp.status_code}: {resp.text[:200]}")

                try:
                    data = resp.json()

                except ValueError as exc:
                    raise HttpError(f"响应不是合法 JSON: {resp.text[:200]}") from exc

                if not isinstance(data, dict):
                    raise HttpError(f"响应不是 JSON 对象: {resp.text[:200]}")

                return data

            except requests.RequestException as exc:
                last_error = HttpError(f"请求异常: {exc}")

                self._retry_delay(attempt)

        raise HttpError(str(last_error) or "请求失败")


def _parse_cookies(cookie_str: str) -> dict[str, str]:
    """把 'k1=v1; k2=v2;' 形式的 cookie 串解析为 dict。"""

    result: dict[str, str] = {}

    for part in cookie_str.split(";"):
        if "=" in part:
            key, _, value = part.strip().partition("=")

            if key:
                result[key] = value

    return result
