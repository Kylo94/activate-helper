"""运行形态相关的路径解析：源码 checkout 与 PyInstaller 打包版。

打包成单文件后 ``__file__`` 指向临时解压目录（每次启动都变），因此：
- 只读资源（内置活动定义、RSA 公钥）从 ``sys._MEIPASS`` 读取；
- 可写数据（SQLite、自定义 definitions、浏览器 profile）落到用户目录
  ``~/.dnf-helper/``，跨运行持久，无需管理员权限，Windows/macOS/Linux 通用。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = ".dnf-helper"


def is_frozen() -> bool:
    """是否运行在 PyInstaller（或其他冻结打包）环境中。"""
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    """包资源根目录（其下有 ``app/``）：打包版为 _MEIPASS，源码版为 ``src/``。"""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            return Path(str(meipass))
    return Path(__file__).resolve().parents[1]


def user_data_dir() -> Path:
    """可写数据根目录；显式环境变量优先，便于自定义与容器挂载。"""
    override = os.environ.get("DNF_USER_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if is_frozen():
        return Path.home() / APP_DIR_NAME
    return Path(__file__).resolve().parents[2] / "data"


def default_database_url() -> str:
    return f"sqlite:///{user_data_dir() / 'dnf_helper_local.db'}"


def default_definitions_dir() -> Path:
    """内置活动定义目录（只读基线）。"""
    return resource_root() / "app" / "activities" / "definitions"


def browser_profile_dir() -> Path:
    """持久化浏览器 profile：打包版也放用户目录。"""
    return Path.home() / APP_DIR_NAME / "browser-profile"
