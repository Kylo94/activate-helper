"""Web UI 服务层测试：纯逻辑部分，不依赖浏览器。"""

from __future__ import annotations

from dataclasses import dataclass

from app.ui import services


def test_mask() -> None:
    assert services.mask("abcdefghij") == "abcd***ij"
    assert services.mask("short") == "***"
    assert services.mask("") == ""


@dataclass
class _FakeRecord:
    status: str


def test_status_icon_mapping() -> None:
    assert services._STATUS_ICON["success"] == "✅"
    assert services._STATUS_ICON["failed"] == "❌"
    assert services._STATUS_ICON["running"] == "⏳"


def test_run_event_dataclass() -> None:
    event = services.RunEvent("账号A", "dnf_chronicle", "✅", "success", "领取成功", "1.2s")
    assert event.account == "账号A"
    assert event.status == "success"
    assert event.elapsed == "1.2s"


def test_qr_session_initial_state() -> None:
    session = services.QrSession(timeout=1)
    image, age = session.get_qr()
    assert image is None
    assert age >= 0
    done, cookies, error = session.get_result()
    assert not done
    assert cookies is None
    assert error == ""


def test_qr_session_stop_marks_done() -> None:
    session = services.QrSession(timeout=1)
    session.stop()
    done, _, _ = session.wait_result(timeout=0.1)
    assert done
