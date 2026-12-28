"""热更新发布工具（packaging/publish_hotfix.py）的离线测试。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load() -> ModuleType:
    path = ROOT / "packaging" / "publish_hotfix.py"
    spec = importlib.util.spec_from_file_location("publish_hotfix", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_release_notes_strips_markdown_markup() -> None:
    mod = _load()
    notes = mod.release_notes(mod.read_version())
    assert notes
    assert "**" not in notes
    assert "`" not in notes
    assert len(notes) <= 81


def test_release_notes_full_keeps_multiline_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    monkeypatch.setattr(
        mod, "_changelog_lines", lambda _version: ["**修复** `A` 问题", "第二条更新"]
    )
    full = mod.release_notes_full("9.9.9")
    assert full == "- 修复 A 问题\n- 第二条更新"
    assert "**" not in full and "`" not in full
    assert len(full) <= 4000


def test_sources_cover_src_app_and_pyproject() -> None:
    mod = _load()
    rels = mod.collect_files()
    assert "app/pyproject.toml" in rels
    assert "app/ui/async_utils.py" in rels
    assert all(rel.startswith("app/") for rel in rels)
    assert all("__pycache__" not in rel and "/._" not in rel for rel in rels)
    assert rels[-1] == "app/pyproject.toml"
    assert rels[:-1] == sorted(rels[:-1])


def test_release_version_is_refused() -> None:
    mod = _load()
    mod.read_version = lambda: "6.2.0"  # type: ignore[assignment]
    assert mod.main(["--dry-run"]) == 2


def test_dry_run_does_not_touch_network(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    # 与当前项目版本解耦：整包基线版本（补丁位为 0）会被发布脚本拒绝
    monkeypatch.setattr(mod, "read_version", lambda: "6.1.23")  # type: ignore[assignment]

    def fail(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("dry-run 不应调用 ssh/scp")

    monkeypatch.setattr(mod, "ssh", fail)
    monkeypatch.setattr(mod, "scp", fail)
    assert mod.main(["--dry-run"]) == 0


def test_publish_runs_remote_steps_in_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mod = _load()
    calls: list[list[str]] = []

    def fake_ssh(host: str, command: str) -> SimpleNamespace:
        calls.append(["ssh", host, command])
        return SimpleNamespace(
            returncode=0,
            stdout="已发布客户端热更新包 v48（client 6.1.2，131 个文件，bootstrap=1）",
            stderr="",
        )

    def fake_scp(host: str, local: Path, remote: str) -> SimpleNamespace:
        calls.append(["scp", host, str(local), remote])
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(mod, "ssh", fake_ssh)
    monkeypatch.setattr(mod, "scp", fake_scp)
    stage = tmp_path / "stage"
    stage.mkdir()
    tar_path = tmp_path / "bundle.tar"
    tar_path.write_bytes(b"")

    out = mod.publish("root@example", "/opt/srv", stage, tar_path, "6.1.2")

    assert "已发布客户端热更新包 v48" in out
    assert calls[0][0] == "ssh" and "rm -rf /opt/srv/data/client_app" in calls[0][2]
    assert calls[1][0] == "scp" and calls[1][3] == mod.REMOTE_TAR
    assert "client-bundle-publish" in calls[2][2]

    with pytest.raises(SystemExit):
        mod.publish(
            "root@example",
            "/opt/srv",
            stage,
            tar_path,
            "6.1.3",
        )


def test_verify_compares_manifest_hashes(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load()
    manifest = {"version": 48, "files": {"app/a.py": {"sha256": "abc"}}}
    payload = "v48  client=6.1.2  bootstrap=1  files=1\n" + json.dumps(manifest)
    monkeypatch.setattr(
        mod,
        "ssh",
        lambda _host, _cmd: SimpleNamespace(returncode=0, stdout=payload, stderr=""),
    )

    header = mod.verify("root@example", "/opt/srv", {"app/a.py": "abc"})
    assert header.startswith("v48")
    with pytest.raises(SystemExit):
        mod.verify("root@example", "/opt/srv", {"app/a.py": "different"})
