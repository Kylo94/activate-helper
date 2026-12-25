"""打包版按需补齐 Playwright 驱动的离线测试。"""

from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app import playwright_runtime


def _make_runtime_zip(*, include_greenlet: bool = True, include_traversal: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("playwright/__init__.py", "")
        archive.writestr("playwright/driver/node", b"fake-node")
        archive.writestr("playwright/driver/package/cli.js", "// cli")
        if include_greenlet:
            archive.writestr("greenlet/__init__.py", "")
            archive.writestr("greenlet/_greenlet.cpython-312-darwin.so", b"fake-greenlet")
            archive.writestr("greenlet/tests/test_greenlet.py", "# skip tests")
            archive.writestr("greenlet/TGreenlet.cpp", "// skip source")
        if include_traversal:
            archive.writestr("playwright/../../evil.txt", "bad")
            archive.writestr("other/ignored.txt", "ignore")
    return buf.getvalue()


def test_platform_key_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    cases = [
        ("Darwin", "arm64", "darwin-arm64"),
        ("Darwin", "x86_64", "darwin-x64"),
        ("Windows", "AMD64", "win-amd64"),
        ("Windows", "ARM64", "win-arm64"),
        ("Linux", "x86_64", "linux-x64"),
        ("Linux", "aarch64", "linux-arm64"),
    ]
    for system, machine, expected in cases:
        monkeypatch.setattr(playwright_runtime.platform, "system", lambda s=system: s)
        monkeypatch.setattr(playwright_runtime.platform, "machine", lambda m=machine: m)
        assert playwright_runtime.platform_key() == expected


def _write_runtime(root: Path) -> None:
    node_name = "node.exe" if playwright_runtime.os.name == "nt" else "node"
    node = root / "playwright" / "driver" / node_name
    node.parent.mkdir(parents=True)
    node.write_bytes(b"node")
    (root / "playwright" / "__init__.py").write_text("")
    (node.parent / "package").mkdir()
    (node.parent / "package" / "cli.js").write_text("// cli")
    greenlet = root / "greenlet"
    greenlet.mkdir()
    (greenlet / "__init__.py").write_text("")
    (greenlet / "_greenlet.cpython-312-darwin.so").write_bytes(b"so")


def test_ensure_importable_requires_driver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(playwright_runtime, "runtime_dir", lambda _v="": tmp_path / "missing")
    assert playwright_runtime.ensure_importable() is False

    target = tmp_path / "ready"
    _write_runtime(target)
    monkeypatch.setattr(playwright_runtime, "runtime_dir", lambda _v="": target)
    monkeypatch.setattr(playwright_runtime.sys, "path", [])
    assert playwright_runtime.ensure_importable() is True
    assert str(target) in playwright_runtime.sys.path


def test_driver_ok_requires_greenlet(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """同步 API 需要 greenlet；运行时目录缺 greenlet 且环境也没有时判为不可用。"""
    root = tmp_path / "rt"
    _write_runtime(root)
    monkeypatch.setattr(playwright_runtime, "_greenlet_ok", lambda _root: False)
    # 先确认去掉 greenlet 校验前本体文件是齐全的
    assert playwright_runtime._runtime_greenlet_present(root) is True
    assert playwright_runtime._driver_ok(root) is False

    (root / "greenlet" / "_greenlet.cpython-312-darwin.so").unlink()
    assert playwright_runtime._runtime_greenlet_present(root) is False


def test_ensure_browsers_path_aligns_cli_and_frozen_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """冻结版统一指向启动器旁 browsers/，CLI 与 Python 驱动使用同一目录。"""
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    monkeypatch.setattr(playwright_runtime.sys, "frozen", True, raising=False)
    monkeypatch.setattr(playwright_runtime, "runtime_dir", lambda _v="": tmp_path / "rt")
    monkeypatch.setattr(
        playwright_runtime, "launcher_browsers_dir", lambda: tmp_path / "browsers"
    )
    monkeypatch.setattr(playwright_runtime, "browsers_dir", lambda _v="": tmp_path / "legacy")
    target = playwright_runtime.ensure_browsers_path()
    assert target == tmp_path / "browsers"
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(target)
    # 再次调用应沿用它，而不是重复改写
    assert playwright_runtime.ensure_browsers_path() == target

    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "bundled"))
    assert playwright_runtime.ensure_browsers_path() == tmp_path / "bundled"

    monkeypatch.setattr(playwright_runtime.sys, "frozen", False, raising=False)
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    assert playwright_runtime.ensure_browsers_path() is None


def test_ensure_browsers_path_migrates_legacy_local_browsers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """旧版 .local-browsers 已有内核时自动迁到浏览器同级 browsers/，免重复下载。"""
    legacy_root = tmp_path / "legacy"
    monkeypatch.setattr(playwright_runtime, "browsers_dir", lambda _v="": legacy_root)
    monkeypatch.setattr(
        playwright_runtime, "launcher_browsers_dir", lambda: tmp_path / "browsers"
    )
    monkeypatch.setattr(playwright_runtime.sys, "frozen", True, raising=False)
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    (legacy_root / "chromium-1255").mkdir(parents=True)
    (legacy_root / "chromium-1255" / "chrome").write_text("bin")

    target = playwright_runtime.ensure_browsers_path()
    assert target == tmp_path / "browsers"
    assert (tmp_path / "browsers" / "chromium-1255" / "chrome").is_file()
    assert not (legacy_root / "chromium-1255").exists()


def test_launcher_browsers_dir_frozen_uses_executable_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """打包版内核目录 = 启动器（exe）同级的 browsers/（手动下载内核的固定位置）。"""
    monkeypatch.setattr(playwright_runtime.sys, "frozen", True, raising=False)
    exe = tmp_path / "app" / "dnf-helper.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    monkeypatch.setattr(playwright_runtime.sys, "executable", str(exe))
    assert playwright_runtime.launcher_browsers_dir() == tmp_path / "app" / "browsers"


def test_download_runtime_extracts_and_rejects_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _make_runtime_zip(include_traversal=True)
    seen: dict[str, Any] = {}

    class FakeResponse:
        status_code = 200
        headers = {"Content-Length": str(len(payload))}

        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def iter_content(self, chunk_size: int = 1024) -> list[bytes]:
            return [payload]

    def fake_get(url: str, **kwargs: Any) -> FakeResponse:
        seen["url"] = url
        seen["params"] = kwargs.get("params")
        return FakeResponse()

    monkeypatch.setattr(playwright_runtime, "runtime_dir", lambda _v="": tmp_path / "runtime")
    monkeypatch.setattr(playwright_runtime.requests, "get", fake_get)
    monkeypatch.setattr(playwright_runtime, "ensure_importable", lambda _v="": True)

    progress: list[str] = []
    ok, message = playwright_runtime.download_runtime(
        SimpleNamespace(license_server_url="https://example.test"),
        plat="darwin-arm64",
        on_progress=progress.append,
    )
    assert ok is True, message
    assert any("100%" in line for line in progress)
    assert any("解压安装" in line for line in progress)
    assert seen["url"] == "https://example.test/api/v1/playwright-runtime"
    assert seen["params"] == {
        "platform": "darwin-arm64",
        "version": playwright_runtime.RUNTIME_VERSION,
    }
    root = tmp_path / "runtime"
    assert (root / "playwright" / "driver" / "package" / "cli.js").is_file()
    # greenlet 顶层运行时文件一并解包，tests/ 与 C++ 源码不进运行时目录
    assert (root / "greenlet" / "__init__.py").is_file()
    assert (root / "greenlet" / "_greenlet.cpython-312-darwin.so").is_file()
    assert not (root / "greenlet" / "tests").exists()
    assert not (root / "greenlet" / "TGreenlet.cpp").exists()
    assert not (tmp_path / "evil.txt").exists()
    if playwright_runtime.os.name != "nt":
        node = root / "playwright" / "driver" / "node"
        assert node.stat().st_mode & 0o111


def test_download_runtime_reports_server_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeResponse:
        status_code = 404

        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def json(self) -> dict[str, str]:
            return {"detail": "该平台暂无 Playwright 运行时"}

    monkeypatch.setattr(playwright_runtime.requests, "get", lambda *_a, **_kw: FakeResponse())
    ok, message = playwright_runtime.download_runtime(
        SimpleNamespace(license_server_url="https://example.test"), plat="darwin-arm64"
    )
    assert ok is False
    assert "该平台暂无" in message


def test_download_runtime_rejects_unknown_platform() -> None:
    ok, message = playwright_runtime.download_runtime(
        SimpleNamespace(license_server_url="https://example.test"), plat="unknown-os"
    )
    assert ok is False
    assert "不支持" in message
