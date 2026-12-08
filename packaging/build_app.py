"""打包 macOS .app 为 Release 用的 zip（精简版直接压缩，完整版注入浏览器）。

PyInstaller 在 macOS 上产出 ``dist/dnf-helper.app``（onedir + BUNDLE）。
Release 需要 zip 形态（目录不能直接上传成 asset），且完整版要把 Chromium
预下载到 ``Contents/MacOS/browsers/``——入口 ``configure_bundled_browser()``
查的是 ``sys.executable`` 同目录，在 .app 里正是 MacOS/，因此天然适配。

用法：
  # 精简版
  uv run --no-sync python packaging/build_app.py --app dist/dnf-helper.app \
      --out release/dnf-helper-macos-arm64.zip
  # 完整版（额外注入浏览器）
  uv run --group qr python packaging/build_app.py --app dist/dnf-helper.app \
      --out release/dnf-helper-macos-arm64-full.zip --with-browser
"""

from __future__ import annotations

import argparse
import shutil
import zipfile
from pathlib import Path


def build(app: Path, out: Path, *, with_browser: bool) -> None:
    """把 .app 复制到 staging（可选注入浏览器）后打成 zip。"""
    if not app.is_dir() or app.suffix != ".app":
        raise ValueError(f"不是有效的 .app 目录：{app}")

    staging = out.parent / f".appstaging-{out.stem}"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    app_copy = staging / app.name
    shutil.copytree(app, app_copy)

    if with_browser:
        # 复用 build_full 的下载逻辑（官方源失败自动退镜像源）
        import build_full

        browsers = app_copy / "Contents" / "MacOS" / "browsers"
        build_full._download_chromium(browsers)

    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(app_copy.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(staging).as_posix())

    shutil.rmtree(staging)
    # ASCII only: 与 build_full.py 同理，避免 cp1252 控制台下 print 失败。
    print(f"macOS package built: {out} ({out.stat().st_size / 1024 / 1024:.1f} MB)")


def main() -> None:
    parser = argparse.ArgumentParser(description="打包 macOS .app 为 zip")
    parser.add_argument("--app", type=Path, required=True, help="PyInstaller 产出的 .app 目录")
    parser.add_argument("--out", type=Path, required=True, help="输出 zip 路径")
    parser.add_argument(
        "--with-browser", action="store_true", help="注入预下载的 Chromium（完整版）"
    )
    args = parser.parse_args()
    build(args.app.resolve(), args.out.resolve(), with_browser=args.with_browser)


if __name__ == "__main__":
    main()
