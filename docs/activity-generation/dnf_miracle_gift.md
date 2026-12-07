# gbot「DNF神迹冒险家专属见面礼」活动生成记录

## 1. 原始输入

- 用户链接：`https://act.gbot.qq.com/gbot/act/a28ce67a73a8847e6ac715be7ae1b1a74/index.html`
- 页面标题：`DNF神迹冒险家专属见面礼`
- 平台：gbot / Ceiba 活动搭建平台（不是 dzhu 助手 App 内页，也不是道聚城或心悦官网）
- 活动标识：`activity_id=30404`、`biz_id=ast=gbot`、`act_id=30404`、`gid=1`、`game_code=dnf`
- 页面环境：`CEIBA_API_HOST = "https://bgw.xinyue.qq.com"`、`CEIBA_ENV = "prod"`

## 2. 前端资源清单

用 `.workbuddy/skills/dnf-activity-generator/scripts/fetch_activity_bundle.py` 抓取：

| 文件 | 说明 |
|---|---|
| `index.html` | SPA 入口，只有脚本引用与 CEIBA 环境常量 |
| `app.58395aac.js` | 业务入口，内含活动配置 JSON（模块 `35575`）与 AntiLeak 逻辑 |
| `chunk-vendors.8a0b349e.js` | Vue/Ceiba SDK，包含 `flowRequest()` 与请求实例拦截器 |
| `index.min.js`、`midas.js`、`midasProxy.js` | 支付/SDK 依赖，本活动未使用 |
| `purify.min.js`、`aegis.min.js`、`TGMobileShare.min.js` | 富文本净化、监控、分享 |
| `gameCommunityJsSdk-1.0.js`、`libpag.min.js`、`msdkJsAdapter.js` | 社区/PAG/MSDK 适配，本活动未使用 |
| `chunk-vendors.8a0b349e.js` | 1.57 MB，含 `flowRequest` 与 axios 实例 |

活动配置由 `app.58395aac.js` 中 `35575` 模块的 `JSON.parse('...')` 给出，可提取为完整 JSON；文本里有双重转义反斜杠，解析前需把 `\\` 归一为 `\`。

## 3. 业务接口还原

### 3.1 统一入口

所有业务动作（资格查询、领奖、绑定账号、状态查询）都走同一个网关：

```
POST https://bgw.xinyue.qq.com/amp2.WPESrv/WPEIndex?flowId=<flowId>&actId=30404
Content-Type: application/json
```

请求体公共结构：

```json
{
  "biz_id": "gbot",
  "act_id": 30404,
  "flow_id": 506314,
  "gid": "1",
  "role": {},
  "data": "{\"ceiba_plat_id\":\"android\",\"gid\":\"1\",\"c_bind_club_id\":\"\",\"user_attach\":\"...\",\"c_frontend_context\":\"...\"}"
}
```

`data` 在 JS 里是对象，发送前 `JSON.stringify` 成字符串；`g.data` 最终也会被 `JSON.stringify` 一次。项目实现把这两层都按 H5 原样拼好。

### 3.2 鉴权头

`chunk-vendors.8a0b349e.js` 的请求实例注入：

| Header | 取值 |
|---|---|
| `T-MODE` | `true` |
| `X-Request-Source` | `ceiba` |
| `T-DEVICE-TYPE` | H5 取设备类型，脚本固定 `pc` |
| `x-request-id` | 随机字符串 |
| `T-ACCOUNT-TYPE` / `T-APPID` / `T-OPENID` / `T-ACCESS-TOKEN` | 优先 QC/心悦票据；无 `acctype` cookie 时用 `uin`/`skey` |

实测两种凭证都能通过资格查询：

- `xy_openid` + `xy_token`，`T-APPID=1101958653`、`T-ACCOUNT-TYPE=qc` → `ret=0`
- `uin` + `skey`，`T-OPENID` 用 `qq_plain()` 去 `o` 与前导 0、`T-ACCOUNT-TYPE=qq` → `ret=0`
- 历史心悦 appid `101478665` 会返回 `ret=7001 appid校验不通过`，不要使用

无签名参数，不需要 `sig` / `tghappid`。

### 3.3 flowId 清单

| flowId | 来源组件 | 语义 | 是否领取动作 |
|---:|---|---|---|
| `506314` | `canvasConfig.quaFlowId` | 资格查询，返回 `holdList` | 否 |
| `506461` | `c-button-reward` 领奖按钮 Ay9yf | 见面礼 A | **是** |
| `506464` | `c-button-reward` 领奖按钮 gVijB | 见面礼 B | **是** |
| `506645` | 多状态容器子槽位 0 的 `c-button-reward` | 抽奖礼包 A | **是** |
| `506646` | 多状态容器子槽位 1 的 `c-button-reward` | 抽奖礼包 B | **是** |
| `506469` | `c-text-dynamic` 剩余量 zKARH | 返回 `balance` | 否 |
| `507298` | `c-text-dynamic` 剩余量 yaOYc | 返回 `totalLeft` / `total` | 否 |
| `507299` | `c-text-dynamic` 剩余量 Q-YMX | 返回 `totalLeft` / `total` | 否 |
| `506515` | 多状态容器规则 | 返回 `useNum` | 否 |
| `506517` | 多状态容器规则 | 返回 `match` | 否 |
| `506518` | 多状态容器规则 | 返回 `miracle` | 否 |
| `507389` | `c-popup-bindqq` | 绑定 QQ/微信账号 | 是，但本脚本不调用 |
| `507390` | `c-popup-bindqq` | 查询绑定状态 | 否 |

四个领奖按钮的 `forbiddenRequireRole=false`、`forbiddenRequireBindRole=false`，因此不强制绑定角色；脚本发送空 `role`。

### 3.4 响应与状态语义

外层响应示例（资格查询）：

```json
{
  "ret": 0,
  "msg": "",
  "data": "{\"ret\":0,\"holdList\":{\"506461\":{\"giftQualified\":1,\"remain\":1,\"total\":1}}}",
  "serialId": "ceiba-gbot-30404-506314-..."
}
```

- 外层 `ret=0` 表示网关调用成功；`ret` 在 7000–7999 或 msg 含 `access token is expired` / `无效的登录态` 视为登录态失效。
- `data` 是 JSON 字符串，必须再解析一次；内层 `ret=0` 才是业务成功。
- `holdList[flowId].giftQualified=1` 表示有资格，`remain>0` 表示还有可领次数；`remain<=0` 视为已领取。
- 领奖接口内层 `ret!=0` 且 msg 含 `已领取`/`已发放`/`已达上限` 等 WPE 通用文案时按跳过处理，否则按服务端失败抛错。
- 页面 `c-button-reward` 的源码判据也是 `c.ret || c.data.ret` 才算失败，与脚本一致。

### 3.5 只读实调结果

用账号 #1 已保存的票据做了只读探测（未调用任何领奖 flow）：

| flow | 返回 |
|---:|---|
| `506314` | `holdList`: 506461/506464 各 `remain=1, total=1`；506645/506646 各 `remain=5, total=5`；四项 `giftQualified=1` |
| `506469` | `balance=0` |
| `507298` | `dayLeft=-1, weekLeft=-1, monthLeft=-1, totalLeft=2998, total=2` |
| `507299` | `dayLeft=-1, weekLeft=-1, monthLeft=-1, totalLeft=5997, total=3` |
| `506515` | `useNum=0` |
| `506517` | `match=0` |
| `506518` | `miracle=1` |
| `507390` | `bingingStatus=0, account=""`（未绑定账号） |

这些数值会随账号与活动状态变化，仅用于确认字段语义。多状态容器规则是 `useNum>0` 且 `match=1` 且 `miracle=0` 时显示第二状态，因此 506645/506646 两个按钮可能只在抽奖达成后出现；脚本仍按 `holdList` 资格尝试，由服务端最终判定。

## 4. 实现形态决策

选择 **Python 适配器**，而不是 JSON 配置驱动：

- 资格接口返回动态 `holdList`，四个礼包的 `giftQualified`/`remain` 需要逐个判断；
- 需要兼容两种鉴权来源（心悦/道聚城票据、QQ uin/skey）；
- `data` 有两层 JSON 序列化，且内层 `ret` 与 WPE 通用“已领取”文案需要特殊处理；
- 后续若补上绑定 QQ 或抽奖状态分支，Python 更容易扩展。

## 5. 生成的脚本与测试

| 文件 | 用途 |
|---|---|
| `src/app/activities/builtin/dnf_miracle_gift.py` | 活动 `dnf_miracle_gift`，注册到 registry |
| `tests/test_dnf_miracle_gift.py` | 7 项 FakeHttp 测试 |
| `src/app/activities/builtin/__init__.py` | 导入新活动，保证自动注册 |

测试覆盖：四项全领取、已领取/未达成跳过、资格查询登录态失效、缺凭证跳过、领取服务端失败、已领取文案跳过、QQ skey 回退头。

## 6. 验证结果

- `uv run pytest -q tests/test_dnf_miracle_gift.py`：**7 passed**
- `uv run ruff check .`：全绿
- `uv run mypy src`：strict，84 个源文件全绿
- `uv run python -m app.cli activities`：`dnf_miracle_gift  神迹冒险家见面礼  可用`

四个领奖 flow **没有用真实凭证调用**，因此实际到账结果未验证。只读接口已实测可用，文档中的字段语义来自真实响应。

## 7. 使用方式

```bash
# 查看活动是否可用
uv run python -m app.cli activities | grep dnf_miracle_gift

# 启用并执行
uv run python -m app.cli activity-enable --account <id> --activity dnf_miracle_gift
uv run python -m app.cli run --account <id> --activity dnf_miracle_gift
```

若 `xy_openid/xy_token` 缺失，脚本会回退到 QQ 主态 `uin/skey`；两者都没有时跳过并提示重新登录。

## 8. 手写脚本要点

1. 从页面 HTML 拿 `CEIBA_API_HOST` 与 `CEIBA_ENV`，确定生产/测试网关。
2. 在 `app.<hash>.js` 搜 `activity_id`，解析模块里的活动配置 JSON；注意双重转义。
3. 在 `chunk-vendors.*.js` 搜 `async flowRequest`，确认统一入口是 `/amp2.WPESrv/WPEIndex`，并抄下请求头注入逻辑。
4. 列出所有 `flowID` / `quaFlowId` / `flowIdList` / `bindFlowID` / `checkFlowID`，先用无效参数或只读 flow 探测返回结构。
5. 领奖 flow 不要实调；用 `holdList` 的资格与剩余次数决定是否调用，调用后检查外层与内层 `ret`。
6. 鉴权字段不要写死账号；优先复用 `ctx.credentials` 与 `ctx.skey`。

## 9. 限制与下一步

- 未验证四个领奖 flow 的真实成功文案与礼包内容；首次真实执行建议观察一次运行详情。
- 活动若下线，`holdList` 会为空或接口返回 `ret!=0`，脚本会明确报错而不是静默成功。
- 若后续页面新增 `flowID`，在 `GIFT_FLOWS` / `GIFT_LABELS` 增加即可；资格查询与领奖请求结构不变。
- `c-popup-bindqq` 的绑定 flow 507389/507390 暂未接入；如果服务端开始要求绑定 QQ，再增加绑定前置步骤。
