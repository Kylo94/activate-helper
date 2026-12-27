# 架构与活动清单

返回 [README](../README.md)。

## 架构

```text
src/
├── app_update_boot.py         # 客户端热更新引导器（导入 app 前验签挂载覆盖层）
└── app/
    ├── cli.py                 # 命令行入口：参数解析与命令分发
    ├── config.py              # 配置加载与启动校验（密钥、时区、授权服务）
    ├── accounts.py            # 账号、登录态、活动开关与账号优先级
    ├── runner.py              # 执行引擎：装配上下文、捕获异常、落库、事件流
    ├── session_verify.py      # 登录态只读探测（skey / 道聚城 QC / 助手）
    ├── license.py             # 授权 token 本地加密存储与 Ed25519 离线验签
    ├── machine_id.py          # 机器码持久化（与数据目录解耦）
    ├── escort_team.py         # 荣耀镖局本地固定队 WPE 封装与队伍缓存
    ├── update_notes.py        # 更新内容短摘要（单行去 Markdown、限长）
    ├── playwright_runtime.py  # 精简版按需下载 Playwright 驱动（免费、按平台）
    ├── crypto.py / security.py # 签名算法与 Fernet 加解密
    ├── models/                # SQLAlchemy ORM（账号/会话/开关/扩展凭证/记录/授权）
    ├── db.py                  # engine / session / schema
    ├── sessions/              # 纯 HTTP 扫码（主用）、浏览器扫码（备用）、静默登录与票据复用
    ├── http/                  # HTTP 客户端与腾讯接口 URL 构造
    ├── desktop/               # 启动器（tkinter）：主服务、更新与重启、授权激活、环境检测、浏览器内核、数据目录与服务子进程
    ├── services/role_binding.py # 道聚城角色 → 活动角色自动绑定
    ├── activities/
    │   ├── base.py                # Activity 抽象、ActivityContext、ActivityResult、tier / settings_schema
    │   ├── registry.py            # 活动注册表（内置 / 配置 / 付费插件独立通道）
    │   ├── remote.py              # 授权服务端活动包拉取、验签、逐文件校验与动态导入
    │   ├── free_list.py           # 客户端免费活动白名单
    │   ├── plugin_api.py          # 服务端 .py 插件的注册接口
    │   ├── step_client.py         # 步骤执行器协议（两套引擎共用）
    │   ├── ide.py                 # IDE 请求客户端（token、已领取态）
    │   ├── templating.py          # 变量渲染与数组/对象路径抽取
    │   ├── expressions.py         # 配置可用的安全表达式函数白名单
    │   ├── auth_plugins.py        # milo / start / ceiba / helper_hmac 认证插件
    │   ├── http_client.py         # 通用 HTTP 请求客户端（认证/渲染/JSONP）
    │   ├── xinyue_wpe_common.py   # 心悦 WPE 公共鉴权、appid 回退、解析与文案
    │   ├── kazan_common.py        # 卡赞后台公共两段式鉴权、端游角色自动绑定、写接口节流/限频退避
    │   ├── sign_errors.py         # sDjcSign 签名失效的公共识别与提示
    │   ├── milo_common.py         # Milo/AMS 短 token、flowId、jData 解析公共层
    │   ├── config_loader.py       # JSON 配置加载与校验（ide / http）
    │   ├── configured_ide.py      # IDE 配置驱动执行引擎
    │   ├── configured_http.py     # HTTP 配置驱动执行引擎
    │   ├── builtin/               # 内置免费活动注册入口（寄存器，配置驱动活动由 definitions 生成）
    │   └── definitions/*.json     # 免费内置活动定义（白名单内，全部由 JSON 声明）
    ├── ui/                        # Web UI（NiceGUI）
    │   ├── app.py                 # 页面注册与启动入口
    │   ├── services.py            # UI 服务层（复用业务逻辑 + 二维码会话）
    │   ├── state.py               # 账号状态与订阅（运行账号范围 + 共享活动勾选）
    │   ├── dialogs.py             # root_dialog()：弹窗挂 client 根槽，避免局部刷新关闭
    │   ├── activity_settings_dialog.py # 按插件 schema 自动渲染的通用设置弹窗
    │   ├── escort_settings.py / escort_team_service.py # 荣耀镖局本地组队设置
    │   ├── chronicle_settings.py / bind_phone_settings.py # 专属设置弹窗
    │   ├── form_editor.py         # 活动配置表单编辑器（填表式 → JSON）
    │   └── pages/                 # 工作台 / 账号 / 活动定义调试 / 运行记录（更新与授权见 desktop/）
    └── core/                      # 日志、常量、时间工具

Dockerfile / docker-compose.yml # 容器部署（Compose 从 Docker Hub 拉取镜像）
packaging/                     # PyInstaller spec、三平台打包与启动器图标资源
data/dnf_helper_local.db       # 本地数据库（已 gitignore）
docs/activity-config.md        # ★ JSON 配置完整参考
docs/activity-editor.md        # ★ 活动配置编辑器操作教程
docs/scheduling.md             # ★ 定时执行指南（cron / Docker ofelia）
docs/activity-dates.md         # 时间窗判定规则与实时活动清单查看方式
docs/change-summary.md         # 历史改动总览（扫码统一化与分发修复）
docs/activity-generation/      # 从活动链接生成脚本的完整分析记录（收费活动同步归档在服务端 dev-docs/activity-generation/）
.github/workflows/release.yml  # 三平台打包与 Release（仅整包 vX.Y.0 tag 触发）
.github/workflows/docker.yml   # 构建并推送 Docker Hub 镜像（仅整包 vX.Y.0 tag 触发）
docker-compose.cron.yml        # Docker 定时执行示例（ofelia，同样拉取远端镜像）
```

一次 `run` 的调用链：

```text
[打包版 / Docker / boot_main] app_update_boot.install_overlay()
  └─ 验签 + 逐文件 sha256 校验后挂载 ~/.dnf-helper/app_update/ 覆盖层
cli.run / UI 后台线程
  └─ runner.run_activity_for_account
       ├─ preflight_session：按活动 required_sessions 检查对应渠道，仅拦失效渠道
       ├─ 解密登录态 + 扩展凭证、构造 ActivityContext
       ├─ get_activity(code)
       │    ├─ 内置免费活动 → definitions/*.json（全部配置驱动）
       │    └─ 服务端付费活动 → activities/remote.py 从本地活动包缓存（JSON 定义或 .py 插件）动态导入
       ├─ [可选] RoleBindingService 读取道聚城角色
       ├─ Activity.run()
       │    ├─ JSON 活动 → _execute_steps() 逐条执行（两套引擎共用）
       │    └─ Python 活动 → 自定义流程，按需声明 SETTINGS_SCHEMA 供设置弹窗通用渲染
       ├─ 通过 RunEvent 把步骤推送给 Web 工作台活动卡片（进度条 / 明细弹窗）
       └─ 写 RunRecord（success / skipped / failed + category）
```

## 活动来源

客户端只打包免费白名单内的内置活动（见 `src/app/activities/free_list.py` 与 `definitions/`、`builtin/`）；其余活动由授权服务端以签名活动包形式下发（JSON 配置或 `.py` 插件），经 `activities-sync` 拉取、Ed25519 验签、逐文件 sha256 校验后写入用户目录并动态注册。活动会随官方时间窗自动归档，服务端发布时也会排除已结束活动。

两条热更新通道鉴权不同：**客户端源码热更新**（`client-update` / `/api/v1/client-bundle`）对所有用户免费、无需 license，只下发 `src/app` 下的纯 Python / 内置定义，按数字版本保留当前生效版 + 1 个回退版；**付费活动包**（`activities-sync` / `/api/v1/bundle`）需要有效授权。两者清单都带 Ed25519 签名的简短 `notes`，用于在启动器「更新」页显示一行更新内容；客户端热更新清单另存 `notes_full` 完整说明，并通过免费的 `/api/v1/client-bundle/history` 返回全部历史版本，供启动器点击顶部版本徽章查看更新历史。客户端更新后需重启整个客户端；活动包更新后若主服务正在运行，只需重启后台 Web 子进程即可重新注册活动。

因此**文档不写死当前活动清单**，实时列表、启用状态、有效期与不可用原因请用下面的命令或 Web 工作台查看：

```bash
uv run python -m app.cli activities
```

几个内置活动的额外说明：

- **道聚城签到**：走新版 IGW `app.sign.query/checkin/receive/record` 链路，客户端参数对齐 Android v5.0.7.38
  （`appVersion=5007038`、64 位 `sDeviceID`）。`sDjcSign` 明文为
  `账号标识 + "+" + sDeviceID + "+" + 毫秒时间戳 + "+" + appVersion`，经 AES-ECB + RSA/PKCS1 加密后转 hex；
  注意签名用**毫秒**时间戳，而 URL 里的 `djcRequestId` 用**微秒**。依赖道域 `skey`（派生 `p_tk`）与 QC 登录态，
  两个登录态需都有效。重复领取返回「礼包单版本new异常」视为已领取。
  签名参数变更通过 `app/activities/sign_errors.py`
  公共识别，签到、余额、角色绑定与配置驱动 HTTP 活动都会给出统一提示。
- **编年史**：userId/token/uniqueRoleId 是账号级配置，推荐账号页「助手凭证 → 扫码登录」（纯 HTTP，自动补齐 `helper_roleId`），`helper-link-import` 与网页回填保留作降级。脚本可完成签到/礼物、任务经验领取、等级奖励、兑换、抽奖、QQ 绑定与固定搭档绑定；只有周任务 `047/008/049` 会 `actionreport`，其余任务只尝试领取经验不做无效上报。助手签到、浏览资讯、游戏内行为任务无法脚本完成，需手动或 auto.js。自动匹配搭档依赖作者自建服务，现已不可用；有固定搭档时可用 `helper_partner_userId` 让脚本绑定。
- **荣耀镖局**：走 `agw.xinyue.qq.com` 的 WPE 明文接口。只需心悦票据和道聚城绑定角色，**不需要任何抓包密文**，adb/WebView 抓包对它也用不上。流程：维护检测 → 本地固定队（可选）→ 三档运镖（131323/131322/131305）→ 队伍幸运加成（131432）→ 抽奖（131324，次数查 131051）→ 任务状态查询。组队由 `xy_team_mode` 控制：`off`（默认，仅个人）、`local_leader`（谁点设置谁当队长，选中本地另一个有登录态的账号作队友，建队后写队伍缓存 `escort_team_cache.json`）、`local_member`（队友按缓存 ID 加入，设置页显示「已加入队伍」状态；与当前队长队伍 ID 不同时给出提示）、`manual`（手填 `xy_team_code` 或手机端已建队的队伍 ID 互组）。双方各自使用自己的登录态、仅调用官方 WPE 接口，不含第三方匹配服务；`role.game_open_id` 统一用去前导 0 的 `qq_plain()`，与心悦战场绑定角色一致。服务端「每日只能完成一个任务」「运镖任务没有完成，不能领取」等正常业务文案归为跳过并给出可读原因，不误报失败。

> 心悦 app 的 G 分兑换（抓包密文回放）功能已在 v1.0.0 下架：加密在 App native 层完成，仓库无算法/密钥，只能回放用户抓包 body，且每个兑换每天仅能抓一次，投入产出比过低。相关活动、CLI 命令与 UI 入口均已移除。

凭证的获取方式见 [登录态与凭证管理](credentials.md)，全部可用命令行自动获取。

配置字段、两套引擎的区别、变量渲染、从零新增活动的步骤，见 **[活动配置文档](activity-config.md)**。
