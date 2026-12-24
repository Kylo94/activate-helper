"""客户端热更新：从授权服务器拉取 app 源码覆盖包并安装到用户目录。

与收费活动热更新同构：license 鉴权、Ed25519 验签、逐文件 sha256 校验、全部
通过后才原子切换。安装完成后不会立即替换当前进程内存里的模块，需重启客户端
由 ``app_update_boot.install_overlay()`` 在启动最早阶段加载；加载失败/文件损坏
会自动回退到内置代码。只包含纯 Python 源码与内置定义，exe/原生依赖/引导器
变更仍须整包发版。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from app import license as license_mod
from app.config import Settings
from app.core.constants import APP_VERSION
from app.machine_id import get_machine_id
from app_update_boot import overlay_base_dir, valid_rel_path

__all__ = [
    "SyncResult",
    "UpdateCheck",
    "apply_payload",
    "boot_supported",
    "check_update",
    "local_info",
    "local_version",
    "overlay_base_dir",
    "sync",
    "sync_on_start",
]


_ACTIVE_FILE = "active.json"
_BUNDLE_SCHEMA = 1


@dataclass(frozen=True)
class SyncResult:
    ok: bool
    updated: bool = False
    version: int = 0
    files: int = 0
    client_version: str = ""
    reason: str = ""


@dataclass(frozen=True)
class UpdateCheck:
    available: bool = False
    version: int = 0
    local_version: int = 0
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


def local_info() -> dict[str, Any]:
    """当前已安装的热更新信息；未安装返回 version=0。"""
    data = _read_active(overlay_base_dir())
    if not data:
        return {"version": 0, "client_version": "", "files": 0}
    raw_manifest = data.get("manifest")
    manifest: dict[str, Any] = raw_manifest if isinstance(raw_manifest, dict) else {}
    try:
        version = int(data.get("version", 0))
    except (TypeError, ValueError):
        version = 0
    return {
        "version": version if version > 0 else 0,
        "client_version": str(data.get("client_version") or manifest.get("client_version") or ""),
        "files": len(manifest.get("files", {})) if isinstance(manifest.get("files"), dict) else 0,
        "synced_at": str(data.get("synced_at") or ""),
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
        return SyncResult(ok=False, reason="热更新包协议不兼容，请更新客户端")
    if bootstrap > _BUNDLE_SCHEMA:
        return SyncResult(ok=False, reason="该热更新需要更新客户端整包后使用")
    if new_version <= current:
        return SyncResult(ok=False, reason="热更新版本号异常，已拒绝更新")

    try:
        license_mod.verify_manifest_signature(
            manifest, signature, public_key_b64=public_key_b64
        )
    except ValueError as exc:
        return SyncResult(ok=False, reason=str(exc))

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
        client_version = str(manifest.get("client_version", ""))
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

    # 保留最近两版目录，其余清理；active.json 已指向新版本。
    old_dirs = sorted(
        (p for p in base.iterdir() if p.is_dir() and p.name.startswith("v")),
        key=lambda p: p.name,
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
    )


def _server_license(
    settings: Settings, qq: str, *, machine_id: str | None = None,
    public_key_b64: str | None = None,
) -> tuple[str, str, str] | None:
    """返回 (server_url, token, mid)；授权不可用/解密失败返回 None。"""
    try:
        url = license_mod._server_url(settings)
    except ValueError:
        return None
    mid = machine_id or get_machine_id()
    status = license_mod.license_status(
        qq, settings, machine_id=mid, public_key_b64=public_key_b64
    )
    if not status.valid:
        return None
    row = license_mod.load_license(qq, settings)
    if row is None:
        return None
    try:
        from app.security import decrypt_secret

        token = decrypt_secret(row.token_enc, settings.secret_key)
    except Exception:  # noqa: BLE001
        return None
    return url, token, mid


def check_update(
    settings: Settings, *, timeout: float | None = None
) -> UpdateCheck:
    """只读检查客户端热更新版本；任何失败静默返回 available=False。"""
    from app.accounts import list_accounts
    from app.http.tencent import qq_plain

    local = local_version()
    try:
        url = license_mod._server_url(settings)
    except ValueError as exc:
        return UpdateCheck(reason=str(exc), local_version=local)
    for account in list_accounts():
        qq = qq_plain(account.uin)
        creds = _server_license(settings, qq)
        if creds is None:
            continue
        _, token, mid = creds
        try:
            resp = requests.get(
                f"{url}/api/v1/client-bundle",
                params={"version": local},
                headers={"X-License": token, "X-QQ": qq, "X-Machine-Id": mid},
                timeout=timeout or settings.http_timeout,
            )
        except requests.RequestException as exc:
            return UpdateCheck(reason=f"连接授权服务器失败：{exc}", local_version=local)
        if resp.status_code == 404:
            return UpdateCheck(reason="服务端尚未发布客户端热更新", local_version=local)
        if resp.status_code != 200:
            return UpdateCheck(reason=f"服务端返回 {resp.status_code}", local_version=local)
        try:
            data = resp.json()
        except ValueError:
            return UpdateCheck(reason="服务端响应不是合法 JSON", local_version=local)
        if not data.get("updated"):
            return UpdateCheck(reason="已是最新版本", local_version=local)
        manifest = data.get("manifest") if isinstance(data.get("manifest"), dict) else {}
        return UpdateCheck(
            available=True,
            version=int(manifest.get("version", 0)),
            local_version=local,
            reason="发现新版本",
        )
    return UpdateCheck(reason="无已激活账号", local_version=local)


def sync(
    settings: Settings,
    qq: str,
    *,
    machine_id: str | None = None,
    timeout: float | None = None,
    public_key_b64: str | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> SyncResult:
    """拉取并安装客户端热更新；失败不改本地已激活版本。"""

    def progress(text: str) -> None:
        if on_progress is not None:
            on_progress(text)

    progress("校验本机授权…")
    creds = _server_license(
        settings, qq, machine_id=machine_id, public_key_b64=public_key_b64
    )
    if creds is None:
        return SyncResult(ok=False, reason="未获得拉取授权")
    url, token, mid = creds
    version = local_version()
    progress(f"连接授权服务器（本地热更新 v{version}）…")
    try:
        resp = requests.get(
            f"{url}/api/v1/client-bundle",
            params={"version": version},
            headers={"X-License": token, "X-QQ": qq, "X-Machine-Id": mid},
            timeout=timeout or settings.http_timeout,
        )
    except requests.RequestException as exc:
        return SyncResult(ok=False, reason=f"连接授权服务器失败：{exc}")
    if resp.status_code == 404:
        return SyncResult(
            ok=True, updated=False, version=version, reason="服务端尚未发布客户端热更新"
        )
    if resp.status_code in (401, 403):
        return SyncResult(
            ok=False, reason=f"服务端拒绝拉取（{resp.status_code}）：{resp.text[:120]}"
        )
    if resp.status_code != 200:
        return SyncResult(ok=False, reason=f"服务端返回 {resp.status_code}：{resp.text[:120]}")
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
    """遍历已保存 license 的账号，取第一个可用的同步一次。"""
    from app.accounts import list_accounts
    from app.http.tencent import qq_plain

    try:
        license_mod._server_url(settings)
    except ValueError:
        return SyncResult(ok=False, reason="未配置授权服务器")
    failures: list[str] = []
    for account in list_accounts():
        qq = qq_plain(account.uin)
        if license_mod.load_license(qq, settings) is None:
            continue
        result = sync(settings, qq, timeout=timeout, on_progress=on_progress)
        if result.ok:
            return result
        failures.append(f"QQ {qq}：{result.reason}")
    if failures:
        return SyncResult(ok=False, reason="；".join(failures))
    return SyncResult(ok=False, reason="无已激活账号")
