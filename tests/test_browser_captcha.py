"""腾讯验证码放大逻辑的纯逻辑测试（不打开浏览器）。"""

from __future__ import annotations

from typing import Any

import pytest

from app.sessions.browser import reveal_captcha, trigger_captcha, wait_and_reveal_captcha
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

    def __init__(
        self,
        counts: dict[str, int] | None = None,
        eval_results: list[Any] | None = None,
    ) -> None:
        self.counts = counts or {}
        self.locators: dict[str, FakeLocator] = {}
        self.viewports: list[dict[str, int]] = []
        self.frame_calls: list[str] = []
        self.eval_results = list(eval_results or [])
        self.main_frame = self
        self.frames = [self]

    def set_viewport_size(self, size: dict[str, int]) -> None:
        self.viewports.append(size)

    def locator(self, selector: str) -> FakeLocator:
        locator = FakeLocator(self.counts.get(selector, 0))
        self.locators[selector] = locator
        return locator

    def evaluate(self, script: str, arg: Any = None) -> Any:
        self.frame_calls.append(script)
        # 验证码触发脚本要返回 bool；其余脚本返回 None
        if "showNewVC" in script:
            result = self.eval_results.pop(0) if self.eval_results else False
            if result:
                # 模拟触发成功后验证码 iframe 异步插入 DOM
                self.counts["#tcaptcha_iframe_dy"] = 1
            return result
        return None


def test_reveal_captcha_centers_without_resizing() -> None:
    """验证码组件内部按 2x 渲染，禁止强改 iframe 尺寸（会撑爆内部画布致裁切）。"""
    frame = FakeFrame({"#tcaptcha_iframe_dy": 1})
    assert reveal_captcha(frame) is True
    assert frame.viewports and frame.viewports[-1]["width"] >= 1440
    script, _ = frame.locators["#tcaptcha_iframe_dy"].calls[0]
    # 居中外层容器，但绝不 set width/height
    assert "position = 'fixed'" in script
    assert "closest('#newVcodeIframe')" in script
    assert "style.width" not in script and "style.height" not in script
    # 内部也要去掉 transform/overflow 裁切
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


def test_trigger_captcha_calls_show_new_vc() -> None:
    """风控验证码默认隐藏，必须主动调用 pt.plogin.showNewVC() 触发。"""
    frame = FakeFrame(eval_results=[True])
    assert trigger_captcha(frame) is True
    script = frame.frame_calls[0]
    assert "showNewVC" in script
    assert "needShowNewVc" in script
    assert "showVC" in script  # 传统字符验证码回退


def test_wait_triggers_then_reveals_captcha() -> None:
    """验证码默认不弹出：先主动触发，触发后立即找到并放大。"""
    # 触发前无 iframe；触发脚本返回 True 后 #tcaptcha_iframe_dy 才出现并被放大。
    frame = FakeFrame({}, eval_results=[True])
    assert wait_and_reveal_captcha(frame, timeout=2) is True
    # 触发脚本被调用过
    assert any("showNewVC" in call for call in frame.frame_calls)
    # iframe 被居中（不改尺寸）
    script, _ = frame.locators["#tcaptcha_iframe_dy"].calls[0]
    assert "position = 'fixed'" in script


def test_wait_and_reveal_captcha_honours_cancel() -> None:
    cancel = LoginCancel()
    cancel.cancel("页面已关闭，登录已取消")
    with pytest.raises(LoginCancelled) as info:
        wait_and_reveal_captcha(FakeFrame(), timeout=5, cancel=cancel)
    assert "页面已关闭" in info.value.reason
