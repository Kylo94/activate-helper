"""main.py 单元测试"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from main import (
    show_identity_info, show_menu, do_login,
    has_djc_tokens, ensure_djc_tokens,
)
from config import UserSession, GameRole


class TestShowMenu:
    """主菜单展示测试"""

    def test_show_menu_prints_options(self, capsys):
        """show_menu 输出包含关键菜单项"""
        show_menu()
        captured = capsys.readouterr()
        output = captured.out
        assert "DNF 活动助手" in output
        assert "QQ扫码登录" in output
        assert "重新登录" in output
        assert "查看身份信息" in output
        assert "刷新角色列表" in output
        assert "清除登录状态" in output
        assert "退出" in output

    def test_show_menu_prints_separators(self, capsys):
        """show_menu 输出包含分隔线"""
        show_menu()
        captured = capsys.readouterr()
        assert "====" in captured.out


class TestShowIdentityInfo:
    """身份信息展示测试"""

    def test_basic_info(self, capsys):
        """展示基本身份信息（QQ号、昵称、角色数）"""
        session = UserSession(qq_number="123456789", nick_name="测试玩家")
        show_identity_info(session, [])
        captured = capsys.readouterr()
        output = captured.out
        assert "123456789" in output
        assert "测试玩家" in output
        assert "角色数量" in output
        assert "0" in output  # 0 个角色

    def test_with_openid(self, capsys):
        """展示包含 openid"""
        session = UserSession(
            qq_number="111", nick_name="玩家A", openid="test_openid_xxx"
        )
        show_identity_info(session, [])
        captured = capsys.readouterr()
        assert "test_openid_xxx" in captured.out

    def test_without_openid(self, capsys):
        """openid 为空时不显示"""
        session = UserSession(qq_number="111", nick_name="玩家A")
        show_identity_info(session, [])
        captured = capsys.readouterr()
        assert "OpenID" not in captured.out

    def test_no_roles_hint(self, capsys):
        """无角色时显示提示信息"""
        session = UserSession(qq_number="111", nick_name="玩家A")
        show_identity_info(session, [])
        captured = capsys.readouterr()
        assert "暂无角色数据" in captured.out

    def test_with_one_role(self, capsys):
        """展示单个角色信息"""
        session = UserSession(qq_number="111", nick_name="玩家A")
        roles = [
            GameRole(
                role_name="大号角色",
                area_name="广东1区",
                level=110,
                job_name="剑魂",
            )
        ]
        show_identity_info(session, roles)
        captured = capsys.readouterr()
        output = captured.out
        assert "大号角色" in output
        assert "广东1区" in output
        assert "110" in output
        assert "剑魂" in output
        assert "⭐" in output  # 第一个角色带星标

    def test_with_multiple_roles(self, capsys):
        """展示多个角色，第一个带星标"""
        session = UserSession(qq_number="111", nick_name="玩家A")
        roles = [
            GameRole(role_name="角色A", area_name="广东1区", level=110),
            GameRole(role_name="角色B", area_name="上海1区", level=85),
        ]
        show_identity_info(session, roles)
        captured = capsys.readouterr()
        output = captured.out
        assert "角色A" in output
        assert "角色B" in output
        assert "⭐" in output

    def test_role_without_job_name(self, capsys):
        """职业名为空时不显示职业行"""
        session = UserSession(qq_number="111", nick_name="玩家A")
        roles = [
            GameRole(role_name="无名角色", area_name="广东1区", level=1)
        ]
        show_identity_info(session, roles)
        captured = capsys.readouterr()
        assert "职业" not in captured.out


class TestDoLogin:
    """do_login 协程测试"""

    @pytest.mark.asyncio
    async def test_login_success(self):
        """登录成功返回 session"""
        mock_login = AsyncMock()
        mock_session = UserSession(qq_number="12345", nick_name="测试")
        mock_login.login = AsyncMock(return_value=mock_session)

        result = await do_login(mock_login, force=False)
        assert result is not None
        assert result.qq_number == "12345"
        mock_login.login.assert_awaited_once_with(force=False)

    @pytest.mark.asyncio
    async def test_login_force(self):
        """force=True 时传给 login"""
        mock_login = AsyncMock()
        mock_session = UserSession(qq_number="12345", nick_name="测试")
        mock_login.login = AsyncMock(return_value=mock_session)

        await do_login(mock_login, force=True)
        mock_login.login.assert_awaited_once_with(force=True)

    @pytest.mark.asyncio
    async def test_login_error_returns_none(self):
        """login 抛出 QQLoginError 时返回 None"""
        from auth.qq_login import QQLoginError

        mock_login = AsyncMock()
        mock_login.login = AsyncMock(side_effect=QQLoginError("登录失败"))

        result = await do_login(mock_login, force=False)
        assert result is None

    @pytest.mark.asyncio
    async def test_login_unexpected_error_raises(self):
        """login 抛出非 QQLoginError 时向上传播"""
        mock_login = AsyncMock()
        mock_login.login = AsyncMock(side_effect=RuntimeError("意外错误"))

        with pytest.raises(RuntimeError, match="意外错误"):
            await do_login(mock_login, force=False)


class TestHasDjcTokens:
    """has_djc_tokens 票据检查测试"""

    def test_session_with_field_tokens(self):
        """openid/access_token 在会话字段中"""
        session = UserSession(qq_number="1", openid="oid", access_token="tok")
        assert has_djc_tokens(session)

    def test_session_with_cookie_tokens(self):
        """票据在 cookie 中（旧会话格式）"""
        session = UserSession(
            qq_number="1",
            cookies={"openid": "oid", "access_token": "tok"},
        )
        assert has_djc_tokens(session)

    def test_session_without_tokens(self):
        """完全无票据"""
        assert not has_djc_tokens(UserSession(qq_number="1"))

    def test_partial_tokens(self):
        """只有 openid 没有 access_token"""
        session = UserSession(qq_number="1", openid="oid")
        assert not has_djc_tokens(session)


class TestEnsureDjcTokens:
    """ensure_djc_tokens 协程测试（两步流程第二步）"""

    @pytest.mark.asyncio
    async def test_has_tokens_returns_session_without_login(self):
        """已有票据时直接返回原会话，不触发授权"""
        session = UserSession(qq_number="1", openid="oid", access_token="tok")
        mock_qq_login = AsyncMock()
        mock_dnf_api = MagicMock()

        result = await ensure_djc_tokens(mock_qq_login, mock_dnf_api, session)

        assert result is session
        mock_qq_login.login_djc.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_missing_tokens_calls_login_djc(self):
        """缺票据时调用 login_djc 并将新会话同步到 DNFAPI"""
        session = UserSession(qq_number="1", nick_name="测试")
        new_session = UserSession(
            qq_number="1", nick_name="测试",
            openid="oid", access_token="tok",
            cookies={"openid": "oid", "access_token": "tok"},
        )
        mock_qq_login = AsyncMock()
        mock_qq_login.login_djc = AsyncMock(return_value=new_session)
        mock_dnf_api = MagicMock()

        result = await ensure_djc_tokens(mock_qq_login, mock_dnf_api, session)

        assert result is new_session
        mock_qq_login.login_djc.assert_awaited_once()
        mock_dnf_api.update_cookies.assert_called_once_with(new_session.cookie_string())
        mock_dnf_api.set_session.assert_called_once_with(new_session)

    @pytest.mark.asyncio
    async def test_login_djc_failed_returns_none(self):
        """授权失败时返回 None"""
        session = UserSession(qq_number="1")
        mock_qq_login = AsyncMock()
        mock_qq_login.login_djc = AsyncMock(return_value=None)
        mock_dnf_api = MagicMock()

        result = await ensure_djc_tokens(mock_qq_login, mock_dnf_api, session)

        assert result is None
