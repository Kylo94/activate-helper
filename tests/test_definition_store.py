"""活动定义 CRUD 与热重载测试（全部使用临时目录，不碰真实定义）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.activities import config_loader
from app.activities import definition_store as store
from app.activities.registry import all_activities

MINIMAL = {
    "code": "unit_test_activity",
    "name": "单测活动",
    "description": "仅用于测试",
    "engine": "http",
    "url": "https://example.com",
    "requests": {
        "ping": {"url": "https://example.com/ping", "method": "GET"},
    },
    "steps": [
        {"flow_id": "ping", "label": "探测", "detail": "探测完成"},
    ],
}


@pytest.fixture
def defs_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # 先按真实目录完成内置注册，避免延迟导入时读到临时目录
    all_activities()
    directory = tmp_path / "definitions"
    directory.mkdir()
    monkeypatch.setattr(config_loader, "DEFINITIONS_DIR", directory)
    (directory / "demo.json").write_text(
        json.dumps(MINIMAL, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return directory


def test_list_and_read(defs_dir: Path) -> None:
    items = store.list_definitions()
    assert len(items) == 1
    assert items[0].code == "unit_test_activity"
    assert items[0].engine == "http"
    assert items[0].step_count == 1
    assert items[0].request_count == 1
    assert items[0].error == ""
    assert items[0].disabled is False
    assert items[0].unavailable_reason == ""
    assert json.loads(store.read_definition("demo.json"))["code"] == "unit_test_activity"


def test_list_definitions_reports_disabled(defs_dir: Path) -> None:
    """禁用/不可用状态写入 DefinitionInfo，供编辑器列表收纳。"""
    import json as _json

    cfg = dict(MINIMAL, code="disabled_activity", disabled=True)
    (defs_dir / "disabled.json").write_text(
        _json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    cfg2 = dict(MINIMAL, code="unavailable_activity", unavailable_reason="官方下线")
    (defs_dir / "unavailable.json").write_text(
        _json.dumps(cfg2, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    by_code = {item.code: item for item in store.list_definitions()}
    assert by_code["disabled_activity"].disabled is True
    assert by_code["unavailable_activity"].unavailable_reason == "官方下线"
    assert store.get_definition_info("missing.json") is None


def test_save_and_delete(defs_dir: Path) -> None:
    payload = json.loads(store.read_definition("demo.json"))
    payload["name"] = "改名后的活动"
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    assert store.validate_text(text, "demo.json") == ""
    store.save_definition("demo.json", text)
    assert store.get_definition_info("demo.json") is not None
    assert store.get_definition_info("demo.json").name == "改名后的活动"  # type: ignore[union-attr]

    store.delete_definition("demo.json")
    assert store.list_definitions() == []


def test_create_rejects_existing_file(defs_dir: Path) -> None:
    text = json.dumps(MINIMAL, ensure_ascii=False)
    with pytest.raises(ValueError, match="文件已存在"):
        store.save_definition("demo.json", text, create=True)


def test_invalid_json_and_structure(defs_dir: Path) -> None:
    assert "JSON 语法错误" in store.validate_text("{bad", "bad.json")
    broken = dict(MINIMAL)
    broken.pop("engine")
    assert "缺少字段" in store.validate_text(json.dumps(broken), "bad.json")
    with pytest.raises(ValueError, match="缺少字段"):
        store.save_definition("bad.json", json.dumps(broken), create=True)
    assert not (defs_dir / "bad.json").exists()


def test_filename_traversal_rejected(defs_dir: Path) -> None:
    with pytest.raises(ValueError, match="文件名"):
        store.read_definition("../outside.json")
    with pytest.raises(ValueError, match="文件名"):
        store.delete_definition("sub/demo.json")


def test_code_conflicts_with_builtin(
    defs_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Python 内置活动（付费插件/适配器）占用的 code 不允许被本地定义覆盖。"""
    import app.activities.definition_store as ds

    monkeypatch.setattr(ds, "_builtin_codes", lambda: {"legacy_python_activity"})
    payload = dict(MINIMAL, code="legacy_python_activity")
    with pytest.raises(ValueError, match="内置 Python 活动"):
        store.save_definition("conflict.json", json.dumps(payload), create=True)


def test_broken_file_still_listed(defs_dir: Path) -> None:
    (defs_dir / "broken.json").write_text("{oops", encoding="utf-8")
    items = {item.filename: item for item in store.list_definitions()}
    assert len(items) == 2
    assert "语法错误" in items["broken.json"].error


def test_template_is_valid_and_reload(defs_dir: Path) -> None:
    text = store.template("fresh_activity", "全新活动")
    assert store.validate_text(text, "fresh.json") == ""
    store.save_definition("fresh.json", text, create=True)

    original_codes = {cls.code for cls in all_activities()}
    try:
        codes = store.reload_activities()
        assert "fresh_activity" in codes
        assert "unit_test_activity" in codes
    finally:
        # 恢复真实注册状态，避免污染其它测试
        monkeypatch_dir = config_loader.BUILTIN_DEFINITIONS_DIR
        config_loader.DEFINITIONS_DIR = monkeypatch_dir
        store.reload_activities()
    assert {cls.code for cls in all_activities()} == original_codes
