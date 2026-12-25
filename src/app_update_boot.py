"""客户端热更新引导器：在任何 app 模块导入前挂载覆盖层。

打包版把 app 代码冻结在 PyInstaller 归档里，热更新无法直接替换 exe 内的模块。
本模块在入口最早阶段读取用户目录下的热更新包（``~/.dnf-helper/app_update``），
验签 + 逐文件 sha256 校验通过后，把这份目录作为 ``app`` 包的优先来源挂到
``sys.meta_path`` 最前面；覆盖层缺失/损坏时静默回退到内置代码。

这里只依赖标准库（验签时再用 cryptography），且**不导入 app 包**，否则会
先把内置 app 装进 sys.modules 导致覆盖层失效。引导器本身随 exe 冻结，不能
通过热更新修改——需要改引导逻辑时仍须整包发版。
"""

from __future__ import annotations

import hashlib
import importlib.abc
import importlib.machinery
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

# 覆盖包协议版本；manifest.bootstrap 大于它说明该包需要新版引导器，拒绝加载。
BUNDLE_SCHEMA = 1
_ALLOWED_SUFFIXES = {".py", ".json", ".toml"}
APP_DIR_NAME = ".dnf-helper"

# 与 app/license.py 的 DEFAULT_PUBLIC_KEY_B64 保持一致（测试会断言相等）。
DEFAULT_PUBLIC_KEY_B64 = (
    "MCowBQYDK2VwAyEAgyZo68cvmonUjGn9dbugtsA5C74hoN2rKOs9N3lzW28"
)

_installed_finder: _OverlayFinder | None = None


def user_data_base() -> Path:
    """与 app.paths.user_data_dir 同口径，但不导入 app。"""
    override = os.environ.get("DNF_USER_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path.home() / ".dnf-helper"
    # src/app_update_boot.py -> parents[1] 为项目根
    return Path(__file__).resolve().parents[1] / "data"


def apply_data_dir_pref() -> Path | None:
    """在挂载覆盖层前读取用户自定义数据目录（仅用标准库，不导入 app）。

    迁移后的 ``launcher-prefs.json`` 存在默认目录下，记录新的 ``data_dir``；
    这里提前设置 ``DNF_USER_DATA_DIR``，保证热更新覆盖层、数据库、密钥与
    启动器都指向同一个新目录。返回自定义目录或 None。
    """
    if os.environ.get("DNF_USER_DATA_DIR", "").strip():
        return None
    default_root = Path.home() / APP_DIR_NAME
    try:
        prefs = json.loads((default_root / "launcher-prefs.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(prefs, dict):
        return None
    raw = prefs.get("data_dir")
    if not isinstance(raw, str) or not raw.strip():
        return None
    target = Path(raw).expanduser().resolve()
    if not target.is_dir():
        return None
    os.environ["DNF_USER_DATA_DIR"] = str(target)
    return target


def overlay_base_dir() -> Path:
    override = os.environ.get("DNF_APP_UPDATE_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return user_data_base() / "app_update"


def _b64url_decode(text: str) -> bytes:
    import base64

    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _canonical_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def verify_signature(
    manifest: dict[str, Any], signature: str, *, public_key_b64: str | None = None
) -> None:
    """校验 manifest 的 Ed25519 签名；失败抛 ValueError。"""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    b64 = public_key_b64 or DEFAULT_PUBLIC_KEY_B64
    try:
        der = _b64url_decode(b64)
        key = serialization.load_der_public_key(der)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("内置更新公钥格式错误") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("内置更新公钥不是 Ed25519")
    try:
        key.verify(_b64url_decode(signature), _canonical_bytes(manifest))
    except InvalidSignature as exc:
        raise ValueError("热更新包签名无效") from exc


def valid_rel_path(rel: str) -> bool:
    """只允许 app/ 下的文本源码路径，拒绝路径穿越与二进制。"""
    if not rel or rel.startswith("/") or "\\" in rel:
        return False
    parts = rel.split("/")
    if parts[0] != "app" or any(p in ("", ".", "..", "__pycache__") for p in parts):
        return False
    return Path(rel).suffix in _ALLOWED_SUFFIXES


def verify_overlay_dir(
    root: Path,
    manifest: dict[str, Any],
    signature: str,
    *,
    public_key_b64: str | None = None,
) -> bool:
    """验签 + 协议版本 + 逐文件 sha256；任何一项失败返回 False。"""
    try:
        verify_signature(manifest, signature, public_key_b64=public_key_b64)
    except ValueError:
        return False
    if manifest.get("schema") != BUNDLE_SCHEMA:
        return False
    try:
        bootstrap = int(manifest.get("bootstrap", 0))
        version = int(manifest.get("version", 0))
    except (TypeError, ValueError):
        return False
    if bootstrap < 1 or bootstrap > BUNDLE_SCHEMA or version <= 0:
        return False
    files = manifest.get("files")
    if not isinstance(files, dict) or "app/__init__.py" not in files:
        return False
    for rel, meta in files.items():
        if not isinstance(rel, str) or not valid_rel_path(rel) or not isinstance(meta, dict):
            return False
        path = root / rel
        try:
            raw = path.read_bytes()
        except OSError:
            return False
        if hashlib.sha256(raw).hexdigest() != meta.get("sha256"):
            return False
    return True


def read_active() -> dict[str, Any] | None:
    """读取 active.json；损坏或不存在返回 None。"""
    path = overlay_base_dir() / "active.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _resolve_active(
    active: Any,
    base_dir: Path,
    *,
    public_key_b64: str | None = None,
) -> tuple[Path, dict[str, Any]] | None:
    if not isinstance(active, dict):
        return None
    manifest = active.get("manifest")
    signature = active.get("signature")
    dirname = active.get("dir")
    if not (
        isinstance(manifest, dict)
        and isinstance(signature, str)
        and isinstance(dirname, str)
    ):
        return None
    base = base_dir.resolve()
    root = (base / dirname).resolve()
    try:
        root.relative_to(base)
    except ValueError:
        return None
    if not root.is_dir() or manifest.get("version") != active.get("version"):
        return None
    if not verify_overlay_dir(
        root, manifest, signature, public_key_b64=public_key_b64
    ):
        return None
    return root, manifest


def find_verified_overlay(
    *, public_key_b64: str | None = None
) -> tuple[Path, dict[str, Any]] | None:
    """找到并校验当前激活的覆盖层目录；无可用覆盖层返回 None。"""
    return _resolve_active(
        read_active(), overlay_base_dir(), public_key_b64=public_key_b64
    )


def install_finder(root: Path, package: str = "app") -> None:
    """把覆盖层查找器插到 sys.meta_path 最前（模块重复调用时替换旧查找器）。"""
    global _installed_finder
    finder = _OverlayFinder(root, package)
    if _installed_finder is not None:
        try:
            sys.meta_path.remove(_installed_finder)
        except ValueError:
            pass
    sys.meta_path.insert(0, finder)
    _installed_finder = finder


def install_overlay(
    *, base_dir: Path | None = None, public_key_b64: str | None = None
) -> Path | None:
    """安装已校验的热更新覆盖层，返回覆盖根目录；不可用时返回 None。

    设置 ``DNF_APP_OVERLAY_ROOT`` 供 app.paths / app.core.constants 读取，
    不设置其它环境变量时行为不变。
    """
    actual_base = base_dir or overlay_base_dir()
    if base_dir is not None:
        try:
            active: Any = json.loads(
                (base_dir / "active.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            active = None
    else:
        active = read_active()
    resolved = _resolve_active(
        active, actual_base, public_key_b64=public_key_b64
    )
    if resolved is None:
        return None
    root, manifest = resolved
    os.environ["DNF_APP_OVERLAY_ROOT"] = str(root)
    os.environ["DNF_APP_OVERLAY_VERSION"] = str(manifest.get("version", 0))
    os.environ["DNF_APP_OVERLAY_CLIENT_VERSION"] = str(
        manifest.get("client_version", "")
    )
    install_finder(root)
    return root


class _OverlayFinder(importlib.abc.MetaPathFinder):
    """优先从覆盖层加载指定包的模块/子包，未命中时交给后续 finder。"""

    def __init__(self, root: Path, package: str = "app") -> None:
        self.root = root
        self.package = package

    def find_spec(
        self, fullname: str, path: Any = None, target: Any = None
    ) -> importlib.machinery.ModuleSpec | None:
        if fullname != self.package and not fullname.startswith(self.package + "."):
            return None
        parts = fullname.split(".")
        base = self.root.joinpath(*parts)
        init = base / "__init__.py"
        if init.is_file():
            return importlib.util.spec_from_file_location(
                fullname, str(init), submodule_search_locations=[str(base)]
            )
        module = base.with_suffix(".py")
        if module.is_file():
            return importlib.util.spec_from_file_location(fullname, str(module))
        return None
