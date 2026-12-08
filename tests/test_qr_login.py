"""扫码登录 cookie 轮询测试（不打开浏览器）。"""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.sessions.browser import (
    BROWSER_PROFILE_DIR,
    LOGIN_VIEWPORT,
    OAUTH_VIEWPORT,
    add_cached_cookies,
    close_login_context,
    reveal_captcha,
    reveal_login_frame,
)
from app.sessions.qr_login import LOGIN_URL, _ensure_browser, wait_for_cookies


def _context(cookies: list[dict[str, str]]) -> SimpleNamespace:
    return SimpleNamespace(cookies=lambda: cookies)


def test_login_url_uses_compact_style() -> None:
    """扫码登录用 style=34 的限定大小登录框，而不是全网页 style=20。"""
    assert "style=34" in LOGIN_URL
    assert "theme=2" in LOGIN_URL


def test_login_viewport_large_enough_for_captcha() -> None:
    assert LOGIN_VIEWPORT["width"] >= 1280
    assert LOGIN_VIEWPORT["height"] >= 900


def test_browser_profile_dir_is_fixed() -> None:
    """登录态持久化到固定目录，才能跨运行显示头像。"""
    assert BROWSER_PROFILE_DIR.name == "browser-profile"
    assert ".dnf-helper" in str(BROWSER_PROFILE_DIR)


def test_add_cached_cookies_injects_only_nonempty_values() -> None:
    """已存票据回灌浏览器；空值不写入，失败不影响登录。"""
    added: list[list[dict[str, str]]] = []
    context = SimpleNamespace(add_cookies=lambda cookies: added.append(cookies))
    add_cached_cookies(
        context,
        {"openid": "oid", "access_token": "", "": "ignored"},
        domain=".act.xinyue.qq.com",
    )
    assert added == [
        [{"name": "openid", "value": "oid", "domain": ".act.xinyue.qq.com", "path": "/"}]
    ]


def test_add_cached_cookies_tolerates_missing_api() -> None:
    """测试替身没有 add_cookies 时静默跳过。"""
    add_cached_cookies(SimpleNamespace(), {"openid": "oid"}, domain=".daoju.qq.com")


def test_close_login_context_handles_persistent_mode() -> None:
    """persistent 模式 browser 为 None，只关 context。"""
    closed: list[str] = []
    context = SimpleNamespace(close=lambda: closed.append("context"))
    close_login_context(None, context)
    assert closed == ["context"]

    browser = SimpleNamespace(close=lambda: closed.append("browser"))
    context2 = SimpleNamespace(close=lambda: closed.append("context2"))
    close_login_context(browser, context2)
    assert closed == ["context", "browser"]


def test_oauth_viewport_is_compact() -> None:
    """道聚城 OAuth 登录框用小窗口，明显小于普通登录页。"""
    assert OAUTH_VIEWPORT["width"] < LOGIN_VIEWPORT["width"]
    assert OAUTH_VIEWPORT["height"] < LOGIN_VIEWPORT["height"]
    assert OAUTH_VIEWPORT["width"] >= 500  # 保证二维码/头像登录可见


def test_reveal_captcha_scrolls_nested_frame() -> None:
    """验证码 iframe 嵌在 ptlogin iframe 内时也能找到并滚动。"""
    calls: list[str] = []

    def make_locator() -> SimpleNamespace:
        return SimpleNamespace(
            count=lambda: 1,
            first=SimpleNamespace(
                scroll_into_view_if_needed=lambda **k: calls.append("scroll"),
                evaluate=lambda *_: calls.append("center"),
            ),
        )

    frame = SimpleNamespace(
        locator=lambda _: SimpleNamespace(count=lambda: 0),
    )
    captcha_frame = SimpleNamespace(
        locator=lambda sel: make_locator() if sel == "#tcaptcha_iframe_dy" else frame,
    )
    page = SimpleNamespace(
        locator=lambda _: SimpleNamespace(count=lambda: 0),
        frames=[captcha_frame],
        main_frame=frame,
    )
    assert reveal_captcha(page) is True
    assert calls == ["scroll", "center"]


def test_reveal_captcha_supports_grid_selector_and_fixed_center() -> None:
    """点选宫格验证码（#tcaptcha_iframe）也能用 fixed 居中完整显示。"""
    evaluated: list[str] = []

    def make_locator() -> SimpleNamespace:
        return SimpleNamespace(
            count=lambda: 1,
            first=SimpleNamespace(
                scroll_into_view_if_needed=lambda **k: None,
                evaluate=lambda script, *_: evaluated.append(script),
            ),
        )

    empty = SimpleNamespace(count=lambda: 0)
    # 只有宫格 selector 命中；滑动 selector 未出现
    frame = SimpleNamespace(
        locator=lambda sel: make_locator() if sel == "#tcaptcha_iframe" else empty,
    )
    main_frame = SimpleNamespace(locator=lambda _: empty)
    page = SimpleNamespace(locator=lambda _: empty, frames=[frame], main_frame=main_frame)
    assert reveal_captcha(page) is True
    assert len(evaluated) == 1
    assert "position = 'fixed'" in evaluated[0]
    assert "zIndex" in evaluated[0]


def test_reveal_login_frame_enlarges_when_clipped() -> None:
    """400×400 的二维码 iframe 超出小窗口时，放大视口并滚动居中。"""
    calls: list[str] = []

    evaluated: list[str] = []

    def evaluate(script: str) -> bool:
        evaluated.append(script)
        return True

    first = SimpleNamespace(evaluate=evaluate)
    page = SimpleNamespace(
        locator=lambda sel: SimpleNamespace(count=lambda: 1, first=first),
        set_viewport_size=lambda size: calls.append(("size", size["width"])),
    )
    assert reveal_login_frame(page) is True
    assert calls == [("size", LOGIN_VIEWPORT["width"])]
    assert len(evaluated) == 2  # 先判断是否被裁切，再执行居中定位
    assert "style.left" in evaluated[1]


def test_reveal_login_frame_skips_when_visible() -> None:
    """登录 iframe 完整可见时不做任何调整。"""
    calls: list[str] = []
    first = SimpleNamespace(evaluate=lambda script: False)
    page = SimpleNamespace(
        locator=lambda sel: SimpleNamespace(count=lambda: 1, first=first),
        set_viewport_size=lambda size: calls.append("size"),
    )
    assert reveal_login_frame(page) is False
    assert calls == []


def test_wait_for_cookies_accepts_uin_and_skey() -> None:
    context = _context(
        [
            {"name": "uin", "value": "o10001"},
            {"name": "skey", "value": "abc"},
            {"name": "openid", "value": "oid"},
        ]
    )
    cookies = wait_for_cookies(context, timeout=1)
    assert cookies["uin"] == "o10001"
    assert cookies["skey"] == "abc"
    assert cookies["openid"] == "oid"


def test_wait_for_cookies_normalizes_p_uin() -> None:
    context = _context(
        [
            {"name": "p_uin", "value": "o20002"},
            {"name": "skey", "value": "def"},
        ]
    )
    cookies = wait_for_cookies(context, timeout=1)
    assert cookies["uin"] == "o20002"


def test_wait_for_cookies_rejects_p_skey_only() -> None:
    context = _context(
        [
            {"name": "uin", "value": "o30003"},
            {"name": "p_skey", "value": "fallback-skey"},
        ]
    )
    with pytest.raises(TimeoutError, match="skey"):
        wait_for_cookies(context, timeout=0.1)


def test_wait_for_cookies_reports_timeout() -> None:
    context = _context([{"name": "openid", "value": "oid"}])
    with pytest.raises(TimeoutError, match="缺少 cookie"):
        wait_for_cookies(context, timeout=0.1)


def _playwright_stub(exists: bool) -> SimpleNamespace:
    return SimpleNamespace(
        chromium=SimpleNamespace(
            executable_path=str(Path("chromium") / "chrome.exe"),
        )
    )


def test_ensure_browser_skips_when_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "exists", lambda self: True)
    called: list[object] = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: called.append((a, k)))
    _ensure_browser(_playwright_stub(exists=True))
    assert called == []


def test_ensure_browser_falls_back_to_mirror(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "exists", lambda self: False)
    calls: list[dict[str, object]] = []

    def fake_run(*args: object, **kwargs: object) -> None:
        calls.append({"args": args, "kwargs": kwargs})
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, "playwright install")

    monkeypatch.setattr(subprocess, "run", fake_run)
    _ensure_browser(_playwright_stub(exists=False))
    assert len(calls) == 2
    assert (
        calls[1]["kwargs"].get("env", {}).get("PLAYWRIGHT_DOWNLOAD_HOST")
        == "https://npmmirror.com/mirrors/playwright"
    )


def test_ensure_browser_raises_friendly_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "exists", lambda self: False)

    def always_fail(*args: object, **kwargs: object) -> None:
        raise subprocess.CalledProcessError(1, "playwright install")

    monkeypatch.setattr(subprocess, "run", always_fail)
    with pytest.raises(RuntimeError, match="浏览器内核自动安装失败"):
        _ensure_browser(_playwright_stub(exists=False))


def test_bbs_login_auto_refreshes_after_qr_frame_disappears(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """论坛扫码后 iframe 消失但登录态未写入时，自动刷新而不是等用户手动刷。"""
    import app.sessions.bbs_login as bbs

    ticks = [0.0]

    def fake_time() -> float:
        ticks[0] += 0.5
        return ticks[0]

    monkeypatch.setattr(bbs.time, "time", fake_time)
    monkeypatch.setattr(bbs.time, "sleep", lambda _: None)
    monkeypatch.setattr(bbs, "reveal_login_frame", lambda _: None)
    monkeypatch.setattr(bbs, "wait_and_reveal_captcha", lambda *_, **__: None)

    state = {"auth": False, "reloads": 0}
    frame_checks = [0]

    def frame_count() -> int:
        frame_checks[0] += 1
        # 第一次仍在扫码；第二次模拟扫码完成、iframe 消失但登录态尚未写入
        return 1 if frame_checks[0] == 1 else 0

    def cookies() -> list[dict[str, str]]:
        if state["auth"]:
            return [{"name": "TQjV_2132_auth", "value": "ok"}]
        return [{"name": "eas_sid", "value": "sid"}]

    def reload(**_: object) -> None:
        state["reloads"] += 1
        state["auth"] = True

    page = SimpleNamespace(
        locator=lambda _: SimpleNamespace(count=frame_count),
        reload=reload,
    )
    result = bbs.wait_for_bbs_cookies(
        SimpleNamespace(cookies=cookies), timeout=6, page=page
    )
    assert "TQjV_2132_auth=ok" in result
    assert state["reloads"] >= 1
