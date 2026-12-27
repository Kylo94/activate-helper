"""荣耀镖局设置弹窗的操作互斥保护测试。"""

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
