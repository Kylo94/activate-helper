"""表单编辑器数据层单测（不依赖浏览器）。"""

from app.ui import form_editor as fe


def test_as_text_handles_all_config_value_types() -> None:
    assert fe.as_text(None) == ""
    assert fe.as_text("中文") == "中文"
    assert fe.as_text(True) == "true"
    assert fe.as_text(False) == "false"
    assert fe.as_text(3) == "3"
    assert fe.as_text({"a": 1}) == '{"a": 1}'
    assert fe.as_text([1, 2]) == "[1, 2]"


def test_parse_value_restores_json_types() -> None:
    assert fe.parse_value("10") == 10
    assert fe.parse_value("1.5") == 1.5
    assert fe.parse_value("true") is True
    assert fe.parse_value("[1, 2]") == [1, 2]
    assert fe.parse_value('{"k": 1}') == {"k": 1}
    assert fe.parse_value("{week_id}") == "{week_id}"
    assert fe.parse_value("   ") == ""


def test_ensure_dict_keeps_valid_mapping() -> None:
    config = {"params": {"a": "1"}}
    assert fe.ensure_dict(config, "params") is config["params"]
    assert config["params"] == {"a": "1"}


def test_ensure_dict_replaces_invalid_mapping() -> None:
    config = {"params": "not-a-dict"}
    result = fe.ensure_dict(config, "params")
    assert result == {}
    assert config["params"] is result


def test_ensure_dict_creates_missing_mapping() -> None:
    config: dict[str, object] = {}
    result = fe.ensure_dict(config, "vars")
    assert result == {}
    assert config["vars"] is result


def test_put_updates_config_and_notifies() -> None:
    calls: list[str] = []
    config: dict[str, object] = {}
    fe.put(config, "label", "领取", lambda: calls.append("changed"))
    assert config["label"] == "领取"
    assert calls == ["changed"]


def test_kind_options_cover_engine_step_kinds() -> None:
    from app.activities.config_loader import _STEP_KINDS

    assert set(fe.KINDS) == _STEP_KINDS
