"""首页使用须知门槛的单元测试（不依赖浏览器）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.ui import usage_notice


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把用户数据目录指向临时目录，避免污染真实 ~/.dnf-helper。"""
    monkeypatch.setattr(usage_notice, "user_data_dir", lambda: tmp_path)
    return tmp_path


def test_has_agreed_false_when_no_file(data_dir: Path) -> None:
    assert usage_notice.has_agreed() is False


def test_mark_agreed_persists_and_has_agreed_reads_back(data_dir: Path) -> None:
    usage_notice.mark_agreed()
    assert usage_notice.has_agreed() is True
    state = json.loads((data_dir / "usage_notice.json").read_text(encoding="utf-8"))
    assert state["agreed"] is True


def test_mark_agreed_is_idempotent(data_dir: Path) -> None:
    usage_notice.mark_agreed()
    usage_notice.mark_agreed()
    assert usage_notice.has_agreed() is True
    assert not (data_dir / "usage_notice.json.tmp").exists()


def test_has_agreed_false_on_corrupt_file(data_dir: Path) -> None:
    (data_dir / "usage_notice.json").write_text("not json", encoding="utf-8")
    assert usage_notice.has_agreed() is False


def test_has_agreed_false_on_agreed_false(data_dir: Path) -> None:
    (data_dir / "usage_notice.json").write_text(
        json.dumps({"agreed": False}), encoding="utf-8"
    )
    assert usage_notice.has_agreed() is False


def test_notice_text_uses_shared_group_and_no_donate() -> None:
    """文案按用户要求：加群私聊群主获取拉取方式，不再提 Git 打赏；群号走公共常量。"""
    from app.core.constants import SUPPORT_QQ_GROUP, USAGE_NOTICE_PARAGRAPHS

    src = Path(usage_notice.__file__).read_text(encoding="utf-8")
    body = "\n".join(USAGE_NOTICE_PARAGRAPHS)
    assert "打赏" not in src and "打赏" not in body
    assert "私聊群主" in body
    assert f"请加群 {SUPPORT_QQ_GROUP}" in body
    assert SUPPORT_QQ_GROUP in "1109838425"


def test_notice_states_no_account_limit_and_delegated_login_disclaimer() -> None:
    """协议要写明：激活后无账号限制，委托他人代登录出问题后果自负。"""
    from app.core.constants import USAGE_NOTICE_PARAGRAPHS

    body = "\n".join(USAGE_NOTICE_PARAGRAPHS)
    assert "并无账号限制" in body
    assert "代登录" in body
    assert "后果自负" in body


def test_agreed_state_is_global_not_per_browser(data_dir: Path) -> None:
    """同意状态落在用户数据目录文件，与浏览器/会话无关。"""
    usage_notice.mark_agreed()
    assert (data_dir / "usage_notice.json").is_file()
    # 文件在两次独立读取中一致（模拟不同浏览器会话重新打开）
    assert usage_notice.has_agreed() is True
    assert usage_notice.has_agreed() is True
