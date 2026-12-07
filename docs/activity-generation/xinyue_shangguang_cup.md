# 心悦赏光杯活动生成记录

## 原始链接与边界

- 原始 URL：`https://act.xinyue.qq.com/tgclub/act/a7877647d51d64ca89201267262319f7c/index.html?closeTgclubTopBar=1`
- 页面标题：`DNF心悦赏光杯`；活动名：`PC-DNF心悦赏光杯神装PK场赛事12.4`
- 平台：心悦 tgclub / Ceiba 条件机；`activity_id=31743`、`biz_id=tgclub`、`flow=1`、`gid=1`
- 活动窗口（`configurationData` 文案）：2026-12-04 00:00 至 2026-12-25 23:59
- 本次目标：只做**可脚本化的领取流程**，即把资格 flow 返回的 `holdList` 中可领礼包逐项领取。
- 明确不做：报名参赛、PK 胜负、赛事签到条件达成、现金提现/微信绑定、邀请好友行为、排行榜数据维护。规则里这些依赖真实游戏行为、人工审核或微信绑定，静态页面没有对应的可脚本动作。

## 抓取与静态分析材料

机械抓取：

```bash
uv run python .workbuddy/skills/dnf-activity-generator/scripts/fetch_activity_bundle.py \
  'https://act.xinyue.qq.com/tgclub/act/a7877647d51d64ca89201267262319f7c/index.html?closeTgclubTopBar=1' \
  --out .codebuddy/dev-docs/tgclub_analysis
```

落盘文件（`.codebuddy/` 仅本地，不提交）：

| 文件 | 说明 |
| --- | --- |
| `index.html` | 页面骨架，含 `window.CEIBA_API_HOST="https://bgw.xinyue.qq.com"`、`CEIBA_ENV=prod`、`CEIBA_ACT_VERSION=550574` |
| `app.34ef53ab.js` | 应用入口，webpack 模块 `35575` 内嵌完整活动 JSON 配置 |
| `chunk-vendors.77bcb3f0.js` | Ceiba SDK、WPE 请求封装、登录态头注入、组件实现 |
| `act_config.json` | 从模块 `35575` 的 `JSON.parse('...')` 解析出的完整配置（提取产物） |
| `components_summary.txt` | 组件类型/事件/flow 字段汇总（提取产物） |
| `flow_request_inspect.txt` | `flowRequest` 请求体构造上下文（提取产物） |
| `app_inspect.txt` / `vendor_inspect.txt` / `vendor_components_inspect.txt` | bundle 关键词上下文（提取产物） |

配置模块原文开头：

```js
35575:function(e){"use strict";e.exports=JSON.parse('{"activity_id":31743,"activity_name":"PC-DNF心悦赏光杯神装PK场赛事12.4",...,"ast":"tgclub","flow":1,...}')}
```

关键配置：

| 字段 | 值 | 含义 |
| --- | --- | --- |
| `activity_id` | `31743` | WPE `act_id` |
| `ast` | `tgclub` | WPE `biz_id` |
| `flow` | `1` | 走 `/amp2.WPESrv/WPEIndex`，不是 `flow=2` 的 `/ceiba.ActivitySrv/Run` |
| `gid` | `1` | 游戏 ID（DNF） |
| `canvasConfig.quaFlowId` | `540244` | 资格查询 flow |
| `pageInfo.canvasConfig.packageFlowId` | 未配置 | 页面没有固定礼包查询 flow |
| `componentConfig` | 62 个组件 | 38 个按钮、10 个文本、7 张图片、2 个弹窗、2 个 tabs、用户区/邀请列表/容器各 1；按钮事件基本都是 `redirectURL`/`display`/`scrollToElement`，没有硬编码领奖 flow |
| `forceRole` | `false` | 角色不是页面强绑定前置，但规则要求报名/参赛以绑定角色为准；脚本能解析道聚城角色时带上，未绑定时按活动页默认行为继续 |

## 接口还原

### 网关与鉴权

HTML 明确设置：

```js
window.CEIBA_API_HOST = "https://bgw.xinyue.qq.com";
window.CEIBA_ENV = "prod";
```

vendor 的请求拦截器实际注入：

| Header | 值/来源 |
| --- | --- |
| `T-MODE` | `true` |
| `T-DEVICE-TYPE` | `pc`（脚本固定；H5 取平台） |
| `X-Request-Source` | `ceiba` |
| `x-request-id` | 21 位随机串（脚本用 uuid hex） |
| `T-ACT-ENV` | `production`（`CEIBA_ENV=prod`） |
| `T-ACCOUNT-TYPE` | `qc` / `qq` |
| `T-APPID` | `1101958653`（道聚城 QQ 互联票据）；历史 `101478665` 仅在 appid 不匹配时回退 |
| `T-OPENID` | `xy_openid`；无 xy 凭证时用 `qq_plain(uin)` |
| `T-ACCESS-TOKEN` | `xy_token`；无 xy 凭证时用 QQ 主态 `skey` |

### 请求

```http
POST https://bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex?flowId=<flowId>&actId=31743
Content-Type: application/json
```

body：

```json
{
  "biz_id": "tgclub",
  "act_id": 31743,
  "flow_id": 540244,
  "gid": "1",
  "role": {},
  "data": "{\"ceiba_plat_id\":\"pc\",\"gid\":\"1\",\"c_bind_club_id\":\"\",\"user_attach\":\"{\\\"nickName\\\":\\\"\\\",\\\"avatar\\\":\\\"\\\",\\\"avatarUrl\\\":\\\"\\\"}\",\"c_frontend_context\":\"{\\\"via\\\":\\\"\\\",\\\"via_source\\\":\\\"\\\"}\",\"cExtData\":{}}"
}
```

vendor 中 `flowRequest` 的关键逻辑：

```js
if (!1 !== a.carryRoleFlag && !0 === state.isRoleReady) g.role = state.roleInfo;
g.gid = `${currentGid}`;
g.data = { ceiba_plat_id: platform, gid, c_bind_club_id, user_attach, c_frontend_context };
if (query.c_invite_code) g.data.cInviteCode = ...;
g.data.cExtData = await $ast.getFlowRequestExtData(...) || {};
g.data = JSON.stringify(g.data);
b = Object.assign({ biz_id: actInfo.ast, act_id: actInfo.activity_id, flow_id }, g);
post(`${path}?flowId=${flowId}&actId=${activityId}`, b);
```

`TGCLUB` 的 `getFlowRequestExtData()` 会从 URL 取 `inviteCode` / `clubid` 组成 `{zhgCode, club_id}`；本次页面无这两个参数，脚本保持 `cExtData: {}`。

### 资格查询 flow 540244

vendor `refreshQua`：

```js
const res = await request.post(
  `/amp2.WPESrv/WPEIndex?flowId=${quaFlowId}&actId=${actId}`,
  { biz_id: ast, act_id: activity_id, flow_id: quaFlowId, role: roleInfo }
);
if (res.ret === 0) {
  const holdList = JSON.parse(res.data).holdList || {};
  Object.keys(holdList).forEach(k => {
    holdList[k].used = holdList[k].total - holdList[k].remain >= 0
      ? holdList[k].total - holdList[k].remain : 0;
  });
}
```

结论：

- `holdList` 的 key 就是**礼包 flow_id**；脚本不硬编码礼包 flow，直接遍历。
- 每项至少含 `total` / `remain`；部分活动还会有 `giftQualified`。脚本判据：`remain > 0` 且（`giftQualified` 缺失或为 1）。
- 外层 `ret=0` 只是网关成功，内层 `data` 里的 `ret` 才是业务成功码（与项目已有 WPE 活动一致）。

### 状态语义

| 层级/字段 | 含义 | 脚本处理 |
| --- | --- | --- |
| 外层 `ret=0` 且内层 `ret=0` | 网关与业务都成功 | 记录领取成功 |
| 外层或内层 `ret` 为 `42001` | 当前用户不在白名单 | `ActivityResult.skip` |
| 外层或内层 `ret` 为 `300011` | 拉不到角色 | `NOT_ELIGIBLE` 跳过 |
| `ret` 在 `7000–7999`，或文案含 `tourist mode` / `access token is expired` / `登录态过期` | 登录态缺失/失效 | `ActivityError(LOGIN_INVALID)` |
| 文案含 `操作过于频繁` / `请求过快` | 风控/限频 | `ActivityError(RISK_CONTROL)` |
| 文案命中 `WPE_DONE_WORDS`（已领取/已达上限等） | 已领取或条件已用完 | 当前 flow 跳过，停止该 flow 的剩余次数 |
| 其他非零 `ret` | 业务失败 | `ActivityError(SERVER)` |

`CODE_NOT_IN_WHITE_LIST=42001` 与 `CODE_NO_ROLE=300011` 来自页面 HTML 的 Aegis 监控配置，并被当作「正常业务分支」排除在错误上报之外，正好对应脚本的跳过语义。

## 实现形态决策

最初因动态 `holdList` 与双鉴权路径选了 Python 适配器。JSON 引擎补齐 `foreach` / `branch` / `set` / WPE 认证插件后，这些能力都可以在配置里表达，因此本活动已迁移为 **JSON 配置驱动**：

1. `holdList` 用 `json_decode` + `dict_items` 转成列表，再由 `foreach` 遍历；
2. `remain` 与 `giftQualified` 用 `set` + `branch` 过滤，`remain` 用 `repeat` 控制重复领取；
3. `auth: wpe` 复用心悦票据/QQ 主态回退与 appid 失败回退；
4. 时间窗写在 JSON 的 `time_windows`；
5. 原 Python 适配器保留作协议参考与历史测试，不再注册，避免同名活动重复。

实现文件：`src/app/activities/definitions/xinyue_shangguang_cup.json`，注册 code `xinyue_shangguang_cup`。

## 测试与实调结果

新增 `tests/test_xinyue_shangguang_cup.py`，11 项测试覆盖：

- 活动注册；
- `holdList` 多 flow、多次领取（`remain=2` 会调用两次）；
- `remain=0` / `giftQualified=0` / 非数字 key 跳过；
- 已领取文案跳过；
- 查询 `7006 tourist mode` 抛 `LOGIN_INVALID`；
- 查询 `42001` 返回 skip；
- 领取服务端失败抛 `SERVER`；
- 限频文案抛 `RISK_CONTROL`；
- 缺凭证跳过且不发请求；
- QQ skey 兜底头（`T-OPENID` 去掉字母前缀与前导 0）；
- `appid校验不通过` 时自动换历史 appid 重试。

只读实调（无登录态，仅探测错误语义）：

```text
POST https://bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex?flowId=540244&actId=31743
→ HTTP 200 {"ret":7006,"msg":"tourist mode","data":{}}

POST https://agw.xinyue.qq.com/amp2.WPESrv/WPEIndex?flowId=540244&actId=31743
→ HTTP 200 {"ret":7006,"msg":"tourist mode","data":{}}
```

按用户要求，本轮**不做手动真实账号测试**：没有调用任何带副作用 flow，也没有使用真实 `xy_openid`/`xy_token` 或 QQ 主态登录态。真实 `holdList` 结构、礼包 flow 列表与成功文案留待集中测试确认。

## 生成/修改文件

| 文件 | 变更 |
| --- | --- |
| `src/app/activities/definitions/xinyue_shangguang_cup.json` | 限时活动改为 JSON 配置驱动 |
| `src/app/activities/builtin/xinyue_shangguang_cup.py` | 原 Python 适配器保留作参考，取消注册 |
| `tests/test_xinyue_shangguang_cup.py` | 保留原协议测试，并新增 JSON 引擎领取测试 |
| `docs/activity-generation/xinyue_shangguang_cup.md` | 本文档 |
| `README.md` | 文档索引、版本号 |
| `docs/architecture.md` | 活动表 |
| `docs/cli-reference.md` | 活动数与凭证说明 |
| `pyproject.toml` / `uv.lock` / `CHANGELOG.md` | 版本 v1.18.0 |

## 限制与下一步

- **未做端到端验证**：需要有效的 `xy_openid`/`xy_token`（或 QQ 主态 uin/skey）才能拿到真实 `holdList`。用户后续集中测试时应先跑一次，看日志中的「资格 N 项，可领取 M 项」是否符合页面显示。
- **角色可选**：`forceRole=false`，脚本能解析道聚城角色时带上；如果后端要求特定角色字段而当前解析结果不足，真实测试时以返回码为准调整 `_role_payload()`。
- **只领资格列表里的礼包**：赛事报名、签到条件、段位任务、邀请、PK 胜负、排行榜、现金提现都不在本脚本范围内。
- **host 选择**：按页面 `CEIBA_API_HOST` 使用 `bgw.xinyue.qq.com`；无登录态探测显示 `agw` 同样返回游客错误，但真实票据行为仍需实测确认。
- **每个 flow 最多领取 50 次**（`MAX_CLAIMS_PER_FLOW`），间隔 0.3 秒，避免异常 `remain` 导致刷接口；若真实活动有更大批量需求，再按实测调整。

## 手写脚本要点

1. `activity_id=31743`、`biz_id=tgclub`、`flow=1`、`gid=1`，网关 `bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex`。
2. 先请求 `flow_id=540244`，从 `data` 里取 `holdList`；key 是 flow_id，value 里看 `remain` / `giftQualified`。
3. 对每个可领 flow 再请求同一个接口，只改 `flow_id` 与 URL 上的 `flowId`，`actId` 保持 31743。
4. 鉴权：`xy_openid`/`xy_token` → `T-ACCOUNT-TYPE=qc`、`T-APPID=1101958653`；否则 QQ uin/skey → `T-ACCOUNT-TYPE=qq`、`T-APPID=""`。`appid校验不通过` 才换旧 appid `101478665`。
5. 别只看外层 `ret`；`data` 是 JSON 字符串，内层 `ret` 与文案同样重要。
6. `42001`/`300011`/已领取文案都算跳过，不要当成失败刷重试。
