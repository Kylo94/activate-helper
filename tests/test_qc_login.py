"""道聚城 QC 登录 cookie 轮询测试（不打开浏览器）。"""

from types import SimpleNamespace

import pytest

from app.sessions.qc_login import QC_OAUTH_URL, wait_for_qc_cookies


def _context(cookies: list[dict[str, str]]) -> SimpleNamespace:
    return SimpleNamespace(cookies=lambda: cookies)


def test_qc_oauth_url_points_to_graph_authorize() -> None:
    """OAuth 授权页常量保留（诊断/备用），正常登录仍走商城 iframe。"""
    assert "graph.qq.com/oauth2.0/authorize" in QC_OAUTH_URL
    assert "client_id=1101958653" in QC_OAUTH_URL
    assert "redirect_uri=" in QC_OAUTH_URL
    assert "daoju.qq.com%2Fconnect%2Fqc_redirect.html" in QC_OAUTH_URL


def test_open_login_dialog_clicks_and_confirms(monkeypatch: pytest.MonkeyPatch) -> None:
    """等待 #unlogin 后点击，并确认 .loginframe 弹出。"""
    import app.sessions.qc_login as qc

    calls: list[str] = []

    def locator(selector: str) -> SimpleNamespace:
        def count() -> int:
            return 1 if selector == "#unlogin > a" else 0

        return SimpleNamespace(
            wait_for=lambda **k: calls.append(f"wait:{selector}"),
            count=count,
            first=SimpleNamespace(
                click=lambda **k: calls.append("click"),
                wait_for=lambda **k: calls.append("wait:frame"),
            ),
        )

    page = SimpleNamespace(locator=locator)
    monkeypatch.setattr(qc.time, "sleep", lambda _: None)
    assert qc.open_login_dialog(page) is True
    assert "click" in calls
    assert "wait:frame" in calls


def test_focus_login_frame_keeps_parent_page() -> None:
    """视觉聚焦只隐藏其他元素，不移除 DOM（父页面需处理 OAuth 回调）。"""
    import app.sessions.qc_login as qc

    scripts: list[str] = []
    scrolled: list[bool] = []
    page = SimpleNamespace(
        evaluate=lambda js: scripts.append(js),
        locator=lambda _: SimpleNamespace(
            first=SimpleNamespace(
                scroll_into_view_if_needed=lambda **k: scrolled.append(True)
            )
        ),
    )
    qc.focus_login_frame(page)
    assert scrolled == [True]
    js = next(s for s in scripts if isinstance(s, str))
    assert "visibility = 'hidden'" in js
    assert "position = 'fixed'" not in js  # 改定位会让头像登录点不动
    assert "remove" not in js


def test_wait_for_qc_cookies() -> None:
    context = _context(
        [
            {"name": "openid", "value": "oid"},
            {"name": "access_token", "value": "token"},
            {"name": "uin", "value": "o10001"},
        ]
    )
    cookies = wait_for_qc_cookies(context, timeout=1)
    assert cookies["openid"] == "oid"
    assert cookies["access_token"] == "token"


def test_wait_for_qc_cookies_reports_timeout() -> None:
    context = _context([{"name": "eas_sid", "value": "sid"}])
    with pytest.raises(TimeoutError, match="openid"):
        wait_for_qc_cookies(context, timeout=0.1)
