"""COLG 登录态浏览器探测的离线测试（不启动浏览器、不触网）。"""

from __future__ import annotations

from app.session_verify import STATUS_ABSENT, STATUS_INVALID, STATUS_OK, STATUS_UNKNOWN
from app.sessions.colg_probe import (
    BROWSER_MISSING_REASON,
    _cookie_entries,
    parse_account_logged_in,
    parse_home_logged_in,
    probe_colg_cookie,
)


def test_parse_account_logged_in_bool_and_strings() -> None:
    assert parse_account_logged_in('{"code":"OK","data":{"logged_in":true}}') is True
    assert parse_account_logged_in('{"data":{"logged_in":false,"account":null}}') is False
    assert parse_account_logged_in('{"data":{"logged_in":"1"}}') is True
    assert parse_account_logged_in('{"data":{"logged_in":0}}') is False
    # 非 JSON / 缺少字段一律无法判定
    assert parse_account_logged_in("") is None
    assert parse_account_logged_in("<html>访问提示</html>") is None
    assert parse_account_logged_in('{"data":{"login":true}}') is None
    assert parse_account_logged_in("[]") is None


def test_parse_home_logged_in_markers() -> None:
    logged_out = (
        '<div class="unlogin" id="unlogin-div"></div>'
        '<a href="home.php?mod=space&amp;uid=0" class="user-name"></a>'
        "<script>location.href='member.php?mod=logging&action=logout';</script>"
    )
    # 未登录页也含 action=logout 的 JS 文本，必须先按 unlogin-div / uid=0 判未登录
    assert parse_home_logged_in(logged_out) is False
    logged_in = (
        '<a href="home.php?mod=space&amp;uid=2682678" class="user-name">kylo94</a>'
    )
    assert parse_home_logged_in(logged_in) is True
    assert parse_home_logged_in("") is None
    assert parse_home_logged_in("<html><body>访问提示</body></html>") is None


def test_cookie_entries_use_colg_domain_and_skip_invalid() -> None:
    entries = _cookie_entries("6KaR_be18_auth=abc; 6KaR_be18_dz_uid=1; broken; =x; empty=")
    assert [e["name"] for e in entries] == ["6KaR_be18_auth", "6KaR_be18_dz_uid"]
    assert {e["domain"] for e in entries} == {".colg.cn"}
    assert _cookie_entries("") == []


def test_probe_empty_cookie_is_invalid_without_browser() -> None:
    logged, reason = probe_colg_cookie(" ; = ; ")
    assert logged is False
    assert "Cookie" in reason


def test_probe_missing_browser_is_unknown(monkeypatch) -> None:
    """Playwright 运行时不可用时返回 unknown + 安装提示，不判失效。"""
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("playwright"):
            raise ImportError("no playwright")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    logged, reason = probe_colg_cookie("6KaR_be18_auth=abc")
    assert logged is None
    assert reason == BROWSER_MISSING_REASON
    assert "浏览器内核" in reason


def test_check_colg_status_mapping(monkeypatch) -> None:
    """_check_colg 把 True/False/None 映射成 ok/invalid/unknown，未配置为 absent。"""
    from app.session_verify import _check_colg

    assert _check_colg("")[0] == STATUS_ABSENT
    assert _check_colg("x", probe=lambda _c: (True, ""))[0] == STATUS_OK
    invalid_status, invalid_detail = _check_colg("x", probe=lambda _c: (False, ""))
    assert invalid_status == STATUS_INVALID and "重新浏览器登录" in invalid_detail
    unknown_status, unknown_detail = _check_colg("x", probe=lambda _c: (None, "无法判定（测试）"))
    assert unknown_status == STATUS_UNKNOWN and "测试" in unknown_detail
