"""内置活动定义种子同步测试（全部临时目录，不碰真实用户目录）。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from app.activities import config_loader


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    builtin = tmp_path / "builtin"
    target = tmp_path / "definitions"
    builtin.mkdir()
    target.mkdir()
    monkeypatch.setattr(config_loader, "BUILTIN_DEFINITIONS_DIR", builtin)
    monkeypatch.setattr(config_loader, "DEFINITIONS_DIR", target)
    return builtin, target


def test_seed_tracks_builtin_updates_and_removals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builtin, target = _setup(tmp_path, monkeypatch)
    (builtin / "a.json").write_text('{"v": 1}', encoding="utf-8")
    (builtin / "b.json").write_text('{"v": 1}', encoding="utf-8")
    config_loader.ensure_definitions_dir()
    assert (target / "a.json").read_text(encoding="utf-8") == '{"v": 1}'
    assert (target / "b.json").exists()
    assert (target / config_loader._SEED_MANIFEST).exists()

    # 内置更新 a、移除 b、新增 c：未改动过的种子应跟随变化
    (builtin / "a.json").write_text('{"v": 2}', encoding="utf-8")
    (builtin / "b.json").unlink()
    (builtin / "c.json").write_text('{"v": 1}', encoding="utf-8")
    config_loader.ensure_definitions_dir()
    assert (target / "a.json").read_text(encoding="utf-8") == '{"v": 2}'
    assert not (target / "b.json").exists()
    assert (target / "c.json").read_text(encoding="utf-8") == '{"v": 1}'


def test_user_edited_seed_and_custom_files_are_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builtin, target = _setup(tmp_path, monkeypatch)
    (builtin / "a.json").write_text('{"v": 1}', encoding="utf-8")
    config_loader.ensure_definitions_dir()

    # 用户改了种子文件，又自建了一个自定义活动
    (target / "a.json").write_text('{"v": "user-edit"}', encoding="utf-8")
    (target / "custom.json").write_text('{"v": "mine"}', encoding="utf-8")
    (builtin / "a.json").write_text('{"v": 2}', encoding="utf-8")
    (builtin / "b.json").write_text('{"v": 1}', encoding="utf-8")
    config_loader.ensure_definitions_dir()

    assert (target / "a.json").read_text(encoding="utf-8") == '{"v": "user-edit"}'
    assert (target / "custom.json").read_text(encoding="utf-8") == '{"v": "mine"}'
    assert (target / "b.json").exists()


def test_user_deleted_seed_is_not_recreated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builtin, target = _setup(tmp_path, monkeypatch)
    (builtin / "a.json").write_text('{"v": 1}', encoding="utf-8")
    (builtin / "b.json").write_text('{"v": 1}', encoding="utf-8")
    config_loader.ensure_definitions_dir()

    (target / "a.json").unlink()
    config_loader.ensure_definitions_dir()
    assert not (target / "a.json").exists()
    assert (target / "b.json").exists()


def test_legacy_seed_copies_are_removed_without_touching_user_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builtin, target = _setup(tmp_path, monkeypatch)
    old_retired = '{"code": "dnf_jinggai_pk_gift"}'
    old_updated = '{"code": "dnf_recall_guide", "old": true}'
    custom = '{"code": "my_custom_activity"}'
    (builtin / "dnf_recall_guide.json").write_text(
        '{"code": "dnf_recall_guide", "new": true}', encoding="utf-8"
    )
    (target / "dnf_jinggai_pk_gift.json").write_text(old_retired, encoding="utf-8")
    (target / "dnf_recall_guide.json").write_text(old_updated, encoding="utf-8")
    (target / "my_custom_activity.json").write_text(custom, encoding="utf-8")
    monkeypatch.setattr(
        config_loader,
        "_LEGACY_SEED_HASHES",
        frozenset({_sha(old_retired), _sha(old_updated)}),
    )

    config_loader.ensure_definitions_dir()

    assert not (target / "dnf_jinggai_pk_gift.json").exists()
    assert (
        target / "dnf_recall_guide.json"
    ).read_text(encoding="utf-8") == '{"code": "dnf_recall_guide", "new": true}'
    assert (target / "my_custom_activity.json").read_text(encoding="utf-8") == custom
