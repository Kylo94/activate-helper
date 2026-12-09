# 心悦嘉年华活动生成记录

## 原始链接与边界

- 原始 URL（含 query）：

  ```
  https://act.xinyue.qq.com/tgclub/act/a01d1896845154643962c2bb880595548/index.html?_isShare=1&_summary=%E6%A2%A6%E6%83%B3%E7%99%BD%E9%87%91%E5%BE%BD%E7%AB%A0%E7%A4%BC%E7%9B%92%E3%80%81+10%20%E8%A3%85%E5%A4%87%E5%A2%9E%E5%B9%85%E5%88%B8&_title=%E3%80%90%E5%A5%96%E3%80%91%E5%BF%83%E6%82%A6%E5%98%89%E5%B9%B4%E5%8D%8E%E4%B8%93%E5%B1%9E%E5%A5%BD%E7%A4%BC%E7%81%AB%E7%83%AD%E6%9D%A5%E8%A2%AD%EF%BC%81&gameId=10014&via=dnfzs&fromSource=1
  ```

- 页面标题：`DNF嘉年华专属好礼火热来袭！`；活动名：`DNF端游11.26嘉年华活动`（规则正文称「DNF·心悦嘉年华」）
- 平台：心悦 tgclub / Ceiba 条件机；`activity_id=31548`、`ast=tgclub`、`flow=1`、`gid=1`
- 本次目标：从资格 flow 的 `holdList` 中领取**嘉年华专属礼/小助手专属礼**这类 `total=1` 的一次性礼包。
- 明确不做（无脚本化价值或有副作用）：
  - **幸运转盘**（flow 535083/535748）：每次消耗 10 幸运币，奖品随机，属于游戏资源消费行为；
  - **报名**（flow 535364，`forceRole=true`）与**更新积分**（flow 535172）：任务动作，非领奖；
  - **刷图积分 / 排行榜**：积分来自游戏内通关「扭曲的调律之边界」，纯 HTTP 无法产生；
  - **积分排行榜奖励**（flow 535678 之外的排名奖）：依赖游戏行为产生的排名，且 12/18 才开放领取。

## 抓取与静态分析材料

机械抓取：

```bash
uv run python .workbuddy/skills/dnf-activity-generator/scripts/fetch_activity_bundle.py \
  '<原始 URL>' \
  --out /tmp/dnf-act-xinyue
```

落盘文件（`/tmp/` 仅本地，不提交）：

| 文件 | 说明 |
| --- | --- |
| `index.html` | 页面骨架，含 `window.CEIBA_API_HOST="https://bgw.xinyue.qq.com"`、`CEIBA_ENV=prod`、`CEIBA_ACT_VERSION=548150` |
| `app.03210190.js` | 应用入口（49KB），webpack 模块内嵌完整活动 JSON 配置（`JSON.parse('...')`） |
| `chunk-vendors.c03b09ce.js` | Ceiba SDK、WPE 请求封装、登录态头注入、组件实现（1.6MB） |
| `act_config.json` | 从入口的 `JSON.parse('...')` 用 Node `eval` + `JSON.parse` 解出的完整配置（提取产物） |

配置用 Node 解码（Python 直接 `json.loads` 会被 JS 单引号字符串转义卡住）：

```js
const m = /JSON\.parse\(\x27((?:[^\x27\\]|\\.)*)\x27\)/g.exec(jsText);
const cfg = JSON.parse(eval("\x27" + m[1] + "\x27"));
```

关键配置：

| 字段 | 值 | 含义 |
| --- | --- | --- |
| `activity_id` | `31548` | WPE `act_id` |
| `ast` | `tgclub` | WPE `biz_id` |
| `flow` | `1` | 走 `/amp2.WPESrv/WPEIndex` |
| `gid` | `1` | 游戏 ID（DNF） |
| `canvasConfig.quaFlowId` | `534981` | 资格查询 flow |
| `componentConfig` | 21 个组件 | 抽奖按钮×2、领奖按钮×5、任务按钮×2、剩余量文本、排行榜等 |
| `forceRole` | 领奖组件 `false`、报名组件 `true` | 领奖不强制绑定角色；报名才强制 |

## 接口还原

### 网关与鉴权

HTML 设置 `CEIBA_API_HOST=https://bgw.xinyue.qq.com`、`CEIBA_ENV=prod`。vendor 拦截器注入的头与赏光杯一致：

| Header | 值/来源 |
| --- | --- |
| `T-MODE` | `true` |
| `T-ACT-ENV` | `production` |
| `T-DEVICE-TYPE` | `pc` |
| `X-Request-Source` | `ceiba` |
| `x-request-id` | uuid hex |
| `T-ACCOUNT-TYPE` | `qc`（xy 凭证）/ `qq`（QQ 主态回退） |
| `T-APPID` | `1101958653`（道聚城票据）；`appid校验不通过` 才回退 `101478665` |
| `T-OPENID` / `T-ACCESS-TOKEN` | `xy_openid`/`xy_token`，否则 `qq_plain(uin)`/`skey` |

### 请求

```http
POST https://bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex?flowId=<flowId>&actId=31548
Content-Type: application/json
```

body（`role` 传空对象，与赏光杯一致；领奖组件 `carryRoleFlag:!0` 会在前端补角色，纯 HTTP 用默认角色即可）：

```json
{
  "biz_id": "tgclub",
  "act_id": 31548,
  "flow_id": 534981,
  "gid": "1",
  "role": {},
  "data": "{\"ceiba_plat_id\":\"pc\",\"gid\":\"1\",\"c_bind_club_id\":\"\",\"user_attach\":\"{\\\"nickName\\\":\\\"\\\",\\\"avatar\\\":\\\"\\\",\\\"avatarUrl\\\":\\\"\\\"}\",\"c_frontend_context\":\"{\\\"via\\\":\\\"\\\",\\\"via_source\\\":\\\"\\\"}\",\"cExtData\":{}}"
}
```

### 资格 flow 534981 实调结果（真实账号，只读）

用账号 1 的 `xy_openid`/`xy_token` 实调（**仅查询，无副作用**），`bgw` 与 `agw` 两个 host 返回一致：

```json
{
  "ret": 0,
  "data": {
    "ret": 0,
    "holdList": {
      "534982": {"remain": 0,        "total": 1,        "giftQualified": 1},
      "535013": {"remain": 1,        "total": 1,        "giftQualified": 1},
      "535081": {"remain": 1,        "total": 1,        "giftQualified": 1},
      "535082": {"remain": 1,        "total": 1,        "giftQualified": 1},
      "535083": {"remain": 9999,     "total": 9999,     "giftQualified": 1},
      "535172": {"remain": 10000000, "total": 10000000, "giftQualified": 1},
      "535364": {"remain": 1,        "total": 1,        "giftQualified": 1},
      "535366": {"remain": 9999999,  "total": 9999999,  "giftQualified": 1},
      "535678": {"remain": 1,        "total": 1,        "giftQualified": 1},
      "535748": {"remain": 9999,     "total": 9999,     "giftQualified": 1}
    }
  }
}
```

**这是本活动最关键的一张表**——`holdList` 混装了 5 类语义，绝不能像赏光杯那样只按 `remain>0 && giftQualified==1` 全部领取：

| flow | 组件类型 | 语义 | remain/total | 脚本处理 |
| --- | --- | --- | --- | --- |
| 534982 | c-button-reward | 专属礼（已领完） | 0 / 1 | remain=0 跳过 |
| 535013 | c-button-reward | 嘉年华专属礼 | 1 / 1 | **领取** |
| 535081 | c-button-reward | 小助手专属礼 | 1 / 1 | **领取** |
| 535082 | c-button-reward | 专属礼 | 1 / 1 | **领取** |
| 535678 | c-button-reward | 专属礼 | 1 / 1 | **领取** |
| 535083 | c-button-lottery | 幸运转盘（消耗幸运币） | 9999 / 9999 | 排除 |
| 535748 | c-button-lottery | 幸运转盘 | 9999 / 9999 | 排除 |
| 535364 | c-button-task | 报名（`forceRole=true`） | 1 / 1 | 排除（非领奖，且会要求角色） |
| 535172 | c-button-task | 更新积分（taskFinishType=4） | 千万 / 千万 | 排除 |
| 535366 | c-text-dynamic | 排行榜剩余量显示 | 千万 / 千万 | 排除 |
| 535165 | c-text-dynamic / c-public-ranking | 排行榜列表查询 flow | — | 排除 |

### 双层成功码（重要）

外层 `ret=0` 只是**网关成功**，业务结果在内层 `data`（JSON 字符串）的 `ret`：

- `data.ret=0`：业务成功；
- `data.ret=1` + `msg="已领取过"`：已领取，应按「跳过」而非「成功」处理。

通用 HTTP 引擎原本的 `ok_field` 只支持响应顶层字段，会把 `data.ret=1` 误判为成功。本次为引擎补充了**点号路径 + JSON 字符串自动解析**（`_field_value`/`_maybe_json`），配置用 `ok_field: "data.ret"`、`code_field: "data.ret"`；`_error_message` 也会从内层 `data` 兜底取 `msg`，使 `expect_done` 的 done token（含「已领取」）能正确命中。无点号字段行为完全不变，既有活动不受影响。

## 状态语义

| 层级/字段 | 含义 | 脚本处理 |
| --- | --- | --- |
| 外层 `ret=0` 且内层 `data.ret=0` | 网关与业务都成功 | 记录领取成功 |
| 内层 `data.ret!=0`，文案命中 `WPE_DONE_WORDS`（已领取/已达上限等） | 已领取或不可再领 | `expect_done` 转跳过，继续后续 flow |
| `ret` 在 `7000–7999`，或文案含 `tourist mode`/`access token is expired`/`登录态过期` | 登录态缺失/失效 | `ActivityError(LOGIN_INVALID)` |
| 文案含 `操作过于频繁`/`请求过快` | 风控/限频 | `ActivityError(RISK_CONTROL)` |
| 其他非零 `ret` | 业务失败 | `ActivityError(SERVER)` |

## 时间窗来源与精确起止日期

来源：页面「活动规则」弹窗（`c-public-act-rules-dialog` 的 `configurationData.textHtml`）正文明确写：

> 活动时间：2026年11月26日10:00至2026年12月23日23:59。
> 嘉年华专属礼、小助手专属礼、幸运转盘开放时间：11月26日10:00-12月23日23:59。

- **开始**：`2026-11-26 10:00:00`
- **结束**：`2026-12-23 23:59:59`
- 写入 JSON 的 `time_windows`；runner/引擎在窗口外直接跳过、不发出业务请求（测试已覆盖开始前 1 分钟与结束后 1 分钟两个边界）。
- 与活动相关的**子窗口**（均不影响本脚本领取逻辑，仅记录）：
  - 刷图积分统计：2026-11-26 10:00 ~ 2026-12-17 23:59（积分 12/17 锁定）；
  - 积分排行榜奖励开放领取：2026-12-18 10:00 ~ 2026-12-23 23:59；
  - 道具统一删除：2027-01-07 06:00。

## 角色绑定

- 可领取的 `c-button-reward` 组件 `forceRole=false`、`forbiddenRequireRole=false`：领奖**不强制**绑定活动角色，纯 HTTP 用空 `role` 按活动页默认行为继续即可（与赏光杯一致）；道聚城角色的携带由前端 `carryRoleFlag` 完成，脚本不重复实现。
- 唯一强制角色的 flow 是报名（535364，`forceRole=true`），但它不是领奖目标、已排除，因此**无需**在本活动引入 `role_binding`/`optional_role`。
- 若后续要覆盖排行榜奖励（依赖绑定角色），需另开活动并接入 `RoleBindingService`，本次不做。

## 实现形态决策

有明确时限（11/26–12/23），按规则**JSON 优先**：

1. 请求 URL、参数、成功码固定，鉴权 `auth: wpe` 有公共插件 → `engine=http` 可表达；
2. 资格列表 `holdList` 用 `json_decode` + `dict_items` 转列表、`foreach` 遍历 → 与赏光杯同构；
3. 领取判据（数字 key、非资格 flow、`total<=1`、`remain>=1`、`giftQualified==1`、非黑名单 flow）用 `set` + `branch` 的 `eq/ne/lte/gte` 组合表达；
4. 时间窗写 `time_windows`；
5. 双层成功码通过本次引擎增强（`ok_field` 点号路径）解决，不需要改写 Python。

结论：**JSON 配置驱动**，不新增 Python 适配器。唯一引擎侧改动是通用能力增强（嵌套字段判定），已加回归测试。

## 生成/修改文件

| 文件 | 变更 |
| --- | --- |
| `src/app/activities/definitions/xinyue_carnival.json` | 新增活动配置（资格查询 + 动态领取 + 黑名单过滤 + 时间窗） |
| `src/app/activities/http_client.py` | 引擎增强：`_maybe_json`/`_field_value` 支持点号路径与 JSON 字符串；`_error_message` 内层兜底 |
| `tests/test_xinyue_carnival.py` | 新增 9 项测试（真实 holdList 形态、黑名单、已领取跳过、登录失效、缺凭证、QQ 回退、时间窗边界） |
| `tests/test_http_activity.py` | 新增 4 项引擎增强回归测试 |
| `docs/activity-generation/xinyue_carnival.md` | 本文档 |
| `docs/architecture.md` | 活动表新增一行 |
| `docs/activity-dates.md` | 活动日期表新增一行 |
| `README.md` / `pyproject.toml` / `uv.lock` / `CHANGELOG.md` | 版本号与变更记录 |

## 测试与实调结果

- 单元测试：21 项（活动 9 + 引擎 4 + 既有 http 测试）全绿；全量 641 项测试通过；`ruff check .`、`mypy src`（105 文件）全绿。
- 只读实调：`bgw`/`agw` 两个 host 查询 flow 534981 均返回 `ret=0` 与上述 10 项 `holdList`，确认数据结构与过滤判据。
- **未做真实领取**：按用户约定，带副作用的 flow（535013/535081/535082/535678）不在生成阶段实调，留待集中真实账号测试。

## 限制与下一步

- 真实领取成功文案、内层 `data.ret` 的实际取值以集中测试为准；若服务端在成功时也返回非零内层码，需按实测调整 `ok_values`。
- 黑名单是按当前 21 个组件静态分析得出；活动若中途新增礼包组件，其 flow 会落到 `holdList` 且满足 `total=1`，自动被领取（这是期望行为）；若新增的是「total=1 的抽奖/任务」则需更新黑名单。
- 积分排行榜奖励、幸运转盘、报名均不在范围内；如后续要做排行榜奖励，需处理角色绑定与 12/18 开放时间窗。

## 手写脚本要点

1. `activity_id=31548`、`biz_id=tgclub`、`flow=1`、`gid=1`，网关 `bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex`。
2. 先请求 `flow_id=534981`，从 `data`（JSON 字符串）取 `holdList`。
3. 只领 `total=1 && remain>=1 && giftQualified==1` 且不在黑名单（535364/535172/535083/535748/535366/535165/535086）的数字 flow；当前实际领取 535013/535081/535082/535678。
4. 鉴权：`xy_openid`/`xy_token` → `T-ACCOUNT-TYPE=qc`、`T-APPID=1101958653`；否则 QQ uin/skey → `T-ACCOUNT-TYPE=qq`、`T-APPID=""`。`appid校验不通过` 才换旧 appid `101478665`。
5. **必须判内层 `data.ret`**：外层 `ret=0` 不代表业务成功；`data.ret!=0` 且文案含「已领取」按跳过处理。
6. 时间窗 2026-11-26 10:00 ~ 2026-12-23 23:59，窗口外不发请求。
