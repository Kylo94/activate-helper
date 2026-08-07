"""config.py 单元测试"""

import json
import tempfile
from pathlib import Path

import pytest

import config
from config import (
    GameRole,
    UserSession,
    load_session,
    save_session,
    clear_session,
    AREA_MAP,
    BASE_DIR,
    DATA_DIR,
    SESSION_FILE,
)


class TestGameRole:
    """GameRole 数据模型测试"""

    def test_default_values(self):
        """默认值均为空/零"""
        role = GameRole()
        assert role.area_id == ""
        assert role.area_name == ""
        assert role.server_id == ""
        assert role.server_name == ""
        assert role.role_id == ""
        assert role.role_name == ""
        assert role.job_name == ""
        assert role.level == 0

    def test_full_construction(self):
        """完整构造字段赋值正确"""
        role = GameRole(
            area_id="1",
            area_name="广东1区",
            server_id="101",
            server_name="广东1区",
            role_id="12345",
            role_name="测试角色",
            job_name="剑魂",
            level=110,
        )
        assert role.area_id == "1"
        assert role.area_name == "广东1区"
        assert role.server_id == "101"
        assert role.server_name == "广东1区"
        assert role.role_id == "12345"
        assert role.role_name == "测试角色"
        assert role.job_name == "剑魂"
        assert role.level == 110

    def test_model_dump(self):
        """model_dump 返回字典"""
        role = GameRole(role_name="测试", level=100)
        d = role.model_dump()
        assert isinstance(d, dict)
        assert d["role_name"] == "测试"
        assert d["level"] == 100

    def test_type_coercion(self):
        """字段类型自动转换"""
        role = GameRole(level="110")  # str -> int
        assert role.level == 110
        assert isinstance(role.level, int)

    def test_invalid_level(self):
        """非法 level 值应抛出 ValidationError"""
        with pytest.raises(Exception):
            GameRole(level="not_a_number")


class TestUserSession:
    """UserSession 数据模型测试"""

    def test_default_values(self):
        """默认值均为空"""
        session = UserSession()
        assert session.qq_number == ""
        assert session.openid == ""
        assert session.access_token == ""
        assert session.nick_name == ""
        assert session.roles == []
        assert session.current_role is None

    def test_full_construction(self):
        """完整构造各字段正确"""
        session = UserSession(
            qq_number="123456789",
            openid="test_openid",
            access_token="test_token",
            nick_name="测试用户",
            roles=[GameRole(role_name="角色1", level=100)],
            current_role=GameRole(role_name="角色1", level=100),
        )
        assert session.qq_number == "123456789"
        assert session.nick_name == "测试用户"
        assert len(session.roles) == 1
        assert session.roles[0].role_name == "角色1"
        assert session.current_role is not None
        assert session.current_role.role_name == "角色1"

    def test_to_dict(self):
        """to_dict 返回字典格式"""
        session = UserSession(qq_number="123", nick_name="测试")
        d = session.to_dict()
        assert isinstance(d, dict)
        assert d["qq_number"] == "123"
        assert d["nick_name"] == "测试"
        assert d["roles"] == []

    def test_to_dict_includes_roles(self):
        """to_dict 包含嵌套角色数据"""
        role = GameRole(role_name="大号", level=110)
        session = UserSession(qq_number="123", roles=[role])
        d = session.to_dict()
        assert len(d["roles"]) == 1
        assert d["roles"][0]["role_name"] == "大号"

    def test_from_dict_basic(self):
        """from_dict 从字典创建对象"""
        data = {"qq_number": "999", "nick_name": "从字典来"}
        session = UserSession.from_dict(data)
        assert session.qq_number == "999"
        assert session.nick_name == "从字典来"

    def test_from_dict_with_roles(self):
        """from_dict 支持嵌套角色"""
        data = {
            "qq_number": "888",
            "roles": [
                {"role_name": "角色A", "level": 50}
            ],
        }
        session = UserSession.from_dict(data)
        assert len(session.roles) == 1
        assert session.roles[0].role_name == "角色A"
        assert session.roles[0].level == 50

    def test_model_dump(self):
        """model_dump 兼容 to_dict"""
        session = UserSession(qq_number="456", nick_name="dump测试")
        d = session.model_dump()
        assert d["qq_number"] == "456"

    def test_cookies_default_empty(self):
        """cookies 默认空字典"""
        session = UserSession()
        assert session.cookies == {}

    def test_cookies_roundtrip(self):
        """cookies 随 to_dict/from_dict 持久化"""
        session = UserSession(
            qq_number="123",
            cookies={"uin": "o123", "skey": "@abc"},
        )
        data = session.to_dict()
        assert data["cookies"] == {"uin": "o123", "skey": "@abc"}
        loaded = UserSession.from_dict(data)
        assert loaded.cookies == {"uin": "o123", "skey": "@abc"}

    def test_cookie_string(self):
        """cookie_string 拼接格式正确"""
        session = UserSession(cookies={"uin": "o123", "skey": "@abc"})
        assert session.cookie_string() == "uin=o123; skey=@abc"

    def test_cookie_string_empty(self):
        """无 cookies 时 cookie_string 返回空串"""
        assert UserSession().cookie_string() == ""


class TestSessionPersistence:
    """会话持久化测试"""

    def setup_method(self):
        """每个测试前：备份原始路径，重定向到临时目录"""
        self._original_session_file = config.SESSION_FILE
        self._tmp_dir = tempfile.TemporaryDirectory()
        config.DATA_DIR = Path(self._tmp_dir.name)
        config.SESSION_FILE = config.DATA_DIR / "session.json"

    def teardown_method(self):
        """每个测试后：恢复原始路径"""
        config.SESSION_FILE = self._original_session_file
        config.DATA_DIR = config.BASE_DIR / "data"
        self._tmp_dir.cleanup()

    def test_save_and_load(self):
        """保存后能正确加载"""
        session = UserSession(
            qq_number="10086",
            nick_name="测试保存",
            openid="oid_test",
            access_token="token_123",
        )
        save_session(session)

        assert config.SESSION_FILE.exists()
        loaded = load_session()
        assert loaded is not None
        assert loaded.qq_number == "10086"
        assert loaded.nick_name == "测试保存"
        assert loaded.openid == "oid_test"
        assert loaded.access_token == "token_123"

    def test_save_and_load_with_roles(self):
        """保存含角色的会话后能正确加载"""
        session = UserSession(
            qq_number="10087",
            nick_name="多角色用户",
            roles=[
                GameRole(role_name="角色1", level=110),
                GameRole(role_name="角色2", level=85),
            ],
        )
        save_session(session)
        loaded = load_session()
        assert loaded is not None
        assert len(loaded.roles) == 2
        assert loaded.roles[0].role_name == "角色1"
        assert loaded.roles[1].level == 85

    def test_load_nonexistent(self):
        """加载不存在的文件返回 None"""
        # 确保文件不存在
        if config.SESSION_FILE.exists():
            clear_session()
        result = load_session()
        assert result is None

    def test_clear_session(self):
        """清除会话文件"""
        session = UserSession(qq_number="clear_test")
        save_session(session)
        assert config.SESSION_FILE.exists()

        clear_session()
        assert not config.SESSION_FILE.exists()

    def test_clear_nonexistent(self):
        """清除不存在的文件不报错"""
        if config.SESSION_FILE.exists():
            clear_session()
        # 不应抛出异常
        clear_session()

    def test_load_corrupted_file(self):
        """加载损坏的 JSON 文件返回 None"""
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(config.SESSION_FILE, "w", encoding="utf-8") as f:
            f.write("not valid json {{{")
        result = load_session()
        assert result is None

    def test_save_overwrites(self):
        """保存会覆盖旧文件"""
        old = UserSession(qq_number="old_user")
        save_session(old)
        new = UserSession(qq_number="new_user")
        save_session(new)

        loaded = load_session()
        assert loaded is not None
        assert loaded.qq_number == "new_user"


class TestAreaMap:
    """大区映射常量测试"""

    def test_area_map_format(self):
        """AREA_MAP 的 key 都是数字字符串，value 非空"""
        for key, value in AREA_MAP.items():
            assert key.isdigit(), f"Key '{key}' 应为数字字符串"
            assert len(value) > 0, f"Key '{key}' 的 value 不应为空"

    def test_area_map_lookup(self):
        """已知大区能正确查询"""
        assert AREA_MAP["1"] == "广东1区"
        assert AREA_MAP["91"] == "上海1区"
        assert AREA_MAP["101"] == "北京1区"
        assert AREA_MAP["171"] == "河南1区"

    def test_area_map_unknown_key(self):
        """未知大区 ID 抛出 KeyError"""
        with pytest.raises(KeyError):
            _ = AREA_MAP["99999"]


class TestPaths:
    """项目路径常量测试"""

    def test_base_dir_exists(self):
        """BASE_DIR 存在"""
        assert BASE_DIR.exists()
        assert BASE_DIR.is_dir()

    def test_data_dir_path(self):
        """DATA_DIR 是 BASE_DIR 下的 data 子目录"""
        assert DATA_DIR == BASE_DIR / "data"

    def test_session_file_path(self):
        """SESSION_FILE 在 DATA_DIR 下"""
        assert SESSION_FILE == DATA_DIR / "session.json"


class TestSetupLogging:
    """日志配置测试"""

    def test_setup_logging_no_error(self):
        """setup_logging 不抛异常"""
        # 不应抛出异常
        config.setup_logging()
        # 再次调用也不会出错（重复配置 idempotent）
        config.setup_logging(level=10)  # DEBUG
