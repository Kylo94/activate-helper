# 活动配置文档

`dnf-helper` 的可用活动全部由 `src/app/activities/definitions/*.json`（免费常驻）或服务端活动包（付费限时）中的 JSON 定义提供，支持两套引擎：`engine=ide`（腾讯 AMS IDE 网关）与 `engine=http`（任意 HTTP 接口）。两者共用同一套步骤语义（`op/query/skip/repeat`、`when`、`extract`），新增活动通常不需要写 Python 代码；只有协议特别复杂的活动才写服务端下发的 `.py` 插件。

本文覆盖字段含义、两套引擎、步骤类型、变量与条件、循环、完成码语义，以及如何从零新增一个活动。

---

## 目录

- [一个最小示例](#一个最小示例)
- [顶层字段](#顶层字段)
- [步骤通用字段](#步骤通用字段)
- [七种步骤类型](#七种步骤类型)
- [变量系统](#变量系统)
- [条件 when](#条件-when)
- [时间窗口](#时间窗口)
- [角色绑定](#角色绑定)
- [HTTP 引擎](#http-引擎)
- [完成码与跳过语义](#完成码与跳过语义)
- [加载与校验](#加载与校验)
- [新增活动的落地步骤](#新增活动的落地步骤)
- [调试技巧](#调试技巧)

---

## 一个最小示例

```json
{
  "code": "my_weekly_gift",
  "name": "每周见面礼",
  "description": "活动说明",
  "engine": "ide",
  "activity_id": "17_N2NtZ9",
  "url": "https://dnf.qq.com/cp/celebration/",
  "role_binding": true,
  "time_windows": [
    { "start": "2026-12-07T00:00:00", "end": "2026-12-13T23:59:59", "vars": { "week_id": "3" } }
  ],
  "steps": [
    {
      "flow_id": "641383",
      "label": "见面礼-{week_id}",
      "expect_done": true,
      "params": { "rewardId": "{week_id}" }
    }
  ]
}
```

效果：在 12-07 ~ 12-13 期间，自动绑定角色后调用 flow `641383` 领取第 3 周见面礼；若服务端返回「已领取/已达上限」则记跳过。

---

## 顶层字段

| 字段 | 必填 | 类型 | 说明 |
| --- | --- | --- | --- |
| `code` | 是 | string | 活动唯一标识，CLI 的 `--activity` 用它；重复会启动失败 |
| `name` | 是 | string | 显示名称，`activities` 命令输出 |
| `description` | 否 | string | 活动说明，在工作台卡片上显示两行 |
| `one_time` | 否 | bool | 历史元数据（奖励只需领取一次）：仅保留在设置表单，卡片不再打「一次完成」标签；首次奖励与每日/每月任务混合的活动不要设，避免误导 |
| `manual_notes` | 否 | string | 脚本无法代替用户完成的前置条件（游戏内行为、活动页手动绑定、短信验证、微信内授权等），卡片上单独提示「需手动」；可扫码导入的凭证要求写在 `description` 里即可 |
| `engine` | 是 | string | `"ide"`（腾讯 AMS IDE 网关）或 `"http"`（任意 HTTP 接口，见后文「HTTP 引擎」） |
| `activity_id` | 是 | string | IDE 活动 ID，用于拉取活动描述和 `sIdeToken` |
| `url` | 是 | string | 活动页 URL，写入请求的 `eas_url`/`eas_refer`，同时作为看板卡片「打开原活动网页」的跳转目标 |
| `role_binding` | 否 | bool | `true` 时执行前自动绑定道聚城角色（IDE 引擎） |
| `optional_role` | 否 | bool | 软性角色绑定：IDE 引擎会**尝试自动绑定活动角色**（含提交绑定 flow），HTTP 引擎尝试读取道聚城角色填入变量；无 QC 凭证或绑定失败只记详情、继续活动，不跳过。与 `role_binding` 同时出现时优先软模式 |
| `time_windows` | 否 | array | 开放时间窗；不填表示一直有效；**所有窗口结束后看板自动归档**（仅 UI 展示，不改 JSON） |
| `activity_extra.*` | 否 | 活动额外配置 | 按「账号 × 活动」保存的活动级参数（CLI `activity-extra` 写入 `ActivitySetting.extra_json`，活动专属设置弹窗也写入这里，不同活动互不覆盖）；运行时注入变量表，步骤可用 `{activity_extra.key}` 读取。缺失键会保留字面量，务必用 `safe_int` / `json_get_default` 等函数兜底 |
| `disabled` | 否 | bool | `true` 时活动注册为不可用：看板归入「已归档」折叠区并灰化禁用、执行前拦截 |
| `unavailable_reason` | 否 | string | 非空时活动仍注册但标记为不可用（与 `disabled` 任一生效即可），看板显示原因、执行前拦截 |
| `steps` | 是 | array | 步骤列表，至少一步 |

**URL 注意事项**：必须填去掉 `index.html` 后缀的形式（如 `https://dnf.qq.com/cp/celebration/`）。引擎不做预处理，直接原样发送。填错会导致服务端 token 校验失败。

**看板外链**：点击工作台卡片标题或「详情」打开详情弹窗，其中的「活动原址 ↗」文字链接优先取 Python 活动类的 `homepage` 属性，为空时回退到本配置的顶层 `url`（注意这里显示的是完整页面地址，与请求签名用的去后缀形式可有差异），点击在新标签打开。没有独立活动页的常驻入口（签到、余额、编年史等）两类都留空，链接自动隐藏。

**卡片信息**：所有活动卡片为统一尺寸的紧凑布局，卡面保留勾选框、名称、上次状态、有效期、「一次完成 / 需手动」徽章、运行状态徽章、顶部「明细」按钮与运行/设置/详情入口。完整 `description`、`manual_notes`、`manual_required`（仅核心领取必须用户先动手才为 `true`，卡片显示「需手动」）、`unavailable_reason` 与上次结果在「详情」弹窗里按需展示；本次执行进度与步骤结论直接落在卡片上（左→右扫满的进度条 + 状态配色），点「明细」打开本次执行明细弹窗，历史结果在「运行记录」页查看；引擎类型与活动 code 不上卡面。

---

## 步骤通用字段

所有步骤都支持：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `label` | string（必填） | 步骤名称，用于详情输出和错误信息 |
| `kind` | string | `op`（默认）/ `query` / `skip` / `repeat` |
| `when` | object 或 array | 条件，满足才执行；见 [条件 when](#条件-when) |
| `vars` | object | 步骤级常量变量，执行前合入变量表 |
| `delay` | number | 执行后的等待秒数，用于限频；如 `3` |
| `else_detail` | string | `when` 不满足时写入详情的提示 |

`op` / `query` 步骤额外必填：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `flow_id` | string | IDE flow ID，支持 `{变量}` 渲染 |
| `params` | object | 附加请求参数，值支持 `{变量}` 渲染 |

---

## 七种步骤类型

### 1. `op` — 执行一次领取

最常见的步骤。默认成功即记「已完成」；加 `expect_done: true` 后，服务端返回已领取类提示会转成跳过，不中断后续步骤。

```json
{
  "flow_id": "641383",
  "label": "见面礼-{week_id}",
  "expect_done": true,
  "params": { "rewardId": "{week_id}" },
  "done_detail": "已领取第 {week_id} 周见面礼",
  "already_detail": "第 {week_id} 周已领取过，跳过",
  "delay": 3
}
```

| 字段 | 说明 |
| --- | --- |
| `expect_done` | `true` 时把已达成类错误当跳过 |
| `done_detail` | 成功时写入详情的文案 |
| `already_detail` | 命中已达成时写入详情的文案 |
| `on_error` | 错误关键词 → 用户提示；命中时**软跳过**（记 detail 后继续后续步骤），不中断活动 |

`on_error` 适用于「玩家需手动完成的前置行为」——例如补签要先浏览文章、每日任务要在线满 30 分钟。这类提示不是已领取，也不该让整个活动失败。配置示例：

```json
{
  "flow_id": "641389",
  "label": "累积在线【每日任务】",
  "expect_done": true,
  "on_error": {
    "今天累计登录时长尚未": "今日在线时长不足30分钟，需手动在线后再跑",
    "参与条件尚未达成": "累积在线：玩家任务条件未达成，本次跳过"
  }
}
```

> 关键词按 JSON 书写顺序匹配，命中即返回。把更具体的提示放前面（如「今天累计登录时长尚未」要先于「尚未达到」），避免被宽泛关键词抢先命中。

### 2. `query` — 查询并抽取变量

调用一个查询 flow，从响应里取字段存进变量表，供后续步骤的 `when` / `params` 使用。

```json
{
  "kind": "query",
  "flow_id": "646565",
  "label": "查询信息",
  "extract": {
    "lottery_left": { "path": "jData.result.iLotteryChance", "type": "int", "default": 0 },
    "lottery_total": { "path": "jData.result.iTotalLottery", "type": "int" }
  },
  "detail": "剩余 {lottery_left} 次，累计 {lottery_total} 次",
  "on_error": {
    "绑定大区": "账号尚未绑定大区/角色，请在活动页完成绑定后再运行"
  }
}
```

| 字段 | 说明 |
| --- | --- |
| `extract` | 变量名 → 抽取规则，必填 |
| `detail` | 抽取完成后写入详情的文案 |
| `on_error` | 错误关键词 → 用户提示；命中时整个活动以成功状态早停 |

抽取规则：

| 字段 | 说明 |
| --- | --- |
| `path` | 点号分隔的字段路径，支持数组下标，如 `data.list[0].id` |
| `type` | `int` / `float` / `str` / `bool` / `list` / `dict` / `any`，默认 `str` |
| `default` | 字段不存在时的默认值；**顶层字段缺失仍按解析失败处理** |

行为约定：

- 响应顶层缺少 `path` 第一段的字段 → `ActivityError`（服务端失败）。
- 字段存在但值无法转成指定类型 → `ActivityError`。
- 字段路径中间层缺失且配了 `default` → 用默认值。

### 3. `skip` — 条件命中时成功早停

用于账号状态不满足、抽奖次数为 0 等「不需要继续但不是错误」的场景。

```json
{
  "kind": "skip",
  "label": "检查手机绑定状态",
  "when": [{ "var": "bound_phone", "op": "ne", "value": 0 }],
  "message": "账号尚未绑定手机，请先在活动页绑定手机"
}
```

命中后整个活动立即结束，返回 `success=True`，`message` 为这里的内容。

### 4. `repeat` — 循环执行子步骤

用于按次数抽奖、遍历多档奖励。

```json
{
  "kind": "repeat",
  "label": "消耗抽奖次数",
  "count_var": "lottery_left",
  "index_var": "draw_index",
  "delay": 3,
  "break_detail": "抽奖提前结束（第 {draw_index} 次）",
  "steps": [
    { "flow_id": "646568", "label": "第 {draw_index} 次抽奖" }
  ]
}
```

| 字段 | 说明 |
| --- | --- |
| `count` | 固定次数 |
| `count_var` | 从变量表取次数（与 `count` 二选一必填） |
| `index_var` | 序号变量名，默认 `index`，值为 1-based 整数 |
| `steps` | 循环体，必填且不能为空 |
| `break_detail` | 提前跳出时写入详情的文案 |
| `delay` | 每轮结束后等待秒数 |

规则：

- 次数硬上限 **100**，防止查询返回异常大数导致失控；超过按 100 处理。
- 循环体内任一步收到「提前跳出」类服务端提示（见下文），整组循环结束，活动继续执行后续步骤。
- 序号变量在循环结束后从变量表移除。

多档累计奖励常用循环 + `when` 实现按序号切换 flow，例如：

```json
{
  "kind": "repeat",
  "label": "累计奖励",
  "count": 30,
  "index_var": "reward_index",
  "steps": [
    {
      "flow_id": "641815",
      "label": "单人奖励 lv {reward_index}",
      "when": [{ "var": "reward_index", "op": "lte", "value": 10 }],
      "params": { "rewardId": "{reward_index}" }
    },
    {
      "flow_id": "645858",
      "label": "双人奖励 lv {reward_index}",
      "when": [
        { "var": "reward_index", "op": "gt", "value": 10 },
        { "var": "reward_index", "op": "lte", "value": 20 }
      ],
      "params": { "rewardId": "{reward_index}" }
    }
  ]
}
```

### 5. `foreach` — 遍历查询返回的列表

`query` 用 `type: list` 抽出列表后，`foreach` 逐项执行子步骤；`item_var` 默认 `item`，`index_var` 默认 `index`，可用 `{item.field}` 访问元素字段。次数上限 100，防止异常数据失控。

```json
{
  "kind": "foreach",
  "label": "遍历礼包",
  "list_var": "hold_rows",
  "item_var": "hold",
  "steps": [
    { "flow_id": "claim", "label": "领取 {hold.key}", "params": { "flowId": "{hold.key}" } }
  ]
}
```

循环内 `break_codes` 命中时整组提前结束；`break_detail` 可写明原因。

### 6. `branch` — 条件分支执行子步骤组

`when` 满足时执行 `then`，否则执行 `else`；两者都是步骤数组。与步骤级 `when` 不同，`branch` 条件控制的是整组流程。

```json
{
  "kind": "branch",
  "label": "按状态分流",
  "when": [{ "var": "status", "op": "eq", "value": 1 }],
  "then": [{ "flow_id": "claim", "label": "可领取" }],
  "else": [{ "flow_id": "query", "label": "继续查询" }]
}
```

### 7. `set` — 安全表达式计算变量

只用白名单函数，不执行任意 Python 代码。`func` 可嵌套，结果会作为下一步的变量使用。

```json
{
  "kind": "set",
  "label": "计算签名变量",
  "set": {
    "g_tk": { "func": "hash33", "args": ["{skey}"] },
    "payload": { "func": "json_encode", "args": [{ "a": 1 }] }
  }
}
```

可用函数：`hash33` / `gtk`、`hmac_sha1`、`make_signature`、`base64`、`urlencode`、`json_encode`、`json_decode`、`json_get`、`json_get_default`、`coalesce`、`dict_items`、`is_digit`、`safe_int`、`min`、`max`、`uuid`、`ts`、`ts_ms`、`len`、`str`、`int`。未知函数直接报错，不会静默跳过。

---

## 变量系统

变量在一个活动实例内共享，按步骤顺序累积。来源有三种：

| 来源 | 说明 | 示例 |
| --- | --- | --- |
| `time_windows[].vars` | 当前命中的时间窗注入，`_active_windows` 提供 | `{ "week_id": "3" }` |
| `query` 步骤的 `extract` | 从查询响应抽取 | `lottery_left` |
| 步骤的 `vars` | 步骤级常量，执行前合入 | `{ "gift_index": "2" }` |
| `repeat` 的 `index_var` | 循环序号，1-based | `reward_index` |

渲染规则：字符串里的 `{变量名}` 会被替换成变量值，也支持 `{item.id}` / `{rows[0].name}` 形式的对象与数组路径，用于 `label`、`flow_id`、`params` 的值、`detail` / `message` 等文案。例如 `params: {"rewardId": "{week_id}"}`，当 `week_id="3"` 时发出 `rewardId=3`。

注意：

- 变量值统一转成字符串渲染，条件判断时再按 `extract` 的 `type` 转成数字。
- `when` 里写的数字字面量（如 `"value": 10`）是 JSON 数字，与抽取出的 `int` 变量同类型比较。
- 未渲染的 `{xxx}` 保持原样，不会报错——如果日志里出现花括号，通常是变量名写错了。

---

## 条件 `when`

不填 `when` 表示始终执行。支持两种写法。

**简写**（等值判断）：

```json
"when": { "got_first": 0, "month_done": 0 }
```

等价于 `got_first == 0 且 month_done == 0`。

**完整写法**（数组，全部满足才执行）：

```json
"when": [
  { "var": "tickets", "op": "gte", "value": 2 },
  { "var": "bound_phone", "op": "eq", "value": 0 }
]
```

操作符：

| `op` | 含义 |
| --- | --- |
| `eq` | 相等（默认，可省略） |
| `ne` | 不等 |
| `gt` / `gte` | 大于 / 大于等于 |
| `lt` / `lte` | 小于 / 小于等于 |
| `in` | 值在列表中 |
| `exists` | 变量存在且非空字符串 |

条件引用的变量不存在时返回 false。配合 `else_detail` 可以在不满足时留一条说明：

```json
{
  "flow_id": "415424",
  "label": "兑换增肥器",
  "when": [{ "var": "tickets", "op": "gte", "value": 2 }],
  "else_detail": "代币券不足 2（当前 {tickets}），跳过兑换"
}
```

---

## 时间窗口

`time_windows` 是数组，每项：

| 字段 | 说明 |
| --- | --- |
| `start` / `end` | ISO 格式本地时间，如 `2026-12-07T00:00:00`，按 `DNF_TIMEZONE` 判定 |
| `vars` | 命中时注入的变量 |

**关键约束**：多个窗口同时命中时，整套 `steps` 会被**重复执行**。所以时间窗必须互斥。

典型用法有两种：

1. **按周次切换参数**：多个互斥窗口，各注入不同的 `week_id`，步骤参数用 `{week_id}` 渲染。
2. **分段开放不同流程**：多个周次窗口 + 1 个后续窗口，用 `vars` 里的 `rank_open` 配合 `when` 控制某步骤只在特定段执行。

时间窗只有一个且不填 `vars` 时，可省略 `time_windows` 字段（表示长期有效）。当前时间不在任何窗口内时，活动以 `success=True` 返回「当前不在活动开放时间，跳过」。

**到期归档**：当 `time_windows` 里所有窗口的 `end` 都早于当前时间，工作台会把活动灰化并禁用启用/执行按钮，不再进入「开始领取」范围；卡片按当前勾选状态分为「已启用」和「未启用」两段（勾选或全选/全不选后自动归位）。这是纯 UI 展示逻辑，不修改 JSON；后续更新时间窗即可自动恢复。「还没开始」的活动不算归档，仍显示「窗口外」。

---

## 角色绑定

顶层 `"role_binding": true` 会在步骤执行前自动绑定角色，流程：

1. 校验 `ctx.openid` / `ctx.access_token` 是否存在，缺失则以成功跳过（不会记失败）。
2. 从 IDE 活动描述 `default_tpls` 中找 `tpl=bind_area` 的模板，取 `query_map_id` / `bind_map_id`。
3. 调道聚城接口读已绑定的 DNF 角色。
4. 查询活动当前绑定角色，若大区和角色 ID 一致则跳过绑定。
5. 不一致时调游戏接口取 `checkparam` / `md5str` / `forceId`，提交绑定 flow。

失败处理：

- 「未绑定大区」「绑定角色」相关错误 → 以成功跳过返回，提示用户去活动页绑定。
- 其他错误 → `ActivityError`，按业务失败落库。

所以配置了 `role_binding: true` 的活动，必须给账号补充 QC 凭证，否则会直接跳过全部步骤。

---

## HTTP 引擎

IDE 引擎只适用于走 `comm.ams.game.qq.com/ide/` 统一网关的活动（参数固定为 `iChartId`/`sIdeToken`/`eas_url`）。有些活动走各自的私有接口，用 `engine=http` 描述。两套引擎共用步骤执行器，所以前面的 `when`/`extract`/`repeat` 等规则完全适用，只是步骤里的 `flow_id` 改为引用 `requests` 中的请求定义。

### 顶层字段

| 字段 | 说明 |
| --- | --- |
| `engine` | 固定 `"http"` |
| `activity_id` | **不需要**（HTTP 活动没有 IDE activity id） |
| `url` | 活动主页，作为看板卡片「打开原活动网页」的跳转目标 |
| `requests` | 请求定义表：`flow_id -> {url, method, ...}` |
| `require_role` | `true` 时先读道聚城角色并注入 `{role_id}` 等变量 |
| `required_credentials` | 必需的扩展凭证 key 列表，缺失则以成功跳过 |

### 请求定义

```json
"requests": {
  "getInfo": {
    "url": "https://dzhu.qq.com/zangyi/activity/act",
    "method": "POST_FORM",
    "auth": "skey",
    "params": { "r": "luckyBox/getInfo", "uin": "{qq}" },
    "ok_field": "returnCode",
    "ok_values": [0],
    "code_field": "returnCode"
  }
}
```

| 字段 | 说明 |
| --- | --- |
| `url` / `method` | method 支持 `GET` / `GET_TEXT` / `POST_FORM` / `POST_FORM_TEXT`（返回原始文本，Discuz 等用）/ `POST_JSON` |
| `auth` | `none`（默认）/ `skey` / `qc` / `djc_sign` / `xinyue` |
| `params` | query 或表单参数；步骤的 `params` 会覆盖同名项（用来传 `taskId`/`rewardId`） |
| `body` | `POST_JSON` 的 JSON 请求体 |
| `headers` | 额外请求头（会覆盖 auth 预设头） |
| `text_mode` | `GET_TEXT` 的解析方式：`json` / `jsonp` / `regex` / `raw` |
| `regex` | `text_mode=regex` 时的字段提取正则 |
| `ok_field` / `ok_values` | 成功判定字段与值；`__nonempty__` 表示字段非空即成功 |
| `code_field` | 失败信息里附带的状态码字段名 |

### 预置变量

配置里任何字符串都能用 `{变量名}` 渲染（url/headers/params/body 均支持）：

- 账号：`uin` / `skey` / `openid` / `access_token` / `device_id` / `cookies` / `qq`（去掉 o 前缀的纯数字）
- 扩展凭证：`ctx.credentials` 的所有键，如 `{helper_token}` / `{bbs_cookie}` / `{xy_openid}`
- 角色：`require_role: true` 时注入 `{role_id}` / `{role_name}` / `{service_id}` / `{area_id}`

### 认证方式

| `auth` | 请求头 / 参数 |
| --- | --- |
| `none` | 仅配置里显式写的 headers |
| `skey` | 腾讯 AMS 头（uin/skey） |
| `qc` | 道聚城 QC 登录态 |
| `djc_sign` | QC 登录态 +自动生成 `sDjcSign` 参数 |
| `xinyue` / `wpe` / `ceiba` | 心悦 WPE 头；有 `xy_openid`/`xy_token` 时走票据，否则回退 QQ 主态 uin/skey；appid 不匹配时自动换历史 appid 重试。`ceiba` 另带 Ceiba/tgclub 的 `T-*` 头 |
| `milo` | Milo/AMS：自动加 `g_tk`，并用 `page_url` 覆盖 `Referer` / `eas_url` |
| `start` | START 云游戏：从 `start_token` 凭证解析并写入同名请求头 |
| `helper_hmac` | DNF 助手：自动写 `Clsq-Verify`；请求定义带 `sign: true` 时追加 `tghappid`/`cRand`/`sig` |

### 扩展凭证

独立登录态不放在 cookie 里，用 CLI 单独导入，按账号加密存储：

```bash
uv run python -m app.cli credential-set --account 1 --key bbs_cookie --value '完整cookie'
uv run python -m app.cli credentials --account 1
uv run python -m app.cli credential-clear --account 1 --key bbs_cookie
```

配置了 `required_credentials` 的活动在凭证缺失时直接以成功跳过，message 写明缺哪个 key，不会发出无效请求。

### 执行前登录态预检（`required_sessions`）

执行前每个账号只做一次只读探测（与 `verify` 同款），再按各活动声明的所需渠道决定是否拦截，**不再因 skey 失效一刀切跳过全部活动**：

- Python 适配器在类上写 `required_sessions: tuple[str, ...]`；默认 `("skey",)`。元素间为 AND，元素内用 `|` 表示任一有效即可，如 `("skey|qc",)`、`("helper", "qc")`。
- JSON 配置（`configured_http` / `configured_ide`）按步骤和 `requests` 里实际使用的 `auth` 自动推导：有 `skey` → 要 `skey`；有 `qc`/`djc_sign` → 要 `qc`；心悦 WPE 类 → 要 `skey|qc`。
- 目前实际参与拦截判定的渠道是 `skey`（QQ 主态）、`qc`（道聚城）、`helper`（助手）；论坛/心悦/START/微信/COLG 等纯凭证渠道由活动自身的 `required_credentials` 短路提示，不参与预检。
- 只写真正会被该活动用到的渠道：`unknown`（未导入凭证或网络异常）不拦截，避免误杀；旧版缓存的收费插件未声明时由 `runner._LEGACY_SESSION_REQUIREMENTS` 按 code 兜底，无需重下活动包。

### 什么时候改用 Python 适配器

按活动时间属性决定：常驻/长期活动也以 JSON 定义放进 `definitions/`（免费）或服务端活动包（付费）；只有下列情况才写服务端下发的 Python 插件：

- 请求体需要程序化构造且白名单表达式无法表达
- 响应需要多层解析再决定下一步，超出 `query` + `extract` + `when` 能力
- 需要按查询结果分支选不同流程，且 `foreach` + `branch` 无法表达
- 私有协议没有对应 `auth` 插件
- 活动需要真实浏览器交互（`browser` 引擎/步骤）且表达式无法描述

---

## 完成码与跳过语义

引擎对服务端返回的错误文案做关键词匹配，分三类：

| 类别 | 关键词 | 行为 |
| --- | --- | --- |
| 已达成（skip） | `上限`、`领完`、`error num`、`已领取`、`已发放`、`已结算`、`未满足领取条件`、`未加入过小队`、`10001`、`8001` | `expect_done: true` 的步骤当跳过，继续执行后续步骤 |
| 提前跳出（break） | `未满足领取条件`、`未加入过小队`、`8001` | 循环内收到时结束整组循环 |
| 软跳过（on_error） | 各步骤 `on_error` 里自定义的关键词 | 记自定义 detail 后继续后续步骤，不中断活动 |
| 其他失败 | 上述之外的文案 | `ActivityError`，按 `server` 分类落库 |

前两类有重叠：`8001` 既是「已达成」也是「提前跳出」。在 `op` 步骤里它表现为跳过；在 `repeat` 循环里它表现为跳出循环。

「软跳过」和「已达成」的区别：前者是玩家任务条件没达成（需手动去做），后者是奖励已领取/已达上限。两者都继续后续步骤，但 detail 文案不同，前者明确写出「需手动完成什么」。落地页的补签任务等用了这个机制。

多档累计奖励就用了这个设计：`rewardId` 遍历到某档返回 `8001 未满足领取条件` 时，后续档位都不必再试。

**注意**：配置里的各种「跳过」最终都以 `success=True` 落到运行记录。这是有意设计——账号状态不满足不是工具故障。统计「真实领取数」时需额外解析 `message` 和 `details`。

---

## 加载与校验

`config_loader.load_activity_configs()` 在首次访问活动注册表时读取所有 `definitions/*.json`，校验失败直接抛 `ValueError` 并指出文件名和原因。校验规则：

- 顶层必须有 `code` / `name` / `engine`
- `engine` 可以是 `"ide"` 或 `"http"`；IDE 活动还必须有 `activity_id` / `url`，HTTP 活动必须有非空的 `requests` 表
- `steps` 是非空数组
- 每步必须有 `label`，未知 `kind` 直接拒绝
- `op` / `query` 必须有 `flow_id`，`query` 必须有 `extract`
- `repeat` 必须有 `count` 或 `count_var`，且 `steps` 非空
- `foreach` 必须有 `list_var` 且 `steps` 非空；`branch` 至少有 `then` 或 `else`；`set` 必须有 `set` 映射
- `delay` 必须是非负数字

`unavailable_reason` 非空的 JSON 仍会注册，但在 `activities` 命令与看板里显示「不可用：原因」，执行前被 runner 拦截。这让用户能看到活动为何不可用，而不是活动凭空消失。

配置改动无需装包或改 Python：
- **Web UI**：在活动设置页点「保存并生效」会立即热重载注册表，无需重启；
- **CLI**：每次启动都会重新读取 `definitions/*.json`，因此下一次执行就是用新配置（长驻的 UI 进程若手工改了文件，点一次「重新加载」即可）。

---

## 新增活动的落地步骤

按下面顺序从活动页与接口取证并实现，无需依赖第三方活动脚本。

### 1. 提取基本信息

从活动页、bundle 与接口响应取证：

- 活动 ID / `iActivityId` → JSON 的 `activity_id`
- 活动落地页 URL → JSON 的 `url`（**手动去掉 `index.html` 等后缀**）
- 页面明示或 bundle 里实际生效的起止时间 → JSON 的 `time_windows`（开始与结束成对，常驻活动留空并写明依据）

### 2. 把请求列出成表

从抓包或前端 bundle 的 flow 调用里提取：

| 请求要素 | JSON 字段 |
| --- | --- |
| `flow_id` | `flow_id` |
| 步骤说明 | `label` |
| 关键字参数 `index=1` / `rewardId=3` | `params: { "index": "1" }` |
| 时间窗判断 | `when` + `time_windows` |
| 固定档位遍历 | `repeat` + `count_var` |
| 查询后按字段判断 | `query` + `extract` + `when` |
| 需要角色绑定 | 顶层 `role_binding: true` |

### 3. 处理延时

请求之间按实测需要设置 `"delay": 3`。不要省掉——这些等待是防风控的。

### 4. 判断实现形态

适合 JSON：纯 IDE 请求 + 静态参数/可枚举档位 + 简单时间判断。

需要 Python 适配器或先扩展引擎：

- 依赖非 IDE 接口，如 `dzhu.qq.com/zangyi/activity/act`（助手限定活动）、`x6m5.ams.game.qq.com`（AMS 活动）
- 参数来自其他接口查询结果且需要复杂编码（如格斗大赛报名要 `quote(role_name)`）
- 多层状态机（如签到的补签逻辑）

### 5. 写测试

在 `tests/` 加一个测试文件，仿照 `test_dnf_luodiye.py`：

- 用 `FakeHttp` 按 `iChartId` 返回预设响应
- 冻结 `configured_ide.now_in_tz` 到固定日期
- 把 `configured_ide.sleeper` 替换成 no-op，避免测试真等 3 秒
- 断言发出的 flow 顺序和参数值

### 6. 配置参考

| 活动 | 值得看的点 |
| --- | --- |
| `dnf_bind_phone.json` | `query` + `extract` + `when` + `skip` 的完整组合 |
| `dnf_luodiye.json` | 查询次数驱动的 `repeat` + 8 档条件领取 + 步骤级 `vars` |

---

## 调试技巧

**看活动能否注册**：

```bash
uv run python -m app.cli activities
```

活动没出现，通常是 JSON 校验失败（校验错误会直接抛出并带文件名）或引擎类型未被识别。`unavailable_reason` 非空的活动仍会出现，只是标注「不可用」。

**看每步详情**：配置里的 `label`、`detail`、`done_detail`、`already_detail`、`else_detail` 会写进运行记录的 `message`，`records` 命令直接可见。把它们写清楚，排障时基本不用翻代码。

**看执行结果**：

```bash
uv run python -m app.cli records --limit 10
```

`message` 末尾会附详细的每步结果；失败时 `category` 指明失败类型。

**常见问题排查**：

| 现象 | 原因 |
| --- | --- |
| 活动提示「当前不在活动开放时间」 | `time_windows` 未覆盖当前日期，或时区不对 |
| 提示「未导入 QC 登录态」 | 配了 `role_binding: true` 但没补充 QC 凭证 |
| 所有步骤都返回「已领取过/已结算」 | 服务端已结算，属正常幂等跳过 |
| 日志出现 `{week_id}` 原样 | 变量名拼错，或时间窗没注入该变量 |
| 服务端返回 token 校验失败 | `url` 没去掉 `index.html` 后缀 |
| 循环只跑了一次 | 服务端返回 8001 等提前跳出码，或 `count_var` 抽取值为 0 |

**改 JSON 不生效**：确认改的是 `src/app/activities/definitions/`（或 `DNF_DEFINITIONS_DIR` 指向的目录）下的文件；CLI 每次启动重新读取，长驻的 UI 进程需在活动设置页点一次「重新加载」。
