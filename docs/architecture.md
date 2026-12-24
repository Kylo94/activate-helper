# 架构与活动清单

返回 [README](../README.md)。

## 架构

```text
src/app/
├── cli.py                     # 命令行入口：参数解析与命令分发
├── config.py                  # 配置加载与启动校验（密钥、时区）
├── accounts.py                # 账号、登录态、活动开关的增删查
├── runner.py                  # 执行引擎：装配上下文、捕获异常、落库
├── session_verify.py          # 登录态只读探测（skey / 道聚城 QC / 助手）
├── crypto.py / security.py    # 签名算法与 Fernet 加解密
├── models/                    # SQLAlchemy ORM（账号/会话/开关/扩展凭证/记录）
├── db.py                      # engine / session / schema
├── sessions/                  # 纯 HTTP 扫码（主用）、浏览器扫码（备用）、静默登录与票据复用
├── http/                      # HTTP 客户端与腾讯接口 URL 构造
├── services/role_binding.py   # 道聚城角色 → 活动角色自动绑定
├── activities/
│   ├── base.py                # Activity 抽象、ActivityContext、ActivityResult
│   ├── registry.py            # 活动注册表
│   ├── step_client.py         # 步骤执行器协议（两套引擎共用）
│   ├── ide.py                 # IDE 请求客户端（token、已领取态）
│   ├── templating.py          # 变量渲染与数组/对象路径抽取
│   ├── expressions.py         # 配置可用的安全表达式函数白名单
│   ├── auth_plugins.py        # milo / start / ceiba / helper_hmac 认证插件
│   ├── http_client.py         # 通用 HTTP 请求客户端（认证/渲染/JSONP）
│   ├── xinyue_wpe_common.py   # 心悦 WPE 公共鉴权、appid 回退、解析与文案
│   ├── kazan_common.py        # 卡赞后台公共两段式鉴权、端游角色自动绑定、写接口节流/限频退避
│   ├── sign_errors.py         # sDjcSign 签名失效的公共识别与提示
│   ├── config_loader.py       # JSON 配置加载与校验（ide / http）
│   ├── configured_ide.py      # IDE 配置驱动执行引擎
│   ├── configured_http.py     # HTTP 配置驱动执行引擎
│   ├── builtin/               # Python 适配器（道聚城签到、编年史、心悦 WPE/镖局、小酱油）
│   └── definitions/*.json     # ★ 活动定义（新增活动改这里）
├── ui/                        # Web UI（NiceGUI）
│   ├── app.py                 # 页面注册与启动入口
│   ├── services.py            # UI 服务层（复用业务逻辑 + 二维码会话）
│   ├── navigation.py          # 页签导航
│   ├── state.py               # 账号状态与订阅（运行账号范围 + 共享活动勾选）
│   ├── chronicle_settings.py  # 编年史专属设置弹窗
│   ├── form_editor.py         # 活动配置表单编辑器（填表式 → JSON）
│   └── pages/                 # 四个页面模块（工作台/账号/活动设置/运行记录）
└── core/                      # 日志、常量、时间工具

Dockerfile / docker-compose.yml # 容器部署（Compose 从 Docker Hub 拉取镜像）
data/dnf_helper_local.db       # 本地数据库（已 gitignore）
docs/activity-config.md        # ★ JSON 配置完整参考
docs/activity-editor.md        # ★ 活动配置编辑器操作教程
docs/scheduling.md             # ★ 定时执行指南（cron / Docker ofelia）
docs/change-summary.md         # 本轮改动总览（扫码统一化与分发修复）
docs/activity-generation/      # 从活动链接生成脚本的完整分析记录
.github/workflows/docker.yml   # 构建并推送 Docker Hub 镜像（仅大版本 vX.0.0 tag 触发）
docker-compose.cron.yml        # Docker 定时执行示例（ofelia，同样拉取远端镜像）
```

一次 `run` 的调用链：

```text
cli.run
  └─ runner.run_activity_for_account
       ├─ 解密登录态 + 扩展凭证、构造 ActivityContext
       ├─ get_activity(code)
       │    ├─ engine=ide  → ConfiguredIdeActivity → IdeClient
       │    ├─ engine=http → ConfiguredHttpActivity → ConfiguredHttpClient
       │    └─ Python 活动 → builtin/（签到、编年史、心悦 WPE/镖局、小酱油）
       ├─ [可选] RoleBindingService 读取道聚城角色
       ├─ Activity.run()
       │    └─ _execute_steps() 逐条执行 JSON steps（两套引擎共用）
       └─ 写 RunRecord（success / failed + category）
```

## 当前活动

| code | 名称 | 引擎 | 内容 | 有效期 / 前置 |
| --- | --- | --- | --- | --- |
| `dnf_bind_phone` | 绑定手机活动 | IDE | 首次绑定奖励、每月积分、百宝库自动兑换（按账号设置道具与次数，2025/7/1–2029/3/31 23:59） | 本期兑换窗口内 |
| `dnf_luodiye` | DNF 落地页活动 | IDE | 见面礼、每日活跃礼、补签任务、循环抽奖、8 档累计奖励 | 至 2027-01-06 |
| `dnf_recall_guide` | 回流引导秘籍 | IDE | 记录浏览、领右侧「全民礼」挂件奖励 | 长期有效（需先记录浏览） |
| `dnf_lucky_coin` | 土罐的幸运金币 | HTTP | 每日任务、快速抽奖、挑战奖、积分兑换 | 至 2026-12-06；需助手三件套；当前 `disabled=true`（窗口已结束） |
| `dnf_bbs_signin` | DNF 论坛签到 | HTTP | 论坛每日签到，并检测积分商城是否仍有可兑换商品（当前全部到期时给出提示） | 需 `bbs_cookie` |
| `xiaojiangyou` | 小酱油周礼包 | Python | 每周礼包、生日礼包 | 需 QC + 道聚城角色 |
| `xinyue_battle_ground` | 心悦特权专区 | Python | 按等级领周/月礼包、返利勇士币 | 需 `xy_openid`/`xy_token` |
| `xinyue_escort` | 荣耀镖局 | Python | 三档运镖、队伍幸运加成、抽奖券抽奖、可选组队 | 需 `xy_openid`/`xy_token` + 道聚城角色；**无需抓包密文** |
| `djc_daily_sign` | 道聚城每日签到 | Python | 每日签到、聚豆、累计签到奖励 | 需道域 `skey` + QC 登录态；新版 IGW 链路 |
| `djc_balance` | 道聚城余额诊断 | Python | 只读查询聚豆余额（诊断用途，默认不启用） | 需 QC 登录态 |
| `dnf_chronicle` | DNF 助手编年史 | Python | 签到奖励、任务经验、等级奖励、兑换、抽奖、QQ 绑定、固定搭档绑定 | 需助手三件套；自动匹配搭档服务已下线 |
| `dnf_column_subscribe` | 专栏订阅有礼 | Python | 订阅助手专栏、按个人/全站订阅里程碑领奖 | 需助手三件套 + 道聚城绑定角色；App 内票据 |
| `dnf_miracle_gift` | 神迹冒险家见面礼 | Python | 从 gbot/Ceiba 资格列表领取四个见面礼/抽奖礼包 | 需心悦/道聚城票据或 QQ 登录态；不强制绑定角色 |
| `kazan_milestone` | 卡赞预约里程碑 | Python | 票据换 JWT 后按里程碑列表领取端游/手游各 6 档礼包 | 需道聚城 QQ 互联票据(appid 1101958653)、已预约；端游角色自动绑定、手游需手动绑定 |
| `wechat_circle_signin` | 微信游戏圈签到有礼 | Python | 每日签到 + 领取已达成档位奖励 + 复用道聚城角色自动绑定 | 需 `wechat_game_url`（含微信客户端票据的完整页面 URL）；微信侧 QQ 互联授权需先在微信内授权一次，之后脚本可自动绑定角色 |
| `start_dnf_cloud_welfare` | START DNF云游戏福利 | Python | 按动态任务配置领取每日/每周/每月与会员礼包，自动消耗抽奖券 | 需 `start_token`（START 云游戏 Cookie）；任务/抽奖 flow 从 `query-act` 动态读取，角色绑定异常时逐项跳过 |
| `xinyue_shangguang_cup` | 心悦赏光杯 | JSON | 从 tgclub 资格 flow 540244 的 `holdList` 动态领取全部可领礼包 | 需 `xy_openid`/`xy_token` 或 QQ 主态 uin/skey；WPE 认证与 appid 回退复用公共插件 |
| `xinyue_carnival` | 心悦嘉年华 | JSON | 从 tgclub 资格 flow 534981 的 `holdList` 领取 `total=1` 的专属礼礼包，按 flow 黑名单排除幸运转盘/积分池/报名任务 | 需 `xy_openid`/`xy_token` 或 QQ 主态 uin/skey；内层 `data.ret` 判业务成功，WPE 认证复用公共插件 |
| `dnf_wegame_carnival` | DNF WeGame嘉年华 | Python | 查询绑定角色与初始化资格后，领取见面礼、任务硬币、兑换/加倍奖励并消耗抽奖次数 | 需 QQ 主态 skey（或 QC 凭证）；用道聚城角色自动绑定活动角色，道聚城未绑定时跳过 |
| `dnf_cover_challenge` | DNF井盖杯挑战赛 | Python | 领取四周见面礼、每日/每周/重复任务战令经验与 1–30 级战令奖励 | 需 QQ 主态 skey（或 QC 凭证）；用道聚城角色自动绑定活动角色；11–30 级需已有 2/3 人队伍 |

几个活动的额外说明：

- **道聚城签到**：走新版 IGW `app.sign.query/checkin/receive/record` 链路，客户端参数对齐 Android v5.0.7.38
  （`appVersion=5007038`、64 位 `sDeviceID`）。`sDjcSign` 明文为
  `账号标识 + "+" + sDeviceID + "+" + 毫秒时间戳 + "+" + appVersion`，经 AES-ECB + RSA/PKCS1 加密后转 hex；
  注意签名用**毫秒**时间戳，而 URL 里的 `djcRequestId` 用**微秒**。依赖道域 `skey`（派生 `p_tk`）与 QC 登录态，
  两个登录态需都有效。重复领取返回「礼包单版本new异常」视为已领取。
  签名参数变更通过 `app/activities/sign_errors.py`
  公共识别，签到、余额、角色绑定与配置驱动 HTTP 活动都会给出统一提示。
- **编年史**：userId/token/uniqueRoleId 是账号级配置，推荐账号页「助手凭证 → 扫码登录」（纯 HTTP，自动补齐 `helper_roleId`），`helper-link-import` 与网页回填保留作降级。脚本可完成签到/礼物、任务经验领取、等级奖励、兑换、抽奖、QQ 绑定与固定搭档绑定；只有周任务 `047/008/049` 会 `actionreport`，其余任务只尝试领取经验不做无效上报。助手签到、浏览资讯、游戏内行为任务无法脚本完成，需手动或 auto.js。自动匹配搭档依赖作者自建服务，现已不可用；有固定搭档时可用 `helper_partner_userId` 让脚本绑定。
- **荣耀镖局**：走 `agw.xinyue.qq.com` 的 WPE 明文接口。只需心悦票据和道聚城绑定角色，**不需要任何抓包密文**，adb/WebView 抓包对它也用不上。流程：维护检测 → 组队（可选）→ 三档运镖（131323/131322/131305）→ 队伍幸运加成（131432）→ 抽奖（131324，次数查 131051）→ 任务状态查询。组队由 `xy_team_mode` 控制：`off`（默认，仅个人）、`local_leader`（本地固定队队长，建队后写队伍缓存 `escort_team_cache.json`）、`local_member`（本地固定队队友，按缓存 ID 加入）、`manual`（手填 `xy_team_code` 互组）。活动设置页「镖局设置」先实时识别队伍状态，未组队时可选本地队友或手填队伍 ID（含手机端已建队场景），双方各自使用自己的登录态、仅调用官方 WPE 接口，不含第三方匹配服务。

> 心悦 app 的 G 分兑换（抓包密文回放）功能已在 v1.0.0 下架：加密在 App native 层完成，仓库无算法/密钥，只能回放用户抓包 body，且每个兑换每天仅能抓一次，投入产出比过低。相关活动、CLI 命令与 UI 入口均已移除。

凭证的获取方式见 [登录态与凭证管理](credentials.md)，全部可用命令行自动获取。

配置字段、两套引擎的区别、变量渲染、从零新增活动的步骤，见 **[活动配置文档](activity-config.md)**。
