# 活动通用化架构实验（分支 `experiment/activity-platform`）

本目录与 `src/app/activities/platform/` 是调研文档
[`docs/activity-architecture-research.md`](../../docs/activity-architecture-research.md)
P0/P1 的可运行原型，**只存在于实验分支**，不修改 `master` 上的内置活动定义与界面入口。

## 已实现的第一批实验

| 能力 | 位置 | 说明 |
| --- | --- | --- |
| 连接器注册表 | `src/app/activities/platform/connectors.py` | 9 个平台连接器（generic/ide/milo/start/xinyue_wpe/kazan/wechat_acs/forum/colg），按 URL 识别平台并声明必需凭证、默认认证、默认请求配置、是否需要浏览器 |
| 模板继承 | `src/app/activities/platform/templates.py` + `template_library/*.json` | 活动定义写 `"extends": "forum_cookie"` 即可继承公共字段；`request_defaults` 自动补给每个请求；支持多级继承、多模板合并、循环引用检测 |
| 步骤原语扩展 | `src/app/activities/configured_ide.py` | 新增 `assert`（条件不成立按 category 抛分类错误）、`while`（条件循环，带 `max_iterations`）、`readonly_only` 只读试跑（跳过未声明只读的 `op`） |
| 活动生成向导 | `src/app/activities/platform/wizard.py` | 从录制样本自动分类查询/领取、推断成功判定与提取字段，生成带 `extends` 的标准活动定义草稿 |
| 离线回放 | `src/app/activities/platform/replay.py` | 用录制响应驱动定义执行，支持只读试跑；不发出真实网络请求 |
| 配置校验兼容 | `src/app/activities/config_loader.py` | 仅在出现 `extends` / 新步骤类型时启用新逻辑，既有定义行为不变 |

## 第二批实验（HAR 导入 + 界面向导）

| 能力 | 位置 | 说明 |
| --- | --- | --- |
| HAR 导入 | `src/app/activities/platform/har.py` | 解析浏览器「另存为 HAR」：记录活动页面地址，过滤静态资源/失败响应/重复请求，还原表单、JSON 请求体与文本/JSON/base64 响应 |
| 人工复核接口 | `platform/wizard.py` | `ObservedCall.role` 可覆盖自动分类，`extract_paths` 显式点选抽取字段（空列表表示不抽取）；`list_response_paths` / `extract_for_paths` 供界面勾选字段 |
| 界面向导 | `src/app/ui/activity_wizard_dialog.py` | 在「活动脚本」页点「从录制生成」：导入/粘贴 HAR → 勾选接口与抽取字段 → 生成并编辑定义草稿 → 只读试跑 → 保存为本地脚本 |
| 示例录制 | `experiments/activity_platform/sample_har.json` | 含文档/样式/脚本/图片/重复请求/失败响应，可用来验证过滤与生成 |

界面向导只做离线回放验证，不访问真实接口；生成并保存的定义仍是普通本地脚本，
`extends` 在加载/校验时展开，生产路径的既有定义不受影响。

## 本机演示

```bash
uv run python experiments/activity_platform/demo.py
```

演示读取 `sample_activity.json` 里的两条录制请求（查询 + 领取），自动生成定义、
展开模板、只读试跑（跳过领取）并完整回放。

`example_forum_definition.json` 是「用模板重写论坛签到」的最小示例：定义里不写
Cookie / User-Agent / Referer，只写接口与步骤，`extends: "forum_cookie"` 自动补齐。

## 隔离边界

- 所有实验能力都是**显式启用**：定义里不写 `extends`、不用 `assert`/`while`、
  不调用 `replay_activity`，执行路径与 `master` 完全一致。
- 实验定义与模板不放进 `src/app/activities/definitions/`，不会被生产注册表加载。
- 未改版本号、未发布热更新；`master` 与线上更新通道不受影响。
