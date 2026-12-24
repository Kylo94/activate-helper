"""完整版打包脚本测试：mock 浏览器下载，验证 zip 结构。"""

from __future__ import annotations

import importlib.util
import sys
import zipfile
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest


def _load_build_full() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "packaging" / "build_full.py"
    spec = importlib.util.spec_from_file_location("build_full", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_build_full_zip_contains_exe_browser_and_readme(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_build_full()
    exe = tmp_path / "dnf-helper.exe"
    exe.write_bytes(b"fake-exe")

    def fake_download(target: Path) -> None:
        (target / "chromium-1234" / "chrome.exe").parent.mkdir(parents=True)
        (target / "chromium-1234" / "chrome.exe").write_bytes(b"fake-chrome")

    monkeypatch.setattr(mod, "_download_chromium", fake_download)
    out = tmp_path / "release" / "dnf-helper-windows-x64-full.zip"
    mod.build(exe, out)

    with zipfile.ZipFile(out) as archive:
        names = set(archive.namelist())
    assert "dnf-helper.exe" in names
    assert "使用说明.txt" in names
    assert any(name.startswith("browsers/") and name.endswith("chrome.exe") for name in names)


def test_build_success_message_is_ascii_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """成功消息必须是 ASCII：Windows runner 的 stdout 编码是 cp1252，
    中文 print 会抛 UnicodeEncodeError，导致 zip 已生成但整个 step 失败。

    回归 v1.30.1：build() 末尾的「完整版已生成：...」让 Windows 构建失败。
    """
    mod = _load_build_full()
    exe = tmp_path / "dnf-helper.exe"
    exe.write_bytes(b"fake-exe")

    def fake_download(target: Path) -> None:
        target.mkdir(parents=True)

    monkeypatch.setattr(mod, "_download_chromium", fake_download)
    out = tmp_path / "release" / "full.zip"
    mod.build(exe, out)
    # 源码里的成功消息字面量不得含非 ASCII 字符（cp1252 无法编码汉字）
    import inspect

    source = inspect.getsource(mod.build)
    message = [line for line in source.splitlines() if "print(" in line]
    assert message
    for line in message:
        line.encode("cp1252")  # 若含中文则抛 UnicodeEncodeError


def test_driver_node_name_matches_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows 的 Playwright node 带 .exe 后缀，其他平台不带。

    回归：build_full.py 曾写死 "node"，导致 Windows 完整版打包报
    「Playwright 驱动不完整」（实际文件是 node.exe）。用假 driver 目录
    真实调用 _driver()，验证按平台选对文件名。
    """
    mod = _load_build_full()
    driver = tmp_path / "driver"
    (driver / "package").mkdir(parents=True)
    (driver / "package" / "cli.js").write_text("// fake")

    fake_pw = type(sys)("playwright")
    fake_pw.__file__ = str(tmp_path / "__init__.py")
    monkeypatch.setitem(sys.modules, "playwright", fake_pw)
    # 只替换 build_full 模块内的 os，不改全局 os.name（否则 pathlib 误判为 WindowsPath）
    monkeypatch.setattr(mod, "os", SimpleNamespace(name="nt"))

    # Windows：driver 里只有 node.exe，必须选中它
    (driver / "node.exe").write_bytes(b"")
    node, cli = mod._driver()
    assert node.name == "node.exe"
    assert cli.name == "cli.js"

    # 非 Windows：换成只有 node（去掉 node.exe，确认不会退回错误的 .exe）
    (driver / "node.exe").unlink()
    (driver / "node").write_bytes(b"")
    monkeypatch.setattr(mod, "os", SimpleNamespace(name="posix"))
    node, cli = mod._driver()
    assert node.name == "node"


def test_release_workflow_asset_names_include_version() -> None:
    """Release 产物文件名必须带版本号（dnf-helper-<版本>-<平台>），防止回退成固定名。"""
    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "release.yml"
    )
    text = workflow.read_text(encoding="utf-8")
    assert 'ASSET="dnf-helper-${VERSION}-${{ matrix.suffix }}"' in text
    assert "matrix.asset" not in text
    for suffix in ("windows-x64.exe", "linux-x64", "macos-arm64.zip"):
        assert suffix in text


@pytest.mark.parametrize("name", ["release.yml", "docker.yml"])
def test_workflows_only_trigger_packaging_on_major_tags(name: str) -> None:
    """整包与 Docker 只由大版本 tag（vX.0.0）触发；小版本改走客户端热更新，不触发打包。"""
    workflow = Path(__file__).resolve().parents[1] / ".github" / "workflows" / name
    text = workflow.read_text(encoding="utf-8")
    assert '- "v[0-9]+.0.0"' in text
    assert '- "v*"' not in text
    assert "workflow_dispatch:" in text
