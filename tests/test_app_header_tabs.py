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
