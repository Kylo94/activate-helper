"""全局常量。"""

from __future__ import annotations

import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

APP_NAME = "dnf-helper"


def _version_from_pyproject() -> str:
    """源码运行时从 pyproject.toml 读取版本，避免兜底值与项目版本漂移。"""
    project_file = Path(__file__).resolve().parents[3] / "pyproject.toml"
    try:
        text = project_file.read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return match.group(1) if match else ""


def _detect_version() -> str:
    """优先读安装包元数据；源码运行时回退到 pyproject.toml。"""
    try:
        return version(APP_NAME)
    except PackageNotFoundError:
        return _version_from_pyproject() or "0.0.0"


APP_VERSION = _detect_version()
