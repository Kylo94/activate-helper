"""QC/AMS 托管通道通用化测试（纯本地假 HTTP，不触网）。"""

from __future__ import annotations

from typing import Any, cast
from urllib.parse import parse_qs, urlparse

from app.activities import ide
from app.activities.base import ActivityContext
from app.activities.errors import ActivityError, ErrorKind
from app.http.client import HttpClient
from app.http.qc_ams import (
    AUTH_NONE,
    AUTH_QC,
    AUTH_SKEY,
    ide_extra_params,
    mirror_cookie_domains,
    resolve_ams_auth,
)
from app.http.tencent import (
    AMS_COOKIE_DOMAINS,
    DNF_AMS_TARGET_APPID,
    DNF_DJC_APPID,
    MOCK_G_TK_SKEY,
    build_aci_trusteeship_url,
    build_headers,
    calc_g_tk,
)
from app.services.role_binding import RoleBindingService

UIN = "o903467977"
SKEY = "@expired_skey"
OPENID = "A1B2C3D4E5F6"
TOKEN = "QC_ACCESS_TOKEN"
DEVICE_ID = "a" * 64


class _FakeHttp:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.form_calls: list[tuple[str, dict[str, str], dict[str, str]]] = []
        self.text_calls: list[tuple[str, dict[str, str]]] = []

    def post_form(
        self, url: str, data: dict[str, str], headers: dict[str, str]
    ) -> dict[str, Any]:
        self.form_calls.append((url, data, headers))
        return {"iRet": "0", "sMsg": "ok"}

    def get_text(self, url: str, headers: dict[str, str]) -> str:
        self.text_calls.append((url, headers))
        return self.text


def _ctx(**kwargs: Any) -> ActivityContext:
    defaults: dict[str, Any] = {
        "account": cast("Any", None),
        "uin": UIN,
        "skey": "",
        "openid": OPENID,
        "access_token": TOKEN,
        "device_id": DEVICE_ID,
        "http": cast("HttpClient", _FakeHttp()),
    }
    defaults.update(kwargs)
    return ActivityContext(**defaults)


def test_resolve_ams_auth_prefers_skey() -> None:
    auth = resolve_ams_auth(
        uin=UIN, skey=SKEY, device_id=DEVICE_ID, openid=OPENID, access_token=TOKEN
    )
    assert auth.mode == AUTH_SKEY
    assert auth.g_tk == calc_g_tk(SKEY)
    assert auth.headers == build_headers(UIN, SKEY, DEVICE_ID)


def test_resolve_ams_auth_falls_back_to_qc() -> None:
    auth = resolve_ams_auth(
        uin=UIN, skey="", device_id=DEVICE_ID, openid=OPENID, access_token=TOKEN
    )
    assert auth.mode == AUTH_QC
    assert auth.g_tk == calc_g_tk(MOCK_G_TK_SKEY)
    assert DNF_DJC_APPID == "1101958653"
    assert f"acctype=qc; appid={DNF_DJC_APPID}" in auth.cookie
    assert f"openid={OPENID}; access_token={TOKEN}" in auth.cookie
    assert auth.headers["Cookie"] == auth.cookie
    assert auth.qc is not None and auth.qc.ready
    assert set(auth.qc.mirror_cookies()) == set(AMS_COOKIE_DOMAINS)
    assert mirror_cookie_domains(OPENID, TOKEN) == auth.qc.mirror_cookies()


def test_resolve_ams_auth_none_without_credentials() -> None:
    auth = resolve_ams_auth(uin=UIN, skey="", device_id=DEVICE_ID)
    assert auth.mode == AUTH_NONE
    assert not auth.ready
    assert auth.headers == {}


def test_ide_extra_params_only_for_qc() -> None:
    skey_auth = resolve_ams_auth(uin=UIN, skey=SKEY, device_id=DEVICE_ID)
    assert ide_extra_params(skey_auth) == {}
    qc_auth = resolve_ams_auth(
        uin=UIN, skey="", device_id=DEVICE_ID, openid=OPENID, access_token=TOKEN
    )
    assert ide_extra_params(qc_auth) == {"needGopenid": "1", "isPreengage": "1"}
    assert ide_extra_params(qc_auth, {"needGopenid": "0"}) == {
        "needGopenid": "0",
        "isPreengage": "1",
    }


def test_ide_client_op_uses_qc_when_skey_missing() -> None:
    fake = _FakeHttp()
    client = ide.IdeClient(
        http=cast("Any", fake),
        activity_id="59_25Jkod",
        act_url="https://dnf.qq.com/cp/demo/",
        uin=UIN,
        skey="",
        openid=OPENID,
        access_token=TOKEN,
        device_id=DEVICE_ID,
    )
    client._token = lambda _: "TOKEN"  # type: ignore[method-assign]
    assert client.op("646571", "测试领取")["iRet"] == "0"
    _, data, headers = fake.form_calls[0]
    assert data["needGopenid"] == "1"
    assert data["isPreengage"] == "1"
    assert f"acctype=qc; appid={DNF_DJC_APPID}" in headers["Cookie"]
    assert f"access_token={TOKEN}" in headers["Cookie"]


def test_ide_client_op_raises_login_invalid_without_any_auth() -> None:
    client = ide.IdeClient(
        http=cast("Any", _FakeHttp()),
        activity_id="59_25Jkod",
        act_url="https://dnf.qq.com/cp/demo/",
        uin=UIN,
        skey="",
        device_id=DEVICE_ID,
    )
    client._token = lambda _: "TOKEN"  # type: ignore[method-assign]
    try:
        client.op("646571", "测试领取")
    except ActivityError as exc:
        assert exc.kind == ErrorKind.LOGIN_INVALID
    else:
        raise AssertionError("无凭证时应抛出 LOGIN_INVALID")


def test_aci_trusteeship_url_has_required_params() -> None:
    url = build_aci_trusteeship_url(
        area_id="1",
        area_name="广东",
        service_id="11",
        service_name="广东一区",
        callback="cb123",
        openid=OPENID,
        access_token=TOKEN,
    )
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    assert parsed.netloc == "comm.aci.game.qq.com"
    assert params["sAMSTrusteeship"] == ["1"]
    assert params["sAMSSourceAppId"] == [DNF_DJC_APPID]
    assert params["sAMSTargetAppId"] == [DNF_AMS_TARGET_APPID]
    assert params["sAMSAppOpenId"] == [OPENID]
    assert params["sAMSAccessToken"] == [TOKEN]
    assert params["needGopenid"] == ["1"]
    assert params["openid"] == ["<sAMSGameOpenId>"]


def test_role_binding_proof_uses_trusteeship_without_skey() -> None:
    role_text = "cb123({checkparam:'CP',md5str:'MD5',data:'10001 角色名 1252 0|10002 其他 1 0'});"
    fake = _FakeHttp(role_text)
    ctx = _ctx(http=cast("Any", fake))
    from app.services.role_binding import DnfRole

    role = DnfRole(
        role_id="10001",
        role_name="角色名",
        service_id="11",
        service_name="广东一区",
        area_id="1",
        area_name="广东",
    )
    proven = RoleBindingService(ctx)._fetch_proof(role)
    assert proven.checkparam == "CP" and proven.md5str == "MD5"
    assert proven.force_id == "1252"
    url, headers = fake.text_calls[0]
    assert "sAMSTrusteeship=1" in url
    assert f"appid={DNF_DJC_APPID}" in headers["Cookie"]


def test_configured_ide_activity_declares_skey_or_qc() -> None:
    from app.activities.registry import all_activities

    by_code = {a.code: a for a in all_activities()}
    for code in ("dnf_bind_phone", "dnf_recall_guide"):
        assert by_code[code].session_requirements() == ("skey|qc",)
    # 远程缓存的收费 IDE 活动未声明 required_sessions 时同样默认 skey|qc，
    # 不能再落到基类默认的 ("skey",) 被预检直接拦截（dnf_luodiye）。
    from app.activities.configured_ide import ConfiguredIdeActivity

    class _CachedIde(ConfiguredIdeActivity):
        code = "fake_cached_ide"
        config = {"engine": "ide", "activity_id": "x", "url": "https://x/"}

    assert _CachedIde.session_requirements() == ("skey|qc",)
