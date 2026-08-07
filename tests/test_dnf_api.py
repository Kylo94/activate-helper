"""api/dnf_api.py 单元测试"""

import asyncio

import httpx
import pytest

from api.dnf_api import (
    DNFAPI,
    DNFAPIError,
    TokenExpiredError,
)
from config import GameRole, UserSession, AREA_MAP


def make_session(**kwargs) -> UserSession:
    """构造一个带道聚城票据的会话（角色查询前置条件）"""
    base = {
        "qq_number": "123456",
        "openid": "test_openid_xxx",
        "access_token": "test_access_token_xxx",
    }
    base.update(kwargs)
    return UserSession(**base)


def djc_role_item(
    biz: str = "dnf",
    role_name: str = "测试角色",
    role_code: str = "1282822",
    service_name: str = "浙江一区",
    service_id: str = "11",
    area_id: str = "30",
    area_name: str = "浙江",
) -> dict:
    """构造一条道聚城 bind_list 的角色数据"""
    return {
        "sBizCode": biz,
        "sOpenId": "test_openid_xxx",
        "dtUpdateTime": "2026-08-07 10:00:00",
        "sRoleInfo": {
            "roleCode": role_code,
            "roleName": role_name,
            "systemID": "1",
            "serviceID": service_id,
            "serviceName": service_name,
            "areaName": area_name,
            "areaID": area_id,
            "gameName": "地下城与勇士",
            "bizCode": biz,
            "type": "0",
        },
    }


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


class TestParseDjcRole:
    """道聚城角色解析测试（bind_list 响应结构）"""

    # ---------- 标准格式 ----------

    def test_standard_role_data(self):
        """标准道聚城角色数据解析"""
        api = DNFAPI()
        role = api._parse_djc_role(djc_role_item())
        assert role is not None
        assert role.area_id == "30"
        assert role.area_name == "浙江一区"  # serviceName 即大区名
        assert role.server_id == "11"
        assert role.server_name == "浙江一区"
        assert role.role_id == "1282822"
        assert role.role_name == "测试角色"
        asyncio.run(api.close())

    def test_missing_sroleinfo(self):
        """缺少 sRoleInfo 时返回 None"""
        api = DNFAPI()
        role = api._parse_djc_role({"sBizCode": "dnf"})
        assert role is None
        asyncio.run(api.close())

    def test_sroleinfo_not_dict(self):
        """sRoleInfo 非字典时返回 None"""
        api = DNFAPI()
        role = api._parse_djc_role({"sRoleInfo": "oops"})
        assert role is None
        asyncio.run(api.close())

    def test_area_name_fallback_to_map(self):
        """serviceName/areaName 缺失时从 AREA_MAP 回退"""
        api = DNFAPI()
        item = djc_role_item()
        item["sRoleInfo"]["serviceName"] = ""
        item["sRoleInfo"]["areaName"] = ""
        item["sRoleInfo"]["areaID"] = "1"
        role = api._parse_djc_role(item)
        assert role is not None
        assert role.area_name == "广东1区"
        asyncio.run(api.close())

    def test_area_name_unknown_fallback(self):
        """三者皆无且 AREA_MAP 无对应时使用未知大区前缀"""
        api = DNFAPI()
        item = djc_role_item()
        item["sRoleInfo"]["serviceName"] = ""
        item["sRoleInfo"]["areaName"] = ""
        item["sRoleInfo"]["areaID"] = "99999"
        role = api._parse_djc_role(item)
        assert role is not None
        assert "未知大区" in role.area_name
        asyncio.run(api.close())

    def test_job_and_level_empty(self):
        """道聚城接口不返回 jobName/level，保持为空"""
        api = DNFAPI()
        role = api._parse_djc_role(djc_role_item())
        assert role is not None
        assert role.job_name == ""
        assert role.level == 0
        asyncio.run(api.close())


class TestParseDjcRoleList:
    """道聚城角色列表解析测试"""

    def test_filters_non_dnf(self):
        """只保留 DNF 角色，过滤其他游戏（jx3 等）"""
        api = DNFAPI()
        data = {
            "ret": 0,
            "data": [
                djc_role_item(biz="dnf", role_name="剑魂"),
                djc_role_item(biz="jx3", role_name="指尖江湖角色"),
                djc_role_item(biz="fz", role_name="方舟角色"),
            ],
        }
        roles = api._parse_djc_role_list(data)
        assert len(roles) == 1
        assert roles[0].role_name == "剑魂"
        asyncio.run(api.close())

    def test_empty_data(self):
        """data 为空时返回空列表"""
        api = DNFAPI()
        assert api._parse_djc_role_list({"data": []}) == []
        asyncio.run(api.close())

    def test_data_none(self):
        """data 缺失时返回空列表"""
        api = DNFAPI()
        assert api._parse_djc_role_list({}) == []
        asyncio.run(api.close())

    def test_skip_non_dict_items(self):
        """data 中非字典项被跳过"""
        api = DNFAPI()
        data = {"data": ["oops", None, djc_role_item(role_name="正常角色")]}
        roles = api._parse_djc_role_list(data)
        assert len(roles) == 1
        assert roles[0].role_name == "正常角色"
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


class TestIsDjcAuthInvalid:
    """道聚城登录态无效判定测试"""

    def test_invalid_ret_codes(self):
        """已知无效 ret 返回 True"""
        for ret in ("-990301", "-9908", -990301, -9908):
            assert DNFAPI._is_djc_auth_invalid({"ret": ret}) is True
            assert DNFAPI._is_djc_auth_invalid({"code": ret}) is True

    def test_normal_returns_false(self):
        """正常状态返回 False"""
        assert DNFAPI._is_djc_auth_invalid({"ret": 0}) is False
        assert DNFAPI._is_djc_auth_invalid({"code": 200}) is False
        assert DNFAPI._is_djc_auth_invalid({}) is False


class TestDjcTokens:
    """道聚城票据读取测试"""

    def test_get_openid_from_field(self):
        """优先读取 session.openid 字段"""
        api = DNFAPI(session=make_session(openid="field_oid"))
        assert api._get_openid() == "field_oid"
        asyncio.run(api.close())

    def test_get_openid_from_cookies(self):
        """openid 字段为空时回退到 cookie"""
        api = DNFAPI(
            session=make_session(openid="", cookies={"openid": "cookie_oid"})
        )
        assert api._get_openid() == "cookie_oid"
        asyncio.run(api.close())

    def test_get_access_token_from_field(self):
        """优先读取 session.access_token 字段"""
        api = DNFAPI(session=make_session(access_token="field_tok"))
        assert api._get_access_token() == "field_tok"
        asyncio.run(api.close())

    def test_get_access_token_from_cookies(self):
        """access_token 字段为空时回退到 cookie"""
        api = DNFAPI(
            session=make_session(access_token="", cookies={"access_token": "cookie_tok"})
        )
        assert api._get_access_token() == "cookie_tok"
        asyncio.run(api.close())

    def test_no_session_returns_empty(self):
        """无 session 时返回空字符串"""
        api = DNFAPI()
        assert api._get_openid() == ""
        assert api._get_access_token() == ""
        asyncio.run(api.close())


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

    def _make_api(self, session=None):
        api = DNFAPI(session=session or make_session())
        return api

    @pytest.mark.asyncio
    async def test_success_via_bind_list(self):
        """正常返回 DNF 角色列表"""
        api = self._make_api()
        api._client = FakeClient([
            FakeResponse(data={"ret": 0, "data": [djc_role_item()]}),
        ])
        roles = await api.get_user_game_roles()
        assert len(roles) == 1
        assert roles[0].role_name == "测试角色"
        assert roles[0].area_name == "浙江一区"
        assert roles[0].role_id == "1282822"
        await api.close()

    @pytest.mark.asyncio
    async def test_request_uses_djc_endpoint_and_sign(self):
        """请求指向道聚城 bind_list，并携带签名/设备ID/票据 Cookie"""
        api = self._make_api()
        client = FakeClient([FakeResponse(data={"ret": 0, "data": [djc_role_item()]})])
        api._client = client
        await api.get_user_game_roles()

        assert client.calls, "应发起至少一次请求"
        method, args, kwargs = client.calls[0]
        assert method == "get"
        url = args[0] if args else kwargs.get("url")
        assert "_service=app.role.bind_list" in url
        assert "sDjcSign=" in url
        assert "sDeviceID=" in url
        headers = kwargs.get("headers", {})
        assert headers.get("Cookie")
        assert "openid=test_openid_xxx" in headers["Cookie"]
        assert "access_token=test_access_token_xxx" in headers["Cookie"]
        assert headers.get("Referer") == "https://daoju.qq.com/index.shtml"
        await api.close()

    @pytest.mark.asyncio
    async def test_filters_non_dnf_roles(self):
        """多游戏绑定中只返回 DNF 角色"""
        api = self._make_api()
        api._client = FakeClient([
            FakeResponse(data={
                "ret": 0,
                "data": [
                    djc_role_item(biz="dnf", role_name="剑魂"),
                    djc_role_item(biz="jx3", role_name="指尖江湖"),
                ],
            }),
        ])
        roles = await api.get_user_game_roles()
        assert len(roles) == 1
        assert roles[0].role_name == "剑魂"
        await api.close()

    @pytest.mark.asyncio
    async def test_no_session_returns_empty(self):
        """无 session 时不发请求，返回空列表"""
        api = DNFAPI()
        api._client = FakeClient()
        roles = await api.get_user_game_roles()
        assert roles == []
        assert api._client.calls == []  # 未发起请求
        await api.close()

    @pytest.mark.asyncio
    async def test_missing_djc_tokens_returns_empty(self):
        """缺少道聚城票据时返回空列表（并提示重新登录）"""
        api = DNFAPI(session=UserSession(qq_number="123", openid="", access_token=""))
        api._client = FakeClient()
        roles = await api.get_user_game_roles()
        assert roles == []
        assert api._client.calls == []  # 未发起请求
        await api.close()

    @pytest.mark.asyncio
    async def test_auth_invalid_then_refresh_and_retry(self):
        """登录态无效 -> 刷新成功 -> 重试获取成功"""
        api = self._make_api()
        api._client = FakeClient([
            FakeResponse(data={"ret": "-990301", "msg": "登录态无效"}),
            FakeResponse(data={"ret": 0, "data": [djc_role_item(role_name="刷新后角色")]}),
        ])
        refreshed: list[bool] = []

        async def my_callback():
            refreshed.append(True)
            return make_session(
                cookies={"uin": "o123", "skey": "@abc", "openid": "new_oid", "access_token": "new_tok"}
            )

        api.set_token_refresh_callback(my_callback)
        roles = await api.get_user_game_roles()

        assert len(refreshed) == 1
        assert len(roles) == 1
        assert roles[0].role_name == "刷新后角色"
        # 刷新后 Cookie 已同步
        assert "uin=o123" in api.cookie_string
        await api.close()

    @pytest.mark.asyncio
    async def test_auth_invalid_refresh_failure_returns_empty(self):
        """登录态无效但刷新失败时返回空列表（不抛异常）"""
        api = self._make_api()

        async def my_callback():
            return None

        api.set_token_refresh_callback(my_callback)
        api._client = FakeClient([FakeResponse(data={"ret": "-990301"})])
        roles = await api.get_user_game_roles()
        assert roles == []
        await api.close()

    @pytest.mark.asyncio
    async def test_auth_invalid_twice_raises(self):
        """刷新成功后再次无效则抛出 TokenExpiredError"""
        api = self._make_api()

        async def my_callback():
            return make_session()

        api.set_token_refresh_callback(my_callback)
        api._client = FakeClient([
            FakeResponse(data={"ret": "-990301"}),
            FakeResponse(data={"ret": "-9908"}),
        ])
        with pytest.raises(TokenExpiredError):
            await api.get_user_game_roles()
        await api.close()

    @pytest.mark.asyncio
    async def test_network_error_returns_empty(self):
        """网络错误时返回空列表"""
        api = self._make_api()

        async def failing_get(*args, **kwargs):
            raise httpx.ConnectError("网络错误")

        client = FakeClient()
        client.get = failing_get
        api._client = client
        roles = await api.get_user_game_roles()
        assert roles == []
        await api.close()

    @pytest.mark.asyncio
    async def test_empty_data_returns_empty(self):
        """ret=0 但无数据时返回空列表"""
        api = self._make_api()
        api._client = FakeClient([FakeResponse(data={"ret": 0, "data": []})])
        roles = await api.get_user_game_roles()
        assert roles == []
        await api.close()

    @pytest.mark.asyncio
    async def test_device_id_generated_and_stable(self):
        """首次查询自动生成设备ID，且同一会话保持稳定"""
        session = make_session()
        api = DNFAPI(session=session)
        api._client = FakeClient([FakeResponse(data={"ret": 0, "data": [djc_role_item()]})])
        await api.get_user_game_roles()

        assert session.device_id, "设备ID应被生成"
        assert len(session.device_id) == 36
        # 再次查询使用同一设备ID
        url1 = api._client.calls[0][1][0]
        await api.get_user_game_roles()
        url2 = api._client.calls[1][1][0]
        import re
        dev1 = re.search(r"sDeviceID=([0-9a-f-]+)", url1).group(1)
        dev2 = re.search(r"sDeviceID=([0-9a-f-]+)", url2).group(1)
        assert dev1 == dev2 == session.device_id
        await api.close()
