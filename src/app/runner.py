"""执行引擎：把一次「账号 × 活动」的领取动作编排为一条运行记录。"""

import json
import time
from collections.abc import Callable, Collection

from sqlalchemy.orm import Session

from app.accounts import (
    get_activity_extra,
    load_credentials_for_run,
    load_session_cookies,
)
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import get_activity
from app.config import Settings
from app.core.timeutil import utcnow
from app.db import create_session
from app.http.client import HttpClient
from app.http.tencent import is_valid_device_id, make_device_id
from app.models import GameAccount, LoginSession, RunRecord
from app.security import decrypt_secret
from app.session_verify import (
    STATUS_INVALID,
    SessionCheckResult,
    relogin_hint,
    verify_login_session,
)

STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_SKIPPED = "skipped"  # 已领取 / 条件未达 / 未绑定角色 / 窗口外等可预期跳过
STATUS_FAILED = "failed"
STATUS_BLOCKED = "blocked"  # 警告：登录态失效，需要重新登录/导入对应登录态

# 这些分类表示"业务上没领到，但不是故障"，落库为 skipped 而非 failed
_SKIP_KINDS = frozenset({ErrorKind.ALREADY_DONE, ErrorKind.NOT_ELIGIBLE})

_MESSAGE_LIMIT = 2000


def _is_skip_category(category: str) -> bool:
    """分类是否属于可预期跳过（兼容空分类）。"""
    if not category:
        return False
    try:
        return ErrorKind(category) in _SKIP_KINDS
    except ValueError:
        return False


def _result_status(result: ActivityResult) -> str:
    """把活动执行结果映射为运行记录状态。

    - 成功：本次有实际领取/完成任务；
    - 跳过：流程正常但没有可领取奖励（已领取/条件不满足/未组队/资格不足等）；
    - 警告（blocked）：登录态失效；
    - 失败：能领但领取失败（在线时长不足/风控/服务异常等）。
    """
    if result.success:
        return STATUS_SKIPPED if result.skipped else STATUS_SUCCESS
    if _is_skip_category(result.category):
        return STATUS_SKIPPED
    if result.category == ErrorKind.LOGIN_INVALID.value:
        return STATUS_BLOCKED
    return STATUS_FAILED


class RunnerError(Exception):
    """无法开始执行（如账号不存在、未导入登录态、活动不存在）。"""


def _compose_message(message: str, details: list[str]) -> str:
    text = message
    if details:
        text = f"{text}｜" + "；".join(details)
    if len(text) > _MESSAGE_LIMIT:
        text = text[:_MESSAGE_LIMIT] + "…"
    return text


def _merge_step(
    steps: list[dict[str, str]], label: str, status: str, detail: str
) -> None:
    """按步骤名更新或追加一条执行明细，保留首次出现顺序。"""
    for step in steps:
        if step["label"] == label:
            step["status"] = status
            step["detail"] = detail
            return
    steps.append({"label": label, "status": status, "detail": detail})


def _load_account_and_session(
    db: Session, account_id: int
) -> tuple[GameAccount, LoginSession | None]:
    account = db.get(GameAccount, account_id)
    if account is None:
        raise RunnerError("账号不存在")
    login_session = (
        db.query(LoginSession)
        .filter(LoginSession.game_account_id == account.id)
        .one_or_none()
    )
    return account, login_session


def _decrypt_optional(encrypted: str | None, secret_key: str) -> str:
    if not encrypted:
        return ""
    try:
        return decrypt_secret(encrypted, secret_key)
    except Exception:  # noqa: BLE001  历史密文解密失败按缺失处理
        return ""


def _djc_skey_from_cookies(cookies_json: str, fallback_skey: str) -> str:
    """从完整 cookie JSON 里取道域 skey；老数据无 djc_skey 时回退到通用 skey。"""
    if cookies_json:
        try:
            import json

            cookies = json.loads(cookies_json)
            if isinstance(cookies, dict) and cookies.get("djc_skey"):
                return str(cookies["djc_skey"])
        except (ValueError, TypeError):
            pass
    return fallback_skey


def _ensure_device_id(db: Session, login_session: LoginSession) -> str:
    if login_session.device_id and is_valid_device_id(login_session.device_id):
        return login_session.device_id
    device_id = make_device_id()
    login_session.device_id = device_id
    db.flush()
    return device_id


_CHANNEL_STATUS_ATTR = {
    "skey": "skey_status",
    "qc": "qc_status",
    "helper": "helper_status",
}

# 服务端下发的收费活动可能缓存的是旧版插件（尚未声明 required_sessions），
# 这里按 code 兜底，保证热更新后老插件也能立即按新口径放行不依赖 skey 的活动。
_LEGACY_SESSION_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    "djc_daily_sign": ("qc",),
    "dnf_bbs_signin": (),
    "dnf_chronicle": ("helper", "qc"),
    "dnf_column_subscribe": ("helper", "qc"),
    "dnf_netbar_privilege": ("qc",),
    "dnf_sword_campaign": ("helper", "qc"),
    "kazan_milestone": ("qc",),
    "xinyue_battle_ground": ("qc",),
    "xinyue_escort": ("qc",),
    "xinyue_shangguang_cup": ("skey|qc",),
    "dnf_miracle_gift": ("skey|qc",),
    "dnf_cover_challenge": ("skey|qc",),
    "dnf_dengxianlu": ("skey|qc",),
    "dnf_luodiye": ("skey|qc",),
    "dnf_wegame_carnival": ("skey|qc",),
    "start_dnf_cloud_welfare": (),
}


def activity_session_requirements(
    activity_code: str, activity_cls: type[Activity] | None = None
) -> tuple[str, ...]:
    """取活动的登录渠道要求；旧版缓存插件按 code 兜底，未知活动保守按 skey。"""
    if activity_cls is None:
        try:
            activity_cls = type(get_activity(activity_code))
        except ValueError:
            return _LEGACY_SESSION_REQUIREMENTS.get(activity_code, ("skey",))
    if "required_sessions" in activity_cls.__dict__:
        return activity_cls.session_requirements()
    if "session_requirements" in activity_cls.__dict__:
        return activity_cls.session_requirements()
    return _LEGACY_SESSION_REQUIREMENTS.get(activity_code, activity_cls.session_requirements())


# 预检拦截原因里的登录态中文简称（与卡片标签一致，不直接暴露 skey/QC 代号）
_REQUIREMENT_LABELS = {
    "skey": "QQ 主态",
    "qc": "道聚城态",
    "helper": "助手态",
}


def requirement_label(item: str) -> str:
    """把 required_sessions 条目转成中文登录态说明（如 skey|qc → QQ 主态/道聚城态）。"""
    parts = [p for p in str(item).split("|") if p]
    return "/".join(_REQUIREMENT_LABELS.get(p, p) for p in parts) or str(item)


def session_block_reason(
    result: SessionCheckResult, requirements: tuple[str, ...]
) -> str:
    """按活动声明的所需渠道判定是否拦截，返回空串表示通过。

    只拦截**明确探测为 invalid** 的渠道；未导入凭证/网络异常导致的 unknown
    不拦截（活动自身会用 ``required_credentials`` 短路提示）。论坛、心悦、
    START、微信、COLG 等纯凭证渠道不参与这里判定，由活动自行校验。
    """
    blocked: list[str] = []
    for item in requirements:
        probed = [c for c in item.split("|") if c in _CHANNEL_STATUS_ATTR]
        if probed and all(
            str(getattr(result, _CHANNEL_STATUS_ATTR[c])) == STATUS_INVALID
            for c in probed
        ):
            blocked.append(item)
    if not blocked:
        return ""
    skey_required = any("skey" in item.split("|") for item in blocked)
    hint = relogin_hint(result, skey_required=skey_required)
    labels = "、".join(requirement_label(item) for item in blocked)
    hint_part = f"{hint}。" if hint else ""
    return f"登录态已失效（{labels}）：{hint_part}详情：{result.summary()}"


def preflight_session(
    *,
    account_id: int,
    settings: Settings,
    activity_code: str = "",
    result: SessionCheckResult | None = None,
) -> str:
    """执行前的登录态预检，返回空串表示通过，否则返回跳过原因。

    - 传入 ``activity_code`` 时只检查该活动声明的 ``required_sessions``：
      skey 失效不会再连带拦截道聚城签到、论坛签到、心悦/助手等不依赖 skey 的活动。
    - 不传 ``activity_code`` 时沿用旧的「skey / qc 任一失效即拦截」口径（兼容旧调用）。
    - ``result`` 可复用 :func:`check_account_session` 的结果，避免同账号重复探测。
    """
    if result is None:
        try:
            result = check_account_session(account_id=account_id, settings=settings)
        except RunnerError as exc:
            return f"登录态检查失败：{exc}"
    if activity_code:
        requirements = activity_session_requirements(activity_code)
    else:
        # 默认只检查道聚城态：QQ 主态是可选登录态，仅小酱油周礼包等显式声明的活动才拦截
        requirements = ("qc",)

    reason = session_block_reason(result, requirements)
    if not reason:
        return ""
    # 助手票据失效时先尝试复用 openid/access_token 静默续期，避免重扫二维码
    if result.helper_status == STATUS_INVALID and any(
        "helper" in item.split("|") for item in requirements
    ):
        try:
            from app.sessions.helper_renew import renew_helper_tickets

            ok, _detail, _ = renew_helper_tickets(account_id, settings)
            if ok:
                refreshed = check_account_session(
                    account_id=account_id,
                    settings=settings,
                    channels=("helper",),
                    baseline=result,
                )
                if not session_block_reason(refreshed, requirements):
                    return ""
                result = refreshed
                reason = session_block_reason(result, requirements)
        except Exception:  # noqa: BLE001  续期失败按原提示处理
            pass
    # skey 失效且该活动需要它时，尝试一次后台账密重登（当前默认停用，立即返回 False）
    if result.skey_status == STATUS_INVALID and any(
        "skey" in item.split("|") for item in requirements
    ):
        try:
            from app.sessions.relogin import auto_relogin

            ok, detail = auto_relogin(account_id, settings)
            if ok:
                refreshed = check_account_session(account_id=account_id, settings=settings)
                if not session_block_reason(refreshed, requirements):
                    return ""
                result = refreshed
            else:
                return (
                    f"登录态已失效（{detail}）；{relogin_hint(result, skey_required=True)}。"
                    f"详情：{result.summary()}"
                )
        except Exception:  # noqa: BLE001  自动重登失败按原提示处理
            return (
                f"登录态已失效（自动重登异常）；{relogin_hint(result, skey_required=True)}。"
                f"详情：{result.summary()}"
            )
    return reason


def check_account_session(
    *,
    account_id: int,
    settings: Settings,
    on_progress: Callable[[str], None] | None = None,
    channels: Collection[str] | None = None,
    baseline: SessionCheckResult | None = None,
) -> SessionCheckResult:
    """验证某账号的登录态是否仍有效，并把结果写回 login_sessions。

    ``on_progress`` 为可选阶段回调，CLI 不传时不输出阶段进度。
    ``channels`` 非空时只探测指定渠道，其余渠道沿用 ``baseline`` 的既有结论。
    """
    db = create_session()
    try:
        account, login_session = _load_account_and_session(db, account_id)
        had_session = login_session is not None
        if login_session is None:
            # 新建账号可能尚未登录任何渠道：用临时对象承载结果，不写库，
            # 仅检测已配置凭证的渠道（全部未登录时返回 absent 而不是报错）
            login_session = LoginSession(game_account_id=account_id)
        if had_session:
            try:
                skey = decrypt_secret(login_session.skey_enc, settings.secret_key)
            except Exception as exc:  # noqa: BLE001
                raise RunnerError("登录态解密失败，请重新导入登录态") from exc
        else:
            skey = ""
        creds = load_credentials_for_run(account_id, settings)
        # 登录态值也以扩展凭证合并视图兜底（某些历史写法只存在 cookies_enc 里）
        session_cookies = load_session_cookies(account_id, settings)
        result = verify_login_session(
            login_session=login_session,
            uin=account.uin,
            skey=skey or session_cookies.get("skey", ""),
            djc_skey=_djc_skey_from_cookies(
                _decrypt_optional(login_session.cookies_enc, settings.secret_key), skey
            )
            or session_cookies.get("djc_skey", ""),
            openid=_decrypt_optional(login_session.openid_enc, settings.secret_key)
            or session_cookies.get("openid", ""),
            access_token=_decrypt_optional(
                login_session.access_token_enc, settings.secret_key
            )
            or session_cookies.get("access_token", ""),
            helper_user_id=creds.get("helper_userId", ""),
            helper_token=creds.get("helper_token", ""),
            xy_openid=creds.get("xy_openid", ""),
            xy_token=creds.get("xy_token", ""),
            bbs_cookie=creds.get("bbs_cookie", ""),
            colg_cookie=creds.get("colg_cookie", ""),
            start_token=creds.get("start_token", ""),
            on_progress=on_progress,
            only_channels=channels,
            baseline=baseline,
        )
        if had_session:
            db.commit()
        return result
    finally:
        db.close()


def build_activity_context(
    db: Session,
    account_id: int,
    settings: Settings,
    *,
    activity_code: str = "",
    on_step: Callable[[str, str, str], None] | None = None,
    session_result: SessionCheckResult | None = None,
) -> ActivityContext:
    """构造一次活动执行（或调试）所需的上下文；调用方负责关闭 ctx。

    ``activity_code`` 非空时会把该账号为此活动配置的额外参数
    （``extra_json``）以 ``activity_extra.<key>`` 的形式合并进 credentials，
    供需要活动级参数的自定义活动读取。

    ``session_result`` 为最近一次登录态探测结果：若已明确判定 ``skey`` 失效，
    不再把旧 skey 传给认证层。AMS/IDE/Milo 的 ``resolve_ams_auth`` 只看 skey
    是否非空就会优先使用它，失效 skey 会让声明了 ``skey|qc`` 降级的活动仍走
    失效主态并返回 101 请先登录，QC 托管永远不生效（登仙路、绑定手机即此问题）。
    """
    account, login_session = _load_account_and_session(db, account_id)
    if login_session is None:
        raise RunnerError("该账号未导入登录态，请先执行 import-cookie 或 qr-login")
    try:
        skey = decrypt_secret(login_session.skey_enc, settings.secret_key)
    except Exception as exc:  # noqa: BLE001
        raise RunnerError("登录态解密失败，请重新导入登录态") from exc
    if session_result is not None and session_result.skey_status == STATUS_INVALID:
        skey = ""
    credentials = load_credentials_for_run(account_id, settings)
    session_cookies = load_session_cookies(account_id, settings)
    if activity_code:
        for key, value in get_activity_extra(account_id, activity_code).items():
            # 转成字符串以兼容 credentials 的 dict[str, str] 契约
            credentials[f"activity_extra.{key}"] = str(value)

    return ActivityContext(
        account=account,
        uin=account.uin,
        skey=skey,
        openid=_decrypt_optional(login_session.openid_enc, settings.secret_key)
        or session_cookies.get("openid", ""),
        access_token=_decrypt_optional(
            login_session.access_token_enc, settings.secret_key
        )
        or session_cookies.get("access_token", ""),
        cookies=_decrypt_optional(login_session.cookies_enc, settings.secret_key),
        djc_skey=_djc_skey_from_cookies(
            _decrypt_optional(login_session.cookies_enc, settings.secret_key), skey
        ),
        credentials=credentials,
        device_id=_ensure_device_id(db, login_session),
        platform=account.platform,
        timezone=settings.timezone,
        on_step=on_step,
        http=HttpClient(
            timeout=settings.http_timeout,
            retries=settings.http_retries,
            backoff=settings.retry_backoff,
        ),
    )


def run_activity_for_account(
    *,
    account_id: int,
    activity_code: str,
    settings: Settings,
    on_step: Callable[[str, str, str], None] | None = None,
    session_result: SessionCheckResult | None = None,
) -> RunRecord:
    """执行一次领取并落库运行记录（独立数据库会话）。"""
    db = create_session()
    ctx: ActivityContext | None = None
    steps: list[dict[str, str]] = []
    fallback_details: list[str] = []

    def capture_step(label: str, status: str, detail: str) -> None:
        _merge_step(steps, label, status, detail)
        if on_step is not None:
            on_step(label, status, detail)

    try:
        # 先校验账号/登录态，再创建运行记录，避免失败时留下脏记录
        ctx = build_activity_context(
            db,
            account_id,
            settings,
            activity_code=activity_code,
            on_step=capture_step,
            session_result=session_result,
        )
        try:
            activity = get_activity(activity_code)
        except ValueError as exc:
            raise RunnerError(str(exc)) from exc
        if not type(activity).is_available():
            raise RunnerError(
                f"活动「{activity.name}」当前不可用：{type(activity).unavailable_reason}"
            )
        window_status = type(activity).window_status(settings.timezone)
        if window_status in ("未开始", "已结束"):
            raise RunnerError(
                f"活动「{activity.name}」当前{window_status}（"
                f"{type(activity).start_time or '?'} ~ {type(activity).end_time or '?'}），跳过"
            )

        record = RunRecord(
            game_account_id=account_id,
            activity_code=activity_code,
            status=STATUS_RUNNING,
            started_at=utcnow(),
        )
        db.add(record)
        db.flush()
        # 立即提交「执行中」记录并释放 SQLite 写锁：活动执行期间包含大量网络等待，
        # 若事务一直挂到活动结束，并行执行的另一个账号写库会被 busy_timeout 拖死
        # （database is locked），导致整号被误判为登录态检查失败。
        db.commit()

        try:
            # 活动级重试：仅对明确的 NETWORK 错误重跑（HTTP 层已有请求级重试，
            # 这里兜住"整轮活动在半途断网"的情况）；其他错误立即落库。
            retry_notes: list[str] = []
            network_limit = settings.activity_retries
            requirements = activity_session_requirements(activity_code, type(activity))
            allow_helper_renew = bool(ctx.credentials.get("helper_userId")) and any(
                "helper" in item.split("|") for item in requirements
            )
            total_attempts = settings.activity_retries + (1 if allow_helper_renew else 0)
            renewed_once = False
            for attempt in range(total_attempts):
                try:
                    result = activity.run(ctx)
                    if retry_notes:
                        result.details = retry_notes + result.details
                    record.status = _result_status(result)
                    record.category = (
                        ""
                        if result.success
                        else (result.category or ErrorKind.SERVER.value)
                    )
                    record.message = _compose_message(result.message, result.details)
                    fallback_details = list(result.details)
                    break
                except ActivityError as exc:
                    if (
                        exc.kind == ErrorKind.NETWORK
                        and attempt < network_limit - 1
                    ):
                        delay = settings.retry_backoff * (2**attempt)
                        time.sleep(delay)
                        retry_notes.append(f"网络异常，{delay:.1f}s 后重试（第 {attempt + 1} 次）")
                        continue
                    if (
                        exc.kind == ErrorKind.LOGIN_INVALID
                        and allow_helper_renew
                        and not renewed_once
                    ):
                        # 先提交当前事务释放 SQLite 写锁，续期模块会另开会话写凭证
                        db.commit()
                        try:
                            from app.sessions.helper_renew import renew_helper_tickets

                            ok, detail, updated = renew_helper_tickets(
                                account_id, settings
                            )
                        except Exception:  # noqa: BLE001  续期失败按原错误落库
                            ok, detail, updated = False, "", {}
                        if ok:
                            renewed_once = True
                            ctx.credentials.update(updated)
                            retry_notes.append(f"助手登录态失效，{detail}，自动重试")
                            continue
                    if exc.kind == ErrorKind.LOGIN_INVALID:
                        record.status = STATUS_BLOCKED
                    elif exc.kind in _SKIP_KINDS:
                        record.status = STATUS_SKIPPED
                    else:
                        record.status = STATUS_FAILED
                    record.category = exc.kind.value
                    # 保留错误自带的步骤详情，再把重试记录附在后面
                    record.message = _compose_message(str(exc), exc.details + retry_notes)
                    fallback_details = list(exc.details) + retry_notes
                    break
                except Exception as exc:  # noqa: BLE001  活动实现不应让未捕获异常打穿
                    record.status = STATUS_FAILED
                    record.category = ErrorKind.INTERNAL.value
                    record.message = f"执行异常: {type(exc).__name__}: {exc}"
                    break
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
            record.finished_at = utcnow()
            persisted_steps = [s for s in steps if s["status"] != "running"]
            if not persisted_steps and fallback_details:
                # 纯 Python 适配器只写 details 文本、未上报步骤时，退化为逐条明细
                final_status = record.status or STATUS_FAILED
                persisted_steps = [
                    {"label": "步骤", "status": final_status, "detail": str(item)}
                    for item in fallback_details
                    if str(item).strip()
                ]
            record.details_json = (
                json.dumps(persisted_steps, ensure_ascii=False) if persisted_steps else None
            )
            db.commit()
            db.refresh(record)
        return record
    finally:
        if ctx is not None:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
        db.close()
