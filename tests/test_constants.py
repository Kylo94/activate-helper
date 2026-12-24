"""版本号探测测试：打包版必须从包内 pyproject 读真实版本，不再硬编码旧值。"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest


def _load_constants() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "src" / "app" / "core" / "constants.py"
    spec = importlib.util.spec_from_file_location("constants_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_frozen_reads_packaged_pyproject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """打包版读资源目录 app/pyproject.toml 的版本，而非硬编码 0.18.0。"""
    mod = _load_constants()
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "pyproject.toml").write_text(
        '[project]\nname = "dnf-helper"\nversion = "9.8.7"\n', encoding="utf-8"
    )
    fake_paths = ModuleType("app.paths")
    fake_paths.is_frozen = lambda: True  # type: ignore[attr-defined]
    fake_paths.resource_root = lambda: tmp_path  # type: ignore[attr-defined]
    fake_paths.app_overlay_root = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.paths", fake_paths)
    assert mod._detect_version() == "9.8.7"


def test_overlay_pyproject_takes_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """存在热更新覆盖层时版本号优先读覆盖层的 pyproject。"""
    mod = _load_constants()
    overlay = tmp_path / "overlay"
    (overlay / "app").mkdir(parents=True)
    (overlay / "app" / "pyproject.toml").write_text(
        '[project]\nname = "dnf-helper"\nversion = "2.16.9"\n', encoding="utf-8"
    )
    fake_paths = ModuleType("app.paths")
    fake_paths.is_frozen = lambda: True  # type: ignore[attr-defined]
    fake_paths.resource_root = lambda: tmp_path  # type: ignore[attr-defined]
    fake_paths.app_overlay_root = lambda: overlay  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.paths", fake_paths)
    assert mod._detect_version() == "2.16.9"


def test_source_falls_back_to_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    """源码版（非 frozen）走包元数据。"""
    mod = _load_constants()
    fake_paths = ModuleType("app.paths")
    fake_paths.is_frozen = lambda: False  # type: ignore[attr-defined]
    fake_paths.resource_root = lambda: Path("/nowhere")  # type: ignore[attr-defined]
    fake_paths.app_overlay_root = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.paths", fake_paths)
    monkeypatch.setattr(mod, "version", lambda name: "1.30.1")
    assert mod._detect_version() == "1.30.1"


def test_no_metadata_falls_back_to_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    """元数据缺失时兜底 unknown，绝不显示过时版本号。"""
    mod = _load_constants()
    fake_paths = ModuleType("app.paths")
    fake_paths.is_frozen = lambda: False  # type: ignore[attr-defined]
    fake_paths.resource_root = lambda: Path("/nowhere")  # type: ignore[attr-defined]
    fake_paths.app_overlay_root = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.paths", fake_paths)

    def raise_pnf(name: str) -> str:
        from importlib.metadata import PackageNotFoundError

        raise PackageNotFoundError(name)

    monkeypatch.setattr(mod, "version", raise_pnf)
    assert mod._detect_version() == "unknown"
