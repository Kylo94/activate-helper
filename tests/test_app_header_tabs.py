"""顶部固定导航栏包含 4 个业务页签的布局测试（不依赖浏览器）。"""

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


def test_header_has_exactly_four_business_tabs() -> None:
    """Web 只保留工作台、账号、运行记录、活动定义 / 调试。"""
    lines = Path(app.__file__).read_text(encoding="utf-8").splitlines()
    tabs_i, _ = _line_with("with ui.tabs()")
    panels_i, _ = _line_with("with ui.tab_panels(")
    tab_lines = [line for line in lines[tabs_i:panels_i] if "ui.tab(" in line]
    assert len(tab_lines) == 4
    labels = [line.split('"')[1] for line in tab_lines]
    assert labels == ["工作台", "账号", "运行记录", "活动定义 / 调试"]


def test_tab_panel_order_matches_header_tabs() -> None:
    """Quasar 按 panel 索引决定 slide 方向，panel 顺序必须与顶部 tabs 一致。"""
    lines = Path(app.__file__).read_text(encoding="utf-8").splitlines()
    tabs_i, _ = _line_with("with ui.tabs()")
    panels_i, _ = _line_with("with ui.tab_panels(")
    tab_lines = [line for line in lines[tabs_i:panels_i] if "ui.tab(" in line]
    panel_lines = [
        line for line in lines[panels_i:] if "with ui.tab_panel(" in line
    ]
    assert len(panel_lines) == 4
    tab_names = [line.split('"')[1] for line in tab_lines]
    panel_names = [line.split("(")[1].split(")")[0] for line in panel_lines]
    assert panel_names == ["workbench", "accounts", "records", "activities"]
    # 顶部第 3/4 个分别是运行记录、活动定义 / 调试，panel 顺序必须跟随
    assert "运行记录" in tab_names[2] and "活动定义" in tab_names[3]


def test_web_has_no_update_or_license_prompts() -> None:
    """客户端更新、活动包更新、激活授权已统一收敛到启动器。"""
    source = Path(app.__file__).read_text(encoding="utf-8")
    assert "check_update" not in source
    assert "sync_on_start" not in source
    assert "restart_client" not in source
    assert "发现新活动" not in source
    assert "发现客户端更新" not in source
    assert "授权与更新" not in source


def test_usage_notice_gate_preserved() -> None:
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
    source = Path(app.__file__).read_text(encoding="utf-8")
    assert "usage_notice.render_gate(on_accepted=" in source
