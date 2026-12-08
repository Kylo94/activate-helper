"""完整版打包脚本测试：mock 浏览器下载，验证 zip 结构。"""

from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path
from types import ModuleType


def _load_build_full() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "packaging" / "build_full.py"
    spec = importlib.util.spec_from_file_location("build_full", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_build_full_zip_contains_exe_browser_and_readme(
    tmp_path: Path, monkeypatch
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
