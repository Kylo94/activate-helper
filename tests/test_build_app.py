"""macOS .app 打包测试：mock 浏览器下载，验证 zip 结构与浏览器注入位置。"""

from __future__ import annotations

import importlib.util
import sys
import zipfile
from pathlib import Path
from types import ModuleType

import pytest


def _load_build_app() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "packaging" / "build_app.py"
    spec = importlib.util.spec_from_file_location("build_app", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_app(root: Path) -> Path:
    """造一个最小 .app 目录骨架。"""
    app = root / "dnf-helper.app"
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "Info.plist").write_text("<plist/>")
    (app / "Contents" / "MacOS" / "dnf-helper").write_bytes(b"fake-macho")
    return app


def test_pack_app_zip_without_browser(tmp_path: Path) -> None:
    mod = _load_build_app()
    app = _fake_app(tmp_path)
    out = tmp_path / "release" / "dnf-helper-macos-arm64.zip"
    mod.build(app, out, with_browser=False)

    with zipfile.ZipFile(out) as archive:
        names = set(archive.namelist())
    assert "dnf-helper.app/Contents/Info.plist" in names
    assert "dnf-helper.app/Contents/MacOS/dnf-helper" in names
    assert not any("browsers/" in n for n in names)


def test_pack_app_injects_browser_into_contents_macos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_build_app()
    app = _fake_app(tmp_path)

    # build_app 内部 import build_full 并调 _download_chromium(target)，
    # 用假模块拦截，记录 target 是否落在 Contents/MacOS/browsers。
    seen: list[Path] = []
    fake_full = ModuleType("build_full")

    def fake_download(target: Path) -> None:
        seen.append(target)
        target.mkdir(parents=True, exist_ok=True)
        (target / "chromium-1234").write_bytes(b"fake-chrome")

    fake_full._download_chromium = fake_download  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "build_full", fake_full)

    out = tmp_path / "release" / "dnf-helper-macos-arm64-full.zip"
    mod.build(app, out, with_browser=True)

    assert len(seen) == 1
    assert seen[0].name == "browsers"
    assert seen[0].parent.name == "MacOS"
    with zipfile.ZipFile(out) as archive:
        names = set(archive.namelist())
    assert "dnf-helper.app/Contents/MacOS/browsers/chromium-1234" in names


def test_pack_success_message_is_ascii_only(tmp_path: Path) -> None:
    """成功消息必须 ASCII-only（同 build_full）：cp1252 控制台无法编码汉字。"""
    import inspect

    mod = _load_build_app()
    app = _fake_app(tmp_path)
    mod.build(app, tmp_path / "out.zip", with_browser=False)
    source = inspect.getsource(mod.build)
    message = [line for line in source.splitlines() if "print(" in line]
    assert message
    for line in message:
        line.encode("cp1252")


def test_pack_rejects_non_app(tmp_path: Path) -> None:
    mod = _load_build_app()
    plain = tmp_path / "dnf-helper"
    plain.write_bytes(b"not a dir")
    with pytest.raises(ValueError, match="不是有效的 .app"):
        mod.build(plain, tmp_path / "out.zip", with_browser=False)


def test_spec_collects_app_submodules_for_paid_plugins() -> None:
    """服务端下发的 .py 插件运行时才 import 公共层，spec 必须整包收集 app。"""
    spec_path = Path(__file__).resolve().parents[1] / "packaging" / "dnf-helper.spec"
    source = spec_path.read_text(encoding="utf-8")
    assert 'collect_submodules("app")' in source
    assert "plugin_api" in source  # 注释里说明为何整包收集
