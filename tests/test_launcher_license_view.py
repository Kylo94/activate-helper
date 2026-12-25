"""启动器授权视图：纯逻辑与交互契约（Web 已不再承担授权与更新）。"""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

from app.core.constants import SUPPORT_QQ_GROUP, USAGE_NOTICE_PARAGRAPHS
from app.desktop import launcher, license_view
from app.ui import usage_notice


def test_account_qq_rejects_empty_and_prefix_only() -> None:
    """空 uin / 纯字母前缀 / 全 0 不得被当成 QQ（否则客户端兜底成 '0' 去激活）。"""
    from app.accounts import GameAccount

    def acc(uin: str) -> GameAccount:
        return GameAccount(id=1, name="t", uin=uin)

    assert license_view.account_qq(None) == ""
    assert license_view.account_qq(acc("")) == ""
    assert license_view.account_qq(acc("oOdD")) == ""
    assert license_view.account_qq(acc("000")) == ""
    assert license_view.account_qq(acc("0903467977")) == "903467977"
    assert license_view.account_qq(acc("123456")) == "123456"


def test_default_account_prefers_licensed() -> None:
    """默认授权账号优先落在「有 QQ 且已授权」的号，让已有激活状态立刻可见。"""
    import app.license as lic

    accounts = [
        SimpleNamespace(id=1, name="新号未填QQ", uin=""),
        SimpleNamespace(id=2, name="已授权", uin="123456"),
        SimpleNamespace(id=3, name="另一个号", uin="654321"),
    ]
    # 只有 id=2 已授权
    license_view.list_accounts = lambda: accounts  # type: ignore[assignment]
    license_view.get_machine_id = lambda: "M1"  # type: ignore[assignment]
    lic.license_status = lambda qq, settings, machine_id=None: SimpleNamespace(  # type: ignore[assignment]
        valid=(qq == "123456")
    )

    try:
        assert license_view.pick_default_account(object()) == 2  # type: ignore[arg-type]
    finally:
        import importlib

        importlib.reload(license_view)
        importlib.reload(lic)


def test_license_copy_matches_v2_model_and_localizes_expiry() -> None:
    """授权文案按 v2 模型（2 台机器、QQ 不限、无截止），到期时间本地化。"""
    src = inspect.getsource(launcher.Launcher._build_widgets)
    assert "一码最多可用于 2 台机器" in src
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
    """已激活的 QQ 再激活必须二次确认，确认后才提交，不能静默直接提交。"""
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
    assert 'state="disabled"' in src
    assert "mark_agreed" not in src


def test_launcher_no_blank_qq_activation_and_account_selection() -> None:
    """启动器授权页：空 QQ 拦截激活、账号独立选择、未配置服务器禁用激活。"""
    src = inspect.getsource(launcher.Launcher._activate_async)
    assert "if not state.qq:" in src
    assert "补录" in src
    assert "请输入激活码" in src
    render_src = inspect.getsource(launcher.Launcher._build_widgets)
    assert 'text="激活账号"' in render_src
    assert "self._license_account_select" in render_src
    assert "self._license_activate_button.set(disabled=True)" in render_src
