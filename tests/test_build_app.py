"""macOS .app 精简版打包测试：验证 zip 结构、CI 规则与不含浏览器目录。"""

from __future__ import annotations

import importlib.util
import inspect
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


def test_pack_app_zip_is_slim_without_browser(tmp_path: Path) -> None:
    mod = _load_build_app()
    app = _fake_app(tmp_path)
    out = tmp_path / "release" / "dnf-helper-macos-arm64.zip"
    mod.build(app, out)

    with zipfile.ZipFile(out) as archive:
        names = set(archive.namelist())
    assert "dnf-helper.app/Contents/Info.plist" in names
    assert "dnf-helper.app/Contents/MacOS/dnf-helper" in names
    assert not any("browsers/" in n for n in names)


def test_pack_success_message_is_ascii_only(tmp_path: Path) -> None:
    """成功消息必须 ASCII-only：cp1252 控制台无法编码汉字。"""
    mod = _load_build_app()
    app = _fake_app(tmp_path)
    mod.build(app, tmp_path / "out.zip")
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
        mod.build(plain, tmp_path / "out.zip")


def test_spec_collects_app_submodules_for_paid_plugins() -> None:
    """服务端下发的 .py 插件运行时才 import 公共层，spec 必须整包收集 app。"""
    spec_path = Path(__file__).resolve().parents[1] / "packaging" / "dnf-helper.spec"
    source = spec_path.read_text(encoding="utf-8")
    assert 'collect_submodules("app")' in source
    assert "plugin_api" in source  # 注释里说明为何整包收集


def test_release_only_builds_slim_packages() -> None:
    """Release 只产出精简版：不再构建内置浏览器完整版，CI 统一生成图标。"""
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "build_full" not in workflow
    assert "--with-browser" not in workflow
    assert "-full.zip" not in workflow
    assert not (root / "packaging" / "build_full.py").exists()
    assert "packaging/render_icon.py" in workflow
    assert "--group qr" not in workflow


def test_dockerfile_installs_chromium_without_shell() -> None:
    """容器与桌面端保持精简一致：只装 Chromium，不再附带 Headless Shell。"""
    root = Path(__file__).resolve().parents[1]
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "playwright install chromium --no-shell" in dockerfile
