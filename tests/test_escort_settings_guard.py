"""心悦战场设置弹窗的操作互斥保护测试。"""

from app.ui.escort_settings import _DialogGuard


def test_guard_blocks_concurrent_actions_until_released() -> None:
    guard = _DialogGuard()
    assert guard.begin() is True
    assert guard.begin() is False
    assert guard.finish_once() is False  # 操作未结束不允许收尾

    guard.end()
    assert guard.begin() is True
    guard.end()  # 操作完成后再收尾（与 finish() 一致）
    assert guard.finish_once() is True
    assert guard.finish_once() is False
    assert guard.begin() is False


def test_escort_action_buttons_have_short_tooltips() -> None:
    from pathlib import Path

    from app.ui import escort_settings

    src = Path(escort_settings.__file__).read_text(encoding="utf-8")
    assert "以当前账号为队长，与所选本地账号组成队伍，成功后返回队伍 ID。" in src
    assert "用当前账号尝试加入填写的队伍 ID；队伍已满或已解散时会失败。" in src
    assert "用当前账号创建新队伍并生成队伍 ID，供其他账号加入。" in src
    assert "local_btn.tooltip(" in src
    assert "join_btn.tooltip(" in src
    assert "create_btn.tooltip(" in src
