"""扫码回填：令牌签名、二维码、中间页与提交接口测试。"""

from __future__ import annotations

import base64
import time
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.testclient import TestClient

from app.accounts import create_account
from app.config import Settings
from app.db import ensure_schema, init_db
from app.ui import services, share_relay


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        secret_key="a-strong-test-secret-key-123456",
        database_url=f"sqlite:///{tmp_path / 'relay.db'}",
    )


def test_token_roundtrip_and_expiry(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    token = share_relay.make_token(42, settings)
    assert share_relay.verify_token(token, settings) == 42

    with pytest.raises(ValueError, match="签名"):
        share_relay.verify_token(token + "x", settings)
    with pytest.raises(ValueError, match="不完整"):
        share_relay.verify_token("bad-token", settings)

    raw, _ = token.rsplit(".", 1)
    payload = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode()
    account, exp = payload.split(":", 1)
    assert int(exp) > int(time.time())

    expired_raw = base64.urlsafe_b64encode(
        f"{account}:{int(time.time()) - 1}".encode()
    ).decode().rstrip("=")
    expired = f"{expired_raw}.{share_relay._sign(expired_raw, settings.secret_key)}"
    with pytest.raises(ValueError, match="过期"):
        share_relay.verify_token(expired, settings)


def test_detect_lan_ip_skips_docker_vpn() -> None:
    """Docker/VPN 虚拟网卡不能盖过真实局域网地址（172/回环/网关地址降级）。"""
    # VPN utun 抢了默认路由，UDP 探测拿到 172.20.0.1，但 hostname 解析是 192.168
    assert share_relay._pick_best_lan_ip(["172.20.0.1", "192.168.31.127"]) == "192.168.31.127"
    # 物理网卡候选在前，桥接网关地址 .0 降级
    assert share_relay._pick_best_lan_ip(["192.168.31.127", "192.168.139.3"]) == "192.168.31.127"
    # 10 段优先于 172 段
    assert share_relay._pick_best_lan_ip(["172.17.0.1", "10.0.0.5"]) == "10.0.0.5"
    # 全是不可用地址时回退回环
    assert share_relay._pick_best_lan_ip(["127.0.0.1", "169.254.1.2", "bad"]) == "127.0.0.1"
    assert share_relay._score_lan_ip("192.168.31.127") > share_relay._score_lan_ip("172.20.0.1")


def test_relay_url_and_qrcode(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    settings = settings.model_copy(update={"share_relay_host": "192.168.1.9:9999"})
    url = share_relay.build_relay_url(7, settings)
    assert url.startswith("http://192.168.1.9:9999/share-relay?t=")
    svg = share_relay.qrcode_svg(url)
    assert "<svg" in svg and "</svg>" in svg


def test_relay_page_and_submit(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    init_db(settings.database_url)
    ensure_schema()
    account_id = create_account(name="测试号")
    assert account_id is not None

    token = share_relay.make_token(account_id, settings)
    app = FastAPI()

    @app.get("/share-relay", response_class=HTMLResponse)
    def page(request: Request) -> HTMLResponse:
        return share_relay.handle_relay_page(request, settings)

    @app.post("/api/share-relay/submit")
    async def submit(request: Request) -> JSONResponse:
        return await share_relay.handle_submit(request, settings)

    client = TestClient(app)
    page_resp = client.get(f"/share-relay?t={token}")
    assert page_resp.status_code == 200
    assert "第 1 步" in page_resp.text
    assert "第 2 步" in page_resp.text
    assert "测试号" in page_resp.text
    assert client.get("/share-relay?t=bad").status_code == 400

    link = "https://dnf.qq.com/act/?userId=100&token=abc&uniqueRoleId=200"
    resp = client.post("/api/share-relay/submit", json={"token": token, "url": link})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert resp.json()["keys"] == ["helper_roleId", "helper_token", "helper_userId"]

    creds = services.list_credential_values(account_id, settings)
    assert creds["helper_userId"] == "100"
    assert creds["helper_token"] == "abc"

    bad = client.post("/api/share-relay/submit", json={"token": token, "url": "https://x.com/?a=1"})
    assert bad.status_code == 400
    assert bad.json()["ok"] is False


def test_wechat_relay_url_and_page(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    settings = settings.model_copy(update={"share_relay_host": "1.2.3.4:8080"})
    url = share_relay.build_wechat_relay_url(9, settings)
    assert url.startswith("http://1.2.3.4:8080/wechat-relay?t=")
    assert "<svg" in share_relay.qrcode_svg(url)

    init_db(settings.database_url)
    ensure_schema()
    account_id = create_account(name="微信号")
    assert account_id is not None
    token = share_relay.make_token(account_id, settings)
    app = FastAPI()

    @app.get("/wechat-relay", response_class=HTMLResponse)
    def page(request: Request) -> HTMLResponse:
        return share_relay.handle_wechat_relay_page(request, settings)

    @app.post("/api/wechat-relay/submit")
    async def submit(request: Request) -> JSONResponse:
        return await share_relay.handle_wechat_submit(request, settings)

    client = TestClient(app)
    page_resp = client.get(f"/wechat-relay?t={token}")
    assert page_resp.status_code == 200
    assert "第 1 步" in page_resp.text
    assert "第 2 步" in page_resp.text
    assert "微信号" in page_resp.text
    assert "realnameversion=1" in page_resp.text
    # 默认活动链接必须带签到有礼的 kid，否则打开的不是活动页
    assert "A1Obt6ah6" in page_resp.text
    assert client.get("/wechat-relay?t=bad").status_code == 400


def test_wechat_relay_submit(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    init_db(settings.database_url)
    ensure_schema()
    account_id = create_account(name="微信号2")
    assert account_id is not None
    token = share_relay.make_token(account_id, settings)
    app = FastAPI()

    @app.post("/api/wechat-relay/submit")
    async def submit(request: Request) -> JSONResponse:
        return await share_relay.handle_wechat_submit(request, settings)

    client = TestClient(app)
    # 无票据的分享链接必须被拒绝，不能写进凭证
    bad = client.post(
        "/api/wechat-relay/submit",
        json={"token": token, "url": "https://game.weixin.qq.com/x?aid=658894"},
    )
    assert bad.status_code == 400
    assert "缺少鉴权参数" in bad.json()["error"]

    link = (
        "https://game.weixin.qq.com/cgi-bin/h5/lite/circlecenter/index.html"
        "?aid=658894&uin=abc&key=def&pass_ticket=ghi&exportkey=jkl"
    )
    resp = client.post("/api/wechat-relay/submit", json={"token": token, "url": link})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert resp.json()["keys"] == ["exportkey", "key", "pass_ticket", "uin"]

    creds = services.list_credential_values(account_id, settings)
    assert creds["wechat_game_url"] == link
