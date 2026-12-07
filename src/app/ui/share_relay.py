"""扫码回填凭证：PC 生成二维码 → 手机中间页两步操作 → 写回账号。

提供两条渠道，共享同一套 HMAC 令牌 / 二维码 / 中间页框架：

* 助手凭证：中间页唤起助手 App，用户分享链接后粘贴，走 ``parse_helper_share_url``；
* 微信游戏票据：中间页跳转微信活动 H5，用户复制带票据的当前页 URL 后粘贴，
  走 ``parse_wechat_game_url``。两者都因凭证只能在手机端产生、难以传回 PC 而存在。

本模块只负责：

1. 生成绑定账号、带过期时间的 HMAC 签名令牌（二维码内容）；
2. 渲染手机端轻量中间页（纯 HTML，无需 websocket）；
3. 提供提交接口，校验令牌后解析链接并写入凭证。

局域网访问地址默认取本机网卡 IP + UI 端口，可用 ``DNF_SHARE_RELAY_HOST`` 覆盖；
服务器部署时把它设成公网地址即可让手机访问。助手唤起按钮默认用官方活动页 scheme，
可用 ``DNF_HELPER_APP_SCHEME`` 覆盖；微信活动页入口可用 ``DNF_WECHAT_ACT_URL`` 覆盖，
页面上也允许手动输入。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import io
import json
import socket
import time
from urllib.parse import quote

import segno
from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse

from app.accounts import get_account
from app.config import Settings
from app.sessions.helper_link import parse_helper_share_url
from app.ui import services, state

_RELAY_PATH = "/share-relay"
_SUBMIT_PATH = "/api/share-relay/submit"
_WECHAT_RELAY_PATH = "/wechat-relay"
_WECHAT_SUBMIT_PATH = "/api/wechat-relay/submit"
# 取自 https://dnf.txmmp.cn/ 官方活动页「点击跳转助手」按钮：唤起 App 并直达三国活动页。
_DEFAULT_SCHEME = (
    "dnfgamehelper://webopenapi/startapp?action=20002&gameId=1006"
    "&url=https://game.bilibili.com/nslg/gw/h5/"
)
# 微信活动 H5 入口：必须带完整的 act_query_str（含签到有礼的 kid），否则打开的
# 只是圈子首页 / LiteApp，既看不到「签到有礼」，右上角也没有普通 H5 的复制链接菜单。
# realnameversion=1 让页面留在普通 WebView 而非 LiteApp，这样复制的当前页 URL 才带票据。
_WECHAT_ACT_KID = (
    "A1Obt6ah6RdLSO8M1TOMAhr8yX04iwB5qC8iJ_1WiKYIdu0tRq7LUr79GZL8Ws46wNgG5x2Sj3Jm1ofhYzkipw-v2"
)
_DEFAULT_WECHAT_ACT_URL = (
    "https://game.weixin.qq.com/cgi-bin/h5/lite/circlecenter/index.html"
    "?ssid=203&appid=wx59d0befe3cd8bedb&tab_id=162375&wxag_act_id=658894"
    "&wxag_act_type=3&realnameversion=1"
    "&act_query_str=%7B%22bid%22%3A%22acs_page%22%2C%22aid%22%3A%22658894%22%2C"
    "%22pid%22%3A0%2C%22kid%22%3A%22"
    + _WECHAT_ACT_KID
    + "%22%7D"
)
_TOKEN_TTL_SECONDS = 30 * 60
_MAX_URL_LENGTH = 8192

_runtime_host = ""
_runtime_port = 8080


def configure(host: str, port: int) -> None:
    """由 UI 启动时写入实际监听端口，供二维码生成使用。"""
    global _runtime_host, _runtime_port
    _runtime_host = host
    _runtime_port = port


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
    """返回手机可访问的助手基础地址，如 ``http://192.168.1.10:8080``。"""
    override = getattr(settings, "share_relay_host", "").strip()
    if override:
        return override.rstrip("/") if override.startswith("http") else f"http://{override.rstrip('/')}"
    host = _runtime_host if _runtime_host not in ("", "0.0.0.0") else _detect_lan_ip()
    actual_port = port if port is not None else _runtime_port
    return f"http://{host}:{actual_port}"


def build_relay_url(account_id: int, settings: Settings, *, port: int | None = None) -> str:
    """生成二维码内容：带签名令牌的中间页 URL。"""
    token = make_token(account_id, settings)
    return f"{relay_base_url(settings, port=port)}{_RELAY_PATH}?t={quote(token)}"


def build_wechat_relay_url(
    account_id: int, settings: Settings, *, port: int | None = None
) -> str:
    """生成微信票据回填二维码内容：带签名令牌的微信中间页 URL。"""
    token = make_token(account_id, settings)
    return f"{relay_base_url(settings, port=port)}{_WECHAT_RELAY_PATH}?t={quote(token)}"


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


def render_wechat_relay_page(token: str, account_name: str, act_url: str) -> str:
    """渲染手机端微信票据中间页：跳转微信活动页 → 复制带票据 URL 回填。"""
    safe_name = _escape(account_name)
    safe_act_url = _escape(act_url)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>微信游戏票据回填</title>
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
    <h1>微信游戏票据回填</h1>
    <div class="muted">正在为账号 <b>{safe_name}</b> 导入微信游戏票据。
      两步完成后即可关闭本页。</div>
  </div>
  <div class="card">
    <h2>第 1 步 · 在微信里打开活动页</h2>
    <ol>
      <li>点「打开签到有礼」进入 DNF 游戏圈活动页</li>
      <li>点右上角「… → 复制链接」复制当前页链接</li>
      <li>回到本页，把链接粘贴到下面第 2 步</li>
    </ol>
    <div class="muted" style="margin-top:10px">活动页地址（已指向签到有礼，如有变化可修改）：</div>
    <input id="actUrl" value="{safe_act_url}" placeholder="微信活动 H5 地址">
    <div style="margin-top:10px"><button id="openAct" class="ghost">打开签到有礼</button></div>
    <div class="muted" style="margin-top:8px">
      必须在微信内置浏览器打开；普通浏览器不会注入票据，复制的链接无法使用。
      若页面跳到 LiteApp 导致没有复制链接菜单，请把地址末尾的 wechat_pkgid 参数删掉再打开。
    </div>
  </div>
  <div class="card">
    <h2>第 2 步 · 提交票据</h2>
    <textarea id="url" placeholder="粘贴微信「… → 复制链接」得到的完整链接"></textarea>
    <div style="margin-top:10px"><button id="submit">提交并写入票据</button></div>
    <div class="msg" id="msg"></div>
  </div>
</div>
<script>
const TOKEN = {json.dumps(token)};
const SUBMIT = {json.dumps(_WECHAT_SUBMIT_PATH)};
const msg = document.getElementById('msg');
const urlBox = document.getElementById('url');
document.getElementById('openAct').onclick = () => {{
  const value = document.getElementById('actUrl').value.trim();
  if (value) window.location.href = value;
}};

async function submitUrl(url) {{
  if (!url) {{ msg.textContent = '请先粘贴链接'; msg.className = 'msg err'; return false; }}
  if (url.length > {_MAX_URL_LENGTH}) {{
    msg.textContent = '链接过长'; msg.className = 'msg err'; return false;
  }}
  msg.textContent = '正在校验并提交…'; msg.className = 'msg';
  try {{
    const resp = await fetch(SUBMIT, {{
      method: 'POST', headers: {{'Content-Type': 'application/json'}},
      body: JSON.stringify({{token: TOKEN, url: url}})
    }});
    const data = await resp.json();
    if (data.ok) {{
      msg.textContent = '已保存微信票据（' + data.keys.join('、') + '），可关闭本页';
      msg.className = 'msg ok';
      return true;
    }}
    msg.textContent = data.error || '写入失败'; msg.className = 'msg err';
  }} catch (e) {{
    msg.textContent = '网络错误：' + e; msg.className = 'msg err';
  }}
  return false;
}}
document.getElementById('submit').onclick = () => submitUrl(urlBox.value.trim());
</script>
</body>
</html>"""


def handle_relay_page(request: Request, settings: Settings) -> HTMLResponse:
    """中间页 GET 处理：校验令牌并渲染两步页面。"""
    token = request.query_params.get("t", "")
    try:
        account_id = verify_token(token, settings)
    except ValueError as exc:
        return HTMLResponse(f"<h3>二维码无效：{_escape(str(exc))}</h3>", status_code=400)
    account = get_account(account_id)
    if account is None:
        return HTMLResponse("<h3>账号不存在，请在电脑上重新生成二维码</h3>", status_code=400)
    scheme = settings.helper_app_scheme.strip() or _DEFAULT_SCHEME
    return HTMLResponse(render_relay_page(token, account.name, scheme))


def handle_wechat_relay_page(request: Request, settings: Settings) -> HTMLResponse:
    """微信票据中间页 GET 处理：校验令牌并渲染两步页面。"""
    token = request.query_params.get("t", "")
    try:
        account_id = verify_token(token, settings)
    except ValueError as exc:
        return HTMLResponse(f"<h3>二维码无效：{_escape(str(exc))}</h3>", status_code=400)
    account = get_account(account_id)
    if account is None:
        return HTMLResponse("<h3>账号不存在，请在电脑上重新生成二维码</h3>", status_code=400)
    act_url = (getattr(settings, "wechat_act_url", "") or "").strip() or _DEFAULT_WECHAT_ACT_URL
    return HTMLResponse(render_wechat_relay_page(token, account.name, act_url))


async def handle_submit(request: Request, settings: Settings) -> JSONResponse:
    """提交接口 POST 处理：校验令牌 → 解析分享链接 → 写入凭证。"""
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
    token = body.get("token", "")
    url = body.get("url", "")
    if not isinstance(token, str) or not isinstance(url, str):
        return JSONResponse({"ok": False, "error": "参数错误"}, status_code=400)
    if len(url) > _MAX_URL_LENGTH:
        return JSONResponse({"ok": False, "error": "链接过长"}, status_code=400)
    try:
        account_id = verify_token(token, settings)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    try:
        imported = parse_helper_share_url(url)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    for key, value in imported.items():
        services.set_credential_value(account_id, key, value, settings)
    # 手机端提交后，PC 端无需手动刷新即可看到渠道状态变化
    state.notify_credential_updated("助手凭证已回填，页面已自动刷新")
    return JSONResponse({"ok": True, "keys": sorted(imported)})


async def handle_wechat_submit(request: Request, settings: Settings) -> JSONResponse:
    """微信票据提交接口：校验令牌 → 解析票据 → 写入 wechat_game_url。"""
    try:
        body = await request.json()
    except (ValueError, UnicodeDecodeError):
        return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
    token = body.get("token", "")
    url = body.get("url", "")
    if not isinstance(token, str) or not isinstance(url, str):
        return JSONResponse({"ok": False, "error": "参数错误"}, status_code=400)
    if len(url) > _MAX_URL_LENGTH:
        return JSONResponse({"ok": False, "error": "链接过长"}, status_code=400)
    try:
        account_id = verify_token(token, settings)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    from app.activities.wechat_acs_common import parse_wechat_game_url

    try:
        auth = parse_wechat_game_url(url)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    services.set_credential_value(account_id, "wechat_game_url", url, settings)
    state.notify_credential_updated("微信游戏票据已回填，页面已自动刷新")
    return JSONResponse({"ok": True, "keys": sorted(auth)})


def register_routes(settings: Settings) -> None:
    """在 NiceGUI 的 FastAPI app 上注册中间页与提交接口（幂等）。"""
    from nicegui import app

    @app.get(_RELAY_PATH, response_class=HTMLResponse)
    def _relay_page(request: Request) -> HTMLResponse:
        return handle_relay_page(request, settings)

    @app.post(_SUBMIT_PATH)
    async def _submit(request: Request) -> JSONResponse:
        return await handle_submit(request, settings)

    @app.get(_WECHAT_RELAY_PATH, response_class=HTMLResponse)
    def _wechat_relay_page(request: Request) -> HTMLResponse:
        return handle_wechat_relay_page(request, settings)

    @app.post(_WECHAT_SUBMIT_PATH)
    async def _wechat_submit(request: Request) -> JSONResponse:
        return await handle_wechat_submit(request, settings)
