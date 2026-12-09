# 回流引导秘籍（右侧「全民礼」挂件）

## 原始链接

`https://dnf.qq.com/cp/a20260107guide/`

用户反馈：页面右侧挂件仍可领取奖励（装备提升礼盒 / 黑钻 3 天 / 抗疲劳秘药 1 点），条件是「浏览完本页全部内容」；2026-12-09 已在网页手动领取成功。

## 页面与脚本清单

抓取目录：`/tmp/guide_bundle`（`fetch_activity_bundle.py`）。

- `index`：页面结构，挂件区在 `<!-- 挂件 S -->`，按钮 `#reward`，文案「立即领取」。
- `js/index.js`：`checkFirstContentRead()` 检测第一个 `.right-content` 滚动到底后调用 `ACT.event.record()`。
- `js/event.js`：`#reward` 点击调用 `ACT.event.reward()`。
- `js/tgopd_QC.js`：`ACT.config.actId = 932775`；`ACT.fun.submitFlow()` 统一封装 Milo emit；`ACT.fun.initData()` 查询领取状态。
- `milo.gbk.min.js`：Milo SDK，仅提供请求通道，不含本活动的业务语义。

## 接口表

所有请求经 `Milo.emit()` 发往 AMS IDE 网关，参数由引擎统一补齐（sServiceType / iActivityId / g_tk / sMiloTag 等）。

| 用途 | 短 token | 项目 flow_id | 参数 | 成功判据 |
| --- | --- | --- | --- | --- |
| 查询状态 | `018071` | 未使用 | `{}` | `res.details.jData` 中 `sLook`（是否仍需浏览）、`sHoldGift`（<1 表示已领） |
| 记录浏览 | `fbccd4` | `553425` | `{}` | `ret=0`；成功后前端把 `sLook` 置 0 |
| 领取全民礼 | `51ac0b` | `553424` | `{}` | `ret=0`；成功后前端把 `sHoldGift` 置 0 并把按钮置灰 |

`ACT.fun.checkStatus()` 在领取前要求已登录且已绑定大区；对应 JSON 顶层 `role_binding: true`。

## 状态语义

- `sLook >= 1`：仍需浏览；前端滚动检测触发 `record()` 后才允许领奖。
- `sHoldGift < 1`：已领取，挂件按钮显示「已领取」。
- 错误码 `101` 登录态失效、`99998` 需要绑定大区；业务失败由 `on_error` 的「参与条件尚未达成」软跳，避免中断其它领取。

前端的「浏览完本页」只是滚动位置检测，**不是服务端校验项**；服务端只认 `record` flow 是否调用成功，因此脚本可直接记录浏览，无需模拟滚动。

## 时间窗来源与精确起止日期

**无官方截止时间，按常驻活动处理。**

- 页面只有文章发布时间（2026-11-25），没有活动起止日期文案。
- `act.desc.js` / `js/act.desc.js` 均返回 404，没有 `dtBeginTime` / `dtEndTime`。
- 早期定义的 `2026-06-11 ~ 2026-11-26` 属推断，无任何前端或接口证据；用户 2026-12-09 实测仍能领取，证明该窗口无效。
- 已移除 `time_windows` 与 `unavailable_reason`，看板显示「长期有效」。

## 实现形态决策

固定 flow + 可枚举参数，保持 JSON 配置（`engine: ide`）。没有动态 flow、私有签名或嵌套状态机，不需要 Python 适配器；角色绑定由 JSON 顶层 `role_binding: true` 处理，也不是 Python 的理由。

## 生成文件清单

- `src/app/activities/definitions/dnf_recall_guide.json`：恢复可用，更新描述与步骤文案。
- `tests/test_registry.py`：断言活动可用、无时间窗、flow 软跳仍在。
- `docs/activity-dates.md`、`docs/architecture.md`、`docs/cli-reference.md`：同步常驻状态。

## 测试与实调结果

- 用户 2026-12-09 在网页手动点击挂件领取成功，确认活动未停服。
- 自动化测试覆盖注册可用性、时间窗缺失、前置步骤软跳；未使用真实账号做自动领取实调（用户账号该项已领完）。

## 限制与下一步

- 若官方后续下线挂件，服务端 `initData` 将不再下发可领状态或 `reward` 返回业务错误，届时应按实测结果补 `time_windows` / `unavailable_reason`，不要凭页面目录名或文章日期推断。
- 「一次完成」标注保留：挂件奖励每人只能领一次，重复运行只会跳过已领项。
