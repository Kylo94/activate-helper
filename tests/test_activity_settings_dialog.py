"""通用活动专属设置弹窗测试：schema 清洗、取值/保存映射与动态入口。"""

from pathlib import Path
from typing import Any

from app.activities.base import Activity, ActivityContext, ActivityResult
from app.ui import activity_settings_dialog as dlg
from app.ui import services

_SCHEMA_RAW: list[dict[str, Any]] = [
    {
        "key": "exchange_mode",
        "type": "select",
        "label": "兑换模式",
        "default": "auto",
        "options": [
            {"value": "auto", "label": "自动兑换"},
            {"value": "picked", "label": "只兑换勾选档位"},
            {"value": "off", "label": "不自动兑换"},
        ],
    },
    {
        "key": "exchange_ids",
        "type": "checkboxes",
        "label": "可兑换档位",
        "enabled_when": {"key": "exchange_mode", "equals": "picked"},
        "options": [
            {"value": "item_a", "label": "道具 A"},
            {"value": "item_b", "label": "道具 B"},
        ],
    },
    {"key": "auto_lottery", "type": "switch", "label": "自动抽奖", "default": True},
    {"key": "max_times", "type": "number", "label": "最大次数", "default": 3},
    {"key": "note", "type": "text", "label": "备注"},
]


def _schema() -> list[dict[str, Any]]:
    return dlg.normalize_schema(_SCHEMA_RAW)


def test_normalize_schema_filters_invalid_fields() -> None:
    raw: list[Any] = [
        {"key": "ok", "type": "text", "label": "好字段"},
        {"key": "", "type": "text"},
        {"key": "bad_type", "type": "slider"},
        {"key": "no_options", "type": "select", "options": []},
        {"key": "ok", "type": "switch"},  # 重复 key 丢弃
        {"key": "picked", "type": "checkboxes", "options": [{"value": "a"}]},
        "not-a-dict",
    ]
    schema = dlg.normalize_schema(raw)
    assert [f["key"] for f in schema] == ["ok", "picked"]
    assert schema[1]["options"] == [{"value": "a", "label": "a"}]
    # 非 list 输入安全返回空
    assert dlg.normalize_schema(None) == []
    assert dlg.normalize_schema({"key": "x"}) == []


def test_normalize_schema_keeps_enabled_when_and_defaults() -> None:
    schema = {f["key"]: f for f in _schema()}
    assert schema["exchange_ids"]["enabled_when"] == {
        "key": "exchange_mode",
        "equals": "picked",
    }
    assert schema["exchange_mode"]["default"] == "auto"
    assert schema["exchange_ids"]["default"] is None
    assert "enabled_when" not in schema["exchange_mode"]


def test_initial_values_use_creds_then_defaults() -> None:
    values = dlg.initial_values(_schema(), {})
    assert values == {
        "exchange_mode": "auto",
        "exchange_ids": [],
        "auto_lottery": True,
        "max_times": 3,
        "note": "",
    }
    stored = {
        "activity_extra.exchange_mode": "picked",
        "activity_extra.exchange_ids": "item_b, unknown ,item_a",
        "activity_extra.auto_lottery": "0",
        "activity_extra.max_times": "7",
        "activity_extra.note": "hello",
    }
    values = dlg.initial_values(_schema(), stored)
    assert values == {
        "exchange_mode": "picked",
        "exchange_ids": ["item_b", "item_a"],  # 未知档位被过滤
        "auto_lottery": False,
        "max_times": 7,
        "note": "hello",
    }
    # 非法 select 值回落到 default，非法数字回落 0
    bad = {
        "activity_extra.exchange_mode": "weird",
        "activity_extra.max_times": "abc",
    }
    values = dlg.initial_values(_schema(), bad)
    assert values["exchange_mode"] == "auto"
    assert values["max_times"] == 0


def test_values_to_fields_and_roundtrip() -> None:
    schema = _schema()
    values = {
        "exchange_mode": "picked",
        "exchange_ids": ["item_b", "item_a"],
        "auto_lottery": False,
        "max_times": 5,
        "note": "  hello ",
    }
    fields = dlg.values_to_fields(schema, values)
    assert fields == {
        "activity_extra.exchange_mode": "picked",
        # 保持当前排列顺序（拖拽后的优先级），不按 options 重排
        "activity_extra.exchange_ids": "item_b,item_a",
        "activity_extra.auto_lottery": "0",
        "activity_extra.max_times": "5",
        "activity_extra.note": "hello",
    }
    # 未知值与重复项被过滤，顺序仍按传入值
    filtered = dlg.values_to_fields(
        schema, {"exchange_ids": ["item_b", "unknown", "item_b", "item_a"]}
    )
    assert filtered["activity_extra.exchange_ids"] == "item_b,item_a"
    restored = dlg.initial_values(
        schema, {k: v for k, v in fields.items() if v is not None}
    )
    assert restored == {
        "exchange_mode": "picked",
        "exchange_ids": ["item_b", "item_a"],
        "auto_lottery": False,
        "max_times": 5,
        "note": "hello",
    }
    # 空文本 / 空多选清除凭证（回默认）
    cleared = dlg.values_to_fields(
        schema,
        {
            "exchange_mode": "auto",
            "exchange_ids": [],
            "auto_lottery": True,
            "max_times": 0,
            "note": "   ",
        },
    )
    assert cleared["activity_extra.exchange_ids"] is None
    assert cleared["activity_extra.note"] is None
    assert cleared["activity_extra.auto_lottery"] == "1"


def test_ordered_options_puts_picked_first_in_priority_order() -> None:
    field = {f["key"]: f for f in _schema()}["exchange_ids"]
    assert [o["value"] for o in dlg.ordered_options(field, ["item_b"])] == [
        "item_b",
        "item_a",
    ]
    assert [o["value"] for o in dlg.ordered_options(field, [])] == [
        "item_a",
        "item_b",
    ]
    assert dlg.ordered_options(field, ["item_b", "unknown"]) == [
        {"value": "item_b", "label": "道具 B"},
        {"value": "item_a", "label": "道具 A"},
    ]


def test_partition_checked_moves_checked_first_stably() -> None:
    order = ["a", "b", "c", "d"]
    assert dlg.partition_checked(order, {"c"}) == ["c", "a", "b", "d"]
    # 已勾选之间、未勾选之间都保持原相对顺序
    assert dlg.partition_checked(order, {"d", "b"}) == ["b", "d", "a", "c"]
    assert dlg.partition_checked(order, set(order)) == order
    assert dlg.partition_checked(order, set()) == order
    # 新勾选（原在末尾）自动跳到已勾选区末尾
    assert dlg.partition_checked(order, {"b", "d"}) == ["b", "d", "a", "c"]
    assert dlg.partition_checked(order, {"b", "c", "d"}) == [
        "b",
        "c",
        "d",
        "a",
    ]


def test_field_enabled_and_validate() -> None:
    schema = {f["key"]: f for f in _schema()}
    ids_field = schema["exchange_ids"]
    assert dlg.field_enabled(ids_field, {"exchange_mode": "auto"}) is False
    assert dlg.field_enabled(ids_field, {"exchange_mode": "picked"}) is True
    assert dlg.field_enabled(schema["auto_lottery"], {}) is True
    # enabled 的多选为空 → 校验失败；未启用时为空不报错
    assert dlg.validate_values(_schema(), {"exchange_mode": "auto", "exchange_ids": []}) is None
    err = dlg.validate_values(
        _schema(), {"exchange_mode": "picked", "exchange_ids": []}
    )
    assert err is not None and "可兑换档位" in err and "至少勾选一项" in err
    assert (
        dlg.validate_values(
            _schema(), {"exchange_mode": "picked", "exchange_ids": ["item_a"]}
        )
        is None
    )


class _FakeSchemaActivity(Activity):
    code = "fake_schema_activity"
    name = "假活动"
    description = "假活动说明"
    settings_meta = {
        "label": "假活动兑换设置",
        "description": "按 schema 自动生成的设置入口",
        "hint": "打开假活动设置",
    }
    settings_schema = _SCHEMA_RAW

    def run(self, ctx: ActivityContext) -> ActivityResult:
        return ActivityResult.skip("fake")


class _FakePlainActivity(Activity):
    code = "fake_plain_activity"
    name = "无设置活动"

    def run(self, ctx: ActivityContext) -> ActivityResult:
        return ActivityResult.skip("fake")


def _fake_get_activity(code: str) -> Activity:
    if code == "fake_schema_activity":
        return _FakeSchemaActivity()
    if code == "fake_plain_activity":
        return _FakePlainActivity()
    raise ValueError(f"未知活动: {code}")


def test_dynamic_schema_entry_and_spec(monkeypatch: Any) -> None:
    import app.activities.registry as registry

    monkeypatch.setattr(registry, "get_activity", _fake_get_activity)
    schema = dlg.schema_for_code("fake_schema_activity")
    assert [f["key"] for f in schema] == [
        "exchange_mode",
        "exchange_ids",
        "auto_lottery",
        "max_times",
        "note",
    ]
    assert dlg.schema_for_code("fake_plain_activity") == []
    assert dlg.schema_for_code("no_such_activity") == []

    meta = dlg.meta_for_code("fake_schema_activity")
    assert meta["label"] == "假活动兑换设置"
    assert meta["activity_name"] == "假活动"
    # 未声明 settings_meta 时按活动名兜底
    plain_meta = dlg.meta_for_code("fake_plain_activity")
    assert plain_meta["label"] == "无设置活动设置"
    assert plain_meta["hint"] == "打开「无设置活动设置」"

    # 动态入口：有 schema → 有设置；无 schema → 无设置
    assert services.has_own_settings("fake_schema_activity") is True
    assert services.own_setting_label("fake_schema_activity") == "假活动兑换设置"
    assert services.has_own_settings("fake_plain_activity") is False
    assert services.own_setting_label("fake_plain_activity", "回退") == "回退"
    spec = services.activity_settings_spec("fake_schema_activity")
    assert spec is not None and spec.label == "假活动兑换设置"


def test_dynamic_opener_falls_back_to_generic_dialog(monkeypatch: Any) -> None:
    import app.activities.registry as registry
    from app.ui.pages import activities_page

    monkeypatch.setattr(registry, "get_activity", _fake_get_activity)
    opener = activities_page._opener_for("fake_schema_activity")
    assert callable(opener)
    assert activities_page._opener_for("fake_plain_activity") is None
    # 静态专属设置仍优先走各自自定义弹窗
    assert (
        activities_page._opener_for("xinyue_escort")
        is activities_page._OWN_SETTING_OPENERS["xinyue_escort"]
    )


def test_dialog_source_uses_per_activity_extra_and_opens() -> None:
    source = Path(dlg.__file__).read_text(encoding="utf-8")
    assert "dlg.open()" in source
    assert "save_activity_values" in source
    assert "load_activity_values" in source
    assert dlg.credential_key("exchange_mode") == "activity_extra.exchange_mode"


def test_values_to_extra_keeps_empty_strings_and_order() -> None:
    schema = _schema()
    extra = dlg.values_to_extra(
        schema,
        {
            "exchange_mode": "picked",
            "exchange_ids": ["item_b", "item_a"],
            "auto_lottery": False,
            "max_times": 5,
            "note": "  ",
        },
    )
    assert extra == {
        "exchange_mode": "picked",
        "exchange_ids": "item_b,item_a",
        "auto_lottery": "0",
        "max_times": "5",
        "note": "",
    }


def test_save_and_load_settings_are_isolated_per_activity(tmp_path: Path) -> None:
    from app.accounts import upsert_account_with_cookies
    from app.config import Settings
    from app.db import ensure_schema, init_db

    settings = Settings(
        _env_file=None,
        secret_key="test-secret-key-123",
        database_url=f"sqlite:///{tmp_path / 'settings.db'}",
    )
    init_db(settings.database_url)
    ensure_schema()
    account_id = upsert_account_with_cookies(
        name="主号",
        uin="o123456",
        cookies={"uin": "o123456", "skey": "raw-skey"},
        settings=settings,
    )
    schema = _schema()
    dlg.save_activity_values(
        account_id,
        "act_a",
        schema,
        {
            "exchange_mode": "picked",
            "exchange_ids": ["item_a"],
            "auto_lottery": False,
            "max_times": 1,
            "note": "A",
        },
    )
    dlg.save_activity_values(
        account_id,
        "act_b",
        schema,
        {
            "exchange_mode": "picked",
            "exchange_ids": ["item_b"],
            "auto_lottery": True,
            "max_times": 2,
            "note": "B",
        },
    )
    # 活动 B 的保存不覆盖活动 A
    stored_a = dlg.load_activity_values(account_id, "act_a", schema, settings)
    stored_b = dlg.load_activity_values(account_id, "act_b", schema, settings)
    assert dlg.initial_values(schema, stored_a) == {
        "exchange_mode": "picked",
        "exchange_ids": ["item_a"],
        "auto_lottery": False,
        "max_times": 1,
        "note": "A",
    }
    assert dlg.initial_values(schema, stored_b) == {
        "exchange_mode": "picked",
        "exchange_ids": ["item_b"],
        "auto_lottery": True,
        "max_times": 2,
        "note": "B",
    }
    # 活动级 extra 使用 schema 原始 key，供 runner 注入 activity_extra.<key>
    extra_a = services.get_activity_extra_values(account_id, "act_a")
    assert extra_a["exchange_mode"] == "picked"
    assert extra_a["exchange_ids"] == "item_a"

    # 保留该活动通过 CLI activity-extra 写入的其他自定义键
    extra_b = services.get_activity_extra_values(account_id, "act_b")
    extra_b["custom_flag"] = "keep"
    services.set_activity_extra_values(account_id, "act_b", extra_b)
    dlg.save_activity_values(
        account_id,
        "act_b",
        schema,
        {
            "exchange_mode": "off",
            "exchange_ids": [],
            "auto_lottery": True,
            "max_times": 2,
            "note": "B2",
        },
    )
    merged_b = services.get_activity_extra_values(account_id, "act_b")
    assert merged_b["custom_flag"] == "keep"
    assert merged_b["exchange_mode"] == "off"
    assert merged_b["exchange_ids"] == ""


def test_load_activity_values_falls_back_to_legacy_credentials(tmp_path: Path) -> None:
    from app.accounts import set_credential, upsert_account_with_cookies
    from app.config import Settings
    from app.db import ensure_schema, init_db

    settings = Settings(
        _env_file=None,
        secret_key="test-secret-key-123",
        database_url=f"sqlite:///{tmp_path / 'legacy.db'}",
    )
    init_db(settings.database_url)
    ensure_schema()
    account_id = upsert_account_with_cookies(
        name="主号",
        uin="o123457",
        cookies={"uin": "o123457", "skey": "raw-skey"},
        settings=settings,
    )
    set_credential(account_id, "activity_extra.exchange_mode", "picked", settings)
    set_credential(account_id, "activity_extra.exchange_ids", "item_b", settings)
    schema = _schema()
    legacy = dlg.load_activity_values(account_id, "legacy_act", schema, settings)
    assert dlg.initial_values(schema, legacy)["exchange_mode"] == "picked"
    assert dlg.initial_values(schema, legacy)["exchange_ids"] == ["item_b"]
    # 保存为活动级配置后，即使旧版全局凭证仍在，也以活动级值为准
    dlg.save_activity_values(
        account_id,
        "legacy_act",
        schema,
        {
            "exchange_mode": "off",
            "exchange_ids": [],
            "auto_lottery": True,
            "max_times": 3,
            "note": "",
        },
    )
    stored = dlg.load_activity_values(account_id, "legacy_act", schema, settings)
    assert stored["activity_extra.exchange_mode"] == "off"
    assert stored["activity_extra.exchange_ids"] == ""
