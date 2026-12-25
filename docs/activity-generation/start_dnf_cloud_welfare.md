# START 云游戏「DNF 夏日福利」活动生成记录

## 1. 原始链接与边界

原始链接：

```text
https://my.start.qq.com/act/my_activity_v2/?group_id=7&act_id=320&ts=2026072310#/index
```

目标是把这个 START 云游戏福利页转成 `dnf-active-helper` 内置活动：自动领取 DNF 云游戏每日/每周/每月任务奖励，并消耗任务赠送的抽奖券。页面是 SPA，任务、奖励与 AMS flow_id 全部由接口下发，因此活动脚本只固定 `group_id=7` / `act_id=320`，其余运行时从 `query-act` 解析。

鉴权依赖 START 账号 Cookie `start_token`（`.start.qq.com`）。项目已有的 QQ 主态 `skey`、道聚城 `openid/access_token` 不能替代；无登录态时 `query-act` 只读接口可用，但任务/领奖接口返回 `22001 found user error`。

## 2. 机械抓取与前端资源清单

抓取命令：

```bash
uv run python .workbuddy/skills/dnf-activity-generator/scripts/fetch_activity_bundle.py \
  'https://my.start.qq.com/act/my_activity_v2/?group_id=7&act_id=320&ts=2026072310#/index' \
  --out .codebuddy/dev-docs/h5_analysis/my_start_320
```

得到 HTML 与 30+ 个 JS chunk，关键文件：

| 文件 | 作用 |
| --- | --- |
| `main-2e339b5b.2689992262dcd331f482.js` | 接口路径表、HOST 选择、`request` 封装；`/capi/*` 走 `https://my.start.qq.com` |
| `main-43dd7041.2689992262dcd331f482.js` | `QueryAct` / `GetSceneTasks` / `Report4Task` / `Lottery` 等 API 封装 |
| `main-182f79bf.2689992262dcd331f482.js` | DNF 活动组件：任务状态、任务领取、两个抽奖流程、AMS 错误处理 |
| `main-7c36387c.2689992262dcd331f482.js` | 通用任务状态枚举与领奖函数 `pu()` |
| `main-8d7e0bfa.2689992262dcd331f482.js` | `start_token` 存取、`PaasFlow` AMS 请求、`GetActBindedAccout` |
| `main-102ff935.2689992262dcd331f482.js` | 登录初始化：`start_token = cookie / storage`，失效后跳转 App/网页登录 |

接口候选（来自 `main-2e339b5b` 的路径表）：`/capi/svip/act/query-act`、`/capi/paas/flow`、`/capi/act/account/binded`、`/capi/act/account/bind`、`/capi/act/get-scene-tasks`、`/capi/act/lottery` 等。DNF 活动真正用到的是前两个。

## 3. 接口还原

### 3.1 活动配置 `QueryAct`

```http
POST https://my.start.qq.com/capi/svip/act/query-act
Content-Type: application/json
```

请求体：

```json
{"group_id": "7", "act_id": "320", "start_token": ""}
```

实测无登录态也返回 `code:0`。关键返回：

- `data.title` = `会员夏日福利放送！`
- `data.page.ams_cfg`：`act_id=320`，`query_prize=2543`，`query_zone=2546`，`set_zone=2545`，`query_role=2544`，`sServiceType=dnf`
- `data.page.module_list[0].element_list[0].type = dnf`，其 `value` 是 JSON 字符串，含：
  - `ams_prize_flow_id = 2543`
  - `ams_flow_id1 = {"lottery": 617, "query_ticket": 616}`
  - `ams_flow_id2 = {"lottery": 2548, "query_ticket": 2547}`
  - `day_task` / `week_task` / `month_task` / `vip_task` / `svip_task` / `open_vip_*` 的任务 ID
- `data.page.module_list[1].element_list[0].tasks`：10 个任务的完整元数据，含 `task_id`、`name`、`present_type`、`ams_cfg`、`condition`、`task_type`

任务示例：

```json
{
  "task_id": "8420cb80b1fa4ee7210c",
  "name": "每日启动DNF云游戏",
  "present_type": 2,
  "ams_cfg": "{\"activity_id\":\"320\",\"flow_id\":\"2550\"}",
  "task_type": "game_play_days"
}
```

### 3.2 AMS 统一网关 `PaasFlow`

```http
POST https://my.start.qq.com/capi/paas/flow?act_client_type=5&act_adtag=
Content-Type: application/json
start_token: <START Cookie>
```

Body：

```json
{
  "activity_id": 1,
  "flow_id": 559,
  "start_token": "<START Cookie>",
  "ext_data": {"act_version": 1, "act_list": "t1,t2,t3"}
}
```

无 `start_token` 实测返回 `code:22001`、`message:"found+user+error"`。响应里的 `message` 常见 `+` 编码空格，脚本用 `unquote_plus` 还原。

### 3.3 任务状态

`activity_id=1`、`flow_id=559`（正式环境 `query_status`），`ext_data = {"act_version":1, "act_list":"逗号分隔任务ID"}`。返回 `data` 是 `task_id -> {task_status, task_data}` 映射。前端枚举（`main-52f0199e` 的 `27101` 模块）：

| 值 | 含义 | 脚本处理 |
| --- | --- | --- |
| 1 | 未完成 | 跳过 |
| 2 | 可领取 | 调用领奖 flow |
| 3 | 已领取 | 跳过 |
| 4 | 无法完成 | 跳过 |
| 5 | 无法领取 | 跳过 |

### 3.4 任务领奖

由任务自身 `ams_cfg` 决定 flow；`present_type` 为 0/1 时走通用 `provide`（`activity_id=1`、`flow_id=558`）。本活动 10 个任务均为 `present_type=2`，各自 flow 为 2550–2558 / 1126。`ext_data = {"act_list": "<单个 task_id>"}`。

成功判据：`code=0` 且 `iRet=0`；响应可能为 `data.iPackageId` 或 `jData.data`。失败语义：

| code | 含义 | 分类 |
| --- | --- | --- |
| 22001 | 登录态失效 | `LOGIN_INVALID`，立即中断 |
| -4004 | 礼包已达上限 | `ALREADY_DONE`，跳过 |
| 99998 / 22060 / 22069 / 22076 / 22078 / 22079 | 未绑定/绑定过期/角色问题 | `NOT_ELIGIBLE`，逐项跳过 |
| 其他 | 服务端失败 | `SERVER`，记录后继续，最后汇总 |

### 3.5 抽奖券与抽奖

两个 flow 对：

| 用途 | 查询券 flow | 抽奖 flow |
| --- | --- | --- |
| `ams_flow_id1` 幸运抽奖 | 616 | 617 |
| `ams_flow_id2` DNF 抽奖 | 2547 | 2548 |

查询券 `ext_data={}`，读 `data.ticket`（部分 flow 用 `data.Used`）。抽奖同样 `ext_data={}`，返回 `data.iPackageId` / `data.sPackageName`；`"0"` 表示未中奖。脚本每次调用间隔 1.5 秒，单个 flow 单次运行最多抽 20 次，避免异常配置把券短时间打光。

## 4. 实现形态决策

选 **Python 适配器**，理由：

1. 任务列表、任务 flow、抽奖 flow 全部由 `query-act` 动态下发，JSON 固定步骤覆盖不了；
2. 需要先查任务状态再按状态领奖，且不同任务用不同 flow；
3. 需要按 code 区分登录失效、未绑定、已领取、服务端失败等语义；
4. 抽奖有两个 flow，需要根据剩余券执行多次。

## 5. 生成文件

| 文件 | 说明 |
| --- | --- |
| `src/app/activities/start_common.py` | START 协议公共层：token 解析、`query-act`、`PaasFlow`、配置解析、任务状态/领奖、抽奖券/抽奖、错误分类 |
| `src/app/activities/builtin/start_dnf_cloud_welfare.py` | `start_dnf_cloud_welfare` 活动：按配置领任务奖并消耗抽奖券 |
| `src/app/activities/builtin/__init__.py` | 注册新活动 |
| `src/app/sessions/start_login.py` | START 登录态获取：纯 HTTP QQ 官方登录扫码（`xlogin` → `ptqrshow`/`ptqrlogin` → `graph` 授权确认 → `capi/login/v2/oauth` 换 `start_token`）、浏览器扫码会话 `StartBrowserQrSession`（兜底） |
| `src/app/ui/services.py` | `start` 渠道（`start_token`），动作「QQ 官方登录」；`StartQrSession`、`do_start_token_import` |
| `src/app/ui/pages/accounts_page.py` | 账号页 START 行：提供「QQ 官方登录」（纯 HTTP 投屏）、「网页扫码登录」（无头浏览器兜底）与「手工导入 Token」 |
| `tests/test_start_dnf_cloud_welfare.py` | token 解析、配置解析、正常领取/抽奖、缺凭证、未绑定跳过、登录失效测试 |
| `tests/test_ui.py` | 渠道动作断言同步 |

活动 code：`start_dnf_cloud_welfare`；展示名：`START DNF云游戏福利`。

## 6. 测试与实调结果

- 静态/无登录实调：`query-act` 返回活动配置；`PaasFlow` 无 token 返回 `code:22001`，确认鉴权边界。
- FakeHttp 测试覆盖：可领取任务领取、已领取/未完成任务跳过、两个抽奖 flow 的券查询与消耗、未绑定跳过、登录态失效抛错、token 从 Cookie/URL 解析。
- 真实验证状态：**未端到端领取**。当前没有可用的 `start_token`，有副作用接口只用静态与错误语义验证，未拿真实账号执行任务领取/抽奖。
- 质量门：`pytest` 全绿、`ruff check` 全绿、`mypy strict` 全绿（具体数量见 CHANGELOG 对应版本条目）。

## 7. 限制与下一步

1. `start_token` 获取方式：① 点「QQ 官方登录」走纯 HTTP 扫码（`my.start.qq.com` 应用 `client_id=101504368`，手机 QQ 扫码 → 授权确认 → `capi/login/v2/oauth` 换 `start_token`，无需浏览器内核）；② 「网页扫码登录」用无头浏览器打开授权页并投屏二维码兜底；仍保留手工导入 Token。**没有主态派生方案**：graph 授权域不认可 QQ 主态的 `skey`/`p_skey`，必须经过扫码授权的换票链路；主态 `skey` 本身也不能直接当 `start_token` 用。若授权确认返回 `100070`（账号安全异常/风控），请切换网络或更换 QQ 账号重试。
2. START 账号未绑定游戏账号 / 未绑定 DNF 角色时，AMS 会返回绑定类 code；脚本按 `NOT_ELIGIBLE` 跳过，不尝试自动绑定（前端绑定依赖第三方 `bind_start_token`，现有 QQ/道聚城票据无法直接构造）。
3. 会员/VIP/SVIP 专属任务由服务端状态控制；脚本只领取状态为 2 的任务，不自行判断会员等级。
4. `ts` 参数只是页面缓存标记，接口不依赖；活动下线以 `query-act` 返回配置和服务端状态为准。

## 8. 手写脚本要点

- `query-act` 的 `module_list[].element_list[].tasks` 里就有任务元数据，不必再找 `GetTaskList`。
- 任务状态 flow 是通用的 `activity_id=1/flow_id=559`，不是活动自己的 320；前端 `7820` 模块在正式环境（`isProdApi()`）把 `query_status` 映射为 `1/559`、`provide` 映射为 `1/558`，测试环境才是对调，写反会返回 `31999 system error`。
- 领奖 flow 多数来自任务 `ams_cfg`，例如每日任务 `320/2550`；`present_type=0/1` 才走通用 `provide 1/558`。
- 抽奖券查询与抽奖必须成对配置：`ams_flow_id1.query_ticket/lottery`、`ams_flow_id2.query_ticket/lottery`。
- `message` 里的 `+` 是编码后的空格，错误展示先 `unquote_plus`。
