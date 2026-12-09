# 心悦嘉年华活动生成记录

## 原始链接与边界

- 原始 URL（含 query）：

  ```
  https://act.xinyue.qq.com/tgclub/act/a01d1896845154643962c2bb880595548/index.html?_isShare=1&_summary=%E6%A2%A6%E6%83%B3%E7%99%BD%E9%87%91%E5%BE%BD%E7%AB%A0%E7%A4%BC%E7%9B%92%E3%80%81+10%20%E8%A3%85%E5%A4%87%E5%A2%9E%E5%B9%85%E5%88%B8&_title=%E3%80%90%E5%A5%96%E3%80%91%E5%BF%83%E6%82%A6%E5%98%89%E5%B9%B4%E5%8D%8E%E4%B8%93%E5%B1%9E%E5%A5%BD%E7%A4%BC%E7%81%AB%E7%83%AD%E6%9D%A5%E8%A2%AD%EF%BC%81&gameId=10014&via=dnfzs&fromSource=1
  ```

- 页面标题：`DNF嘉年华专属好礼火热来袭！`；活动名：`DNF端游11.26嘉年华活动`（规则正文称「DNF·心悦嘉年华」）
- 平台：心悦 tgclub / Ceiba 条件机；`activity_id=31548`、`ast=tgclub`、`flow=1`、`gid=1`
- 本次目标（三块玩法）：
  1. **每日抽奖次数领取**：flow 535081/535082，按钮文案「+10幸运币」，每天各可领 1 次，10 幸运币 = 1 次抽奖；
  2. **积分名次领取**：flow 535678，按钮「立即领取」，位于排行榜正下方，`gift_remain_total=1500` 对应前 1500 名，规则写 12/18 10:00 起开放；
  3. **抽奖点击**：flow 535083「抽奖1次」/ 535748「抽奖10次」，每次消耗 10 幸运币，奖品随机。
- 附带：资格列表里 `total=1` 的嘉年华专属礼（flow 535013 等）一并领取。
- 明确不做（无脚本化价值或有副作用）：
  - **报名**（flow 535364，`forceRole=true`）与**更新积分**（flow 535172）：任务动作，非领奖；
  - **刷图积分 / 排行榜产生**：积分来自游戏内通关「扭曲的调律之边界」，纯 HTTP 无法产生；
  - **抽奖10次**（flow 535748）：用户选择「逐次抽+余额保护」，只走 535083，剩余币不足 10 时保留。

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
| `forceRole` | 领奖/抽奖 `false`、报名 `true` | 领奖与抽奖不强制绑定角色（抽奖需角色但实际由活动页默认角色补齐） |

### 按钮文案取证（防误判 flow 语义）

图片有防盗链，直接 curl 会被换成占位 HTML；必须带完整浏览器头：

```bash
curl -sSL --http1.1 --compressed \
  -A 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 ...' \
  -H 'Accept: image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8' \
  -e 'https://act.xinyue.qq.com/tgclub/act/a01d1896845154643962c2bb880595548/index.html' \
  -o btn.png 'https://act.xinyue.qq.com/activity/tgclub/31548/<hash>.png'
```

| flow | 按钮文案 | 组件 |
| --- | --- | --- |
| 534982 / 535013 | 领取 | c-button-reward（嘉年华专属礼） |
| 535081 / 535082 | **+10幸运币** | c-button-reward（每日抽奖次数） |
| 535678 | **立即领取** | c-button-reward（排行榜下方，积分名次奖励） |
| 535083 | **抽奖1次** | c-button-lottery |
| 535748 | **抽奖10次** | c-button-lottery |
| 535364 | 我要报名 | c-button-task（forceRole=true） |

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

body（`role` 传空对象；领奖/抽奖组件 `carryRoleFlag` 前端补角色，纯 HTTP 用默认角色即可）：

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

用账号 1 的 `xy_openid`/`xy_token` 实调（**仅查询，无副作用**）：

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

`holdList` 混装了 5 类语义，绝不能只按 `remain>0 && giftQualified==1` 全部领取：

| flow | 组件类型 | 语义 | remain/total | 脚本处理 |
| --- | --- | --- | --- | --- |
| 534982 | c-button-reward | 专属礼（已领完） | 0 / 1 | remain=0 跳过 |
| 535013 | c-button-reward | 嘉年华专属礼 | 1 / 1 | **领取** |
| 535081 | c-button-reward | +10幸运币（每日次数） | 1 / 1 | **领取** |
| 535082 | c-button-reward | +10幸运币（每日次数） | 1 / 1 | **领取** |
| 535678 | c-button-reward | 积分名次奖励 | 1 / 1 | **12/18 起领取** |
| 535083 | c-button-lottery | 幸运转盘1次 | 9999 / 9999 | 按余额逐次抽 |
| 535748 | c-button-lottery | 幸运转盘10次 | 9999 / 9999 | 不抽（余额保护） |
| 535364 | c-button-task | 报名（`forceRole=true`） | 1 / 1 | 排除 |
| 535172 | c-button-task | 更新积分 | 千万 / 千万 | 排除 |
| 535366 | c-text-dynamic | 排行榜剩余量显示 | 千万 / 千万 | 排除 |

### 其他查询 flow 实调（只读）

| flow | 返回 | 用途 |
| --- | --- | --- |
| 535086 | `{"ret":0,"balance":0}`（外层 `data` 为 JSON 字符串） | 幸运币余额 → `balance // 10` = 可抽奖次数 |
| 535366 | `{"ret":40006,"msg":"可转换次数不足"}` | 抽奖次数查询（未达条件），不用于取余额 |
| 535165 | `{"ret":0,"myself":{"rank":-1,"score":-1},"list":[...],"myRank":-1,"myScore":-1}` | 排行榜；当前账号未报名 |
| 535172 | `{"ret":40006,"msg":"请绑定角色后再来"}` | 更新积分任务；当前账号未绑定角色 |

### 双层成功码（重要）

外层 `ret=0` 只是**网关成功**，业务结果在内层 `data`（JSON 字符串）的 `ret`：

- `data.ret=0`：业务成功；
- `data.ret=1` + `msg="已领取过"`：已领取，按「跳过」而非「成功」处理。

通用 HTTP 引擎的 `ok_field` 只支持响应顶层字段，会把 `data.ret=1` 误判为成功。本次为引擎补充了**点号路径 + JSON 字符串自动解析**（`_field_value`/`_maybe_json`），配置用 `ok_field: "data.ret"`、`code_field: "data.ret"`；`_error_message` 也会从内层 `data` 兜底取 `msg`，使 `expect_done` 的 done token 命中「已领取」。无点号字段行为完全不变，既有活动不受影响。

## 状态语义

| 层级/字段 | 含义 | 脚本处理 |
| --- | --- | --- |
| 外层 `ret=0` 且内层 `data.ret=0` | 网关与业务都成功 | 记录领取成功 |
| 内层 `data.ret!=0`，文案命中 `WPE_DONE_WORDS` | 已领取或不可再领 | `expect_done` 转跳过，继续后续 flow |
| `ret` 在 `7000–7999`，或文案含 `tourist mode`/`access token is expired`/`登录态过期` | 登录态缺失/失效 | `ActivityError(LOGIN_INVALID)` |
| 文案含 `操作过于频繁`/`请求过快` | 风控/限频 | `ActivityError(RISK_CONTROL)` |
| 其他非零 `ret` | 业务失败 | `ActivityError(SERVER)` |

## 时间窗来源与精确起止日期

来源：页面「活动规则」弹窗（`c-public-act-rules-dialog` 的 `configurationData.textHtml`）正文明确写：

> 活动时间：2026年11月26日10:00至2026年12月23日23:59。
> 嘉年华专属礼、小助手专属礼、幸运转盘开放时间：11月26日10:00-12月23日23:59。

- **主窗口**：`2026-11-26 10:00:00` ~ `2026-12-23 23:59:59`，写入 `time_windows`；runner/引擎在窗口外直接跳过、不发出业务请求。
- **积分名次子窗口**：`2026-12-18 10:00:00`（epoch `1797559200`，Asia/Shanghai）起，配置里用 `set now_ts = ts()` + `branch when now_ts >= 1797559200` 控制；未到时间只跳过 535678，不影响其他三块。
- 与活动相关的**其他子窗口**（不影响本脚本，仅记录）：
  - 刷图积分统计：2026-11-26 10:00 ~ 2026-12-17 23:59（积分 12/17 锁定）；
  - 道具统一删除：2027-01-07 06:00。

## 角色绑定

- 可领取的 `c-button-reward` 组件 `forceRole=false`：领奖**不强制**绑定活动角色，纯 HTTP 用空 `role` 按活动页默认行为继续即可。
- 抽奖 `needRole=true`，但当前账号未绑定角色（535172 返回 `请绑定角色后再来`）；配置对抽奖错误做 `on_error` 软跳 + `break_codes`，未绑定角色时记详情并提前结束循环，**不影响活动整体成功**。
- 唯一强制角色的 flow 是报名（535364，`forceRole=true`），它不是领奖目标、已排除，因此**无需**在本活动引入 `role_binding`/`optional_role`。

## 实现形态决策

有明确时限（11/26–12/23），按规则**JSON 优先**：

1. 请求 URL、参数、成功码固定，鉴权 `auth: wpe` 有公共插件 → `engine=http` 可表达；
2. 资格列表 `holdList` 用 `json_decode` + `dict_items` 转列表、`foreach` 遍历 → 与赏光杯同构；
3. 领取判据（数字 key、非资格 flow、`total<=1`、`remain>=1`、`giftQualified==1`、非黑名单 flow）用 `set` + `branch` 的 `eq/ne/lte/gte` 组合表达；
4. 时间窗写 `time_windows`，积分名次子窗口用 `ts` + `branch`；
5. 双层成功码通过引擎增强（`ok_field` 点号路径）解决；
6. 整除需求（`balance // 10`）通过表达式白名单新增 `floor_div` 解决（纯计算，无副作用）。

结论：**JSON 配置驱动**，不新增 Python 适配器。引擎侧改动只有通用表达式 `floor_div` 与上一版的嵌套字段判定。

## 生成/修改文件

| 文件 | 变更 |
| --- | --- |
| `src/app/activities/definitions/xinyue_carnival.json` | 活动配置：三块玩法（每日幸运币、逐次抽奖、积分名次）+ 专属礼遍历 + 黑名单 + 双层时间窗 |
| `src/app/activities/expressions.py` | 表达式白名单新增 `floor_div` |
| `tests/test_xinyue_carnival.py` | 新增 14 项测试（三块玩法、余额边界、角色错误、时间窗边界、登录态等） |
| `docs/activity-generation/xinyue_carnival.md` | 本文档 |

## 测试与实调结果

- 单元测试：14 项（心悦嘉年华）全绿；全量测试、ruff、mypy 以提交前质量门为准。
- 只读实调：资格 flow 534981、余额 535086、排行榜 535165、任务 535172 均已实调，数据结构与判据一致。
- **未做真实领取/抽奖**：带副作用 flow（535013/535081/535082/535678/535083）不在生成阶段实调，留待集中真实账号测试。

## 限制与下一步

- 当前账号幸运币余额 0、未绑定角色，抽奖会因角色错误软跳；需先在活动页绑定角色并领取/积累幸运币后验证真实抽奖。
- 抽奖只走「抽奖1次」（535083），「抽奖10次」（535748）不自动触发，避免一次性消耗过多幸运币。
- 排行榜奖励依赖游戏行为产生的排名；脚本只在 12/18 后按 `holdList` 资格尝试领取，无法产生积分。
- 黑名单是按当前 21 个组件静态分析得出；活动若中途新增礼包组件，其 flow 会落到 `holdList` 且满足 `total=1`，自动被领取（期望行为）；若新增的是「total=1 的抽奖/任务」则需更新黑名单。

## 手写脚本要点

1. `activity_id=31548`、`biz_id=tgclub`、`flow=1`、`gid=1`，网关 `bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex`。
2. 先请求 `flow_id=534981`，从 `data`（JSON 字符串）取 `holdList`。
3. 专属礼：`total=1 && remain>=1 && giftQualified==1` 且不在黑名单（535364/535172/535083/535748/535366/535165/535086/535081/535082/535678）的数字 flow。
4. 每日抽奖次数：535081/535082「+10幸运币」，各领 1 次。
5. 抽奖：查 flow 535086 得 `balance`，`draw_times = balance // 10`，循环请求 flow 535083（每次消耗 10 币）。
6. 积分名次：535678，仅当 `now_ts >= 1797559200`（12/18 10:00 CST）且 `holdList` 中 remain>=1 时领取。
7. 鉴权：`xy_openid`/`xy_token` → `T-ACCOUNT-TYPE=qc`、`T-APPID=1101958653`；否则 QQ uin/skey → `T-ACCOUNT-TYPE=qq`、`T-APPID=""`。`appid校验不通过` 才换旧 appid `101478665`。
8. **必须判内层 `data.ret`**：外层 `ret=0` 不代表业务成功；`data.ret!=0` 且文案含「已领取」按跳过处理。
9. 主窗口 2026-11-26 10:00 ~ 2026-12-23 23:59；积分名次 12/18 10:00 起，窗口外不发请求。
10. **领奖必须带角色**：`role.game_open_id` 用 `qq_plain()`（去字母前缀和前导 0，如 `o0903467977` → `903467977`）；其余字段 `area_id/plat_id/partition_id` 为 2/搭区 service_id，`partition_name`/`role_name` 用 base64，`device=pc`、`flag=0`。角色由道聚城 `RoleBindingService.resolve_role()` 解析（JSON 顶层设 `optional_role: true`）。

## 真实领取失败排查（40006）

用户实测 `领取专属礼-flow:535013失败: 礼包领取失败，请稍后重试 [data.ret=40006]`，两名排查方向都被实调排除/确认：

| 假设 | 实调结果 | 结论 |
| --- | --- | --- |
| 心悦票据不对 | 脚本实际用的 `xy_openid/xy_token` 与手调一致，查询/领奖行为相同 | 排除 |
| 未绑定角色 | 道聚城有角色（东北一区 Kylo一LS / 48100914 / service_id 13） | 账号有角色，但请求未携带 |
| `role={}` 缺角色 | 空 role →「礼包领取失败，请稍后重试」；带 role 但 `game_open_id` 用 `o0903467977.lstrip("oOdD")`=`0903467977`（前导 0）→ 仍 40006 | 前导 0 导致角色匹配失败 |
| `role.game_open_id` 用 `qq_plain()`=`903467977` | 535013 领取成功：`package_id=9089013`「心悦福利小助手专属礼包」，AMS serial 正常 | **根因确认** |

最终修复（v1.32.1）：

1. JSON 顶层 `optional_role: true`，通过 `set` 步骤构造 `xy_area_id`/`xy_partition_id`/`xy_partition_name`(base64)/`xy_role_id`/`xy_role_name`(base64)，4 个 WPE 请求的 `body.role` 改为结构化对象；`game_open_id` 用引擎已有的 `{qq_plain}` 变量。
2. 所有领奖/抽奖 op 加 `on_error` 软跳规则（`40006`/`请稍后重试`/`请绑定角色`），单项失败不再中断整批，后续每日幸运币、余额查询、抽奖继续执行；WPE 写操作 `delay` 从 0.3s 提到 2.0s（对齐赏光杯节流经验）。
3. 引擎改进：`foreach`/`repeat` 的子步骤原本 `on_step=None`，跳过/失败完全不发 UI 事件，父步骤以 success 收尾覆盖细节。新增 `_child_step_forwarder()`，只把子步骤的 `skipped`/`failed` 冒泡成独立行，`success` 仍聚合到父步骤避免刷屏。现在步骤列表能直接看到「领取专属礼-flow:535013 / skipped / 40006 业务条件不满足」。
4. 字段渲染为字符串（`area_id:"13"`）实测服务端接受，`plat_id`/`flag` 写 `"2"`/`"0"` 即可，无需额外表达式。

## UI 步骤日志去噪（v1.32.2）

用户反馈执行日志「太杂」，20+ 行里绝大部分是内部过程，真正的领取结果被淹没。根因与处理：

| 噪音来源 | 现象 | 处理（配置引擎 `configured_ide.py`） |
| --- | --- | --- |
| `set` 步骤硬编码发「变量已更新」 | 构造角色/解析资格/设置 flow 等 8+ 行 | `_user_visible()` 判定 `set` 不投递 UI 事件；值仍写入 `variables` |
| `branch` 用 `details[-1]` 当自身 detail | 40006 失败文案错位挂到「检查登录态」下，且重复显示两遍 | 改用分支自己的显式 `detail`；`details` 摘要保持不动（RunRecord/测试依赖） |
| `branch` 把「条件成立/不成立」塞进 details | foreach 里每元素判断一次，几十条拼成一行 | 纯判断分支不占 UI 行；`_condense_ui_detail()` 过滤判断词、去重 |
| `foreach`/`repeat` 全量拼接 details | 内部判断 + 成功 + 失败塞进父步骤 | 只聚合实质结果；已冒泡的 skipped/failed 记入 `forwarded` 并从父聚合剔除，避免同一失败显示两遍 |

改后日志从 20+ 行降到 7 行，例如：

```
✅ 查询活动资格
⏭ 领取专属礼-flow:535013  · 领取失败（40006：今日已领或角色未匹配），已跳过该项
✅ 领取每日抽奖次数（+10幸运币）535081  · 535081 每日幸运币领取成功（+10币=1次抽奖）
✅ 领取每日抽奖次数（+10幸运币）535082  · 535082 每日幸运币领取成功（+10币=1次抽奖）
✅ 领取积分名次奖励  · 12/18 10:00 起开放，未到时间或无资格，跳过
✅ 查询幸运币余额
✅ 按幸运币余额逐次抽奖  · 幸运转盘抽奖-1 已完成；幸运转盘抽奖-2 已完成
```

`on_error` 文案同时从「业务条件不满足（40006：礼包领取失败/限频/角色不匹配）」改为白话「领取失败（40006：今日已领或角色未匹配），已跳过该项」——保留错误码便于排查和测试断言，但用户一眼能看懂结论。

**约定**：后续配置活动写 `detail` 时，只有「用户需要知道的结论」才写进去；纯过程说明交给 `label` 或省略，因为 `set`/无 `detail` 的 `branch` 现在不会出现在 UI 日志里。

### v1.32.3 补充：去噪不能吞掉「领取任务」

v1.32.2 把无 `detail` 的 `branch` 和空结果循环一律静默，结果礼包全部已领完时，用户只看到「查询活动资格」一行，以为活动没跑。修复规则：用**子树是否含 `op`/`query`** 区分「领取任务」与「内部判断」——

- 领取型分支（`then` 子树含 op）未命中、且不在循环内 → 显示一行 `skipped`「已领取或条件不满足，跳过」。
- 领取型循环（`steps` 子树含 op）本次无动作 → 显示一行「无可领取项（已领取或条件不满足）」；可用 `empty_detail` 定制（抽奖用「幸运币不足 10，本次未抽奖」）。
- 纯判断步骤（`set`、只含 set 的分支/循环）继续静默；循环内的判断分支不单独冒泡，由父循环聚合。

这样「全部已领」和「有可领」两种场景都稳定在 7 行：既不丢任务，也不回到几十行判断噪音。
