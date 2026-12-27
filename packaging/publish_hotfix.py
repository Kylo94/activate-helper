"""客户端热更新包发布工具（跨平台，替代服务端仓库的 client_publish.sh）。

把客户端仓库 `src/app` 下的 `.py` / 内置活动定义 `.json` 与 `pyproject.toml` 打包上传到
授权服务器 `data/client_app`，再调用服务端 `client-bundle-publish` 生成签名清单并递增
版本号（vN → vN+1）。Windows（Git Bash / PowerShell）、macOS、Linux 都用同一份 Python
实现，不依赖 BSD tar 参数与 bash 子 shell。

用法：
    uv run python packaging/publish_hotfix.py --dry-run   # 只列将打包的文件与更新内容
    uv run python packaging/publish_hotfix.py             # 上传 + 发布 + 校验

约定：
- 只有补丁版本（`X.Y.Z`，Z 非 0）走热更新；整包版本（`X.Y.0`）直接报错，提醒改走
  `git tag vX.Y.0 && git push origin vX.Y.0` 触发 GitHub Actions 打包与 Docker 镜像。
- 工作区必须干净（先提交推送再发布），保证线上热更新包与某个提交一一对应。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_APP = ROOT / "src" / "app"
DEFAULT_HOST = "root@kylols.top"
DEFAULT_REMOTE_DIR = "/opt/dnf-license-server"
REMOTE_TAR = "/tmp/dnf-client-bundle.tar"
INCLUDE_SUFFIXES = {".py", ".json"}


def read_version() -> str:
    """读取 pyproject.toml 中的唯一版本真源。"""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    if not match:
        raise SystemExit("无法从 pyproject.toml 读取 version")
    return match.group(1)


def _changelog_lines(version: str) -> list[str]:
    """提取 CHANGELOG 对应版本的条目行（保留条目顺序，去掉标题行）。"""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8", errors="replace")
    match = re.search(
        rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M
    )
    lines: list[str] = []
    if match:
        for line in match.group(1).splitlines():
            stripped = line.strip()
            if stripped.startswith("- "):
                lines.append(stripped[2:].strip())
            elif stripped and not stripped.startswith("#"):
                lines.append(stripped)
    return lines


def _clean_markdown(raw: str) -> str:
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", raw)
    return cleaned.replace("`", "").replace("**", "")


def release_notes(version: str) -> str:
    """从 CHANGELOG 对应版本提取一行简短更新内容（与服务端 client_publish.sh 一致）。"""
    lines = [_clean_markdown(line) for line in _changelog_lines(version)]
    body = "；".join(lines[:1]).strip()
    return body[:80] + ("…" if len(body) > 80 else "")


def release_notes_full(version: str) -> str:
    """完整更新说明（多行条目），写入 release_notes.txt 供更新历史与弹窗展示。"""
    lines = [
        cleaned
        for cleaned in (_clean_markdown(line).strip() for line in _changelog_lines(version))
        if cleaned
    ]
    return "\n".join(f"- {line}" for line in lines)[:4000]


def git_dirty_files() -> list[str]:
    """返回工作区未提交改动（发布前必须干净）。"""
    result = subprocess.run(
        [
            "git",
            "-c",
            f"safe.directory={ROOT.as_posix()}",
            "-C",
            str(ROOT),
            "status",
            "--porcelain",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise SystemExit(f"git status 失败：{result.stderr.strip()}")
    return [line for line in result.stdout.splitlines() if line.strip()]


def iter_sources() -> list[tuple[Path, str]]:
    """列出要进热更新包的 (源文件, 包内相对路径)，含 app/pyproject.toml。"""
    pairs: list[tuple[Path, str]] = []
    for src in sorted(SRC_APP.rglob("*")):
        if not src.is_file() or src.suffix not in INCLUDE_SUFFIXES:
            continue
        rel = src.relative_to(SRC_APP)
        if "__pycache__" in rel.parts or rel.name.startswith("._"):
            continue
        pairs.append((src, f"app/{rel.as_posix()}"))
    pairs.append((ROOT / "pyproject.toml", "app/pyproject.toml"))
    return pairs


def collect_files() -> list[str]:
    """收集要进热更新包的文件（相对包根的 posix 路径）。"""
    return [rel for _, rel in iter_sources()]


def stage_bundle(stage: Path, notes: str) -> list[str]:
    """把热更新内容复制到暂存目录，返回文件清单。"""
    pairs = iter_sources()
    for src, rel in pairs:
        dst = stage / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    (stage / "release_notes.txt").write_text(notes + "\n", encoding="utf-8")
    return [rel for _, rel in pairs]


def local_hashes(stage: Path, files: list[str]) -> dict[str, str]:
    return {
        rel: hashlib.sha256((stage / rel).read_bytes()).hexdigest() for rel in files
    }


def _run_git_free(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=300,
    )


def ssh(host: str, command: str) -> subprocess.CompletedProcess[str]:
    return _run_git_free(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", host, command]
    )


def scp(host: str, local: Path, remote: str) -> subprocess.CompletedProcess[str]:
    return _run_git_free(
        [
            "scp",
            "-q",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=15",
            str(local),
            f"{host}:{remote}",
        ]
    )


def _need(result: subprocess.CompletedProcess[str], what: str) -> str:
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise SystemExit(f"{what}失败：{detail}")
    return result.stdout


def publish(
    host: str, remote_dir: str, stage: Path, tar_path: Path, version: str
) -> str:
    """上传并发布，返回服务端输出。"""
    client_dir = f"{remote_dir}/data/client_app"
    _need(ssh(host, f"rm -rf {client_dir} && mkdir -p {client_dir}"), "清理远程旧目录")
    _need(scp(host, tar_path, REMOTE_TAR), "上传热更新包")
    out = _need(
        ssh(
            host,
            f"tar -C {remote_dir}/data/client_app -xf {REMOTE_TAR} && rm -f {REMOTE_TAR} "
            f"&& cd {remote_dir} && .venv/bin/python -m license_server.cli client-bundle-publish",
        ),
        "服务端发布热更新包",
    )
    if f"client {version}" not in out:
        raise SystemExit(f"服务端发布结果与本地版本不一致：{out.strip()}")
    return out


def verify(host: str, remote_dir: str, hashes: dict[str, str]) -> str:
    """拉取服务端清单，逐文件比对本地 sha256。"""
    out = _need(
        ssh(
            host,
            f"cd {remote_dir} && .venv/bin/python -m license_server.cli client-bundle-show",
        ),
        "读取服务端清单",
    )
    header, _, body = out.partition("\n")
    data = json.loads(body)
    files = {rel: meta["sha256"] for rel, meta in data["files"].items()}
    if files != hashes:
        bad = sorted(set(files) ^ set(hashes))[:5]
        shared = files.keys() & hashes.keys()
        mismatch = sorted(key for key in shared if files[key] != hashes[key])[:5]
        raise SystemExit(f"清单校验失败：文件集合差异 {bad}，内容不一致 {mismatch}")
    return header.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="发布客户端热更新包（补丁版本）")
    parser.add_argument("--dry-run", action="store_true", help="只检查与预览，不上传")
    parser.add_argument("--allow-dirty", action="store_true", help="允许工作区有未提交改动")
    parser.add_argument("--force", action="store_true", help="允许对整包版本（X.Y.0）发布热更新")
    parser.add_argument(
        "--host", default=DEFAULT_HOST, help=f"服务器 SSH 目标（默认 {DEFAULT_HOST}）"
    )
    parser.add_argument(
        "--remote-dir",
        default=DEFAULT_REMOTE_DIR,
        help=f"服务端部署目录（默认 {DEFAULT_REMOTE_DIR}）",
    )
    args = parser.parse_args(argv)

    version = read_version()
    notes = release_notes(version)
    full_notes = release_notes_full(version) or notes

    if version.endswith(".0") and not args.force:
        print(
            f"当前是整包版本 {version}（补丁位为 0），应走整包发布：\n"
            f"  git tag v{version} && git push origin v{version}\n"
            "如需把整包版本也作为热更新发布，加 --force。",
            file=sys.stderr,
        )
        return 2

    if not args.dry_run and not args.allow_dirty:
        dirty = git_dirty_files()
        if dirty:
            print("工作区有未提交改动，请先提交推送再发布：", file=sys.stderr)
            for line in dirty[:20]:
                print(f"  {line}", file=sys.stderr)
            return 1

    with tempfile.TemporaryDirectory(prefix="dnf-hotfix-") as tmp:
        tmp_path = Path(tmp)
        stage = tmp_path / "stage"
        stage.mkdir()
        staged = stage_bundle(stage, full_notes)
        hashes = local_hashes(stage, staged)
        tar_path = tmp_path / "bundle.tar"
        with tarfile.open(tar_path, "w") as tar:
            tar.add(stage / "app", arcname="app")
            tar.add(stage / "release_notes.txt", arcname="release_notes.txt")

        print(f"版本：{version}    文件数：{len(staged)}    更新内容：{notes or '（无）'}")
        if args.dry_run:
            print("（dry-run）将打包并发布以下文件：")
            for rel in staged:
                print(f"  {rel}")
            return 0

        out = publish(args.host, args.remote_dir, stage, tar_path, version)
        header = verify(args.host, args.remote_dir, hashes)
        print(out.strip())
        print(f"校验通过：{header}（{len(hashes)} 个文件 sha256 与本地一致）")
        print("客户端在启动器「更新」页点击「立即更新」并重启即可生效。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
