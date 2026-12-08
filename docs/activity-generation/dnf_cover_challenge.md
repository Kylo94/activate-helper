# DNF 井盖杯挑战赛活动生成记录

## 1. 原始输入与边界

- 原始链接：<https://dnf.qq.com/cp/a20261126covers/index.html>
- 页面标题：井盖杯挑战赛来袭；活动时间：2026-11-26 10:00:00 ~ 2026-12-27 23:59:59。
- 页面是传统 PC H5 + Milo（AMS 白模板），不是 SPA；核心脚本在 `js/tgodp.js`、
  `js/event.js`、`js/dataCfg.js`。
- 自动化范围：四周见面礼、每日/每周任务战令经验、每周重复任务经验、战令 1–30 级奖励。
- 不在范围内：游戏内 5 场决斗场/获胜/在线时长等行为、排行榜排名奖励、创建/邀请队伍、
  申请入队、领奖记录分页。组队等级奖励只在已有队伍且人数达标时领取，脚本不会替用户建队
  （页面明确提示「加入队伍后不可退出」）。

## 2. 抓取与前端资源

机械抓取命令：

```bash
uv run python .workbuddy/skills/dnf-activity-generator/scripts/fetch_activity_bundle.py \
  'https://dnf.qq.com/cp/a20261126covers/index.html' \
  --out .codebuddy/dev-docs/covers_analysis
```

关键资源：

| 文件 | 作用 |
| --- | --- |
| `index.html` | 页面结构、按钮 id、活动时间窗、Milo SDK 引用 |
| `js/tgodp.js` | `ACT.config`、`ACT.fun.submitFlow()`、全部 `ACT.event.*` 领取动作 |
| `js/event.js` | 按钮事件绑定 |
| `js/dataCfg.js` | 排行榜职业映射，与领取链路无关 |
| `milo.gbk.min.js` | Milo SDK；`actDesc` URL 由 `actId` 后三位拼出 |
| `act.desc.js` / `act.desc.json` | 真正的 `iActivityId`、SDID、AMS 网关、token→flowId 别名 |

Milo 描述文件地址不是硬编码目录号，而是取 `actId` 后三位：

```text
https://dnf.qq.com/comm-htdocs/js/ams/actDesc/469/10778389173494469/act.desc.js
```

其中：

- `iActivityId = 1077469`
- `sServiceType = dnf`
- `sServiceDepartment = group_3_5`
- `sSDID = 11c563446a20fcfd19ab984674991abf`
- `sAmePcUrl = sAmeMobileUrl = x6m5.ams.game.qq.com/ams/ame/amesvr`

页面里的 `ACT.config.actId = 10778389173494469` 只用于定位描述文件，**不能**作为
`iActivityId` 直接请求。

## 3. 接口还原

### 3.1 请求格式

`Milo.emit({actId, token, sData})` 最终会按 `act.desc.js -> alias[token]` 换成数字
flowId，然后向 `amesvr` POST 表单。请求 URL/body 都要带公共参数（只在 URL 带会返回
`ret=3 error actid or flowid`）：

```text
POST https://x6m5.ams.game.qq.com/ams/ame/amesvr
  ?sServiceType=dnf&iActivityId=1077469&sServiceDepartment=group_3_5
  &sSDID=11c563446a20fcfd19ab984674991abf

body:
  sServiceType=dnf
  iActivityId=1077469
  sServiceDepartment=group_3_5
  iFlowId=<数字 flowId>
  g_tk=<由 skey 经 hash33 派生>
  e_code=0
  g_code=0
  eas_url=https%3A%2F%2Fdnf.qq.com%2Fcp%2Fa20261126covers%2Findex.html
  eas_refer=
  sMiloTag=AMS-dnf-MMDDHHMMSS-6随机-1077469-<flowId>
  needGopenid=1
  isPreengage=1
  ams_targetappid=wx59d0befe3cd8bedb
  <sData 按键值展开>
```

鉴权使用 QQ 主态 `uin/skey`（或 QC 互联 `acctype=qc; appid=101491592; openid; access_token`）。
`Referer` / `Origin` / `eas_url` 必须是本活动页；为此本轮给公共层
`milo_common.call()` 增加了 `page_url` 参数，避免沿用 WeGame 活动的页面地址。

### 3.2 flow 清单

| token | flowId | 用途 | sData |
| --- | --- | --- | --- |
| `Y4oZxH` | 1275392 | 查询绑定角色 | `query=true` |
| `TU99yr` | 1275393 | 托管弹层提交绑定（脚本不调用） | `query=false` |
| `bbd66d` | 1275385 | 初始化资格与经验 | 空 |
| `UszQuj` | 1276599 | 四周见面礼 | `rewardId=1..4` |
| `ysn4Bv` | 1276601 | 排行榜奖励（页面已注释，脚本不调用） | 空 |
| `oSIie7` | 1276603 | 每日任务1 登录一次游戏 | 空 |
| `muEC8h` | 1276604 | 每日任务2 在线 30 分钟 | 空 |
| `JSP07E` | 1276605 | 每日任务3 消耗 50 疲劳值 | 空 |
| `bGgcrb` | 1276606 | 每日任务4 完成 1 次决斗场 | 空 |
| `Y2MZNu` | 1276610 | 每周任务1 公平决斗场 10 次 | 空 |
| `zHKHyY` | 1276614 | 每周任务2 斗神决斗场 10 次 | 空 |
| `7TaX5H` | 1276615 | 重复任务3 公平决斗场胜 5 次 | 空 |
| `XzIh6l` | 1276647 | 重复任务4 斗神决斗场胜 5 次 | 空 |
| `7Dj9yv` | 1276935 | 创建队伍（脚本不调用） | 空 |
| `ycYwfW` | 1276938 | 查询队伍 | 空 |
| `Avw2QF` | 1276936 | 申请加入队伍 | `sInviteCode` |
| `jqopdR` | 1276937 | 申请记录 | `page/pageSize` |
| `e6ln76` | 1276939 | 同意入队申请 | `applyId` |
| `KG8m0l` | 1277531 | 领奖记录 | `iPageNow2/iPageSize2` |
| `QZYYz0` | 1276940 | 战令 1–10 级奖励 | `rewardId=1..10` |
| `dETfcO` | 1279795 | 战令 11–20 级奖励 | `rewardId=11..20` |
| `QAPub0` | 1279796 | 战令 21–30 级奖励 | `rewardId=21..30` |

### 3.3 初始化返回与状态语义

`flow 1275385` 的业务数据在 **`modRet.jData`** 下（真实网关实测形态，顶层无
`details`，早期静态逆向写成 `details.jData` 是错的，曾导致 `jHolds` 全读空、
资格与经验判断失效；`milo_common.jdata()` 已改为按 `modRet.jData` →
`details.jData` → 顶层 `jData` 顺序取第一个非空 dict）。关键字段：

- `jHolds`：资格字典，键与页面按钮一一对应
  - `total_all_reward_1..4`：四周见面礼，`iUsedNum>0` 已领
  - `daily_task1..4`、`week_wtask1..2`：每日/每周任务经验，`iUsedNum>0` 已领
  - `week_wtask3..4`、`week_wtask_dedup`：重复任务剩余次数，二者任一 `iLeftNum<=0`
    即本周上限
  - `total_team`：是否已组队；`teamList`：队伍成员列表
  - `total_lv_1..30`：战令等级奖励，`iUsedNum>0` 已领
- `totalUexp`：累计战令经验；`uexp`：本周经验
- `inviteCode`、`isCaptain`、`teamList`：队伍信息

经验门槛：每级 1000 经验；每日任务 +50、每周任务 +200、重复任务 +100。
等级解锁：单人 1–10 级，2 人队 11–20 级，3 人队 21–30 级。

错误语义：

| 条件 | 处理 |
| --- | --- |
| `flowRet.iRet != 0` 或 `modRet.ret != 0` | 失败，按 `milo_common.classify_error()` 分级 |
| `modRet.ret = 101` / 文案含「请先登录」 | `LOGIN_INVALID`，整轮中止 |
| `99998` / 绑定角色文案 | `NOT_ELIGIBLE`，整轮中止并提示先绑定角色 |
| 文案含「已领取/已兑换/重复领取/已达上限」 | `ALREADY_DONE`，单项跳过 |
| 文案含「未完成/未达到/次数不足/活动已结束/领取已结束」等 | `NOT_ELIGIBLE`，单项跳过 |
| 文案含「暂未开放/尚未开放/未开放领取/未到领取时间」 | `NOT_ELIGIBLE`，单项跳过（分周奖励未到开放时间） |
| 文案含「操作频繁/请求过快」 | `RISK_CONTROL`，整轮中止 |
| 其他 | `SERVER`，整轮中止 |

## 4. 实现形态决策

选择 **Python 适配器**（`dnf_cover_challenge`）：

- 需要按 `jHolds` 动态判断 40+ 个资格项，并保持页面领取顺序；
- 重复任务有共享次数上限，战令等级有经验门槛和队伍人数门槛；
- 需要复用 `milo_common.py` 的 cookie/g_tk、公共参数与错误分级；
- 绑定角色查询/跳过逻辑与 WeGame 嘉年华一致，但活动 ID、SDID、页面地址、flow 全不同。

## 5. 生成文件清单

- `src/app/activities/builtin/dnf_cover_challenge.py`：活动适配器
- `src/app/activities/builtin/__init__.py`：注册活动
- `src/app/activities/milo_common.py`：新增 `page_url` 参数；补充未达成/活动结束类错误文案
- `tests/test_dnf_cover_challenge.py`：14 项测试（含两个根因回归）
- `docs/activity-generation/dnf_cover_challenge.md`：本文档
- `README.md`、`docs/architecture.md`、`docs/cli-reference.md`：索引与说明同步

## 6. 测试与实调结果

- 纯只读探测：用无效 skey 请求 `iFlowId=1275385`，返回
  `flowRet.iRet=0`、`modRet.ret=101 非常抱歉，请先登录！`，说明活动/流程配置与请求格式正确。
- 真实账号只读初始化（2026-12-08）：`modRet.jData` 返回 `jHolds` 45 项、
  `totalUexp=150`、`uexp=150`、`teamList` 2 人，与静态逆向字段名完全一致。
- 真实账号端到端领取（2026-12-08）：第1/2周见面礼「领取已结束」、第3周「未满足」、
  第4周「未开放」均软跳过不中断；成功领取每日任务2/3 经验各 +50（服务端回
  「经验值 50个」）；每日任务4、每周任务1/2、重复任务因游戏内行为未达成软跳过。
- 单元测试覆盖：正常领取与经验累计、未绑定角色跳过、全部已领取跳过、登录失效、缺凭证、
  条件未达软跳过、风控中止、队伍人数限制等级、flow 选择、QC 凭证回退，以及本轮两个
  根因回归（`modRet.jData` 解析、第4周未开放软跳过、「暂未开放」错误分级）。
- 质量门：完整 pytest、ruff、mypy strict 全绿（具体数字见发布提交）。

## 7. 限制与下一步

- 游戏内任务行为、5 场决斗场条件、组队邀请/入队审批、排行榜奖励不在自动化范围。
- 绑定角色依赖 Milo 托管弹层（`ams_md5str/ams_checkparam`），纯 HTTP 无法复现；
  未绑定时脚本返回 `NOT_ELIGIBLE` 并提示先在活动页绑定。
- 战令 11–30 级需要活动页已有 2/3 人队伍；脚本读取 `teamList` 判断解锁上限，不会建队。
- 见面礼按官网四周开放时间窗领取（第1周 11/26、第2周 11/30、第3周 12/7、第4周 12/14），
  未到开放时间的周次只记「尚未开放」软跳过、不发请求；已过开放期的周次即便服务端返回
  「领取已结束」也只跳过，不影响其余任务。
- 真实账号已验证领取链路可用；经验是否到账取决于游戏内行为（在线时长、决斗场次数等），
  这些条件未达成时服务端返回「未满足领取条件」，脚本逐项软跳过并在详情里写明。

## 8. 手写脚本要点

1. 从 `actId` 后三位拼 `act.desc.js` URL，解析 `alias` 得到数字 flowId，不要直接写死
   `ACT.config.actId`。
2. 请求 URL 与 body 都要带 `sServiceType/iActivityId/sServiceDepartment`，并按活动传
   `sSDID`；`eas_url`/`Referer` 指向本活动页。
3. `g_tk` 由 skey 做 hash33；QC 登录时 Milo 默认用 `a1b2c3` 计算。
4. 先查绑定角色，再初始化；`jHolds` 中字段缺失时不要误判为「已用尽」。
5. 每项领取失败先按错误文案判断是否跳过，不要因为一项未达成中断整轮。
6. 重复任务与战令等级都要在脚本内累计经验/次数，因为服务端 `jHolds` 只在初始化时拉取一次。
