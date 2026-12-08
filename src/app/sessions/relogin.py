"""登录方式与 skey 失效自动重登。

登录方式按账号存进 ExtraCredential（Fernet 加密），取值如下：

- ``hybrid``（默认）：历史级联模式，失效时弹二维码让用户扫码。
- ``qr_login``：失效时直接扫码重登，不保存密码。
- ``auto_login``：历史账密模式，当前暂停自动重登，失效时同样弹二维码。
- ``by_hand``：历史手动模式，当前暂停自动重登，失效时同样弹二维码。

自动账密重登暂未启用（验证码/官网弹窗链路仍待完善）：检测到登录态失效后统一弹二维码。
已保存的密码与登录方式配置继续保留，待自动登录恢复后可直接复用，无需用户重新录入。

密码只以密文存在数据库（DNF_SECRET_KEY 派生的 Fernet 密钥），不写日志、
不回显到 UI/CLI。更换 DNF_SECRET_KEY 后密码无法解密，需重新录入。
"""

from __future__ import annotations

from app.accounts import clear_credential, get_account, get_credential, set_credential
from app.config import Settings
from app.http.tencent import qq_plain
from app.sessions.login_cancel import LoginCancel

LOGIN_MODE_KEY = "login_mode"
LOGIN_PASSWORD_KEY = "login_password"

MODES = ("hybrid", "qr_login", "auto_login", "by_hand")
DEFAULT_MODE = "hybrid"

# 自动账密重登暂未启用：登录失败统一弹二维码，后期恢复时只需改为 True。
AUTO_PASSWORD_RELOGIN_ENABLED = False

# 以下常量保留给后续恢复自动登录与兼容旧配置使用；当前流程不会走到账密重登。
PASSWORD_RELOGIN_MODES = frozenset({"hybrid", "auto_login"})
QR_FALLBACK_MODES = frozenset({"hybrid", "qr_login"})


def get_login_mode(account_id: int, settings: Settings) -> str:
    """读取账号登录方式；未配置或值非法时回退到扫码。"""
    try:
        value = get_credential(account_id, LOGIN_MODE_KEY, settings)
    except Exception:  # noqa: BLE001  凭证损坏按默认处理
        value = ""
    return value if value in MODES else DEFAULT_MODE


def set_login_mode(account_id: int, mode: str, settings: Settings) -> None:
    if mode not in MODES:
        raise ValueError(f"不支持的登录方式：{mode}，可选：{', '.join(MODES)}")
    set_credential(account_id, LOGIN_MODE_KEY, mode, settings)


def set_login_password(account_id: int, password: str, settings: Settings) -> None:
    """加密保存 QQ 密码（hybrid / auto_login 模式用于后台重登）。"""
    if not password:
        raise ValueError("密码不能为空")
    set_credential(account_id, LOGIN_PASSWORD_KEY, password, settings)


def clear_login_password(account_id: int, settings: Settings) -> None:
    del settings  # 兼容统一调用签名
    clear_credential(account_id, LOGIN_PASSWORD_KEY)


def has_login_password(account_id: int, settings: Settings) -> bool:
    """是否已保存密码（不解密、不回显明文）。"""
    try:
        return bool(get_credential(account_id, LOGIN_PASSWORD_KEY, settings))
    except Exception:  # noqa: BLE001
        return False


def auto_relogin(
    account_id: int,
    settings: Settings,
    cancel: LoginCancel | None = None,
) -> tuple[bool, str]:
    """用保存的密码自动账密重登，写回 QQ 域 skey。

    返回 ``(是否成功, 说明)``。仅 hybrid/auto_login 模式且有密码时才尝试；
    有头浏览器/验证码由 :func:`collect_by_password` 处理，容器内不支持。
    """
    if get_login_mode(account_id, settings) not in PASSWORD_RELOGIN_MODES:
        return False, "当前登录方式不支持账密重登"
    if not has_login_password(account_id, settings):
        return False, "当前模式需要 QQ 密码但未保存"
    account = get_account(account_id)
    if account is None:
        return False, "账号不存在"

    try:
        from app.accounts import save_cookies_for_account
        from app.sessions.password_login import collect_by_password

        password = get_credential(account_id, LOGIN_PASSWORD_KEY, settings)
        qq = qq_plain(account.uin or "")
        if not qq.isdigit():
            return False, "账号 uin 不是纯数字 QQ 号，无法账密登录"
        cookies = collect_by_password(
            qq, password, mode="normal", timeout=300, expected_uin=account.uin, cancel=cancel
        )
        uin = cookies.get("uin") or cookies.get("p_uin", "")
        if not uin:
            return False, "账密登录完成但未获取到 uin"
        save_cookies_for_account(account_id, uin, cookies, settings)
        return True, "账密自动重登成功"
    except Exception as exc:  # noqa: BLE001  统一转成可读原因
        return False, f"账密自动重登失败：{exc}"
