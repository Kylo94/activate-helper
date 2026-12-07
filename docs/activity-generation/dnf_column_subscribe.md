# 专栏订阅有礼：从链接到活动脚本的完整记录

本文记录 `dnf_column_subscribe` 活动从一条分享链接到可运行脚本的全过程，用于验证「活动生成器」技能的实际产出，也作为以后手写类似活动的参考。生成流程见项目技能 `dnf-activity-generator`（`.workbuddy/skills/dnf-activity-generator/`）。

## 1. 输入与结论

- 原始链接：`https://dzhu.qq.com/fe/dnf/column-subscribtion/dz_share/dz_5gjp1z9o5igv/?share=1&subGameId=10014&fromSource=3&gameId=1006`
- 页面标题：专栏订阅有礼；路由 `/dz_share/:hash`；`activityId=1049`。
- 业务形态：DNF 助手 App 内的「专栏订阅 + 里程碑领奖」活动。分享页可公开看栏目与任务，订阅/领奖必须在 App 环境（带 `userId`/`token`/`uin`）完成。
- 实现形态：**Python 适配器**，不是 JSON 配置驱动。原因是任务列表动态、需要按 `status` 分流、需要角色绑定、订阅与领奖分属两套接口、还有 HMAC 签名与补发分支。

## 2. 前端资源分析

抓取到的资源（分析脚本保存在 `/tmp/skill_bundle_test`，未入库）：

| 文件 | 大小 | 作用 |
| --- | --- | --- |
| `index` (HTML) | 618 B | Umi 3.5.43 壳，`window.routerBase=/fe/dnf/column-subscribtion/` |
| `umi.5e7b7028.js` | 558,968 B | webpack runtime、React、公共工具、请求拦截器与签名逻辑 |
| `layouts~p__home.c1fe6673.async.js` | 28,123 B | `C8Ze`（环境/App SDK）、`xQ1F`（axios 实例、`Clsq-Verify`、HMAC 签名） |
| `vendors~layouts~p__home.0abcf5c5.async.js` | 51,807 B | CryptoJS：HmacSHA1 / Base64 / big decimal |
| `p__home.73b37fae.async.js` | 69,507 B | 路由组件 `5p6P`：页面逻辑与全部业务接口调用 |
| `vendors~p__home.1389d5bb.async.js` | 110,274 B | 其余第三方依赖 |

关键发现方式：在 `p__home` chunk 的 `5p6P` 模块中搜索 `activityId`、`r:`、`pickUp`、`subGameId`，定位到 `G()` / `M()` 两个 URL 构造器：

```text
G(name) -> /zangyi/<name>       （preview 环境为 /zangyipre/）
M(name) -> /yoyo/<name>         （preview 环境为 /yoyopre/）
```

## 3. 接口清单

所有请求都是 `POST application/x-www-form-urlencoded`，基址为 `https://dzhu.qq.com`。

| 用途 | 路径 | 关键参数 | 鉴权/签名 | 返回要点 |
| --- | --- | --- | --- | --- |
| 分享页查询 | `/zangyi/share/subcolumn` | `userId`、`token`、`activityId=1049`、`r=getInfo` | 无；实测任意 token 都返回公开数据 | `data.userinfo`（6 个专栏，`columnId`/`name`/`isSub`/`subCount`）、`data.tasklist`、`data.activityInfo` |
| App 内查询 | `/zangyi/dnf/subcloumn` | 公共参数 + `r=getUserInfo`、`areaId`、`serverId`、`originalRoleId` | `Clsq-Verify: base64(token;uin;userId)`；实测还需要 App URL 注入的票据 | `tasklist[].status` 为真实进度 |
| 订阅专栏 | `/yoyo/subinfocolumn` | `userId`、`token`、`gameId=10014`、`type=1`、`columnId` | HMAC-SHA1 签名（`tghappid`/`cRand`/`sig`），复用 `app/chronicle_sign.py` | `result=0` 且 `returnCode=0` 为成功；`-30003` 表示登录态失效 |
| 领取里程碑 | `/zangyi/dnf/subcloumn` | 公共参数 + `r=pickUp`、`taskId` | 同上 `Clsq-Verify` | `result=0` 成功，`returnMsg` 给出失败原因 |
| 补发失败记录 | `/zangyi/dnf/subcloumn` | 公共参数 + `r=reissueReward`、`recordId` | 同上 | 领取记录弹窗的「重新领取」按钮 |
| 领取记录 | `/zangyi/dnf/subcloumn` | 公共参数 + `r=pickUpRecord` | 同上 | `data.list` / `data.recordList` |

公共参数：`userId`、`token`、`activityId=1049`、`source=dz`、`cCurrentGameId=20014`。
角色参数来自 `RoleBindingService`：`areaId=role.area_id`、`serverId=role.service_id`、`originalRoleId=role.role_id`（角色 ID，不是助手 `uniqueRoleId`）。

## 4. 状态语义

任务 `tasklist[]` 字段：

- `id`：领奖用的 `taskId`。
- `title`、`rewardList`：展示用。
- `tags`：`user_sub_count`（个人订阅数）或 `sub_milestone`（全站订阅数）。
- `conditionVal`：达成门槛；`cmptedConditionVal` / `realComptedConditionVal`：前端进度展示。
- `status`：`0` 未达成、`1` 可领取、`2` 已领取。页面按钮逻辑：`status===0` 提示「里程碑未达成」，`status===2` 提示「奖励已领取」，否则调用 `pickUp`。

分享页 `userinfo[].isSub` 在公开接口里恒为 `0`，不能据此判断真实订阅状态；脚本在 App 内接口不可用时，用本次成功订阅数 + 栏目 `subCount` 推断门槛，仍由服务端做最终校验。

鉴权失败有两层：`result=-30003`（zangyi 接口）或 `result=0, returnCode=-30003, returnMsg=登录态失效`（yoyo 接口）。脚本统一映射为 `ErrorKind.LOGIN_INVALID`。

## 5. 生成的文件

| 文件 | 说明 |
| --- | --- |
| `src/app/activities/builtin/dnf_column_subscribe.py` | 活动适配器：`@register`，code `dnf_column_subscribe`；查询 → 订阅 → 领奖；步骤级进度输出 |
| `src/app/activities/builtin/__init__.py` | 加入新模块导入，确保注册表加载 |
| `tests/test_dnf_column_subscribe.py` | 5 项 FakeHttp 测试：正常订阅领取、已订阅/已领取跳过、未达成、登录态失效、缺凭证 |
| `.workbuddy/skills/dnf-activity-generator/` | agent 技能：抓取脚本、bundle 检索脚本、活动编写约定、Python 模板 |
| `docs/activity-generation/dnf_column_subscribe.md` | 本文档 |

活动执行前置：账号需有 `helper_userId` / `helper_token` / `helper_roleId`（扫码登录助手）与道聚城 `openid`/`access_token`（用于绑定角色）。代码中每个失败都用 `ActivityError` 分类，已领取/未达标记为 `skipped`，不会污染真实领取成功数。

## 6. 验证结果

- 单元测试：**5 passed**；全量 `make test` / `make lint` / `make type`（见版本提交记录）。
- CLI 注册：`uv run python -m app.cli activities` 可见 `dnf_column_subscribe 专栏订阅有礼 可用`。
- 只读实调：分享页 `getInfo` 返回 6 个专栏、8 个任务，`activityInfo.status=0`，门槛/奖励结构与页面一致。
- **有副作用的接口未实调**：当前账号助手票据已失效（`/game/chatroles` 返回 `result=0, returnMsg=登录态失效，请重新登录`），`subinfocolumn` 与 `dnf/subcloumn` 均返回 `-30003`。这是凭证问题，不是活动代码问题；用无效 `columnId` 探测到 yoyo 接口的错误语义符合预期。

**下一步**：在账号页重新扫码登录助手凭证后，执行：

```bash
uv run python -m app.cli activity-enable --account <ID> --activity dnf_column_subscribe
uv run python -m app.cli run --account <ID> --activity dnf_column_subscribe
```

重点观察「查询订阅进度」是否拿到真实 `status`；若仍走推断分支，说明 App 内接口鉴权方式还需补充（可能需要 App WebView 注入的额外票据）。

## 6.5 时间窗复核（v1.21.2）

分享页公开查询 `/zangyi/share/subcolumn?r=getInfo` 的 `data.activityInfo` 含 `startTime=1781245895`、`endTime=1787759999`，换算为 `2026-06-12 14:31:35` / `2026-08-26 23:59:59`。这组字段曾一度被写入活动 `start_time` / `end_time`，但复核后确认**不能作为活动期限**：

- 前端 `p__home.*.async.js` 只把 `activityInfo` 存入状态（`X(n.activityInfo||null)`），bundle 中没有活动时间、有效期、倒计时等展示或拦截文案。
- 当前已过 `endTime`，重新实调同一公开接口仍返回 `activityInfo.status=0` 与完整 `tasklist`，订阅/领奖资格由服务端任务状态决定，不按该字段停服。
- 结论：这是长期专栏订阅入口，移除时间窗，保持「长期有效」；生成 skill 同步增加「日期字段必须确认被前端/服务端实际使用才采信」的规则。

## 7. 手写脚本要点

不依赖 agent 时按以下顺序手工复现：

1. 用浏览器开发者工具打开活动链接，依次查看 HTML → 主 JS → `p__home` 异步 chunk，搜索 `activityId`、`r:`、`pickUp`。
2. 把每个接口的 method / URL / 参数 / 返回结构抄成表格，尤其记录 `status` / `result` / `returnCode` 三套状态。
3. 判断能否纯 JSON：只要出现动态任务列表或角色/签名分支，就写 Python 适配器。
4. 复制 `.workbuddy/skills/dnf-activity-generator/assets/activity_template.py` 到 `src/app/activities/builtin/<code>.py`，填常量、查询、动作与 `emit()`。
5. 用 FakeHttp 写测试，跑 `make test` / `make lint` / `make type`，最后更新架构表与文档索引。

签名不要自己硬编码密钥：复用 `app/chronicle_sign.py` 的 `sign_params()`。角色不要自己解析页面参数：复用 `RoleBindingService`。
