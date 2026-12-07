"""跨平台与打包路径解析测试。"""

from __future__ import annotations

from pathlib import Path

from app import paths
from app.activities.config_loader import BUILTIN_DEFINITIONS_DIR
from app.crypto import _load_djc_public_key


def test_source_mode_paths_are_inside_project() -> None:
    assert paths.is_frozen() is False
    root = Path(__file__).resolve().parents[1]
    assert paths.user_data_dir() == root / "data"
    assert paths.resource_root() == root / "src"
    assert paths.default_definitions_dir() == root / "src" / "app" / "activities" / "definitions"


def test_default_database_url_uses_sqlite_absolute_path() -> None:
    url = paths.default_database_url()
    assert url.startswith("sqlite:///")
    assert url.endswith("dnf_helper_local.db")


def test_user_data_dir_override(monkeypatch) -> None:
    monkeypatch.setenv("DNF_USER_DATA_DIR", "~/custom-dnf-data")
    assert paths.user_data_dir() == (Path.home() / "custom-dnf-data").resolve()


def test_builtin_resources_exist_in_source_mode() -> None:
    assert BUILTIN_DEFINITIONS_DIR.is_dir()
    assert list(BUILTIN_DEFINITIONS_DIR.glob("*.json"))
    # 公钥在导入期解析，能调用即说明路径正确
    assert _load_djc_public_key() is not None


def test_browser_profile_uses_user_home() -> None:
    assert paths.browser_profile_dir() == Path.home() / ".dnf-helper" / "browser-profile"
