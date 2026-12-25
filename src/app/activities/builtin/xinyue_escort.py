"""荣耀镖局（心悦战场 WPE 通道）。

本活动走 ``agw.xinyue.qq.com`` 的 WPE 明文接口，只需要心悦票据
``xy_openid``/``xy_token`` 和道聚城绑定角色，**不需要任何抓包密文**。

流程：维护检测 → 组队（可选）→ 三档运镖 → 队伍幸运加成
→ 抽奖券抽奖 → 任务状态查询。

组队模式由扩展凭证 ``xy_team_mode`` 控制：
- 未设置 / ``off``：只做个人运镖，不碰队伍（默认）；
- ``local_leader``：本地固定队队长，建队并把队伍 ID 写入本地队伍缓存；
- ``local_member``：本地固定队队友，按队伍缓存里的 ID 加入；
- ``manual``：用 ``xy_team_code`` 里手填的队伍 ID 互组。

频率控制：组队查询 flow 有约 1.8 秒的服务端限频，抽奖每轮间隔 3 秒。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from app import escort_team
from app.activities.base import Activity, ActivityContext, ActivityResult
from app.activities.errors import ActivityError, ErrorKind
from app.activities.registry import register
from app.activities.xinyue_wpe_common import (
    WPE_DONE_WORDS,
    WPE_URL,
    parse_wpe_data,
    post_wpe,
)
from app.services.role_binding import DnfRole

_FLOW_MAINTENANCE = 131143
_FLOW_TICKET = 131051
_FLOW_ESCORT_HIGH = 131323
_FLOW_ESCORT_MID = 131322
_FLOW_ESCORT_LOW = 131305
_FLOW_TEAM_BONUS = 131432
_FLOW_LOTTERY = 131324
_FLOW_MY_TASKS = ((131664, "初"), (131665, "中"), (131666, "高"))
_FLOW_TEAM_TASKS = ((131667, "初"), (131669, "中"), (131670, "高"))

_ESCORTS = (
    (_FLOW_ESCORT_HIGH, "高级运镖", "消耗疲劳100点"),
    (_FLOW_ESCORT_MID, "中级运镖", "消耗疲劳50点"),
    (_FLOW_ESCORT_LOW, "初级运镖", "在线30分钟"),
)

_SPEED_LIMIT_WORDS = ("操作过于频繁", "请求过快")
_NO_TEAM_WORDS = ("请先组队", "请先完成组队", "没有队伍", "未加入队伍", "队伍不存在")
# 服务端真实文案（龙神实测 2026-12-24）：当天已用过一次运镖 / 加成需完成 3 次 / 无 WonYue 等级。
# 这些都不是脚本失败，按 skipped 呈现，避免卡片误报红色「未成功」。
_ESCORT_DONE_WORDS = ("每日只能完成一个任务", "今日已完成", "今日已")
_BONUS_NOT_READY_WORDS = ("运镖任务没有完成", "运镖次数不足")
_NO_QUALIFICATION_WORDS = ("仅限特邀或者心悦会员参与", "心悦等级不足")


def _emit(ctx: ActivityContext, label: str, status: str, detail: str = "") -> None:
    if ctx.on_step:
        ctx.on_step(label, status, detail)


@register
class XinyueEscortActivity(Activity):
    required_sessions = ("qc",)  # 心悦票据 + 道聚城角色；不依赖 skey
    manual_notes = "组队加成可到「镖局设置」绑定本地队友，或手填队伍 ID"

    # 心悦荣耀镖局，页面未公开固定时间窗（常驻/无官方时间窗，不设起止日期）。
    """荣耀镖局：三档运镖、队伍加成、抽奖与组队。"""

    code = "xinyue_escort"
    name = "荣耀镖局"
    description = (
        "心悦战场 WPE 通道：运镖/加成/抽奖/本地组队；"
        "需 xy_openid/xy_token + 道聚城绑定角色，无需抓包密文"
    )

    def run(self, ctx: ActivityContext) -> ActivityResult:
        details: list[str] = []
        openid = ctx.credentials.get("xy_openid", "")
        token = ctx.credentials.get("xy_token", "")
        if not (openid and token):
            return ActivityResult(
                False,
                "未配置心悦票据 xy_openid/xy_token，请先完成心悦扫码登录",
                details=details,
                category=ErrorKind.LOGIN_INVALID.value,
            )
        if not (ctx.openid and ctx.access_token):
            return ActivityResult(
                False,
                "未导入 QC 登录态，无法读取道聚城绑定角色",
                details=details,
                category=ErrorKind.LOGIN_INVALID.value,
            )

        from app.activities.ide import IdeClient
        from app.services.role_binding import RoleBindingService

        probe = IdeClient(
            http=ctx.http, activity_id="", act_url="", uin=ctx.uin,
            skey=ctx.skey, device_id=ctx.device_id or "xinyue", details=details,
        )
        role = RoleBindingService(ctx, probe).resolve_role()
        if role is None:
            return ActivityResult.skip("道聚城未绑定 DNF 角色，跳过荣耀镖局", details=details)

        role_dict = escort_team.build_role_dict(role, ctx.uin)
        details.append(f"使用角色：{role.service_name}-{role.role_name}")
        _emit(ctx, "道聚城绑定角色", "success", f"{role.service_name}-{role.role_name}")

        def wpe(
            flow_id: int,
            label: str,
            p_num: int = 1,
            *,
            extra: dict[str, Any] | None = None,
            check_business: bool = True,
        ) -> dict[str, Any]:
            if flow_id in escort_team.SLOW_FLOWS:
                time.sleep(2)
            data: dict[str, Any] = {
                "pNum": p_num,
                "ceiba_plat_id": "ios",
                "user_attach": json.dumps(
                    {"nickName": quote(role.role_name)}, ensure_ascii=False
                ),
                "cExtData": {},
            }
            if extra:
                data.update(extra)
            payload = {
                "biz_id": "tgclub",
                "act_id": "15488",
                "flow_id": flow_id,
                "role": role_dict,
                "data": json.dumps(data, ensure_ascii=False),
            }
            res = post_wpe(
                ctx.http, WPE_URL, payload, openid=openid, token=token
            )
            outer_msg = str(res.get("msg", ""))
            if str(res.get("ret", "-1")) != "0":
                raise ActivityError(
                    f"{label}失败: {outer_msg}", kind=ErrorKind.SERVER, details=details
                )
            inner = parse_wpe_data(res.get("data"))
            if "正在维护" in outer_msg or "正在维护" in str(inner.get("msg") or ""):
                raise ActivityError(
                    f"{label}失败: {outer_msg or inner.get('msg')}",
                    kind=ErrorKind.SERVER,
                    details=details,
                )
            if not check_business:
                return res
            if any(word in outer_msg for word in _SPEED_LIMIT_WORDS) or any(
                word in str(inner.get("msg") or "") for word in _SPEED_LIMIT_WORDS
            ):
                raise ActivityError(
                    f"{label}失败: {outer_msg or inner.get('msg')}",
                    kind=ErrorKind.SERVER,
                    details=details,
                )
            inner_ret = inner.get("ret")
            if inner_ret is not None and str(inner_ret) != "0":
                text = str(inner.get("msg") or outer_msg or f"ret={inner_ret}")
                raise ActivityError(
                    f"{label}失败: {text}", kind=ErrorKind.SERVER, details=details
                )
            return res

        def query_int(flow_id: int, label: str, key: str = "value") -> int:
            try:
                res = wpe(flow_id, f"查询 {label}")
                inner = parse_wpe_data(res.get("data"))
                return int(inner.get(key, inner.get("remain", 0)) or 0)
            except (ActivityError, ValueError, TypeError, KeyError):
                return 0

        # 维护检测：131143 同时承担维护检测与返利，暂无返利不算异常
        try:
            wpe(_FLOW_MAINTENANCE, "维护检测", check_business=False)
            _emit(ctx, "维护检测", "success", "活动正常")
        except ActivityError as exc:
            if "正在维护" in str(exc):
                _emit(ctx, "维护检测", "skipped", "活动维护中")
                return ActivityResult.skip("心悦战场正在维护，跳过", details=details)
            details.append(f"维护检测异常（{str(exc)[:60]}）")
            _emit(ctx, "维护检测", "skipped", str(exc)[:60])

        # 组队（可选）
        self._try_team(ctx, role, details)

        # 三档运镖
        for flow_id, label, condition in _ESCORTS:
            _emit(ctx, label, "running")
            try:
                wpe(flow_id, label)
                detail = f"{label}已发起（{condition}）"
                status = "success"
            except ActivityError as exc:
                text = str(exc)
                if any(word in text for word in WPE_DONE_WORDS + _ESCORT_DONE_WORDS):
                    detail = f"{label}今日已完成或次数已用完，跳过（{text[:60]}）"
                    status = "skipped"
                elif any(word in text for word in _NO_QUALIFICATION_WORDS):
                    detail = f"{label}无参与资格（需心悦等级/特邀），跳过（{text[:60]}）"
                    status = "skipped"
                elif any(word in text for word in _NO_TEAM_WORDS):
                    detail = f"{label}未满足组队条件，跳过（{text[:60]}）"
                    status = "skipped"
                else:
                    detail = f"{label}未成功（{text[:60]}）"
                    status = "failed"
            details.append(detail)
            _emit(ctx, label, status, detail)

        # 队伍三次运镖幸运加成
        _emit(ctx, "队伍幸运加成", "running")
        try:
            wpe(_FLOW_TEAM_BONUS, "队伍幸运加成")
            bonus_detail = "队伍幸运加成已领取"
            bonus_status = "success"
        except ActivityError as exc:
            text = str(exc)
            skip_words = (
                WPE_DONE_WORDS
                + _NO_TEAM_WORDS
                + _BONUS_NOT_READY_WORDS
                + _NO_QUALIFICATION_WORDS
            )
            if any(word in text for word in skip_words):
                suffix = (
                    "；需队伍累计完成 3 次运镖后领取"
                    if any(word in text for word in _BONUS_NOT_READY_WORDS)
                    else ""
                )
                bonus_detail = f"队伍幸运加成跳过（{text[:60]}{suffix}）"
                bonus_status = "skipped"
            else:
                bonus_detail = f"队伍幸运加成未成功（{text[:60]}）"
                bonus_status = "failed"
        details.append(bonus_detail)
        _emit(ctx, "队伍幸运加成", bonus_status, bonus_detail)

        # 抽奖券抽奖
        ticket = query_int(_FLOW_TICKET, "抽奖次数", "remain")
        details.append(f"剩余抽奖次数：{ticket}")
        _emit(ctx, "抽奖次数", "success" if ticket else "skipped", f"剩余 {ticket} 次")
        for idx in range(min(ticket, 100)):
            _emit(ctx, f"第{idx + 1}次抽奖", "running")
            try:
                wpe(_FLOW_LOTTERY, f"第{idx + 1}次抽奖")
                detail = f"第{idx + 1}次抽奖已执行"
                status = "success"
            except ActivityError as exc:
                text = str(exc)
                if any(word in text for word in _NO_TEAM_WORDS):
                    detail = f"抽奖中止：{text[:60]}"
                    status = "skipped"
                    details.append(detail)
                    _emit(ctx, f"第{idx + 1}次抽奖", status, detail)
                    break
                detail = f"第{idx + 1}次抽奖未成功（{text[:60]}）"
                status = "failed"
            details.append(detail)
            _emit(ctx, f"第{idx + 1}次抽奖", status, detail)
            time.sleep(3)

        # 任务状态：自己 + 队友
        mine = self._task_summary(wpe, _FLOW_MY_TASKS)
        teammate = self._task_summary(wpe, _FLOW_TEAM_TASKS)
        summary = f"任务状态：{mine}(自己)|{teammate}(队友)"
        details.append(summary)
        _emit(ctx, "任务状态", "success", summary)

        return ActivityResult(True, "荣耀镖局处理完成", details=details)

    def _task_summary(
        self,
        wpe: Callable[..., dict[str, Any]],
        tasks: tuple[tuple[int, str], ...],
    ) -> str:
        done: list[str] = []
        for flow_id, label in tasks:
            try:
                res = wpe(flow_id, f"查询任务 {label}", check_business=False)
                inner = parse_wpe_data(res.get("data"))
                if str(inner.get("ret")) == "0" and int(inner.get("remain", 0) or 0) > 0:
                    done.append(label)
            except (ActivityError, ValueError, TypeError):
                continue
        return "".join(done) or "无"

    def _try_team(
        self,
        ctx: ActivityContext,
        role: DnfRole,
        details: list[str],
    ) -> None:
        mode = ctx.credentials.get(escort_team.KEY_MODE, escort_team.MODE_OFF).strip().lower()
        if mode not in {
            escort_team.MODE_LOCAL_LEADER,
            escort_team.MODE_LOCAL_MEMBER,
            escort_team.MODE_MANUAL,
        }:
            return

        client = escort_team.EscortTeamClient(ctx, role)
        my_id = client.my_team_id()
        partner_raw = ctx.credentials.get(escort_team.KEY_PARTNER, "").strip()
        partner_id = int(partner_raw) if partner_raw.isdigit() else None

        def emit(label: str, status: str, detail: str) -> None:
            details.append(detail)
            _emit(ctx, label, status, detail)

        if mode == escort_team.MODE_LOCAL_LEADER:
            if my_id:
                escort_team.write_team_cache(
                    ctx.account.id, my_id, member_account_id=partner_id
                )
                emit("组队", "skipped", f"当前已有队伍 {my_id}，已刷新队伍缓存")
                return
            try:
                client.create_team()
                my_id = client.my_team_id()
            except ActivityError as exc:
                emit("组队", "failed", f"创建队伍失败（{str(exc)[:60]}）")
                return
            if not my_id:
                emit("组队", "failed", "已发起创建队伍，但队伍 ID 查询受限，稍后重试")
                return
            escort_team.write_team_cache(
                ctx.account.id, my_id, member_account_id=partner_id
            )
            emit("组队", "success", f"已创建队伍 {my_id} 并写入队伍缓存，队友将按缓存加入")
            return

        if mode == escort_team.MODE_LOCAL_MEMBER:
            if my_id:
                emit("组队", "skipped", f"已加入队伍 {my_id}")
                return
            wanted = (
                escort_team.read_team_cache(partner_id)
                if partner_id is not None
                else ""
            )
            if not wanted:
                emit("组队", "skipped", "尚未从队伍缓存读到队长队伍 ID，等待队长建队")
                return
            valid = client.query_team_by_id(wanted)
            if not valid:
                emit("组队", "skipped", f"队长队伍 {wanted} 已失效，等待队长重建")
                return
            if client.join_team(valid):
                emit("组队", "success", f"已按队伍缓存加入队伍 {valid}")
            else:
                emit("组队", "failed", f"按队伍缓存加入 {valid} 失败")
            return

        # manual：已有队伍则复用；否则按配置的队伍 ID 加入，失败则自己建队
        if my_id:
            emit("组队", "skipped", f"当前已有队伍 {my_id}，跳过组队")
            return

        wanted = ctx.credentials.get(escort_team.KEY_TEAM_CODE, "").strip()
        if wanted:
            valid = client.query_team_by_id(wanted)
            if valid and client.join_team(valid):
                emit("组队", "success", f"已加入队伍 {wanted}")
                return
            details.append(f"加入队伍 {wanted} 失败，将尝试创建队伍")
        else:
            details.append("未配置 xy_team_code，将尝试创建队伍")

        try:
            client.create_team()
        except ActivityError as exc:
            emit("组队", "failed", f"创建队伍失败（{str(exc)[:60]}）")
            return
        # 创建后查询 ID 有独立限频（约 1.8s），查询失败不代表队伍没建成
        new_id = client.my_team_id()
        detail = (
            f"已创建队伍 {new_id}"
            if new_id
            else "已发起创建队伍，ID 查询受限于服务端频率，请稍后在心悦页面确认"
        )
        detail += "，可把该 ID 填入队友的 xy_team_code"
        emit("组队", "success", detail)
