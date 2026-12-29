"""内置免费活动定义（definitions/*.json）与免费清单的一致性测试。

免费常驻活动以客户端内置 definitions/*.json 提供；需要授权更新的收费活动
由服务端活动包下发（见 helper-server/activities）。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.activities import config_loader
from app.activities.free_list import FREE_CODES
from app.activities.registry import all_activities, configured_codes
from app.ui import services


def _builtin_defs() -> dict[str, dict]:
    directory = Path(config_loader.BUILTIN_DEFINITIONS_DIR)
    result: dict[str, dict] = {}
    for path in sorted(directory.glob("*.json")):
        text = path.read_text(encoding="utf-8")
        config = config_loader.parse_config_text(text, path.name)
        result[path.stem] = config
    return result


def test_builtin_definitions_match_free_codes() -> None:
    defs = _builtin_defs()
    assert set(defs) == set(FREE_CODES)
    for stem, config in defs.items():
        assert config["code"] == stem
        assert config["name"] and "AI生成" not in config["name"].replace(" ", "")
        assert len(config.get("steps") or []) > 0
        if config.get("engine") == "http":
            assert len(config.get("requests") or []) > 0


def test_builtin_definitions_are_registered() -> None:
    registered = {cls.code for cls in all_activities()}
    assert FREE_CODES <= registered
    assert FREE_CODES <= configured_codes()
    assert all(config_loader.parse_config_text(
        json.dumps(_builtin_defs()[code], ensure_ascii=False), f"{code}.json"
    )["code"] == code for code in FREE_CODES)


def test_chronicle_settings_schema_drives_generic_dialog() -> None:
    config = _builtin_defs()["dnf_chronicle"]
    schema = {item["key"]: item for item in config["settings_schema"]}
    assert schema["exchange_mode"]["default"] == "off"
    assert schema["exchange_ids"]["type"] == "checkboxes"
    assert schema["exchange_ids"]["default"] == []
    assert len(schema["exchange_ids"]["options"]) >= 10
    assert schema["partner_user_id"]["type"] == "text"
    assert schema["lottery_enabled"]["default"] is False
    assert services.has_own_settings("dnf_chronicle") is True


def test_chronicle_rank_task_uses_app_view_049() -> None:
    """「【周】查看地区排行榜」是真机 App 视图的 049，不能用默认视图的 047。

    两套 getusertasklist 视图互斥：默认全量参数返回 047（浏览话题详细页，
    claim 报 -70007），App 精简参数才返回 049（查看地区排行榜）。049 靠
    无签名 actionreport(actionId=049) 点亮，再用精简参数领取经验。
    """
    config = _builtin_defs()["dnf_chronicle"]
    reqs = config["requests"]
    assert "047" not in json.dumps(config, ensure_ascii=False)

    app_params = reqs["tasks_app"]["params"]
    assert set(app_params) == {
        "accessToken", "appOpenid", "gameId", "game_code", "openid", "sPartition",
        "sRoleId", "token", "uin", "uniqueRoleId", "userId",
        "cGameId", "cClientVersionCode", "getNavUaStr",
    }
    assert app_params["getNavUaStr"] == "_QQConnect GameHelper_1006/2104130004"

    report = reqs["report_049"]
    assert report["params"]["actionId"] == "049"
    assert report["sign"] is False
    assert report["ok_field"] == "data"
    assert 0 in report["ok_values"]

    claim = reqs["do_action_049"]
    assert claim["params"]["actionId"] == "049"
    assert claim["params"]["accType"] == "qc"
    assert "getNavUaStr" not in claim["params"]

    steps = json.dumps(config["steps"], ensure_ascii=False)
    assert '"flow_id": "report_049"' in steps
    assert '"flow_id": "do_action_049"' in steps
    assert '"flow_id": "tasks_app"' in steps
    # 旧的「访问地区排行榜」伴随请求不点亮 049，保留只会增加无效写请求
    for dead in ("helper_rank", "helper_locations", "helper_professions", "helper_describe"):
        assert dead not in reqs
        assert dead not in steps


def test_chronicle_lottery_reads_gift_name_and_emits_result() -> None:
    """编年史碎片抽奖：中奖名取响应顶层 giftName，并在运行日志输出抽奖结论。"""
    config = _builtin_defs()["dnf_chronicle"]
    branch = next(
        step
        for step in config["steps"]
        if isinstance(step, dict)
        and step.get("kind") == "branch"
        and step.get("label") == "碎片抽奖"
    )
    repeat = next(
        step for step in branch["then"] if step.get("kind") == "repeat"
    )
    query = repeat["steps"][0]
    assert query["extract"]["prize_name"]["path"] == "giftName"
    assert "lottery_prize_items" in json.dumps(repeat, ensure_ascii=False)
    emit = next(step for step in branch["then"] if step.get("kind") == "emit")
    assert emit.get("details_only") is not True
    assert emit["detail"] == "{lottery_result_text}"
    assert emit["status"] == "{lottery_status}"


def test_bind_phone_settings_schema_drives_generic_dialog() -> None:
    config = _builtin_defs()["dnf_bind_phone"]
    schema = {item["key"]: item for item in config["settings_schema"]}
    assert schema["exchange_mode"]["default"] == "off"
    assert schema["exchange_ids"]["type"] == "checkboxes"
    assert schema["exchange_count"]["type"] == "number"
    assert services.has_own_settings("dnf_bind_phone") is True


def test_escort_supports_local_team_cache() -> None:
    config = _builtin_defs()["xinyue_escort"]
    manual = config.get("manual_notes") or ""
    assert "local_leader" in manual and "local_member" in manual
    assert "每周" in manual
    raw = json.dumps(config, ensure_ascii=False)
    assert "escort_cached_team" in raw and "escort_remember_team" in raw
