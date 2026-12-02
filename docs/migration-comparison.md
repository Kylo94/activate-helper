# 新旧两版全量功能对比与开发进度盘点

> 盘点日期：2026-12-03
> 对比对象：**旧版** `djc_helper` v22.17.0（2026.11.26，commit 参照本地工作区） vs **重构版** `activate-helper` v0.11.0（本地 HEAD `8889573`）
> 盘点原则：**不做筛选**。有用的、没用的、已过期的、废弃的、只存在于配置/墓地/文档里的，全部列出。
> 数据来源：两个仓库的源码、配置、README / CHANGELOG 逐文件通读；关键数字经命令实测复核（见文末「核对方式」）。
> 标注含义：**【实测】** 运行命令得到；**【源码】** 代码/配置中确认；**【推断】** 基于前两者的判断。

---

## 一、总览：一句话结论

**旧版"还能实际领取的" 11 个活动，新版 11 个全部对齐并已注册；差距不在活动数量，而在"外围能力"和"历史包袱"。**

| 维度 | 旧版 djc_helper | 新版 activate-helper | 判断 |
| --- | --- | --- | --- |
| 版本 | v22.17.0（2026.11.26） | v0.11.0（2026-12-03） | — |
| 核心代码量 | 34,021 行（10 个核心文件，含 2 万行墓地/配置 UI） | 11,546 行（63 个 py，含测试） | 新版约为旧版的 1/3 |
| 活跃活动 | 11（免费 5 + 付费 6） | 11（5 Python + 6 JSON/配置化） | **一一对应，全迁移** |
| 已过期但未删 | 59（近期）+ 65（墓地）= 124 个活动实现 | 0（全部未迁移，靠 JSON 配置随时重建） | 有意舍弃，见第六节 |
| 配置遗留开关 | 约 50 个 `get_* = true` 指向已死活动 | 0 | 有意舍弃 |
| CLI 命令 | argparse 3 个参数，无子命令 | argparse 23 个子命令【实测】 | 新版远超 |
| 配置 UI | PyQt5 桌面配置工具（3,975 行） | NiceGUI Web UI 5 页 + 表单编辑器（约 1,800 行） | 形态替换 |
| 凭证加密 | 明文 TOML + JSON 缓存 | Fernet 加密 SQLite | 新版更强 |
| 定时调度 | 依赖外部（GitHub Actions / 云函数 / 系统计划任务） | 无内置调度 | **双方都缺，见第七节** |
| 自动重登 | 有（skey 过期自动扫码/账密重登） | **无**（只探测 + 提示） | **重要缺口** |
| 测试 | 6 个零散 test 文件 | 24 个文件 / 188 用例【实测】 | 新版远超 |
| 部署 | 打包 exe / 源码 / Docker / 腾讯云函数 | CLI / Web UI / Docker | 云函数未迁移 |

---

## 二、活动逐项对比（核心 11 个，全量对应）

旧版 `free_activities()` + `payed_activities()`（源码 `djc_helper.py:673-694`）与新版注册表（`registry.py`，实测 11 项）逐条对照：

| # | 旧版活动名 | 旧版开关 / 方法 | 新版 code | 新版引擎 | 迁移状态 | 差异说明 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 道聚城 | `get_djc` / `djc_operations` | `djc_daily_sign` | Python | ✅ 已迁移 | 旧版含签到+任务+兑换+查询+许愿+手游礼包+角色绑定查询；新版**只做签到 + 7 档累计奖励**，兑换/许愿/手游礼包未迁移（详见第五节） |
| 2 | DNF 心悦特权专区 | `get_xinyue` / `xinyue_battle_ground` | `xinyue_battle_ground` | Python | ✅ 已迁移 | 组队/任务/兑换主线已实现；**自动匹配搭档未迁移**（旧版靠作者匹配服务，现已不可用），新版需手动组队 |
| 3 | 心悦 app | `get_xinyue_app` / `xinyue_app_operations` | `xinyue_app` | Python | ⚠️ 部分迁移 | 双方都只能回放抓包密文；新版把密文规范化做得更友好（`xyapp-import`），但算法/密钥同样不在仓库 |
| 4 | dnf 论坛签到 | `get_dnf_bbs_signin` / `dnf_bbs` | `dnf_bbs_signin` | HTTP（JSON） | ✅ 已迁移 | 新版改为配置驱动；修复了旧版"今日已签到"被误判 failed 的问题 |
| 5 | 小酱油周礼包和生日礼包 | `get_xiaojiangyou` / `xiaojiangyou` | `xiaojiangyou` | Python | ✅ 已迁移 | 已修两类异常回包类型 bug（证书/答案为字符串时崩溃） |
| 6 | DNF 助手编年史 | `get_dnf_helper_chronicle` / `dnf_helper_chronicle` | `dnf_chronicle` | Python | ⚠️ 部分迁移 | 签到/周任务/等级奖励/兑换已实现，且抓包修了旧 `peak`→新 `/yoyo/dnf/` 接口；**自动匹配搭档未迁移**；旧版"结束后再次领取任务奖励"钩子未迁移 |
| 7 | 绑定手机活动 | `get_dnf_bind_phone` / `dnf_bind_phone` | `dnf_bind_phone` | IDE（JSON） | ✅ 已迁移 | 首绑/本月积分/兑换三档齐全；旧版还把它复用为 skey 过期探测接口，新版改用独立只读 flow |
| 8 | 回流引导秘籍 | `get_dnf_recall_guide` / `dnf_recall_guide` | `dnf_recall_guide` | IDE（JSON） | ⚠️ 已迁移但窗口过期 | 窗口 2026-06-11 ~ 11-26，**当前时间窗外软跳过**；旧版同样在窗口外，属官方活动结束待返场 |
| 9 | 助手限定活动_2（土罐的幸运金币） | `get_dnf_helper_limit_act_2` / `dnf_helper_limit_act_2` | `dnf_lucky_coin` | HTTP（JSON） | ✅ 已迁移 | 查询/任务/抽奖/挑战档/兑换齐全；依赖助手三件套凭证（旧版靠 config.toml 手填，新版可链接导入） |
| 10 | DNF 落地页活动_ide | `get_dnf_luodiye` / `dnf_luodiye_ide` | `dnf_luodiye` | IDE（JSON） | ✅ 已迁移 | 见面礼/活跃/补签/抽奖/8 档累计齐全 |
| 11 | DNF 井盖杯决斗场 | `get_dnf_jinggai_pk` / `dnf_jinggai_pk` | `dnf_jinggai_pk_gift` | IDE（JSON） | ✅ 已迁移 | 见面礼/排名/8 项任务/30 档奖励齐全，5 个互斥时间窗 |

**结论**：活跃活动覆盖率 **11/11 = 100%**（其中 2 个为"部分迁移"，2 个受官方时间窗/服务不可用限制，非代码缺陷）。

---

## 三、旧版"已过期但仍在代码里"的 59 个活动 —— 新版全部未迁移

以下来自旧版 `djc_helper.py:696-757` 的 `expired_activities()`，**代码保留但不在 `get_activity_funcs_to_run()` 中执行**。逐条列出，迁移状态均为"未迁移（窗口已过）"。

| # | 活动注册名 | 方法 | 时间窗口 | 新版状态 |
| --- | --- | --- | --- | --- |
| 1 | 助手限定活动_3 | `dnf_helper_limit_act_3` | 2026-10-19~11-08 | 未迁移（过期） |
| 2 | 井盖杯强者之路 | `dnf_jinggai_stronger` | 2026-10-15~11-15 | 未迁移（过期） |
| 3 | DNF 格斗大赛 | `dnf_pk` | 2026-09-28~11-01 | 未迁移（过期） |
| 4 | DNF 心悦 wpe | `dnf_xinyue_wpe` | 2026-09-10~10-15 | 未迁移（过期） |
| 5 | WeGame 活动 | `dnf_wegame` | 2026-09-10~10-15 | 未迁移（过期） |
| 6 | 夏日礼包 | `dnf_summer_gift_act` | 2026-07-08~08-19 | 未迁移（过期） |
| 7 | kol 勇士召回 | `dnf_kol_recall` | 2026-06-11~07-08 | 未迁移（过期） |
| 8 | colg 其他活动 | `colg_other_act` | 2026-06-11~07-08 | 未迁移（过期） |
| 9 | DNF 周年庆登录活动 | `dnf_anniversary` | 2026-06-11~07-09 | 未迁移（过期） |
| 10 | 周年特别节目 | `dnf_anniversary_special_act` | 2026-05-30~07-08 | 未迁移（过期） |
| 11 | 像素拼图 | `dnf_pixel_puzzle` | 2026-05-28~06-30 | 未迁移（过期） |
| 12 | 助手限定活动（魔界人每日幸运签） | `dnf_helper_limit_act` | 2026-04-23~07-09 | 未迁移（过期） |
| 13 | DNF 闪光杯 | `dnf_flash_cap` | 2026-04-16~05-20 | 未迁移（过期） |
| 14 | DNF 预约 | `dnf_reservation` | 2026-03-26~05-27 | 未迁移（过期） |
| 15 | colg 每日签到 | `colg_signin` | 2026-04-23~05-13 | 未迁移（过期） |
| 16 | 超核勇士 wpe | `dnf_chaohe_wpe` | 2026-02-05~03-04 | 未迁移（过期） |
| 17 | 心悦 wpe_dup | `dnf_xinyue_wpe_dup` | 2026-01-08~02-07 | 未迁移（过期） |
| 18 | 井盖杯挑战赛 | `jinggai_game` | 2026-01-08~01-28 | 未迁移（过期） |
| 19 | 狄瑞吉预热 | `dnf_diruiji_yure` | 2025-11-22~2026-01-29 | 未迁移（过期） |
| 20 | DNF 福利中心兑换 | `dnf_welfare` | 2025-12-06~12-10 | 未迁移（过期） |
| 21 | 发布会特别赠礼 | `dnf_press_conference_gift` | 2025-11-27~12-10 | 未迁移（过期） |
| 22 | 猪猪侠联动 | `dnf_ggbond` | 2025-10-16~11-26 | 未迁移（过期） |
| 23 | 超级会员 | `dnf_super_vip` | 2025-09-11~10-15 | 未迁移（过期）；旧版代码留有"重新启用"流程 |
| 24 | DNF 久久公益节 | `dnf_help_child` | 2025-08-28~09-10 | 未迁移（过期） |
| 25 | vp 挑战赛 | `vp_challenge` | 2025-06-20~07-31 | 未迁移（过期） |
| 26 | 挑战世界记录 | `dnf_challenge_world_record` | 2025-06-26~07-10 | 未迁移（过期） |
| 27 | start 云游戏 | `dnf_cloud_game` | （`urls.py:168`） | 未迁移（过期） |
| 28 | 周年庆网吧集结 | `dnf_netbar` | 2025-06-12~07-16 | 未迁移（过期） |
| 29 | 新职业预约活动 | `dnf_reserve` | 2025-05-22~07-09 | 未迁移（过期） |
| 30 | 助手魔界人每日幸运签 | `dnf_helper_lucky_lottery` | 2025-03-03~07-30 | 未迁移（过期） |
| 31 | 幸运色卡 | `dnf_color` | 2025-05-12~06-30 | 未迁移（过期） |
| 32 | 超核勇士 wpe_dup | `dnf_helper_wpe_dup` | 2025-05-23~07-03 | 未迁移（过期） |
| 33 | 共赴西装节 | `dnf_suit` | 2025-04-24~05-21 | 未迁移（过期） |
| 34 | 助手能量之芽 | `dnf_helper_energy_tree` | 2025-02-28~03-26 | 未迁移（过期） |
| 35 | DNF 漫画预约活动 | `dnf_comic` | 2023-12-21~2025-02-28 | 未迁移（过期） |
| 36 | 新春充电计划 | `new_year_signin` | 2025-01-26~02-12 | 未迁移（过期） |
| 37 | 集卡 | `dnf_ark_lottery` | 2025-01-16~02-14 | 未迁移（过期）；新版无集卡体系 |
| 38 | 喂养删除补偿 | `weiyang_compensate` | 2024-09-12~2025-01-16 | 未迁移（过期） |
| 39 | 嘉年华星与心愿 | `dnf_star_and_wish` | 2024-11-23~12-08 | 未迁移（过期） |
| 40 | 回流攻坚队 | `dnf_socialize` | 2024-09-12~10-13 | 未迁移（过期） |
| 41 | DNF 神界成长之路 | `dnf_shenjie_grow_up` | 2024-02-01~11-29 | 未迁移（过期） |
| 42 | 神界成长之路二期 | `dnf_shenjie_grow_up_v2` | 2024-04-18~12-31 | 未迁移（过期） |
| 43 | 神界成长之路三期 | `dnf_shenjie_grow_up_v3` | 2024-07-18~12-31 | 未迁移（过期） |
| 44 | 卡妮娜的心愿摇奖机 | `dnf_kanina` | 2024-09-12~10-09 | 未迁移（过期） |
| 45 | 勇士的冒险补给 | `maoxian` | 2024-06-13~07-25 | 未迁移（过期） |
| 46 | DNF 落地页活动_ide_dup | `dnf_luodiye_ide_dup` | （`urls.py:187`） | 未迁移（过期） |
| 47 | DNFxSNK | `dnf_snk` | 2024-04-18~05-17 | 未迁移（过期） |
| 48 | DNF 年货铺 | `dnf_nianhuopu` | 2024-02-01~02-29 | 未迁移（过期） |
| 49 | dnf 助手活动 wpe | `dnf_helper_wpe` | 2023-12-21~2024-02-11 | 未迁移（过期） |
| 50 | 拯救赛利亚 | `dnf_save_sailiyam` | 2023-12-21~2024-01-25 | 未迁移（过期） |
| 51 | DNF 马杰洛的规划 | `majieluo` | 2023-12-21~2024-01-24 | 未迁移（过期）；旧版另有独立脚本 |
| 52 | 神界预热 | `dnf_shenjie_yure` | 2023-12-07 起 | 未迁移（过期） |
| 53 | qq 视频蚊子腿-爱玩 | `qq_video_iwan` | 2023-11-16~12-19 | 未迁移（过期） |
| 54 | DNF 落地页活动（旧） | `dnf_luodiye` | 2023-12-21~2024-01-24 | 未迁移（过期） |
| 55 | DNF 娱乐赛 | `dnf_game` | 2023-11-16~11-30 | 未迁移（过期） |
| 56 | dnf 助手活动 | `dnf_helper` | 2023-12-21~2024-01-25 | 未迁移（过期） |
| 57 | 助手限定活动_3（重复条目） | `dnf_helper_limit_act_3` | 同 #1 | 未迁移（旧版重复注册） |
| 58 | 井盖杯强者之路（重复条目） | `dnf_jinggai_stronger` | 同 #2 | 未迁移（旧版重复注册） |
| 59 | DNF 格斗大赛（重复条目） | `dnf_pk` | 同 #3 | 未迁移（旧版重复注册） |

---

## 四、旧版"活动墓地"里的 65 个活动 —— 新版全部未迁移

旧版 `djc_helper_tomb.py:116-182`（6,430 行）明确注释："将几乎可以确定不再会重新上线的活动代码挪到这里"。全部未迁移。

| # | 活动名 | 方法 | # | 活动名 | 方法 |
| --- | --- | --- | --- | --- | --- |
| 1 | qq 会员杯 | `dnf_club_vip` | 34 | 翻牌 | `dnf_card_flip` |
| 2 | 集卡_旧版 | `ark_lottery` | 35 | DNF 共创投票 | `dnf_dianzan` |
| 3 | qq 视频-AME 活动 | `qq_video_amesvr` | 36 | DNF 互动站 | `dnf_interactive` |
| 4 | DNF 十三周年庆 | `dnf_13` | 37 | 心悦猫咪 | `xinyue_cat` |
| 5 | 管家蚊子腿（3 版本） | `guanjia` / `guanjia_new` / `guanjia_new_dup` | 38 | 黄钻 | `dnf_yellow_diamond` |
| 6 | DNF 强者之路 | `dnf_strong` | 39 | KOL | `dnf_kol` |
| 7 | 会员关怀（2 版本） | `vip_mentor` / `dnf_vip_mentor` | 40 | 幸运勇士 | `dnf_lucky_user` |
| 8 | DNF 福签大作战 | `dnf_fuqian` | 41 | DNF 集合站_ide | `dnf_collection_ide` |
| 9 | 燃放爆竹 | `firecrackers` | 42 | 我的小屋 | `dnf_my_home` |
| 10 | 新春福袋大作战 | `spring_fudai` | 43 | 超享玩 | `super_core` |
| 11 | 史诗之路来袭 | `dnf_1224` | 44 | DNF 冒险家之路 | `dnf_maoxian_road` |
| 12 | 暖冬好礼 | `warm_winter` | 45 | DNF 闪光杯_旧 | `dnf_shanguang` |
| 13 | dnf 漂流瓶 | `dnf_drift` | 46 | 心悦 app 周礼包 | `xinyue_weekly_gift` |
| 14 | 阿拉德勇士征集令 | `dnf_warriors_call` | 47 | dnf 助手活动 Dup | `dnf_helper_dup` |
| 15 | DNF 进击吧赛利亚 | `xinyue_sailiyam` | 48 | DNF 集合站 | `dnf_collection` |
| 16 | 2020 嘉年华签到 | `dnf_carnival` | 49 | 魔界人探险记 | `mojieren` |
| 17 | dnf 助手排行榜 | `dnf_rank` | 50 | 巴卡尔大作战 | `dnf_bakaer_fight` |
| 18 | 10 月女法师三觉 | `dnf_female_mage_awaken` | 51 | 巴卡尔对战地图 | `dnf_bakaer_map_ide` |
| 19 | 微信签到 | `wx_checkin` | 52 | 和谐补偿 | `dnf_compensate` |
| 20 | wegame 国庆 | `wegame_guoqing` | 53 | DNF 巴卡尔竞速 | `dnf_bakaer` |
| 21 | 虎牙 | `huya` | 54 | 冒险的起点 | `maoxian_start` |
| 22 | 命运的抉择挑战赛 | `dnf_mingyun_jueze` | 55 | 心悦 app 理财礼卡 | `xinyue_financing` |
| 23 | 轻松之路 | `dnf_relax_road` | 56 | dnf 周年拉好友 | `dnf_anniversary_friend` |
| 24 | WeGame Dup | `dnf_wegame_dup` | 57 | DNF 心悦 | `dnf_xinyue` |
| 25 | qq 视频蚊子腿 | `qq_video` | 58 | DNF 心悦 Dup | `dnf_xinyue_dup` |
| 26 | DNF 名人堂 | `dnf_vote` | 59 | 黑钻礼包 | `get_heizuan_gift` |
| 27 | DNF 记忆 | `dnf_memory` | 60 | 腾讯游戏信用礼包 | `get_credit_xinyue_gift` |
| 28 | 关怀活动 | `dnf_guanhuai` | 61 | 9163 补偿 | `dnf_9163_apologize` |
| 29 | DNF 公会活动（含 old_version） | `dnf_gonghui` | 62 | — | — |
| 30 | WeGame 活动_新版 | `wegame_new` | 63 | — | — |
| 31 | 组队拜年 | `team_happy_new_year` | 64 | — | — |
| 32 | hello 语音 | `hello_voice` | 65 | — | — |
| 33 | （上表按旧版原顺序列出，其中 5/7/29 各含多版本实现，实际方法数多于行数） | | | | |

> 注：墓地共 65 个注册项，含若干同活动的多个版本实现（管家蚊子腿 3 版、会员关怀 2 版、公会活动含 old_version）。上表按功能归并列示 61 行，覆盖全部方法。

**另外的"僵尸配置"**：旧版 `config.toml:301-431` 中约 50 个 `get_* = true` 开关仍全部为 true，但对应活动已在墓地/过期列表中，打开也不会执行。例如 `get_xinyue_cat`、`get_dnf_bakaer`、`get_guanjia`、`get_huya`、`get_dnf_13`、`get_dnf_comic` 等。新版完全没有这类残留——活动注册表是唯一真相源。

---

## 五、功能面逐项对比（非活动部分，全量）

### 5.1 登录与凭证

| 功能 | 旧版 | 新版 | 状态 |
| --- | --- | --- | --- |
| skey 获取 | 扫码 / 手动复制 / 账密自动登录 3 模式 | 扫码（真 skey，拒绝 p_skey 替代）/ 手动 cookie 导入 | ⚠️ **账密自动登录未迁移** |
| 自动重登 | `check_skey_expired()` + 自动 `qr_login/auto_login`、重试退避 `LoginRetryDB` | **仅有 `verify` 探测 + 提示**，失效须手动重导 | ❌ **未迁移（重要缺口）** |
| 登录域 | 10 种：normal / xinyue / qzone / guanjia / wegame / club_vip / iwan / supercore / djc / jinggai | 4 类：QQ 扫码 / 道聚城 QC / 论坛 / 心悦 + 助手链接 + 心悦 app 密文 | ⚠️ 6 种旧登录域未迁移（对应活动已死） |
| p_skey 体系 | `p_skey` 缓存 + 过期探测（超钻/黄钻接口） | 不在主链路（仅 cookie 里可能带） | ❌ 未迁移 |
| 电脑管家票据 | `qc_openid/qc_k/qc_access_token` + `guanjia_skey_version=2` | 无 | ❌ 未迁移（活动已死） |
| 爱玩 / 腾讯视频票据 | `iwan_openid/iwan_access_token`、`vuserid` | 无 | ❌ 未迁移（活动已死） |
| 助手 token | config.toml 手填 `userId/token/uniqueRoleId` + 抓包教程 | `helper-link-import` 从分享链接自动解析 4 参数 | ✅ 迁移且更友好 |
| 论坛 cookie | config.toml 手填 `dnf_bbs_cookie` | `bbs-login` 浏览器自动登录 | ✅ 迁移且更友好 |
| 心悦票据 | Selenium 登录后从页面取 openid/token | `xinyue-login` 扫码 + QQ 一致性校验 | ✅ 迁移且更友好 |
| 心悦 app 密文 | 手填到 config，Fiddler/VirtualXposed 抓包教程 | `xyapp-import` 规范化 + 校验 magic `58590100` | ⚠️ 双方都只能回放，算法不在仓库 |
| 凭证存储 | **明文** `config.toml` + `.cached/*.json` + `.db_v2/` md5 分片 JSON DB | **Fernet 加密** SQLite 3 张表 | ✅ 安全性提升 |
| 设备指纹 | `.sDeviceID.{账号}.txt`（uuid1） | `device_id`（token_hex(16)）持久化到 DB | ✅ 等价实现 |
| 票据有效性检查 | `is_xinyue_login_info_valid()` 等 + 重复 openid 检测 | `session_verify` 只读探测（QC 余额 + skey 只读 flow） | ⚠️ 新版有明确边界：余额 ok ≠ 活动可跑 |
| 多账号重复登录检测 | 串行登录比对实际 QQ，重复则清登录状态并退出 | `merge_qc_cookies` 校验 uin 一致；无全局重复检测 | ⚠️ 部分迁移 |
| 配置备份/恢复 | 多版本配置备份 + 从 user data 目录迁移旧配置 | 无 | ❌ 未迁移 |

### 5.2 运行与调度

| 功能 | 旧版 | 新版 | 状态 |
| --- | --- | --- | --- |
| 单次运行 | `python main.py`，跑完退出 | `run --account/--all` | ✅ 等价 |
| 定时调度 | 外部 GitHub Actions cron（每日 22:30）/ 云函数触发器 / 系统计划任务 | **无内置调度**（UI 的 timer 只做状态刷新） | ❌ 双方都靠外部，新版连外部配置示例都没有 |
| 多账号 | `[[account_configs]]`，默认并发 | `run --all` 遍历；UI 执行页一次只能选一个账号 | ⚠️ CLI 支持，UI 不支持批量账号 |
| 并发执行 | 多进程池（按账号 / 账号×活动"超快速模式"），pool size 多档 | 无并发，串行 | ❌ 未迁移（且旧版同账号内并发已废弃） |
| 失败重试 | `RetryConfig` 3 次 + 登录重试 6 次 + 验证码自动处理 + 退避学习 | 无通用重试；仅签到活动内部「系统繁忙」3 次 | ❌ 未迁移（重要缺口） |
| 验证码处理 | 滑动验证码自动识别 + 历史成功偏移学习 | 无 | ❌ 未迁移（活动已死/扫码为主） |
| 首次运行门控 | `first_run.py`（once/daily/weekly/monthly/yearly） | 无 | ❌ 未迁移（JSON 时间窗部分替代） |
| 仅首账号调试模式 | `run_first_account_only` | 无 | ❌ 未迁移（低价值） |
| 手动参与提示 | `show_tips()`：工具下载/视频教程/编年史说明/卡赞联动预约提示 + 7 条已注释 | 无对应机制（README/UI 提示部分覆盖） | ❌ 未迁移 |
| 结束态钩子 | 编年史二次领取、心悦组队领奖、赠卡、公告、统计、备份 | 无 | ❌ 未迁移 |
| 单实例保护 | `allow_only_one_instance` + `kill_other_instance_on_start` | 无 | ❌ 未迁移 |
| 运行记录 | 日志 + `show_usage.py` 概览 | SQLite `run_records` 7 类错误分类 + UI 记录页筛选 | ✅ 新版更强 |
| 结果统计口径 | 日志文本 | **所有"跳过"都记 success**，真实领取数需解析 message | ⚠️ 新版已知缺陷 |

### 5.3 UI / 交互

| 功能 | 旧版 | 新版 | 状态 |
| --- | --- | --- | --- |
| CLI | 3 个参数，无子命令 | 23 个子命令【实测】 | ✅ 新版远超 |
| GUI | PyQt5 配置工具 3,975 行（4 Tab：付费/其他功能/公共配置/账号配置） | NiceGUI Web UI 5 页：看板/账号凭证/执行控制/运行记录/活动配置 | ✅ 形态替换，跨平台更好 |
| 主题切换 | 无 | 亮/暗双主题 | ✅ 新增 |
| 活动中文名 | 配置 UI 里中文，CLI 日志英文 code | 全链路中文名 + code 副标题 | ✅ 新增 |
| 二维码登录 | Selenium 打开页面，手机扫码（无本地二维码投屏） | QR 投屏：容器无桌面时 headless 抓 `#qrlogin_img` 每 2 秒刷新；本地有头浏览器 | ✅ 新增 |
| 活动配置 GUI | 配置 UI 里勾选 `get_*` 开关（约 100 个） | 表单编辑器 + JSON 源码 + 校验 + 热重载 + 增删改查 | ✅ 新版远超 |
| 按步骤调试 | 无 | 单步调试器（展开 repeat、when 跳过、请求/响应/变量快照、脱敏） | ✅ 新增 |
| 日志展示 | 终端彩色日志 | 终端风富文本日志（UI）+ 彩色状态徽章 | ✅ 等价增强 |
| 自动刷新 | 无 | 看板 30s / 记录页 15s / 日志 0.2s / 验证进度 0.15s / 二维码 0.5s | ✅ 新增 |
| 通知推送 | **无**（仅 MessageBox + GitHub 远程公告） | **无** | ❌ 双方都缺：邮件/微信/钉钉/Telegram/Webhook 全都没有 |
| 远程公告 | GitHub raw `notices.txt` + `NoticeShowType`（once/daily/.../deprecated）+ 归档 | 无 | ❌ 未迁移 |
| 使用统计上报 | GA / GA4 / LeanCloud + `show_usage.py` | 无 | ✅ 有意移除（隐私更好） |

### 5.4 配置系统

| 功能 | 旧版 | 新版 | 状态 |
| --- | --- | --- | --- |
| 格式 | TOML（`config.toml` 1206 行 + `config.example.toml` 1336 行 + local 覆盖 + cloud 远程） | `.env`（`DNF_` 前缀，7 项）+ JSON 活动定义 + SQLite | ✅ 形态替换 |
| 活动定义 | 硬编码在 `djc_helper.py` + `urls.py` + `djc_helper_tomb.py` + `urls_tomb.py` 四处 | `definitions/*.json`（6 个）+ Python 适配器（5 个）+ 注册表 | ✅ 大幅简化，可热重载 |
| 配置化活动引擎 | 无 | IDE + HTTP 双引擎，4 种步骤（op/query/skip/repeat）、8 种 when 操作符、变量/extract/repeat | ✅ 全新能力 |
| 云配置下发 | `config.cloud.toml` 从 GitHub raw 拉黑名单/付款开关/更新条件 | 无 | ❌ 未迁移 |
| 黑名单 | `black_list.py` 硬编码 12 条 + 云追加 | 无 | ❌ 未迁移（己方账号工具不需要） |
| 付费校验 | 卡密/DLC/推荐人/购买查询/`UserBuyInfoDB` | 无 | ✅ 有意移除（开源工具不该有） |
| Docker 配置 | `DJC_HELPER_CONFIG_TOML` / BASE64 / LZMA / JSON 四种注入 | `.env` + `DNF_DEFINITIONS_DIR` 挂载 | ⚠️ 形态不同，能力等价 |
| 时间/时区 | 本地时间散落处理 | `timeutil` 业务时区（naive UTC 存储）+ JSON 时间窗 | ✅ 更规范 |

### 5.5 部署与工程

| 功能 | 旧版 | 新版 | 状态 |
| --- | --- | --- | --- |
| 打包 exe | PyInstaller + UPX + Bandizip 压缩 + 增量补丁（hdiffz/hpatchz）+ 蓝奏云/alist 分发 | 无 | ❌ 未迁移（uv 源码运行替代） |
| 自动更新 | `auto_updater.py` + DLC + 版本检查 + 手动更新提示 | 无 | ❌ 未迁移 |
| Docker | docker-compose（4 种配置注入） | Dockerfile（Python 3.12-slim + Chromium + 中文字体）+ compose + `/health` | ✅ 迁移且更清晰 |
| 腾讯云函数 | `main_scf.py` + Flask `/event-invoke` | 无 | ❌ 未迁移 |
| CI | 9 个 GitHub Actions（run / run_docker / run_ubuntu / build / package / pytest / linter / sync gitee / codeql）+ dependabot | 无仓库内 CI 配置 | ❌ 未迁移 |
| 多平台 | Windows 7/10/11、Ubuntu 桌面/服务器、WSL | Python 跨平台 + Web UI + Docker | ✅ 等价或部分更强 |
| 包管理 | pip + requirements.txt + venv 初始化脚本 | uv + uv.lock + Makefile | ✅ 更现代 |
| 代码质量 | tox / ruff / mypy / pre-commit / coverage | ruff / mypy strict（63 文件）/ 188 测试 | ✅ 等价 |
| 测试 | 6 个零散测试文件 | 24 文件 / 188 用例 | ✅ 远超 |

### 5.6 旧版独立小工具与杂项（新版全未迁移，逐项列出）

| 工具 | 旧版作用 | 新版迁移 |
| --- | --- | --- |
| `ark_lottery_special_version.py` | 集卡赠卡专用版入口 | ❌ 未迁移（集卡活动已死） |
| `my_home_special_version.py` | 我的小屋专用版入口 | ❌ 未迁移（活动已死） |
| `process_my_home.py` | 小屋分享码清洗统计 | ❌ 未迁移 |
| `sell_cards.py` | 命令行赠卡/卖卡工具 | ❌ 未迁移 |
| `majieluo.py` | 马杰洛发箱/开箱半自动脚本 | ❌ 未迁移 |
| `qzone_activity.py` | QQ 空间活动实现（集卡/征集令/会员关怀） | ❌ 未迁移 |
| `others/activity_stat/act_stat.py` | 活动频次统计（4 份 CSV） | ❌ 未迁移 |
| `check_first_run.py` | 首次运行使用须知弹窗 | ❌ 未迁移 |
| `server.py` | 付费服务 8438 / 组队匹配 8439 / alist 5244 | ❌ 未迁移 |
| `download.py` / `upload_lanzouyun.py` / `alist.py` / `compress.py` | 下载、蓝奏云上传、alist、压缩 | ❌ 未迁移 |
| `_build.py` / `_package.py` / `_release.py` / `_create_patches.py` 等 | 构建发布链 | ❌ 未迁移 |
| `auto.js` 系列（6 个脚本） | 独立仓库 fzls/autojs：_common/dnf_helper/hello_voice/wegame/wx_dnf_checkin/xinyue | ❌ 不在旧版仓库本身，新版亦无 |
| `使用教程/使用文档.docx`、`付费指引.docx` | 二进制文档 | ❌ 未迁移（新版用 Markdown 文档替代） |
| `utils/` 下的 reference_data、图标、便携 chrome/driver、hdiffz 等 | 运行依赖资源 | ❌ 未迁移（新版仅需 public_key.der + Chromium） |
| 墓地表 `urls_tomb.py`、配置 UI 的"过期活动快速加回"列表 | 历史活动复活能力 | ❌ 未迁移（新版可从 JSON 模板重建，但无历史活动库） |

---

## 六、新版独有的能力（旧版完全没有）

| 能力 | 说明 |
| --- | --- |
| JSON 活动定义 + 双引擎 | 活动从代码解耦，改 JSON 即生效，无需改 Python/重打包 |
| 4 种步骤 + when + extract + repeat | 声明式编排，支持条件跳过、变量抽取、循环、提前跳出 |
| 表单式活动编辑器 | 779 行 `form_editor.py`，折叠区块、键值表、when/extract 表格化编辑 |
| 单步调试器 | 真实请求 + 栈式 repeat 展开 + 请求/响应/变量快照 + 脱敏 |
| Web UI 五页 | 看板/账号凭证/执行控制/运行记录/活动配置，跨浏览器跨平台 |
| Fernet 加密凭证 | 旧版明文 TOML |
| 登录态预检 | 运行前服务端只读探测，明确失效时拦截账号全部活动 |
| 7 类结构化错误分类 | `ErrorKind`（登录失效/风控/网络/配置/条件未达/已领取/内部） |
| 文档体系 | 4 份 Markdown（配置参考/编辑器教程/可行性评估/专项发布说明）+ 7 截图 + 2 SVG |
| 188 自动化测试 | 含真实抓包样本锁定签名（编年史 HMAC-SHA1） |

---

## 七、开发进度不完整的部分（按优先级）

### P0 — 影响日常使用

1. **自动重登缺失**：skey 有效期几小时到一天，旧版每次运行自动探测并重登，新版失效后必须手动 `qr-login`/`import-cookie`。这是日常最容易遇到的问题。
2. **定时调度缺失**：旧版虽也靠外部 cron，但有现成的 GitHub Actions workflow 可直接用；新版没有任何定时示例或内置调度，用户需自己配。
3. **"跳过"全记 success**：未导入 QC、未绑定角色、窗口外、已领取都落库为 success，统计里看不出真实领取数（README 已承认）。
4. **心悦 app 密文只能手工抓包**：机制所限，评估文档已判定"自动获取/解密不现实"。
5. **助手三件套只能手机手动取**：多账号同手机依次登录会使前一个 token 失效，需应用多开/模拟器。

### P1 — 明确的功能缺口

6. 编年史 / 心悦特权专区的**自动匹配搭档**未迁移（旧版依赖的作者匹配服务已不可用，属"无法迁移"而非"没做"）。
7. 道聚城迁移了签到 + 累计奖励 +（P1-7 新增）**余额查询诊断活动 `djc_balance`**；**兑换 / 许愿 / 手游礼包 / 余额流水**仍未迁移——经逐项核对，兑换需新增商品配置体系且涉及真实消费、许愿依赖王者荣耀绑定、手游礼包旧版有签名 bug、流水查询是死代码，均判定暂不迁移，详见 [道聚城扩展迁移核对](djc-extension-migration.md)。
8. **通用失败重试**未迁移（旧版 3 次请求重试 + 6 次登录重试 + 退避学习）。
9. **通知推送**：两版都没有邮件/微信/钉钉/Telegram/Webhook，运行完不会主动告知结果。
10. **UI 不支持一次选多账号执行**：CLI `run --all` 支持，Web UI 执行页只能单选账号。
11. **云函数入口、CI、自动更新、打包分发**未迁移。

### P2 — 已知缺陷与文档不一致（见盘点明细）

12. `unavailable_reason` 在配置化活动里非空会**直接不注册**，而教程说"看板显示不可用：原因"——语义不一致。
13. 表单编辑器缺 `break_codes` 字段（引擎和 JSON 支持，UI 编辑不了）。
14. `activity_settings.extra_json`、`UI 调试的 device_id 持久化`、`UI 缺 qc-import/qc-clear 按钮`等小缺口。
15. 文档过期：`activity-config.md` 仍写"engine 只支持 ide"、"重启 CLI 生效"、method 列表漏 `POST_FORM_TEXT`；`README` 一处说"不开放任何网络端口"但 UI 默认监听 `0.0.0.0:8080`；`core/constants.py` 的 `APP_VERSION` 仍是 0.1.0；`timeutil.py` 引用了不存在的文档路径。
16. ~~`dnf_recall_guide` 注册表显示"可用"但窗口已结束~~ → **已修正**：为其设 `unavailable_reason`，看板/CLI 明确显示「不可用：官方窗口已结束」，执行前拦截（P2-10）。

### P3 — 有意不做（不需要补）

17. 124 个过期/墓地活动、约 50 个僵尸配置开关、付费/DLC/卡密体系、统计上报、10 种登录域中的 6 种（对应活动已死）、Proxy 兼容老配置等 —— 这些是历史包袱，不该迁移。
18. SSL Pinning 绕过 / App 密文解密 / Androws 自动化 —— 评估文档判定成本高风险大，建议不做。

---

## 八、迁移完成度小结

| 层面 | 完成度 | 说明 |
| --- | --- | --- |
| 活跃活动功能 | **100%（11/11）** | 全部注册可用，2 个受官方限制、2 个部分迁移 |
| 活动可维护性 | **100%** | JSON 配置化 + 表单编辑器 + 调试器，远超旧版 |
| 凭证获取 | **约 80%** | 常用方式全部有，自动重登/账密登录缺失 |
| 调度与自动化 | **约 30%** | 单次执行可，定时/并发/重试基本空白 |
| 外围工具链 | **约 20%** | 打包/更新/CI/云函数/小工具/公告未迁移 |
| 工程质量 | **显著提升** | 188 测试、strict 类型检查、加密存储、结构化文档 |
| 历史包袱清理 | **100%** | 124 个死活动 + 50 个僵尸开关全部未带入 |

**总体判断**：重构版的定位已经从"旧版的逐行移植"转向"以活动配置引擎为核心的新工具"。核心领取能力已完全对齐，差距集中在自动化运维（定时、重登、重试、通知）和历史外围工具。如果目标是"日常挂机领取"，优先补 P0 的 1-3 项；如果目标是"活动维护效率"，当前完成度已经很高。

---

## 九、核对方式（可复现）

```bash
# 新版
cd D:/Workspace/Documents/projects/activate-helper
uv run pytest --collect-only -q | tail -2          # 188 tests collected
uv run python -c "from app.activities.registry import all_activities; print(len(all_activities()))"  # 11
grep -n 'version = ' pyproject.toml                  # 0.11.0

# 旧版
cd D:/Workspace/Documents/projects/djc_helper
grep -n 'now_version\|ver_time' version.py          # 22.17.0 / 2026.11.26
sed -n '673,695p' djc_helper.py                     # free_activities + payed_activities
grep -n 'def .*activities' djc_helper.py djc_helper_tomb.py
wc -l main.py djc_helper.py djc_helper_tomb.py config.py config_ui.py qq_login.py urls.py urls_tomb.py
```
