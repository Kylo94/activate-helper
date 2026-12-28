"""UI 异步调度上下文与无启动器环境适配的回归测试。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.ui import async_utils
from app.ui.pages import accounts_page

ROOT = Path(__file__).parents[1] / "src" / "app"


def test_spawn_keeps_nicegui_context() -> None:
    """后台任务统一走 spawn，把当前 slot 上下文带进新任务；支持指定稳定锚点。"""
    source = Path(async_utils.__file__).read_text(encoding="utf-8")
    assert "from nicegui import background_tasks, context" in source
    assert "context.slot" in source
    assert "anchor: Any = None" in source
    assert "background_tasks.create_or_defer(" in source
    assert "asyncio.create_task(" not in source


def test_rebuildable_card_buttons_spawn_with_stable_anchor() -> None:
    """点击会重建卡片的按钮必须锚到稳定容器，避免原按钮 slot 被删后 RuntimeError。"""
    src = Path(ROOT / "ui" / "session_check_card.py").read_text(encoding="utf-8")
    assert 'anchor=holder.get("detail")' in src
    assert "spawn(do_check(account_ids=[health.account_id]))" not in src


def test_ui_has_no_bare_asyncio_create_task() -> None:
    """UI 里不得再直接 asyncio.create_task 启动会操作元素的协程（会丢 slot 上下文）。"""
    offenders: list[str] = []
    for path in (ROOT / "ui").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if "asyncio.create_task(" in source:
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def test_verify_result_notifies_once_and_tooltips_are_created_once() -> None:
    """apply_verify_result 不再本地重复刷新；刷新路径不再反复新建 tooltip 元素。"""
    src = Path(accounts_page.__file__).read_text(encoding="utf-8")
    block = src[src.index("def apply_verify_result(") : src.index("async def refresh_after_login(")]
    assert "notify_session_health_changed()" in block
    assert "refresh_from_shared()" not in block

    meta_block = src[
        src.index("def refresh_accounts_meta(") : src.index("def primary_channel_buttons(")
    ]
    assert ".tooltip(" not in meta_block
    assert 'holder["account_meta"]' in src
    assert "下方凭证、登录与登录态检测都作用于选中的账号" in src

    app_src = (ROOT / "ui" / "app.py").read_text(encoding="utf-8")
    chip_block = app_src[
        app_src.index("def refresh_health_chip(") : app_src.index(
            "state.subscribe(refresh_health_chip)"
        )
    ]
    assert ".tooltip(" not in chip_block
    assert "health_tip.text = tip_text" in chip_block
    assert "ui.tooltip(" in app_src


def test_kernel_install_hint_adapts_to_runtime(monkeypatch) -> None:
    """打包版指向启动器；无启动器环境（源码 / 容器）给出 CLI 安装命令。"""
    import app.paths as paths_mod

    monkeypatch.setattr(paths_mod, "is_frozen", lambda: False)
    hint = accounts_page.kernel_install_hint()
    assert "browser-kernel --install" in hint
    driver_hint = accounts_page.kernel_install_hint("Microsoft Edge")
    assert "Microsoft Edge" in driver_hint and "browser-kernel --install" in driver_hint

    monkeypatch.setattr(paths_mod, "is_frozen", lambda: True)
    assert "启动窗口" in accounts_page.kernel_install_hint()
    assert "下载浏览器" in accounts_page.kernel_install_hint("Microsoft Edge")


def test_cli_main_applies_data_dir_pref_before_settings(monkeypatch) -> None:
    """无启动器直接跑 CLI / Web UI 时也先读取 launcher-prefs.json 的数据目录偏好。"""
    from app import cli
    from app.desktop import data_manager

    calls: list[str] = []
    monkeypatch.setattr(data_manager, "apply_data_dir_pref", lambda: calls.append("pref"))
    monkeypatch.setattr(
        cli,
        "get_settings",
        lambda: (calls.append("settings"), SimpleNamespace(database_url="sqlite:///tmp.db"))[1],
    )
    monkeypatch.setattr(cli, "_bootstrap", lambda _s: None)
    assert cli.main(["init"]) == 0
    assert calls == ["pref", "settings"]
