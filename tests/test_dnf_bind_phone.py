"""JSON 配置的绑定手机活动测试：注入 fake HTTP 客户端。"""

import pytest

from app.activities.base import ActivityContext
from app.activities.errors import ActivityError
from app.activities.registry import get_activity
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


def _ctx(
    http: FakeHttp,
    *,
    device_id: str = "device-1",
    qc: bool = False,
    credentials: dict[str, str] | None = None,
) -> ActivityContext:
    return ActivityContext(
        account=_account(),
        uin="o10001",
        skey="skey",
        http=http,
        device_id=device_id,
        openid="o-qc" if qc else "",
        access_token="qc-token" if qc else "",
        credentials=credentials or {},
    )


def _full_responses() -> list[dict]:
    return [
        _desc(),
        {"iRet": 0, "jData": {"isGetReward": 0, "bindFlag": 0, "iIntegral": 5, "isMonthDo": 0}},
        {"iRet": 0},
        {"iRet": 0},
        {"iRet": 0},
    ]


def _run(responses: list[dict]) -> FakeHttp:
    http = FakeHttp(responses)
    result = get_activity("dnf_bind_phone").run(_ctx(http))
    assert result.success, result.message
    return http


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
    http = _run(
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
    result = get_activity("dnf_bind_phone").run(_ctx(http, device_id="stable-device"))
    assert result.success, result.message
    assert _device_ids(http) == ["stable-device"] * 4


def test_all_already_done_skips_actions() -> None:
    http = _run(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 1, "bindFlag": 0, "iIntegral": 0, "isMonthDo": 1}},
        ]
    )
    assert _flow_ids(http) == ["414203"]


def test_low_tickets_skips_exchange() -> None:
    http = _run(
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
    result = get_activity("dnf_bind_phone").run(_ctx(http))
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
    result = get_activity("dnf_bind_phone").run(_ctx(http))
    assert result.success is True
    assert any("已领取过" in d for d in result.details)
    assert _flow_ids(http) == ["414203", "415395"]


def test_not_bind_area_hint() -> None:
    """未绑定大区属于账号状态提示，不应记为执行失败。"""
    http = FakeHttp([_desc(), {"iRet": 4, "sMsg": "请刷新页面，先绑定大区！谢谢"}])
    result = get_activity("dnf_bind_phone").run(_ctx(http))
    assert result.success is True
    assert "绑定大区" in result.message
    assert _flow_ids(http) == ["414203"]


def test_query_failed_raises_activity_error() -> None:
    """查询接口失败属业务失败：应 raise ActivityError 由 runner 分类落库。"""
    http = FakeHttp([_desc(), {"iRet": 4, "sMsg": "风控拦截"}])
    with pytest.raises(ActivityError) as exc_info:
        get_activity("dnf_bind_phone").run(_ctx(http))
    assert "风控拦截" in str(exc_info.value)
    assert exc_info.value.details == ["未导入 QC 登录态，跳过自动绑定检查，继续活动"]


def test_reward_failed_raises_activity_error() -> None:
    http = FakeHttp(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 0, "bindFlag": 0, "iIntegral": 0, "isMonthDo": 0}},
            {"iRet": 1, "sMsg": "未绑定角色"},
        ]
    )
    with pytest.raises(ActivityError) as exc_info:
        get_activity("dnf_bind_phone").run(_ctx(http))
    assert "未绑定角色" in str(exc_info.value)
    assert exc_info.value.details == ["未导入 QC 登录态，跳过自动绑定检查，继续活动"]


def test_send_point_limit_is_done_not_failed() -> None:
    """服务器返回“已达到上限”视为已达成，不应记为 failed。"""
    http = FakeHttp(
        [
            _desc(),
            {"iRet": 0, "jData": {"isGetReward": 1, "bindFlag": 0, "iIntegral": 0, "isMonthDo": 0}},
            {"iRet": 1, "sMsg": "已达到上限"},
        ]
    )
    result = get_activity("dnf_bind_phone").run(_ctx(http))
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
    result = get_activity("dnf_bind_phone").run(_ctx(http))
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
    result = get_activity("dnf_bind_phone").run(_ctx(http))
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
        get_activity("dnf_bind_phone").run(_ctx(http))
    assert "活动未开始" in str(exc_info.value)
    # 首次绑定奖励已在失败前完成，应保留细节
    assert exc_info.value.details == [
        "未导入 QC 登录态，跳过自动绑定检查，继续活动",
        "首次绑定奖励已领取过",
    ]


def test_malformed_query_response_raises_activity_error() -> None:
    """响应结构异常（缺 jData/字段非数字）应转为 ActivityError 而非裸 ValueError。"""
    http = FakeHttp([_desc(), {"iRet": 0}])
    with pytest.raises(ActivityError) as exc_info:
        get_activity("dnf_bind_phone").run(_ctx(http))
    assert "解析失败" in str(exc_info.value)


# ---- 软性自动绑定（optional_role） ----


class _FakeRoleBinding:
    """记录 ensure_bound 调用，并按用例返回/抛错。"""

    result = True
    error: Exception | None = None
    details: list[str] = []

    def __init__(self, ctx: ActivityContext, client: object) -> None:
        pass

    def ensure_bound(self, details: list[str]) -> bool:
        details.extend(self.details)
        if self.error is not None:
            raise self.error
        return self.result


def _run_with_binding(
    monkeypatch: pytest.MonkeyPatch, *, qc: bool, fake: type[_FakeRoleBinding]
) -> tuple[object, FakeHttp]:
    import app.activities.configured_ide as configured_ide

    monkeypatch.setattr(configured_ide, "RoleBindingService", fake)
    http = FakeHttp(_full_responses())
    result = get_activity("dnf_bind_phone").run(_ctx(http, qc=qc))
    return result, http


def test_optional_role_auto_binds_and_continues(monkeypatch: pytest.MonkeyPatch) -> None:
    """有 QC 凭证时自动绑定活动角色，然后照常领奖。"""
    fake = type(
        "Binding",
        (_FakeRoleBinding,),
        {"result": True, "error": None, "details": ["活动角色已绑定：东北一区-测试"]},
    )
    result, http = _run_with_binding(monkeypatch, qc=True, fake=fake)
    assert result.success is True
    assert any("活动角色已绑定" in d for d in result.details)  # type: ignore[union-attr]
    assert _flow_ids(http) == ["414203", "415395", "415262", "415424"]


def test_optional_role_no_djc_role_continues(monkeypatch: pytest.MonkeyPatch) -> None:
    """道聚城确实没有 DNF 角色时不阻断，活动页自己的提示继续生效。"""
    fake = type(
        "Binding",
        (_FakeRoleBinding,),
        {"result": False, "error": None, "details": []},
    )
    result, http = _run_with_binding(monkeypatch, qc=True, fake=fake)
    assert result.success is True
    assert any("道聚城未绑定" in d for d in result.details)  # type: ignore[union-attr]
    assert _flow_ids(http) == ["414203", "415395", "415262", "415424"]


def test_optional_role_bind_error_continues(monkeypatch: pytest.MonkeyPatch) -> None:
    """绑定相关服务端错误软跳过，不中断领奖。"""
    fake = type(
        "Binding",
        (_FakeRoleBinding,),
        {
            "result": True,
            "error": ActivityError("请先绑定大区！"),
            "details": [],
        },
    )
    result, http = _run_with_binding(monkeypatch, qc=True, fake=fake)
    assert result.success is True
    assert any("自动绑定活动角色未完成" in d for d in result.details)  # type: ignore[union-attr]
    assert _flow_ids(http) == ["414203", "415395", "415262", "415424"]


def test_optional_role_without_qc_continues(monkeypatch: pytest.MonkeyPatch) -> None:
    """无 QC 凭证不整体跳过，已绑过角色的用户仍能领奖。"""
    fake = type("Binding", (_FakeRoleBinding,), {"result": True, "error": None, "details": []})
    result, http = _run_with_binding(monkeypatch, qc=False, fake=fake)
    assert result.success is True
    assert any("未导入 QC" in d for d in result.details)  # type: ignore[union-attr]
    assert _flow_ids(http) == ["414203", "415395", "415262", "415424"]


def test_optional_role_network_error_still_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """网络/风控等非绑定类错误不能被软模式吞掉。"""
    import app.activities.configured_ide as configured_ide

    fake = type(
        "Binding",
        (_FakeRoleBinding,),
        {
            "result": True,
            "error": ActivityError("网络异常"),
            "details": [],
        },
    )
    monkeypatch.setattr(configured_ide, "RoleBindingService", fake)
    with pytest.raises(ActivityError, match="网络异常"):
        get_activity("dnf_bind_phone").run(_ctx(FakeHttp(_full_responses()), qc=True))


def _exchange_responses(count: int) -> list[dict]:
    """查询 + 两个领取动作 + N 次兑换。"""
    return [_desc(), _full_responses()[1], {"iRet": 0}, {"iRet": 0}] + [
        {"iRet": 0} for _ in range(count)
    ]


def test_baibao_exchange_window_is_configured() -> None:
    """百宝库兑换窗口按用户提供的本期日期写入。"""
    config = get_activity("dnf_bind_phone").config  # type: ignore[attr-defined]
    assert config["time_windows"] == [
        {
            "start": "2025-07-01T00:00:00",
            "end": "2029-03-31T23:59:59",
            "vars": {},
        }
    ]


def test_exchange_uses_selected_item_index() -> None:
    """设置选择纯净的增幅书（index=0）时，兑换请求带 iIndex=0。"""
    http = FakeHttp(_exchange_responses(1))
    result = get_activity("dnf_bind_phone").run(
        _ctx(
            http,
            credentials={
                "activity_extra.bind_phone_exchange_index": "0",
                "activity_extra.bind_phone_exchange_count": "1",
            },
        )
    )
    assert result.success, result.message
    exchange = [d for _, d in http.posts if d["iChartId"] == "415424"]
    assert len(exchange) == 1
    assert exchange[0]["iIndex"] == "0"


def test_exchange_count_is_capped_by_points() -> None:
    """积分 5、兑换装备提升礼盒（2 分）设 3 次，实际只兑换 2 次。"""
    http = FakeHttp(_exchange_responses(2))
    result = get_activity("dnf_bind_phone").run(
        _ctx(
            http,
            credentials={
                "activity_extra.bind_phone_exchange_index": "2",
                "activity_extra.bind_phone_exchange_count": "3",
            },
        )
    )
    assert result.success, result.message
    exchange = [d for _, d in http.posts if d["iChartId"] == "415424"]
    assert len(exchange) == 2
    assert all(d["iIndex"] == "2" for d in exchange)


def test_exchange_disabled_when_index_negative() -> None:
    """设置为「不自动兑换」时只领取积分，不发兑换请求。"""
    http = FakeHttp(_exchange_responses(0))
    result = get_activity("dnf_bind_phone").run(
        _ctx(
            http,
            credentials={
                "activity_extra.bind_phone_exchange_index": "-1",
                "activity_extra.bind_phone_exchange_count": "0",
            },
        )
    )
    assert result.success, result.message
    assert "415424" not in _flow_ids(http)
    assert any("未配置自动兑换" in d for d in result.details)  # type: ignore[union-attr]


def test_bind_phone_settings_module_exposes_items() -> None:
    """设置弹窗列出七个百宝库道具，并写入 activity-extra 凭证键。"""
    from pathlib import Path

    src = Path("src/app/ui/bind_phone_settings.py").read_text(encoding="utf-8")
    assert "EXCHANGE_ITEMS" in src
    for name in ("纯净的增幅书", "+7装备增幅券", "抗疲劳秘药(1点)"):
        assert name in src
    assert "activity_extra.bind_phone_exchange_index" in src
    assert "activity_extra.bind_phone_exchange_count" in src
    page = Path("src/app/ui/pages/activities_page.py").read_text(encoding="utf-8")
    # 专属设置入口由注册表驱动：百宝库在 services 注册表里登记，
    # activities_page 通过 opener 映射打开弹窗（不再写死 code == 分支）。
    services = Path("src/app/ui/services.py").read_text(encoding="utf-8")
    assert '"dnf_bind_phone": OwnSettingSpec(' in services
    assert "百宝库设置" in services
    assert "bind_phone_settings.open_bind_phone_dialog" in page

