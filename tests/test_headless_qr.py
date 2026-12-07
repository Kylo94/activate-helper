"""无头渠道投屏的判定与凭证映射测试（不依赖真实浏览器）。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.sessions.headless_qr import (
    CHANNELS,
    channel_cookie_entries,
    click_login_trigger,
    find_qr_src,
    is_channel_done,
)


def test_channel_done_checks_each_credential_set() -> None:
    assert is_channel_done("qq", {"uin": "o123", "skey": "s"})
    assert not is_channel_done("qq", {"uin": "o123", "p_skey": "s"})
    assert is_channel_done("djc", {"openid": "o", "access_token": "t"})
    assert not is_channel_done("djc", {"openid": "o"})
    assert is_channel_done("bbs", {"dh1tw_21056_auth": "x"})
    assert not is_channel_done("bbs", {"eas_sid": "x"})
    assert is_channel_done("xinyue", {"xinyue_openid": "o", "xinyue_access_token": "t"})
    assert not is_channel_done("xinyue", {"xinyue_openid": "o"})
    assert not is_channel_done("unknown", {"uin": "1", "skey": "s"})


def test_channel_cookie_entries_are_scoped() -> None:
    cookies = {
        "uin": "o123",
        "skey": "s",
        "openid": "o",
        "access_token": "t",
        "p_tk": "ptk",
        "dh1tw_21056_auth": "auth",
        "eas_sid": "sid",
        "xinyue_openid": "xyo",
        "xinyue_access_token": "xyt",
    }
    assert channel_cookie_entries("qq", cookies) == cookies
    assert channel_cookie_entries("djc", cookies) == {
        "openid": "o",
        "access_token": "t",
        "skey": "s",
        "p_tk": "ptk",
    }
    assert channel_cookie_entries("bbs", cookies) == {
        "bbs_cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())
    }
    assert channel_cookie_entries("xinyue", cookies) == {
        "xy_openid": "xyo",
        "xy_token": "xyt",
    }
    assert channel_cookie_entries("unknown", cookies) == {}


def test_all_channels_registered_with_urls() -> None:
    assert set(CHANNELS) == {"qq", "djc", "bbs", "xinyue"}
    for spec in CHANNELS.values():
        assert spec.url.startswith("https://")
        assert spec.label
        assert spec.viewport["width"] > 0


def test_find_qr_src_searches_frames_and_normalizes_protocol() -> None:
    class Locator:
        def __init__(self, count: int, src: str | None) -> None:
            self._count = count
            self._src = src
            self.first = self

        def count(self) -> int:
            return self._count

        def get_attribute(self, name: str, timeout: int) -> str | None:
            assert name == "src"
            return self._src

    class Frame:
        def __init__(self, count: int, src: str | None) -> None:
            self._locator = Locator(count, src)

        def locator(self, selector: str) -> Locator:
            assert selector == "#qrlogin_img"
            return self._locator

    page = SimpleNamespace(
        locator=lambda _: Locator(0, None), frames=[Frame(1, "//x/qr.png")]
    )
    assert find_qr_src(page) == "https://x/qr.png"


def test_click_login_trigger_uses_first_visible_match() -> None:
    clicked: list[str] = []

    class Locator:
        def __init__(self, selector: str) -> None:
            self._selector = selector
            self.first = self

        def count(self) -> int:
            return 1 if self._selector == "#unlogin > a" else 0

        def is_visible(self) -> bool:
            return True

        def click(self, timeout: int) -> None:
            clicked.append(self._selector)

    page = SimpleNamespace(locator=lambda selector: Locator(selector), frames=[])
    assert click_login_trigger(page, "djc") is True
    assert clicked == ["#unlogin > a"]
    assert click_login_trigger(page, "qq") is False


def test_collect_headless_cookies_returns_when_done(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.sessions import headless_qr as hr

    monkeypatch.setattr(hr.time, "monotonic", lambda: 0.0)
    page = SimpleNamespace(
        goto=lambda *a, **k: None,
        locator=lambda _: SimpleNamespace(count=lambda: 0),
        frames=[],
        reload=lambda **k: None,
    )
    context = SimpleNamespace(
        cookies=lambda: [
            {"name": "openid", "value": "o"},
            {"name": "access_token", "value": "t"},
        ],
        new_page=lambda: page,
        close=lambda: None,
    )
    browser = SimpleNamespace(new_context=lambda **k: context)
    qr_calls: list[bytes] = []
    cookies = hr.collect_headless_cookies(
        "djc",
        timeout=1,
        browser=browser,
        on_qr=qr_calls.append,
        is_stopped=lambda: False,
    )
    assert cookies["openid"] == "o"
    assert qr_calls == []


def test_collect_headless_cookies_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.sessions import headless_qr as hr

    ticks = iter([0.0, 0.0, 0.1, 0.2])
    monkeypatch.setattr(hr.time, "monotonic", lambda: next(ticks, 1.0))
    monkeypatch.setattr(hr.time, "sleep", lambda _: None)
    page: Any = SimpleNamespace(
        goto=lambda *a, **k: None,
        locator=lambda _: SimpleNamespace(count=lambda: 0),
        frames=[],
        reload=lambda **k: None,
    )
    context = SimpleNamespace(
        cookies=lambda: [], new_page=lambda: page, close=lambda: None
    )
    browser = SimpleNamespace(new_context=lambda **k: context)
    with pytest.raises(TimeoutError, match="道聚城扫码超时"):
        hr.collect_headless_cookies(
            "djc",
            timeout=0.05,
            browser=browser,
            on_qr=lambda _: None,
            is_stopped=lambda: False,
        )
