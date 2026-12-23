"""小酱油活动单测：新协议解析 + err_code 严格校验（杜绝假成功）。"""

import json
from typing import Any

import pytest

from app.activities.base import ActivityContext
from app.activities.builtin.xiaojiangyou import (
    _check_err,
    _cookie_header,
    _extract_package,
    _jsonp_to_dict,
    _qq_cookie_dict,
)
from app.activities.errors import ActivityError, ErrorKind
from app.models import GameAccount


def test_jsonp_to_dict_and_string_result() -> None:
    data = _jsonp_to_dict('jQuery123({"err_code":11001,"err_msg":"lumen api params is invalid"});')
    assert data == {"err_code": 11001, "err_msg": "lumen api params is invalid"}
    assert _jsonp_to_dict('jQuery123({"result":"系统繁忙"});') == {"result": "系统繁忙"}


def test_qq_cookie_dict_full_and_fallback() -> None:
    account = GameAccount(id=1, name="测试", uin="o0903467977", platform="qq")
    ctx = ActivityContext(
        account=account,
        uin=account.uin,
        skey="@bWsUy6LhY",
        cookies=json.dumps(
            {"uin": "o0903467977", "skey": "@bWsUy6LhY", "p_skey": "p123", "pt4_token": "t456"}
        ),
    )
    cookies = _qq_cookie_dict(ctx)
    assert cookies["p_skey"] == "p123"
    assert cookies["pt4_token"] == "t456"
    assert "p_skey=p123" in _cookie_header(cookies)

    ctx.cookies = "not-json"
    assert _qq_cookie_dict(ctx) == {"uin": "o0903467977", "skey": "@bWsUy6LhY"}
    ctx.cookies = ""
    assert _qq_cookie_dict(ctx) == {"uin": "o0903467977", "skey": "@bWsUy6LhY"}


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"err_code": 0, "result": {"certificate": "abc"}}, {"certificate": "abc"}),
        ({"err_code": "0", "result": "ok"}, "ok"),
    ],
)
def test_check_err_success(data: dict[str, Any], expected: Any) -> None:
    assert _check_err(data, "测试", []) == expected


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        ({"err_code": 24002, "err_msg": "has been received"}, ErrorKind.ALREADY_DONE),
        ({"err_code": 11001, "err_msg": "lumen api params is invalid"}, ErrorKind.LOGIN_INVALID),
        ({"err_code": 500, "err_msg": "系统繁忙"}, ErrorKind.SERVER),
        ({"err_msg": "missing code"}, ErrorKind.SERVER),
    ],
)
def test_check_err_never_silently_passes(data: dict[str, Any], kind: ErrorKind) -> None:
    """核心回归：任何非 0 err_code 都必须显式抛错，不得再报「处理完成」。"""
    with pytest.raises(ActivityError) as exc:
        _check_err(data, "每周礼包", [])
    assert exc.value.kind == kind


def test_extract_package_current_and_legacy_shapes() -> None:
    expected = {
        "token": "2a22f03fd560a858e09c0ef28420dd2f",
        "ams_id": "IEGAMS-369679-398942",
        "package_group_id": "1550778",
        "tool_id": "1371",
    }
    current = {
        "answer": [
            {"tpl_type": "text", "content": [{"text": "每周礼包介绍"}]},
            {"tpl_type": "package", "content": expected},
        ]
    }
    assert _extract_package(current) == expected

    legacy = {"answer": [{"content": json.dumps(expected)}]}
    assert _extract_package(legacy) == expected

    no_pkg = {"answer": [{"tpl_type": "text", "content": [{"text": "请登录后再试"}]}]}
    assert _extract_package(no_pkg) is None
    incomplete = {"answer": [{"tpl_type": "package", "content": {"token": "t"}}]}
    assert _extract_package(incomplete) is None
    assert _extract_package(None) is None
