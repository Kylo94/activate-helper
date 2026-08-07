"""DNF活动助手（蚊子腿助手） - 主入口

功能：
1. QQ扫码登录，获取用户身份信息
2. 查询DNF角色列表、区服、等级等
3. （后续）自动领取活动奖励
"""

import asyncio
import logging

from auth.qq_login import QQLogin, QQLoginError
from api.dnf_api import DNFAPI, TokenExpiredError
from config import (
    load_session, clear_session,
    UserSession, GameRole, setup_logging,
)

logger = logging.getLogger(__name__)


async def do_login(qq_login: QQLogin, force: bool = False) -> UserSession | None:
    """执行 QQ 扫码登录（两步流程第一步，不做道聚城授权，快速完成）"""
    try:
        session = await qq_login.login(force=force)
        if session:
            logger.info("登录完成。获取角色请用【刷新角色列表】（首次需道聚城扫码授权）")
        return session
    except QQLoginError as e:
        logger.error("登录失败: %s", e)
        return None


def has_djc_tokens(session: UserSession) -> bool:
    """会话中是否已有道聚城登录票据（openid/access_token）"""
    openid = session.openid or session.cookies.get("openid", "")
    access_token = session.access_token or session.cookies.get("access_token", "")
    return bool(openid and access_token)


async def ensure_djc_tokens(
    qq_login: QQLogin, dnf_api: DNFAPI, session: UserSession
) -> UserSession | None:
    """确保会话含道聚城票据；缺失时执行道聚城授权（两步流程第二步）

    Returns:
        含票据的会话；授权失败返回 None
    """
    if has_djc_tokens(session):
        return session
    print("\n[提示] 缺少道聚城登录票据，需要完成道聚城扫码授权（与QQ登录不同，需再扫一次码）")
    new_session = await qq_login.login_djc()
    if not new_session:
        logger.warning("道聚城授权未完成，无法获取角色")
        return None
    dnf_api.update_cookies(new_session.cookie_string())
    dnf_api.set_session(new_session)
    return new_session


def show_identity_info(session: UserSession, roles: list[GameRole]):
    """显示用户身份信息"""
    print("\n" + "=" * 50)
    print("  用户身份信息")
    print("=" * 50)
    print(f"  QQ 号    : {session.qq_number}")
    print(f"  QQ 昵称  : {session.nick_name}")
    if session.openid:
        print(f"  OpenID   : {session.openid}")
    print(f"  角色数量  : {len(roles)}")
    print("-" * 50)

    if not roles:
        print("  (暂无角色数据，请先到DNF活动页面绑定大区角色)")
    else:
        for i, role in enumerate(roles, 1):
            marker = "  ⭐" if i == 1 else "    "
            print(f"  [{i}] {marker} {role.role_name}")
            print(f"       大区: {role.area_name}")
            print(f"       等级: Lv.{role.level}")
            if role.job_name:
                print(f"       职业: {role.job_name}")
            print()

    print("=" * 50)


def show_menu():
    """显示主菜单"""
    print("\n" + "=" * 50)
    print("  DNF 活动助手（蚊子腿助手）")
    print("=" * 50)
    print("  1. QQ扫码登录")
    print("  2. 重新登录（强制）")
    print("  3. 查看身份信息")
    print("  4. 刷新角色列表")
    print("  5. 清除登录状态")
    print("  0. 退出")
    print("=" * 50)


async def main():
    """主程序入口"""
    setup_logging()
    logger.info("DNF 活动助手启动中...")

    qq_login = QQLogin()
    dnf_api = DNFAPI()
    # 设置 Token 刷新回调：道聚城票据过期时重做道聚城授权（无需重登QQ）
    dnf_api.set_token_refresh_callback(
        lambda: qq_login.login_djc()
    )

    session: UserSession | None = None
    roles: list[GameRole] = []

    # 尝试加载已有会话
    try:
        saved = load_session()
        if saved and saved.qq_number:
            session = saved
            # 使用持久化保存的 Cookie 初始化 API，避免重启后取角色失败
            if session.cookies:
                dnf_api.update_cookies(session.cookie_string())
            dnf_api.set_session(session)
            logger.info(
                "已加载登录会话: %s (%s)",
                session.nick_name, session.qq_number,
            )
    except Exception:
        logger.warning("加载会话失败，将使用全新状态", exc_info=True)
        session = None

    try:
        while True:
            show_menu()
            try:
                choice = input("\n请选择操作: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break

            if choice == "1":
                # QQ扫码登录（两步流程第一步）
                session = await do_login(qq_login, force=False)
                if session:
                    dnf_api.update_cookies(session.cookie_string())
                    dnf_api.set_session(session)

            elif choice == "2":
                # 强制重新登录
                clear_session()
                session = await do_login(qq_login, force=True)
                if session:
                    dnf_api.update_cookies(session.cookie_string())
                    dnf_api.set_session(session)

            elif choice == "3":
                # 查看身份信息
                if not session:
                    print("\n[提示] 请先执行登录（选项1）")
                    continue
                show_identity_info(session, roles)

            elif choice == "4":
                # 刷新角色列表（两步流程第二步：必要时先做道聚城授权）
                if not session:
                    print("\n[提示] 请先执行登录（选项1）")
                    continue
                session = await ensure_djc_tokens(qq_login, dnf_api, session)
                if not session:
                    continue
                print("\n[刷新] 正在重新获取角色列表...")
                try:
                    roles = await dnf_api.get_user_game_roles()
                except TokenExpiredError:
                    logger.error("Token 已过期，请重新登录")
                    session = None
                    roles = []
                show_identity_info(session, roles)

            elif choice == "5":
                # 清除登录状态
                clear_session()
                session = None
                roles = []
                dnf_api.update_cookies("")
                dnf_api.set_session(UserSession())
                print("\n[清除] 登录状态已清除")

            elif choice == "0":
                print("\n[退出] 感谢使用 DNF 活动助手，再见！")
                break

            else:
                print("\n[错误] 无效的选择，请重新输入")

    except KeyboardInterrupt:
        print("\n\n[退出] 用户取消操作")
    except Exception:
        logger.exception("程序发生未预期的错误")
    finally:
        await qq_login.close()
        await dnf_api.close()
        logger.info("程序已退出")


def main_sync():
    """Console script 同步入口（pyproject.toml 的 dnf-helper）"""
    asyncio.run(main())


if __name__ == "__main__":
    main_sync()
