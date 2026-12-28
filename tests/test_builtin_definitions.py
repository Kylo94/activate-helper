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
    raw = json.dumps(config, ensure_ascii=False)
    assert "escort_cached_team" in raw and "escort_remember_team" in raw
