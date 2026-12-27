"""启动器授权视图：纯逻辑与交互契约（Web 已不再承担授权与更新）。"""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

from app.core.constants import SUPPORT_QQ_GROUP, USAGE_NOTICE_PARAGRAPHS
from app.desktop import launcher, license_view
from app.license import LicenseStatus
from app.ui import usage_notice


def test_license_state_prefers_machine_license(
    monkeypatch,
) -> None:  # type: ignore[no-untyped-def]
    """启动器授权页直接读取机器码授权，不需要本地 QQ 或账号。"""
    import app.license as lic

    exp = "2126-11-27T10:12:21+00:00"
    monkeypatch.setattr(license_view, "get_machine_id", lambda: "M1")
    monkeypatch.setattr(
        lic,
        "resolve_active_license",
        lambda settings, machine_id=None, public_key_b64=None: (
            "",
            "tok",
            LicenseStatus(valid=True, expires_at=exp, tier="pro"),
        ),
    )
    state = license_view.license_state(SimpleNamespace(timezone="Asia/Shanghai"))
    assert state.valid is True
    assert state.qq == ""
    assert "已授权" in state.status_text
    assert "到期" in state.status_text


def test_license_state_without_grant_shows_unactivated(
    monkeypatch,
) -> None:  # type: ignore[no-untyped-def]
    import app.license as lic

    monkeypatch.setattr(license_view, "get_machine_id", lambda: "M1")
    monkeypatch.setattr(
        lic, "resolve_active_license", lambda settings, machine_id=None, public_key_b64=None: None
    )
    monkeypatch.setattr(
        lic,
        "machine_license_status",
        lambda settings, machine_id=None, public_key_b64=None: LicenseStatus(
            valid=False, reason="未激活"
        ),
    )
    monkeypatch.setattr(lic, "candidate_license_keys", lambda: [""])
    state = license_view.license_state(SimpleNamespace(timezone="Asia/Shanghai"))
    assert state.valid is False
    assert state.status_text == "未授权：未激活"
    assert "无需选择账号" in state.hint_text
    assert "QQ" in state.hint_text


def test_submit_activation_binds_machine_without_qq(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """激活只提交激活码 + 机器码，不读取也不校验本地 QQ。"""
    import app.license as lic

    captured: dict[str, object] = {}

    def fake_activate(code: str, qq: str, settings: object, *, machine_id: str, **_kw: object):
        captured.update(code=code, qq=qq, machine_id=machine_id)
        return LicenseStatus(valid=True, qq=qq)

    monkeypatch.setattr(license_view, "get_machine_id", lambda: "M1")
    monkeypatch.setattr(lic, "activate", fake_activate)
    ok, message = license_view.submit_activation(" DH-TEST ", SimpleNamespace())
    assert ok is True
    assert captured == {"code": "DH-TEST", "qq": lic.MACHINE_LICENSE_KEY, "machine_id": "M1"}
    assert "本机授权" in message


def test_license_copy_matches_machine_model_and_localizes_expiry() -> None:
    """授权文案按机器码模型（2 台机器、不绑定 QQ、无截止），到期时间本地化。"""
    src = inspect.getsource(launcher.Launcher._build_widgets)
    assert "一码最多可用于 2 台机器" in src
    assert "不绑定 QQ" in src
    assert "5 个 QQ" not in src
    assert "format_expiry" in inspect.getsource(license_view)
    assert license_view.format_expiry("2126-11-27T10:12:21+00:00", "Asia/Shanghai") == (
        "2126-11-27 18:12"
    )
    long_left = license_view.format_remaining(
        "2126-11-27T10:12:21+00:00", "36496 天"
    )
    assert long_left.startswith("约 ") and long_left.endswith(" 年")
    assert "36496 天" not in long_left
    short_left = license_view.format_remaining("2026-12-30T10:12:21+00:00", "5 天")
    assert short_left == "5 天"


def test_notice_body_shared_between_web_and_launcher() -> None:
    """Web 门槛与启动器只读须知共用同一份正文，且启动器不导入 NiceGUI。"""
    assert usage_notice._NOTICE_PARAGRAPHS == USAGE_NOTICE_PARAGRAPHS
    assert "数据敏感性" in "\n".join(USAGE_NOTICE_PARAGRAPHS)
    assert "免责声明" in Path(usage_notice.__file__).read_text(encoding="utf-8")
    lv_src = inspect.getsource(license_view)
    assert "from nicegui" not in lv_src and "import nicegui" not in lv_src


def test_launcher_activate_confirms_when_already_licensed() -> None:
    """本机已授权再次激活必须二次确认，确认后才提交，不能静默直接提交。"""
    src = inspect.getsource(launcher.Launcher._activate_async)
    assert "if state.valid:" in src
    assert "messagebox.askyesno" in src
    assert "确认再次激活" in src
    assert "state.expires_at" in src
    assert "state.remaining_text" in src
    assert "叠加" in src
    assert "覆盖当前授权" in src
    assert "submit_activation" in inspect.getsource(license_view)
    assert "if not confirmed:" in src


def test_launcher_support_group_copies_group_number() -> None:
    """启动器授权页「一键加群」按钮：复制群号到剪贴板 + 反馈提示。"""
    assert SUPPORT_QQ_GROUP == "1109838425"
    src = inspect.getsource(launcher.Launcher._copy_support_group)
    assert "clipboard_append(SUPPORT_QQ_GROUP)" in src
    assert "私聊群主" in src
    assert "SUPPORT_QQ_GROUP" in inspect.getsource(launcher.Launcher._build_widgets)


def test_launcher_usage_notice_is_readonly() -> None:
    """启动器「使用须知」按钮只读展示共享正文，不重走倒计时门槛。"""
    src = inspect.getsource(launcher.Launcher._show_usage_notice)
    assert "USAGE_NOTICE_PARAGRAPHS" in src
    assert "_show_text_modal" in src
    assert "mark_agreed" not in src
    modal_src = inspect.getsource(launcher.Launcher._show_text_modal)
    assert 'state="disabled"' in modal_src


def test_launcher_activation_no_longer_requires_local_qq() -> None:
    """启动器授权页不再有账号下拉/本地 QQ 校验，输入激活码即可直接激活。"""
    src = inspect.getsource(launcher.Launcher._activate_async)
    assert "state.qq" not in src
    assert "补录" not in src
    assert "请输入激活码" in src
    render_src = inspect.getsource(launcher.Launcher._build_widgets)
    assert 'text="激活账号"' not in render_src
    assert "self._license_account_select" not in render_src
    assert "self._license_activate_button.set(disabled=True)" in render_src
    state_src = inspect.getsource(launcher.Launcher._render_license_state)
    assert "disabled=not configured)" in state_src
