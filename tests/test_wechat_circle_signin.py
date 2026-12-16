"""微信游戏圈签到活动：纯提醒（零网络调用）。

用户要求改为纯提醒：不签到、不绑定角色、不领奖、不查询状态。本测试把 acs
的全部网络入口替换成"一调用就失败"，确保活动运行过程完全不触网，只输出提醒。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, cast

import pytest

from app.activities import wechat_acs_common as acs_mod
from app.activities.base import ActivityContext
from app.models import GameAccount

_PLUGIN = (
    Path(__file__).resolve().parents[1] / "data" / "paid_activities" / "wechat_circle_signin.py"
)
_spec = importlib.util.spec_from_file_location("wechat_circle_signin_test_plugin", _PLUGIN)
assert _spec and _spec.loader
_plugin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_plugin)


class _Recorder:
    def __init__(self) -> None:
        self.steps: list[tuple[str, str, str]] = []

    def emit(self, label: str, status: str, detail: str = "") -> None:
        self.steps.append((label, status, detail))


def _ctx(rec: _Recorder) -> ActivityContext:
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o10001", platform="qq"),
        uin="o10001",
        skey="@skey",
        # 故意不给凭证：纯提醒不应读取 wechat_game_url
        credentials={},
        http=cast("Any", object()),
        on_step=rec.emit,
    )


def _forbid_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 acs 里任何可能被用到的网络入口替换成一调用就抛错。"""
    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("纯提醒活动不应调用微信网络函数")

    for name in ("auth_from_ctx", "get_act_info", "action", "parse_wechat_game_url"):
        monkeypatch.setattr(acs_mod, name, boom, raising=False)


def test_is_pure_reminder_with_no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """运行只输出固定的手动完成提醒，不调用任何网络函数、不读凭证。"""
    _forbid_network(monkeypatch)
    rec = _Recorder()
    result = _plugin.WechatCircleSigninActivity().run(_ctx(rec))

    assert result.skipped is True
    assert "微信" in result.message
    assert "手动" in result.message
    assert "签到" in result.message
    assert result.details == [result.message]
    assert len(rec.steps) == 1
    assert rec.steps[0][1] == "skipped"
    assert "手动" in rec.steps[0][2]


def test_no_activity_error_even_without_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有任何微信凭证时也不报错、不跳过为失败，只是提醒。"""
    _forbid_network(monkeypatch)
    rec = _Recorder()
    result = _plugin.WechatCircleSigninActivity().run(_ctx(rec))
    assert result.skipped is True
    assert "手动" in result.message
