"""本地账号与登录态服务（供 CLI 调用）。"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import delete, select

from app.config import Settings
from app.db import create_session
from app.http.tencent import qq_plain
from app.models import (
    ActivitySetting,
    ExtraCredential,
    GameAccount,
    LoginSession,
    RunRecord,
)
from app.security import decrypt_secret, encrypt_secret


def normalize_uin(uin: str) -> str:
    cleaned = uin.strip()
    if not cleaned:
        return ""
    if not cleaned.lstrip("oOdD").isdigit():
        raise ValueError("uin 格式不正确（应为 cookie 中的 uin，如 o123456）")
    return cleaned


def parse_cookie_string(raw: str) -> dict[str, str]:
    """解析浏览器复制的 `k=v; k2=v2` 形式 cookie。"""
    result: dict[str, str] = {}
    for part in raw.split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key:
            result[key] = value
    return result


def list_accounts() -> list[GameAccount]:
    with create_session() as db:
        return list(db.execute(select(GameAccount).order_by(GameAccount.id)).scalars())


ACCOUNT_ORDER_FILENAME = "account_order.json"


def load_account_order() -> list[int]:
    """读取用户拖拽保存的账号展示顺序（账号 id 列表）；缺失/损坏返回空列表。"""
    from app.paths import user_data_dir

    try:
        raw = (user_data_dir() / ACCOUNT_ORDER_FILENAME).read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    order: list[int] = []
    for item in data:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in order:
            order.append(value)
    return order


def save_account_order(account_ids: Iterable[int]) -> list[int]:
    """保存账号展示顺序（忽略重复与非法值）；写入失败不抛错。"""
    from app.paths import user_data_dir

    order: list[int] = []
    for item in account_ids:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in order:
            order.append(value)
    try:
        path = user_data_dir() / ACCOUNT_ORDER_FILENAME
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(order), encoding="utf-8")
    except OSError:
        pass
    return order


def order_accounts[T](
    records: Iterable[T], key: Callable[[T], int] | None = None
) -> list[T]:
    """按用户保存的顺序排列（账号页拖拽/工作台总览共用）。

    未记录顺序的新账号按原相对顺序排在已记录账号之后；记录里已删除的
    账号 id 会被忽略。
    """
    items = list(records)
    get_id = key or (lambda item: int(item.id))  # type: ignore[attr-defined]
    order = load_account_order()
    if not order:
        return items
    rank = {aid: index for index, aid in enumerate(order)}
    fallback = len(order)
    return [
        item
        for _idx, item in sorted(
            enumerate(items),
            key=lambda pair: (
                rank.get(get_id(pair[1]), fallback + pair[0]),
                pair[0],
            ),
        )
    ]


def reorder_account_ids(
    current: Iterable[int], dragged: int, target: int
) -> list[int]:
    """把 ``dragged`` 移动到 ``target`` 之前并返回新顺序（非法/无变化原样返回）。"""
    order: list[int] = []
    for item in current:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value not in order:
            order.append(value)
    if dragged == target or dragged not in order or target not in order:
        return order
    order.remove(dragged)
    order.insert(order.index(target), dragged)
    return order


_MAIN_ACCOUNT_WORDS = ("大号", "主号", "主力", "主账号")
_SUB_ACCOUNT_WORDS = ("小号", "副号", "副账号", "马甲")


def account_priority(account: GameAccount) -> int:
    """账号名体现的主次关系：大号/主号 2，未标明 1，小号/副号 0。"""
    name = account.name or ""
    if any(word in name for word in _MAIN_ACCOUNT_WORDS):
        return 2
    if any(word in name for word in _SUB_ACCOUNT_WORDS):
        return 0
    return 1


def sort_accounts_by_priority(accounts: Iterable[GameAccount]) -> list[GameAccount]:
    """配置账号默认顺序：大号/主号优先，同级按创建先后顺序（id 升序）。"""
    return sorted(accounts, key=lambda a: (-account_priority(a), a.id))


def default_config_account_id(
    accounts: Iterable[GameAccount] | None = None,
    allowed_ids: Iterable[int] | None = None,
) -> int | None:
    """默认配置账号：有大号/主号时优先，否则按创建先后顺序取第一个。"""
    pool = list(accounts) if accounts is not None else list_accounts()
    if allowed_ids is not None:
        allowed = {int(i) for i in allowed_ids}
        pool = [a for a in pool if a.id in allowed]
    ordered = sort_accounts_by_priority(pool)
    return ordered[0].id if ordered else None


def get_account(account_id: int) -> GameAccount | None:
    with create_session() as db:
        return db.get(GameAccount, account_id)


DEFAULT_ROLE_KEYS = (
    "role_id",
    "role_name",
    "service_id",
    "service_name",
    "area_id",
    "area_name",
    "role_job",
    "role_level",
    "checkparam",
    "md5str",
)


def get_default_role(account_id: int) -> dict[str, str] | None:
    """读取账号级默认 DNF 角色；未设置或数据损坏时返回 None。"""
    with create_session() as db:
        row = db.get(GameAccount, account_id)
        raw = row.default_role_json if row is not None else None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    return {key: str(data.get(key) or "") for key in DEFAULT_ROLE_KEYS}


def save_default_role(account_id: int, role: dict[str, str]) -> None:
    """保存账号级默认 DNF 角色（自选大区/全服扫描结果）。"""
    cleaned = {key: str(role.get(key) or "").strip() for key in DEFAULT_ROLE_KEYS}
    if not (cleaned["role_id"] and cleaned["service_id"]):
        raise ValueError("默认角色必须提供 role_id 与 service_id")
    with create_session() as db:
        row = db.get(GameAccount, account_id)
        if row is None:
            raise ValueError(f"账号 #{account_id} 不存在")
        row.default_role_json = json.dumps(cleaned, ensure_ascii=False)
        db.commit()


def clear_default_role(account_id: int) -> None:
    """清除账号级默认角色，恢复从道聚城绑定角色读取。"""
    with create_session() as db:
        row = db.get(GameAccount, account_id)
        if row is None:
            raise ValueError(f"账号 #{account_id} 不存在")
        row.default_role_json = None
        db.commit()


def _encrypt_cookies(cookies: dict[str, str], settings: Settings) -> dict[str, str | None]:
    key = settings.secret_key
    return {
        "skey_enc": encrypt_secret(cookies.get("skey", ""), key),
        "pskey_enc": encrypt_secret(cookies["p_skey"], key)
        if cookies.get("p_skey")
        else None,
        "openid_enc": encrypt_secret(cookies["openid"], key)
        if cookies.get("openid")
        else None,
        "access_token_enc": encrypt_secret(cookies["access_token"], key)
        if cookies.get("access_token")
        else None,
        "cookies_enc": encrypt_secret(json.dumps(cookies, ensure_ascii=False), key),
    }


def save_cookies(account_id: int, cookies: dict[str, str], settings: Settings) -> None:
    """覆盖账号登录态，保留已生成的设备指纹。"""
    encrypted = _encrypt_cookies(cookies, settings)
    with create_session() as db:
        session = db.execute(
            select(LoginSession).where(LoginSession.game_account_id == account_id)
        ).scalar_one_or_none()
        if session is None:
            session = LoginSession(
                game_account_id=account_id,
                skey_enc=encrypted["skey_enc"] or "",
                pskey_enc=encrypted["pskey_enc"],
                openid_enc=encrypted["openid_enc"],
                access_token_enc=encrypted["access_token_enc"],
                cookies_enc=encrypted["cookies_enc"],
                status="unknown",
            )
            db.add(session)
        else:
            session.skey_enc = encrypted["skey_enc"] or ""
            session.pskey_enc = encrypted["pskey_enc"]
            session.openid_enc = encrypted["openid_enc"]
            session.access_token_enc = encrypted["access_token_enc"]
            session.cookies_enc = encrypted["cookies_enc"]
            session.status = "unknown"
            session.status_message = None
            session.last_check_at = None
        db.commit()


def merge_cookies(account_id: int, cookies: dict[str, str], settings: Settings) -> None:
    """把新凭证合并进账号已有 cookie，不覆盖未提供的 skey/QC 字段。"""
    if get_account(account_id) is None:
        raise ValueError(f"账号 #{account_id} 不存在")

    existing: dict[str, str] = {}
    with create_session() as db:
        row = db.execute(
            select(LoginSession).where(LoginSession.game_account_id == account_id)
        ).scalar_one_or_none()
        if row is not None and row.cookies_enc:
            try:
                loaded = json.loads(decrypt_secret(row.cookies_enc, settings.secret_key))
                if isinstance(loaded, dict):
                    existing = {str(k): str(v) for k, v in loaded.items()}
            except (ValueError, TypeError):
                existing = {}

    merged = {**existing, **cookies}
    save_cookies(account_id, merged, settings)


_QC_COOKIE_NAMES = ("openid", "access_token", "refresh_token", "acctype", "appid")
_QQ_ID_COOKIE_NAMES = ("uin", "p_uin", "superuin")
# 道聚城域 skey 单独存，避免覆盖 QQ(dnf.qq.com) 域 skey —— 两个域不能混用。
# 老数据只有 skey，p_tk 派生时回退到 skey，兼容已导入账号。
_DJC_SKEY_KEY = "djc_skey"
_DJC_PSKEY_KEY = "djc_p_skey"


def _same_qq(left: str, right: str) -> bool:
    """账号一致性比较必须忽略前导 0（cookie uin 常写成 o0903467977）。"""
    return qq_plain(left) == qq_plain(right)


def _load_cookies(account_id: int, settings: Settings) -> dict[str, str]:
    with create_session() as db:
        row = db.execute(
            select(LoginSession).where(LoginSession.game_account_id == account_id)
        ).scalar_one_or_none()
        if row is None or not row.cookies_enc:
            return {}
        try:
            loaded = json.loads(decrypt_secret(row.cookies_enc, settings.secret_key))
        except (ValueError, TypeError):
            return {}
        if not isinstance(loaded, dict):
            return {}
        return {str(key): str(value) for key, value in loaded.items()}


def merge_qc_cookies(
    account_id: int,
    cookies: dict[str, str],
    settings: Settings,
    *,
    include_skey: bool = False,
) -> None:
    """合并 QC 凭证；任何 QQ 标识不匹配都拒绝，避免账号串号。

    ``include_skey=True`` 用于道聚城商城登录：该页面同时下发道域 skey，
    签到用 p_tk 必须由这份 skey 派生，不能继续用 dnf.qq.com 的 skey。
    道域 skey 单独存为 ``djc_skey`` / ``djc_p_skey``，不再覆盖 QQ 域 skey。
    """
    account = get_account(account_id)
    if account is None:
        raise ValueError(f"账号 #{account_id} 不存在")

    cookie_names = _QC_COOKIE_NAMES
    qc_cookies = {key: cookies[key] for key in cookie_names if cookies.get(key)}
    if include_skey:
        if cookies.get("skey"):
            qc_cookies[_DJC_SKEY_KEY] = cookies["skey"]
        if cookies.get("p_skey"):
            qc_cookies[_DJC_PSKEY_KEY] = cookies["p_skey"]
    if not (qc_cookies.get("openid") and qc_cookies.get("access_token")):
        raise ValueError("cookie 中必须包含 openid 和 access_token")

    qq_ids = [cookies[key] for key in _QQ_ID_COOKIE_NAMES if cookies.get(key)]
    if account.uin:
        for value in qq_ids:
            if not _same_qq(value, account.uin):
                raise ValueError(
                    f"道聚城登录的 QQ 与账号 #{account_id} 不一致："
                    f"账号为 {account.uin}，浏览器为 {value}"
                )
    elif qq_ids:
        # 仅名称创建的账号首次补录登录态时，顺带把 QQ 号填上
        _set_account_uin(account_id, qq_ids[0])

    merge_cookies(account_id, qc_cookies, settings)


def load_session_cookies(account_id: int, settings: Settings) -> dict[str, str]:
    """读取账号登录态里的 cookie 明文（uin/skey/openid/access_token 等）。

    登录态与扩展凭证分表存储：前者在 LoginSession（加密），后者在 ExtraCredential。
    UI 判断渠道就绪度需要把两者合并成一份视图。
    """
    return _load_cookies(account_id, settings)


def get_djc_skey(account_id: int, settings: Settings) -> str:
    """取道聚城域 skey 用于派生 p_tk；老数据回退到通用 skey。"""
    cookies = _load_cookies(account_id, settings)
    return cookies.get(_DJC_SKEY_KEY) or cookies.get("skey", "")


def clear_qc_cookies(account_id: int, settings: Settings) -> None:
    """清除账号的 QC 凭证，保留 skey 与设备指纹。"""
    if get_account(account_id) is None:
        raise ValueError(f"账号 #{account_id} 不存在")
    cookies = _load_cookies(account_id, settings)
    removable = _QC_COOKIE_NAMES + tuple(
        key for key in _QQ_ID_COOKIE_NAMES if key != "uin"
    )
    for key in removable:
        cookies.pop(key, None)
    save_cookies(account_id, cookies, settings)


def _set_account_uin(account_id: int, uin: str) -> None:
    try:
        normalized = normalize_uin(uin)
    except ValueError:
        return  # 顺带补填，格式异常不影响主流程
    if not normalized:
        return
    with create_session() as db:
        account = db.get(GameAccount, account_id)
        if account is not None:
            account.uin = normalized
            db.commit()


def fill_account_uin(account_id: int, uin: str) -> None:
    """账号尚未记录 QQ 号时，用扫码/登录得到的 uin 补填；已有值不覆盖。

    仅按名称创建的账号在首次登录后即可补全 QQ 号，后续扫码串号校验
    （expected_uin）与账号展示都能生效；uin 格式异常时静默跳过。
    """
    account = get_account(account_id)
    if account is None or account.uin:
        return
    _set_account_uin(account_id, uin)


def create_account(*, name: str) -> int:
    """仅按名称建号，登录态留空，稍后可通过扫码或导入补充。"""
    name = name.strip()
    if not name:
        raise ValueError("账号名不能为空")
    with create_session() as db:
        existing = db.execute(
            select(GameAccount).where(GameAccount.name == name)
        ).scalar_one_or_none()
        if existing is not None:
            raise ValueError(f"账号「{name}」已存在")
        account = GameAccount(name=name, uin="")
        db.add(account)
        db.commit()
        return account.id


def save_cookies_for_account(
    account_id: int, uin: str, cookies: dict[str, str], settings: Settings
) -> int:
    """把扫码得到的 QQ 登录态合并进已有账号，不碰道聚城 QC 凭证。

    QQ 扫码只负责 uin/skey 一侧；若用它拿到的一整包 cookie 覆盖账号，
    之前导入的 openid/access_token 会被清掉，导致验证时道聚城失效。
    """
    account = get_account(account_id)
    if account is None:
        raise ValueError(f"账号 #{account_id} 不存在")
    normalized = normalize_uin(uin)
    if not normalized:
        raise ValueError("扫码结果中没有 uin，无法保存")
    if account.uin and not _same_qq(account.uin, normalized):
        raise ValueError(
            f"扫码账号与账号 #{account_id} 不一致："
            f"账号为 {account.uin}，扫码为 {normalized}"
        )
    if not account.uin:
        _set_account_uin(account_id, normalized)
    qq_cookies = {key: value for key, value in cookies.items() if key not in _QC_COOKIE_NAMES}
    merge_cookies(account_id, qq_cookies, settings)
    return account_id


def upsert_account_with_cookies(
    *, name: str, uin: str, cookies: dict[str, str], settings: Settings
) -> int:
    """按账号名创建或更新账号，并写入登录态，返回账号 id。"""
    name = name.strip()
    uin = normalize_uin(uin)
    if not name:
        raise ValueError("账号名不能为空")

    with create_session() as db:
        account = db.execute(
            select(GameAccount).where(GameAccount.name == name)
        ).scalar_one_or_none()
        if account is None:
            account = GameAccount(name=name, uin=uin)
            db.add(account)
            db.flush()
        else:
            account.uin = uin
        account_id = account.id
        db.commit()

    # 同名账号再次导入时按字段合并，避免把此前拿到的 QC 登录态冲掉
    merge_cookies(account_id, cookies, settings)
    return account_id


def delete_account(account_id: int) -> bool:
    with create_session() as db:
        account = db.get(GameAccount, account_id)
        if account is None:
            return False
        db.execute(delete(LoginSession).where(LoginSession.game_account_id == account_id))
        db.execute(delete(ActivitySetting).where(ActivitySetting.game_account_id == account_id))
        db.execute(delete(RunRecord).where(RunRecord.game_account_id == account_id))
        db.execute(delete(ExtraCredential).where(ExtraCredential.game_account_id == account_id))
        db.delete(account)
        db.commit()
        return True


# ---- 扩展凭证：论坛 Cookie / 助手三件套 / 心悦票据等独立登录态 ----

def set_credential(account_id: int, key: str, value: str, settings: Settings) -> None:
    """写入或覆盖账号的一条扩展凭证。"""
    if get_account(account_id) is None:
        raise ValueError(f"账号 #{account_id} 不存在")
    key = key.strip()
    if not key:
        raise ValueError("凭证名不能为空")
    with create_session() as db:
        row = db.execute(
            select(ExtraCredential).where(
                ExtraCredential.game_account_id == account_id,
                ExtraCredential.key == key,
            )
        ).scalar_one_or_none()
        encrypted = encrypt_secret(value, settings.secret_key)
        if row is None:
            db.add(
                ExtraCredential(
                    game_account_id=account_id, key=key, value_enc=encrypted
                )
            )
        else:
            row.value_enc = encrypted
        db.commit()


def get_credential(account_id: int, key: str, settings: Settings) -> str:
    """读取一条扩展凭证的明文；不存在或解密失败返回空串。"""
    with create_session() as db:
        row = db.execute(
            select(ExtraCredential).where(
                ExtraCredential.game_account_id == account_id,
                ExtraCredential.key == key,
            )
        ).scalar_one_or_none()
        if row is None:
            return ""
        try:
            return decrypt_secret(row.value_enc, settings.secret_key)
        except Exception:  # noqa: BLE001  历史密文损坏按空值处理
            return ""


def clear_credential(account_id: int, key: str) -> bool:
    """删除一条扩展凭证，返回是否删到。"""
    with create_session() as db:
        existing = db.execute(
            select(ExtraCredential.id).where(
                ExtraCredential.game_account_id == account_id,
                ExtraCredential.key == key,
            )
        ).scalar_one_or_none()
        if existing is None:
            return False
        db.execute(
            delete(ExtraCredential).where(ExtraCredential.id == existing)
        )
        db.commit()
        return True


_SENSITIVE_CREDENTIAL_KEYS = frozenset({"login_password"})


def list_credentials(account_id: int, settings: Settings) -> dict[str, str]:
    """列出账号扩展凭证（解密后的明文）。敏感字段（如登录密码）不出现在列表里。"""
    with create_session() as db:
        rows = db.execute(
            select(ExtraCredential).where(ExtraCredential.game_account_id == account_id)
        ).scalars()
        result: dict[str, str] = {}
        for row in rows:
            if row.key in _SENSITIVE_CREDENTIAL_KEYS:
                continue
            try:
                result[row.key] = decrypt_secret(row.value_enc, settings.secret_key)
            except Exception:  # noqa: BLE001  历史密文损坏按空值处理
                result[row.key] = ""
        return result


def load_credentials_for_run(account_id: int, settings: Settings) -> dict[str, str]:
    """供 runner 注入活动上下文的扩展凭证（解密失败按缺失处理）。"""
    return list_credentials(account_id, settings)


def clear_records(account_id: int | None = None) -> int:
    """清理运行记录；指定账号时只清理该账号，返回删除条数。"""
    with create_session() as db:
        select_statement = select(RunRecord)
        delete_statement = delete(RunRecord)
        if account_id is not None:
            select_statement = select_statement.where(
                RunRecord.game_account_id == account_id
            )
            delete_statement = delete_statement.where(
                RunRecord.game_account_id == account_id
            )
        count = len(list(db.execute(select_statement).scalars()))
        db.execute(delete_statement)
        db.commit()
        return count


def set_activity_enabled(account_id: int, activity_code: str, enabled: bool) -> None:
    with create_session() as db:
        row = db.execute(
            select(ActivitySetting).where(
                ActivitySetting.game_account_id == account_id,
                ActivitySetting.activity_code == activity_code,
            )
        ).scalar_one_or_none()
        if row is None:
            row = ActivitySetting(
                game_account_id=account_id,
                activity_code=activity_code,
                enabled=enabled,
            )
            db.add(row)
        else:
            row.enabled = enabled
        db.commit()


def sync_enabled_activities(codes: Iterable[str]) -> None:
    """把工作台的共享勾选同步到所有账号的启用活动表。

    工作台一次勾选对所有运行账号生效，但 CLI ``run`` / 每日补跑读的是
    ``activity_settings.enabled``；若勾选只存在 UI 会话里，定时任务会看到
    空启用清单而什么都不执行。这里把两份状态对齐，内容一致时不写库。
    """
    wanted = {str(code) for code in codes if code}
    with create_session() as db:
        account_ids = list(db.execute(select(GameAccount.id)).scalars())
        rows = list(db.execute(select(ActivitySetting)).scalars())
        existing = {(row.game_account_id, row.activity_code) for row in rows}
        changed = False
        for row in rows:
            want = row.activity_code in wanted
            if bool(row.enabled) != want:
                row.enabled = want
                changed = True
        for account_id in account_ids:
            for code in wanted:
                if (account_id, code) not in existing:
                    db.add(
                        ActivitySetting(
                            game_account_id=account_id,
                            activity_code=code,
                            enabled=True,
                        )
                    )
                    changed = True
        if changed:
            db.commit()


def set_activity_extra(account_id: int, activity_code: str, extra: dict[str, Any]) -> None:
    """写入「账号 × 活动」的额外配置（JSON 对象），供活动执行时读取。

    典型用途：需要活动级参数的自定义活动（如兑换商品 ID），
    避免把这些一次性参数塞进全局凭证表。
    """
    with create_session() as db:
        row = db.execute(
            select(ActivitySetting).where(
                ActivitySetting.game_account_id == account_id,
                ActivitySetting.activity_code == activity_code,
            )
        ).scalar_one_or_none()
        if row is None:
            row = ActivitySetting(
                game_account_id=account_id,
                activity_code=activity_code,
                enabled=False,
                extra_json=json.dumps(extra, ensure_ascii=False),
            )
            db.add(row)
        else:
            # 仅更新 extra，不动 enabled，避免误改用户启停状态
            row.extra_json = json.dumps(extra, ensure_ascii=False)
        db.commit()


def get_activity_extra(account_id: int, activity_code: str) -> dict[str, Any]:
    """读取活动的额外配置；未设置或格式损坏时返回空字典（不抛错）。"""
    with create_session() as db:
        raw = db.execute(
            select(ActivitySetting.extra_json).where(
                ActivitySetting.game_account_id == account_id,
                ActivitySetting.activity_code == activity_code,
            )
        ).scalar_one_or_none()
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def enabled_activity_codes(account_id: int) -> list[str]:
    with create_session() as db:
        rows = db.execute(
            select(ActivitySetting.activity_code).where(
                ActivitySetting.game_account_id == account_id,
                ActivitySetting.enabled.is_(True),
            )
        ).scalars()
        return list(rows)
