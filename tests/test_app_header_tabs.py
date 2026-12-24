"""顶部固定导航栏包含 5 个页签的布局测试（不依赖浏览器）。"""

from __future__ import annotations

from pathlib import Path

from app.ui import app


def _line_with(marker: str) -> tuple[int, str]:
    lines = Path(app.__file__).read_text(encoding="utf-8").splitlines()
    return next((i, line) for i, line in enumerate(lines) if marker in line)


def test_tabs_are_nested_in_fixed_header() -> None:
    header_i, header_line = _line_with("with ui.header()")
    tabs_i, tabs_line = _line_with("with ui.tabs()")
    panels_i, _ = _line_with("with ui.tab_panels(")
    assert header_i < tabs_i < panels_i
    indent = lambda line: len(line) - len(line.lstrip())  # noqa: E731
    assert indent(tabs_line) > indent(header_line)


def test_header_has_exactly_five_navigation_tabs() -> None:
    lines = Path(app.__file__).read_text(encoding="utf-8").splitlines()
    tabs_i, _ = _line_with("with ui.tabs()")
    panels_i, _ = _line_with("with ui.tab_panels(")
    tab_lines = [line for line in lines[tabs_i:panels_i] if "ui.tab(" in line]
    assert len(tab_lines) == 5


def test_startup_checks_activity_update_and_prompts() -> None:
    """启动只读检查更新；首页过使用须知门槛后，有激活账户才弹更新提示。

    弹窗时机为「服务启动后首次打开」：用进程级 `_UPDATE_PROMPTED`，
    不再用 app.storage.user 的持久化 seen 标记（否则重启服务也不再弹）。
    """
    source = Path(app.__file__).read_text(encoding="utf-8")
    assert "remote.check_update(settings, timeout=3.0)" in source
    assert "remote.sync_on_start" not in source.split("def build(")[1].split("@ui.page")[0]
    assert "_prompt_activity_update" in source
    assert "发现新活动" in source
    assert "立即更新" in source
    # 有激活账户前提：check_update.available 才置 licensed，弹窗前校验
    assert '_PENDING_UPDATE["licensed"] = True' in source
    assert 'if not _PENDING_UPDATE.get("licensed"):' in source
    # 进程级时机：服务重启后首次打开弹一次
    assert "_UPDATE_PROMPTED = False" in source
    assert "if _UPDATE_PROMPTED:" in source
    assert "activity_update_seen_" not in source
    # 先过使用须知门槛，同意后再触发活动更新弹窗
    assert "usage_notice.render_gate(on_accepted=_prompt_activity_update)" in source
    assert "ui.timer(0.6, _bootstrap_dialogs, once=True)" in source


def test_startup_checks_client_update_and_prompts() -> None:
    """启动只读检查客户端热更新；首页在活动提示之后弹客户端更新弹窗。

    仅在引导器启动的进程（打包版 / boot_main）才检查，直接源码运行不误报；
    检查不下载，用户点「立即更新」才拉取，下载后提示重启生效。
    """
    source = Path(app.__file__).read_text(encoding="utf-8")
    build_src = source.split("def build(")[1].split("@ui.page")[0]
    assert "app_update.boot_supported()" in build_src
    assert "app_update.check_update(settings, timeout=3.0)" in build_src
    assert "app_update.sync_on_start" not in build_src
    assert "发现客户端更新" in source
    assert "重启客户端即可生效" in source
    assert "_CLIENT_UPDATE_PROMPTED = False" in source
    assert 'if not _PENDING_CLIENT_UPDATE.get("available"):' in source
    # 活动提示结束后（无论是否弹窗/是否更新）都接着提示客户端更新
    assert "usage_notice.render_gate(on_accepted=_prompt_activity_update)" in source
    assert source.count("_prompt_client_update()") >= 4


def test_usage_notice_gate_precedes_activity_update() -> None:
    """使用须知门槛模块必须存在且导出 render_gate / 倒计时 / 持久化同意。"""
    from app.ui import usage_notice

    assert hasattr(usage_notice, "render_gate")
    assert hasattr(usage_notice, "has_agreed")
    assert hasattr(usage_notice, "mark_agreed")
    assert usage_notice.AGREEMENT_DELAY_SECONDS >= 5  # 确保有足够阅读时间
    src = Path(usage_notice.__file__).read_text(encoding="utf-8")
    assert "免责" in src and "数据敏感性" in src
    assert "persistent" in src  # 不可点外部关闭
    assert "app.shutdown" in src  # 不同意则退出、不可使用


def test_web_startup_checks_skipped_for_launcher_managed_service() -> None:
    """启动器负责检测时，Web 首页不再重复检查/弹窗；Docker/CLI 直接起 ui 仍保留。"""
    source = Path(app.__file__).read_text(encoding="utf-8")
    build_src = source.split("def build(")[1].split("@ui.page")[0]
    assert 'os.environ.get("DNF_LAUNCHER_UPDATE_CHECKED") != "1"' in build_src
    # 活动更新与客户端更新弹窗都要有进度条
    assert source.count("ui.linear_progress") >= 2
    assert source.count('progress.props("indeterminate")') >= 2
    license_src = Path(
        Path(app.__file__).parent / "pages" / "license_page.py"
    ).read_text(encoding="utf-8")
    assert license_src.count("ui.linear_progress") >= 2
