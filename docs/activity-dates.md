# 活动日期清单

状态基于 **2026-12-08** 的项目内定义。COLG 活动汇总帖本次返回 `LOGIN_REQUIRED`，没有拿到正文，因此这里不是 COLG 帖子的最新列表，而是当前脚本已实现活动的日期整理。

## 有明确时间窗的活动

| 活动 | code | 开始 | 结束 | 当前状态 | 实现 |
| --- | --- | --- | --- | --- | --- |
| DNF井盖杯挑战赛 | `dnf_cover_challenge` | 2026-11-26 10:00:00 | 2026-12-27 23:59:59 | 开放中 | Python |
| DNF WeGame嘉年华 | `dnf_wegame_carnival` | 2026-11-27 00:00:00 | 2026-12-23 23:59:59 | 开放中 | Python |
| 卡赞预约里程碑 | `kazan_milestone` | 2026-11-20 10:00:00 | 2026-12-31 23:59:59 | 开放中 | Python |
| 微信游戏圈签到有礼 | `wechat_circle_signin` | 2026-11-26 00:00:00 | 2026-12-23 23:59:59 | 开放中 | Python |
| 心悦赏光杯 | `xinyue_shangguang_cup` | 2026-12-04 00:00:00 | 2026-12-25 23:59:59 | 开放中 | JSON |
| 心悦嘉年华 | `xinyue_carnival` | 2026-11-26 10:00:00 | 2026-12-23 23:59:59 | 开放中 | JSON |
| START DNF云游戏福利 | `start_dnf_cloud_welfare` | 未设置 | 2032-07-31 00:00:00 | 开放中 | Python |
| DNF通关太初之路 | `dnf_luodiye` | 2026-11-26 00:00:00 | 2027-01-06 23:59:59 | 开放中 | JSON |
| DNF论坛签到 | `dnf_bbs_signin` | 2000-01-01 00:00:00 | 2099-12-31 23:59:59 | 长期有效（宽窗口） | JSON |

## 已结束或不可用但仍保留定义

| 活动 | code | 时间窗 | 状态 |
| --- | --- | --- | --- |
| 土罐的幸运金币 | `dnf_lucky_coin` | 2026-11-03 10:00:00 ~ 2026-12-06 23:59:59 | 已结束 / 手动禁用 |
| 回流引导秘籍 | `dnf_recall_guide` | 2026-06-11 00:00:00 ~ 2026-11-26 23:59:59 | 已结束，待返场 |

## 长期 / 常驻活动

以下活动没有设置有效期限，按长期有效处理：

- `djc_balance`：道聚城聚豆余额
- `djc_daily_sign`：道聚城每日签到
- `dnf_bind_phone`：绑定手机活动
- `dnf_chronicle`：DNF助手编年史
- `dnf_column_subscribe`：专栏订阅有礼
- `dnf_miracle_gift`：神迹冒险家见面礼
- `xiaojiangyou`：小酱油周礼包
- `xinyue_battle_ground`：心悦特权专区
- `xinyue_escort`：荣耀镖局

`dnf_column_subscribe` 曾经从公开接口的 `activityInfo.startTime/endTime` 误设过 2026-06-12 ~ 2026-08-26；前端只存不用、服务端过期后仍正常下发任务，因此已经改回长期有效。
