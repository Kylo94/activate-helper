"""构建「完整版」压缩包：单文件 exe + 预下载的 Chromium 内核。

精简版只有 exe（浏览器按需下载）；完整版把浏览器一起打进 zip，解决
终端用户对命令行下载浏览器的抵触。用户解压后 exe 与 browsers/ 同目录，
入口的 configure_bundled_browser() 会自动把 PLAYWRIGHT_BROWSERS_PATH 指向它。

CI 里调用示例：
  uv run --group qr python packaging/build_full.py \
    --exe dist/dnf-helper.exe \
    --out release/dnf-helper-windows-x64-full.zip
"""

from __future__ import annotations

import argparse
import os
import subprocess
import zipfile
from pathlib import Path


def _driver() -> tuple[Path, Path]:
    import playwright

    driver = Path(playwright.__file__).resolve().parent / "driver"
    # Windows 的 node 可执行文件带 .exe 后缀，Linux/macOS 无后缀。
    # 写死 "node" 会在 Windows 上误判为「驱动不完整」（实际只是文件名不同）。
    node_name = "node.exe" if os.name == "nt" else "node"
    node, cli = driver / node_name, driver / "package" / "cli.js"
    if not node.is_file() or not cli.is_file():
        raise RuntimeError(
            f"Playwright 驱动不完整，无法预下载浏览器（node={node}, cli={cli}）"
        )
    return node, cli


def _download_chromium(target: Path) -> None:
    """把 Chromium 下载到 target 目录（Playwright 标准布局）。"""
    target.mkdir(parents=True, exist_ok=True)
    node, cli = _driver()
    env = os.environ.copy()
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(target)
    for host in (None, "https://npmmirror.com/mirrors/playwright"):
        attempt_env = env.copy()
        if host:
            attempt_env["PLAYWRIGHT_DOWNLOAD_HOST"] = host
        result = subprocess.run(
            [str(node), str(cli), "install", "chromium"],
            check=False,
            capture_output=True,
            text=True,
            env=attempt_env,
            timeout=900,
        )
        if result.returncode == 0:
            return
    raise RuntimeError("Chromium 预下载失败（官方源与镜像源均失败）")


def build(exe: Path, out: Path) -> None:
    """构建完整版 zip。"""
    if not exe.is_file():
        raise FileNotFoundError(f"找不到 exe：{exe}")
    staging = out.parent / f".full-{out.stem}"
    if staging.exists():
        import shutil

        shutil.rmtree(staging)
    browsers = staging / "browsers"
    _download_chromium(browsers)

    out.parent.mkdir(parents=True, exist_ok=True)
    exe_target = staging / exe.name
    exe_target.write_bytes(exe.read_bytes())
    (staging / "使用说明.txt").write_text(
        "1. 解压到任意目录（路径不要含中文或空格）\n"
        f"2. 双击 {exe.name} 打开设置面板\n"
        "3. 本包已内置浏览器内核，无需额外下载\n"
        "4. 数据保存在用户目录 ~/.dnf-helper/（Windows 为 %USERPROFILE%\\.dnf-helper）\n",
        encoding="utf-8",
    )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.write(exe_target, exe.name)
        archive.write(staging / "使用说明.txt", "使用说明.txt")
        for path in sorted(browsers.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(staging).as_posix())

    import shutil

    shutil.rmtree(staging)
    # ASCII only: Windows runner 的 stdout 可能是 cp1252，中文 print 会抛
    # UnicodeEncodeError（即使 zip 已生成也会让整个 step 失败）。
    print(f"Full package built: {out} ({out.stat().st_size / 1024 / 1024:.1f} MB)")


def main() -> None:
    parser = argparse.ArgumentParser(description="构建带浏览器的完整版 zip")
    parser.add_argument("--exe", type=Path, required=True, help="精简版 exe 路径")
    parser.add_argument("--out", type=Path, required=True, help="输出 zip 路径")
    args = parser.parse_args()
    build(args.exe.resolve(), args.out.resolve())


if __name__ == "__main__":
    main()
