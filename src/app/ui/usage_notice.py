"""首页使用须知 / 免责声明门槛。

设计要点：

- **一次性同意**：同意状态持久化到用户数据目录（``usage_notice.json``），
  与浏览器/会话无关；同意过一次后不再打扰。这是法律性声明的通行做法。
- **倒计时**：同意按钮初始禁用，读满 ``AGREEMENT_DELAY_SECONDS`` 秒后才可点，
  确保用户确实有时间读完，而不是无脑点同意。
- **不同意即不可用**：拒绝后关闭须知，改用一个不可关闭（persistent）的遮罩
  挡住主界面，只留「重新阅读」与「退出程序」；退出走 ``app.shutdown()``。
- 文案聚焦两件事：免责（第三方工具、账号风险、非官方）与数据敏感性
  （凭证只存本机、授权服务器不接收账号凭证）。

本模块只负责门槛展示与状态读写，不含任何业务逻辑。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from nicegui import app, ui

from app.paths import user_data_dir

__all__ = [
    "AGREEMENT_DELAY_SECONDS",
    "has_agreed",
    "mark_agreed",
    "render_gate",
]

# 同意按钮的阅读倒计时（秒）。用户要求「确保有一定的时间读完」。
AGREEMENT_DELAY_SECONDS = 10

_STATE_FILENAME = "usage_notice.json"

_NOTICE_PARAGRAPHS = [
    "本工具是第三方辅助程序，非腾讯 / DNF 官方产品。活动领取以你的账号向官方站点发起请求，"
    "请自行评估账号安全与游戏规则风险，因使用本工具产生的任何后果由使用者自行承担。",
    "数据敏感性：QQ 登录票据（skey / pskey / Cookie 等）与账号凭证仅保存在你本机，"
    "不会上传到任何云端；授权服务器只用于校验激活码与下发活动包，不接收你的账号密码或登录票据。",
    "本机缓存的登录态与活动数据可能被同机其他程序读取，请妥善保管设备与数据目录。"
    "不同意以上说明将无法使用本工具。",
]


def _state_path() -> Path:
    """同意状态文件路径（便于测试 monkeypatch user_data_dir）。"""
    return user_data_dir() / _STATE_FILENAME


def has_agreed() -> bool:
    """是否已同意使用须知。文件缺失 / 损坏一律视为未同意。"""
    try:
        data = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(data.get("agreed", False)) if isinstance(data, dict) else False


def mark_agreed() -> None:
    """持久化「已同意」状态（先写 .tmp 再原子替换，避免半截文件）。"""
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"agreed": True}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def render_gate(on_accepted: Callable[[], None]) -> None:
    """在首页渲染使用须知门槛；已同意则直接执行 ``on_accepted``。

    首次打开：弹须知（不可点外部关闭），倒计时结束后才能点「同意并继续」；
    同意后写状态并回调；不同意则显示不可关闭遮罩，只留重新阅读 / 退出程序。
    """
    if has_agreed():
        on_accepted()
        return

    timer_holder: dict[str, Any] = {}

    def cancel_timer() -> None:
        timer = timer_holder.get("timer")
        if timer is not None:
            timer.cancel()
            timer_holder["timer"] = None

    def accept() -> None:
        cancel_timer()
        mark_agreed()
        dlg.close()
        on_accepted()

    def show_blocked() -> None:
        cancel_timer()
        dlg.close()
        with ui.dialog().props("persistent") as blocked, ui.card().classes(
            "ah-card q-pa-lg"
        ).style("max-width:460px"):
            ui.label("未同意使用须知").classes("ah-title q-mb-sm")
            ui.label("你未同意使用须知与免责声明，本工具无法使用。").classes("text-body2")

            def reread() -> None:
                blocked.close()
                dlg.open()
                start_timer()

            with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
                ui.button("重新阅读", icon="article", on_click=reread).classes(
                    "ah-btn"
                ).props("flat")
                ui.button(
                    "退出程序",
                    icon="power_settings_new",
                    on_click=lambda: app.shutdown(),
                ).classes("ah-btn").props("color=negative")
        blocked.open()

    with ui.dialog().props("persistent") as dlg, ui.card().classes(
        "ah-card q-pa-lg"
    ).style("max-width:640px"):
        ui.label("使用须知与免责声明").classes("ah-title q-mb-sm")
        for paragraph in _NOTICE_PARAGRAPHS:
            ui.label(paragraph).classes("text-body2 q-mb-sm")
        remain = ui.label(
            f"请仔细阅读，{AGREEMENT_DELAY_SECONDS} 秒后可同意"
        ).classes("text-caption ah-muted q-mt-xs")
        with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
            ui.button("不同意", on_click=show_blocked).classes("ah-btn").props("flat")
            agree_btn = ui.button("同意并继续", icon="check", on_click=accept).classes(
                "ah-btn"
            ).props("color=primary")
            agree_btn.disable()

    def start_timer() -> None:
        cancel_timer()
        state = {"left": AGREEMENT_DELAY_SECONDS}

        def tick() -> None:
            state["left"] -= 1
            if state["left"] <= 0:
                cancel_timer()
                remain.text = "已阅读完毕"
                agree_btn.enable()
            else:
                remain.text = f"请仔细阅读，{state['left']} 秒后可同意"

        timer_holder["timer"] = ui.timer(1.0, tick)

    dlg.open()
    start_timer()
