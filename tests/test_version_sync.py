"""版本号同步校验：以 pyproject.toml 为唯一真源，防止文档/配置漏同步。"""

from __future__ import annotations

import importlib.util
import sys
import tomllib
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]


def _load_sync_version() -> ModuleType:
    path = ROOT / "packaging" / "sync_version.py"
    spec = importlib.util.spec_from_file_location("sync_version", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses 需要通过 sys.modules 解析注解
    spec.loader.exec_module(module)
    return module


def test_all_version_declarations_match_pyproject() -> None:
    mod = _load_sync_version()
    assert mod.check(ROOT) == [], "\n".join(str(item) for item in mod.check(ROOT))


def test_current_versions_derives_release_baseline() -> None:
    mod = _load_sync_version()
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    full = data["project"]["version"]
    major, minor = full.split(".")[:2]
    assert mod.current_versions(ROOT) == (full, f"{major}.{minor}.0")


def test_rules_cover_every_version_bearing_doc() -> None:
    mod = _load_sync_version()
    covered = {rule.path for rule in mod.RULES}
    assert {
        "README.md",
        "docker-compose.yml",
        "docs/packaging.md",
        "docs/web-ui.md",
        "CHANGELOG.md",
        "uv.lock",
    } <= covered


def test_sync_fixes_stale_declarations_without_touching_history(tmp_path: Path) -> None:
    mod = _load_sync_version()
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / "pyproject.toml").write_text(
        '[project]\nname = "dnf-helper"\nversion = "7.2.3"\n', encoding="utf-8"
    )
    (root / "README.md").write_text(
        "当前版本：`6.0.0`\n\n历史归档：v1.4.0 首次推送 Docker 镜像。\n", encoding="utf-8"
    )
    (root / "docker-compose.yml").write_text(
        "# 需要固定版本时把 latest 改成对应版本号，例如 1.4.0\n", encoding="utf-8"
    )
    (root / "docs" / "packaging.md").write_text(
        "固定版本，回滚或复现时改用此标签（如 `3.0.0`）\n"
        "产物文件名会带上版本号（如 `dnf-helper-3.0.0-windows-x64.exe`）\n"
        "# 以下以 3.0.0 为例\n"
        "chmod +x dnf-helper-3.0.0-linux-x64\n"
        "两者都只由整包 tag（`v[0-9]+.[0-9]+.0`，如 `v3.0.0`）触发\n",
        encoding="utf-8",
    )
    (root / "docs" / "web-ui.md").write_text(
        "需要固定版本时把 `latest` 改为对应版本标签（如 `3.0.0`）\n", encoding="utf-8"
    )
    (root / ".github" / "workflows" / "docker.yml").write_text(
        "# 只匹配 v<主版本>.<次版本>.0，如 v3.0.0；"
        "补丁版本 tag 不触发镜像构建。\n",
        encoding="utf-8",
    )
    (root / ".github" / "workflows" / "release.yml").write_text(
        "# 只匹配 v<主版本>.<次版本>.0，如 v4.0.0；"
        "v2.17.2 这类补丁版本不会触发打包。\n",
        encoding="utf-8",
    )
    (root / "CHANGELOG.md").write_text(
        "## [7.2.3] - 2026-12-27\n\n## [1.4.0] - 2026-01-01\n", encoding="utf-8"
    )
    (root / "uv.lock").write_text('name = "dnf-helper"\nversion = "7.2.3"\n', encoding="utf-8")

    assert mod.current_versions(root) == ("7.2.3", "7.2.0")
    assert len(mod.check(root)) == 10
    changed = mod.sync(root)
    assert set(changed) == {
        "README.md",
        "docker-compose.yml",
        "docs/packaging.md",
        "docs/web-ui.md",
        ".github/workflows/docker.yml",
        ".github/workflows/release.yml",
    }
    assert mod.check(root) == []
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "历史归档：v1.4.0 首次推送 Docker 镜像。" in readme
    assert "## [1.4.0] - 2026-01-01" in (root / "CHANGELOG.md").read_text(encoding="utf-8")
