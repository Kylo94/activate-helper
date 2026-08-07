"""auth/qq_login.py 单元测试"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from auth.qq_login import QQLogin, QQLoginError
from config import UserSession


# ---------- 测试用假浏览器对象 ----------


class FakeDjcPage:
    """模拟道聚城二次登录时的 page：goto 后自动写入 openid/access_token cookie"""

    def __init__(self, cookies=None):
        self._cookies = list(cookies or [])
        self.url = "https://daoju.qq.com/mall/"
        self.goto_calls = []
        self.frames = []

    async def goto(self, url, **kwargs):
        self.goto_calls.append(url)
        self._cookies.append({"name": "openid", "value": "oid123"})
        self._cookies.append({"name": "access_token", "value": "tok123"})

    async def wait_for_selector(self, selector, timeout=0):
        raise TimeoutError("selector not found")

    async def click(self, selector):
        pass

    @property
    def context(self):
        return SimpleNamespace(
            cookies=AsyncMock(return_value=list(self._cookies))
        )


class FakeTimeoutDjcPage(FakeDjcPage):
    """模拟永不写入票据的页面"""

    async def goto(self, url, **kwargs):
        self.goto_calls.append(url)
        # 不写入 openid/access_token


class FakeDjcLoginPage:
    """模拟扫码登录成功后的 page（含 uin/skey，二次登录后追加 djc 票据）"""

    def __init__(self, base_cookies):
        self._cookies = [dict(c) for c in base_cookies]
        self.url = "https://dnf.qq.com/"
        self.goto_calls = []

    async def goto(self, url, **kwargs):
        self.goto_calls.append(url)
        if "daoju.qq.com" in url:
            self._cookies.append({"name": "openid", "value": "oid999"})
            self._cookies.append({"name": "access_token", "value": "tok999"})

    async def wait_for_selector(self, selector, timeout=0):
        raise TimeoutError("selector not found")

    async def click(self, selector):
        pass

    @property
    def context(self):
        return SimpleNamespace(
            cookies=AsyncMock(return_value=list(self._cookies))
        )


class TestQQLoginError:
    """QQLoginError 异常类测试"""

    def test_is_exception(self):
        """QQLoginError 是 Exception 子类"""
        err = QQLoginError("登录失败")
        assert isinstance(err, Exception)

    def test_message(self):
        """异常消息正确"""
        err = QQLoginError("自定义错误信息")
        assert str(err) == "自定义错误信息"

    def test_with_cause(self):
        """支持链式异常"""
        cause = ValueError("原始错误")
        err = QQLoginError("包装错误")
        err.__cause__ = cause
        assert err.__cause__ is cause


class TestQQLoginInit:
    """QQLogin 初始化测试"""

    def test_default_init(self):
        """默认初始化所有内部状态为 None/空"""
        qq = QQLogin()
        assert qq.page is None
        assert qq.session is None
        assert qq.is_logged_in is False

    def test_is_logged_in_false_initially(self):
        """初始状态未登录"""
        qq = QQLogin()
        assert qq.is_logged_in is False

    def test_is_logged_in_true_with_session(self):
        """手动设置 session 后 is_logged_in 为 True"""
        qq = QQLogin()
        qq._session = UserSession(qq_number="123456")
        assert qq.is_logged_in is True

    def test_is_logged_in_false_empty_qq(self):
        """session 存在但 qq_number 为空，仍为未登录"""
        qq = QQLogin()
        qq._session = UserSession()  # qq_number 为空
        assert qq.is_logged_in is False

    def test_page_readonly(self):
        """page 属性为只读（无法直接设置）"""
        qq = QQLogin()
        assert qq.page is None
        # _page 可内部设置，但 page property 暴露的是 _page
        qq._page = object()  # 内部可设
        assert qq.page is not None


class TestExtractQQFromCookies:
    """Cookie 中 QQ 号提取测试"""

    def test_uin_cookie(self):
        """从 uin cookie 提取 QQ 号（不带 o 前缀）"""
        qq = QQLogin()
        cookies = [{"name": "uin", "value": "123456789"}]
        result = qq._extract_qq_from_cookies(cookies)
        assert result == "123456789"

    def test_uin_cookie_with_o_prefix(self):
        """从 uin cookie 提取 QQ 号（带 o 前缀）"""
        qq = QQLogin()
        cookies = [{"name": "uin", "value": "o123456789"}]
        result = qq._extract_qq_from_cookies(cookies)
        assert result == "123456789"

    def test_p_uin_cookie(self):
        """从 p_uin cookie 提取 QQ 号"""
        qq = QQLogin()
        cookies = [{"name": "p_uin", "value": "o999888777"}]
        result = qq._extract_qq_from_cookies(cookies)
        assert result == "999888777"

    def test_pt2gguin_cookie(self):
        """从 pt2gguin cookie 提取 QQ 号"""
        qq = QQLogin()
        cookies = [{"name": "pt2gguin", "value": "o555666777"}]
        result = qq._extract_qq_from_cookies(cookies)
        assert result == "555666777"

    def test_multiple_cookies_uin_priority(self):
        """存在多种 cookie 时优先使用 uin"""
        qq = QQLogin()
        cookies = [
            {"name": "uin", "value": "o111111111"},
            {"name": "p_uin", "value": "o222222222"},
            {"name": "pt2gguin", "value": "o333333333"},
        ]
        # 因为 _extract_qq_from_cookies 遍历顺序，第一个匹配的 uin 起作用
        result = qq._extract_qq_from_cookies(cookies)
        assert result == "111111111"

    def test_no_valid_cookie(self):
        """无有效 cookie 返回空字符串"""
        qq = QQLogin()
        result = qq._extract_qq_from_cookies([])
        assert result == ""

    def test_empty_cookie_value(self):
        """cookie 值为空返回空"""
        qq = QQLogin()
        cookies = [{"name": "uin", "value": ""}]
        result = qq._extract_qq_from_cookies(cookies)
        assert result == ""

    def test_short_qq_number_rejected(self):
        """QQ 号长度 < 5 被拒绝"""
        qq = QQLogin()
        cookies = [{"name": "uin", "value": "1234"}]
        result = qq._extract_qq_from_cookies(cookies)
        assert result == ""

    def test_non_digit_qq_rejected(self):
        """非纯数字 QQ 号被拒绝"""
        qq = QQLogin()
        cookies = [{"name": "uin", "value": "abc12345"}]
        result = qq._extract_qq_from_cookies(cookies)
        assert result == ""

    def test_uin_zero_value(self):
        """uin 值为 0（常见无效值）被拒绝"""
        qq = QQLogin()
        cookies = [{"name": "uin", "value": "0"}]
        result = qq._extract_qq_from_cookies(cookies)
        assert result == ""

    def test_pt2gguin_without_o_prefix(self):
        """pt2gguin 不带 o 前缀"""
        qq = QQLogin()
        cookies = [{"name": "pt2gguin", "value": "777888999"}]
        result = qq._extract_qq_from_cookies(cookies)
        assert result == "777888999"


class TestCookieExtraction:
    """Cookie 获取方法测试"""

    def test_get_cookies_dict_default(self):
        """默认状态下 get_cookies_dict 返回空字典（无 page）"""
        qq = QQLogin()
        # 没有 browser/page，cookies 为空列表
        import asyncio
        result = asyncio.run(qq.get_cookies_dict())
        assert isinstance(result, dict)
        assert result == {}

    def test_get_cookies_dict_with_stored(self):
        """_cookies 已有值时直接返回"""
        qq = QQLogin()
        qq._cookies = [
            {"name": "uin", "value": "123"},
            {"name": "skey", "value": "@abc"},
        ]
        import asyncio
        result = asyncio.run(qq.get_cookies_dict())
        assert result == {"uin": "123", "skey": "@abc"}

    def test_get_cookie_string_empty(self):
        """默认状态下 get_cookie_string 返回空字符串"""
        qq = QQLogin()
        import asyncio
        result = asyncio.run(qq.get_cookie_string())
        assert result == ""

    def test_get_cookie_string_with_cookies(self):
        """有 cookies 时返回正确格式的字符串"""
        qq = QQLogin()
        qq._cookies = [
            {"name": "uin", "value": "o123"},
            {"name": "skey", "value": "@test"},
        ]
        import asyncio
        result = asyncio.run(qq.get_cookie_string())
        assert "uin=o123" in result
        assert "skey=@test" in result
        assert "; " in result

    def test_close_no_browser(self):
        """close 在无浏览器时也不抛异常"""
        qq = QQLogin()
        import asyncio
        asyncio.run(qq.close())


class TestConstants:
    """登录模块常量测试"""

    def test_login_urls(self):
        """登录 URL 常量使用 HTTPS"""
        from auth.qq_login import QQ_LOGIN_URL, DNF_LOGIN_URL
        assert QQ_LOGIN_URL.startswith("https://")
        assert DNF_LOGIN_URL.startswith("https://")

    def test_login_url_uses_normal_appid(self):
        """登录 URL 使用普通游戏活动 appid（21000127/8）

        回归保护：曾误用心悦/安全管家的 appid=716027609&daid=383，
        导致二维码生成接口 ptqrshow 返回 403、页面显示"二维码失效"。
        """
        from auth.qq_login import QQ_LOGIN_URL
        assert "appid=21000127" in QQ_LOGIN_URL
        assert "daid=8" in QQ_LOGIN_URL
        assert "716027609" not in QQ_LOGIN_URL

    def test_djc_mall_url_is_https(self):
        """道聚城二次登录页使用 HTTPS"""
        qq = QQLogin()
        assert qq.DJC_MALL_URL.startswith("https://")
        assert "daoju.qq.com" in qq.DJC_MALL_URL


class TestLoginDjcSecondary:
    """道聚城二次登录测试"""

    @pytest.mark.asyncio
    async def test_success_captures_tokens(self):
        """跳转道聚城后从 cookie 捕获 openid/access_token"""
        qq = QQLogin()
        qq._page = FakeDjcPage()
        openid, access_token = await qq._login_djc_secondary(timeout=2)
        assert openid == "oid123"
        assert access_token == "tok123"
        assert qq._page.goto_calls == [qq.DJC_MALL_URL]

    @pytest.mark.asyncio
    async def test_no_page_returns_empty(self):
        """无 page 时直接返回空票据"""
        qq = QQLogin()
        qq._page = None
        openid, access_token = await qq._login_djc_secondary(timeout=2)
        assert openid == ""
        assert access_token == ""

    @pytest.mark.asyncio
    async def test_timeout_returns_empty(self):
        """超时未捕获到票据时返回空字符串"""
        qq = QQLogin()
        qq._page = FakeTimeoutDjcPage()
        openid, access_token = await qq._login_djc_secondary(timeout=1)
        assert openid == ""
        assert access_token == ""
        assert qq._page.goto_calls == [qq.DJC_MALL_URL]

    @pytest.mark.asyncio
    async def test_exception_returns_empty(self):
        """跳转抛异常时返回空票据（不向外抛）"""
        qq = QQLogin()

        class BoomPage:
            async def goto(self, url, **kwargs):
                raise RuntimeError("页面崩溃")

        qq._page = BoomPage()
        openid, access_token = await qq._login_djc_secondary(timeout=1)
        assert openid == ""
        assert access_token == ""


class TestLoginDjc:
    """独立道聚城授权（两步流程第二步）测试"""

    @pytest.mark.asyncio
    async def test_no_session_returns_none(self):
        """无已保存会话时返回 None 且不初始化浏览器"""
        qq = QQLogin()
        with patch("auth.qq_login.load_session", return_value=None), \
             patch.object(QQLogin, "_init_browser", new=AsyncMock()) as mock_init:
            result = await qq.login_djc()
        assert result is None
        mock_init.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_success_updates_and_saves_session(self):
        """授权成功：更新 openid/access_token/cookies 并保存"""
        saved = UserSession(
            qq_number="903467977",
            nick_name="kylo",
            cookies={"uin": "o0903467977", "skey": "@abc"},
        )
        qq = QQLogin()

        class FakePage:
            def __init__(self):
                self.cookies_list = [
                    {"name": "uin", "value": "o0903467977"},
                    {"name": "openid", "value": "oid_new"},
                    {"name": "access_token", "value": "tok_new"},
                ]
                self.context = SimpleNamespace(
                    add_cookies=AsyncMock(return_value=None),
                    cookies=AsyncMock(return_value=self.cookies_list),
                )

        with patch("auth.qq_login.load_session", return_value=saved), \
             patch.object(QQLogin, "_init_browser", new=AsyncMock()), \
             patch.object(
                 QQLogin, "_login_djc_secondary",
                 new=AsyncMock(return_value=("oid_new", "tok_new")),
             ), \
             patch("auth.qq_login.save_session") as mock_save, \
             patch.object(QQLogin, "close", new=AsyncMock()) as mock_close:
            qq._page = FakePage()
            result = await qq.login_djc()

        assert result is saved
        assert result.openid == "oid_new"
        assert result.access_token == "tok_new"
        assert result.cookies["openid"] == "oid_new"
        assert result.cookies["access_token"] == "tok_new"
        mock_save.assert_called_once_with(saved)
        mock_close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_failed_auth_returns_none(self):
        """授权未捕获票据：返回 None 且不修改会话"""
        saved = UserSession(qq_number="903467977", nick_name="kylo")
        qq = QQLogin()
        with patch("auth.qq_login.load_session", return_value=saved), \
             patch.object(QQLogin, "_init_browser", new=AsyncMock()), \
             patch.object(
                 QQLogin, "_login_djc_secondary",
                 new=AsyncMock(return_value=("", "")),
             ), \
             patch("auth.qq_login.save_session") as mock_save, \
             patch.object(QQLogin, "close", new=AsyncMock()) as mock_close:
            qq._page = SimpleNamespace(
                context=SimpleNamespace(
                    add_cookies=AsyncMock(return_value=None),
                    cookies=AsyncMock(return_value=[]),
                )
            )
            result = await qq.login_djc()

        assert result is None
        assert saved.openid == ""
        assert saved.access_token == ""
        mock_save.assert_not_called()
        mock_close.assert_awaited_once()


class TestWaitForLoginFrame:
    """道聚城登录 iframe 等待测试"""

    @pytest.mark.asyncio
    async def test_finds_ptlogin_frame_by_name(self):
        """通过 name=ptlogin_iframe 直接找到 frame"""
        qq = QQLogin()
        fake_frame = SimpleNamespace(name="ptlogin_iframe", url="https://xui.ptlogin2.qq.com/")
        qq._page = SimpleNamespace(frames=[fake_frame])
        result = await qq._wait_for_login_frame(timeout=1)
        assert result is fake_frame

    @pytest.mark.asyncio
    async def test_finds_ptlogin_frame_by_url(self):
        """通过 url 含 ptlogin 找到 frame"""
        qq = QQLogin()
        fake_frame = MagicMock()
        fake_frame.name = ""
        fake_frame.url = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin?..."
        qq._page = SimpleNamespace(frames=[fake_frame])
        result = await qq._wait_for_login_frame(timeout=1)
        assert result is fake_frame

    @pytest.mark.asyncio
    async def test_no_frame_returns_none(self):
        """找不到 iframe 时返回 None（不抛异常）"""
        qq = QQLogin()
        qq._page = SimpleNamespace(
            frames=[],
            wait_for_selector=AsyncMock(side_effect=TimeoutError("no")),
        )
        result = await qq._wait_for_login_frame(timeout=1)
        assert result is None


class TestPinLoginFrame:
    """道聚城登录框置顶放大测试"""

    @pytest.mark.asyncio
    async def test_pins_login_frame(self):
        """执行置顶 JS，使登录框固定且覆盖一切"""
        qq = QQLogin()
        qq._page = SimpleNamespace(
            evaluate=AsyncMock(return_value=None)
        )
        await qq._pin_login_frame()
        qq._page.evaluate.assert_awaited_once()
        js = qq._page.evaluate.await_args.args[0]
        assert "loginframe" in js
        assert "zIndex" in js
        assert "position = 'fixed'" in js.replace("el.style.position", "position") \
            or "fixed" in js

    @pytest.mark.asyncio
    async def test_no_page_noop(self):
        """无 page 时静默跳过"""
        qq = QQLogin()
        qq._page = None
        await qq._pin_login_frame()  # 不抛异常

    @pytest.mark.asyncio
    async def test_evaluate_failure_swallowed(self):
        """evaluate 异常被吞掉，不影响流程"""
        qq = QQLogin()
        qq._page = SimpleNamespace(
            evaluate=AsyncMock(side_effect=RuntimeError("boom"))
        )
        await qq._pin_login_frame()  # 不抛异常


class TestLoginFlow:
    """login() 完整流程测试（关注二次登录与自动关窗）"""

    @pytest.mark.asyncio
    async def test_login_success_closes_browser(self):
        """登录成功后自动关闭扫码窗口，并保存含 djc 票据的会话（auto_djc 模式）"""
        base_cookies = [
            {"name": "uin", "value": "o12345678"},
            {"name": "skey", "value": "@abc"},
        ]
        qq = QQLogin()

        async def fake_init_browser(self, headless=False):
            self._page = FakeDjcLoginPage(base_cookies)

        with patch.object(QQLogin, "_init_browser", new=fake_init_browser), \
             patch.object(QQLogin, "_wait_for_login", new=AsyncMock(return_value=True)), \
             patch.object(QQLogin, "_extract_nickname", new=AsyncMock(return_value="测试用户")), \
             patch("auth.qq_login.save_session") as mock_save, \
             patch.object(QQLogin, "close", new=AsyncMock()) as mock_close:
            session = await qq.login(force=True, auto_djc=True)

        assert session is not None
        assert session.qq_number == "12345678"
        # 道聚城二次登录已写入 openid/access_token
        assert session.openid == "oid999"
        assert session.access_token == "tok999"
        # 会话 Cookie 中包含道聚城票据
        assert session.cookies.get("openid") == "oid999"
        assert session.cookies.get("access_token") == "tok999"
        # 已持久化保存
        mock_save.assert_called_once_with(session)
        # 扫码窗口已关闭
        mock_close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_login_default_two_step_skips_djc(self):
        """默认两步模式：登录后不做道聚城授权，立即完成"""
        base_cookies = [
            {"name": "uin", "value": "o12345678"},
            {"name": "skey", "value": "@abc"},
        ]
        qq = QQLogin()

        async def fake_init_browser(self, headless=False):
            self._page = FakeDjcLoginPage(base_cookies)

        with patch.object(QQLogin, "_init_browser", new=fake_init_browser), \
             patch.object(QQLogin, "_wait_for_login", new=AsyncMock(return_value=True)), \
             patch.object(QQLogin, "_extract_nickname", new=AsyncMock(return_value="测试用户")), \
             patch("auth.qq_login.save_session") as mock_save, \
             patch.object(QQLogin, "close", new=AsyncMock()) as mock_close:
            session = await qq.login(force=True)

        assert session is not None
        assert session.qq_number == "12345678"
        # 两步模式不产生道聚城票据
        assert session.openid == ""
        assert session.access_token == ""
        assert session.cookies.get("openid") is None
        # 未跳转道聚城页面
        assert all("daoju" not in url for url in qq._page.goto_calls)
        mock_save.assert_called_once_with(session)
        mock_close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_login_success_uses_loaded_session_without_browser(self):
        """存在已保存会话时直接复用，不打开浏览器"""
        qq = QQLogin()
        saved = UserSession(qq_number="999", nick_name="旧会话")
        with patch("auth.qq_login.load_session", return_value=saved), \
             patch.object(QQLogin, "close", new=AsyncMock()) as mock_close, \
             patch.object(QQLogin, "_init_browser", new=AsyncMock()) as mock_init:
            session = await qq.login(force=False)

            assert session is saved
            mock_close.assert_not_awaited()
            # 不初始化浏览器
            mock_init.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_login_timeout_closes_browser(self):
        """登录超时也关闭浏览器并返回 None"""
        qq = QQLogin()

        async def fake_init_browser(self, headless=False):
            self._page = FakeDjcLoginPage([
                {"name": "uin", "value": "o12345678"},
            ])

        with patch.object(QQLogin, "_init_browser", new=fake_init_browser), \
             patch.object(QQLogin, "_wait_for_login", new=AsyncMock(return_value=False)), \
             patch.object(QQLogin, "close", new=AsyncMock()) as mock_close:
            session = await qq.login(force=True)

        assert session is None
        mock_close.assert_awaited_once()
