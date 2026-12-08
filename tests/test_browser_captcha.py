"""腾讯验证码放大逻辑的纯逻辑测试（不打开浏览器）。"""

from __future__ import annotations

from typing import Any

import pytest

from app.sessions.browser import reveal_captcha, wait_and_reveal_captcha
from app.sessions.login_cancel import LoginCancel, LoginCancelled


class FakeLocator:
    """记录 locator.evaluate 的脚本和参数，验证宫格 iframe 被放大。"""

    def __init__(self, count: int) -> None:
        self._count = count
        self.calls: list[tuple[str, Any]] = []

    def count(self) -> int:
        return self._count

    @property
    def first(self) -> FakeLocator:
        return self

    def scroll_into_view_if_needed(self, timeout: int = 5000) -> None:
        return None

    def evaluate(self, script: str, arg: Any = None) -> None:
        self.calls.append((script, arg))


class FakeFrame:
    """最小的 page/frame 桩，供 iframe 搜索与居中逻辑使用。"""

    def __init__(self, counts: dict[str, int] | None = None) -> None:
        self.counts = counts or {}
        self.locators: dict[str, FakeLocator] = {}
        self.viewports: list[dict[str, int]] = []
        self.frame_calls: list[str] = []
        self.main_frame = self
        self.frames = [self]

    def set_viewport_size(self, size: dict[str, int]) -> None:
        self.viewports.append(size)

    def locator(self, selector: str) -> FakeLocator:
        locator = FakeLocator(self.counts.get(selector, 0))
        self.locators[selector] = locator
        return locator

    def evaluate(self, script: str, arg: Any = None) -> None:
        self.frame_calls.append(script)


def test_reveal_captcha_enlarges_grid_iframe() -> None:
    """宫格验证码 iframe 必须被放大到足以显示 3 列和提交按钮。"""
    frame = FakeFrame({"#tcaptcha_iframe": 1})
    assert reveal_captcha(frame) is True
    assert frame.viewports and frame.viewports[-1]["width"] >= 1440
    script, arg = frame.locators["#tcaptcha_iframe"].calls[0]
    assert "Math.max(box.width, minWidth)" in script
    assert arg == [560, 440]
    # iframe 内部也要去掉 transform/overflow 裁切
    assert frame.frame_calls and "overflow = 'visible'" in frame.frame_calls[0]


def test_reveal_captcha_searches_nested_frames() -> None:
    """验证码 iframe 常嵌在 ptlogin iframe 内，必须遍历子 frame。"""
    parent = FakeFrame()
    child = FakeFrame({"iframe[src*='captcha']": 1})
    parent.frames = [child]
    assert reveal_captcha(parent) is True
    assert parent.viewports and child.locators["iframe[src*='captcha']"].calls


def test_wait_and_reveal_captcha_times_out_when_absent() -> None:
    frame = FakeFrame()
    assert wait_and_reveal_captcha(frame, timeout=0.2) is False
    assert not any(locator.calls for locator in frame.locators.values())


def test_wait_and_reveal_captcha_honours_cancel() -> None:
    cancel = LoginCancel()
    cancel.cancel("页面已关闭，登录已取消")
    with pytest.raises(LoginCancelled) as info:
        wait_and_reveal_captcha(FakeFrame(), timeout=5, cancel=cancel)
    assert "页面已关闭" in info.value.reason
