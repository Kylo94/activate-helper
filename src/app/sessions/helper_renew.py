"""助手票据静默续期：复用已保存的 QQ Connect 票据换 userId/token，无需重扫二维码。

前置条件：账号登录态中已保存扫码得到的助手专属 OAuth 票据
（``helper_openid`` / ``helper_access_token``；由助手 HTTP 扫码导入写入）。
不读取通用 ``openid`` / ``access_token``（那是道聚城/官网的 QC 登录态，
AppID 与助手不同，混用会互相覆盖）。失效时用助手专属票据重新调用
``/user/login``，并顺带用 ``/game/chatroles`` 补齐 ``helper_roleId``。
"""

from __future__ import annotations

import time

import requests

from app.accounts import get_account, load_session_cookies, merge_cookies, set_credential
from app.config import Settings
from app.http.tencent import DNF_HELPER_APPID, qq_plain
from app.sessions.qq_http_qr import (
    CREDENTIAL_ROLE_ID,
    CREDENTIAL_TOKEN,
    CREDENTIAL_USER_ID,
    build_session,
    describe_helper_result,
    exchange_helper_token,
    fetch_chat_roles,
    pick_main_role,
)


def renew_helper_tickets(
    account_id: int,
    settings: Settings,
    *,
    session: requests.Session | None = None,
) -> tuple[bool, str, dict[str, str]]:
    """尝试静默续期，返回 ``(是否成功, 说明, 已更新的凭证字典)``。"""
    cookies = load_session_cookies(account_id, settings)
    openid = cookies.get("helper_openid", "")
    access_token = cookies.get("helper_access_token", "")
    if not (openid and access_token):
        return (
            False,
            "未保存助手 QQ Connect 票据（helper_openid/helper_access_token），无法静默续期",
            {},
        )
    expires_at = cookies.get("helper_token_expires_at", "")
    if expires_at:
        try:
            expired = float(expires_at) <= time.time()
        except ValueError:
            expired = False
        if expired:
            return False, "助手 QQ Connect 票据已过期，请重新扫码登录助手", {}
    account = get_account(account_id)
    if account is None:
        return False, "账号不存在", {}

    owns_session = session is None
    sess = session or build_session(trust_env=settings.helper_qr_trust_env)
    try:
        result = exchange_helper_token(
            sess,
            {"openid": openid, "access_token": access_token},
            uin=account.uin,
        )
        code = result.get("returnCode")
        if code != 0:
            return (
                False,
                f"助手 /user/login 拒绝：returnCode={code} {result.get('returnMsg', '')}",
                {},
            )
        data = result.get("data")
        if not isinstance(data, dict):
            return (
                False,
                f"助手登录响应缺少 data（{describe_helper_result(result)}）",
                {},
            )
        user_id = str(data.get("userId") or "")
        token = str(data.get("token") or "")
        uin = str(data.get("uin") or "")
        if not (user_id and token):
            return (
                False,
                f"助手登录响应缺少 userId/token（{describe_helper_result(result)}）",
                {},
            )
        if account.uin and uin and qq_plain(uin) != qq_plain(account.uin):
            return False, f"续期票据属于 QQ {uin}，与账号 {account.uin} 不一致，拒绝写入", {}

        updated: dict[str, str] = {
            CREDENTIAL_USER_ID: user_id,
            CREDENTIAL_TOKEN: token,
        }
        try:
            roles = fetch_chat_roles(sess, user_id, token, uin or account.uin)
            role = pick_main_role(roles)
            if role and role.get("roleId"):
                updated[CREDENTIAL_ROLE_ID] = str(role["roleId"])
        except Exception:  # noqa: BLE001  角色补齐失败不影响 userId/token 续期
            pass
        for key, value in updated.items():
            set_credential(account_id, key, value, settings)
        # 确保助手专属 OAuth 票据仍在账号登录态里，供后续静默续期使用
        merge_cookies(
            account_id,
            {
                "helper_openid": openid,
                "helper_access_token": access_token,
                "helper_appid": cookies.get("helper_appid") or DNF_HELPER_APPID,
            },
            settings,
        )
        return True, f"已静默续期助手票据（userId={user_id[:8]}…）", updated
    except Exception as exc:  # noqa: BLE001  续期失败按原提示处理，不影响其它渠道
        return False, f"静默续期异常：{type(exc).__name__}: {exc}", {}
    finally:
        if owns_session:
            sess.close()
