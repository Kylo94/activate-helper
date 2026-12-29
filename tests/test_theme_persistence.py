"""颜色主题持久化：切换后写入本地偏好，下次启动/刷新恢复。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.ui import app as ui_app
from app.ui import theme


def test_theme_pref_roundtrip_and_default_light(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DNF_USER_DATA_DIR", str(tmp_path))
    assert theme.load_theme() == "light"
    assert theme.theme_is_dark() is False

    theme.save_dark(True)
    assert theme.load_theme() == "dark"
    assert theme.theme_is_dark() is True
    pref = tmp_path / theme.UI_PREF_FILENAME
    assert json.loads(pref.read_text(encoding="utf-8"))["theme"] == "dark"

    theme.save_dark(False)
    assert theme.load_theme() == "light"
    assert json.loads(pref.read_text(encoding="utf-8"))["theme"] == "light"


def test_theme_pref_keeps_other_keys_and_tolerates_corrupt_file(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("DNF_USER_DATA_DIR", str(tmp_path))
    pref = tmp_path / theme.UI_PREF_FILENAME
    pref.write_text(json.dumps({"theme": "dark", "other": "keep"}), encoding="utf-8")
    theme.save_dark(False)
    data = json.loads(pref.read_text(encoding="utf-8"))
    assert data["other"] == "keep" and data["theme"] == "light"

    pref.write_text("{not-json", encoding="utf-8")
    assert theme.load_theme() == "light"
    # 损坏文件仍可被覆盖写入
    theme.save_dark(True)
    assert theme.load_theme() == "dark"


def test_theme_is_applied_to_every_page_and_saved_on_toggle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Path(ui_app.__file__).read_text(encoding="utf-8")
    # 页面构建最早期（须知/首次引导之前）按本地偏好恢复主题
    assert "dark = ui.dark_mode(theme.theme_is_dark())" in source
    assert source.index("dark = ui.dark_mode(theme.theme_is_dark())") < source.index(
        "usage_notice.has_agreed()"
    )
    assert "on_change=lambda e: _set_night_mode(dark, bool(e.value))" in source
    assert "def _set_night_mode(dark: ui.dark_mode, enabled: bool) -> None:" in source
    assert "ui.switch(" in source

    calls: list[bool] = []
    monkeypatch.setattr(theme, "save_dark", lambda value: calls.append(bool(value)))

    class _FakeDark:
        value = False

        def toggle(self) -> None:
            self.value = not self.value

    dark = _FakeDark()
    ui_app._set_night_mode(dark, True)  # type: ignore[arg-type]
    assert dark.value is True
    assert calls == [True]
    ui_app._set_night_mode(dark, False)  # type: ignore[arg-type]
    assert dark.value is False
    assert calls == [True, False]
    # 只切换主题与保存偏好，不触碰登录态缓存/检测回调
    toggle_block = source[
        source.index("def _set_night_mode") : source.index("def _build_main_page")
    ]
    assert "state." not in toggle_block


def test_theme_css_covers_dark_dots_and_removed_boxes() -> None:
    source = Path(theme.__file__).read_text(encoding="utf-8")
    assert "body.body--dark" in source
    assert "--ah-positive" in source and "--ah-negative" in source
    assert ".ah-dot-item.is-ok .ah-dot" in source
    assert ".ah-dot-item.is-bad .ah-dot" in source
    assert ".ah-session-boxes" not in source
