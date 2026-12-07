# 活动生成记录：卡赞预约里程碑（kazan_milestone）

本文记录从活动链接到可运行脚本的完整逆向与生成过程，可在不看聊天记录的情况下复现。生成工具为项目级 skill `.workbuddy/skills/dnf-activity-generator/`。

## 1. 原始输入

- 链接：`https://kazan.qq.com/act/a20251210milestone/`
- 页面标题：《地下城与勇士：卡赞》预约里程碑（`siteType: a20251210milestone`）
- 目标平台：**独立 H5 官网 + 卡赞自研后台 API**（非 dzhu / 道聚城 / 心悦 WPE）
- 生成脚本：`src/app/activities/builtin/kazan_milestone.py`，活动 code `kazan_milestone`

## 2. 页面形态与 bundle 清单

这是**传统静态页面**（jQuery + Milo），不是 SPA。抓取脚本 `fetch_activity_bundle.py` 得到的资源：

| 资源 | 说明 |
| --- | --- |
| `index` | 主 HTML，里程碑档位按钮直接写在 DOM（level1..6 端游、level11..16 手游） |
| `index.js` | Swiper 切屏、弹窗、缩放，无业务逻辑 |
| `fx_act_helper.js` | **核心请求封装**：`requestFxApi` / `loginFxServer` / `checkLogin` |
| `index_order.js`（1415 行） | **业务实现**：预约、里程碑查询、绑定角色、领奖、邀请、地址 |
| `milo.min.js` | 腾讯 Milo 登录 SDK，按域名自动选 QQ Connect appid |
| `dnf_server_select_utf8.js` / `mdnf_server_select_utf8.js` | 端游/手游区服列表 |

关键点：`fx_act_helper.js` 里两个 API 前缀写死：

```js
var fxApiBaseUrl = 'https://kazan-api.qq.com/kazan-act/official-web';
var fxApiActBaseUrl = 'https://kazan-api.qq.com/kazan-act/a202602milestone';
```

注意 URL 目录是 `a20251210milestone`，但**业务 activityId 是 `a202602milestone`**（两者不同，别混用）。

**Milo appid 的坎**：`milo.min.js` 里没有 kazan 专属配置，`Milo.get('appid')` 由登录时写入的 cookie 决定。实调发现只有 `appid=1101958653`（道聚城签发）能换到 token，`1101070898` / `101477677` / `101478665` 等全部返回「登录态无效」。这与项目既有「道聚城票据复用」体系一致。

## 3. 鉴权链路

两段式，与其他活动都不同：

1. `POST https://kazan-api.qq.com/kazan-act/official-web/api/login`
   - 表单参数：`appid=1101958653`、`openid`、`access_token`、`acctype=qc`、`adtag`、`activityId=a202602milestone`
   - 成功返回 `{"code":0, "data":{"token": "eyJhbGci..."}}`，token 是 JWT 串（约 471 字符）
2. 所有业务接口走 `a202602milestone` 前缀，头部带 `x-auth-token: <token>`

### 实测结果（用账号已保存的 `xy_openid` / `xy_token`）

| appid 候选 | 结果 |
| --- | --- |
| `1101958653` | `code:0`，拿到 token ✅ |
| `1101070898` / `101477677` / `101484782` / `1105198412` / `101478665` | `code:401 登录态无效` |
| 空 / QQ 主态 uin+skey 直接塞 openid/token | `code:-1 参数错误` |

结论：**只认道聚城 QQ 互联票据**（appid 1101958653）。脚本里 `_credentials()` 优先读 `xy_openid/xy_token`，回退 `ctx.openid/ctx.access_token`。

## 4. 接口表

所有业务接口 base = `https://kazan-api.qq.com/kazan-act/a202602milestone`，需 `x-auth-token`。

| 路径 | method | 参数 | 返回要点 |
| --- | --- | --- | --- |
| `/api/login`（official-web） | POST | appid/openid/access_token/acctype/adtag/activityId | `data.token` |
| `/api/user/getStatus` | GET | — | `data.isReserved`（是否预约）、`isWegmaeReserved`、`acctype`、`currentTime` |
| `/api/milestone/userList` | GET | — | `data.progress`、`data.milestoneList`、`data.mdnfMiletoneList` |
| `/api/role/getBindedRole` | GET | — | `data.roleId`（端游绑定角色，未绑定为 `null`） |
| `/api/role/getMDNFBindedRole` | GET | — | `data.roleId`（手游绑定角色，未绑定为 `null`） |
| `/api/gift/claimGift` | POST | `milestoneId`（如 `level1` / `level11`） | `code:0` 成功 |

其他接口（预约 `/api/reserve`、短信 `/api/sendReservationCode`、绑定 `/api/role/bind`、`/api/role/bindMDNFRole`、邀请 `/api/invitation/*`、地址 `/api/queryAddress`/`/api/commitAddress`、wegame 关注）不在自动化范围：要么需手机短信，要么需手动选区服角色，脚本只做**状态查询 + 领奖**。

### 里程碑返回结构（实调 `userList`）

```json
{
  "code": 0,
  "data": {
    "progress": "1.00",
    "milestoneList": [
      {"milestoneId": "level1", "milestoneName": "预约里程碑目标50W",
       "receiveable": true, "isMilestoneComplete": true, "claimed": false,
       "dnfGift": [{"giftName": "宠物饲料礼袋（20个）", "giftId": 8938640, ...}],
       "kazan": [{"giftName": "装备-幸运罐子", ...}]}
    ],
    "mdnfMiletoneList": [
      {"milestoneId": "level11", "receiveable": true, "claimed": false,
       "mdnfGift": [{"giftName": "宠物营养小吃礼盒（账号绑定）", ...}]}
    ]
  }
}
```

- 端游档 `level1..level6`，手游档 `level11..level16`，各 6 档；`progress` 是全网预约进度（百万为单位）。
- 领奖判据与前端 `showMilestone()` 一致：`receiveable && !claimed`。前端忽略 `isMilestoneComplete`，脚本也只认 `receiveable`，避免缺字段误判。
- 当前账号实调：12 档全部 `receiveable=true`（全网预约量已达标）；端游角色已绑定，手游未绑定。v1.12.0 前手游 6 档会跳过，端游 6 档在补上节流后已全部领取到账。

### 角色绑定实测（v1.12.0 补充）

最初以为角色绑定必须手动，实测后发现**端游角色可以自动绑定**：

| 项 | 卡赞活动 | 道聚城 `RoleBindingService.resolve_role()` | 对应 |
| --- | --- | --- | --- |
| 区服 | `getBindedRole.data.area = "13"` | `service_id = "13"` | ✅ 相同（注意不是 `area_id=32`） |
| 角色 | `getBindedRole.data.roleId = "48100914"` | `role_id = "48100914"` | ✅ 相同 |

卡赞 `/api/role/list?area=13` 返回的角色列表也用同一套 ID。因此自动绑定路径为：
`getBindedRole` 未绑定 → `resolve_role()` 拿道聚城角色 → `/api/role/list?area=service_id` 确认角色在列表 → `POST /api/role/bind {roleId, area}`。用无效 roleId 探测确认接口返回 `code:-1 角色不存在` 且不改动已绑定角色（探测安全）。

手游 `/api/role/mdnfRoleList` 无可靠数据源（道聚城只解析端游角色），仍保留手动绑定提示。

## 5. 状态语义与错误分类

| 场景 | 判据 | 脚本行为 |
| --- | --- | --- |
| 未配置票据 | 无 `xy_openid/xy_token` 且无 `openid/access_token` | `ActivityResult.skip` |
| 登录失败 | login `code!=0`，含「登录态无效/未登录/token expired」 | 抛 `ActivityError(LOGIN_INVALID)` |
| 未预约 | `getStatus.data.isReserved=false` | skip（不自动预约，需短信） |
| 已领取 | `claimed=true` 或领奖返回含「已领取/领取过/已达上限」 | skip |
| 未达成 | `receiveable=false` | skip |
| 未绑定端游角色 | `getBindedRole` 无 roleId | 用道聚城角色自动绑定（见上）；失败才 skip |
| 未绑定手游角色 | `getMDNFBindedRole` 无 roleId | 该组全套 skip 并提示手动绑定 |
| 请求过于频繁 | `code=-1` + 文案含「请求过于频繁/稍后重试」 | 退避重试（2/4/8s，最多 3 次），仍失败抛 `RISK_CONTROL` |
| 领奖失败 | `claimGift code!=0` 且非上述 | 抛 `ActivityError(SERVER)` |

限频是业务码（HTTP 200 + `code=-1`），HttpClient 层不会自动重试，需在活动层处理。实测连续 5 次领奖：第 1 次成功、第 2-4 次限频、约 1-2 秒后恢复，因此「每次领取间隔 1.5s + 限频指数退避」即可稳定通过。

无效 milestoneId 实调返回 `code:-1 里程碑不存在`，用于确认错误格式；有效档位的真实领取见第 8 节端到端验证。

## 6. 实现形态决策

选 **Python 适配器**，理由：
- 需两段式鉴权（票据换 JWT）+ 自定义头部，JSON 配置驱动不支持；
- 动态列表（两组里程碑）、逐档状态判断、角色绑定前置分支；
- 需复用项目既有凭证体系（`xy_openid/xy_token`）与失败语义（`ErrorKind`）。

骨架按 `assets/activity_template.py` 生成，常量集中为模块级常量，进度用 `emit()` 上报。

## 7. 生成文件清单

- `src/app/activities/kazan_common.py`：**卡赞后台公共模块**（v1.12.0 抽出）——登录换 token、`x-auth-token` 请求、端游角色自动绑定、写接口节流/限频退避、错误分类。**后续卡赞后台活动复用此模块，不要各写一份。**
- `src/app/activities/builtin/kazan_milestone.py`：活动适配器，`@register` 自动注册，只保留活动特有的业务步骤
- `src/app/activities/builtin/__init__.py`：加入 `kazan_milestone` 导入
- `tests/test_kazan_milestone.py`：12 项 FakeHttp 测试（含自动绑定、限频重试）
- 本文 + README / 架构文档 / CLI 参考索引更新

## 8. 测试与验证

FakeHttp 覆盖：12 档全领、已领/未达成/未绑角色跳过、缺凭证 skip、未预约 skip、登录失效、已领取文案、服务端失败、**端游角色自动绑定**（含区服确认、角色不在列表跳过）、**限频退避后成功**、**持续限频抛 RISK_CONTROL**。

- `uv run pytest`：**474 passed**（v1.11.0 为 469，+5）
- `uv run ruff check .`：全绿
- `uv run mypy src`：86 个源文件全绿
- `uv run python -m app.cli activities`：`kazan_milestone 卡赞预约里程碑 可用`

**实调验证**：
- 只读：登录换 token、`getStatus`、`userList`、两个角色查询、角色列表、无效 ID 领奖/绑定错误语义。
- 端到端真实领取（v1.12.0）：用户首次运行 level1 成功、level2 触发「请求过于频繁」。修复后重跑，端游 level2-6 **一次连续领取 5 项全部成功**（1.5s 间隔），只读复查 level1-6 全部 `claimed=true`，到账确认。手游因未绑角色按预期跳过 6 项。

## 9. 限制与下一步

- **端游角色自动绑定**（v1.12.0）：复用道聚城角色，仅在卡赞 `/api/role/list` 确认角色存在后才绑定，避免绑错；道聚城未绑角色时不猜、直接跳过。
- **手游角色仍需手动**：手游 `/api/role/mdnfRoleList` 无可靠数据源（道聚城只解析端游），未绑时跳过并提示在活动页手动绑定。
- **预约必须手动**：需手机号 + 短信验证码，脚本不碰。
- token 是 JWT，服务端签发；脚本每次执行现换，不做本地缓存。
- 若某天 `appid=1101958653` 失效，需重新抓 `milo.min.js` / 登录链路确认新的互联 appid。

## 10. 手写脚本要点（不用 skill 时）

1. 抓 `index` + `fx_act_helper.js` + `index_order.js`，确认两个 API 前缀与 `activityId=a202602milestone`。
2. 实测 `/api/login` 的 appid（只有 1101958653 通过），用 `xy_openid/xy_token` 换 token。
3. `getStatus` 判 `isReserved`，`userList` 拿两组里程碑，`getBindedRole`/`getMDNFBindedRole` 判角色。
4. 端游未绑角色时用 `resolve_role()` 拿道聚城角色，经 `/api/role/list` 确认后 `/api/role/bind` 自动绑定。
5. 对 `receiveable && !claimed && 已绑角色` 的档位 `POST /api/gift/claimGift {milestoneId}`，头部带 `x-auth-token`；**每次领取间隔 1.5s，遇「请求过于频繁」按 2/4/8s 退避重试**。
6. 鉴权/绑定/节流/错误分类直接复用 `app.activities.kazan_common`，不要复制。
7. 按项目约定写测试（FakeHttp）与 `ErrorKind` 分类，注册到 `builtin/__init__.py`。
