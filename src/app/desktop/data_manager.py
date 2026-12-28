"""桌面启动器的数据目录管理：自定义迁移、占用统计与重复/冗余清理。

默认数据目录由 ``app.paths.user_data_dir`` 决定（打包版 ``~/.dnf-helper/``，
Windows 为 ``%USERPROFILE%\\.dnf-helper\\``）。用户可在启动器「诊断 → 数据目录」
把整个目录迁到空间更充裕的盘：迁移通过 ``launcher-prefs.json`` 持久化
``data_dir``，启动器在最早阶段设置 ``DNF_USER_DATA_DIR``，主服务子进程同步继承。

清理只针对明确可再生的冗余项（旧热更新版本、嵌套重复数据、缓存、临时文件），
绝不删除当前生效的 active.json / 当前版本目录 / 数据库 / secret.key / 已同步活动。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.desktop.service import LAUNCHER_PREF_FILE
from app.paths import APP_DIR_NAME, user_data_dir

# 迁移时改写的偏好键；写在旧目录与新目录各一份，避免回退后丢失设置。
DATA_DIR_PREF_KEY = "data_dir"
_KEEP_VERSIONS = 2  # 当前版本 + 1 个回退版
_BROWSER_CACHE_NAMES = frozenset(
    {"Cache", "Code Cache", "GPUCache", "GraphiteDawnCache", "DawnCache", "Service Worker"}
)
_PROTECTED_TOP = frozenset(
    {"dnf_helper_local.db", "secret.key", "machine_id", "active.json", "launcher-prefs.json"}
)


def default_data_dir() -> Path:
    """未自定义时的系统默认数据目录。"""
    return Path.home() / APP_DIR_NAME


def pref_path(root: Path | None = None) -> Path:
    return (root or default_data_dir()) / LAUNCHER_PREF_FILE


def _read_prefs(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_prefs(path: Path, data: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8"
    )


def configured_data_dir() -> Path | None:
    """读取用户自定义的数据目录（未设置返回 None）。"""
    raw = _read_prefs(pref_path()).get(DATA_DIR_PREF_KEY)
    if isinstance(raw, str) and raw.strip():
        return Path(raw).expanduser().resolve()
    return None


def apply_data_dir_pref() -> Path:
    """启动器最早阶段调用：按偏好设置 DNF_USER_DATA_DIR，返回生效目录。"""
    custom = configured_data_dir()
    if custom is not None and custom.is_dir():
        current = os.environ.get("DNF_USER_DATA_DIR", "").strip()
        if not current:
            os.environ["DNF_USER_DATA_DIR"] = str(custom)
    return user_data_dir()


def format_bytes(size: int) -> str:
    """人类可读体积。"""
    value = float(max(0, size))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def dir_size(path: Path) -> int:
    """目录/文件总字节数；不可读时忽略单文件错误。"""
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    if path.is_dir():
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += (Path(root) / name).stat().st_size
                except OSError:
                    continue
    return total


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class CleanupItem:
    """一项可清理的冗余数据。"""

    key: str
    label: str
    paths: tuple[Path, ...]
    size: int
    detail: str = ""
    default_selected: bool = True


@dataclass(frozen=True)
class DataScan:
    """当前数据目录的占用与冗余检查结果。"""

    root: Path
    total: int
    entries: tuple[tuple[str, int], ...]  # 顶层条目 (名称, 字节数)，按大小降序
    issues: tuple[CleanupItem, ...] = field(default_factory=tuple)

    @property
    def wasted(self) -> int:
        return sum(item.size for item in self.issues)


def _active_version_dir(root: Path) -> tuple[int, str]:
    """返回 (当前生效版本号, 目录名)。"""
    try:
        active = json.loads((root / "app_update" / "active.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0, ""
    if not isinstance(active, dict):
        return 0, ""
    try:
        version = int(active.get("version", 0))
    except (TypeError, ValueError):
        version = 0
    name = str(active.get("dir") or (f"v{version}" if version else ""))
    return version, name


def scan_data_dir(root: Path | None = None) -> DataScan:
    """统计占用并找出重复/冗余项（只读，不删除任何东西）。"""
    root = (root or user_data_dir()).expanduser().resolve()
    entries: list[tuple[str, int]] = []
    if root.is_dir():
        for child in root.iterdir():
            if child.name.startswith(".") and child.name != ".nicegui":
                continue
            entries.append((child.name, dir_size(child)))
    entries.sort(key=lambda item: item[1], reverse=True)
    total = sum(size for _, size in entries)

    issues: list[CleanupItem] = []
    overlay = root / "app_update"

    # 1) 旧热更新版本目录：按数字版本保留最近两版（当前 + 1 个回退版）
    active_ver, active_dir = _active_version_dir(root)
    version_dirs: list[tuple[int, Path]] = []
    if overlay.is_dir():
        for child in overlay.iterdir():
            if child.is_dir() and child.name.startswith("v") and child.name[1:].isdigit():
                version_dirs.append((int(child.name[1:]), child))
    version_dirs.sort(reverse=True)
    keep = {active_dir}
    for _ver, path in version_dirs[:_KEEP_VERSIONS]:
        keep.add(path.name)
    stale_versions = [p for _v, p in version_dirs if p.name not in keep]
    if stale_versions:
        issues.append(
            CleanupItem(
                "old_versions",
                "旧热更新版本目录",
                tuple(stale_versions),
                sum(dir_size(p) for p in stale_versions),
                f"保留当前 v{active_ver} 与 1 个回退版，其余 {len(stale_versions)} 个可删",
            )
        )

    # 2) 嵌套重复数据目录（历史 bug 曾在 app_update/data 下生成数据库副本）
    nested = overlay / "data"
    if nested.is_dir():
        duplicates = [
            p for p in nested.iterdir()
            if p.name in ("dnf_helper_local.db", "secret.key", "machine_id")
        ]
        root_db = root / "dnf_helper_local.db"
        if duplicates or any(nested.iterdir()):
            # 若数据库内容与主库完全一致，明确标为重复副本
            is_copy = (
                (nested / "dnf_helper_local.db").is_file()
                and root_db.is_file()
                and _sha256(nested / "dnf_helper_local.db") == _sha256(root_db)
            )
            issues.append(
                CleanupItem(
                    "nested_data",
                    "嵌套重复数据目录",
                    (nested,),
                    dir_size(nested),
                    "app_update/data 与主目录重复"
                    + ("（已校验与主库相同）" if is_copy else "（含旧副本）"),
                )
            )

    # 3) NiceGUI 运行时缓存（可再生）
    nicegui_cache = overlay / ".nicegui"
    if nicegui_cache.is_dir():
        issues.append(
            CleanupItem(
                "nicegui_cache", "Web 界面缓存", (nicegui_cache,), dir_size(nicegui_cache),
                "前端运行缓存，重启后自动重建",
            )
        )

    # 4) 数据库备份文件
    backups = sorted(
        p for p in root.iterdir()
        if p.is_file() and ".bak" in p.name and p.name not in _PROTECTED_TOP
    ) if root.is_dir() else []
    if backups:
        issues.append(
            CleanupItem(
                "db_backups", "历史数据库备份", tuple(backups), sum(dir_size(p) for p in backups),
                f"{len(backups)} 个 .bak 文件，确认无需回滚后可删",
                default_selected=False,
            )
        )

    # 5) 残留临时文件
    temps: list[Path] = []
    for folder in (root, overlay):
        if folder.is_dir():
            temps.extend(
                p for p in folder.iterdir()
                if p.is_file()
                and (p.name.startswith(".playwright-runtime-") or p.name.endswith(".tmp"))
            )
    if temps:
        issues.append(
            CleanupItem(
                "temp_files", "下载残留临时文件", tuple(temps), sum(dir_size(p) for p in temps),
                "中断下载留下的临时包",
            )
        )

    # 6) 浏览器缓存子目录（保留 Cookie/登录态，仅清缓存）
    browser_cache = root / "browser-profile" / "Default"
    caches = [
        p for p in sorted(browser_cache.iterdir())
        if p.is_dir() and p.name in _BROWSER_CACHE_NAMES
    ] if browser_cache.is_dir() else []
    if caches:
        issues.append(
            CleanupItem(
                "browser_cache", "浏览器缓存", tuple(caches), sum(dir_size(p) for p in caches),
                "仅清缓存，不影响浏览器登录态",
            )
        )

    return DataScan(root=root, total=total, entries=tuple(entries), issues=tuple(issues))


def cleanup(keys: list[str] | set[str], root: Path | None = None) -> tuple[int, int]:
    """按 key 清理选中项；返回 (删除条目数, 释放字节数)。"""
    scan = scan_data_dir(root)
    removed, freed = 0, 0
    for item in scan.issues:
        if item.key not in keys:
            continue
        for path in item.paths:
            size = dir_size(path)
            try:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)
            except OSError:
                continue
            removed += 1
            freed += size
    return removed, freed


def migration_dest(target: Path) -> Path:
    """把用户选择的「存放位置」映射为专属数据子目录。

    选中的文件夹只作为父目录，数据统一放进其下的 ``.dnf-helper`` 子目录，
    避免复制过去的数据库、密钥、配置与目标文件夹里原有文件混在一起。
    若用户直接选中了名为 ``.dnf-helper`` 的目录，则直接把它当作数据目录。
    """
    resolved = target.expanduser().resolve()
    if resolved.name == APP_DIR_NAME:
        return resolved
    return resolved / APP_DIR_NAME


def migrate_data_dir(
    target: Path, *, on_progress: Callable[[str], None] | None = None
) -> tuple[bool, str]:
    """把当前数据目录复制到目标文件夹下新建的 ``.dnf-helper`` 子目录并切换偏好。

    ``target`` 是用户选择的存放位置（父目录），实际数据目录为
    ``target/.dnf-helper``；该子目录已存在且非空时拒绝迁移，避免覆盖/混合。
    旧目录保留以便回退/核查。调用方须先停止后台主服务，避免复制过程中数据被改写。
    """
    source = user_data_dir().expanduser().resolve()
    parent = target.expanduser().resolve()
    dest = migration_dest(parent)
    if parent == Path(parent.anchor):
        return False, "不能把系统根目录设为数据目录的存放位置"
    if source == dest:
        return False, "新目录与当前目录相同"
    if source in dest.parents:
        return False, "存放位置不能在当前数据目录内部（会导致递归复制）"
    if dest in source.parents:
        return False, "不能把父目录设为数据目录（会包含当前目录）"
    if dest.exists():
        if not dest.is_dir():
            return False, f"目标位置已存在同名文件：{dest}"
        if any(dest.iterdir()):
            return False, f"目标子目录已存在且非空：{dest}（请更换存放位置或先清理该目录）"

    def progress(text: str) -> None:
        if on_progress is not None:
            on_progress(text)

    try:
        os.makedirs(parent, exist_ok=True)
        probe = parent / ".write-test"
        probe.write_bytes(b"ok")
        probe.unlink()
    except OSError as exc:
        return False, f"目标文件夹不可写：{exc}"

    try:
        progress(f"正在创建数据子目录 {dest.name}…")
        if not dest.exists():
            dest.mkdir()
    except OSError as exc:
        return False, f"无法创建数据子目录 {dest}：{exc}"

    progress("正在复制数据文件…")
    try:
        copied = 0
        for child in sorted(source.iterdir()):
            if child.name.startswith(".playwright-runtime-") or child.name.endswith(".tmp"):
                continue
            dst = dest / child.name
            if child.is_dir():
                shutil.copytree(child, dst, dirs_exist_ok=True)
                copied += sum(1 for _ in dst.rglob("*") if _.is_file())
            elif child.is_file():
                shutil.copy2(child, dst)
                copied += 1
    except OSError as exc:
        return False, f"复制失败（旧目录未改动）：{exc}"

    # 校验关键文件完整性：数据库、密钥、热更新 active.json
    for name in ("dnf_helper_local.db", "secret.key", "app_update/active.json"):
        src_file, dst_file = source / name, dest / name
        if src_file.is_file():
            if not dst_file.is_file() or _sha256(src_file) != _sha256(dst_file):
                return False, f"校验失败：{name} 与新目录不一致（已保留旧目录）"

    progress("正在切换数据目录…")
    prefs = _read_prefs(pref_path(source))
    prefs[DATA_DIR_PREF_KEY] = str(dest)
    _write_prefs(pref_path(source), prefs)
    _write_prefs(pref_path(dest), prefs)
    os.environ["DNF_USER_DATA_DIR"] = str(dest)
    return True, (
        f"已迁移 {copied} 个文件到新建的数据目录 {dest}"
        "（旧目录已保留，确认无误后可在数据清理中删除）"
    )


def set_data_dir(target: Path) -> tuple[bool, str]:
    """只切换数据目录偏好，不复制旧数据（「修改目录」/ 重新指定数据目录）。

    与迁移一样，``target`` 是存放位置：实际数据目录为其下的 ``.dnf-helper``
    子目录（选中同名目录则直接使用）。新目录为空时会以全新数据启动（账号、
    登录态需重新配置）；若该子目录里已有数据则直接沿用。旧目录原样保留不动。
    调用方须先停止后台主服务，重启后生效。
    """
    source = user_data_dir().expanduser().resolve()
    parent = target.expanduser().resolve()
    dest = migration_dest(parent)
    if parent == Path(parent.anchor):
        return False, "不能把系统根目录设为数据目录的存放位置"
    if source == dest:
        return False, "新目录与当前目录相同"
    if source in dest.parents:
        return False, "存放位置不能在当前数据目录内部（请换一个文件夹）"
    if dest in source.parents:
        return False, "不能把父目录设为数据目录（会包含当前目录）"
    if dest.exists() and not dest.is_dir():
        return False, f"目标位置已存在同名文件：{dest}"
    try:
        os.makedirs(parent, exist_ok=True)
        probe = parent / ".write-test"
        probe.write_bytes(b"ok")
        probe.unlink()
        if not dest.exists():
            dest.mkdir()
    except OSError as exc:
        return False, f"目标文件夹不可写：{exc}"

    has_data = any(dest.iterdir())
    prefs = _read_prefs(pref_path(source))
    prefs[DATA_DIR_PREF_KEY] = str(dest)
    _write_prefs(pref_path(source), prefs)
    _write_prefs(pref_path(dest), prefs)
    os.environ["DNF_USER_DATA_DIR"] = str(dest)
    if has_data:
        return True, (
            f"已将数据目录修改为 {dest}（未复制旧数据，将沿用该目录里已有的数据；"
            "重启后生效）"
        )
    return True, (
        f"已将数据目录修改为新建的 {dest}（未复制旧数据：新目录为空，账号与登录态需重新配置；"
        "重启后生效）"
    )
