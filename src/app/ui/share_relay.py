"""扫码回填凭证：PC 生成二维码 → 手机中间页两步操作 → 写回账号。

目前仅服务于助手凭证：中间页唤起助手 App，用户分享链接后粘贴，走
``parse_helper_share_url``。凭证只能在手机端产生、难以传回 PC 而存在。

本模块只负责：

1. 生成绑定账号、带过期时间的 HMAC 签名令牌（二维码内容）；
2. 渲染手机端轻量中间页（纯 HTML，无需 websocket）；
3. 提供提交接口，校验令牌后解析链接并写入凭证。

局域网访问地址默认取本机网卡 IP + 回填端口，可用 ``DNF_SHARE_RELAY_HOST`` 覆盖；
服务器部署时把它设成公网地址即可让手机访问。助手唤起按钮默认用官方活动页 scheme，
可用 ``DNF_HELPER_APP_SCHEME`` 覆盖，页面上也允许手动输入。

Web UI 默认只监听回环地址时，本模块会在 ``0.0.0.0`` 上额外起一个仅提供回填
两条路由的小监听（默认端口为 UI 端口 + 1，见 ``start_lan_relay``），这样手机
仍可扫码回填，而完整 Web UI 不暴露到局域网。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import io
import ipaddress
import json
import logging
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import segno
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse

from app.accounts import get_account
from app.config import Settings
from app.sessions.helper_link import parse_helper_share_url
from app.ui import services, state

logger = logging.getLogger(__name__)

_RELAY_PATH = "/share-relay"
_SUBMIT_PATH = "/api/share-relay/submit"
# 取自 https://dnf.txmmp.cn/ 官方活动页「点击跳转助手」按钮：唤起 App 并直达三国活动页。
_DEFAULT_SCHEME = (
    "dnfgamehelper://webopenapi/startapp?action=20002&gameId=1006"
    "&url=https://game.bilibili.com/nslg/gw/h5/"
)
_TOKEN_TTL_SECONDS = 30 * 60
_MAX_URL_LENGTH = 8192
_MAX_SUBMIT_BODY = 64 * 1024
_RELAY_PORT_SPAN = 20

_runtime_host = ""
_runtime_port = 8080
# 主服务只监听回环时额外起的回填小监听的端口；主服务本身监听非回环时为 None
_runtime_relay_port: int | None = None
_relay_server: ThreadingHTTPServer | None = None


def configure(host: str, port: int) -> None:
    """由 UI 启动时写入实际监听地址与端口，供二维码生成使用。"""
    global _runtime_host, _runtime_port, _runtime_relay_port
    _runtime_host = host
    _runtime_port = port
    _runtime_relay_port = None


def _is_loopback_host(host: str) -> bool:
    """监听地址是否只绑定本机回环（含 localhost 与任意 127.x）。"""
    value = (host or "").strip().lower()
    if value == "localhost":
        return True
    try:
        return ipaddress.ip_address(value).is_loopback
    except ValueError:
        return False


def _sign(payload: str, secret: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()[:16]


def make_token(account_id: int, settings: Settings) -> str:
    """生成 ``账号:过期时间`` 的签名令牌；有效期固定 30 分钟。"""
    exp = int(time.time()) + _TOKEN_TTL_SECONDS
    raw = f"{account_id}:{exp}"
    payload = base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")
    return f"{payload}.{_sign(payload, settings.secret_key)}"


def verify_token(token: str, settings: Settings) -> int:
    """校验签名与过期时间，返回绑定的账号 id；失败抛 ``ValueError``。"""
    payload, dot, signature = token.partition(".")
    if not dot or not payload or not signature:
        raise ValueError("二维码链接不完整")
    if not hmac.compare_digest(signature, _sign(payload, settings.secret_key)):
        raise ValueError("二维码签名校验失败，请重新生成二维码")
    try:
        padded = payload + "=" * (-len(payload) % 4)
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
        account_text, exp_text = raw.split(":", 1)
        account_id, exp = int(account_text), int(exp_text)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("二维码内容格式错误") from exc
    if exp < int(time.time()):
        raise ValueError("二维码已过期，请在电脑上重新生成")
    return account_id


def _score_lan_ip(ip: str) -> int:
    """给候选 IP 打分：真实局域网段优先，虚拟网卡/网关地址降级。

    Docker / VPN 常把默认路由抢到 ``172.x``、``192.168.x.0`` 这类虚拟地址上，
    单靠「出网网卡」会选错；这里按地址段与末位给出稳定优先级。
    """
    try:
        parts = tuple(int(p) for p in ip.split("."))
    except ValueError:
        return -1
    if len(parts) != 4 or any(p < 0 or p > 255 for p in parts):
        return -1
    first, second = parts[0], parts[1]
    # 回环 / 链路本地 / 未指定：不可用
    if first == 127 or (first == 169 and second == 254) or first == 0:
        return -1
    # 网桥/网关地址（末尾 .0 或 .255）通常是 Docker/虚拟网卡，不是宿主局域网地址
    if parts[3] in (0, 255):
        return 0
    if first == 192 and second == 168:
        return 30
    if first == 10:
        return 20
    # 172.16~31 是私有段，但也是 Docker/VPN 默认段，排在真实局域网之后
    if first == 172 and 16 <= second <= 31:
        return 10
    if first in (172, 192) or first == 100:
        return 5
    return 0


def _pick_best_lan_ip(candidates: list[str]) -> str:
    """从候选 IP 中取最高分；平分时保留先出现的（hostname 解析候选优先）。"""
    best = "127.0.0.1"
    best_score = _score_lan_ip(best)
    for ip in candidates:
        score = _score_lan_ip(ip)
        if score > best_score:
            best, best_score = ip, score
    return best


def _detect_lan_ip() -> str:
    """探测手机可访问的局域网 IP，避开 Docker/VPN 虚拟网卡。

    优先用 ``getaddrinfo(hostname)``（通常解析到物理网卡，如 en0 的 192.168.x），
    再补充 UDP「出网网卡」探测作为兜底，最后按 ``_score_lan_ip`` 选最高分。
    全部失败时回退回环地址，由 UI 提示用户手动设 ``DNF_SHARE_RELAY_HOST``。
    """
    candidates: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidates.append(str(info[4][0]))
    except OSError:
        pass
    # 兜底：让内核按路由选出网网卡（会被 Docker/VPN 抢走，故仅作候选之一）
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            candidates.append(str(sock.getsockname()[0]))
    except OSError:
        pass
    return _pick_best_lan_ip(candidates)


def relay_base_url(settings: Settings, *, port: int | None = None) -> str:
    """返回手机可访问的助手基础地址，如 ``http://192.168.1.10:8081``。

    主服务只监听回环（默认）时不能把 ``127.0.0.1`` 写进二维码——那是手机自己的
    回环地址，因此改探测本机局域网 IP 并配合独立回填监听端口。
    """
    override = getattr(settings, "share_relay_host", "").strip()
    if override:
        return override.rstrip("/") if override.startswith("http") else f"http://{override.rstrip('/')}"
    if _runtime_host and _runtime_host != "0.0.0.0" and not _is_loopback_host(_runtime_host):
        host = _runtime_host
    else:
        host = _detect_lan_ip()
    if port is not None:
        actual_port = port
    elif _runtime_relay_port is not None:
        actual_port = _runtime_relay_port
    else:
        actual_port = _runtime_port
    return f"http://{host}:{actual_port}"


def build_relay_url(account_id: int, settings: Settings, *, port: int | None = None) -> str:
    """生成二维码内容：带签名令牌的中间页 URL。"""
    token = make_token(account_id, settings)
    return f"{relay_base_url(settings, port=port)}{_RELAY_PATH}?t={quote(token)}"


def qrcode_svg(url: str) -> str:
    """生成内联 SVG 二维码，可直接交给 ``ui.html()`` 显示。"""
    qr = segno.make(url, error="m")
    buffer = io.BytesIO()
    qr.save(buffer, kind="svg", scale=4, border=2, dark="#1a1a1a", light="#ffffff")
    return buffer.getvalue().decode("utf-8")


def _escape(text: str) -> str:
    return html.escape(text, quote=True)


def render_relay_page(token: str, account_name: str, scheme: str) -> str:
    """渲染手机端中间页：第一步唤起助手，第二步粘贴链接回填。"""
    safe_name = _escape(account_name)
    safe_scheme = _escape(scheme)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>助手凭证回填</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         margin: 0; padding: 20px; background: #f5f6f8; color: #1a1a1a; }}
  .wrap {{ max-width: 520px; margin: 0 auto; }}
  .card {{ background: #fff; border-radius: 12px; padding: 20px; margin-bottom: 16px;
           box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
  h1 {{ font-size: 18px; margin: 0 0 6px; }}
  h2 {{ font-size: 15px; margin: 0 0 10px; }}
  .muted {{ color: #666; font-size: 13px; line-height: 1.6; }}
  ol {{ margin: 10px 0 0; padding-left: 20px; font-size: 13px; line-height: 1.8; color: #444; }}
  button {{ background: #1976d2; color: #fff; border: 0; border-radius: 8px;
            padding: 12px 18px; font-size: 15px; width: 100%; }}
  button.ghost {{ background: #eef3f8; color: #1976d2; }}
  textarea {{ width: 100%; box-sizing: border-box; min-height: 96px; border: 1px solid #ccc;
              border-radius: 8px; padding: 10px; font-size: 14px; }}
  input {{ width: 100%; box-sizing: border-box; border: 1px solid #ccc;
           border-radius: 8px; padding: 8px 10px; font-size: 13px; }}
  .msg {{ margin-top: 10px; font-size: 13px; line-height: 1.6; }}
  .ok {{ color: #2e7d32; }}
  .err {{ color: #c62828; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>助手凭证回填</h1>
    <div class="muted">正在为账号 <b>{safe_name}</b> 添加凭证。两步完成后即可关闭本页。</div>
  </div>
  <div class="card">
    <h2>第 1 步 · 打开助手并分享</h2>
    <ol>
      <li>点下方按钮唤起 DNF 助手并直达三国活动页（没反应就手动打开助手）</li>
      <li>在活动页点「分享」，复制带 userId/token 的链接</li>
      <li>回到本页，把链接粘贴到下面第 2 步</li>
    </ol>
    <div style="margin-top:12px">
      <button id="openApp">打开 DNF 助手</button>
    </div>
    <div class="muted" style="margin-top:10px">唤起地址（打不开助手时可修改）：</div>
    <input id="scheme" value="{safe_scheme}" placeholder="intent://#Intent;package=...;end">
  </div>
  <div class="card">
    <h2>第 2 步 · 粘贴链接并提交</h2>
    <textarea id="url" placeholder="粘贴助手分享得到的完整链接"></textarea>
    <div style="margin-top:10px"><button id="submit">提交并写入凭证</button></div>
    <div class="msg" id="msg"></div>
  </div>
</div>
<script>
const TOKEN = {json.dumps(token)};
const SUBMIT = {json.dumps(_SUBMIT_PATH)};
const msg = document.getElementById('msg');
const schemeInput = document.getElementById('scheme');
const saved = localStorage.getItem('dnf_helper_scheme');
if (saved) schemeInput.value = saved;
document.getElementById('openApp').onclick = () => {{
  const value = schemeInput.value.trim();
  if (value) localStorage.setItem('dnf_helper_scheme', value);
  window.location.href = value;
}};
document.getElementById('submit').onclick = async () => {{
  const url = document.getElementById('url').value.trim();
  msg.className = 'msg';
  if (!url) {{ msg.textContent = '请先粘贴分享链接'; msg.classList.add('err'); return; }}
  if (url.length > {_MAX_URL_LENGTH}) {{
    msg.textContent = '链接过长'; msg.classList.add('err'); return;
  }}
  msg.textContent = '正在提交…';
  try {{
    const resp = await fetch(SUBMIT, {{
      method: 'POST', headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{token: TOKEN, url: url}})
    }});
    const data = await resp.json();
    if (data.ok) {{
      msg.textContent = '已写入凭证：' + data.keys.join('、');
      msg.classList.add('ok');
    }} else {{
      msg.textContent = data.error || '写入失败';
      msg.classList.add('err');
    }}
  }} catch (e) {{
    msg.textContent = '网络错误：' + e;
    msg.classList.add('err');
  }}
}};
</script>
</body>
</html>"""


def relay_page_html(token: str, settings: Settings) -> tuple[str, int]:
    """校验令牌并渲染中间页，返回 (html, status_code)；供主服务与局域网回填监听复用。"""
    try:
        account_id = verify_token(token, settings)
    except ValueError as exc:
        return f"<h3>二维码无效：{_escape(str(exc))}</h3>", 400
    account = get_account(account_id)
    if account is None:
        return "<h3>账号不存在，请在电脑上重新生成二维码</h3>", 400
    scheme = settings.helper_app_scheme.strip() or _DEFAULT_SCHEME
    return render_relay_page(token, account.name, scheme), 200


def handle_relay_page(request: Request, settings: Settings) -> HTMLResponse:
    """中间页 GET 处理：校验令牌并渲染两步页面。"""
    body, status = relay_page_html(request.query_params.get("t", ""), settings)
    return HTMLResponse(body, status_code=status)


def submit_relay_payload(body: Any, settings: Settings) -> tuple[dict[str, Any], int]:
    """校验提交体并写入助手凭证，返回 (JSON 负载, status_code)。"""
    if not isinstance(body, dict):
        return {"ok": False, "error": "请求格式错误"}, 400
    token = body.get("token", "")
    url = body.get("url", "")
    if not isinstance(token, str) or not isinstance(url, str):
        return {"ok": False, "error": "参数错误"}, 400
    if len(url) > _MAX_URL_LENGTH:
        return {"ok": False, "error": "链接过长"}, 400
    try:
        account_id = verify_token(token, settings)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 400
    try:
        imported = parse_helper_share_url(url)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}, 400
    for key, value in imported.items():
        services.set_credential_value(account_id, key, value, settings)
    # 手机端提交后，电脑端回填弹窗自动关闭、页面自动刷新登录态并提示
    state.notify_relay_submitted(account_id)
    state.notify_credential_updated("助手凭证已回填，页面已自动刷新")
    return {"ok": True, "keys": sorted(imported)}, 200


async def handle_submit(request: Request, settings: Settings) -> JSONResponse:
    """提交接口 POST 处理：校验令牌 → 解析分享链接 → 写入凭证。"""
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
    payload, status = submit_relay_payload(body, settings)
    return JSONResponse(payload, status_code=status)


class _RelayRequestHandler(BaseHTTPRequestHandler):
    """只服务回填两条路由的最小 HTTP 处理器（标准库，不暴露任何 UI 路由）。"""

    server_version = "DnfShareRelay/1.0"
    settings: Settings

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        logger.debug("share-relay %s", format % args)

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload: dict[str, Any], status: int) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, "application/json; charset=utf-8", data)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != _RELAY_PATH:
            self._send(404, "text/plain; charset=utf-8", b"not found")
            return
        token = parse_qs(parsed.query).get("t", [""])[0]
        body, status = relay_page_html(token, self.settings)
        self._send(status, "text/html; charset=utf-8", body.encode("utf-8"))

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != _SUBMIT_PATH:
            self._send_json({"ok": False, "error": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > _MAX_SUBMIT_BODY:
            self._send_json({"ok": False, "error": "请求格式错误"}, 400)
            return
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json({"ok": False, "error": "请求格式错误"}, 400)
            return
        payload, status = submit_relay_payload(body, self.settings)
        self._send_json(payload, status)


def start_lan_relay(settings: Settings, host: str, ui_port: int) -> int | None:
    """主服务只监听回环时，额外在 ``0.0.0.0`` 起仅含回填路由的小监听。

    返回回填监听端口；主服务本身已监听非回环地址（如 ``--host 0.0.0.0``）时
    直接复用主服务端口，返回 ``None``。优先用 ``DNF_SHARE_RELAY_PORT``（0 为
    自动取 ``ui_port + 1``），端口占用时向上找空闲端口。
    """
    global _runtime_relay_port, _relay_server
    if not _is_loopback_host(host):
        return None
    if _relay_server is not None:
        _runtime_relay_port = int(_relay_server.server_address[1])
        return _runtime_relay_port
    preferred = int(getattr(settings, "share_relay_port", 0) or 0) or (ui_port + 1)
    handler = type("_BoundRelayHandler", (_RelayRequestHandler,), {"settings": settings})
    server: ThreadingHTTPServer | None = None
    for offset in range(_RELAY_PORT_SPAN):
        candidate = preferred + offset
        if candidate > 65535:
            break
        try:
            server = ThreadingHTTPServer(("0.0.0.0", candidate), handler)
            break
        except OSError:
            continue
    if server is None:
        logger.warning(
            "扫码回填监听启动失败（端口 %s 起均被占用），手机将无法访问回填页面", preferred
        )
        return None
    server.daemon_threads = True
    _relay_server = server
    _runtime_relay_port = int(server.server_address[1])
    threading.Thread(target=server.serve_forever, name="share-relay", daemon=True).start()
    return _runtime_relay_port


def stop_lan_relay() -> None:
    """停止回填小监听并清空状态（测试与进程收尾用）。"""
    global _runtime_relay_port, _relay_server
    server = _relay_server
    _relay_server = None
    _runtime_relay_port = None
    if server is not None:
        server.shutdown()
        server.server_close()


def register_routes(settings: Settings) -> None:
    """在 NiceGUI 的 FastAPI app 上注册中间页与提交接口（幂等）。"""
    from nicegui import app

    @app.get(_RELAY_PATH, response_class=HTMLResponse)
    def _relay_page(request: Request) -> HTMLResponse:
        return handle_relay_page(request, settings)

    @app.post(_SUBMIT_PATH)
    async def _submit(request: Request) -> JSONResponse:
        return await handle_submit(request, settings)
