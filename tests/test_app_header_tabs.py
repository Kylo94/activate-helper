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
    """启动改为只读检查更新，首页弹窗引导用户点击更新（每会话只弹一次）。"""
    source = Path(app.__file__).read_text(encoding="utf-8")
    assert "remote.check_update(settings, timeout=3.0)" in source
    assert "remote.sync_on_start" not in source.split("def build(")[1].split("@ui.page")[0]
    assert "_prompt_activity_update" in source
    assert "发现新活动" in source
    assert "立即更新" in source
    assert "activity_update_seen_" in source
    assert "ui.timer(0.6, _prompt_activity_update, once=True)" in source
