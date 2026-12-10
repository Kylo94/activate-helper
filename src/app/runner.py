"""执行引擎：把一次「账号 × 活动」的领取动作编排为一条运行记录。"""

import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from app.accounts import get_activity_extra, load_credentials_for_run
from app.activities.base import ActivityContext, ActivityResult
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
    """把活动执行结果映射为运行记录状态。"""
    if result.success:
        return STATUS_SKIPPED if result.skipped else STATUS_SUCCESS
    if _is_skip_category(result.category):
        return STATUS_SKIPPED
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


def preflight_session(*, account_id: int, settings: Settings) -> str:
    """执行前的登录态预检，返回空串表示通过，否则返回跳过原因。

    只读探测：复用 :func:`check_account_session` 的结果并写回 ``login_sessions``。
    仅当 skey / 道聚城 QC **明确判定失效**（invalid）时拦截；未导入凭证、网络
    异常导致的 unknown，以及助手票据失效，都不拦截——助手属纯凭证类登录态，
    不能让不依赖助手的活动被连带跳过（其失效结论仍进检测报告）。
    """
    try:
        result = check_account_session(account_id=account_id, settings=settings)
    except RunnerError as exc:
        return f"登录态检查失败：{exc}"
    # 助手失效只进检测报告，不拦截执行：它是纯凭证类登录态，
    # 不依赖助手的活动（如道聚城签到）不应被连带跳过。
    if STATUS_INVALID in (result.qc_status, result.skey_status):
        # hybrid/auto_login 模式：失效时后台账密重登一次再验证（无密码则跳过）
        if result.skey_status == STATUS_INVALID:
            try:
                from app.sessions.relogin import auto_relogin

                ok, detail = auto_relogin(account_id, settings)
                if ok:
                    result = check_account_session(account_id=account_id, settings=settings)
                    if STATUS_INVALID not in (result.qc_status, result.skey_status):
                        return ""
            except Exception:  # noqa: BLE001  自动重登失败按原提示处理
                detail = "自动重登异常"
            return (
                f"登录态已失效（{detail}）；"
                f"{relogin_hint(result)}。详情：{result.summary()}"
            )
        # 按失效的一侧给出针对性引导，避免"重扫 QQ 却发现 QC 仍失效"的反复挫败
        return f"登录态已失效：{relogin_hint(result)}。详情：{result.summary()}"
    return ""


def check_account_session(
    *,
    account_id: int,
    settings: Settings,
    on_progress: Callable[[str], None] | None = None,
) -> SessionCheckResult:
    """验证某账号的登录态是否仍有效，并把结果写回 login_sessions。

    ``on_progress`` 为可选阶段回调，CLI 不传时不输出阶段进度。
    """
    db = create_session()
    try:
        account, login_session = _load_account_and_session(db, account_id)
        if login_session is None:
            raise RunnerError("该账号未导入登录态，请先扫码登录(QQ)或导入 Cookie")
        try:
            skey = decrypt_secret(login_session.skey_enc, settings.secret_key)
        except Exception as exc:  # noqa: BLE001
            raise RunnerError("登录态解密失败，请重新导入登录态") from exc
        creds = load_credentials_for_run(account_id, settings)
        result = verify_login_session(
            login_session=login_session,
            uin=account.uin,
            skey=skey,
            djc_skey=_djc_skey_from_cookies(
                _decrypt_optional(login_session.cookies_enc, settings.secret_key), skey
            ),
            openid=_decrypt_optional(login_session.openid_enc, settings.secret_key),
            access_token=_decrypt_optional(
                login_session.access_token_enc, settings.secret_key
            ),
            helper_user_id=creds.get("helper_userId", ""),
            helper_token=creds.get("helper_token", ""),
            on_progress=on_progress,
        )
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
) -> ActivityContext:
    """构造一次活动执行（或调试）所需的上下文；调用方负责关闭 ctx。

    ``activity_code`` 非空时会把该账号为此活动配置的额外参数
    （``extra_json``）以 ``activity_extra.<key>`` 的形式合并进 credentials，
    供需要活动级参数的自定义活动读取。
    """
    account, login_session = _load_account_and_session(db, account_id)
    if login_session is None:
        raise RunnerError("该账号未导入登录态，请先执行 import-cookie 或 qr-login")
    try:
        skey = decrypt_secret(login_session.skey_enc, settings.secret_key)
    except Exception as exc:  # noqa: BLE001
        raise RunnerError("登录态解密失败，请重新导入登录态") from exc
    credentials = load_credentials_for_run(account_id, settings)
    if activity_code:
        for key, value in get_activity_extra(account_id, activity_code).items():
            # 转成字符串以兼容 credentials 的 dict[str, str] 契约
            credentials[f"activity_extra.{key}"] = str(value)

    return ActivityContext(
        account=account,
        uin=account.uin,
        skey=skey,
        openid=_decrypt_optional(login_session.openid_enc, settings.secret_key),
        access_token=_decrypt_optional(
            login_session.access_token_enc, settings.secret_key
        ),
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
) -> RunRecord:
    """执行一次领取并落库运行记录（独立数据库会话）。"""
    db = create_session()
    ctx: ActivityContext | None = None
    try:
        # 先校验账号/登录态，再创建运行记录，避免失败时留下脏记录
        ctx = build_activity_context(
            db, account_id, settings, activity_code=activity_code, on_step=on_step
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

        try:
            # 活动级重试：仅对明确的 NETWORK 错误重跑（HTTP 层已有请求级重试，
            # 这里兜住"整轮活动在半途断网"的情况）；其他错误立即落库。
            retry_notes: list[str] = []
            for attempt in range(settings.activity_retries):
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
                    break
                except ActivityError as exc:
                    if (
                        exc.kind == ErrorKind.NETWORK
                        and attempt < settings.activity_retries - 1
                    ):
                        delay = settings.retry_backoff * (2**attempt)
                        time.sleep(delay)
                        retry_notes.append(f"网络异常，{delay:.1f}s 后重试（第 {attempt + 1} 次）")
                        continue
                    record.status = (
                        STATUS_SKIPPED if exc.kind in _SKIP_KINDS else STATUS_FAILED
                    )
                    record.category = exc.kind.value
                    # 保留错误自带的步骤详情，再把重试记录附在后面
                    record.message = _compose_message(str(exc), exc.details + retry_notes)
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
