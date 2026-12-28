"""扫码回填：令牌签名、二维码、中间页与提交接口测试。"""

from __future__ import annotations

import base64
import http.client
import json
import socket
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


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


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


def test_relay_url_uses_lan_ip_and_relay_port_when_ui_listens_loopback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Web UI 只监听 127.0.0.1 时，二维码不能再写回环地址，应指向局域网 IP + 回填端口。"""
    monkeypatch.setattr(share_relay, "_runtime_host", "127.0.0.1")
    monkeypatch.setattr(share_relay, "_runtime_port", 8080)
    monkeypatch.setattr(share_relay, "_runtime_relay_port", 8081)
    monkeypatch.setattr(share_relay, "_detect_lan_ip", lambda: "192.168.31.31")

    settings = _settings(tmp_path)
    url = share_relay.build_relay_url(7, settings)
    assert url.startswith("http://192.168.31.31:8081/share-relay?t=")
    assert share_relay.relay_base_url(settings) == "http://192.168.31.31:8081"

    # 主服务监听 0.0.0.0 时沿用主端口，不改用回填端口
    monkeypatch.setattr(share_relay, "_runtime_host", "0.0.0.0")
    monkeypatch.setattr(share_relay, "_runtime_relay_port", None)
    assert share_relay.relay_base_url(settings) == "http://192.168.31.31:8080"


def test_start_lan_relay_only_when_ui_loopback(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    assert share_relay.start_lan_relay(settings, "0.0.0.0", 8080) is None
    assert share_relay.start_lan_relay(settings, "192.168.31.31", 8080) is None


def test_lan_relay_serves_only_relay_routes(tmp_path: Path) -> None:
    """回环监听模式下额外回填监听可完成中间页打开与链接提交，且只开放回填路由。"""
    port = _free_port()
    settings = _settings(tmp_path).model_copy(update={"share_relay_port": port})
    init_db(settings.database_url)
    ensure_schema()
    account_id = create_account(name="回填测试号")
    assert account_id is not None
    token = share_relay.make_token(account_id, settings)

    try:
        started = share_relay.start_lan_relay(settings, "127.0.0.1", 18080)
        assert started == port
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

        conn.request("GET", f"/share-relay?t={token}")
        page = conn.getresponse()
        body = page.read().decode("utf-8")
        assert page.status == 200
        assert "第 1 步" in body and "回填测试号" in body

        conn.request("GET", "/")
        root = conn.getresponse()
        root.read()
        assert root.status == 404

        link = "https://dnf.qq.com/act/?userId=100&token=abc&uniqueRoleId=200"
        payload = json.dumps({"token": token, "url": link})
        conn.request(
            "POST",
            "/api/share-relay/submit",
            body=payload,
            headers={"Content-Type": "application/json"},
        )
        submitted = conn.getresponse()
        result = json.loads(submitted.read().decode("utf-8"))
        assert submitted.status == 200
        assert result["ok"] is True
        assert result["keys"] == ["helper_roleId", "helper_token", "helper_userId"]

        conn.request("POST", "/api/private", body=b"{}")
        private = conn.getresponse()
        private.read()
        assert private.status == 404

        creds = services.list_credential_values(account_id, settings)
        assert creds["helper_userId"] == "100"
        assert creds["helper_token"] == "abc"
        conn.close()
    finally:
        share_relay.stop_lan_relay()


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


def test_no_wechat_relay_routes_registered() -> None:
    """Web 端已去掉微信登录，不应再注册微信回填中间页与提交接口。"""
    source = Path(share_relay.__file__).read_text(encoding="utf-8")
    assert "/wechat-relay" not in source
    assert "/api/wechat-relay/submit" not in source
