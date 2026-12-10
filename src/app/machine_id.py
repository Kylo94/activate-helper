"""机器码采集：绑定 license 的「一机一号一用」。

取稳定硬件标识拼接后 SHA-256，取前 32 位十六进制。采集结果缓存到
``~/.dnf-helper/machine_id``（与数据库同目录），避免命令偶发失败导致码漂移。
重装系统/换主板会变，需管理端解绑后重新激活。
"""

from __future__ import annotations

import hashlib
import platform
import subprocess
import uuid
from pathlib import Path

from app.paths import user_data_dir

_CACHE_NAME = "machine_id"


def _run(cmd: list[str]) -> str:
    """执行命令并取 stdout；失败返回空串（不抛异常、不阻塞）。"""
    try:
        result = subprocess.run(  # noqa: S603  fixed command list, not shell
            cmd,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip()


def _collect_parts() -> list[str]:
    """按平台采集硬件标识；每个来源独立容错。"""
    system = platform.system()
    parts: list[str] = []

    if system == "Windows":
        parts.append(_run(["wmic", "csproduct", "get", "uuid"]))
        parts.append(_run(["wmic", "baseboard", "get", "serialnumber"]))
    elif system == "Darwin":
        out = _run(["system_profiler", "SPHardwareDataType"])
        for line in out.splitlines():
            if "Hardware UUID" in line:
                parts.append(line.split(":", 1)[-1].strip())
    elif system == "Linux":
        for path in ("/etc/machine-id", "/sys/class/dmi/id/product_uuid"):
            try:
                parts.append(Path(path).read_text(encoding="utf-8").strip())
            except OSError:
                pass

    # 兜底：网卡 MAC（uuid.getnode() 在所有平台可用）
    parts.append(format(uuid.getnode(), "x"))
    return [p for p in parts if p]


def _hash(parts: list[str]) -> str:
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
    return digest[:32]


def cache_path() -> Path:
    return user_data_dir() / _CACHE_NAME


def compute_machine_id() -> str:
    """现场采集机器码（不读缓存）。"""
    return _hash(_collect_parts())


def get_machine_id() -> str:
    """取机器码：优先读缓存，无缓存则采集并写入。"""
    path = cache_path()
    if path.is_file():
        cached = path.read_text(encoding="utf-8").strip()
        if cached:
            return cached
    value = compute_machine_id()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return value


def reset_machine_id() -> str:
    """清除缓存并重新采集（换机/硬件变更后手动调用）。"""
    path = cache_path()
    if path.exists():
        path.unlink()
    return get_machine_id()
