"""收费活动热更新：带 license 拉取活动包、验签、原子写缓存、注册。

授权语义（决策 4）：license 管「拉取权」不管「使用权」。本模块只在同步时
校验 license；已写入 paid_activities/ 的活动不因 license 过期/吊销而删除，
是否可运行由活动自身时间窗（start_time/end_time）决定。

安全：manifest 用内置 Ed25519 公钥验签，逐文件比对 sha256；任一失败即
中止本轮，不写任何文件（避免半更新）。文件先写 .tmp 再原子 rename。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import importlib.util
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from app import license as license_mod
from app.activities import config_loader, registry
from app.config import Settings
from app.machine_id import get_machine_id
from app.paths import default_paid_dir

__all__ = [
    "SyncResult",
    "UpdateCheck",
    "cache_dir",
    "check_update",
    "local_version",
    "register_cached_activities",
    "sync",
]

_FILENAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\.(?:json|py)")
_META_NAME = "paid_meta.json"


@dataclass(frozen=True)
class SyncResult:
    """一次同步的结果；ok=False 时 reason 给出可展示的原因。"""

    ok: bool
    updated: bool = False
    version: int = 0
    files: int = 0
    reason: str = ""
    removed: int = 0  # 新包中已不存在、从本地缓存清理掉的过期活动
    notes: str = ""  # 简短更新内容


@dataclass(frozen=True)
class UpdateCheck:
    """只读检查结果：云端活动包是否有新版本，不下载、不写盘。

    ``available=False`` 覆盖「已是最新」「无 license」「网络失败」等所有情况；
    ``reason`` 仅用于日志，不直接打扰用户，避免免费用户被授权提示骚扰。
    """

    available: bool = False
    version: int = 0  # 云端版本
    local_version: int = 0
    reason: str = ""
    notes: str = ""  # 简短更新内容


def cache_dir(settings: Settings | None = None) -> Path:
    """收费活动缓存目录（可写、独立）。"""
    return default_paid_dir()


def _meta_path(settings: Settings | None = None) -> Path:
    return cache_dir(settings) / _META_NAME


def local_version(settings: Settings | None = None) -> int:
    """本地已同步版本；无 meta 或损坏返回 0（等价从未同步）。"""
    path = _meta_path(settings)
    if not path.is_file():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        value = data.get("version", 0)
        return value if isinstance(value, int) and value >= 0 else 0
    except (OSError, ValueError):
        return 0


def _load_cached_configs() -> list[dict[str, Any]]:
    """读取缓存目录里的活动 JSON，按配置规则校验；坏文件跳过。"""
    directory = cache_dir()
    if not directory.exists():
        return []
    result: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json")):
        if path.name == _META_NAME or not _FILENAME_RE.fullmatch(path.name):
            continue
        try:
            config = config_loader.parse_config_text(
                path.read_text(encoding="utf-8"), path.name
            )
        except (OSError, ValueError):
            continue
        result.append(config)
    return result


def register_cached_activities() -> int:
    """把已缓存的收费/修复活动注册进 registry；返回新注册的数量。

    用于启动时恢复缓存（license 未激活也要注册——使用权与拉取权分离）。
    先卸载旧 paid，再按时间窗映射注册，最后动态导入 Python 插件。
    同 code 一律覆盖内置：这是「原有活动 bug 通过拉取修复」的实现路径，
    JSON 包与 .py 插件冲突时插件后加载、优先生效。
    """
    registry._ensure_builtin_loaded()
    registry.unregister_paid()

    count = 0
    for config in _load_cached_configs():
        code = str(config.get("code", ""))
        if not code:
            continue
        # 时间窗边界写到类属性，让 runner 的窗口判定与卡片状态识别"活动结束"。
        start, end = _window_bounds(config)
        attrs: dict[str, Any] = {
            "code": code,
            "name": str(config.get("name", "")),
            "description": str(config.get("description", "")),
            "homepage": str(config.get("url", "")),
            "tier": str(config.get("tier", "paid")),
            "one_time": bool(config.get("one_time")),
            "manual_notes": str(config.get("manual_notes") or ""),
            "start_time": start,
            "end_time": end,
            "unavailable_reason": str(config.get("unavailable_reason") or ""),
            "config": config,
        }
        from app.activities.configured_http import ConfiguredHttpActivity
        from app.activities.configured_ide import ConfiguredIdeActivity

        parent = ConfiguredHttpActivity if config.get("engine") == "http" else ConfiguredIdeActivity
        try:
            registry.register_paid(type(f"Paid{code}", (parent,), attrs), replace=True)
            count += 1
        except ValueError:
            continue
    count += _load_cached_plugins()
    return count


def _load_cached_plugins() -> int:
    """动态导入缓存目录里的 .py 插件；插件通过 plugin_api 自行注册。

    单个插件失败（语法错、缺依赖）只跳过它，不影响其他活动与启动流程。
    模块名带内容 hash，重复同步时重新执行并覆盖同 code 的旧版本。
    """
    directory = cache_dir()
    if not directory.exists():
        return 0
    before = registry.paid_codes()
    for path in sorted(directory.glob("*.py")):
        if not _FILENAME_RE.fullmatch(path.name):
            continue
        module_name = ""
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()[:8]
            module_name = f"dnf_paid_{path.stem}_{digest}"
            spec = importlib.util.spec_from_file_location(module_name, path)
            if spec is None or spec.loader is None:
                continue
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
        except Exception:  # noqa: BLE001 - 插件故障不能拖垮客户端
            if module_name:
                sys.modules.pop(module_name, None)
            continue
    return len(registry.paid_codes() - before)


def _window_bounds(config: dict[str, Any]) -> tuple[str, str]:
    """从 time_windows 取最早 start 与最晚 end；无窗口返回空串（长期有效）。"""
    windows = config.get("time_windows")
    if not isinstance(windows, list) or not windows:
        return "", ""
    starts = [str(w["start"]) for w in windows if isinstance(w, dict) and w.get("start")]
    ends = [str(w["end"]) for w in windows if isinstance(w, dict) and w.get("end")]
    return (min(starts) if starts else ""), (max(ends) if ends else "")


def _atomic_write(path: Path, raw: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(raw)
    tmp.replace(path)


def check_update(settings: Settings, *, timeout: float | None = None) -> UpdateCheck:
    """只读检查云端活动包是否有新版本：不下载、不验签、不写盘。

    复用与 sync_on_start 相同的取凭证策略（遍历账号取第一份本地 license）。
    任何失败（无 license / 未配置服务器 / 网络 / 403）都静默返回
    ``available=False``，由 reason 记录原因供日志使用，绝不打扰免费用户。
    """
    from app.accounts import list_accounts
    from app.http.tencent import qq_plain

    local = local_version(settings)
    try:
        url = license_mod._server_url(settings)
    except ValueError as exc:
        return UpdateCheck(reason=str(exc), local_version=local)

    for account in list_accounts():
        qq = qq_plain(account.uin)
        row = license_mod.load_license(qq, settings)
        if row is None:
            continue
        # 本地离线验签：失效的 license 不发起网络请求
        if not license_mod.license_status(qq, settings).valid:
            continue
        try:
            from app.security import decrypt_secret

            token = decrypt_secret(row.token_enc, settings.secret_key)
        except Exception:  # noqa: BLE001 - 解密失败视为无授权
            continue
        try:
            resp = requests.get(
                f"{url}/api/v1/bundle",
                params={"version": local},
                headers={
                    "X-License": token,
                    "X-QQ": qq,
                    "X-Machine-Id": get_machine_id(),
                },
                timeout=timeout or settings.http_timeout,
            )
        except requests.RequestException as exc:
            return UpdateCheck(reason=f"连接授权服务器失败：{exc}", local_version=local)
        if resp.status_code != 200:
            return UpdateCheck(reason=f"服务端返回 {resp.status_code}", local_version=local)
        try:
            payload = resp.json()
        except ValueError:
            return UpdateCheck(reason="服务端响应不是合法 JSON", local_version=local)
        if not payload.get("updated"):
            return UpdateCheck(reason="已是最新版本", local_version=local)
        manifest = payload.get("manifest")
        cloud_version = manifest.get("version", 0) if isinstance(manifest, dict) else 0
        from app.update_notes import short_notes

        raw_notes = payload.get("notes") or (
            manifest.get("notes") if isinstance(manifest, dict) else ""
        )
        return UpdateCheck(
            available=True, version=int(cloud_version), local_version=local,
            reason="发现新版本",
            notes=short_notes(raw_notes),
        )
    return UpdateCheck(reason="无已激活账号", local_version=local)


def sync_on_start(
    settings: Settings,
    *,
    timeout: float | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> SyncResult:
    """启动自动同步：遍历已保存 license 的账号，取第一个有效者同步一次。

    没有任何 license、服务器未配置、网络失败都静默降级（返回 ok=False），
    不影响免费用户启动；已缓存活动始终按活动自身时间窗运行。
    ``on_progress`` 可选，用于 UI 手动同步时回传进度阶段。
    """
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
        # 有 license 但拉取失败：把真实原因透传出去。此前这里直接 continue，
        # 全部失败后统一报「无已激活账号」，把「license 已被替换」「服务端拒绝」
        # 等真正需要用户处理的原因吞掉，已激活用户会被误导成未激活。
        failures.append(f"QQ {qq}：{result.reason}")
    if failures:
        return SyncResult(ok=False, reason="；".join(failures))
    return SyncResult(ok=False, reason="无已激活账号")


def sync(settings: Settings, qq: str, *, machine_id: str | None = None,
         timeout: float | None = None,
         public_key_b64: str | None = None,
         on_progress: Callable[[str], None] | None = None) -> SyncResult:
    """从授权服务器拉取活动包并写入本地缓存。

    失败（无 license / 过期 / 网络错 / 验签失败）只返回 reason，不改本地文件；
    已缓存活动继续可用。``on_progress`` 用于把各阶段反馈给 CLI/UI。
    """

    def progress(text: str) -> None:
        if on_progress is not None:
            on_progress(text)

    progress("校验本机授权…")
    try:
        url = license_mod._server_url(settings)
    except ValueError as exc:
        return SyncResult(ok=False, reason=str(exc))

    mid = machine_id or get_machine_id()
    status = license_mod.license_status(
        qq, settings, machine_id=mid, public_key_b64=public_key_b64
    )
    if not status.valid:
        return SyncResult(ok=False, reason=f"未获得拉取授权：{status.reason}")

    progress("读取授权凭证…")
    from app.security import decrypt_secret

    row = license_mod.load_license(qq, settings)
    if row is None:
        return SyncResult(ok=False, reason="未找到 license")
    try:
        token = decrypt_secret(row.token_enc, settings.secret_key)
    except Exception as exc:  # noqa: BLE001 - 解密失败视为无授权
        return SyncResult(ok=False, reason=f"license 读取失败：{exc}")

    version = local_version(settings)
    progress(f"连接授权服务器（本地版本 v{version}）…")
    try:
        resp = requests.get(
            f"{url}/api/v1/bundle",
            params={"version": version},
            headers={
                "X-License": token,
                "X-QQ": qq,
                "X-Machine-Id": mid,
            },
            timeout=timeout or settings.http_timeout,
        )
    except requests.RequestException as exc:
        return SyncResult(ok=False, reason=f"连接授权服务器失败：{exc}")

    if resp.status_code in (401, 403):
        detail = resp.text[:120]
        return SyncResult(ok=False, reason=f"服务端拒绝拉取（{resp.status_code}）：{detail}")
    if resp.status_code != 200:
        return SyncResult(ok=False, reason=f"服务端返回 {resp.status_code}：{resp.text[:120]}")
    try:
        payload = resp.json()
    except ValueError:
        return SyncResult(ok=False, reason="服务端响应不是合法 JSON")

    if not payload.get("updated"):
        progress("已是最新版本，无需更新")
        return SyncResult(ok=True, updated=False, version=version, reason="已是最新版本")

    progress("校验活动包签名…")
    manifest = payload.get("manifest")
    signature = payload.get("signature", "")
    files = payload.get("files")
    if not isinstance(manifest, dict) or not isinstance(files, dict) or not signature:
        return SyncResult(ok=False, reason="活动包响应缺少 manifest/签名/文件")

    try:
        license_mod.verify_manifest_signature(manifest, signature, public_key_b64=public_key_b64)
    except ValueError as exc:
        return SyncResult(ok=False, reason=str(exc))

    new_version = manifest.get("version", 0)
    if not isinstance(new_version, int) or new_version <= version:
        return SyncResult(ok=False, reason="活动包版本号异常，已拒绝更新")

    # 全部文件先校验通过再落盘，避免半更新。
    progress(f"校验 {len(files)} 个活动文件完整性…")
    verified: dict[str, bytes] = {}
    for name, meta in manifest.get("files", {}).items():
        if not isinstance(name, str) or not _FILENAME_RE.fullmatch(name):
            return SyncResult(ok=False, reason=f"活动包含非法文件名：{name}")
        if not isinstance(meta, dict):
            return SyncResult(ok=False, reason=f"活动包文件元信息损坏：{name}")
        content = files.get(name)
        if not isinstance(content, str):
            return SyncResult(ok=False, reason=f"活动包缺少文件内容：{name}")
        raw = content.encode("utf-8")
        if hashlib.sha256(raw).hexdigest() != meta.get("sha256"):
            return SyncResult(ok=False, reason=f"文件校验失败：{name}")
        verified[name] = raw

    directory = cache_dir(settings)
    directory.mkdir(parents=True, exist_ok=True)
    progress(f"写入 {len(verified)} 个活动文件…")
    for name, raw in verified.items():
        _atomic_write(directory / name, raw)

    # 服务端发布时已排除过期活动；本地旧包里不再下发的文件必须同步清掉，
    # 否则用户端仍会注册并展示这些活动。
    progress("清理已过期活动缓存…")
    removed = 0
    for path in sorted(directory.iterdir()):
        if path.is_file() and _FILENAME_RE.fullmatch(path.name) and path.name not in verified:
            path.unlink(missing_ok=True)
            removed += 1

    from app.update_notes import short_notes

    notes = short_notes(payload.get("notes") or manifest.get("notes"))
    meta_payload = {
        "version": new_version,
        "synced_at": dt.datetime.now(dt.UTC).isoformat(),
        "qq": qq,
        "notes": notes,
        "files": {
            name: {
                "sha256": hashlib.sha256(raw).hexdigest(),
                "tier": manifest["files"][name].get("tier", "paid"),
            }
            for name, raw in verified.items()
        },
    }
    _atomic_write(
        _meta_path(settings),
        json.dumps(meta_payload, ensure_ascii=False, indent=2).encode("utf-8"),
    )
    progress("注册已同步活动…")
    register_cached_activities()
    return SyncResult(
        ok=True, updated=True, version=new_version, files=len(verified), removed=removed,
        notes=notes,
    )
