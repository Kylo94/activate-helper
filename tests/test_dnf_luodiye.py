"""JSON 配置的落地页活动测试。"""

import datetime
import json
from zoneinfo import ZoneInfo

import pytest

import app.activities.configured_ide as configured_ide
from app.activities.base import ActivityContext
from app.activities.config_loader import load_activity_configs
from app.activities.registry import get_activity
from app.models import GameAccount


class FakeHttp:
    def __init__(self, query: dict | None = None, overrides: dict[str, dict] | None = None) -> None:
        self._query = query or {
            "iRet": 0,
            "jData": {"result": {"iLotteryChance": 2, "iTotalLottery": 9}},
        }
        self._overrides = overrides or {}
        self.posts: list[dict[str, str]] = []
        self.gets: list[str] = []

    def get_json(self, url: str, *, headers: dict | None = None) -> dict:
        self.gets.append(url)
        return {
            "iRet": 0,
            "flows": {
                "646565": {"sIdeToken": "tok-query"},
                "646566": {"sIdeToken": "tok-greet"},
                "646567": {"sIdeToken": "tok-daily"},
                "647482": {"sIdeToken": "tok-visit"},
                "646569": {"sIdeToken": "tok-r1"},
                "646570": {"sIdeToken": "tok-r2"},
                "646568": {"sIdeToken": "tok-draw"},
                "646571": {"sIdeToken": "tok-cum"},
            },
        }

    def post_form(
        self,
        url: str,
        data: dict[str, str],
        *,
        cookies: str = "",
        headers: dict[str, str] | None = None,
    ) -> dict:
        self.posts.append(dict(data))
        if data["iChartId"] == "646565":
            return self._query
        return self._overrides.get(data["iChartId"], {"iRet": 0})


def _ctx(http: FakeHttp) -> ActivityContext:
    return ActivityContext(
        account=GameAccount(id=1, name="大号", uin="o10001", platform="qq"),
        uin="o10001",
        skey="skey",
        http=http,
        device_id="device-1",
    )


def _activity():
    activity = get_activity("dnf_luodiye")
    activity.config = {**activity.config, "role_binding": False}
    return activity


@pytest.fixture(autouse=True)
def _no_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(configured_ide, "sleeper", lambda seconds: None)
    monkeypatch.setattr(
        configured_ide,
        "now_in_tz",
        lambda tz: datetime.datetime(2026, 12, 2, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    )


def _flow_ids(http: FakeHttp) -> list[str]:
    return [data["iChartId"] for data in http.posts]


def test_config_uses_preprocessed_url() -> None:
    """eas_url 必须去掉 index.html，与旧版 preprocess_eas_url 对齐。"""
    config = next(c for c in load_activity_configs() if c["code"] == "dnf_luodiye")
    assert config["url"] == "https://dnf.qq.com/cp/celebration/"
    assert config["activity_id"] == "59_25Jkod"


def test_full_flow_draws_exact_remaining_count() -> None:
    http = FakeHttp()
    result = _activity().run(_ctx(http))
    assert result.success is True, result.message
    ids = _flow_ids(http)
    assert ids[0] == "646565"
    # 见面礼、每日礼、浏览、两项补签
    for flow in ["646566", "646567", "647482", "646569", "646570"]:
        assert ids.count(flow) == 1
    # 剩余 2 次抽奖
    assert ids.count("646568") == 2
    # 累计 9 次 → 领取前 3 档（3/6/9）
    assert ids.count("646571") == 3
    cum = [d for d in http.posts if d["iChartId"] == "646571"]
    assert [d["sLevelKey"] for d in cum] == ["3", "6", "9"]


def test_zero_lottery_skips_draws_and_rewards() -> None:
    http = FakeHttp({"iRet": 0, "jData": {"result": {"iLotteryChance": 0, "iTotalLottery": 0}}})
    result = _activity().run(_ctx(http))
    assert result.success is True
    assert "646568" not in _flow_ids(http)
    assert "646571" not in _flow_ids(http)


def test_lottery_cap_is_100() -> None:
    """服务端返回异常大数时不应无限循环。"""
    http = FakeHttp(
        {"iRet": 0, "jData": {"result": {"iLotteryChance": 100000, "iTotalLottery": 0}}}
    )
    result = _activity().run(_ctx(http))
    assert result.success is True
    assert _flow_ids(http).count("646568") == 100


def test_recovery_tasks_keep_task_keys() -> None:
    http = FakeHttp()
    _activity().run(_ctx(http))
    tasks = {d["sTaskKey"] for d in http.posts if d["iChartId"] in {"646569", "646570"}}
    assert tasks == {"recovery1", "recovery2"}


def test_query_error_hint_is_skip() -> None:
    http = FakeHttp({"iRet": 4, "sMsg": "请刷新页面，先绑定大区！谢谢"})
    result = _activity().run(_ctx(http))
    assert result.success is True
    assert "绑定大区" in result.message
    assert _flow_ids(http) == ["646565"]


def test_recovery_condition_unmet_soft_skips_and_continues() -> None:
    """补签任务条件未达成时记友好 detail，并继续抽奖等后续步骤。"""
    http = FakeHttp(
        overrides={"646569": {"iRet": 2003, "sMsg": "抱歉，参与条件尚未达成"}}
    )
    result = _activity().run(_ctx(http))
    assert result.success is True, result.message
    ids = _flow_ids(http)
    assert ids.count("646569") == 1
    # 第二个补签与抽奖照常执行
    assert "646570" in ids
    assert ids.count("646568") == 2
    assert any("浏览任务" in detail for detail in result.details)


def test_daily_gift_condition_unmet_soft_skips_and_continues() -> None:
    """每日活跃好礼条件未达成时记友好 detail，并继续后续步骤。"""
    http = FakeHttp(
        overrides={"646567": {"iRet": 2003, "sMsg": "抱歉，参与条件尚未达成"}}
    )
    result = _activity().run(_ctx(http))
    assert result.success is True, result.message
    ids = _flow_ids(http)
    assert ids.count("646567") == 1
    assert "647482" in ids
    assert ids.count("646568") == 2
    assert any("每日活跃好礼" in d and "通关太初之路" in d for d in result.details)


def test_visit_condition_unmet_soft_skips_and_continues() -> None:
    """记录浏览指定页面条件未达成时软跳过，后续补签与抽奖照常执行。"""
    http = FakeHttp(
        overrides={"647482": {"iRet": 2003, "sMsg": "抱歉，参与条件尚未达成"}}
    )
    result = _activity().run(_ctx(http))
    assert result.success is True, result.message
    ids = _flow_ids(http)
    assert ids.count("647482") == 1
    assert "646569" in ids
    assert ids.count("646568") == 2
    assert any("浏览指定页面" in d for d in result.details)


def test_step_progress_reports_running_and_results() -> None:
    """步骤引擎实时上报 running 与最终状态，软跳过也要带明确说明。"""
    http = FakeHttp(
        overrides={"646567": {"iRet": 2003, "sMsg": "抱歉，参与条件尚未达成"}}
    )
    seen: list[tuple[str, str, str]] = []
    ctx = _ctx(http)
    ctx.on_step = lambda label, status, detail: seen.append((label, status, detail))
    result = _activity().run(ctx)
    assert result.success is True, result.message
    daily = [row for row in seen if row[0] == "每日活跃好礼领取"]
    assert [row[1] for row in daily] == ["running", "skipped"]
    assert "太初之路" in daily[-1][2]
    assert any(row[1] == "success" for row in seen)


def test_config_is_valid_json() -> None:
    """确保 definitions 里的 JSON 都可被解析（防止手写语法错误）。"""
    from app.activities.config_loader import DEFINITIONS_DIR

    configs = list(DEFINITIONS_DIR.glob("*.json"))
    assert len(configs) >= 3
    for path in configs:
        assert json.loads(path.read_text(encoding="utf-8"))["code"]
