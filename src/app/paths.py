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


SECRET_KEY_FILENAME = "secret.key"


def secret_key_path(database_url: str) -> Path:
    """登录态加密密钥文件路径：与 SQLite 数据库同目录。

    密钥必须跟随数据库一起持久化，否则容器重建/用户换目录后数据库还在、
    密钥丢失，已保存的登录态就全部无法解密。Docker 里数据库落在挂载的
    ``/data``，密钥也随之落在该卷内。
    """
    prefix = "sqlite:///"
    if database_url.startswith(prefix):
        raw = database_url[len(prefix) :]
        if raw and raw != ":memory:":
            # sqlite:////abs/path.db -> raw 为 /abs/path.db（多一个斜杠）
            # sqlite:///./rel/path.db -> raw 为 ./rel/path.db
            return Path(raw).expanduser().resolve().parent / SECRET_KEY_FILENAME
    return user_data_dir() / SECRET_KEY_FILENAME


def app_overlay_root() -> Path | None:
    """当前生效的客户端热更新覆盖层根目录（由启动引导器写入环境变量）。"""
    raw = os.environ.get("DNF_APP_OVERLAY_ROOT", "").strip()
    if not raw:
        return None
    root = Path(raw)
    return root if (root / "app").is_dir() else None


def default_definitions_dir() -> Path:
    """内置活动定义目录（只读基线）；热更新包带了定义时优先用覆盖层。"""
    overlay = app_overlay_root()
    if overlay is not None:
        candidate = overlay / "app" / "activities" / "definitions"
        if candidate.is_dir():
            return candidate
    return resource_root() / "app" / "activities" / "definitions"


def default_paid_dir() -> Path:
    """收费活动缓存目录：服务端下发、验签后写入，与可编辑 definitions 隔离。

    独立目录保证 ``reload_activities()`` 不会把收费活动当内置副本清掉，
    用户也不能直接改这里的 JSON 绕过 tier。license 过期只阻止再拉取，
    已缓存文件保留到活动结束（决策 4：license 管拉取权不管使用权）。
    """
    return user_data_dir() / "paid_activities"


def browser_profile_dir() -> Path:
    """持久化浏览器 profile：打包版也放用户目录。"""
    return Path.home() / APP_DIR_NAME / "browser-profile"
