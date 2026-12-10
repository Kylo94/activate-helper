"""默认客户端常驻的免费活动白名单。

只有这里列出的活动定义/适配器会打包进客户端与 Release 包；其余活动全部
存放在隐藏授权服务端（父目录 .dnf-license-server/activities/），需有效
license 才能拉取。收费活动的 bug 修复包可以用同 code 覆盖白名单活动，
无需发新版客户端。
"""

from __future__ import annotations

FREE_CODES: frozenset[str] = frozenset(
    {
        "djc_balance",  # 道聚城聚豆余额
        "djc_daily_sign",  # 道聚城每日签到
        "dnf_bbs_signin",  # DNF 论坛签到
        "dnf_bind_phone",  # 论坛绑定手机活动
        "dnf_chronicle",  # DNF 助手编年史
        "dnf_column_subscribe",  # 助手订阅专栏
        "dnf_recall_guide",  # 有礼回归引导秘籍（常驻）
        "start_dnf_cloud_welfare",  # START DNF 云游戏福利
        "xiaojiangyou",  # 享酱油周礼包
        "xinyue_battle_ground",  # 心悦特权专区
        "xinyue_escort",  # 心悦荣耀镖局
    }
)


def is_free(code: str) -> bool:
    """活动 code 是否属于默认免费清单。"""
    return code in FREE_CODES
