# 活动通用化架构调研

> 问题：已有大量活动，能否抽象成一套「超级通用」的架构，再用一套专门的流程自行填写这个架构来创建活动？
> 现有「活动脚本」为什么不够好用，下一步应该怎么改？

## 0. 结论（TL;DR）

1. **可以做成通用架构，但不能做成「一个模板覆盖所有活动」。** 活动之间真正不同的只有接口知识（平台网关、签名、接口路径、判定文案、页面行为），约占 20%~30%；其余 70%~80%（凭证注入、请求发送、重试限频、步骤编排、分支循环、提取变量、结果落库、UI 展示）完全可以统一。
2. **建议的终态是「分层通用架构 + 平台适配器 + 声明式活动定义 + 少量逃生舱」**，而不是继续扩大一份 JSON DSL 的表达力。JSON 配置覆盖面已到边界：现在 19 个活动里只有 4 个是纯 JSON（约 21%），其余 15 个（约 79%）是 Python 适配器，且平均 180~900 行。
3. **「活动脚本」不好用的根因不是编辑器，而是起点错了**：它让用户从空白 JSON 开始写一份配置，等于要求用户先成为「活动逆向工程师」。真正该做的是**活动生成流水线**：给出活动链接 → 自动抓包/抓 bundle → 识别平台和候选接口 → 点选状态/领取接口与字段 → 生成定义 → 只读试跑 → 保存。用户填写的是「选择与确认」，不是 JSON。
4. **分三步落地**：P0 沉淀平台适配器与模板库（统一现有重复代码）→ P1 调试器 2.0（样本回放、只读试跑）→ P2 活动生成向导（HAR/链接导入 + 响应点选生成断言）。P0/P1 就能让大部分新活动从「写 300 行 Python」变成「填 30 行配置」，P2 才解决「不会写 JSON」的问题。

---

## 1. 现状盘点

### 1.1 已有资产

| 层 | 位置 | 说明 |
| --- | --- | --- |
| 活动抽象与执行 | `activities/base.py`、`runner.py` | `Activity.run(ctx)`；统一三种结果语义：短路 `ActivityResult`、执行失败 `ActivityError`、可预期跳过 `skip` |
| 注册与分发 | `activities/registry.py`、`remote.py` | 内置 / JSON 配置 / 服务端下发付费插件三条通道；付费插件 Ed25519 验签 + sha256 |
| 声明式引擎 | `configured_ide.py`（~680 行）、`configured_http.py`（~190 行） | 两种引擎共用步骤机：`op/query/skip/set/branch/repeat/foreach`，`when`、`extract`、`on_error`、`delay` |
| 通用 HTTP 客户端 | `activities/http_client.py`（~400 行） | 请求定义 `url/method/auth/params/body/headers`，`text_mode=json/jsonp/regex/raw`，`ok_field/bad_field/done_tokens` |
| 认证插件 | `activities/auth_plugins.py` | `milo / ceiba / start / helper_hmac` 按名字注册，配置写 `auth` 即可 |
| 平台公共层 | `milo_common`、`kazan_common`、`xinyue_wpe_common`、`start_common`、`wechat_acs_common` | 各平台特有鉴权/解析的已有沉淀（但目前只在 Python 活动里用） |
| 调试 | `activities/debugger.py`、UI `activities_page.py` | 单步执行、查看请求/响应、热重载 |
| 编辑器 | UI 表单编辑器 + JSON 源码 | 表单/源码互转、校验、保存即生效 |
| 文档/技能 | `docs/activity-config.md`、`docs/activity-editor.md`、`docs/activity-generation/*.md` | DSL 参考、操作教程、复杂活动逆向记录 |

### 1.2 活动实现形态分布（本机实测）

- **内置免费**：8 个 Python 适配器（`builtin/*.py`，合计约 2700 行）+ 3 个 JSON 定义（`definitions/*.json`）。
- **服务端下发**：7 个 Python 插件（合计约 3400 行）+ 1 个付费 JSON（`dnf_luodiye.json`）；另有一个免费修复包 JSON。
- **结论**：去重后约 19 个活动，**纯 JSON 只有 4 个（约 21%），Python 适配器 15 个（约 79%）**。这不是实现者偷懒，而是 DSL 之外的活动确实有各自的「接口知识」。

### 1.3 活动按复杂度分五类

| 类型 | 特征 | 代表活动 | 现有引擎能否声明式覆盖 |
| --- | --- | --- | --- |
| L1 纯 HTTP 流程 | 固定接口、固定表单、查询→领取 | 论坛签到 `dnf_bbs_signin`、回流指南 `dnf_recall_guide`、绑定手机 `dnf_bind_phone` | ✅ 已覆盖，现有 JSON 就是范例 |
| L2 平台网关 | AMS IDE/Milo flow、START `/capi`、心悦 WPE、卡赞后台，有公共鉴权/票据 | 小酱油、START 云福利、心悦 WPE/镖局、卡赞里程碑 | 🟡 流程可声明；平台鉴权需 `auth` 插件/适配器，现有插件不全 |
| L3 签名/非标协议 | HMAC-SHA1、`sDjcSign`（AES）、多套协议混用、HMAC 参数排序 | 编年史、道聚城签到、专栏订阅、卡赞 | 🟡 签名可下沉为平台连接器；部分需要跨步骤计算/定制判定，仍要少量代码 |
| L4 浏览器/非 HTTP | COLG SPA + EdgeOne 风控；微信游戏圈原生通道领奖 | COLG 年度大选、微信游戏圈签到 | ❌ 声明式表达不了；需要「浏览器原语」或 Python 适配器 |
| L5 人工前置 | 刷图 3 次、页内手动绑定、微信内授权 | 编年史部分任务、微信领奖 | ❌ 只能 `manual_notes` + 跳过/提醒 |

**判断**：L1~L3 占活动的大多数，通用架构 + 适配器可以吃下；L4 保留扩展原语/插件；L5 不自动化，只做清楚提示。

---

## 2. 为什么现有「活动脚本」不好用

不是界面丑，而是**把最难的部分留给了用户**。

### 2.1 起点门槛高：用户要先懂 DSL

- 新建脚本只生成一个空的 HTTP 示例（`store.template(code, name)`），用户还得知道 `requests/steps/variables/when/extract/ok_field/done_tokens/auth` 怎么组合。
- 用户装了这个软件是为了领奖，不是为了学一套 JSON DSL；`docs/activity-editor.md` 需要一整篇教程才能讲完。

### 2.2 缺少「输入」环节：没有从活动页到脚本的自动化

- 现在建活动靠人肉：打开活动页 → 读 bundle → 搜接口 → 看返回 → 手写 JSON。`docs/activity-generation/*.md` 的几篇逆向记录（几十到几百行）就是成本证明。
- 现有编辑器只有「手填」和「JSON 源码」两种模式，**没有**链接抓取、HAR 导入、浏览器录制、真实响应导入。

### 2.3 DSL 能力有天花板（用户撞墙就转 Python）

逐个看现有步骤机，以下常见需求都表达不了或表达得很别扭：

- 请求方法只有 5 种（`GET/GET_TEXT/POST_FORM/POST_FORM_TEXT/POST_JSON`），**没有 multipart、任意自定义 body、请求级签名计算**。
- 没有显式 `assert`；成功/失败靠 `ok_field/bad_field/done_tokens` 的字符串匹配。服务端文案一改就误判。
- 动态任务列表（接口下发 N 个任务/档位）只能 `foreach` 静态列表；没有从响应抽取「列表→遍历每个项再请求」的组合，也没有分页/`while`。
- 跨步骤计算（如「用上一步 token 做 HMAC 再放 header」）只能写死在 `auth` 插件里；没有通用表达式/变换函数。
- 认证方式靠硬编码插件名，**每来一个新平台就改代码**；配置里写不了自定义 header 动作。
- 无浏览器上下文/页面动作，也无「先打开页面拿 cookie 再调接口」这类会话衔接。
- 无法声明「只读探测」与「写操作」，也区分不了「已领取/未开始/资格不足」的细粒度语义（现在主要靠 `done_tokens` 猜）。

### 2.4 调试体验偏「开发者向」

- 单步调试能看到请求/响应，但：不能只跑查询步、不能在失败处改参数重试、不能把一份真实响应保存成样本回放、没有断言建议与修复建议。
- 对真实领奖没有「只读试跑」保护，用户不敢点。
- 校验只检查结构（缺字段/未知 kind），不检查语义（写错 URL、`ok_field` 永远不匹配等）。

### 2.5 复用与治理缺失

- 只有「空白新建」，**没有平台模板库**（IDE 模板、Milo 模板、卡赞模板、论坛模板……）。
- 活动定义无法 `extends`/引用公共片段；每个 JSON 都要抄一遍 User-Agent、Referer、headers。
- 本地脚本没有版本、没有回归测试、没有「这条定义验证过哪些样本」的记录；服务端下发与本地编辑两套来源，排障困难。
- 现存大量 Python 活动里高度重复的「签名/请求头/成功判定/限频/done 词」没有上收到平台适配器——这正是大量 Python 代码存在的原因之一。

---

## 3. 建议的「超级通用架构」

不是一个大 JSON Schema，而是**四层 + 两个正交概念**。原则：**声明式优先，扩展有门；平台差异下沉，活动只见业务。**

```text
┌────────────────────────────────────────────────────────────┐
│ 定义层 Activity Definition（JSON/YAML，可校验、可版本化）     │
│  meta(时间窗/凭证/人工前置/设置) + flows + steps               │
├────────────────────────────────────────────────────────────┤
│ 原语层 Step Machine（统一执行、trace、语义）                   │
│  request / extract / assert / branch / loop / paginate /    │
│  role_bind / browser_* / notify / manual                     │
├────────────────────────────────────────────────────────────┤
│ 连接器层 Platform Connectors（平台适配器 + auth 插件）         │
│  http / ide_ams / milo / kazan / xinyue_wpe / start /        │
│  forum_cookie / browser / wechat_acs                         │
│  职责：鉴权、签名、请求构造、响应解析、错误分类、限频           │
├────────────────────────────────────────────────────────────┤
│ 账号层 Credentials & Sessions（已存在：skey/qc/助手/心悦…）    │
└────────────────────────────────────────────────────────────┘
```

两个正交概念：

- **结果语义（Result Semantics）统一为一等公民**：`success / already_done / skipped(not_eligible|not_open) / failed(need_relogin|risk_control|server|network) / manual`。连接器负责把平台响应翻译成这套语义，而不是活动各自猜文案。
- **样本与证据（Fixtures）随活动定义保存**：脱敏请求/响应样本 + 回放断言，用于调试、回归测试和版本升级验证。

### 3.1 关键设计决定

1. **把五个 `*_common.py` 上收成连接器。**
   `milo_common`/`kazan_common`/`xinyue_wpe_common`/`start_common`/`wechat_acs_common` 里的鉴权、headers、解析、appid 回退，统一包装成连接器能力；活动定义只需写 `connector: milo` + 业务参数。认证插件从「只有 4 个」扩充为完整平台能力表。
2. **保留顺序步骤机，不引入 DAG/BPMN。**
   活动本质是「查 → 判断 → 领 → 循环」，顺序 steps + `when/branch/foreach/repeat` 已足够；过早做流程图编排只会增加理解成本。需要补的是 `assert`、`while`/动态列表遍历、请求级计算与更细粒度的成功判定。
3. **活动定义双层：模板 + 差异。**
   支持 `extends: "templates/ide_activity.json"` 或 `use: ["milo"]`，公共 headers/UA/默认 done 词从模板继承，活动文件只写差异（activity_id、flow_id、接口、时间窗）。这是「填写架构」变简单的物质基础。
4. **逃生舱分三档，成本递增。**
   - 表达式函数（`expressions.py` 已有白名单，可扩充 `sha1/hmac/base64/urlencode` 等纯函数）；
   - 受限脚本片段（单文件、无 IO、纯计算，处理参数拼装/签名前的变换）；
   - Python 插件（L4 浏览器/非 HTTP/跨页面行为，保留现有 `Activity` 子类机制）。
5. **安全边界前置。**
   用户可能写任意 URL 并携带凭证：定义需要域名白名单/提醒；试跑默认「只读」（只允许 GET/查询类 flow）；调试输出沿用脱敏（`_redact`）。
6. **DSL 加 schema 与可读错误。**
   提供 JSON Schema + 校验器给出「哪一步、哪个字段、可能原因、怎么改」，而不是「含不支持的 kind」。

---

## 4. 「专门的流程」：活动生成流水线

目标不是让用户「填一个超级 JSON」，而是把创建活动变成 5 个阶段，用户只做**选择与确认**：

```text
A 识别入口  →  B 判定平台  →  C 选定接口  →  D 生成 & 只读试跑  →  E 发布
 活动链接       模板/适配器      查询/领奖接口     断言/提取自动建议      校验/保存
 或 HAR 录制                   响应点选字段       失败诊断/样本固化      测试回放
```

### 阶段 A：识别入口（Input）

- 输入一个活动链接；系统抓取 HTML + JS bundle（可以参考 `docs/activity-generation/*.md` 里已经手工做过多次的「抓 bundle → 搜关键词」流程，把它自动化）。
- 或者用户点「开始录制」，在内置无头浏览器里手动点一遍「查询 → 领取」，录制 HAR（请求、响应、headers、cookies）。
- 两种输入都归一到一份「请求样本集」。这一步几乎不需要用户懂技术（录制是最直观的）。

### 阶段 B：判定平台（Classify）

- 按域名/路径特征自动识别平台：
  `comm.ams.game.qq.com/ide` → IDE；`.qq.com` 短 token/jData → Milo；`dzhu.qq.com` → 助手/卡赞；`my.start.qq.com/capi` → START；`bbs.colg.cn` / 微信圈 → 浏览器/特殊通道；其余 → 普通 HTTP。
- 识别结果自动匹配「连接器 + 模板」，并直接列出该平台要求：需要哪些凭证（`skey/qc/helper/start/colg_cookie`）、是否必须绑定角色、是否只读可测。
- L4/L5 直接给出结论（「该站点走 EdgeOne 风控，需要浏览器连接器」/「领奖仅限微信客户端，只能提醒」），避免用户白忙。

### 阶段 C：选定接口与字段（Model）

- 从请求样本集里聚类出候选：`查询状态`、`签到`、`领取`、`抽奖/消耗`；按调用顺序排好，用户点选并命名。
- **点选式字段映射**：展示真实 JSON 响应树，用户点哪个字段就生成哪个 `path/extract`；对成功/已领取/未开始，从样本里点选字段与值，自动生成 `ok_field/ok_values`、`done` 规则，而不是手写 `done_tokens`。
- 模板默认值兜底：UA/Referer/公共 headers/`auth`/`device_id` 自动生成，用户几乎不用碰 headers。
- 输出目标：`flows`（请求定义）+ 初始 `steps`（查询→分支→领取）。

### 阶段 D：生成、只读试跑与修复（Generate & Verify）

- 生成活动定义草稿，先做**只读试跑**：只执行查询类请求（白名单标记），确认能拿到预期变量；写操作必须用户显式解锁并在单个账号上试跑。
- 每步可展开「请求 / 响应 / 变量」；失败时给**归因**：凭证缺失（该去哪个渠道扫码）→ 还是接口已改（路径/字段不存在）→ 还是平台要求签名（建议切换连接器）→ 还是风控（提示重试策略）。
- 自动把通过的调用固化为 fixture（脱敏），以后可离线回放做回归测试；活动定义上记录「验证时间/验证账号类型」。

### 阶段 E：发布与治理（Publish）

- 保存到本地定义目录（或打成服务端活动包）；自动检查：code 唯一、时间窗合理、必需凭证齐全、步骤引用完整、危险请求是否声明了只读/写。
- 内置回归：用 fixture 回放，保证下次引擎升级或镜像更新不会悄悄把旧活动弄坏。
- 活动卡片显示：来源（模板/用户创建/服务端）、最近验证、哪些是人工步骤。

### 4.1 用户实际要填什么（把门槛降下来）

理想情况下只问 5 件事，每件都有默认值或点选：

1. 活动是什么（链接或录制）→ 系统识别；
2. 用哪些已登录凭证（默认自动选）→ 系统推断；
3. 哪个接口查状态、哪个接口领取 → 从候选里点；
4. 怎么判断成功 / 已领过 → 从样本响应里点字段；
5. 生效时间 → 系统从页面/默认给，可改。

**不要求用户写 JSON、headers、条件表达式或正则**（进阶用户仍可展开源码/表达式）。

---

## 5. 分阶段路线图

### P0：统一底座（投入小、立刻见效）

- 把 5 个 `*_common.py` 上收为**连接器注册表**（先注册 `milo / kazan / xinyue_wpe / start / forum_cookie / browser`），补齐 `auth_plugins` 缺口。
- 活动定义支持 `extends`/模板继承 + JSON Schema 校验 + 可读错误。
- 新建脚本改为「选模板」（IDE / Milo / 卡赞 / 论坛签到 / START / 心悦 / 空白）而不是空白模板。
- 把现有 4 个 JSON 和内置 Python 活动的共性逻辑沉淀为模板；逐步把「只差配置」的 Python 活动迁回 JSON。
- 步骤机补：`assert`、`while`/动态列表遍历、`paginate`、请求级表达式（HMAC/base64/urlencode 等纯函数白名单）、`readonly: true` 标记。

### P1：调试器 2.0（让配置可验证）

- 单步支持「从当前步重跑」「只跑查询类」「在节点上改参数重试」。
- 保存/加载脱敏响应样本（fixture），支持离线回放测试，不再每改一版都要冒真实领奖风险。
- 校验升级为语义校验（字段路径是否存在、正则是否合法、白名单函数是否存在）。
- 调试输出给「下一步建议」：缺凭证、疑似签名失效、疑似已领取。

### P2：活动生成向导（核心体验升级）

- 输入活动链接自动抓取 HTML/bundle，提取接口候选（把 `docs/activity-generation/*.md` 的手工逆向步骤工具化）。
- 内置无头浏览器录制 HAR，按请求聚类成「查询/领取」候选。
- 响应树点选生成 `extract/ok_field/done`，一键生成活动定义草稿并只读试跑。
- 失败归因面板 + 自动切连接器建议（如识别到 IDE 就切 IDE 引擎/适配器）。
- 生成后自动跑 fixture 回归。

### P3：生态与治理（长期）

- 受限脚本/插件 SDK 文档化，第三方也能写连接器与活动包。
- 活动包版本、签名、回滚；服务端活动包与本地定义统一视图。
- 活动失效监测：定时探测 + 接口/字段结构变化告警（提前发现站点改版）。

---

## 6. 明确不建议做的事

1. **不要追求「一份万能 JSON 覆盖 100% 活动」**。L4/L5 强行塞进 DSL 只会把 DSL 变成图灵完备的怪物（配置里写代码），比写 Python 更难维护。
2. **不要让 AI/规则直接生成可执行活动并自动领奖**。领奖是真实副作用；生成可以做草稿与建议，但必须经过「只读试跑 + 人工确认」。
3. **不要先做可视化流程图编排器**。活动流程线性为主，投入产出比低于把「输入/断言/试跑」做好。
4. **不要继续以「每个活动一个 Python 类」为主线扩张**。现存 15 个 Python 活动里，很大一部分工作是可复用的平台逻辑，应当上收。

---

## 7. 回答用户原问题（一句话版）

- **能抽象成超级通用架构吗？** 能，但不是「一个模板」，而是「账号/凭证层 + 平台连接器层 + 通用步骤原语层 + 声明式活动定义 + 少量扩展逃生舱」。现有代码已经走完了 60%（`ActivityContext`、步骤机、auth 插件、调试器），缺的是把平台能力沉淀成连接器、把定义能力补齐、把创建入口做成流水线。
- **能用一套流程自行填写吗？** 能，而且应该这么做：真正适合「填」的是**接口选择 + 字段点选 + 样本确认**，而不是手写 JSON。推荐的流程是「链接/录制 → 平台识别 → 接口点选 → 响应点选 → 只读试跑 → 发布」，目标是把新活动的接入从 200~900 行 Python 降到 20~80 行配置或一次向导点击。
- **现有活动脚本为何不好用？** 它只提供了「空白 JSON 编辑器 + 单步调试」，把「找接口、判成功、写断言、懂 DSL」这四件最难的事全留给了用户；同时 DSL 缺 `assert`、请求方法/签名扩展、动态列表与浏览器能力，遇到就退化成写 Python。

---

## 附：本调研涉及的关键文件

- `src/app/activities/configured_ide.py`：步骤机与大部 DSL 语义
- `src/app/activities/configured_http.py`：HTTP 引擎与凭证短路
- `src/app/activities/http_client.py`：请求定义、auth、文本解析、成功判定
- `src/app/activities/config_loader.py`：定义校验与热重载
- `src/app/activities/auth_plugins.py`：现有认证插件（仅 4 个）
- `src/app/activities/milo_common.py` / `kazan_common.py` / `xinyue_wpe_common.py` / `start_common.py` / `wechat_acs_common.py`：待上收的平台逻辑
- `src/app/ui/pages/activities_page.py`、`src/app/ui/form_editor.py`、`src/app/ui/script_guide.py`：现有编辑/调试/指南
- `docs/activity-generation/*.md`：手工生成活动的真实成本样本

---

## 8. 实验分支进展（`experiment/activity-platform`）

第一批 P0/P1 原型已在独立分支落地，入口见
[`experiments/activity_platform/README.md`](../experiments/activity_platform/README.md)：

- **连接器注册表**：`app/activities/platform/connectors.py`（9 个平台，按 URL 识别并声明凭证/默认认证/是否需浏览器）；
- **模板继承**：`platform/templates.py` + `template_library/*.json`，定义写 `extends` 即可继承公共字段，`request_defaults` 自动补给每个请求；
- **步骤原语**：`assert`、`while`、`readonly_only` 只读试跑已加入步骤机，既有定义行为不变；
- **生成向导**：`platform/wizard.py` 从录制样本生成带 `extends` 的定义草稿（分类查询/领取、推断成功判定与提取字段、自动生成断言）；
- **离线回放**：`platform/replay.py` 用录制样本驱动生成的定义，不发出真实请求；
- **第二批（HAR 导入 + 界面向导）**：`platform/har.py` 解析浏览器「另存为 HAR」并过滤静态资源/失败/重复请求；`app/ui/activity_wizard_dialog.py` 在「活动脚本」页「从录制生成」按钮打开向导，支持导入/粘贴 HAR、人工复核 query/claim 与抽取字段、生成并编辑草稿、只读试跑、保存为本地脚本；
- **第三批（真实活动 HAR 实测与修复）**：用当前在期活动「登仙录·鉴宝」（`https://dzhu.qq.com/fe/dnf/sword-campaign/dz_share/dz_fmbbu0ilmg1c/`）在无头浏览器真实录制 HAR，走「HAR 导入 → 平台识别 → 生成草稿 → 校验 → 只读回放」：修复了 POST 请求 query 串丢失（`?r=treasure/getInfo` 被塞进/丢掉）、multipart 请求体被误解析成边界垃圾参数、埋点/登录分析等噪音请求被当成候选（`ams.game.qq.com/log`、`/login/analysis`、`wuji_public` 等）、浏览器请求头（`HeadlessChrome` UA、`sec-*`）污染草稿，并新增 `zangyi`（dzhu.qq.com 助手藏易）连接器与 `zangyi_activity` 模板；只读试跑在全部步骤被跳过时会明确提示，而不是假装通过。实测匿名录制只能拿到只读查询 `getInfo`；写操作需要登录态录制，且 `zangyi` 的 `Clsq-Verify` 签名头尚未接入自动认证（模板已声明所需助手三件套凭证）。
- 演示：`uv run python experiments/activity_platform/demo.py`。该分支不改 `master`、不改版本号、不发布热更新。
