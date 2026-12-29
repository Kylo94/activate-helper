"""心悦战场本地组队的 UI 服务层。

负责三件事：识别当前账号是否已加入队伍、筛选本地可组队队友、以及
「先检测双方登录态 → 队长建队写缓存 → 队友按缓存加入」的完整绑定流程。
所有官方 WPE 请求都通过各自的 ``ActivityContext`` 发出，互不代持登录态。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from app import escort_team
from app.accounts import (
    clear_credential,
    get_account,
    list_accounts,
    list_credentials,
    set_credential,
)
from app.activities.base import ActivityContext
from app.config import Settings
from app.db import create_session
from app.runner import build_activity_context, check_account_session
from app.services.role_binding import DnfRole
from app.session_verify import STATUS_INVALID, STATUS_OK

# 候选账号体检为只读探测，允许适度并发；不依赖 UI services 以免循环导入
_CANDIDATE_CONCURRENCY = 4


@dataclass
class EscortTeamStatus:
    """一个账号当前的心悦战场队伍状态。"""

    in_team: bool
    team_code: str = ""
    detail: str = ""


@dataclass
class EscortPartnerCandidate:
    """本地账号能否作为固定队队友。"""

    account_id: int
    name: str
    ready: bool
    reason: str
    same_team: bool = False


class EscortTeamBindError(Exception):
    """本地组队绑定失败，携带用户可读原因。"""


class EscortTeamActionError(Exception):
    """单账号加入/创建队伍失败，携带用户可读原因。"""


@dataclass
class EscortTeamCreateResult:
    """创建队伍的结果。"""

    team_code: str
    created: bool
    message: str = ""


def _escort_context(account_id: int, settings: Settings) -> ActivityContext:
    """构造活动上下文；调用方负责在 finally 里 close()。"""
    with create_session() as db:
        return build_activity_context(db, account_id, settings)


def _resolve_role(ctx: ActivityContext) -> DnfRole | None:
    from app.activities.ide import IdeClient
    from app.services.role_binding import RoleBindingService

    probe = IdeClient(
        http=ctx.http,
        activity_id="",
        act_url="",
        uin=ctx.uin,
        skey=ctx.skey,
        device_id=ctx.device_id or "xinyue",
        details=[],
    )
    return RoleBindingService(ctx, probe).resolve_role()


class _ProbeCache:
    """一次弹窗快照内共享登录态与队伍状态探测结果，避免重复网络请求。

    官方 131104/131114 接口有 2 秒节流（见 ``escort_team.SLOW_FLOWS``），
    ``check_account_session`` 也会逐渠道发只读探测；同一账号若重复探测，
    打开设置弹窗的等待时间会成倍放大。
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._readiness: dict[int, tuple[bool, str]] = {}
        self._status: dict[int, EscortTeamStatus] = {}

    def get_readiness(self, account_id: int) -> tuple[bool, str] | None:
        with self._lock:
            return self._readiness.get(account_id)

    def set_readiness(self, account_id: int, value: tuple[bool, str]) -> None:
        with self._lock:
            self._readiness[account_id] = value

    def get_status(self, account_id: int) -> EscortTeamStatus | None:
        with self._lock:
            return self._status.get(account_id)

    def set_status(self, account_id: int, value: EscortTeamStatus) -> None:
        with self._lock:
            self._status[account_id] = value


def _readiness(account_id: int, settings: Settings) -> tuple[bool, str]:
    """检查心悦战场所需登录态：道聚城 QC + 心悦票据。

    心悦战场接口只使用心悦票据（xy_openid/xy_token）与道聚城 QC，
    不依赖 QQ 主态 skey；因此 skey 失效/为空不再拦截组队与建队。
    """
    creds = list_credentials(account_id, settings)
    if not (creds.get("xy_openid") and creds.get("xy_token")):
        return False, "心悦票据未配置，请先完成心悦扫码登录"
    try:
        result = check_account_session(account_id=account_id, settings=settings)
    except Exception as exc:  # noqa: BLE001
        return False, f"登录态检测失败：{type(exc).__name__}"
    if result.qc_status == STATUS_INVALID:
        return False, "道聚城登录态已失效，请重新扫码"
    if result.qc_status != STATUS_OK:
        return False, "道聚城登录态未就绪，请先在「账号」页检测并登录"
    return True, ""


def _readiness_cached(
    account_id: int, settings: Settings, cache: _ProbeCache
) -> tuple[bool, str]:
    hit = cache.get_readiness(account_id)
    if hit is not None:
        return hit
    value = _readiness(account_id, settings)
    cache.set_readiness(account_id, value)
    return value


def _probe_team_status(
    account_id: int, settings: Settings, cache: _ProbeCache
) -> EscortTeamStatus:
    ok, reason = _readiness_cached(account_id, settings, cache)
    if not ok:
        return EscortTeamStatus(False, "", reason)
    ctx = _escort_context(account_id, settings)
    try:
        role = _resolve_role(ctx)
        if role is None:
            return EscortTeamStatus(False, "", "道聚城未绑定 DNF 角色")
        team_code = escort_team.EscortTeamClient(ctx, role).my_team_id()
    except Exception as exc:  # noqa: BLE001
        return EscortTeamStatus(False, "", f"队伍状态查询失败：{type(exc).__name__}")
    finally:
        ctx.close()
    if team_code:
        return EscortTeamStatus(True, team_code, f"已加入队伍 {team_code}")
    return EscortTeamStatus(False, "", "未加入队伍")


def _status_cached(
    account_id: int, settings: Settings, cache: _ProbeCache
) -> EscortTeamStatus:
    hit = cache.get_status(account_id)
    if hit is not None:
        return hit
    status = _probe_team_status(account_id, settings, cache)
    cache.set_status(account_id, status)
    return status


def query_escort_team_status(
    account_id: int, settings: Settings, *, cache: _ProbeCache | None = None
) -> EscortTeamStatus:
    """实时查询一个账号是否已加入心悦战场队伍（官方 131104）。"""
    return _status_cached(account_id, settings, cache or _ProbeCache())


def escort_partner_candidates(
    account_id: int,
    settings: Settings,
    *,
    leader_status: EscortTeamStatus | None = None,
    cache: _ProbeCache | None = None,
) -> list[EscortPartnerCandidate]:
    """列出本地可作为队友的账号：登录态正常 + 心悦票据齐备 + 未组队。

    同时对比当前设置队长账号的队伍 ID：候选已在队伍且与队长同队时，
    标记为 ``same_team`` 并用「已加入队伍」话术（而非「已有队伍」）。
    传入 ``leader_status`` / ``cache`` 可复用同一次弹窗加载已查到的结果。
    """
    cache = cache or _ProbeCache()
    accounts = [a for a in list_accounts() if a.id != account_id]
    status = leader_status or _status_cached(account_id, settings, cache)
    leader_team_code = status.team_code if status.in_team else ""

    def check_one(candidate) -> EscortPartnerCandidate:  # type: ignore[no-untyped-def]
        ok, reason = _readiness_cached(candidate.id, settings, cache)
        if not ok:
            return EscortPartnerCandidate(candidate.id, candidate.name, False, reason)
        cand_status = _status_cached(candidate.id, settings, cache)
        if cand_status.in_team:
            same_team = bool(leader_team_code and cand_status.team_code == leader_team_code)
            if same_team:
                detail = f"已加入队伍 {cand_status.team_code}"
            elif leader_team_code:
                detail = f"已有队伍 {cand_status.team_code}（与当前队长队伍不同）"
            else:
                detail = f"已有队伍 {cand_status.team_code}"
            return EscortPartnerCandidate(
                candidate.id, candidate.name, False, detail, same_team=same_team
            )
        if (
            not cand_status.detail
            or "失败" in cand_status.detail
            or "未绑定" in cand_status.detail
        ):
            return EscortPartnerCandidate(
                candidate.id, candidate.name, False, cand_status.detail or "队伍状态未知"
            )
        return EscortPartnerCandidate(candidate.id, candidate.name, True, "可组队")

    if len(accounts) <= 1:
        return [check_one(a) for a in accounts]
    with ThreadPoolExecutor(
        max_workers=min(_CANDIDATE_CONCURRENCY, len(accounts))
    ) as pool:
        return list(pool.map(check_one, accounts))


def load_escort_dialog_state(
    account_id: int,
    settings: Settings,
    *,
    on_progress: Callable[[str], None] | None = None,
) -> tuple[EscortTeamStatus, list[EscortPartnerCandidate]]:
    """一次性加载设置弹窗所需的状态与候选队友，共享探测缓存。"""
    cache = _ProbeCache()
    if on_progress:
        on_progress("正在查询当前账号队伍状态…")
    status = _status_cached(account_id, settings, cache)
    if on_progress:
        on_progress("正在检测本地其他账号登录态与队伍状态…")
    candidates = escort_partner_candidates(
        account_id, settings, leader_status=status, cache=cache
    )
    return status, candidates


def bind_local_escort_team(
    leader_id: int,
    member_id: int,
    settings: Settings,
    *,
    team_code_override: str = "",
    on_progress: Callable[[str], None] | None = None,
) -> str:
    """绑定本地固定队：检测双方登录态 → 队长建队写缓存 → 队友按缓存加入。

    ``team_code_override`` 用于队长已在手机端手动建队、本地缓存尚无队伍 ID
    的场景：校验该 ID 有效后直接写入缓存，不再重复建队。

    返回建好的队伍 ID；任一步不满足都抛 :class:`EscortTeamBindError`，
    不会留下半套配置。
    """
    def report(message: str) -> None:
        if on_progress:
            on_progress(message)

    if leader_id == member_id:
        raise EscortTeamBindError("队长与队友不能是同一个账号")
    leader = get_account(leader_id)
    member = get_account(member_id)
    if leader is None or member is None:
        raise EscortTeamBindError("选择的账号不存在，请刷新后重试")

    report("正在检测双方 QQ / 道聚城登录态与心悦票据…")
    for acc in (leader, member):
        ok, reason = _readiness(acc.id, settings)
        if not ok:
            raise EscortTeamBindError(f"{acc.name}：{reason}")

    report("正在解析双方绑定的 DNF 角色…")
    leader_ctx = _escort_context(leader_id, settings)
    member_ctx = _escort_context(member_id, settings)
    try:
        leader_role = _resolve_role(leader_ctx)
        member_role = _resolve_role(member_ctx)
        if leader_role is None:
            raise EscortTeamBindError(f"{leader.name}：道聚城未绑定 DNF 角色")
        if member_role is None:
            raise EscortTeamBindError(f"{member.name}：道聚城未绑定 DNF 角色")

        leader_client = escort_team.EscortTeamClient(leader_ctx, leader_role)
        member_client = escort_team.EscortTeamClient(member_ctx, member_role)

        report(
            f"正在校验队长已有队伍 ID {team_code_override.strip()}…"
            if team_code_override.strip()
            else "正在由队长创建或复用队伍…"
        )
        # 1) 队长建队（已有队伍则复用；手机端已建队可手填 ID），写入队伍缓存
        override = team_code_override.strip()
        if override:
            mine = leader_client.my_team_id()
            if mine and mine != override:
                raise EscortTeamBindError(
                    f"{leader.name}：当前已在队伍 {mine}，与填写的 {override} 不一致"
                )
            valid = leader_client.query_team_by_id(override)
            if not valid:
                raise EscortTeamBindError(
                    f"队伍 ID {override} 无效或已解散，请核对后重试"
                )
            team_code = valid
        else:
            team_code = leader_client.my_team_id()
            if not team_code:
                try:
                    leader_client.create_team(leader_role.role_name)
                except Exception as exc:  # noqa: BLE001
                    raise EscortTeamBindError(
                        f"{leader.name}：创建队伍失败（{type(exc).__name__}）"
                    ) from exc
                team_code = leader_client.my_team_id()
            if not team_code:
                raise EscortTeamBindError(
                    f"{leader.name}：已发起建队但队伍 ID 查询受限，请稍后重试"
                )
        escort_team.write_team_cache(
            leader_id, team_code, member_account_id=member_id
        )

        # 2) 队友按队伍缓存里的 ID 加入
        report(f"正在让队友加入队伍 {team_code}…")
        cached_code = escort_team.read_team_cache(leader_id)
        member_team = member_client.my_team_id()
        if member_team and member_team != cached_code:
            raise EscortTeamBindError(
                f"{member.name}：已加入其他队伍 {member_team}，请先退出后再绑定"
            )
        if not member_team:
            valid = member_client.query_team_by_id(cached_code)
            if not valid or not member_client.join_team(valid):
                raise EscortTeamBindError(
                    f"{member.name}：按队伍缓存加入 {cached_code} 失败，请稍后重试"
                )
    finally:
        leader_ctx.close()
        member_ctx.close()

    # 3) 双方配置落盘（队伍 ID 由本地缓存交接，不写进 xy_team_code）
    report("正在保存双方组队配置…")
    for acc_id, mode, partner_id in (
        (leader_id, escort_team.MODE_LOCAL_LEADER, member_id),
        (member_id, escort_team.MODE_LOCAL_MEMBER, leader_id),
    ):
        set_credential(acc_id, escort_team.KEY_MODE, mode, settings)
        set_credential(acc_id, escort_team.KEY_PARTNER, str(partner_id), settings)
        clear_credential(acc_id, escort_team.KEY_TEAM_CODE)
    return team_code


def _friendly_join_error(text: str) -> str:
    """把活动层错误文案整理成设置页可读的失败原因。"""
    cleaned = (text or "").strip()
    for prefix in ("加入队伍失败:", "加入队伍失败："):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix):].strip()
    return cleaned or "加入失败（队伍可能已满或已失效）"


def _save_manual_team_config(
    account_id: int, team_code: str, settings: Settings
) -> None:
    """把账号切到手动方案并写入/清空队伍 ID。"""
    set_credential(account_id, escort_team.KEY_MODE, escort_team.MODE_MANUAL, settings)
    if team_code:
        set_credential(account_id, escort_team.KEY_TEAM_CODE, team_code, settings)
    else:
        clear_credential(account_id, escort_team.KEY_TEAM_CODE)
    clear_credential(account_id, escort_team.KEY_PARTNER)
    clear_credential(account_id, "xy_match_server")


def join_escort_team(
    account_id: int,
    team_code: str,
    settings: Settings,
    *,
    on_progress: Callable[[str], None] | None = None,
) -> str:
    """输入队伍 ID 尝试加入：校验/加入成功后保存为手动队伍方案。

    失败抛 :class:`EscortTeamActionError`，常见原因包括队伍已满、已解散、
    当前账号已在其他队伍等；成功返回实际加入的队伍 ID。
    """
    def report(message: str) -> None:
        if on_progress:
            on_progress(message)

    code = (team_code or "").strip()
    if not code:
        raise EscortTeamActionError("请输入队伍 ID")
    account = get_account(account_id)
    if account is None:
        raise EscortTeamActionError("账号不存在，请刷新后重试")

    report("正在检测心悦票据与登录态…")
    ok, reason = _readiness(account_id, settings)
    if not ok:
        raise EscortTeamActionError(reason)

    report("正在解析绑定的 DNF 角色…")
    ctx = _escort_context(account_id, settings)
    try:
        role = _resolve_role(ctx)
        if role is None:
            raise EscortTeamActionError(f"{account.name}：道聚城未绑定 DNF 角色")
        client = escort_team.EscortTeamClient(ctx, role)

        report("正在查询当前队伍…")
        mine = client.my_team_id()
        if mine == code:
            matched = code
        elif mine:
            raise EscortTeamActionError(f"当前已在其他队伍 {mine}，请先退出该队伍")
        else:
            report(f"正在校验队伍 ID {code}…")
            valid, query_error = client.query_team_or_error(code)
            if not valid:
                raise EscortTeamActionError(
                    _friendly_join_error(query_error)
                    if query_error
                    else f"队伍 {code} 不存在或已解散"
                )
            report(f"正在尝试加入队伍 {valid}…")
            joined, join_error = client.try_join_team(valid)
            if not joined:
                raise EscortTeamActionError(_friendly_join_error(join_error))
            report("正在确认加入结果…")
            mine = client.my_team_id()
            if mine != valid:
                raise EscortTeamActionError(
                    f"加入 {valid} 未生效（队伍可能已满或已解散）"
                )
            matched = valid
    finally:
        ctx.close()

    report("正在保存组队方案…")
    try:
        _save_manual_team_config(account_id, matched, settings)
    except Exception as exc:  # noqa: BLE001
        raise EscortTeamActionError(
            f"已加入队伍 {matched}，但保存设置失败：{exc}"
        ) from exc
    return matched


def create_escort_team(
    account_id: int,
    settings: Settings,
    *,
    on_progress: Callable[[str], None] | None = None,
) -> EscortTeamCreateResult:
    """创建队伍并返回队伍 ID；已存在队伍时直接返回现有 ID。

    新建成功后保存为手动方案且不固定队伍 ID（每周解散后运行脚本会自动重建）。
    """
    def report(message: str) -> None:
        if on_progress:
            on_progress(message)

    account = get_account(account_id)
    if account is None:
        raise EscortTeamActionError("账号不存在，请刷新后重试")

    report("正在检测心悦票据与登录态…")
    ok, reason = _readiness(account_id, settings)
    if not ok:
        raise EscortTeamActionError(reason)

    report("正在解析绑定的 DNF 角色…")
    ctx = _escort_context(account_id, settings)
    try:
        role = _resolve_role(ctx)
        if role is None:
            raise EscortTeamActionError(f"{account.name}：道聚城未绑定 DNF 角色")
        client = escort_team.EscortTeamClient(ctx, role)

        report("正在查询当前队伍…")
        existing = client.my_team_id()
        if existing:
            return EscortTeamCreateResult(
                existing, False, f"当前已在队伍 {existing}"
            )

        report("正在创建队伍…")
        try:
            client.create_team(role.role_name)
        except Exception as exc:  # noqa: BLE001
            raise EscortTeamActionError(f"创建队伍失败：{exc}") from exc

        team_code = ""
        for attempt in range(3):
            report("正在读取新建队伍 ID…")
            team_code = client.my_team_id()
            if team_code:
                break
            if attempt < 2:
                escort_team.time.sleep(1.5)
        if not team_code:
            raise EscortTeamActionError(
                "已发起创建队伍，但暂未查询到队伍 ID，请稍后点「查询队伍状态」"
            )
    finally:
        ctx.close()

    report("正在保存组队方案…")
    try:
        _save_manual_team_config(account_id, "", settings)
    except Exception as exc:  # noqa: BLE001
        raise EscortTeamActionError(
            f"队伍 {team_code} 已创建，但保存设置失败：{exc}"
        ) from exc
    return EscortTeamCreateResult(team_code, True, f"已创建队伍 {team_code}")
