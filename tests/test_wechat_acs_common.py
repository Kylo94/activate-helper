"""微信 ACS 公共协议的错误分级回归测试。

真机验证：签到档位奖励 197033706「无法领取奖励」在未到账档位(730003)和
已到账档位(730001)复领时都会返回，与是否到账无关。因此绝不能把它归类为
ALREADY_DONE，否则会出现「报告已领取、实际未到账」的假阳性。
"""

from app.activities.errors import ErrorKind
from app.activities.wechat_acs_common import error_kind


def test_197033706_is_not_already_done() -> None:
    """无法领取奖励是真实失败码，不能误判为已领取（防止假阳性）。"""
    assert error_kind(197033706, "无法领取奖励") == ErrorKind.SERVER


def test_existing_already_done_code_still_works() -> None:
    """原有判重码保持已领取分类。"""
    assert error_kind(197034088, "动作已完成") == ErrorKind.ALREADY_DONE


def test_unrelated_code_still_server_error() -> None:
    """其他未知错误码仍按服务端错误处理。"""
    assert error_kind(999999, "系统繁忙") == ErrorKind.SERVER
