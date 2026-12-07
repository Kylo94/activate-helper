"""道聚城票据复用为心悦票据的离线验证。"""

import pytest

from app.activities.xinyue_wpe_common import WPE_APPIDS
from app.sessions.credential_reuse import DJC_APPID, ReuseError, xinyue_from_djc


def test_reuse_happy_path() -> None:
    result = xinyue_from_djc(
        {"openid": "DF700FB66E64", "access_token": "B0826D079B28", "appid": DJC_APPID}
    )
    assert result == {"xy_openid": "DF700FB66E64", "xy_token": "B0826D079B28"}


def test_reuse_accepts_historical_xinyue_appid() -> None:
    # 历史心悦 appid 也在 WPE 网关接受列表里，允许复用。
    result = xinyue_from_djc(
        {"openid": "OID", "access_token": "TOK", "appid": WPE_APPIDS[1]}
    )
    assert result == {"xy_openid": "OID", "xy_token": "TOK"}


def test_reuse_allows_missing_appid() -> None:
    # 源凭证来自可信的道聚城 login_sessions，未保存 appid 时按来源可信放行。
    result = xinyue_from_djc({"openid": "OID", "access_token": "TOK"})
    assert result["xy_openid"] == "OID"


def test_reuse_rejects_unknown_appid() -> None:
    with pytest.raises(ReuseError, match="appid=999"):
        xinyue_from_djc({"openid": "OID", "access_token": "TOK", "appid": "999"})


def test_reuse_rejects_missing_openid() -> None:
    with pytest.raises(ReuseError, match="openid"):
        xinyue_from_djc({"access_token": "TOK", "appid": DJC_APPID})


def test_reuse_rejects_missing_token() -> None:
    with pytest.raises(ReuseError, match="access_token"):
        xinyue_from_djc({"openid": "OID", "appid": DJC_APPID})


def test_reuse_strips_whitespace() -> None:
    result = xinyue_from_djc({"openid": "  OID  ", "access_token": " TOK "})
    assert result == {"xy_openid": "OID", "xy_token": "TOK"}
