"""账号页「自选大区 · 扫描 DNF 角色」弹窗。

通过官方区服树 + ACI 托管通道并发扫描全服角色，选中后保存为账号级默认角色；
之后活动绑角优先使用该角色，不再依赖道聚城已绑定角色。
"""

from __future__ import annotations

from collections.abc import Callable

from nicegui import run, ui

from app.accounts import (
    clear_default_role,
    get_account,
    get_default_role,
    load_session_cookies,
    save_default_role,
)
from app.config import Settings
from app.http.client import HttpClient
from app.services.role_scanner import ScannedRole, scan_all_roles
from app.services.server_regions import load_regions


def _load_region_options(settings: Settings) -> dict[str, str]:
    regions = load_regions(HttpClient(timeout=settings.http_timeout))
    return {group.id: group.name for group in regions}


def open_role_picker_dialog(
    account_id: int,
    settings: Settings,
    *,
    on_saved: Callable[[], None] | None = None,
) -> None:
    """弹出自选大区/扫描角色窗口（由账号页调用）。"""
    account = get_account(account_id)
    if account is None:
        ui.notify("账号不存在", type="warning")
        return
    current = get_default_role(account_id)
    roles_by_id: dict[str, ScannedRole] = {}
    if current and current.get("role_id") and current.get("service_id"):
        roles_by_id[current["role_id"]] = ScannedRole(
            role_id=current["role_id"],
            role_name=current["role_name"],
            service_id=current["service_id"],
            service_name=current["service_name"],
            area_id=current["area_id"],
            area_name=current["area_name"],
            role_job=current["role_job"],
            role_level=current["role_level"],
            checkparam=current["checkparam"],
            md5str=current["md5str"],
        )

    with (
        ui.dialog() as dialog,
        ui.card().classes("ah-card q-pa-md").style("width: 620px; max-width: 92vw"),
    ):
        ui.label("自选大区 · 扫描 DNF 角色").classes("ah-title")
        ui.label(
            "解析官方区服列表，用当前账号的 QQ 主态或 QC 托管登录态并发扫描各服务器角色。"
            "设为默认角色后，IDE 活动自动绑角优先使用它，不再依赖道聚城绑定。"
        ).classes("text-caption ah-muted q-mb-sm")
        region_select = ui.select(
            {"": "全部大区"}, value="", label="限定大区组（可选）"
        ).classes("w-full")
        status = ui.label(
            f"当前默认角色：{current['service_name']}-{current['role_name']}"
            if current
            else "尚未设置默认角色"
        ).classes("text-caption ah-muted q-mt-sm")
        role_select = ui.select(
            (
                {current["role_id"]: f"{current['service_name']}-{current['role_name']}"}
                if current
                else {}
            ),
            value=current["role_id"] if current else None,
            label="扫描结果 / 当前默认角色",
        ).classes("w-full q-mt-sm")

        async def load_regions_async() -> None:
            try:
                options = await run.io_bound(_load_region_options, settings)
                region_select.options = {"": "全部大区", **options}
                region_select.update()
            except Exception:  # noqa: BLE001  区服列表加载失败不阻塞弹窗
                pass

        async def do_scan() -> None:
            cookies = load_session_cookies(account_id, settings)
            uin = account.uin or cookies.get("uin", "")
            skey = cookies.get("skey", "")
            openid = cookies.get("openid", "")
            access_token = cookies.get("access_token", "")
            if not ((uin and skey) or (openid and access_token)):
                ui.notify("请先导入 QQ 主态或 QC 互联登录态", type="warning")
                return
            status.text = "⏳ 正在扫描全区角色（6 并发）…"
            scan_btn.props("loading")

            def task() -> tuple[list[ScannedRole], list[str], dict[str, str]]:
                roles, notes = scan_all_roles(
                    uin=uin,
                    skey=skey,
                    openid=openid,
                    access_token=access_token,
                    region_id=str(region_select.value or ""),
                    timeout=settings.http_timeout,
                )
                try:
                    options = _load_region_options(settings)
                except Exception:  # noqa: BLE001
                    options = {}
                return roles, notes, options

            try:
                found, notes, options = await run.io_bound(task)
                if options:
                    region_select.options = {"": "全部大区", **options}
                    region_select.update()
                roles_by_id.clear()
                for role in found:
                    roles_by_id[role.role_id] = role
                role_select.options = {
                    r.role_id: f"{r.service_name}-{r.role_name}（{r.role_id}）"
                    for r in found
                }
                role_select.value = found[0].role_id if found else None
                role_select.update()
                status.text = (
                    f"扫描完成：找到 {len(found)} 个角色"
                    + (f"；{len(notes)} 个服务器查询失败" if notes else "")
                )
                if not found:
                    ui.notify("未扫描到角色，可尝试切换大区或刷新登录态", type="warning")
            except Exception as exc:  # noqa: BLE001
                status.text = f"扫描失败：{exc}"
                ui.notify(f"扫描失败：{exc}", type="negative")
            finally:
                scan_btn.props(remove="loading")

        def save_pick() -> None:
            value = str(role_select.value or "")
            role = roles_by_id.get(value)
            if role is None:
                ui.notify("请先扫描并选择一个角色", type="warning")
                return
            save_default_role(account_id, vars(role))
            ui.notify(
                f"已设为默认角色：{role.service_name}-{role.role_name}", type="positive"
            )
            if on_saved:
                on_saved()
            dialog.close()

        def clear_pick() -> None:
            clear_default_role(account_id)
            ui.notify("已清除默认角色，恢复道聚城绑定角色", type="info")
            if on_saved:
                on_saved()
            dialog.close()

        with ui.row().classes("w-full justify-end gap-2 q-mt-md"):
            scan_btn = ui.button(
                "扫描全区角色", icon="search", on_click=do_scan
            ).classes("ah-btn").props("size=sm")
            ui.button(
                "设为默认角色", icon="check", on_click=save_pick
            ).classes("ah-btn").props("size=sm")
            ui.button(
                "清除默认", icon="delete_outline", on_click=clear_pick
            ).classes("ah-btn").props("outline size=sm")
            ui.button("关闭", on_click=dialog.close).classes("ah-btn").props("flat size=sm")

    dialog.open()
    ui.timer(0.1, load_regions_async, once=True)
