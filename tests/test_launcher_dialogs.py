"""启动器统一弹窗、可点击版本徽章与更新历史测试。"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from app import app_update
from app.desktop import launcher


class _FakeWindow:
    def __init__(self, screen: tuple[int, int] = (1920, 1080)) -> None:
        self._screen = screen
        self.geometry_value = ""

    def winfo_screenwidth(self) -> int:
        return self._screen[0]

    def winfo_screenheight(self) -> int:
        return self._screen[1]

    def geometry(self, spec: str) -> None:
        self.geometry_value = spec


def test_center_window_places_dialog_at_screen_center() -> None:
    """弹窗必须以屏幕中心为起点，而不是从左上角弹出。"""
    window = _FakeWindow((1920, 1080))
    launcher.center_window(window, 640, 600)  # type: ignore[arg-type]
    assert window.geometry_value == "640x600+640+240"


def test_center_window_falls_back_when_screen_info_missing() -> None:
    class _Bare:
        def __init__(self) -> None:
            self.geometry_value = ""

        def winfo_screenwidth(self) -> int:
            raise RuntimeError("no display")

        def geometry(self, spec: str) -> None:
            self.geometry_value = spec

    window = _Bare()
    launcher.center_window(window, 500, 400)
    assert window.geometry_value == "500x400"


def test_modal_size_clamps_to_screen() -> None:
    obj = launcher.Launcher.__new__(launcher.Launcher)
    obj.root = _FakeWindow((800, 600))  # type: ignore[assignment]
    assert obj._modal_size(640, 620) == (640, 480)  # type: ignore[attr-defined]
    obj.root = _FakeWindow((1920, 1080))  # type: ignore[assignment]
    assert obj._modal_size(640, 620) == (640, 620)  # type: ignore[attr-defined]
    obj.root = _FakeWindow((2560, 1440))  # type: ignore[assignment]
    assert obj._modal_size(600, 520) == (600, 520)  # type: ignore[attr-defined]


def test_version_badge_is_clickable_and_opens_history() -> None:
    """版本徽章传入点击回调，点击后弹出更新历史窗口。"""
    src = inspect.getsource(launcher.Launcher._build_widgets)
    assert "command=self._show_update_history" in src
    poll = inspect.getsource(launcher.Launcher._poll_queue)
    assert 'text=f"v{badge} ›"' in poll
    pill_src = inspect.getsource(launcher._Pill)
    assert "cursor=\"hand2\"" in pill_src
    assert "def _on_click" in pill_src
    history = inspect.getsource(launcher.Launcher._show_update_history)
    assert "_create_modal(" in history
    assert "fetch_history" in history
    assert '"update_history"' in history
    assert "app_version" in history
    poll_src = inspect.getsource(launcher.Launcher._poll_queue)
    assert 'elif kind == "update_history":' in poll_src
    assert "self._render_update_history" in poll_src


def test_all_old_toplevel_dialogs_use_unified_themed_modal() -> None:
    """使用须知、定时说明、浏览器说明统一走居中弹窗，不再各自 Toplevel。"""
    for name in ("_show_usage_notice", "_show_schedule_help", "_show_browser_help"):
        src = inspect.getsource(getattr(launcher.Launcher, name))
        assert "tk.Toplevel" not in src
        assert "_show_text_modal" in src
    modal = inspect.getsource(launcher.Launcher._create_modal)
    assert "center_window(window, width, height)" in modal
    assert "transient" in modal
    assert "grab_set" in modal
    assert "<Escape>" in modal
    assert "_COLOR_BG" in modal and "_COLOR_CARD" in modal
    text_modal = inspect.getsource(launcher.Launcher._show_text_modal)
    assert 'state="disabled"' in text_modal
    assert "Ah.Vertical.TScrollbar" in text_modal


def test_merge_history_entries_orders_and_adds_local_version() -> None:
    entries = [
        {"version": 50, "client_version": "6.1.4", "notes": "旧", "notes_full": ""},
        {"version": 52, "client_version": "6.1.6", "notes": "新", "notes_full": ""},
    ]
    local = {"version": 53, "client_version": "6.1.7", "notes": "本地", "notes_full": ""}
    merged, local_version = launcher.merge_history_entries(entries, local)
    assert local_version == 53
    assert [item["version"] for item in merged] == [53, 52, 50]
    # 服务端已包含本地版本时使用服务端完整记录，不重复插入
    merged2, local_version2 = launcher.merge_history_entries(
        entries, {"version": 52, "client_version": "x", "notes": ""}
    )
    assert local_version2 == 52
    assert [item["version"] for item in merged2] == [52, 50]
    assert len(merged2) == 2
    # 非法记录被忽略
    merged3, local3 = launcher.merge_history_entries(
        [{"version": 0}, {"version": "bad"}, {"version": 7, "notes": "ok"}], None
    )
    assert [item["version"] for item in merged3] == [7]
    assert local3 == 0


def test_format_history_time_and_notes() -> None:
    assert launcher._format_history_time("2026-12-27T22:30:45") == "2026-12-27 22:30"
    assert launcher._format_history_time("2026-12-27 22:30:00+08:00") == "2026-12-27 22:30"
    assert launcher._format_history_time("2026-12-27") == "2026-12-27"
    assert launcher._format_history_time("") == ""
    assert launcher._format_history_notes({"notes": "- 修复问题"}) == "修复问题"
    full = launcher._format_history_notes(
        {"notes": "短摘要", "notes_full": "- 修复问题\n- 新增功能"}
    )
    assert "修复问题" in full and "新增功能" in full
    assert full.startswith("• ")
    assert launcher._format_history_notes({}) == ""


def test_history_rendering_uses_cards_and_skips_stale_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """历史弹窗渲染卡片式版本记录，过期请求/已关闭弹窗不报错。"""
    render_src = inspect.getsource(launcher.Launcher._render_update_history)
    assert "merge_history_entries" in render_src
    assert "_render_history_card" in render_src
    assert "_render_history_empty" in render_src
    assert "canvas.yview_moveto(0)" in render_src
    card_src = inspect.getsource(launcher.Launcher._render_history_card)
    assert "当前 · 最新" in card_src
    assert "当前版本" in card_src
    assert '"最新"' in card_src
    assert "_format_history_time" in card_src
    assert "_format_history_notes" in card_src

    obj = launcher.Launcher.__new__(launcher.Launcher)
    obj._history_view = {"seq": 2, "window": None}  # type: ignore[attr-defined]
    obj._render_update_history({"seq": 1, "ok": True, "entries": []})  # type: ignore[attr-defined]
    obj._history_view = None  # type: ignore[attr-defined]
    obj._render_update_history({"seq": 1, "ok": True, "entries": []})  # type: ignore[attr-defined]


def test_local_history_entry_reads_local_info(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        app_update,
        "local_info",
        lambda: {
            "version": 52,
            "client_version": "6.1.6",
            "files": 132,
            "synced_at": "2026-12-27T22:00:00",
            "notes": "短摘要",
            "notes_full": "- 完整说明",
        },
    )
    entry = launcher.local_history_entry()
    assert entry["version"] == 52
    assert entry["client_version"] == "6.1.6"
    assert entry["files"] == 132
    assert entry["notes_full"] == "- 完整说明"
    assert entry["published_at"] == "2026-12-27T22:00:00"


def test_no_toplevel_outside_unified_modal_in_launcher() -> None:
    """启动器里除了统一弹窗工厂，不应再有各自散落的 Toplevel 创建。"""
    src = Path(launcher.__file__).read_text(encoding="utf-8")
    occurrences = [line for line in src.splitlines() if "tk.Toplevel(" in line]
    assert len(occurrences) == 1
    assert "window = tk.Toplevel(self.root)" in occurrences[0]
