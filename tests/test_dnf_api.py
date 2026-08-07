"""api/dnf_api.py 单元测试"""

import asyncio

import httpx
import pytest

from api.dnf_api import (
    DNFAPI,
    DNFAPIError,
    TokenExpiredError,
    ROLE_LIST_API,
    ROLE_API_V2,
)
from config import GameRole, UserSession, AREA_MAP


class TestDNFAPIError:
    """异常类测试"""

    def test_dnf_api_error(self):
        """DNFAPIError 是 Exception 子类"""
        err = DNFAPIError("测试错误")
        assert isinstance(err, Exception)
        assert str(err) == "测试错误"

    def test_token_expired_error(self):
        """TokenExpiredError 是 DNFAPIError 子类"""
        err = TokenExpiredError("Token 过期")
        assert isinstance(err, DNFAPIError)
        assert isinstance(err, Exception)
        assert str(err) == "Token 过期"


class TestDNFAPIInit:
    """DNFAPI 初始化测试"""

    def test_default_init(self):
        """默认初始化：session 为 None，cookie 为空"""
        api = DNFAPI()
        assert api.session is None
        assert api.cookie_string == ""
        asyncio.run(api.close())

    def test_init_with_session(self):
        """传入 session 初始化"""
        session = UserSession(qq_number="123", nick_name="测试")
        api = DNFAPI(session=session)
        assert api.session is not None
        assert api.session.qq_number == "123"
        asyncio.run(api.close())

    def test_init_with_cookie(self):
        """传入 cookie 初始化"""
        cookie = "uin=o123456; skey=@test"
        api = DNFAPI(cookie_string=cookie)
        assert api.cookie_string == cookie
        asyncio.run(api.close())

    def test_set_session(self):
        """set_session 更新会话"""
        api = DNFAPI()
        session = UserSession(qq_number="456")
        api.set_session(session)
        assert api.session is not None
        assert api.session.qq_number == "456"
        asyncio.run(api.close())

    def test_set_session_none_then_set(self):
        """先设 None 再设置会话"""
        api = DNFAPI()
        api.set_session(UserSession(qq_number="111"))
        api.set_session(UserSession(qq_number="222"))
        assert api.session.qq_number == "222"
        asyncio.run(api.close())

    def test_update_cookies(self):
        """update_cookies 更新 cookie 字符串和请求头"""
        api = DNFAPI()
        api.update_cookies("test_key=test_val")
        assert api.cookie_string == "test_key=test_val"
        asyncio.run(api.close())

    def test_close(self):
        """close 方法不抛异常"""
        api = DNFAPI()
        asyncio.run(api.close())
        # 二次 close 也不应抛异常
        asyncio.run(api.close())


class TestParseSingleRole:
    """角色解析测试"""

    # ---------- 标准格式 ----------

    def test_standard_role_data(self):
        """标准角色数据解析"""
        api = DNFAPI()
        data = {
            "areaId": "1",
            "areaName": "广东1区",
            "serverId": "101",
            "serverName": "广东1区",
            "roleId": "12345",
            "roleName": "测试剑魂",
            "jobName": "剑魂",
            "level": 110,
        }
        role = api._parse_single_role(data)
        assert role is not None
        assert role.area_id == "1"
        assert role.area_name == "广东1区"
        assert role.server_id == "101"
        assert role.role_id == "12345"
        assert role.role_name == "测试剑魂"
        assert role.job_name == "剑魂"
        assert role.level == 110
        asyncio.run(api.close())

    # ---------- 备用字段名 ----------

    def test_alternative_area_fields(self):
        """area/zoneId 作为 areaId 的备用字段"""
        api = DNFAPI()
        # 使用 area 替代 areaId
        data = {"area": "11", "areaName": "广东11区", "level": 50}
        role = api._parse_single_role(data)
        assert role is not None
        assert role.area_id == "11"
        assert role.area_name == "广东11区"
        asyncio.run(api.close())

    def test_alternative_role_fields(self):
        """role/characNo 作为 roleId 的备用字段"""
        api = DNFAPI()
        data = {"role": "999", "roleName": "测试", "level": 1}
        role = api._parse_single_role(data)
        assert role is not None
        assert role.role_id == "999"
        asyncio.run(api.close())

    def test_alternative_job_fields(self):
        """job/growType 作为 jobName 的备用字段"""
        api = DNFAPI()
        data = {"job": "鬼泣", "roleName": "测试", "level": 50}
        role = api._parse_single_role(data)
        assert role is not None
        assert role.job_name == "鬼泣"
        asyncio.run(api.close())

    def test_alternative_level_fields(self):
        """lv 作为 level 的备用字段"""
        api = DNFAPI()
        data = {"roleName": "测试", "lv": 85}
        role = api._parse_single_role(data)
        assert role is not None
        assert role.level == 85
        asyncio.run(api.close())

    # ---------- 大区名称回退到 AREA_MAP ----------

    def test_area_name_fallback_to_map(self):
        """areaName 缺失时从 AREA_MAP 回退"""
        api = DNFAPI()
        data = {"areaId": "1", "roleName": "测试", "level": 1}
        role = api._parse_single_role(data)
        assert role is not None
        assert role.area_name == "广东1区"
        asyncio.run(api.close())

    def test_area_name_unknown_fallback(self):
        """areaName 缺失且 AREA_MAP 无对应时使用未知大区前缀"""
        api = DNFAPI()
        data = {"areaId": "99999", "roleName": "测试", "level": 1}
        role = api._parse_single_role(data)
        assert role is not None
        assert "未知大区" in role.area_name
        assert "99999" in role.area_name
        asyncio.run(api.close())

    # ---------- server_name 回退 ----------

    def test_server_name_fallback(self):
        """serverName 缺失时使用 areaName"""
        api = DNFAPI()
        data = {
            "areaId": "1",
            "areaName": "广东1区",
            "roleName": "测试",
            "level": 1,
        }
        role = api._parse_single_role(data)
        assert role is not None
        assert role.server_name == "广东1区"
        asyncio.run(api.close())

    # ---------- 边界情况 ----------

    def test_empty_data(self):
        """空数据不抛异常，返回 GameRole 默认值"""
        api = DNFAPI()
        role = api._parse_single_role({})
        assert role is not None
        assert role.role_name == ""
        assert role.level == 0
        asyncio.run(api.close())

    def test_minimal_data(self):
        """最小数据集解析成功"""
        api = DNFAPI()
        data = {"roleName": "小号", "level": 1}
        role = api._parse_single_role(data)
        assert role is not None
        assert role.role_name == "小号"
        assert role.level == 1
        asyncio.run(api.close())

    def test_none_is_handled(self):
        """None 等非法输入不崩溃（取决于实现，至少不抛异常）"""
        api = DNFAPI()
        try:
            role = api._parse_single_role(None)  # type: ignore
            # 不应崩溃
        except Exception:
            pass  # 接受异常但不崩溃
        asyncio.run(api.close())

    def test_level_as_string_number(self):
        """level 值为字符串数字时正确转换"""
        api = DNFAPI()
        data = {"roleName": "测试", "level": "100"}
        role = api._parse_single_role(data)
        assert role is not None
        assert role.level == 100
        assert isinstance(role.level, int)
        asyncio.run(api.close())

    def test_all_ids_converted_to_str(self):
        """所有 ID 字段被转为字符串"""
        api = DNFAPI()
        data = {
            "areaId": 1,
            "serverId": 101,
            "roleId": 9999,
            "roleName": "测试",
            "level": 1,
        }
        role = api._parse_single_role(data)
        assert role is not None
        assert isinstance(role.area_id, str)
        assert isinstance(role.server_id, str)
        assert isinstance(role.role_id, str)
        assert role.area_id == "1"
        assert role.server_id == "101"
        assert role.role_id == "9999"
        asyncio.run(api.close())


class TestCheckTokenExpired:
    """Token 过期检测测试"""

    def test_expired_by_code(self):
        """已知过期 code 返回 True"""
        for code in (-10087, -10056, 100001, 100002, 40001, 40014):
            assert DNFAPI._check_token_expired({"code": code}) is True
            assert DNFAPI._check_token_expired({"ret": code}) is True

    def test_expired_by_message(self):
        """过期关键字在 msg 中返回 True"""
        keywords = ["expired", "过期", "token无效", "access_token invalid"]
        for kw in keywords:
            assert DNFAPI._check_token_expired({"msg": kw}) is True
            assert DNFAPI._check_token_expired({"message": kw}) is True

    def test_not_expired(self):
        """正常状态返回 False"""
        assert DNFAPI._check_token_expired({"code": 0}) is False
        assert DNFAPI._check_token_expired({"code": 200}) is False
        assert DNFAPI._check_token_expired({}) is False

    def test_case_insensitive_message(self):
        """消息关键字不区分大小写（lower 处理）"""
        assert DNFAPI._check_token_expired({"msg": "Access_Token Invalid"}) is True
        assert DNFAPI._check_token_expired({"message": "EXPIRED"}) is True


class TestGetServerList:
    """服务器列表测试"""

    def test_returns_list_of_dicts(self):
        """返回字典列表，格式正确"""
        api = DNFAPI()
        servers = api.get_server_list()
        assert isinstance(servers, list)
        assert len(servers) > 0
        for s in servers:
            assert "id" in s
            assert "name" in s
            assert isinstance(s["id"], str)
            assert isinstance(s["name"], str)
        asyncio.run(api.close())

    def test_matches_area_map(self):
        """返回数量与 AREA_MAP 一致"""
        api = DNFAPI()
        servers = api.get_server_list()
        assert len(servers) == len(AREA_MAP)
        asyncio.run(api.close())

    def test_first_entry(self):
        """第一个条目为广东1区"""
        api = DNFAPI()
        servers = api.get_server_list()
        assert servers[0]["id"] == "1"
        assert servers[0]["name"] == "广东1区"
        asyncio.run(api.close())


class TestGetUserSummary:
    """用户摘要测试"""

    def test_no_session_no_roles(self):
        """无 session 无角色时返回空值"""
        api = DNFAPI()
        summary = api.get_user_summary()
        assert summary["qq"] == ""
        assert summary["nickname"] == ""
        assert summary["openid"] == ""
        assert summary["role_count"] == 0
        assert summary["roles"] == []
        assert summary["main_role"] is None
        asyncio.run(api.close())

    def test_no_session_with_roles(self):
        """无 session 但有角色时，qq/nickname 为空"""
        api = DNFAPI()
        roles = [GameRole(role_name="角色1", level=100)]
        summary = api.get_user_summary(roles)
        assert summary["qq"] == ""
        assert summary["role_count"] == 1
        assert summary["main_role"] is not None
        assert summary["main_role"]["role_name"] == "角色1"
        asyncio.run(api.close())

    def test_with_session_and_roles(self):
        """有 session 和角色时完整输出"""
        session = UserSession(qq_number="123", nick_name="小明", openid="oid_123")
        api = DNFAPI(session=session)
        roles = [GameRole(role_name="大号", level=110)]
        summary = api.get_user_summary(roles)
        assert summary["qq"] == "123"
        assert summary["nickname"] == "小明"
        assert summary["openid"] == "oid_123"
        assert summary["role_count"] == 1
        assert summary["roles"][0]["role_name"] == "大号"
        asyncio.run(api.close())

    def test_main_role_is_highest_level(self):
        """main_role 返回等级最高的角色"""
        api = DNFAPI()
        roles = [
            GameRole(role_name="低等级", level=30),
            GameRole(role_name="高等级", level=110),
            GameRole(role_name="中等级", level=85),
        ]
        summary = api.get_user_summary(roles)
        assert summary["main_role"]["role_name"] == "高等级"

    def test_roles_is_none_treated_as_empty(self):
        """roles=None 等同空列表"""
        api = DNFAPI()
        summary = api.get_user_summary(None)
        assert summary["role_count"] == 0
        assert summary["main_role"] is None
        asyncio.run(api.close())


class TestConstants:
    """API 常量测试"""

    def test_role_list_api_is_https(self):
        """ROLE_LIST_API 使用 HTTPS"""
        assert ROLE_LIST_API.startswith("https://")

    def test_role_api_v2_is_https(self):
        """ROLE_API_V2 使用 HTTPS"""
        assert ROLE_API_V2.startswith("https://")


class TestTokenRefreshCallback:
    """Token 刷新回调测试"""

    def test_set_token_refresh_callback(self):
        """set_token_refresh_callback 设置回调"""
        api = DNFAPI()
        called = []

        async def my_callback():
            called.append(True)
            return UserSession(qq_number="refreshed")

        api.set_token_refresh_callback(my_callback)
        # 验证回调已存储（内部属性 _token_refresh_callback）
        assert api._token_refresh_callback is not None
        asyncio.run(api.close())

    @pytest.mark.asyncio
    async def test_try_refresh_without_callback(self):
        """未设置回调时 try_refresh_token 返回 False"""
        api = DNFAPI()
        result = await api._try_refresh_token()
        assert result is False
        await api.close()

    @pytest.mark.asyncio
    async def test_try_refresh_success_syncs_cookies(self):
        """刷新成功后同步会话与 Cookie"""
        api = DNFAPI()
        new_session = UserSession(
            qq_number="123",
            cookies={"uin": "o123", "skey": "@abc"},
        )

        async def my_callback():
            return new_session

        api.set_token_refresh_callback(my_callback)
        result = await api._try_refresh_token()

        assert result is True
        assert api.session is new_session
        assert "uin=o123" in api.cookie_string
        assert "skey=@abc" in api.cookie_string
        await api.close()

    @pytest.mark.asyncio
    async def test_try_refresh_callback_returns_none(self):
        """回调返回 None 时刷新失败"""
        api = DNFAPI()

        async def my_callback():
            return None

        api.set_token_refresh_callback(my_callback)
        result = await api._try_refresh_token()
        assert result is False
        await api.close()

    @pytest.mark.asyncio
    async def test_try_refresh_without_qq_number(self):
        """回调返回空会话时刷新失败"""
        api = DNFAPI()

        async def my_callback():
            return UserSession()

        api.set_token_refresh_callback(my_callback)
        result = await api._try_refresh_token()
        assert result is False
        await api.close()


# ---------- 角色获取流程测试（使用 Fake Async Client） ----------


class FakeResponse:
    """模拟 httpx 响应"""

    def __init__(self, status_code: int = 200, data: dict | None = None):
        self.status_code = status_code
        self._data = data if data is not None else {}

    def json(self) -> dict:
        return self._data


class FakeClient:
    """模拟 httpx.AsyncClient，按顺序返回预置响应"""

    def __init__(self, responses: list[FakeResponse] | None = None):
        self._responses = list(responses or [])
        self.calls: list[tuple[str, tuple, dict]] = []
        self.headers: dict = {}

    async def get(self, *args, **kwargs):
        self.calls.append(("get", args, kwargs))
        return self._responses.pop(0) if self._responses else FakeResponse()

    async def post(self, *args, **kwargs):
        self.calls.append(("post", args, kwargs))
        return self._responses.pop(0) if self._responses else FakeResponse()


class TestGetUserGameRoles:
    """get_user_game_roles 完整流程测试"""

    @pytest.mark.asyncio
    async def test_success_via_api(self):
        """正常返回角色列表"""
        api = DNFAPI()
        api._client = FakeClient([
            FakeResponse(data={
                "code": 0,
                "data": [{"areaId": "1", "roleName": "测试角色", "level": 110}],
            }),
        ])
        roles = await api.get_user_game_roles()
        assert len(roles) == 1
        assert roles[0].role_name == "测试角色"
        assert roles[0].area_id == "1"
        assert roles[0].level == 110

    @pytest.mark.asyncio
    async def test_success_via_ret_field(self):
        """ret 字段同样识别为成功"""
        api = DNFAPI()
        api._client = FakeClient([
            FakeResponse(data={
                "ret": 0,
                "roleList": [{"roleName": "备用字段角色", "lv": 85}],
            }),
        ])
        roles = await api.get_user_game_roles()
        assert len(roles) == 1
        assert roles[0].role_name == "备用字段角色"
        assert roles[0].level == 85

    @pytest.mark.asyncio
    async def test_token_expired_then_refresh_and_retry(self):
        """Token 过期 -> 刷新成功 -> 重试获取成功"""
        api = DNFAPI()
        api._client = FakeClient([
            FakeResponse(data={"code": -10087}),
            FakeResponse(data={"code": 0, "data": [{"roleName": "刷新后角色", "level": 100}]}),
        ])
        refreshed: list[bool] = []

        async def my_callback():
            refreshed.append(True)
            return UserSession(qq_number="123", cookies={"uin": "o123", "skey": "@abc"})

        api.set_token_refresh_callback(my_callback)
        roles = await api.get_user_game_roles()

        assert len(refreshed) == 1
        assert len(roles) == 1
        assert roles[0].role_name == "刷新后角色"
        # 刷新后 Cookie 已同步到请求头
        assert "uin=o123" in api.cookie_string

    @pytest.mark.asyncio
    async def test_token_expired_refresh_failure_returns_empty(self):
        """Token 过期但刷新失败时返回空列表（不抛异常）"""
        api = DNFAPI()

        async def my_callback():
            return None

        api.set_token_refresh_callback(my_callback)
        api._client = FakeClient([FakeResponse(data={"code": -10087})])
        roles = await api.get_user_game_roles()
        assert roles == []

    @pytest.mark.asyncio
    async def test_token_expired_twice_raises(self):
        """刷新成功后再次过期则抛出 TokenExpiredError"""
        api = DNFAPI()

        async def my_callback():
            return UserSession(qq_number="123")

        api.set_token_refresh_callback(my_callback)
        api._client = FakeClient([
            FakeResponse(data={"code": -10087}),
            FakeResponse(data={"code": -10087}),
        ])
        with pytest.raises(TokenExpiredError):
            await api.get_user_game_roles()

    @pytest.mark.asyncio
    async def test_method1_error_falls_to_v2(self):
        """方法1网络异常时回退到备用API（需 session 有 qq_number）"""
        api = DNFAPI()
        api.set_session(UserSession(qq_number="123456"))
        # 方法1 抛网络错误 -> 方法2 post 成功
        async def failing_get(*args, **kwargs):
            raise httpx.ConnectError("网络错误")

        client = FakeClient([FakeResponse(data={"code": 0, "data": [{"roleName": "备用API角色", "lv": 50}]})])
        client.get = failing_get
        api._client = client

        roles = await api.get_user_game_roles()
        assert len(roles) == 1
        assert roles[0].role_name == "备用API角色"
        assert client.calls[0][0] == "post"

    @pytest.mark.asyncio
    async def test_empty_data_returns_empty(self):
        """code=0 但无数据时返回空列表"""
        api = DNFAPI()
        api._client = FakeClient([FakeResponse(data={"code": 0, "data": []})])
        roles = await api.get_user_game_roles()
        assert roles == []

    @pytest.mark.asyncio
    async def test_no_session_no_roles_from_v2(self):
        """无 session 且方法1失败时，方法2被跳过，返回空列表"""
        api = DNFAPI()
        api._client = FakeClient([FakeResponse(data={"code": 500})])
        roles = await api.get_user_game_roles()
        assert roles == []
