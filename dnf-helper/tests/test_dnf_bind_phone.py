"""Lv1 活动（绑定手机活动）逻辑测试：注入 fake HTTP 客户端。"""


import pytest

from app.activities.base import ActivityContext
from app.activities.builtin.dnf_bind_phone import DnfBindPhoneActivity
from app.activities.errors import ActivityError
from app.models import GameAccount


class FakeHttp:
    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.gets: list[str] = []
        self.posts: list[tuple[str, dict]] = []
        self.headers: list[dict[str, str]] = []

    def get_json(self, url: str, *, headers: dict | None = None) -> dict:
        self.gets.append(url)
        return self._responses.pop(0)

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
    ) -> dict:
        self.posts.append((url, dict(data)))
        self.headers.append(dict(headers or {}))
        return self._responses.pop(0)


def _desc() -> dict:
    return {
        "iRet": 0,
        "flows": {
            "414203": {"sIdeToken": "tok_query"},
            "415395": {"sIdeToken": "tok_first"},
            "415262": {"sIdeToken": "tok_point"},
            "415424": {"sIdeToken": "tok_exchange"},
        },
    }


def _account() -> GameAccount:
    return GameAccount(id=1, name="大号", uin="o10001", platform="qq")


def _ctx(http: FakeHttp, *, device_id: str = "device-1") -> ActivityContext:
    return ActivityContext(
        account=_account(), uin="o10001", skey="skey", http=http, device_id=device_id
    )


def _run(responses: list[dict]) -> tuple[DnfBindPhoneActivity, FakeHttp]:
    http = FakeHttp(responses)
    activity = DnfBindPhoneActivity()
    result = activity.run(_ctx(http))
    assert result.success, result.message
    return activity, http


def _flow_ids(http: FakeHttp) -> list[str]:
    return [data.get("iChartId", "") for _, data in http.posts]


def _device_ids(http: FakeHttp) -> list[str]:
    """从请求头 UA 中取出 sDeviceID（活动把它拼进 UA）。"""
    ids: list[str] = []
    for header in http.headers:
        ua = header.get("User-Agent", "")
        for part in ua.split("&"):
            if part.startswith("sDeviceID="):
                ids.append(part.removeprefix("sDeviceID="))
    return ids


def test_full_reward_flow() -> None:
    activity, http = _run(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 0, "bindFlag": 0, "iIntegral": 5, "isMonthDo": 0}},
            {"iRet": 0},
            {"iRet": 0},
            {"iRet": 0},
        ]
    )
    assert _flow_ids(http) == ["414203", "415395", "415262", "415424"]
    # 领奖动作需带 sIdeToken 与 eas_url 双重编码
    exchange = [d for _, d in http.posts if d["iChartId"] == "415424"][0]
    assert exchange["iIndex"] == "2"
    assert exchange["sIdeToken"] == "tok_exchange"
    assert exchange["eas_url"].startswith("https%253A")
    assert activity is not None


def test_device_id_is_stable_across_requests() -> None:
    """设备指纹取 runner 注入的稳定值，不应每次请求随机生成。"""
    http = FakeHttp(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 0, "bindFlag": 0, "iIntegral": 5, "isMonthDo": 0}},
            {"iRet": 0},
            {"iRet": 0},
            {"iRet": 0},
        ]
    )
    DnfBindPhoneActivity().run(_ctx(http, device_id="stable-device"))
    assert _device_ids(http) == ["stable-device"] * 4


def test_all_already_done_skips_actions() -> None:
    _, http = _run(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 1, "bindFlag": 0, "iIntegral": 0, "isMonthDo": 1}},
        ]
    )
    assert _flow_ids(http) == ["414203"]


def test_low_tickets_skips_exchange() -> None:
    _, http = _run(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 1, "bindFlag": 0, "iIntegral": 1, "isMonthDo": 1}},
        ]
    )
    assert _flow_ids(http) == ["414203"]


def test_not_bind_phone_hint() -> None:
    http = FakeHttp(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 0, "bindFlag": 1, "iIntegral": 0, "isMonthDo": 0}},
        ]
    )
    result = DnfBindPhoneActivity().run(_ctx(http))
    assert result.success is True
    assert "尚未绑定手机" in result.message
    assert _flow_ids(http) == ["414203"]


def test_first_reward_already_claimed_is_done_not_failed() -> None:
    """查询状态滞后但服务端返回已领取，应跳过而不是中断。"""
    http = FakeHttp(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 0, "bindFlag": 0, "iIntegral": 0, "isMonthDo": 1}},
            {"iRet": 10001, "sMsg": "抱歉，您已领取过该奖励！"},
        ]
    )
    result = DnfBindPhoneActivity().run(_ctx(http))
    assert result.success is True
    assert any("已领取过" in d for d in result.details)
    assert _flow_ids(http) == ["414203", "415395"]


def test_not_bind_area_hint() -> None:
    """未绑定大区属于账号状态提示，不应记为执行失败。"""
    http = FakeHttp([_desc(), {"iRet": 4, "sMsg": "请刷新页面，先绑定大区！谢谢"}])
    result = DnfBindPhoneActivity().run(_ctx(http))
    assert result.success is True
    assert "绑定大区" in result.message
    assert _flow_ids(http) == ["414203"]


def test_query_failed_raises_activity_error() -> None:
    """查询接口失败属业务失败：应 raise ActivityError 由 runner 分类落库。"""
    http = FakeHttp([_desc(), {"iRet": 4, "sMsg": "风控拦截"}])
    with pytest.raises(ActivityError) as exc_info:
        DnfBindPhoneActivity().run(_ctx(http))
    assert "风控拦截" in str(exc_info.value)
    assert exc_info.value.details == []


def test_reward_failed_raises_activity_error() -> None:
    http = FakeHttp(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 0, "bindFlag": 0, "iIntegral": 0, "isMonthDo": 0}},
            {"iRet": 1, "sMsg": "未绑定角色"},
        ]
    )
    with pytest.raises(ActivityError) as exc_info:
        DnfBindPhoneActivity().run(_ctx(http))
    assert "未绑定角色" in str(exc_info.value)
    # 失败前已完成的步骤应随异常带出，供运行记录展示
    assert exc_info.value.details == []


def test_send_point_limit_is_done_not_failed() -> None:
    """服务器返回“已达到上限”视为已达成，不应记为 failed。"""
    http = FakeHttp(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 1, "bindFlag": 0, "iIntegral": 0, "isMonthDo": 0}},
            {"iRet": 1, "sMsg": "已达到上限"},
        ]
    )
    result = DnfBindPhoneActivity().run(_ctx(http))
    assert result.success is True
    assert any("上限" in d for d in result.details)
    assert _flow_ids(http) == ["414203", "415262"]


def test_send_point_error_num_is_done_not_failed() -> None:
    """服务端 error num 常是本月积分已结算的模糊错误，不应中断后续流程。"""
    http = FakeHttp(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 1, "bindFlag": 0, "iIntegral": 5, "isMonthDo": 0}},
            {"iRet": 1, "sMsg": "error num"},
            {"iRet": 0},
        ]
    )
    result = DnfBindPhoneActivity().run(_ctx(http))
    assert result.success is True
    assert any("跳过" in d for d in result.details)
    assert _flow_ids(http) == ["414203", "415262", "415424"]


def test_exchange_limit_is_done_not_failed() -> None:
    """兑换接口返回“已达上限”同样视为已达成。"""
    http = FakeHttp(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 1, "bindFlag": 0, "iIntegral": 5, "isMonthDo": 1}},
            {"iRet": 700, "sMsg": "您的该礼包兑换次数已达上限~"},
        ]
    )
    result = DnfBindPhoneActivity().run(_ctx(http))
    assert result.success is True
    assert any("上限" in d for d in result.details)
    assert _flow_ids(http) == ["414203", "415424"]


def test_send_point_other_error_raises() -> None:
    """发送积分遇到非上限类错误仍应记为 failed。"""
    http = FakeHttp(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 1, "bindFlag": 0, "iIntegral": 0, "isMonthDo": 0}},
            {"iRet": 1, "sMsg": "活动未开始"},
        ]
    )
    with pytest.raises(ActivityError) as exc_info:
        DnfBindPhoneActivity().run(_ctx(http))
    assert "活动未开始" in str(exc_info.value)
    # 首次绑定奖励已在失败前完成，应保留细节
    assert exc_info.value.details == ["首次绑定奖励已领取过"]


def test_malformed_query_response_raises_activity_error() -> None:
    """响应结构异常（缺 jData/字段非数字）应转为 ActivityError 而非裸 ValueError。"""
    http = FakeHttp([_desc(), {"iRet": 0}])
    with pytest.raises(ActivityError) as exc_info:
        DnfBindPhoneActivity().run(_ctx(http))
    assert "解析失败" in str(exc_info.value)
