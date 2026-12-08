"""图标渲染测试：纯标准库 PNG/ICO 生成，不依赖绘图库。"""

from __future__ import annotations

import importlib.util
import struct
from pathlib import Path
from types import ModuleType


def _load_render_icon() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "packaging" / "render_icon.py"
    spec = importlib.util.spec_from_file_location("render_icon", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_render_png_produces_valid_header(tmp_path: Path) -> None:
    mod = _load_render_icon()
    out = tmp_path / "icon.png"
    mod.render_png(out, size=64)
    data = out.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", data[16:24])
    assert (width, height) == (64, 64)


def test_render_ico_wraps_png(tmp_path: Path) -> None:
    mod = _load_render_icon()
    png = tmp_path / "icon.png"
    ico = tmp_path / "app.ico"
    mod.render_png(png, size=256)
    mod.render_ico(png, ico)
    data = ico.read_bytes()
    assert struct.unpack("<HHH", data[:6]) == (0, 1, 1)
    assert data[22 : 22 + 8] == b"\x89PNG\r\n\x1a\n"


def test_committed_icon_assets_exist() -> None:
    assets = Path(__file__).resolve().parents[1] / "src" / "app" / "assets"
    assert (assets / "icon.svg").is_file()
    assert (assets / "icon.png").is_file()
    assert (assets / "app.ico").is_file()
