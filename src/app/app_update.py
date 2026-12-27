"""客户端热更新：从授权服务器拉取 app 源码覆盖包并安装到用户目录。

与活动包不同，客户端热更新对所有用户免费、无需 license；仅活动包
（``app.activities.remote``）需要付费授权。包完整性由 Ed25519 manifest 验签、
逐文件 sha256 校验保证，全部通过后才原子切换。安装完成后不会立即替换当前进程
内存里的模块，需重启客户端由 ``app_update_boot.install_overlay()`` 在启动最早
阶段加载；加载失败/文件损坏会自动回退到内置代码。只包含纯 Python 源码与内置
定义，exe/原生依赖/引导器变更仍须整包发版。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from app import license as license_mod
from app.config import Settings
from app.core.constants import APP_VERSION
from app.update_notes import clean_notes, short_notes
from app_update_boot import overlay_base_dir, valid_rel_path

__all__ = [
    "FULL_UPGRADE_MIN_VERSION",
    "FULL_UPGRADE_NOTICE",
    "SyncResult",
    "UpdateCheck",
    "UpdateHistory",
    "apply_payload",
    "boot_supported",
    "check_update",
    "fetch_history",
    "full_upgrade_required",
    "local_info",
    "local_version",
    "overlay_base_dir",
    "sync",
    "sync_on_start",
]


_ACTIVE_FILE = "active.json"
_BUNDLE_SCHEMA = 1

# 低于此内置版本的客户端存在无法靠热更新自愈的问题：
# 3.0.0 及更早版本的 app_update.check_update/sync 在请求 /api/v1/client-bundle
# 前会先做 license 前置校验，未激活时根本不请求已免费下发的客户端热更新包；
# v4.0.0 还包含 PyInstaller/spec/引导器兜底等内核级修复。遇到这类问题时
# 必须重新触发 GitHub Actions 打包、下载新客户端整包，不能继续诱导用户热更。
FULL_UPGRADE_MIN_VERSION = "4.0.0"
FULL_UPGRADE_NOTICE = (
    "热更新无法解决此问题，需要重新触发 GitHub 打包并下载新客户端整包（v4.0.0 及以上）"
)


def _version_tuple(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in str(text or "").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    # 尾部 0 不影响语义：5.0 == 5.0.0
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def _bundle_older_than_client(client_version: Any, current: str | None = None) -> bool:
    """热更新包针对的客户端版本是否低于当前运行的客户端。

    服务端可能残留旧版本（如 3.x）的热更新包：它的热更新序号可能比本地大，
    但若直接安装会让新版客户端降级回旧代码，必须拒绝。
    """
    candidate = _version_tuple(str(client_version or ""))
    baseline = _version_tuple(APP_VERSION if current is None else current)
    if not candidate or not baseline:
        return False
    return candidate < baseline


def full_upgrade_required(version: str | None = None) -> bool:
    """当前内置客户端是否低于热更新可自愈的最低整包版本。"""
    current = _version_tuple(APP_VERSION if version is None else version)
    minimum = _version_tuple(FULL_UPGRADE_MIN_VERSION)
    if not current:
        return True
    return current < minimum


@dataclass(frozen=True)
class SyncResult:
    ok: bool
    updated: bool = False
    version: int = 0
    files: int = 0
    client_version: str = ""
    reason: str = ""
    notes: str = ""


@dataclass(frozen=True)
class UpdateCheck:
    available: bool = False
    version: int = 0
    local_version: int = 0
    reason: str = ""
    notes: str = ""  # 单行短摘要（状态栏用）
    notes_full: str = ""  # 完整更新内容（弹窗展示用）
    full_upgrade: bool = False


@dataclass(frozen=True)
class UpdateHistory:
    """服务端热更新历史列表（新→旧）；失败时 reason 给出原因，不抛错。"""

    ok: bool
    entries: list[dict[str, Any]] = field(default_factory=list)
    reason: str = ""


def _read_active(base_dir: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((base_dir / _ACTIVE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def boot_supported() -> bool:
    """当前进程是否走启动引导器（热更新覆盖层能生效）。

    打包版始终由 ``packaging/entrypoint.py`` 搭载引导器；源码/Docker 必须经
    ``python -m boot_main`` 启动才会加载覆盖层。直接 ``python -m app.cli``
    开发运行时覆盖层不会被读取，因此不提示也不应自动检查客户端热更新。
    """
    if getattr(sys, "frozen", False):
        return True
    if "boot_main" in sys.modules:
        return True
    return bool(sys.argv) and Path(sys.argv[0]).stem == "boot_main"


_EMPTY_LOCAL_INFO: dict[str, Any] = {
    "version": 0,
    "client_version": "",
    "files": 0,
    "synced_at": "",
    "notes": "",
    "notes_full": "",
}


def local_info() -> dict[str, Any]:
    """当前已安装的热更新信息；未安装返回 version=0（附带更新说明供历史弹窗展示）。"""
    data = _read_active(overlay_base_dir())
    if not data:
        return dict(_EMPTY_LOCAL_INFO)
    raw_manifest = data.get("manifest")
    manifest: dict[str, Any] = raw_manifest if isinstance(raw_manifest, dict) else {}
    try:
        version = int(data.get("version", 0))
    except (TypeError, ValueError):
        version = 0
    client_version = str(data.get("client_version") or manifest.get("client_version") or "")
    if _bundle_older_than_client(client_version):
        # 旧客户端留下的降级覆盖包：既不再展示，也不作为本地版本参与比较。
        return dict(_EMPTY_LOCAL_INFO)
    return {
        "version": version if version > 0 else 0,
        "client_version": client_version,
        "files": len(manifest.get("files", {})) if isinstance(manifest.get("files"), dict) else 0,
        "synced_at": str(data.get("synced_at") or ""),
        "notes": str(manifest.get("notes") or ""),
        "notes_full": str(manifest.get("notes_full") or ""),
    }


def local_version() -> int:
    return int(local_info()["version"])


def status_text() -> str:
    """授权页展示用的一句话状态。"""
    info = local_info()
    if info["version"] > 0:
        cv = f" · 代码版本 {info['client_version']}" if info["client_version"] else ""
        return f"已安装热更新 v{info['version']}{cv}（当前运行版本 {APP_VERSION}）"
    return f"未安装热更新（当前运行版本 {APP_VERSION}）"


def _atomic_write(path: Path, raw: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)


def apply_payload(
    payload: dict[str, Any],
    *,
    base_dir: Path | None = None,
    public_key_b64: str | None = None,
) -> SyncResult:
    """校验并安装一个热更新响应；纯函数便于单测（不依赖网络/DB）。"""
    if not payload.get("updated"):
        return SyncResult(ok=True, updated=False, reason="已是最新版本")
    manifest = payload.get("manifest")
    signature = payload.get("signature", "")
    files = payload.get("files")
    if not isinstance(manifest, dict) or not isinstance(files, dict) or not signature:
        return SyncResult(ok=False, reason="热更新响应缺少 manifest/签名/文件")
    base = base_dir or overlay_base_dir()
    current = local_version() if base_dir is None else int(
        (_read_active(base) or {}).get("version", 0) or 0
    )
    try:
        new_version = int(manifest.get("version", 0))
        bootstrap = int(manifest.get("bootstrap", 0))
    except (TypeError, ValueError):
        return SyncResult(ok=False, reason="热更新版本号异常")
    if manifest.get("schema") != _BUNDLE_SCHEMA:
        return SyncResult(ok=False, reason=f"热更新包协议不兼容；{FULL_UPGRADE_NOTICE}")
    if bootstrap > _BUNDLE_SCHEMA:
        return SyncResult(ok=False, reason=f"该热更新需要新版引导器；{FULL_UPGRADE_NOTICE}")
    if new_version <= current:
        return SyncResult(ok=False, reason="热更新版本号异常，已拒绝更新")

    try:
        license_mod.verify_manifest_signature(
            manifest, signature, public_key_b64=public_key_b64
        )
    except ValueError as exc:
        return SyncResult(ok=False, reason=str(exc))

    client_version = str(manifest.get("client_version", ""))
    if _bundle_older_than_client(client_version):
        return SyncResult(
            ok=True,
            updated=False,
            version=current,
            client_version=client_version,
            reason=(
                f"服务端热更新针对 {client_version}，低于当前客户端 {APP_VERSION}，已忽略"
            ),
        )

    manifest_files = manifest.get("files")
    if not isinstance(manifest_files, dict) or "app/__init__.py" not in manifest_files:
        return SyncResult(ok=False, reason="热更新包缺少 app/__init__.py")

    verified: dict[str, bytes] = {}
    for rel, meta in manifest_files.items():
        if not isinstance(rel, str) or not valid_rel_path(rel):
            return SyncResult(ok=False, reason=f"热更新包含非法文件路径：{rel}")
        if not isinstance(meta, dict):
            return SyncResult(ok=False, reason=f"热更新元信息损坏：{rel}")
        content = files.get(rel)
        if not isinstance(content, str):
            return SyncResult(ok=False, reason=f"热更新缺少文件内容：{rel}")
        raw = content.encode("utf-8")
        if hashlib.sha256(raw).hexdigest() != meta.get("sha256"):
            return SyncResult(ok=False, reason=f"文件校验失败：{rel}")
        verified[rel] = raw
    if "app/__init__.py" not in verified:
        return SyncResult(ok=False, reason="热更新包缺少 app/__init__.py")

    base.mkdir(parents=True, exist_ok=True)
    target = base / f"v{new_version}"
    staging = base / f".v{new_version}.tmp"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    try:
        for rel, raw in verified.items():
            path = staging / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        staging.rename(target)
        active = {
            "version": new_version,
            "client_version": client_version,
            "dir": target.name,
            "manifest": manifest,
            "signature": signature,
            "synced_at": dt.datetime.now(dt.UTC).isoformat(),
        }
        _atomic_write(
            base / _ACTIVE_FILE,
            json.dumps(active, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        )
    except OSError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return SyncResult(ok=False, reason=f"写入热更新失败：{exc}")

    # 按**数字版本号**保留最近两版（当前 + 1 个回退版），其余清理；
    # 之前按目录名字符串排序会把 v21 排在 v8 前，导致旧版一直删不掉。
    def version_num(path: Path) -> int:
        try:
            return int(path.name[1:])
        except ValueError:
            return -1

    old_dirs = sorted(
        (
            p for p in base.iterdir()
            if p.is_dir() and p.name.startswith("v") and p.name[1:].isdigit()
        ),
        key=version_num,
    )
    for stale in old_dirs[:-2]:
        if stale.name != target.name:
            shutil.rmtree(stale, ignore_errors=True)
    return SyncResult(
        ok=True,
        updated=True,
        version=new_version,
        files=len(verified),
        client_version=client_version,
        notes=short_notes(payload.get("notes") or manifest.get("notes")),
    )


def _server_url(settings: Settings) -> str:
    """客户端热更新地址；未配置授权服务器时抛 ValueError。"""
    return license_mod._server_url(settings)


def check_update(
    settings: Settings, *, timeout: float | None = None
) -> UpdateCheck:
    """只读检查客户端热更新版本；免费开放，失败返回 available=False 并带出原因。"""
    local = local_version()
    needs_full = full_upgrade_required()
    try:
        url = _server_url(settings)
    except ValueError as exc:
        return UpdateCheck(reason=str(exc), local_version=local, full_upgrade=needs_full)
    try:
        resp = requests.get(
            f"{url}/api/v1/client-bundle",
            params={"version": local},
            timeout=timeout or settings.http_timeout,
        )
    except requests.RequestException as exc:
        return UpdateCheck(
            reason=f"连接授权服务器失败：{exc}",
            local_version=local,
            full_upgrade=needs_full,
        )
    if resp.status_code == 404:
        return UpdateCheck(
            reason="服务端尚未发布客户端热更新", local_version=local, full_upgrade=needs_full
        )
    if resp.status_code != 200:
        return UpdateCheck(
            reason=f"服务端返回 {resp.status_code}", local_version=local, full_upgrade=needs_full
        )
    try:
        data = resp.json()
    except ValueError:
        return UpdateCheck(
            reason="服务端响应不是合法 JSON", local_version=local, full_upgrade=needs_full
        )
    manifest = data.get("manifest") if isinstance(data.get("manifest"), dict) else {}
    if data.get("updated"):
        server_client = str(manifest.get("client_version", ""))
        if _bundle_older_than_client(server_client):
            return UpdateCheck(
                available=False,
                version=int(manifest.get("version", 0) or 0),
                local_version=local,
                reason=(
                    f"服务端热更新针对 {server_client}，低于当前客户端 {APP_VERSION}，已忽略"
                ),
                full_upgrade=needs_full,
            )
    if not data.get("updated"):
        reason = "已是最新版本"
        if needs_full:
            reason = f"客户端 {APP_VERSION} 需整包升级；{FULL_UPGRADE_NOTICE}"
        return UpdateCheck(reason=reason, local_version=local, full_upgrade=needs_full)
    raw_notes = manifest.get("notes_full") or data.get("notes") or manifest.get("notes")
    return UpdateCheck(
        available=True,
        version=int(manifest.get("version", 0)),
        local_version=local,
        reason="发现新版本",
        notes=short_notes(raw_notes),
        notes_full=clean_notes(raw_notes),
        full_upgrade=needs_full,
    )


def fetch_history(
    settings: Settings, *, timeout: float | None = None, limit: int = 100
) -> UpdateHistory:
    """只读拉取服务端热更新历史（新→旧）；免费接口，失败返回原因不抛错。"""
    try:
        url = _server_url(settings)
    except ValueError as exc:
        return UpdateHistory(ok=False, reason=str(exc))
    try:
        resp = requests.get(
            f"{url}/api/v1/client-bundle/history",
            params={"limit": limit},
            timeout=timeout or settings.http_timeout,
        )
    except requests.RequestException as exc:
        return UpdateHistory(ok=False, reason=f"连接授权服务器失败：{exc}")
    if resp.status_code == 404:
        return UpdateHistory(ok=False, reason="服务端暂不支持查询历史更新")
    if resp.status_code != 200:
        return UpdateHistory(ok=False, reason=f"服务端返回 {resp.status_code}")
    try:
        data = resp.json()
    except ValueError:
        return UpdateHistory(ok=False, reason="服务端响应不是合法 JSON")
    raw_items = data.get("items") if isinstance(data, dict) else None
    entries: list[dict[str, Any]] = []
    for raw in raw_items if isinstance(raw_items, list) else []:
        if not isinstance(raw, dict):
            continue
        try:
            version = int(raw.get("version") or 0)
        except (TypeError, ValueError):
            continue
        if version <= 0:
            continue
        try:
            files = int(raw.get("files") or 0)
        except (TypeError, ValueError):
            files = 0
        entries.append(
            {
                "version": version,
                "client_version": str(raw.get("client_version") or ""),
                "notes": str(raw.get("notes") or ""),
                "notes_full": str(raw.get("notes_full") or ""),
                "files": files,
                "published_at": str(raw.get("published_at") or ""),
            }
        )
    entries.sort(key=lambda item: int(item["version"]), reverse=True)
    return UpdateHistory(ok=True, entries=entries)


def sync(
    settings: Settings,
    *,
    timeout: float | None = None,
    public_key_b64: str | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> SyncResult:
    """拉取并安装客户端热更新；对所有用户免费，失败不改本地已激活版本。"""

    def progress(text: str) -> None:
        if on_progress is not None:
            on_progress(text)

    try:
        url = _server_url(settings)
    except ValueError as exc:
        return SyncResult(ok=False, reason=str(exc))
    version = local_version()
    progress(f"连接授权服务器（本地热更新 v{version}）…")
    try:
        resp = requests.get(
            f"{url}/api/v1/client-bundle",
            params={"version": version},
            timeout=timeout or settings.http_timeout,
        )
    except requests.RequestException as exc:
        return SyncResult(ok=False, reason=f"连接授权服务器失败：{exc}")
    if resp.status_code == 404:
        return SyncResult(
            ok=True, updated=False, version=version, reason="服务端尚未发布客户端热更新"
        )
    if resp.status_code != 200:
        detail = f"服务端返回 {resp.status_code}：{resp.text[:120]}"
        if full_upgrade_required():
            detail += f"；{FULL_UPGRADE_NOTICE}"
        return SyncResult(ok=False, reason=detail)
    try:
        payload = resp.json()
    except ValueError:
        return SyncResult(ok=False, reason="服务端响应不是合法 JSON")
    if not payload.get("updated"):
        progress("已是最新版本，无需更新")
        return SyncResult(ok=True, updated=False, version=version, reason="已是最新版本")
    progress("校验热更新包签名与文件完整性…")
    result = apply_payload(payload, public_key_b64=public_key_b64)
    if result.ok and result.updated:
        progress("热更新已写入，重启客户端后生效")
    return result


def sync_on_start(
    settings: Settings,
    *,
    timeout: float | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> SyncResult:
    """同步客户端热更新（免费开放）；保留别名供启动与 UI 调用。"""
    return sync(settings, timeout=timeout, on_progress=on_progress)
