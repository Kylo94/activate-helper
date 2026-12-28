"""Web UI 访问鉴权与会话密钥分离。

背景：Web UI 曾默认监听 0.0.0.0 且零鉴权，同时把登录态解密主密钥
``settings.secret_key`` 直接当作 NiceGUI 的 ``storage_secret``。这意味着
能连到端口的人都能查看/操作账号，且一旦 cookie 签名密钥泄露就等于凭证主密钥泄露。

现在：
- 默认只监听 127.0.0.1（见 ``ui/app.py:run``）；
- cookie 签名密钥与凭证加密主密钥**独立派生**，即使会话 cookie 被伪造也拿不到 skey；
- 非回环监听（0.0.0.0 / 局域网 / 公网 / Docker）或显式配置 ``DNF_WEB_AUTH_PASSWORD``
  时强制口令登录，口令可通过环境变量指定；未指定则自动生成并打印在启动日志中，
  避免用户升级后无法访问，也避免留一个人人可进的明文后门。
- 扫码回填中间页 ``/share-relay`` 与 ``/api/share-relay/submit`` 使用自身的
  HMAC 令牌，单独放行，不影响手机扫码回填。
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import secrets
import time
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

_COOKIE_NAME = "dnf_web_auth"
_COOKIE_TTL = 7 * 24 * 3600
_SESSION_SECRET_DOMAIN = b"dnf-web-session-v1\x00"
_PUBLIC_PATHS = frozenset(
    {
        "/health",
        "/auth/login",
        "/auth/logout",
        "/share-relay",
        "/api/share-relay/submit",
        "/favicon.ico",
    }
)
_PUBLIC_PREFIXES = ("/_nicegui/",)


def session_secret(secret_key: str) -> str:
    """从主密钥派生独立的 Web 会话签名密钥（与 Fernet 密钥派生域不同）。"""
    return hashlib.sha256(_SESSION_SECRET_DOMAIN + secret_key.encode("utf-8")).hexdigest()


def _auth_file(settings: Any) -> Any:
    """口令文件与 secret.key 同目录，随数据卷一起持久化。"""
    from app.paths import secret_key_path

    return secret_key_path(getattr(settings, "database_url", "")).parent / "web_auth.json"


def resolve_password(settings: Any) -> tuple[str, bool]:
    """返回 (登录口令, 是否显式配置)。

    显式配置优先；否则读取/生成随机口令并落盘（权限 0o600）。
    """
    explicit = str(getattr(settings, "web_auth_password", "") or "").strip()
    if explicit:
        return explicit, True
    path = _auth_file(settings)
    try:
        if path.is_file():
            value = str(json.loads(path.read_text(encoding="utf-8")).get("password") or "")
            if value:
                return value, False
    except (OSError, ValueError, AttributeError):
        pass
    password = secrets.token_urlsafe(18)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"password": password}, ensure_ascii=False))
    return password, False


def make_auth_cookie(secret: str, *, ttl: int = _COOKIE_TTL, now: float | None = None) -> str:
    """生成带过期时间的 HMAC 签名 cookie 值：``exp.signature``。"""
    exp = int((now if now is not None else time.time()) + ttl)
    signature = hmac.new(secret.encode(), f"web-auth:{exp}".encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{signature}"


def verify_auth_cookie(secret: str, value: str | None, *, now: float | None = None) -> bool:
    """恒定时间校验 cookie 签名与有效期。"""
    if not value or "." not in value:
        return False
    exp_text, signature = value.split(".", 1)
    try:
        exp = int(exp_text)
    except ValueError:
        return False
    if exp < int(now if now is not None else time.time()):
        return False
    expected = hmac.new(secret.encode(), f"web-auth:{exp}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def login_html(*, error: str = "") -> str:
    """极简口令登录页（内联样式，不依赖静态资源，避免鉴权前加载失败）。"""
    err = f'<div class="err">{html.escape(error)}</div>' if error else ""
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>阿拉德小管家 · 访问验证</title><style>"
        "body{margin:0;min-height:100vh;display:grid;place-items:center;"
        "font-family:system-ui,-apple-system,'PingFang SC',sans-serif;"
        "background:#f4f6fb;color:#1f2937}"
        ".card{width:min(360px,90vw);background:#fff;border-radius:16px;padding:32px;"
        "box-shadow:0 12px 40px rgba(15,23,42,.10)}"
        "h1{margin:0 0 8px;font-size:20px}p{margin:0 0 20px;color:#6b7280;font-size:13px}"
        "input{width:100%;box-sizing:border-box;padding:11px 12px;border:1px solid #d1d5db;"
        "border-radius:10px;font-size:15px;outline:none}"
        "input:focus{border-color:#3b82f6;box-shadow:0 0 0 3px rgba(59,130,246,.15)}"
        "button{margin-top:14px;width:100%;padding:11px;border:0;border-radius:10px;"
        "background:#2563eb;color:#fff;font-size:15px;cursor:pointer}"
        ".err{margin-top:12px;color:#dc2626;font-size:13px}"
        "</style></head><body><form class='card' method='post' action='/auth/login'>"
        "<h1>阿拉德小管家</h1><p>当前为局域网或公网访问，请输入访问口令</p>"
        "<input type='password' name='password' autocomplete='current-password' autofocus required>"
        f"{err}<button type='submit'>进入</button></form></body></html>"
    )


def authorize(request: Request, *, secret: str, required: bool = True) -> Any:
    """返回 None 表示放行，否则返回 401 登录页或 JSON 错误响应。"""
    if not required:
        return None
    path = request.url.path
    if path in _PUBLIC_PATHS or path.startswith(_PUBLIC_PREFIXES):
        return None
    if verify_auth_cookie(secret, request.cookies.get(_COOKIE_NAME)):
        return None
    if path.startswith("/api/"):
        return JSONResponse(status_code=401, content={"detail": "需要 Web UI 访问口令"})
    return HTMLResponse(login_html(), status_code=401)


def login_response(
    *, supplied: str, password: str, secret: str, secure: bool = False
) -> Any:
    """校验登录口令并签发会话 cookie（或返回错误登录页）。"""
    if not hmac.compare_digest(supplied, password):
        return HTMLResponse(login_html(error="口令错误，请重试"), status_code=401)
    response = RedirectResponse(url="/", status_code=303)
    response.set_cookie(
        _COOKIE_NAME,
        make_auth_cookie(secret),
        max_age=_COOKIE_TTL,
        httponly=True,
        samesite="lax",
        secure=secure,
    )
    return response


def install_auth_middleware(settings: Any, host: str) -> str:
    """注册 HTTP 鉴权中间件，返回本次生效的会话签名密钥。

    本机回环监听且未显式配置口令时保持免密（本地单用户场景）；
    其他情况一律要求口令登录。重复调用幂等。
    """
    from nicegui import app

    password, explicit = resolve_password(settings)
    secret = session_secret(str(getattr(settings, "secret_key", "") or ""))
    state = app.state
    if getattr(state, "dnf_web_auth_installed", False):
        return secret

    loopback = host in ("127.0.0.1", "::1", "localhost")
    required = explicit or not loopback
    if required and not explicit:
        print(
            f"Web UI 访问口令（已自动生成并保存到数据目录）：{password}",
            flush=True,
        )
    print(
        f"Web UI 鉴权：{'已开启' if required else '仅本机免密'}",
        flush=True,
    )
    state.dnf_web_auth_installed = True
    state.dnf_web_auth_required = required

    @app.middleware("http")
    async def _web_auth(request: Request, call_next: Any) -> Any:
        denied = authorize(request, secret=secret, required=required)
        if denied is not None:
            return denied
        return await call_next(request)

    @app.post("/auth/login")
    async def _login(request: Request) -> Any:
        form = await request.form()
        return login_response(
            supplied=str(form.get("password") or ""),
            password=password,
            secret=secret,
            secure=request.url.scheme == "https",
        )

    @app.get("/auth/logout")
    async def _logout() -> Any:
        response = RedirectResponse(url="/auth/login", status_code=303)
        response.delete_cookie(_COOKIE_NAME)
        return response

    return secret
