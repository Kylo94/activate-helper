"""服务端下发活动的调试与 CLI 加载：只读可调试、命令行可见。

付费只决定「能不能拉取」，活动一旦缓存到本地，执行与调试和内置活动一致。
本文件覆盖两项能力：
1. 活动设置页把服务端下发的 JSON 活动识别为 remote（只读、可单步调试）；
2. CLI 启动时注册已缓存活动，使 activities/run 等命令能看到它们。
"""

from __future__ import annotations

import json

from app.activities import registry
from app.activities.base import Activity
from app.ui import services


class _RemoteJsonActivity(Activity):
    """模拟服务端下发的配置驱动活动：有 config.steps，不在 definitions/ 目录。"""

    code = "remote_debug_json"
    name = "远程调试活动"
    config = {
        "code": "remote_debug_json",
        "name": "远程调试活动",
        "engine": "http",
        "steps": [{"label": "查询", "kind": "op", "flow_id": "q", "params": {}}],
        "requests": {"q": {"url": "https://example.invalid/q"}},
    }


class _BuiltinPythonActivity(Activity):
    """模拟内置 Python 适配器：没有 config.steps，不可单步调试。"""

    code = "builtin_python_debug"
    name = "内置脚本活动"


def test_remote_json_item_is_readonly_but_debuggable(monkeypatch) -> None:
    monkeypatch.setitem(registry._REGISTRY, _RemoteJsonActivity.code, _RemoteJsonActivity)
    monkeypatch.setattr(services, "all_activities", lambda: [_RemoteJsonActivity])

    items = {item.code: item for item in services.activity_setting_items()}
    item = items[_RemoteJsonActivity.code]
    assert item.source == "remote"
    assert item.group == "builtin"  # 归入「不可修改」组，避免误编辑
    assert item.filename == ""  # 本地没有可编辑的定义文件
    assert item.debug_config["code"] == _RemoteJsonActivity.code
    assert item.debug_config["steps"]


def test_builtin_python_item_has_no_debug_config(monkeypatch) -> None:
    monkeypatch.setitem(registry._REGISTRY, _BuiltinPythonActivity.code, _BuiltinPythonActivity)
    monkeypatch.setattr(services, "all_activities", lambda: [_BuiltinPythonActivity])

    items = {item.code: item for item in services.activity_setting_items()}
    item = items[_BuiltinPythonActivity.code]
    assert item.source == "builtin"
    assert item.debug_config == {}


def test_debug_config_source_precedence() -> None:
    """只有远程只读活动才用缓存配置；本地脚本始终用编辑器当前文本。"""
    from app.ui.pages.activities_page import use_cached_debug_config

    cached = {"code": "x", "steps": [{"kind": "op"}]}
    assert use_cached_debug_config("remote", cached) is True
    assert use_cached_debug_config("remote", {}) is False  # 无配置时回退编辑器
    assert use_cached_debug_config("script", cached) is False  # 残留不得覆盖未保存改动
    assert use_cached_debug_config("builtin", cached) is False


def test_cached_activity_visible_to_cli_bootstrap(tmp_path, monkeypatch) -> None:
    """CLI 启动后 activities 命令应能列出缓存里的活动（无需 license）。"""
    from app import cli

    paid_dir = tmp_path / "paid_activities"
    paid_dir.mkdir()
    config = {
        "code": "cli_cached_activity",
        "name": "命令行缓存活动",
        "engine": "http",
        "steps": [{"label": "查询", "kind": "op", "flow_id": "q", "params": {}}],
        "requests": {"q": {"url": "https://example.invalid/q"}},
    }
    (paid_dir / "cli_cached_activity.json").write_text(
        json.dumps(config, ensure_ascii=False), encoding="utf-8"
    )
    db = tmp_path / "cli.db"

    monkeypatch.setenv("DNF_USER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DNF_DATABASE_URL", f"sqlite:///{db}")
    from app.config import get_settings

    get_settings.cache_clear()

    try:
        assert cli.main(["init"]) == 0
        assert "cli_cached_activity" in registry.paid_codes()
    finally:
        registry.unregister_paid()
        get_settings.cache_clear()
