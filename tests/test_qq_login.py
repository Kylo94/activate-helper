"""auth/qq_login.py 单元测试"""

import pytest

from auth.qq_login import QQLogin, QQLoginError
from config import UserSession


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
