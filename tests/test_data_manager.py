"""数据目录扫描、冗余清理与迁移的离线测试。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from app.desktop import data_manager


def _make_overlay(root: Path, versions: tuple[int, ...], active: int) -> None:
    overlay = root / "app_update"
    overlay.mkdir(parents=True, exist_ok=True)
    for ver in versions:
        folder = overlay / f"v{ver}"
        folder.mkdir()
        (folder / "code.py").write_bytes(b"x" * 1024)
    (overlay / "active.json").write_text(
        json.dumps({"version": active, "dir": f"v{active}"}), encoding="utf-8"
    )


def test_scan_detects_old_versions_by_number_and_nested_duplicate(tmp_path: Path) -> None:
    root = tmp_path / "data"
    _make_overlay(root, (7, 8, 9, 21), active=21)
    nested = root / "app_update" / "data"
    nested.mkdir()
    (nested / "dnf_helper_local.db").write_bytes(b"old-copy")
    (root / "dnf_helper_local.db").write_bytes(b"main")
    (root / "secret.key").write_bytes(b"key")
    cache = root / "browser-profile" / "Default" / "Cache"
    cache.mkdir(parents=True)
    (cache / "blob").write_bytes(b"cache")

    scan = data_manager.scan_data_dir(root)
    keys = {item.key for item in scan.issues}
    assert {"old_versions", "nested_data", "browser_cache"} <= keys
    old = next(i for i in scan.issues if i.key == "old_versions")
    assert {p.name for p in old.paths} == {"v7", "v8"}  # 数字保留 v21 + v9
    assert scan.wasted == sum(i.size for i in scan.issues)

    removed, freed = data_manager.cleanup(["old_versions", "nested_data"], root)
    assert removed == 3
    assert freed == 2 * 1024 + len(b"old-copy")
    assert (root / "app_update" / "v21").is_dir()
    assert (root / "dnf_helper_local.db").is_file()
    assert (root / "secret.key").is_file()


def test_migrate_data_dir_creates_subfolder_under_selected_folder(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "source"
    _make_overlay(source, (21,), active=21)
    (source / "dnf_helper_local.db").write_bytes(b"db-content")
    (source / "secret.key").write_bytes(b"secret")
    monkeypatch.setattr(data_manager, "user_data_dir", lambda: source)
    monkeypatch.delenv("DNF_USER_DATA_DIR", raising=False)
    monkeypatch.setattr(data_manager, "pref_path", lambda root=None: source / "launcher-prefs.json")

    folder = tmp_path / "target"  # 用户选中的文件夹，里面已有其他文件
    folder.mkdir()
    (folder / "my-notes.txt").write_text("keep me", encoding="utf-8")
    ok, message = data_manager.migrate_data_dir(folder)
    assert ok is True, message
    dest = folder / ".dnf-helper"
    assert dest.is_dir()
    assert (dest / "dnf_helper_local.db").read_bytes() == b"db-content"
    assert (dest / "secret.key").read_bytes() == b"secret"
    assert (dest / "app_update" / "active.json").is_file()
    # 不再直接写到所选文件夹根下，原有文件不受影响
    assert not (folder / "dnf_helper_local.db").exists()
    assert (folder / "my-notes.txt").read_text(encoding="utf-8") == "keep me"
    prefs = json.loads((source / "launcher-prefs.json").read_text(encoding="utf-8"))
    assert prefs["data_dir"] == str(dest.resolve())
    assert (source / "dnf_helper_local.db").is_file()  # 旧目录保留可回退
    os.environ.pop("DNF_USER_DATA_DIR", None)  # 生产代码会设置该环境变量，测试后手动复原


def test_migrate_rejects_existing_non_empty_target_subfolder(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "dnf_helper_local.db").write_bytes(b"db")
    monkeypatch.setattr(data_manager, "user_data_dir", lambda: source)
    folder = tmp_path / "target"
    existing = folder / ".dnf-helper"
    existing.mkdir(parents=True)
    (existing / "old.txt").write_text("old", encoding="utf-8")
    ok, message = data_manager.migrate_data_dir(folder)
    assert ok is False
    assert "非空" in message
    assert not (existing / "dnf_helper_local.db").exists()


def test_migrate_rejects_nested_target(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source"
    source.mkdir()
    monkeypatch.setattr(data_manager, "user_data_dir", lambda: source)
    ok, message = data_manager.migrate_data_dir(source / "inside")
    assert ok is False
    assert "内部" in message
