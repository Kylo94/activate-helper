"""活动脚本编写指南弹窗的内容与结构回归。"""

from __future__ import annotations

import json
from pathlib import Path

from app.ui import script_guide
from app.ui.pages import activities_page


def test_guide_covers_core_script_fields() -> None:
    html = script_guide._GUIDE_HTML
    for keyword in (
        "engine",
        "requests",
        "steps",
        "text_mode",
        "ok_values",
        "extract",
        "when",
    ):
        assert keyword in html
    # 字段表与示例代码块都存在
    assert "ah-gd-table" in html
    assert "ah-gd-code" in html
    assert "ah-gd-flow" in html


def test_guide_dialog_uses_root_dialog_and_can_create() -> None:
    src = Path(script_guide.__file__).read_text(encoding="utf-8")
    assert "root_dialog()" in src
    page_src = Path(activities_page.__file__).read_text(encoding="utf-8")
    assert "script_guide.open_guide_dialog(on_create=" in page_src


def test_sample_script_is_valid_json() -> None:
    payload = json.loads(script_guide._SAMPLE)
    assert payload["engine"] == "http"
    assert "requests" in payload and "steps" in payload
