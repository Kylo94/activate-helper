# COLG 2026 DNF 年度大选：从活动链接到收费活动插件的完整记录

本文记录 `colg_election_2026` 活动从用户给出的活动链接到可运行插件的全过程，供后来者不看聊天记录也能复现。活动实现是服务端下发的收费插件（`tier="paid"`），落盘在隐藏服务端仓库 `.dnf-license-server/activities/colg_election_2026.py`，不发客户端新版。

## 1. 原始链接与结论

- 原始链接：`https://hub.bbs.colg.cn/activity/annual_ceremony/2026/index.html?PC_forum171_Rotating=1&click_from=coffee_banner`
- 活动页标题：2026 年度大选（`activity_code=election_2026`，`activity_id=3`）
- 平台形态：COLG 论坛独立 SPA（`hub.bbs.colg.cn` 静态页，业务接口全部在 `https://bbs.colg.cn`），不是腾讯 App 内 WebView。
- 官方时间窗：**2026-12-24 10:00:00 ~ 2027-01-27 23:59:59（北京时间）**，见第 4 节证据。
- 登录凭证：客户端账号页「登录渠道 → COLG 论坛 Cookie」保存的 `colg_cookie`（COLG 论坛 `6KaR_be18_auth` 等 Cookie）；与 QQ 主态 `skey`、道聚城 QC、DNF 官方论坛 `bbs_cookie` 均无关。
- 角色绑定：可自动完成。全局绑定已存在时，活动页直接用 `activity_confirm` 确认当前全局角色，不需要道聚城角色。
- 实现形态：**Python 适配器**（收费插件）。不能用 JSON 配置，原因见第 7 节。
- 实际执行方式：Playwright 无头 Chromium 页面上下文内 `fetch(..., {credentials:'include'})`，并复用同一页面完成「浏览活动帖」「活动帖回帖」两个论坛页面行为任务。

## 2. 页面与 bundle 清单

抓包时间 2026-12-25，保存于 `/tmp/colg-annual-2026/`（临时目录，不入库；下文只列可复现要点）。页面是 Vite 打包的 SPA，入口 HTML 只有 1,214 B：

| 文件 | 大小 | 作用 |
| --- | --- | --- |
| `index.html` | 1,214 B | 入口，引用 `index-P8BKeuCI.js` 与样式 |
| `index-P8BKeuCI.js` | 388,557 B | Vue 运行时 + 请求封装 `Hf`（axios `baseURL: https://bbs.colg.cn`、`withCredentials: true`、`Content-Type: application/x-www-form-urlencoded`）；`wp(action, data)` 统一 POST `Hf.post('/colg_2026_election-election.html', data, {params:{action}})`；投票专用 `Cp` 识别前端拒绝码 `Sp = ["ELECTION_VOTE_NOT_OPEN","ELECTION_PAIR_CLOSED"]`；`Tp/Ep/Dp/Op/kp` 分别是 `assistance_join/forecast_submit/task_claim/reward_claim/record_retry` |
| `pc-CfqWq02y.js` | 28,703 B | PC 端页面组件（海选列表、对阵、预测、评论区等） |
| `h5-BHo9VLog.js` | 36,099 B | H5 端页面组件 |
| `smartobject-2991-3DaxjpB6.js` | 366,933 B | 状态仓库与业务动作：任务说明映射 `jx`、评论/预测弹窗、`apiRewardClaim` 判据 `typeof data.claim_id === "string"`、`apiTaskClaim` 判据 `data.claimed === true`、预测提交载荷 `{champion, runner_up, third, fourth}` 取选项 `.code` |
| `beacon_web.min.js` / `dsBridge.js` / `deBridgeFun.js` | — | 统计与 App 桥接，不参与活动业务 |

搜索定位关键词（对 `index-P8BKeuCI.js` / `smartobject*.js`）：`forecast_submit`、`task_claim`、`reward_claim`、`champion`、`election_challenge`、`colg_2026_election-election.html`、`colg_activity_v2-account.html`、`colg_activity_v2-lottery.html`、`submitComment`、`activity_confirm`。构建产物文件名带 hash，换版本后需重新抓取，接口路径与动作名比文件名稳定。

### 2.1 为什么必须用真实浏览器上下文

`bbs.colg.cn` 前面有 EdgeOne 风控：用 `requests` / `curl` 直接请求（即使携带完整浏览器 Cookie、完整浏览器请求头，或先访问 `hub.bbs.colg.cn` 页面）一律返回 HTTP 567「当前访问暂时受限」HTML。把同一份 `colg_cookie` 注入 Chromium 后，在 `https://hub.bbs.colg.cn` 页面里 `fetch(url, {credentials:'include'})` 可正常获得 HTTP 200 与 JSON。因此插件复用客户端已有能力：

- `app.playwright_runtime.ensure_importable()`（6.0.8 起运行时已含 `greenlet`）
- `app.sessions.browser.launch_headless(playwright)`（优先内置 Chromium，否则系统 Chrome/Edge）
- 页面 `evaluate` 内执行 `fetch`，非 200 / 非 JSON / HTTP 567 时重载 hub 重试一次

## 3. 接口清单

统一基址 `https://bbs.colg.cn`；读取为 GET，写操作为 POST 表单编码（`application/x-www-form-urlencoded`）；成功响应多为 `{"code":"OK","message":"success","data":{...},"request_id":"..."}`，评论区提交成功码为数字 `100000`。鉴权只依赖请求携带的 `.colg.cn` Cookie，无额外签名。

### 3.1 账号与绑定

| 用途 | 请求 | 参数 | 返回要点 |
| --- | --- | --- | --- |
| 账号与登录态 | `GET /colg_activity_v2-account.html?code=election_2026` | 无 | `activity_id="3"`、`activity_code`、`logged_in`、`account{uid,username,avatar}`、`formhash`、`login_url`、`logout_url`、`global_binding`、`activity_binding`、`task_binding_required` |
| 自动确认活动角色 | `POST /colg_connection_tencent-game_binding.html?action=activity_confirm` | `formhash`、`activity_id="3"`、`activity_source=5`、`expected_global_row_version` | `data` 为绑定对象：`binding_status=2`、`row_version=2`、`area_name`、`role_name`、`confirmed_at` 等 |

`activity_binding` 结构（未绑定时实测）：

```json
{
  "binding_scope": 2,
  "activity_source": 5,
  "activity_id": "3",
  "binding_status": 0,
  "can_confirm": true,
  "candidate": {
    "source": "global_binding",
    "account_type": 1,
    "account_display": "QQ： ****",
    "area_name": "区服",
    "role_name": "角色",
    "global_row_version": 1
  },
  "confirm_request": {
    "url": "https://bbs.colg.cn/colg_connection_tencent-game_binding.html?action=activity_confirm",
    "method": "POST",
    "activity_source": 5,
    "activity_id": "3",
    "expected_global_row_version": 1
  }
}
```

### 3.2 活动读取（`GET /colg_2026_election-election.html`）

| action | 参数 | 返回要点 |
| --- | --- | --- |
| `overview` | 无 | `activity{id,activity_code,title,start_at,end_at,phase}`、`server_time`、`presentation.texts.activity_rules`、`tickets{balance,total_granted,total_consumed}`、`total_voted`、`current_round{round_id,round_code,title,status,...}`、`rounds[]`、`comments{aid:12,relation_id:1,can_interact}`、`forecast{start_at,end_at,is_open,my}`、`medal_progress` |
| `tasks` | 无 | `items[]`：`task_code`、`title`、`description`、`period`(daily/weekly/once)、`progress{current,target}`、`reward{asset_code,amount}`、`action_state`、`action_url`、`claimable`、`claimed`；`server_time`、`next_refresh_at` |
| `round` | `round_id=N` | `round{round_id,title,is_open,...}`、`contestants[]`（`contestant_id`、`contestant_code`、`contestant_name`、`profession_group`、`excluded`、`excluded_reason`、`vote_num`…）、`pairs[]`、`profession_groups` |
| `forecast` | 无 | `window{start_at,end_at,is_open}`、`can_submit`、`options[]`（`contestant_id`、`code`、`name`、`profession_group`、`excluded`）、`my`、`actual`、`actual_detail` |
| `rewards` | 无 | `total_voted`、`claim_window_open`、`items[]`：`tier`(30/60/100/200/300/400)、`threshold`、`title`、`state`(locked/claimable/claimed)、`remain_to_unlock`、`display_items[]` |
| `medals` / `bracket` / `assistance_rank` / `records` / `tickets` | 分页等 | 页面展示用；本插件未调用 |

`overview` 实测 `activity` 对象：

```json
{
  "id": "3",
  "activity_code": "election_2026",
  "title": "2026年度大选",
  "summary": "2026 DNF 全职业年度大选，2026年12月24日至2027年1月27日。",
  "start_at": 1798077600,
  "end_at": 1801065599,
  "reward_start_at": 1798077600,
  "reward_end_at": 1801065599,
  "phase": "active"
}
```


### 3.3 活动写操作

| 用途 | 请求 | 表单 | 成功判据 / 错误码 |
| --- | --- | --- | --- |
| 领取任务奖励 | `POST /colg_2026_election-election.html?action=task_claim` | `formhash`、`task_code` | `code=OK`；`data.claimed=true` 为成功，`data.replayed=true` 为重复领取（幂等仍 OK）；未达成 `TASK_NOT_COMPLETED`、任务不存在 `TASK_NOT_FOUND` |
| 四强预测 | `POST ...?action=forecast_submit` | `formhash`、`champion`、`runner_up`、`third`、`fourth`（四个职业的 `code`） | `code=OK`；参数错误 `INVALID_ELECTION_FORECAST`（400/405）。单账号仅 1 次、提交后不可改 |
| 投票 | `POST ...?action=vote` | `formhash`、`request_id`、`round_id`、`contestant_id`、`pair_id`、`vote_num` | `code=OK` 且 `data.vote_num` 为数字；返回 `remain_ticket`、`total_voted`、`replayed`、`chance_available` 等。错误码：`ELECTION_VOTE_NOT_OPEN`、`ELECTION_PAIR_CLOSED`、`ELECTION_CONTESTANT_NOT_VOTABLE`、`ELECTION_R16_MANUAL_DRAW_REQUIRED`、`INVALID_ELECTION_REQUEST` |
| 领取累计投票奖励 | `POST ...?action=reward_claim` | `formhash`、`tier` | `code=OK` 且 `data.claim_id` 为**字符串**（前端同判据）；未达 `ELECTION_TIER_NOT_REACHED`、已领 `ELECTION_TIER_ALREADY_CLAIMED` |
| 应援加入 / 失败重试 | `POST ...?action=assistance_join` / `record_retry` | — | 本插件未使用 |

海选赛（`round_id=1`）实测 `vote_num` 单次 9 票成功（即全部剩余票可一次投给同一职业，`pair_id=0`）。

### 3.4 评论区与抽奖

| 用途 | 请求 | 表单/参数 | 返回要点 |
| --- | --- | --- | --- |
| 评论区应援 | `POST /colg_common_comment-comment.html/submitComment` | `aid=12`、`relation_id=1`、`post_id=0`、`content=...` | 成功 `{"code":100000,"data":{"post_id":...},"msg":"调用成功"}`；评论计入 `comment_support_daily` 与 `comment_support_weekly` |
| 抽奖奖池 | `GET /colg_activity_v2-lottery.html?action=catalog&activity_id=3` | — | `items[]`：`pool_code="election_2026_main"`、`pool_version`、`chance_asset_code="election_chance"`、`chance_asset_version=1`、`chance_quantity=1`、`prizes[]`；`can_draw`、`reward_dispatch_open` |
| 抽奖 | `POST /colg_activity_v2-lottery.html?action=draw` | `activity_id="3"`、`pool_code`、`request_id`（UUID）、`occurred_at`（服务端时间戳）、`formhash` | 成功 `data.status=2`（已完成）、`chance_status="consumed"`、`delivery_status="succeeded"`、`prize_title`、`prize_image_url`、`can_retry`、`retry_mode`；无次数 `CHANCE_NOT_AVAILABLE`（409） |
| 资产明细 | `GET /colg_activity_v2-asset.html?action=status&activity_id=3` | — | `items[]`：`asset_code`、`asset_version`、`display_name`、`balance`、`total_granted`、`total_consumed`；`election_chance` 为抽奖机会，`vote_ticket` 为应援票 |

### 3.5 登录与错误语义

- `GET account` 明确给出 `logged_in` 与 `formhash`；未登录状态会切到 `login_url`。插件以 `logged_in=false` 或后续接口错误文案含 `NOT_LOGGED` / `LOGIN_REQUIRED` / `LOGIN_INVALID` / `AUTH_REQUIRED` / `UNAUTHORIZED` / `SESSION_EXPIRED` 或「登录 + 失效」判定 `ErrorKind.LOGIN_INVALID`，提示重新扫码登录 COLG 论坛 Cookie。
- `overview` 等接口返回 `"server_time"`，插件据此计算与本机时间偏移，用于抽奖 `occurred_at`。

## 4. 时间窗证据

- `GET ...?action=overview` 返回 `activity.start_at=1798077600`、`activity.end_at=1801065599`；按北京时间换算为 **2026-12-24 10:00:00** 与 **2027-01-27 23:59:59**。
- 同响应 `presentation.texts.activity_rules` 文案：「活动时间：2026 年 12 月 24 日 10:00 至 2027 年 1 月 27 日 23:59:59（北京时间）。登录并绑定游戏信息后，可领取任务应援票并投票。每累计投 10 票可获得 1 次抽奖机会。」
- 赛程子窗口（同为北京时间，来自 `overview.rounds`）：海选赛 `round_id=1` 2026-12-24 10:00:00 ~ 2026-12-30 23:59:59；16 进 8 2027-01-01 00:00:00 ~ 01-05 23:59:59；8 进 4 01-06 00:00:00 ~ 01-09 23:59:59；4 进 2 01-10 00:00:00 ~ 01-13 23:59:59；季军赛 01-14 00:00:00 ~ 01-17 23:59:59；冠军赛 01-18 00:00:00 ~ 01-21 23:59:59；吉祥物 `round_id=7` 2026-12-31 00:00:00 ~ 2027-01-27 23:59:59。
- 预测窗口（`forecast.window`）：2026-12-24 10:00:00 ~ 2026-12-30 23:59:59，与海选赛一致。
- 插件类属性：`start_time = "2026-12-24 10:00:00"`、`end_time = "2027-01-27 23:59:59"`。窗口外由客户端 runner 直接记 `skipped`，不访问网络。

## 5. 角色绑定实现

- 客户端已有全局绑定（用户在账号页/此前活动绑定过 QQ 游戏角色）：`global_binding` 已绑定。活动绑定初始 `activity_binding.binding_status=0`（`unbound`）、`can_confirm=true`，`confirm_request` 指向全局绑定角色（`activity_source=5`、`activity_id="3"`、`expected_global_row_version=1`）。
- 插件执行时：`binding_status == 2` 直接输出「已绑定活动角色：区服 角色名」；否则若 `can_confirm` 且有 `confirm_request`，用 `formhash` 调用 `activity_confirm` 自动确认，成功返回 `binding_status=2`、`row_version=2`（2026-12-25 已在真实账号实测，之后账号 `activity_binding` 已是绑定态）。
- 若 `binding_status != 2` 且 `can_confirm` 为假（如全局也未绑定角色，或活动角色被其他来源占用），抛 `ActivityError(kind=ErrorKind.NOT_ELIGIBLE)`，提示「COLG 账号尚未绑定可确认的活动角色：请先在活动页手动完成角色绑定（活动期间不可更换绑定信息）后再运行」。
- 活动页规则说明角色绑定在活动期间不可更换；插件只确认全局绑定当前角色，不会替用户改绑/换绑。不依赖道聚城 `RoleBindingService`、道聚城票据或助手三件套。

## 6. `required_sessions` 判定依据

- 全部业务请求只依赖 `colg_cookie`（COLG 论坛 Cookie），与 QQ 主态 `skey`、道聚城 `qc`、助手 `helper` 均无关，因此声明 `required_sessions = ("colg",)`（`app/activities/base.py` 的渠道注释已列出 `colg` 为合法渠道名）。
- 客户端 `session_block_reason` 只探测 `skey/qc/helper` 三个渠道，`colg` 不在探测集合内，不会因为 skey 过期误拦本活动；凭证缺失由插件自身短路（无 `colg_cookie` 时返回 `success=False`、`category=login_invalid`、提示去账号页扫码登录 COLG 论坛 Cookie）。
- 浏览器内核缺失（Playwright 运行时未就绪、`BrowserKernelMissing`）在发任何业务请求前捕获，返回 `category=not_eligible`，提示回启动器「诊断 → 管理内核」页或 Web 顶栏「管理内核」安装内核。

## 7. 实现形态与落盘通道决策

**落盘通道**：`colg_election_2026` 不在 `src/app/activities/free_list.py` 的 `FREE_CODES` 白名单内，按规则作为收费插件写入隐藏服务端仓库 `../.dnf-license-server/activities/colg_election_2026.py`，由 `./publish.sh` 上传并发布签名活动包，客户端 `activities-sync` 拉取后注册。不修改客户端 `src/app`，不需要重新打包客户端，也不走客户端热更新。

**为什么必须是 Python 适配器而不是 JSON 配置**（逐条对照 JSON 引擎能力）：

1. 接口前面有 EdgeOne，纯 HTTP 请求（现有 `HttpClient` / JSON 的 `http` / `ide` 引擎）会被 HTTP 567 拦截，必须启动真实 Chromium 并在页面上下文 `fetch`；JSON 步骤引擎没有浏览器会话能力。
2. 两个论坛行为任务必须真实打开 `https://bbs.colg.cn/forum.php?mod=viewthread&tid=9675411` 页面，回帖要在 DOM 中点击 `#fastpostform [name=replysubmit]` 并等待 `mod=post&action=reply` 响应；纯接口调用不计进度。
3. 流程是带状态的多段编排：读取账号与 `formhash` → 按需自动确认绑定 → 条件执行浏览/回帖/评论（评论条数按每日/每周任务进度差与单次上限计算）→ 条件提交四强预测 → 逐项领取任务奖励并按 `replayed` 判幂等 → 按当前赛程匹配应援职业（未配置时自动随机选择可投职业）并投票 → 按 `state=claimable` 领取累计档位 → 按 `asset` 余额计算抽奖次数并处理 `same_request` 重试。
4. 活动专属配置（应援职业、四强预测名单、是否自动回帖/评论、评论上限）由 `SETTINGS_SCHEMA` 下发并由客户端通用设置弹窗渲染，值为 `activity_extra.*` 凭证；JSON 顶层 schema 无此需求形态。

**自动化边界**（写入 `manual_notes`）：`operator_uid_import`（参与赛事：噩梦沉渊赛事投稿并通过审核，约 2 个工作日，单账号 1 次）无法脚本代劳，用户完成后插件会自动领取 +100 票；`score`（评分回帖）需到指定帖内评分回帖，未自动化；四强预测与应援职业留空时自动随机选择（预测从候选中随机取 4 个不同职业；投票从当前赛程可投职业中随机选一个，对阵阶段仅在对阵选手中选，`excluded` 不参与）。

## 8. 生成文件清单

| 文件 | 说明 |
| --- | --- |
| `.dnf-license-server/activities/colg_election_2026.py` | 收费活动插件：`@register`，`code="colg_election_2026"`、`tier="paid"`、`required_sessions=("colg",)`、`start_time/end_time`、`SETTINGS_SCHEMA/SETTINGS_META`；`_ColgBrowserClient` 负责浏览器启动、Cookie 注入、页面 `fetch`、活动帖打开与回帖；`_run_activity` 负责绑定、任务、评论、预测、领奖、投票、抽奖与汇总 |
| `.dnf-license-server/tests/client_plugins/test_colg_election_2026.py` | 40 项 Fake 客户端回归测试（见第 9 节） |
| `.dnf-license-server/CHANGELOG.md` | 服务端/活动包变更记录（新增活动条目） |
| `.dnf-license-server/dev-docs/activity-generation/colg_election_2026.md` | 本文档副本（与服务端插件同仓库归档） |
| `docs/activity-generation/colg_election_2026.md` | 本文档（客户端仓库） |
| `docs/architecture.md` / `README.md` | 文档索引补充活动生成记录入口（如新增） |

活动设置项（客户端通用弹窗「年度大选设置」，值存 `activity_extra.*`）：

| key | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `vote_target` | text | 空 | 应援对象（职业名/职业代码，如 `阿修罗`、`profession_15`）；留空时自动随机选择可投职业 |
| `forecast_picks` | text | 空 | 四强预测：按冠军→亚军→季军→殿军填 4 个职业名，逗号分隔；留空时自动随机选择 4 个不同职业 |
| `auto_reply` | switch | 开 | 自动完成「活动帖回帖」每日任务（在活动帖回复一条应援） |
| `auto_comment` | switch | 开 | 自动完成评论区应援（每日 1 条 + 按需补每周累计 10 条） |
| `max_comments_per_run` | number | 2 | 单次运行最多发表评论数（1–10） |

## 9. 测试与实调结果

### 9.1 Fake 客户端回归测试（40 passed）

运行方式（遵循 `tests/client_plugins/` 约定，收费插件不打包进客户端）：

```bash
cd /Users/kylo/Documents/Workspace/project
cp .dnf-license-server/activities/colg_election_2026.py \
   dnf-active-helper/src/app/activities/builtin/colg_election_2026.py
cd dnf-active-helper
.venv/bin/python -m pytest \
   ../.dnf-license-server/tests/client_plugins/test_colg_election_2026.py -q
rm -f src/app/activities/builtin/colg_election_2026.py
```

`tests/client_plugins` 在服务端 `pyproject.toml` 被 `norecursedirs` 排除，不会被服务端 pytest 收集。

覆盖点（40 项，全部通过）：

- 元数据/时间窗/`required_sessions=("colg",)`/设置 schema；注册为 paid 且 `registry.get_activity` 可取；`session_block_reason` 对 `colg` 渠道不拦截；Cookie 解析与设置读取（含上限裁剪）。
- 缺 `colg_cookie` 短路且不创建客户端；已登录已绑定直接继续；`logged_in=false` → `LOGIN_INVALID`；自动确认绑定成功/失败（`NOT_ELIGIBLE`）；无 `confirm_request` → `NOT_ELIGIBLE`；任务领取阶段 `NOT_LOGGED` → `LOGIN_INVALID`。
- 完整主流程：绑定 → 打开活动帖（浏览任务从 0 到 1）→ 回帖并轮询任务直至可领 → 评论区发 2 条（含每周进度差与上限）→ 四强预测（4 个 `code`）→ 领取 5 个可领任务（其中 1 个 `replayed=true` 计跳过，实领 4 项 +35 票）→ 按设置投 9 票给阿修罗（校验 `request_id`、`pair_id=0`）→ 领取累计投 30 票档 → 抽奖 2 次（+7 装备增幅券、黑钻3天）→ 汇总文案与 `on_step` 步骤。
- 任务缺失时不打开活动帖；自动评论/自动回帖关闭时跳过；`auto_comment` 开启但任务列表无评论任务时跳过；评论最多条数上限；两条评论之间等待 12~14 秒（`COMMENT_INTERVAL=12` + 0~2 秒抖动）避免命中论坛频率检测，命中频率限制提示时再等待 12 秒重试同一条一次，仍失败才停止；评论登录失效抛 `LOGIN_INVALID`。
- 打开活动帖失败记失败但不阻断；回帖成功但任务未计入（轮询 3 次后）记失败；回帖按钮找不到时记录原因。
- 四强预测：窗口关闭/不可提交/已提交均跳过；填写数量不足、重复职业、职业不在候选、服务端 `INVALID_ELECTION_FORECAST` 均记失败；职业名/代码匹配与中文分隔符解析；设置留空时自动随机选择 4 个不同 `code` 提交（候选不足 4 个记失败）。
- 投票：按职业名/代码/ID 匹配、多匹配报错、往届冠军 `excluded` 跳过、不在对阵中跳过、`is_open=false` 跳过、无票/无赛程跳过、对阵阶段 `pair_id`（兼容 `pair_id`/`id` 与 `left/right.contestant_id`）带入投票载荷、服务端拒绝记失败；设置留空时自动随机选择可投职业（排除 `excluded`，对阵阶段只在对阵选手中选，无可用职业时跳过）。
- 累计奖励：领奖窗口关闭跳过、无效档位跳过、`ELECTION_TIER_NOT_REACHED`/`ELECTION_TIER_ALREADY_CLAIMED` 跳过、缺少 `claim_id` 记失败。
- 抽奖：`can_draw=false`、无奖池、多奖池、无机会、`CHANCE_NOT_AVAILABLE`（首次跳过；已有成功后再失败记失败）、`same_request` 同 `request_id` 重试、未知状态跳过；抽奖载荷含 `activity_id/pool_code/request_id/occurred_at/formhash`。
- 收尾汇总读取失败不影响本次已完成动作的结果。

### 9.2 真实接口验证记录（2026-12-25，账号已脱敏）

全部接口通过 Chromium 页面上下文实测（`wfetch.py` 脚本，见 `/tmp/colg-annual-2026/` 抓包样本 `account.json`、`confirm_binding.json`、`tasks_after_comment.json`、`round1.json`、`forecast.json`、`lottery_catalog.json`、`asset_after_vote10.json`、`draw_ok.json`、`draw_nochance.json`、`rewards_after_vote10.json`、`overview_after_vote10.json` 等）：

- `account`：`logged_in=true`，`formhash` 正常返回；`activity_binding.binding_status=0`、`can_confirm=true`、`confirm_request={activity_source:5, activity_id:"3", expected_global_row_version:1}`。
- `activity_confirm`：真实 POST 成功，返回 `binding_status=2`、`row_version=2`，确认后 `account` 显示已绑定角色。
- `tasks`：返回 8 项任务（`view_activity_thread` +2、`forum_reply` +3、`comment_support_daily` +5、`member_active_weekly` +10、`comment_support_weekly` +20、`forecast_submitted_once` +20、`operator_uid_import` +100、`score` +0）。
- 浏览活动帖：在 Chromium 打开 `forum.php?mod=viewthread&tid=9675411` 后 `view_activity_thread` 进度 0→1 并可领（`task_claim` 返回 `claimed:true,replayed:false`，+2 票）。
- 回帖：活动帖页面 `#fastpostform` 提交回复（`mod=post&action=reply` 返回 200）后 `forum_reply` 变可领并领取（+3 票）。
- 评论区应援：`submitComment` 返回 `code:100000,post_id:...`，`comment_support_daily` 变可领并领取（+5 票），`comment_support_weekly` 当前进度 +1。
- 重复领取：`task_claim` 重复调用返回 `replayed:true` 且 `code:"OK"`（按跳过处理）。
- 投票：`vote` 先投 1 票、再投 9 票，共 10 票，均成功；`request_id` 形如 `vote_1_<contestant_id>_<ms>`；`pair_id=0` 海选可用；`asset` 出现 `election_chance` 余额 1。
- 累计奖励：10 票时 `rewards` 中 30 票档为 `locked`，`reward_claim` 返回 `ELECTION_TIER_NOT_REACHED`。
- 抽奖：`lottery?action=catalog&activity_id=3` 唯一奖池 `election_2026_main`；`draw` 实测获得「+7 装备增幅券」，返回 `status=2,chance_status:consumed,delivery_status:succeeded`；次数用完后再次 `draw` 返回 `code:"CHANCE_NOT_AVAILABLE", message:"抽奖次数不足"`（HTTP 409，未消耗状态）。
- 四强预测：早期版本为避免替用户做选择而未在真实账号提交；现已按用户要求改为默认自动随机填写（也可在设置中指定 4 个职业），真实提交尚未在该账号验证。请求参数与选项 `code` 来自 `smartobject` bundle，`INVALID_ELECTION_FORECAST` 错误文案已通过无效参数抓包确认。

### 9.3 插件端到端实跑

把插件临时复制到客户端 `src/app/activities/builtin/`，用打包版账号数据读取 `~/.dnf-helper/dnf_helper_local.db` 的真实 `colg_cookie`，构造 `ActivityContext` 直接调用 `ColgElection2026Activity().run(ctx)`（为避免重复写真实评论，本次设置 `activity_extra.auto_comment=0`；投票/预测设置留空；以下为早期版本实跑记录，当时留空即跳过，现版本已改为留空自动随机填写）：

```text
[step] 角色绑定 | success | 已绑定活动角色：东北一区 <角色名>
[step] 评论区应援 | skipped | 设置中已关闭自动评论
[step] 四强预测 | skipped | 设置中未填写四强预测，跳过（可在活动设置填写 4 个职业）
[step] 投票 | skipped | 未设置应援对象，跳过投票
[step] 抽奖 | skipped | 没有可用的抽奖机会
success: True skipped: False category:
message: 年度大选无新增；当前应援票 0，累计投票 10
```

说明：该账号此前实测已累计投 10 票、应援票余额 0、抽奖机会已耗尽，故本次结果无新增且全部链路（启动 Chromium、注入 Cookie、页面 fetch、账号/任务/概览/奖励/奖池/资产解析、步骤输出）走通。

## 10. 限制与下一步

- 四强预测与应援职业留空时脚本会自动随机选择并提交（四强预测一旦提交不可修改），介意结果的用户建议在「年度大选设置」中明确指定职业；自动随机提交尚未做真实账号验证。
- 对阵阵阶段（16 进 8 及之后）的 `pairs` 结构在当前海选赛抓包中为空数组 `[]`，插件按 `smartobject` 中的对阵字段推断为 `pairs[].pair_id`（兼容 `id`）与 `left/right.contestant_id`；若正式进入对阵阶段后字段不同，需要补充抓包并调整 `_resolve_contestant`。届时投票若返回 `ELECTION_PAIR_CLOSED` 或 `ELECTION_R16_MANUAL_DRAW_REQUIRED`，会按失败/跳过记录，不会误报成功。
- `assistance_join`（应援/粉丝团）与 `record_retry` 未接入；`score`、`operator_uid_import` 需用户手动完成（后者达标后自动领取 +100 票）。
- 评论与回帖文案使用固定模板（有应援目标时带职业名），如官方开启内容审核导致未计入，插件会记失败并继续其他任务。
- 活动接口与页面由 COLG 维护，无版本承诺；若 `bbs.colg.cn` 调整风控策略（例如浏览器上下文也被拦），需要重新评估是否仍可用无头浏览器访问。
- 若未来活动继续复用此页面框架，可把 `_ColgBrowserClient` 抽成客户端公共的「浏览器会话接口请求」模块，供其他 COLG 活动复用。

## 11. 手写脚本要点

1. **浏览器会话是硬前提**：不要尝试用 `HttpClient` 直连 `bbs.colg.cn`（必 567）；用 `launch_headless` + `context.add_cookies` 注入 `.colg.cn` Cookie，先打开 `HOMEPAGE` 再在页面里 `fetch`；遇到 567/非 JSON 时重载 hub 重试一次，仍失败按 `RISK_CONTROL` 抛出。
2. **先账号后动作**：`formhash` 从 `colg_activity_v2-account.html?code=election_2026` 取，所有写操作都带它；不要从页面 HTML 抓 `formhash`。
3. **角色绑定**：只确认 `activity_binding.confirm_request`，带上 `expected_global_row_version`；`binding_status=2` 不再请求；不要触碰 `global_*` 绑定接口。
4. **任务状态判断**：`claimed`/`claimable` 或 `progress.current >= target` 都算完成；领奖时先看 `claimable && !claimed`，`task_claim` 返回 `replayed=true` 视为已领跳过；缺任务项时不要臆测去完成。
5. **论坛行为任务必须用页面**：浏览任务用 `page.goto(THREAD_URL)` 并停留等待统计；回帖用 `#fastpostmessage` 填内容再点 `[name=replysubmit]`，以出现 `mod=post&action=reply` 响应作为提交完成依据，随后轮询 `tasks` 确认计入。
6. **评论与周任务**：`submitComment` 成功码是数字 `100000` 且 `data.post_id` 存在；每日任务 1 条、每周任务累计 10 条（每周四 0 点刷新），按 `progress` 差值补发并受单次上限 `max_comments_per_run` 限制。连续发评论间隔太近会触发论坛频率检测（提示「评论过于频繁」），因此两条评论之间等待 12~14 秒；命中频率提示时等待 12 秒后重试同一条（一次）。
7. **投票**：先 `overview` 看 `tickets.balance` 与 `current_round.round_id`，再 `round&round_id=` 按名称/代码/ID 匹配候选；未配置 `vote_target` 时从可投职业（排除 `excluded`，对阵阶段仅限对阵双方）中随机选一个；被标记 `excluded` 的往届冠军不可投；海选 `pair_id=0`；一次可把所有余额放入 `vote_num`；`request_id` 必须每次唯一。
8. **累计奖励**：以 `rewards.items[].state == "claimable"` 为准；成功判据是 `data.claim_id` 为字符串（不要只看 `code=OK`）。
9. **抽奖**：抽奖机会来自 `asset_status` 的 `election_chance` 余额除以 `chance_quantity`（本活动为 1），不是 `catalog` 里的固定次数；`draw` 的 `occurred_at` 用 `overview.server_time` 校准；遇 `can_retry && retry_mode=="same_request"` 用同一 `request_id` 重试；`CHANCE_NOT_AVAILABLE` 按跳过处理；成功要同时满足 `status=2`、`chance_status=consumed`、`delivery_status∈{succeeded,not_required}` 且有 `prize_title`。
10. **汇总刷新失败不覆盖成功结果**：结束时再拉一次 `overview` 失败只跳过汇总刷新，返回本次已完成的领取/投票/抽奖统计。
