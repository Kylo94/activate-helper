"""DNF 助手编年史：任务按钮、等级奖励、兑换、抽奖与绑定测试。"""

import base64
import json
from typing import Any

import pytest

import app.activities.builtin.dnf_chronicle as chronicle_mod
import app.services.role_binding as role_binding
from app.activities.base import ActivityContext
from app.models import GameAccount
from app.services.role_binding import DnfRole


class FakeHttp:
    def __init__(self, responses: dict[str, dict[str, Any]] | None = None) -> None:
        self._responses = responses or {}
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.headers: list[dict[str, str]] = []
        self.yoyo_headers: list[dict[str, str]] = []

    def post_form(
        self, url: str, *, data: dict[str, str], headers: dict[str, str]
    ) -> dict[str, Any]:
        if "/yoyo/dnf/" in url:
            api = url.split("/yoyo/dnf/", 1)[-1]
            default: dict[str, Any] = {"returnCode": 0, "returnMsg": "", "data": {}}
            self.yoyo_headers.append(headers)
        else:
            api = url.split("api.dnfhelper.qq.com/", 1)[-1]
            default = {"result": 0, "returnCode": 0, "data": {}}
        self.calls.append((api, data))
        self.headers.append(headers)
        return self._responses.get(api, default)

    def get_json(
        self,
        url: str,
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        api = url.split("/peak/", 1)[-1] if "/peak/" in url else url.split("/yoyo/dnf/", 1)[-1]
        data = {str(k): str(v) for k, v in (params or {}).items()}
        self.calls.append((api, data))
        if headers:
            self.headers.append(headers)
        return self._responses.get(api, {"code": 200, "msg": "success", "data": {}})

    def close(self) -> None:
        pass


class FakeRoleBindingService:
    def __init__(self, ctx: ActivityContext, client: Any) -> None:
        pass

    def resolve_role(self) -> DnfRole:
        return DnfRole(
            role_id="12345",
            role_name="Kylo",
            service_id="1",
            service_name="东北一区",
            area_id="1",
            area_name="东北",
        )


def _ok(data: Any = None) -> dict[str, Any]:
    return {"returnCode": 0, "returnMsg": "", "data": {} if data is None else data}


def _ctx(
    fake: FakeHttp,
    extra_credentials: dict[str, str] | None = None,
    steps: list[tuple[str, str, str]] | None = None,
) -> ActivityContext:
    def on_step(label: str, status: str, detail: str) -> None:
        if steps is not None:
            steps.append((label, status, detail))

    credentials = {
        "helper_userId": "u",
        "helper_token": "t",
        "helper_roleId": "r",
        **(extra_credentials or {}),
    }
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o123", platform="qq"),
        uin="o123",
        skey="skey",
        openid="qc-openid",
        access_token="qc-token",
        credentials=credentials,
        http=fake,  # type: ignore[arg-type]
        device_id="d" * 64,
        on_step=on_step,
    )


def _apis(fake: FakeHttp, name: str) -> list[dict[str, str]]:
    return [data for api, data in fake.calls if api == name]


_TASK_LOG_LABELS = (
    "签到",
    "浏览一篇内容",
    "圈子详情页",
    "推荐通关地下城3次",
    "登录游戏",
    "查看地区排行榜",
    "分享助手周报",
)


def _task_lines(steps: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """终态任务日志行（running 中间步骤不算，UI 也会过滤掉）。"""
    return [
        (label, status, detail)
        for label, status, detail in steps
        if label in _TASK_LOG_LABELS and status in ("success", "skipped", "failed")
    ]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(role_binding, "RoleBindingService", FakeRoleBindingService)
    monkeypatch.setattr(chronicle_mod.time, "sleep", lambda _: None)


def test_only_task_type_2_is_reported() -> None:
    """H5 6jt0 规则：只有 taskType=2 && mStatus=0 的任务 actionreport，008 例外。"""
    fake = FakeHttp(
        {
            "getUserTaskList": _ok(
                {
                    "taskList": [
                        {
                            "mActionId": "043",
                            "mStatus": 0,
                            "taskType": 1,
                            "mExp": 5,
                            "jumpUrl": "app://x",
                        },
                        {
                            "mActionId": "047",
                            "mStatus": 0,
                            "taskType": 2,
                            "mExp": 12,
                            "jumpUrl": "app://x",
                        },
                        {
                            "mActionId": "008",
                            "mStatus": 0,
                            "taskType": 2,
                            "mExp": 10,
                            "jumpUrl": "https://x",
                        },
                        {
                            "mActionId": "009",
                            "mStatus": 0,
                            "taskType": 1,
                            "mExp": 24,
                            "jumpUrl": "",
                        },
                        {"mActionId": "050", "mStatus": 2, "taskType": 1, "mExp": 7},
                    ]
                }
            ),
            "doactionincrexp": _ok(5),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))

    assert result.success is True
    reported = [data["actionId"] for data in _apis(fake, "actionreport")]
    assert reported == ["047", "008"]
    assert "043" not in reported
    claimed = [data["actionId"] for data in _apis(fake, "doactionincrexp")]
    # 7 项清单里的任务都真实发一次领取（不盲信 mStatus 缓存），由服务端判定；
    # 050 不在清单内不领取。
    assert {"043", "045", "009", "005", "047", "008"} <= set(claimed)
    assert "050" not in claimed
    # 日志只打印 7 项任务，每项一条；领到的经验显示取 mExp（非累计 data=5）
    lines = {label: (status, detail) for label, status, detail in _task_lines(steps)}
    assert list(lines) == list(_TASK_LOG_LABELS)
    assert lines["查看地区排行榜"] == ("success", "已领取经验 +12")
    assert lines["分享助手周报"] == ("success", "已领取经验 +10")
    assert lines["签到"][0] == "skipped"


def test_task_hint_is_exact_requested_list() -> None:
    """任务提示只列指定清单，不夹带实现说明或额外待办。"""
    expected = (
        "周任务查看地区排行榜\n"
        "周任务分享\n"
        "助手周报\n"
        "每日任务：\n"
        "1. 浏览一篇内容\n"
        "2. 进入圈子详情页\n"
        "3. 通过电商 3 次\n"
        "4. 登录游戏"
    )
    assert chronicle_mod._TASK_HINT == expected
    assert chronicle_mod.DnfChronicleActivity.manual_notes == expected

    fake = FakeHttp()
    steps: list[tuple[str, str, str]] = []
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))

    assert result.success is True
    # 任务提示保留在明细折叠区，但不再占用 7 条主日志行
    assert expected in result.details
    assert len(_task_lines(steps)) == 7
    assert not any(label == "手动任务提示" for label, _, _ in steps)


def test_clsq_verify_header_and_post_params() -> None:
    """Clsq-Verify 缺失会 401；POST 还需带 H5 拦截器注入参数。"""
    fake = FakeHttp()
    chronicle_mod.DnfChronicleActivity().run(_ctx(fake))

    assert fake.yoyo_headers, "没有任何 yoyo 请求头"
    for headers in fake.yoyo_headers:
        assert headers["Clsq-Verify"] == base64.b64encode(b"t;123;u").decode()
        assert headers["Access-Control-Request-Headers"] == "Clsq-Verify"
        assert "GameHelper_1006" in headers["User-Agent"]

    binds = _apis(fake, "getcheatguardbinding")
    assert binds
    for key in ("userId", "token", "uin", "tghappid", "cRand", "sig"):
        assert key in binds[0]
    # 实测：注入 cGameId/getNavUaStr 等参数会导致 sig verification failed 401
    for key in ("cGameId", "cCurrentGameId", "cClientVersionCode", "getNavUaStr"):
        assert key not in binds[0]


def test_peak_get_sig_is_not_pre_encoded() -> None:
    """GET 的 sig 必须保持原始 base64；提前 quote_plus 会被二次编码导致 401。"""
    from app.chronicle_sign import sign_params

    params = {"userId": "u", "appidTask": "1000042"}
    for method, path in (
        ("GET", "/peak/list/basic"),
        ("POST", "/yoyo/dnf/getUserTaskList"),
    ):
        sig = sign_params(method, path, params)["sig"]
        assert "%" not in sig, f"{method} sig 被提前 URL 编码: {sig}"
        assert base64.b64decode(sig, validate=True)


def test_signs_in_before_claiming_gift(monkeypatch: pytest.MonkeyPatch) -> None:
    """当天未签到时，先 doactionincrexp(001) 签到再领礼物（H5 同款）。"""
    import datetime

    today = datetime.date.today().isoformat()
    fake = FakeHttp(
        {
            "getusersigninrecord": _ok({today: 0}),
            "getmonthsigngifts": _ok(
                {today: {"sDays": today.replace("-", ""), "sLbcode": "g1", "giftStatus": 0}}
            ),
            "getUserTaskList": _ok(
                {"taskList": [{"mActionId": "001", "mStatus": 0, "taskType": 1}]}
            ),
            "send/sign": _ok(),
            "doactionincrexp": _ok(10),
        }
    )
    monkeypatch.setattr(chronicle_mod.time, "strftime", lambda fmt: today)
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake))

    assert result.success is True
    exp_calls = _apis(fake, "doactionincrexp")
    assert any(d["actionId"] == "001" for d in exp_calls)
    sign_calls = _apis(fake, "send/sign")
    assert len(sign_calls) == 1
    assert sign_calls[0]["date"] == today
    assert sign_calls[0]["sLbcode"] == "g1"
    assert sign_calls[0]["exNum"] == "1"


def test_claim_log_lists_signin_and_task_status() -> None:
    """领取日志需列出助手签到状态与每个任务的领取明细。"""
    import datetime

    today = datetime.date.today().isoformat()
    fake = FakeHttp(
        {
            "getusersigninrecord": _ok({today: 1}),
            "getmonthsigngifts": _ok(
                {today: {"sDays": today.replace("-", ""), "sLbcode": "g1", "giftStatus": 1}}
            ),
            "getUserTaskList": _ok(
                {
                    "taskList": [
                        {
                            "mActionId": "001",
                            "mStatus": 2,
                            "taskType": 1,
                            "mExp": 10,
                            "name": "签到",
                        },
                        {
                            "mActionId": "043",
                            "mStatus": 2,
                            "taskType": 1,
                            "mExp": 5,
                            "name": "浏览内容",
                        },
                    ]
                }
            ),
            "send/sign": _ok(),
            "doactionincrexp": _ok(5),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))

    assert result.success is True
    lines = {label: (status, detail) for label, status, detail in _task_lines(steps)}
    assert "已签" in lines["签到"][1]
    assert lines["浏览一篇内容"] == ("success", "已领取经验 +5")
    # 明细折叠区保留每个任务的状态与经验配置，便于排障
    assert any("任务 001" in d and "经验=10" in d for d in result.details)
    assert any("任务 043" in d and "经验=5" in d for d in result.details)


def test_h5_params_clean_dirty_credentials() -> None:
    """助手链接带空格、uin 带前导 0、uniqueRoleId 误用 roleId 都会导致签名 401。"""
    role = DnfRole("48100914", "x", "13", "东北一区", "1", "东北")
    common = chronicle_mod._h5_common(
        "4 43716527",
        "DPvVdygN",
        "1644324338",
        "0903467977",
        role,
        "app-openid",
        "qc-token",
    )
    assert common["userId"] == "443716527"
    assert common["uin"] == "903467977"
    assert common["uniqueRoleId"] == "1644324338"
    assert common["sRoleId"] == "48100914"


def test_browse_tasks_are_lit_via_dnfhelper_api() -> None:
    """taskType=1 有 jumpUrl 的任务，靠主站业务访问（moment/detail + reportexposure）点亮。"""
    class GameTaskAwareHttp(FakeHttp):
        """游戏内任务（009）服务端拒绝领取，贴近真实响应。"""

        def post_form(self, url: str, *, data: dict[str, str], headers: dict[str, str]) -> Any:
            if "/yoyo/dnf/doactionincrexp" in url and data.get("actionId") == "009":
                self.calls.append(("doactionincrexp", data))
                return {"returnCode": 0, "returnMsg": "", "data": 0}
            return super().post_form(url, data=data, headers=headers)

    fake = GameTaskAwareHttp(
        {
            "getUserTaskList": _ok(
                {
                    "taskList": [
                        {
                            "mActionId": "043",
                            "mStatus": 0,
                            "taskType": 1,
                            "mExp": 5,
                            "jumpUrl": "app://x",
                        },
                        {
                            "mActionId": "045",
                            "mStatus": 0,
                            "taskType": 1,
                            "mExp": 4,
                            "jumpUrl": "app://y",
                        },
                        {
                            "mActionId": "009",
                            "mStatus": 0,
                            "taskType": 1,
                            "mExp": 24,
                            "jumpUrl": "",
                        },
                        {"mActionId": "050", "mStatus": 2, "taskType": 1, "mExp": 7},
                    ]
                }
            ),
            "moment/hottopiclist": {
                "result": 0,
                "data": {
                    "list": [{"momentList": [{"momentId": "320751414", "iInfoId": "2030097401"}]}]
                },
            },
            "moment/detail": {"result": 0, "data": {}},
            "report/reportexposure": {"result": 0, "data": True},
            "doactionincrexp": _ok(5),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))

    assert result.success is True
    moment = [d for api, d in fake.calls if api == "moment/detail"]
    exposure = [d for api, d in fake.calls if api == "report/reportexposure"]
    assert moment and moment[0]["momentId"] == "320751414"
    assert exposure and exposure[0]["infoIds"] == "2030097401"
    rank = [d for api, d in fake.calls if api == "near/getlbsranklist"]
    assert rank and rank[0]["type"] == "1"
    # 043/045 浏览点亮且领到经验 → success；009 游戏内任务不做领取 → skipped
    lines = {label: status for label, status, _ in _task_lines(steps)}
    assert lines["浏览一篇内容"] == "success"
    assert lines["圈子详情页"] == "success"
    assert lines["推荐通关地下城3次"] == "skipped"


def test_unfinished_game_task_claim_is_skipped() -> None:
    """游戏内任务未完成时服务端拒绝（data=0），脚本安静跳过不报错。"""
    fake = FakeHttp(
        {
            "getUserTaskList": _ok({"taskList": [{"mActionId": "009", "mStatus": 2}]}),
            "doactionincrexp": {"returnCode": 1, "returnMsg": "任务未完成", "data": {}},
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))

    assert result.success is True
    claimed = _apis(fake, "doactionincrexp")
    assert claimed and any(d["actionId"] == "009" for d in claimed)
    assert all("accType" not in d for d in claimed)
    lines = {label: (status, detail) for label, status, detail in _task_lines(steps)}
    assert lines["推荐通关地下城3次"][0] == "skipped"


def test_peak_params_have_no_empty_template_keys() -> None:
    """空模板参数会让 send/basic 返回 code=51，必须保留 H5 同款参数集。"""
    params = chronicle_mod._peak_params(
        {"userId": "u", "token": "t", "openid": "o"},
        "send/basic",
        amsid="basic_0001",
        num=1,
    )
    for key in ("iCard", "iNum", "exNum", "date_chronicle_sign_in", "appid"):
        assert key not in params, f"不应携带空模板参数 {key}"
    assert params["amsid"] == "basic_0001"
    assert params["appidTask"] == "1000042"


def test_basic_level_rewards_are_claimed() -> None:
    fake = FakeHttp(
        {
            "list/basic": {
                "code": 200,
                "msg": "success",
                "basic1List": [
                    {
                        "isLock": 0,
                        "isUsed": 0,
                        "sLbCode": "basic_0001",
                        "iLbSel1": 1,
                    }
                ],
                "basic2List": [],
            },
            "send/basic": _ok(),
        }
    )
    steps: list[tuple[str, str, str]] = []
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))

    assert result.success is True
    assert len(_apis(fake, "send/basic")) == 1
    # 等级奖励仍在明细区记录，但不再占用 7 条主日志行
    assert any("领取等级奖励 1 份" in d for d in result.details)
    assert all(status == "running" for label, status, _ in steps if label == "领取等级奖励")


def test_basic_level_rewards_accept_data_wrapped_response() -> None:
    """兼容旧结构：奖励列表包在 data 里时也能领取。"""
    fake = FakeHttp(
        {
            "list/basic": _ok(
                {
                    "basic1List": [
                        {
                            "isLock": 0,
                            "isUsed": 0,
                            "sLbCode": "basic_0002",
                            "iLbSel1": 0,
                        }
                    ],
                    "basic2List": [],
                }
            ),
            "send/basic": _ok(),
        }
    )
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake))

    assert len(_apis(fake, "send/basic")) == 1
    assert any("领取等级奖励 1 份" in d for d in result.details)


def test_exchange_and_lottery_use_credentials() -> None:
    fake = FakeHttp(
        {
            "list/exchange": _ok(
                {
                    "level": 5,
                    "exp": 30,  # 真实响应只有累计经验 exp，不是可消费余额
                    "gifts": [
                        {
                            "sLbcode": "ex_0001",
                            "iCard": 10,
                            "iNum": 5,
                            "iLevel": 1,
                            "isLock": 0,
                            "usedNum": 0,
                        }
                    ],
                }
            ),
            "send/exchange": _ok(),
            "getUserActivityTopInfo": _ok({"point": 10}),
            "send/lottery": {"returnCode": 0, "returnMsg": "", "giftName": "+8券"},
        }
    )
    creds = {
        "helper_exchange_items": json.dumps([{"sLbcode": "ex_0001"}]),
        "helper_lottery": "1",
    }
    steps: list[tuple[str, str, str]] = []
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, creds, steps))

    assert result.success is True
    # 余额只认 getUserActivityTopInfo().point=10（iCard=10 → 1 次），
    # list/exchange 的 exp=30 是累计经验，不能当碎片用。
    assert len(_apis(fake, "send/exchange")) == 1
    assert len(_apis(fake, "send/lottery")) == 1
    assert any("兑换道具 1 次" in d for d in result.details)
    assert any("碎片抽奖 1 次" in d for d in result.details)
    assert all(
        status == "running" for label, status, _ in steps if label in ("兑换道具", "碎片抽奖")
    )


def test_fetch_exchange_items_uses_peak_get(monkeypatch: pytest.MonkeyPatch) -> None:
    """设置弹窗读取兑换列表走 peak GET，不再用会 401 的 yoyo POST。"""
    import app.db as db_module
    import app.runner as runner
    from app.config import Settings

    class DummySession:
        def __enter__(self) -> "DummySession":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    fake = FakeHttp(
        {
            "list/exchange": {
                "code": 200,
                "msg": "success",
                "data": {
                    "gifts": [
                        {
                            "sLbcode": "ex_0001",
                            "sName": "材质转换器",
                            "iCard": 10,
                            "iNum": 5,
                            "usedNum": 1,
                            "iLevel": 2,
                        }
                    ]
                },
            }
        }
    )
    ctx = _ctx(fake)
    settings = Settings(_env_file=None, secret_key="test-secret-key")
    monkeypatch.setattr(db_module, "create_session", lambda: DummySession())
    monkeypatch.setattr(
        runner,
        "build_activity_context",
        lambda db, account_id, settings_arg, activity_code="": ctx,
    )

    options = chronicle_mod.fetch_exchange_items(1, settings)

    assert [opt.code for opt in options] == ["ex_0001"]
    assert [api for api, _ in fake.calls] == ["list/exchange"]


def test_exchange_reads_top_level_gifts() -> None:
    """活动执行时同样要能从顶层 gifts 找到兑换项。"""
    fake = FakeHttp(
        {
            "list/exchange": {
                "code": 200,
                "level": 16,
                "exp": 100,  # 顶层 exp 是累计经验，不是余额
                "gifts": [
                    {
                        "sLbcode": "ex_0001",
                        "iCard": 10,
                        "iNum": 5,
                        "iLevel": 1,
                        "isLock": 0,
                        "usedNum": 0,
                    }
                ],
            },
            "getUserActivityTopInfo": _ok({"point": 100}),
            "send/exchange": _ok(),
        }
    )
    # 不再需要 count：余额 100 / 单价 10、道具上限 5 → 尽量换 5 次
    creds = {"helper_exchange_items": json.dumps([{"sLbcode": "ex_0001"}])}
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, creds))
    assert any("兑换道具 5 次" in d for d in result.details)


def test_exchange_ignores_legacy_count() -> None:
    """旧配置里的 count 被忽略，仍尽量换到额度/余额受限。"""
    fake = FakeHttp(
        {
            "list/exchange": _ok(
                {
                    "level": 16,
                    "gifts": [
                        {
                            "sLbcode": "ex_0001",
                            "iCard": 10,
                            "iNum": 5,
                            "iLevel": 1,
                            "isLock": 0,
                            "usedNum": 0,
                        }
                    ],
                }
            ),
            "getUserActivityTopInfo": _ok({"point": 100}),
            "send/exchange": _ok(),
        }
    )
    # 旧格式 count=1；余额 100 / 单价 10、额度 5 → 仍换 5 次
    creds = {"helper_exchange_items": json.dumps([{"sLbcode": "ex_0001", "count": 1}])}
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, creds))
    assert len(_apis(fake, "send/exchange")) == 5
    assert any("兑换道具 5 次" in d for d in result.details)


def test_exchange_balance_uses_top_info_not_exp() -> None:
    """真实响应顶层 exp 是累计经验，余额不足时不能误用 exp 狂兑。"""
    fake = FakeHttp(
        {
            "list/exchange": {
                "code": 200,
                "level": 16,
                "exp": 608,  # 累计经验；若误当余额会 608//20=30 次
                "gifts": [
                    {
                        "sLbcode": "ex_0001",
                        "iCard": 20,
                        "iNum": 5,
                        "iLevel": 1,
                        "isLock": 0,
                        "usedNum": 0,
                    }
                ],
            },
            "getUserActivityTopInfo": _ok({"point": 10}),  # 真实余额不足 20
            "send/exchange": _ok(),
        }
    )
    creds = {"helper_exchange_items": json.dumps([{"sLbcode": "ex_0001"}])}
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, creds))
    assert _apis(fake, "send/exchange") == []
    assert any("兑换道具 0 次" in d for d in result.details)


def test_fetch_exchange_items_accepts_top_level_gifts(monkeypatch: pytest.MonkeyPatch) -> None:
    """真实 list/exchange 把 gifts/level 放响应顶层，只读 data 会得到空列表。"""
    import app.db as db_module
    import app.runner as runner
    from app.config import Settings

    class DummySession:
        def __enter__(self) -> "DummySession":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    fake = FakeHttp(
        {
            "list/exchange": {
                "code": 200,
                "msg": "success",
                "level": 16,
                "gifts": [
                    {
                        "sLbcode": "ex_0001",
                        "sName": "神秘契约礼包",
                        "iCard": "20",
                        "iNum": "5",
                        "iLevel": "5",
                        "usedNum": 0,
                    }
                ],
            }
        }
    )
    ctx = _ctx(fake)
    settings = Settings(_env_file=None, secret_key="test-secret-key")
    monkeypatch.setattr(db_module, "create_session", lambda: DummySession())
    monkeypatch.setattr(
        runner,
        "build_activity_context",
        lambda db, account_id, settings_arg, activity_code="": ctx,
    )

    options = chronicle_mod.fetch_exchange_items(1, settings)
    assert [(o.code, o.card, o.level) for o in options] == [("ex_0001", 20, 5)]


def test_qq_auto_bind_and_fixed_partner() -> None:
    fake = FakeHttp(
        {
            "getcheatguardbinding": _ok({"is_need_transfer": True}),
            "bindcheatguard": _ok(),
            "bindUserPartner": _ok(),
        }
    )
    creds = {"helper_partner_userId": "999", "helper_partner_name": "队友"}
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake, creds))

    assert result.success is True
    assert len(_apis(fake, "bindcheatguard")) == 1
    partner_calls = _apis(fake, "bindUserPartner")
    assert len(partner_calls) == 1
    assert partner_calls[0]["pUserId"] == "999"
    assert any("编年史已自动绑定 QQ" in d for d in result.details)


# ---- 兑换失败场景：每种都必须给出可读原因，不能只显示"0 次" ----


def _exchange_ctx(
    fake: FakeHttp, items: list[dict[str, Any]] | None
) -> tuple[Any, list[tuple[str, str, str]]]:
    """构造带兑换配置的上下文，返回结果与步骤记录。"""
    creds = {"helper_exchange_items": json.dumps(items)} if items is not None else {}
    steps: list[tuple[str, str, str]] = []
    return _ctx(fake, creds, steps), steps


def _exchange_detail(details: list[str]) -> str:
    """兑换明细现在只在 result.details 折叠区，不再作为主日志步骤。"""
    return " ".join(details)


def test_exchange_scenarios_report_reasons() -> None:
    """碎片不足 / 等级不足 / 已兑完 / 道具下架 / 单次上限都要写明原因。"""
    fake = FakeHttp(
        {
            "list/exchange": _ok(
                {
                    "level": 5,
                    "gifts": [
                        {
                            "sLbcode": "ex_low",
                            "sName": "低价道具",
                            "iCard": 10,
                            "iNum": 5,
                            "iLevel": 1,
                            "isLock": 0,
                            "usedNum": 0,
                        },
                        {
                            "sLbcode": "ex_high",
                            "sName": "高价道具",
                            "iCard": 100,
                            "iNum": 5,
                            "iLevel": 1,
                            "isLock": 0,
                            "usedNum": 0,
                        },
                        {
                            "sLbcode": "ex_lv",
                            "sName": "高等级道具",
                            "iCard": 10,
                            "iNum": 5,
                            "iLevel": 20,
                            "isLock": 0,
                            "usedNum": 0,
                        },
                        {
                            "sLbcode": "ex_done",
                            "sName": "已兑完道具",
                            "iCard": 10,
                            "iNum": 2,
                            "iLevel": 1,
                            "isLock": 0,
                            "usedNum": 2,
                        },
                    ],
                }
            ),
            "getUserActivityTopInfo": _ok({"point": 25}),
            "send/exchange": _ok(),
        }
    )
    items = [
        {"sLbcode": "ex_missing"},
        {"sLbcode": "ex_high"},
        {"sLbcode": "ex_lv"},
        {"sLbcode": "ex_done"},
        {"sLbcode": "ex_low"},
    ]
    ctx, steps = _exchange_ctx(fake, items)
    result = chronicle_mod.DnfChronicleActivity().run(ctx)
    detail = _exchange_detail(result.details)

    assert result.success is True
    assert "ex_missing 未找到" in detail
    assert "高价道具 碎片不足（余额 25，需 100/次）" in detail
    assert "高等级道具 等级不足（当前 LV5，需 LV20）" in detail
    assert "已兑完道具 已达上限 2/2" in detail
    # 尽量兑换：余额 25 / 单价 10 → 换到余额不足的 2 次为止
    assert "低价道具 兑换 2 次" in detail
    assert "碎片余额仅够 2 次" in detail
    assert len(_apis(fake, "send/exchange")) == 2
    assert any("兑换道具 2 次" in d for d in result.details)


def test_exchange_reports_exchange_failure_reason() -> None:
    """兑换接口返回失败时要写明失败原因，且不中断后续道具。"""
    fake = FakeHttp(
        {
            "list/exchange": _ok(
                {
                    "level": 5,
                    "gifts": [
                        {
                            "sLbcode": "ex_a",
                            "sName": "道具A",
                            "iCard": 10,
                            "iNum": 5,
                            "iLevel": 1,
                            "isLock": 0,
                            "usedNum": 0,
                        },
                        {
                            "sLbcode": "ex_b",
                            "sName": "道具B",
                            "iCard": 10,
                            "iNum": 5,
                            "iLevel": 1,
                            "isLock": 0,
                            "usedNum": 0,
                        },
                    ],
                }
            ),
            "getUserActivityTopInfo": _ok({"point": 30}),
        }
    )
    # send/exchange 第一次失败、之后成功：FakeHttp 无状态，这里直接用失败响应
    fake._responses["send/exchange"] = {"returnCode": -1, "returnMsg": "系统繁忙"}
    ctx, steps = _exchange_ctx(fake, [{"sLbcode": "ex_a"}, {"sLbcode": "ex_b"}])
    result = chronicle_mod.DnfChronicleActivity().run(ctx)
    detail = _exchange_detail(result.details)

    assert "道具A 兑换 0 次" in detail
    assert "第 1 次失败：系统繁忙" in detail
    assert "道具B 兑换 0 次" in detail
    assert len(_apis(fake, "send/exchange")) == 2  # 两个道具都尝试了


def test_exchange_missing_config_and_bad_balance_report_reasons() -> None:
    """未配置清单、余额查询失败都要明确提示。"""
    fake = FakeHttp({"list/exchange": _ok({"level": 5, "gifts": []})})
    ctx, steps = _exchange_ctx(fake, None)
    result = chronicle_mod.DnfChronicleActivity().run(ctx)
    assert "未配置兑换清单" in _exchange_detail(result.details)

    fake2 = FakeHttp(
        {
            "list/exchange": _ok({"level": 5, "gifts": []}),
            "getUserActivityTopInfo": {"returnCode": -1, "returnMsg": "查询失败"},
        }
    )
    ctx2, steps2 = _exchange_ctx(fake2, [{"sLbcode": "ex_0001"}])
    result2 = chronicle_mod.DnfChronicleActivity().run(ctx2)
    assert "查询碎片余额失败（查询失败）" in _exchange_detail(result2.details)


# ---- 排行榜周任务点亮稳定性 ----


def test_lbs_ranklist_retries_on_failure() -> None:
    """排行榜请求偶发失败时重试，成功即返回；全失败返回最后一次响应。"""
    from app.http.dnfhelper_api import DnfHelperApi

    class SequenceHttp(FakeHttp):
        def __init__(self, seq: list[dict[str, Any]]) -> None:
            super().__init__()
            self._seq = list(seq)

        def post_form(
            self, url: str, *, data: dict[str, str], headers: dict[str, str]
        ) -> dict[str, Any]:
            if "near/getlbsranklist" in url:
                self.calls.append(("near/getlbsranklist", data))
                return self._seq.pop(0) if self._seq else {"result": -1}
            return super().post_form(url, data=data, headers=headers)

    fake = SequenceHttp(
        [
            {"result": -1, "returnMsg": "busy"},
            {"result": 1001, "returnMsg": "retry"},
            {"result": 0, "data": {}},
        ]
    )
    api = DnfHelperApi(fake, "u", "t", "123")  # type: ignore[arg-type]
    ok_flag, res = api.lbs_ranklist(role_id="r")
    assert ok_flag is True
    assert res.get("result") == 0
    assert len([c for c in fake.calls if c[0] == "near/getlbsranklist"]) == 3

    fake2 = SequenceHttp([{"result": -1}] * 3)
    api2 = DnfHelperApi(fake2, "u", "t", "123")  # type: ignore[arg-type]
    ok2, res2 = api2.lbs_ranklist(role_id="r")
    assert ok2 is False
    assert res2.get("result") == -1
    assert len([c for c in fake2.calls if c[0] == "near/getlbsranklist"]) == 3


def test_visit_rank_page_calls_all_four_apis_in_order() -> None:
    """真机抓包顺序：ranklist → alllocations → professionlist → describepageinfo。

    只发 ranklist 时任务偶发点不亮；必须按真机页面加载顺序补全 4 个接口，
    且伴随接口参数与抓包一致（gameId=10014 / type=1）。
    """
    from app.http.dnfhelper_api import DnfHelperApi

    fake = FakeHttp()
    api = DnfHelperApi(fake, "443716527", "rVxPuAHK", "903467977")  # type: ignore[arg-type]
    ok_flag, _ = api.visit_rank_page(role_id="1644324338")
    assert ok_flag is True
    near_calls = [a for a, _ in fake.calls if a.startswith("near/")]
    assert near_calls == [
        "near/getlbsranklist",
        "near/getalllocations",
        "near/getlbsprofessionlist",
        "near/getdescribepageinfo",
    ]
    params = dict(fake.calls)
    assert params["near/getlbsranklist"]["roleId"] == "1644324338"
    assert params["near/getlbsprofessionlist"]["gameId"] == "10014"
    assert params["near/getdescribepageinfo"]["type"] == "1"
    assert params["near/getdescribepageinfo"]["gameId"] == "10014"


def test_visit_rank_page_companion_failure_does_not_fail_lighting() -> None:
    """伴随接口抛 HttpError 时不影响主接口点亮结果，也不打断后续接口。"""
    from app.http.client import HttpError
    from app.http.dnfhelper_api import DnfHelperApi

    class CompanionFails(FakeHttp):
        def post_form(
            self, url: str, *, data: dict[str, str], headers: dict[str, str]
        ) -> dict[str, Any]:
            if "near/getalllocations" in url:
                self.calls.append(("near/getalllocations", data))
                raise HttpError("companion down")
            return super().post_form(url, data=data, headers=headers)

    fake = CompanionFails()
    api = DnfHelperApi(fake, "u", "t", "123")  # type: ignore[arg-type]
    ok_flag, res = api.visit_rank_page(role_id="r")
    assert ok_flag is True
    assert res.get("result") == 0
    near_calls = [a for a, _ in fake.calls if a.startswith("near/")]
    assert "near/getlbsranklist" in near_calls
    assert "near/getdescribepageinfo" in near_calls


def test_ranklist_visited_even_with_empty_task_list() -> None:
    """核心回归：任务列表为空（无 mStatus=0 项）时也必须访问排行榜。

    实测该周任务在列表没有待办项时依然没点亮，mStatus 有延迟/缓存，
    因此排行榜访问不能依赖列表状态判断，必须无条件发出。
    """
    fake = FakeHttp({"getUserTaskList": _ok({"taskList": []})})
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake))
    assert result.success is True
    assert [d for api, d in fake.calls if api == "near/getlbsranklist"]
    detail = next(d for d in result.details if "排行榜点亮" in d)
    assert "排行榜点亮 成功" in detail


def test_ranklist_failure_logged_in_detail() -> None:
    """排行榜访问失败时，日志明确显示失败与返回码，便于诊断。"""
    fake = FakeHttp(
        {
            "getUserTaskList": _ok(
                {
                    "taskList": [
                        {"mActionId": "046", "mStatus": 0, "taskType": 1, "jumpUrl": "app://rank"}
                    ]
                }
            ),
            "near/getlbsranklist": {"result": 1001, "returnMsg": "系统繁忙"},
        }
    )
    result = chronicle_mod.DnfChronicleActivity().run(_ctx(fake))
    detail = next(d for d in result.details if "排行榜点亮" in d)
    assert "失败(result=1001)" in detail


# ---- 用户指定的 7 条任务日志 + 任务 gameId=1006（H5 真实映射） ----


def test_log_has_exactly_seven_task_lines() -> None:
    """主日志只打印 7 条任务结论，顺序与用户指定一致，且每条有成功/失败结论。"""
    import datetime

    today = datetime.date.today().isoformat()
    steps: list[tuple[str, str, str]] = []
    chronicle_mod.DnfChronicleActivity().run(_ctx(FakeHttp(), steps=steps))
    assert _task_lines(steps) == [
        ("签到", "skipped", f"签到[{today} 未签,礼物无]，跳过"),
        ("浏览一篇内容", "skipped", "未完成跳过"),
        ("圈子详情页", "skipped", "未完成跳过"),
        ("推荐通关地下城3次", "skipped", "未完成跳过"),
        ("登录游戏", "skipped", "未完成跳过"),
        ("查看地区排行榜", "skipped", "未完成跳过"),
        ("分享助手周报", "skipped", "未完成跳过"),
    ]
    # 旧的非任务终态步骤（绑定/累计签到/等级/兑换/抽奖/提示）不再进主日志
    assert not any(
        status in ("success", "skipped", "failed")
        for label, status, _ in steps
        if label not in _TASK_LOG_LABELS
    )


def test_task_apis_use_dnf_game_id_10014() -> None:
    """任务列表/点亮/领取必须用 gameId=1006，与 H5 calculation4.0 一致。

    官方 bundle（yvOp 模块）: k[subGameId=10014].gameId = 1006，
    H5 全程发 gameId=1006。误用 10014 会读到与手机 UI 相反的错位状态
    （1006 全 mStatus=1，10014 部分 mStatus=0），2026-12 真机抓包复现。
    """
    fake = FakeHttp(
        {
            "getUserTaskList": _ok(
                {
                    "taskList": [
                        {"mActionId": "047", "mStatus": 0, "taskType": 2, "jumpUrl": "app://x"},
                        {"mActionId": "008", "mStatus": 0, "taskType": 2, "jumpUrl": "https://x"},
                    ]
                }
            ),
            "doactionincrexp": _ok(12),
        }
    )
    chronicle_mod.DnfChronicleActivity().run(_ctx(fake))

    for data in _apis(fake, "getUserTaskList") + _apis(fake, "doactionincrexp"):
        assert data["gameId"] == "1006"
    for data in _apis(fake, "actionreport"):
        assert data["gameId"] == "1006"


# ---- 状态驱动日志 + 经验增量取 mExp（用户反馈的两个问题） ----


def test_exp_shows_mexp_not_cumulative_data() -> None:
    """领取经验显示取任务的 mExp，不是 doactionincrexp 返回的累计经验。

    真实凭证：doactionincrexp 返回 data=1207/1227 是累计经验，不是本次增量；
    本次增量应显示任务的 mExp（047=12、008=10）。旧代码把 1227 当增量打印成
    "+1227"，用户明确反馈该数值错误。2026-12 实测。
    """
    fake = FakeHttp(
        {
            "getUserTaskList": _ok(
                {
                    "taskList": [
                        {
                            "mActionId": "047",
                            "mStatus": 2,
                            "taskType": 2,
                            "mExp": 12,
                            "name": "排行榜",
                        },
                        {
                            "mActionId": "008",
                            "mStatus": 2,
                            "taskType": 2,
                            "mExp": 10,
                            "name": "周报",
                        },
                    ]
                }
            ),
            # 累计经验值（真实量级）不能当增量显示
            "doactionincrexp": _ok(1227),
        }
    )
    steps: list[tuple[str, str, str]] = []
    chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))

    lines = {label: (status, detail) for label, status, detail in _task_lines(steps)}
    assert lines["查看地区排行榜"] == ("success", "已领取经验 +12")
    assert lines["分享助手周报"] == ("success", "已领取经验 +10")
    assert "1227" not in lines["查看地区排行榜"][1]
    assert "1227" not in lines["分享助手周报"][1]


def test_already_claimed_task_is_skipped_not_failed() -> None:
    """任务列表 mStatus=1（已领过）且领取返回 data=0 时显示"已领取过跳过"，
    不再显示误导性的"排行榜点亮 成功；未领到经验"。"""
    fake = FakeHttp(
        {
            "getUserTaskList": _ok(
                {
                    "taskList": [
                        {
                            "mActionId": "047",
                            "mStatus": 1,
                            "taskType": 2,
                            "mExp": 12,
                            "name": "排行榜",
                        },
                        {
                            "mActionId": "008",
                            "mStatus": 1,
                            "taskType": 2,
                            "mExp": 10,
                            "name": "周报",
                        },
                    ]
                }
            ),
            "doactionincrexp": _ok(0),
        }
    )
    steps: list[tuple[str, str, str]] = []
    chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))

    lines = {label: (status, detail) for label, status, detail in _task_lines(steps)}
    assert lines["查看地区排行榜"] == ("skipped", "已领取过跳过")
    assert lines["分享助手周报"] == ("skipped", "已领取过跳过")
    # 即使 mStatus=1 也真实发一次领取，服务端 data=0 判定已领过
    claimed_ids = {d["actionId"] for d in _apis(fake, "doactionincrexp")}
    assert {"047", "008"} <= claimed_ids


def test_missing_task_in_nonempty_list_is_skipped_as_claimed() -> None:
    """任务列表有数据但缺 005（登录游戏偶发不在列表），领取 data=0 时应显示
    "已领取过跳过"，不再误报"未完成跳过"（与手机助手真实状态不符）。
    整个列表为空时不走此分支，仍按"未完成跳过"（见既有测试）。"""
    fake = FakeHttp(
        {
            "getUserTaskList": _ok(
                {
                    "taskList": [
                        {"mActionId": aid, "mStatus": 1, "taskType": 2, "mExp": 5, "name": name}
                        for aid, name in (
                            ("043", "浏览内容"),
                            ("045", "圈子详情"),
                            ("009", "通关地下城"),
                            ("047", "排行榜"),
                            ("008", "周报"),
                        )
                    ]
                    # 005 登录游戏本次未返回
                }
            ),
            "doactionincrexp": _ok(0),
        }
    )
    steps: list[tuple[str, str, str]] = []
    chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))

    lines = {label: (status, detail) for label, status, detail in _task_lines(steps)}
    assert lines["登录游戏"] == ("skipped", "已领取过跳过")
    # 缺失项仍真实发一次领取调用（保持"多调一次无害"的既有行为）
    assert any(d["actionId"] == "005" for d in _apis(fake, "doactionincrexp"))


def test_rank_lit_backfills_only_when_task_pending() -> None:
    """排行榜访问成功只能兜底点亮"列表里 mStatus=0 的 047"，列表无此项时
    不凭空把它标记为可领（否则空列表也显示"已点亮，暂未到可领状态"）。"""
    fake = FakeHttp({"getUserTaskList": _ok({"taskList": []})})
    steps: list[tuple[str, str, str]] = []
    chronicle_mod.DnfChronicleActivity().run(_ctx(fake, steps=steps))
    lines = {label: detail for label, _, detail in _task_lines(steps)}
    assert lines["查看地区排行榜"] == "未完成跳过"
