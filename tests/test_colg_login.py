"""COLG QQ 扫码登录的离线测试。"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.sessions.colg_login import (
    COLG_LOGIN_URL,
    ColgQrSession,
    _allowed_cookie,
    _capture_qr,
    _has_auth,
)


def test_colg_login_url_uses_pc_login_page() -> None:
    assert COLG_LOGIN_URL == "https://bbs.colg.cn/member.php?mod=logging&action=login"


def test_allowed_cookie_filters_colg_and_qq_domains() -> None:
    assert _allowed_cookie("bbs.colg.cn") is True
    assert _allowed_cookie(".bbs.colg.cn") is True
    assert _allowed_cookie("pt.qq.com") is True
    assert _allowed_cookie("example.com") is False
    assert _allowed_cookie("notcolg.cn") is False
    assert _allowed_cookie("colg.cn.example.com") is False


def test_has_auth_requires_nonempty_auth_cookie() -> None:
    assert _has_auth({"6KaR_be18_auth": "f2c***"}) is True
    assert _has_auth({"6KaR_be18_auth": ""}) is False
    assert _has_auth({"Hm_lvt_38d78842": "179***"}) is False


def test_capture_qr_extracts_ptqrshow_from_iframe() -> None:
    png = b"\x89PNG\r\n\x1a\n"
    first = SimpleNamespace(is_visible=lambda: True, screenshot=lambda timeout=5000: png)
    locator = SimpleNamespace(count=lambda: 1, first=first)
    empty = SimpleNamespace(count=lambda: 0)
    frame = SimpleNamespace(locator=lambda _sel: locator)
    page = SimpleNamespace(frames=[SimpleNamespace(locator=lambda _sel: empty), frame])
    assert _capture_qr(page) == png


def test_colg_qr_session_stop_closes_cleanly() -> None:
    session = ColgQrSession(timeout=1)
    png, _age = session.get_qr()
    assert png is None
    session.stop()
    done, cookie, error = session.get_result()
    assert done is True and cookie is None and error == ""


def test_accounts_page_colg_entry_is_login_button() -> None:
    """COLG 入口已移到助手凭证后面，唯一按钮是「网页扫码登录」。"""
    from app.ui.pages import accounts_page

    src = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "ah-channel-cell ah-channel-primary" in src
    assert '"网页扫码登录"' in src
    assert '("网页扫码登录", "language", open_colg_cookie_dialog)' in src
    assert '[("登录", "qr_code", open_colg_cookie_dialog)]' not in src
    assert '[("导入 Cookie"' not in src
    # COLG 不再出现在「其他登录导入方式」里
    start = src.index("def refresh_extra_credentials")
    end = src.index("def open_start_token_dialog", start)
    assert "COLG" not in src[start:end]


def test_colg_dialog_gates_qr_on_browser_kernel() -> None:
    """无浏览器内核时只显示 Cookie 导入框与占位提示，不尝试拉二维码。"""
    from app.ui.pages import accounts_page

    assert "如果想要扫码的话，需要先安装浏览器内核" in accounts_page.COLG_NO_KERNEL_HINT
    assert "browser-kernel --install" in accounts_page.COLG_NO_KERNEL_HINT
    src = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "has_kernel = browser_kernel_available()" in src
    assert "if has_kernel:" in src
    assert "if has_kernel:\n            start_qr()" in src
    assert "COLG_NO_KERNEL_HINT" in src


def test_colg_dialog_never_fails_silently(monkeypatch: pytest.MonkeyPatch) -> None:
    """内核检测抛错按未安装处理、弹窗构建异常要 toast，点击后绝不静默无反应。"""
    import asyncio

    from app.desktop import browser_manager
    from app.ui.pages import accounts_page

    monkeypatch.setattr(
        browser_manager,
        "chromium_installed",
        lambda: (_ for _ in ()).throw(RuntimeError("kernel probe boom")),
    )
    assert accounts_page.browser_kernel_available() is False

    async def in_loop() -> bool:
        return accounts_page.browser_kernel_available()

    assert asyncio.run(in_loop()) is False

    src = Path(accounts_page.__file__).read_text(encoding="utf-8")
    assert "def open_colg_cookie_dialog() -> None:" in src
    assert "打开 COLG 登录窗口失败" in src
    assert "browser_kernel_available()" in src
