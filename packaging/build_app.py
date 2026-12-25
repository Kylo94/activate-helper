"""打包 macOS .app 为 Release 用的 zip（精简版，内不含浏览器内核）。

PyInstaller 在 macOS 上产出 ``dist/dnf-helper.app``（onedir + BUNDLE）。
Release 需要 zip 形态（目录不能直接上传成 asset），这里把 .app 复制到
staging 目录后整体压缩；包内只保留程序本体，浏览器驱动与内核由客户端
按需下载。

用法：
  uv run --no-sync python packaging/build_app.py --app dist/dnf-helper.app \
      --out release/dnf-helper-macos-arm64.zip
"""

from __future__ import annotations

import argparse
import shutil
import zipfile
from pathlib import Path


def build(app: Path, out: Path) -> None:
    """把 .app 复制到 staging 后打成 zip。"""
    if not app.is_dir() or app.suffix != ".app":
        raise ValueError(f"不是有效的 .app 目录：{app}")

    staging = out.parent / f".appstaging-{out.stem}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    app_copy = staging / app.name
    shutil.copytree(app, app_copy)

    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(app_copy.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(staging).as_posix())

    shutil.rmtree(staging)
    # ASCII only: 避免 cp1252 控制台下 print 中文失败。
    print(f"macOS package built: {out} ({out.stat().st_size / 1024 / 1024:.1f} MB)")


def main() -> None:
    parser = argparse.ArgumentParser(description="打包 macOS .app 为 zip")
    parser.add_argument("--app", type=Path, required=True, help="PyInstaller 产出的 .app 目录")
    parser.add_argument("--out", type=Path, required=True, help="输出 zip 路径")
    args = parser.parse_args()
    build(args.app.resolve(), args.out.resolve())


if __name__ == "__main__":
    main()
