# 活动通用化架构落地示例

本目录与 `src/app/activities/platform/` 是调研文档
[`docs/activity-architecture-research.md`](../../docs/activity-architecture-research.md)
P0/P1 的落地实现，自 6.1.13 起合入 master；既有内置活动与定义行为保持不变。

## 已实现能力

| 能力 | 位置 | 说明 |
| --- | --- | --- |
| 连接器注册表 | `src/app/activities/platform/connectors.py` | 10 个平台连接器（generic/ide/milo/start/xinyue_wpe/kazan/wechat_acs/forum/colg/zangyi），按 URL 识别平台并声明必需凭证、默认认证、参数占位符、是否需要浏览器 |
| 模板继承 | `src/app/activities/platform/templates.py` + `template_library/*.json` | 定义写 `"extends": "forum_cookie"` 即可继承公共字段；`request_defaults` 自动补给每个请求；支持多级继承、多模板合并、循环引用检测；`zangyi_activity` 声明 `require_role` 自动解析道聚城角色 |
| 步骤原语扩展 | `src/app/activities/configured_ide.py` | `assert`（条件不成立按 category 抛分类错误）、`while`（带 `max_iterations`）、`foreach`（动态列表遍历）、条件点号/下标取值（如 `item.status`）、`readonly_only` 只读试跑（跳过未声明只读的 `op`） |
| 流程描述 | `src/app/activities/platform/flow.py` | 把定义展开为带序号/层级的步骤列表，标注只读、写操作与本地处理；界面「完整流程」与工具共用同一份结构 |
| 录制与生成 | `platform/recorder.py`、`platform/har.py`、`platform/wizard.py` | 带登录态无头录制页面 HAR（自动注入凭证与角色参数、按按钮触发交互）；解析时过滤静态资源/埋点/重复请求；生成草稿时凭证替换为占位符、丢弃噪音字段与请求头、移除页面 URL/Referer 中的敏感参数 |
| 覆盖度检查 | `src/app/activities/platform/coverage.py` | 收集录制响应里的任务/奖励实体（taskList/cumRewardList/exchangeList 等），标出未覆盖的可执行项，作为「不遗漏」检查清单 |
| 离线回放 | `src/app/activities/platform/replay.py` | 用录制响应驱动定义执行，不发真实请求；易变参数（token/角色字段）不逐值比较，重复查询复用已录样本，支持只读与全量回放 |

## 真实活动实测（登仙录·鉴宝）

用当前在期的「登仙录·鉴宝」分享页 `https://dzhu.qq.com/fe/dnf/sword-campaign/dz_share/dz_fmbbu0ilmg1c/`
在无头 Edge 里带登录态录制 HAR，走完「录制 → 解析 → 平台识别 → 草稿 → 校验 → 回放 → 覆盖度」，
过程中修复并补了回归测试：

| 问题 | 修复 |
| --- | --- |
| POST 表单的 query 串（`?r=treasure/getInfo`）被丢弃或混入 body | 保留在 URL 上，body 参数单独还原 |
| `multipart/form-data` 被当成 urlencoded，产生边界垃圾键 | 解析 multipart 文本字段，文件字段忽略 |
| 埋点/日志/登录分析（`ams.game.qq.com/log`、`/login/analysis`、`wuji_public` 等）混进候选 | 录制解析阶段过滤非业务请求 |
| 草稿带上 `HeadlessChrome` UA、`sec-*`、`Clsq-Verify` 等头，以及 `getNavUaStr` 噪音参数 | 生成草稿时剔除，由模板补正确 UA |
| `dzhu.qq.com` 识别为通用平台、`Clsq-Verify` 签名未接入 | 新增 `zangyi` 连接器（`auth=helper_hmac`）与 `zangyi_activity` 模板，凭证/角色参数声明占位符 |
| 带登录态录制的 token/userId/角色参数写进 URL、Referer、参数 | 生成草稿时替换为 `{helper_token}` 等占位符或丢弃，URL/Referer 去敏感 query |
| 只读试跑把「所有步骤都跳过」也报成完成 | 明确提示「没有可执行的只读请求」 |
| 回放时占位符参数与录制明文不一致、同一查询多次请求缺样本 | 易变参数跳过值比较、优先复用未消耗样本并允许重复使用 |

示例定义：`sword_share_flow.json`（`extends: zangyi_activity`，6 步：查询 → 校验 → 完成分享任务 → 复查 → 领取任务奖励 → 确认余额，条件跳过以保证幂等）。
实测登录态下真实完成分享任务并领取奖励，重复执行自动跳过已完成与已领取项。

当前示例只覆盖分享任务链路：登录游戏需游戏内完成、点赞动态走助手社区接口、
累计奖励/兑换/抽奖尚未纳入，覆盖度检查会列出这些未覆盖的可执行项。

真实 HAR 体积大且含登录凭证，不放进仓库；相关模式已固化为
`tests/test_activity_platform.py` 里的合成回归用例。

## 本机演示

```bash
uv run python experiments/activity_platform/demo.py
```

演示读取 `sample_activity.json` 里的两条录制请求（查询 + 领取），自动生成定义、
展开模板、只读试跑（跳过领取）并完整回放。

`example_forum_definition.json` 是「用模板重写论坛签到」的最小示例：定义里不写
Cookie / User-Agent / Referer，只写接口与步骤，`extends: "forum_cookie"` 自动补齐。

## 启用与兼容边界

- 所有能力都是**显式启用**：定义里不写 `extends`、不用 `assert`/`while`/`foreach`、
  不调用 `replay_activity`，执行路径与旧版本一致。
- 示例定义放在 `experiments/` 目录，不放进 `src/app/activities/definitions/`，
  不会被内置活动注册表自动加载。
