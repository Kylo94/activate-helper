# DNF WeGame 嘉年华活动生成记录

## 1. 原始链接与边界

- 原始 URL：`https://dnf.qq.com/cp/a20261102wegame/index.html`
- 页面标题：DNF福利嘉年华 / WeGame专属嘉年华重磅福利
- 活动时间：2026-12-01 10:00 — 2026-12-23 24:00（act.desc.js 为 2026-11-27 00:00 — 2026-12-23 23:59:59）
- 活动形态：传统 PC H5 + Milo（AMS 白模板）SDK，非 SPA；移动端会跳 `indexm.html`。
- 自动化范围：见面礼、6 项游园会任务硬币、10 档硬币兑换、4 档加倍奖励、每日幸运抽奖。
- 明确不做：邀请好友组队、接受/退出队伍、赛事 PK、手动变更角色、游戏内行为（通关副本等）本身。

## 2. 页面与前端资源清单

抓取命令：

```bash
uv run python .workbuddy/skills/dnf-activity-generator/scripts/fetch_activity_bundle.py \
  'https://dnf.qq.com/cp/a20261102wegame/index.html' \
  --out .codebuddy/dev-docs/wegame_analysis
```

落盘文件（均在 `.codebuddy/dev-docs/wegame_analysis/`，本地忽略）：

| 文件 | 作用 |
| --- | --- |
| `index.html` | 页面 DOM、5 个模块的按钮、活动规则 |
| `tgodp.js` | 业务逻辑：`ACT.config`（actId、token、`exchangeCoinNeed` 等）与所有 `ACT.event.*` |
| `event.js` | DOM click 绑定，按钮按下标映射到 `ACT.event.*` |
| `lottery.js` | 抽奖转盘动画，与业务接口无关 |
| `milo.gbk.min.js` | Milo SDK：`Milo.emit` → act.desc.js → amesvr 的完整链路 |
| `act.desc.js` / `act.desc.json` | 关键：活动真实 ID、AMS 网关、token→flowId 别名表 |

Milo 的活动描述文件 URL 由 SDK 拼出：

```
https://dnf.qq.com/comm-htdocs/js/ams/actDesc/548/10823922149596548/act.desc.js
```

其中 `548` 是 `actId` 后三位，`10823922149596548` 是页面上 `ACT.config.actId`。

## 3. 接口还原

### 3.1 Milo 调用链（静态还原）

1. `Milo.emit({actId, token, sData, openToOpen, success, fail})` 读取 `act.desc.js`。
2. `actInfo.alias[token]` 得到数字 flowId，如 `61rvRK → 1277885`。
3. `flowRet.iRet=0` 且 `modRet.ret=0` 才是业务成功；业务数据在 `details.jData`（绑定查询也可在顶层 `jData`）。
4. URL = `https://<sAmeMobileUrl>?sServiceType=dnf&iActivityId=1082548&sServiceDepartment=group_3_5&sSDID=...`。
5. POST 表单（`application/x-www-form-urlencoded`）包含公共参数与 `iFlowId`、`g_tk`、`sMiloTag`、`needGopenid=1`、`isPreengage=1`、`ams_targetappid`。

关键点：

- `actId=10823922149596548` 只用于定位 act.desc.js，**接口里的 `iActivityId` 是 `1082548`**。
- `sAccountType=7` → Milo 自动注入 `needGopenid=1`、`isPreengage=1`。
- `g_tk` 由 cookie `skey` 经 hash33 派生（复用项目 `calc_g_tk`）；无 skey 时 SDK 用默认 `a1b2c3`。
- `sMiloTag` 格式：`AMS-dnf-MMDDHHMMSS-6位随机-1082548-<flowId>`，仅流水号用途。

### 3.2 act.desc.js 关键字段

| 字段 | 值 |
| --- | --- |
| `iActivityId` | `1082548` |
| `sServiceType` | `dnf` |
| `sServiceDepartment` | `group_3_5` |
| `sAccountType` | `7` |
| `sSDID` | `76e8b7987d05775457790250647b961f` |
| `sAmePcUrl` / `sAmeMobileUrl` | `x6m5.ams.game.qq.com/ams/ame/amesvr` |
| `dtBeginTime` / `dtEndTime` | 2026-11-27 00:00 / 2026-12-23 23:59:59 |

### 3.3 token → flowId 与业务参数

| token | flowId | 用途 | sData |
| --- | --- | --- | --- |
| `Eryceg` | 1277876 | 查询绑定角色 | `{query: true}` |
| `GFcG5n` | 1277877 | 提交绑定角色（Milo 托管弹层，脚本不调用） | `{query: false}` |
| `61rvRK` | 1277885 | 初始化：`jHolds` / `iPoints` / `sInviteCode` | `{}` |
| `7MS7bL` | 1277890 | 领取见面礼 | `{}` |
| `duoztk` | 1277894 | 记录每日分享（任务6前置） | `{}` |
| `zu4Yuy` | 1277896 | 硬币兑换（10 档） | `{iTier: 0..9}` |
| `xzfnL9` | 1277897 | 幸运抽奖 | `{}` |
| `OMfxOG` | 1277898 | 加倍奖励（4 档） | `{iTier: 0..3}` |
| `fo1scb` / `ABU7xa` / `zSKvTx` / `zM8gF6` / `1yEA5C` / `ms7uXN` | 1278086–1278091 | 6 项游园会任务硬币，按下标一一对应 | `{}` |
| `iU5d2B` | 1278580 | 队伍信息（仅渲染头像昵称，脚本不需要） | `{}` |
| `3hzz1a` | 1278518 | 同步昵称头像（仅队伍展示，脚本不需要） | `{sNickName, sHeadUrl}` |
| `BBiEky` | 1279898 | 领奖记录查询（诊断用途） | `{iPageNow2, iPageSize2}` |

### 3.4 资格判据（来自 `tgodp.js:renderHolds`）

- `isUsed(hold)`：`iUsedNum > 0` 或 `iLeftNum <= 0`（`iLeftNum` 缺失时用 `iTotalNum`）。
- 资格 key：
  - 见面礼 `hold_total_welcome`
  - 任务 1–6：`hold_daily_loginCoin` / `hold_daily_taichuCopy` / `hold_daily6_shenyuanCopy` / `hold_thursday6_moshiluCopy` / `hold_saturday6_mixieerCopy` / `hold_daily_shareCopy`
  - 分享标记 `hold_daily_shareFlag`（`iUsedNum>0` 表示今日已分享）
  - 硬币兑换 `hold_total_ex_reward_0..9`
  - 加倍奖励 `hold_total_double_reward_0..3`
  - 抽奖剩余次数 `hold_daily_lottery.iLeftNum`
- 硬币门槛：兑换 `[300,600,900,1000,1500,2000,2500,3000,3500,4000]`，加倍 `[1000,3000,5000,6000]`。领取不消耗硬币。
- 抽奖奖品 packageId → 序号映射来自 `ACT.var.arrPackage`：`9060723/4/5/7/30/29/28/26 → 1..8`。

### 3.5 错误语义

| 返回 | 含义 | 处理 |
| --- | --- | --- |
| `flowRet.iRet=3 msg=error actid or flowid` | 公共参数未放在 POST body（只在 URL）或 g_tk 无效 | 服务端失败；脚本把公共参数同时放 URL 与 body |
| `flowRet.iRet=-3 msg=no g_tk` | g_tk 非法/缺失 | 由 skey 派生正确 g_tk |
| `modRet.ret=101 msg=请先登录` | 登录态失效 | `LOGIN_INVALID` |
| `modRet.ret=-9998/99998` 或「绑定角色」文案 | 未绑定/取消绑定弹层 | `NOT_ELIGIBLE` |
| 「操作过于频繁」等 | 风控 | `RISK_CONTROL`，整体中止 |
| 「已领取/已兑换/重复领取」等 | 幂等跳过 | 单项 `skipped`，继续后续步骤 |

## 4. 实调探测（只读/无效凭证）

使用无登录态请求探测 `x6m5.ams.game.qq.com/ams/ame/amesvr` 初始化流程：

| 参数组合 | 结果 |
| --- | --- |
| 只在 URL 带 `iActivityId/sServiceType`，body 缺公共参数 | `ret=3 error actid or flowid` |
| URL + body 都带公共参数，`g_tk=5381` | `ret=-3 no g_tk` |
| URL + body 都带公共参数，`g_tk=calc_g_tk('a1b2c3')` | `flowRet.iRet=0`，`modRet.ret=101 请先登录` |
| 加假 uin/skey 或假 QC cookie | 同上 `modRet.ret=101` |

结论：接口、参数与错误码链路已验证；**有副作用接口尚未用真实登录态端到端验证**（按用户要求统一留到后续集中测试）。

## 5. 实现形态决策

选择 Python 适配器，原因：

- 需要先查绑定角色，再初始化读取动态资格与积分，再按 6+10+4 组不同 token 分别领取；
- 资格判据、分享前置、硬币门槛、抽奖次数都依赖初始化返回；
- 需要单项跳过与错误分级，JSON 配置驱动无法表达。

## 6. 生成文件清单

| 文件 | 说明 |
| --- | --- |
| `src/app/activities/milo_common.py` | 新增：Milo/AMS 白模板公共协议层（cookie/g_tk、公共参数、响应解码、资格判定、错误分级） |
| `src/app/activities/builtin/dnf_wegame_carnival.py` | 新增：活动适配器 `dnf_wegame_carnival` |
| `src/app/activities/builtin/__init__.py` | 注册新活动 |
| `tests/test_dnf_wegame_carnival.py` | 新增：9 项测试 |
| `docs/activity-generation/dnf_wegame_carnival.md` | 本文档 |
| `README.md` / `docs/architecture.md` / `docs/cli-reference.md` | 索引、活动表与 CLI 说明同步 |
| `pyproject.toml` / `uv.lock` / `CHANGELOG.md` | 版本同步至 1.19.0 |

## 7. 测试与质量门

- `tests/test_dnf_wegame_carnival.py`：注册、完整领取、未绑定跳过、已领取跳过、登录失效、缺凭证短路、单项幂等跳过、风控中止、QC 凭证回退。
- 完整质量门：`pytest`、`ruff check .`、`mypy src`。

## 8. 限制与下一步

- 角色绑定走 Milo 托管弹层，角色查询串含 `ams_md5str/ams_checkparam`，纯 HTTP 无法复现；未绑定时脚本跳过并提示，请先在活动页手动绑定一次。
- 游园会任务 2–5 需要游戏内行为（通关太初之路/深渊/末世录/米歇尔），脚本只负责领取硬币，不会替玩家完成副本。
- 抽奖有副作用且每日次数有限；脚本按 `hold_daily_lottery.iLeftNum` 消耗，最多 20 次防跑飞。
- 真实登录态下的 `jHolds` 字段形态（尤其是 `hold_daily_shareFlag` 缺失时）仍需在集中测试中确认；如字段缺失，脚本按「未领取/未分享」保守处理。

## 9. 手写脚本要点

```text
act.desc.js  URL = https://dnf.qq.com/comm-htdocs/js/ams/actDesc/548/10823922149596548/act.desc.js
接口         POST https://x6m5.ams.game.qq.com/ams/ame/amesvr
URL query    sServiceType=dnf & iActivityId=1082548 & sServiceDepartment=group_3_5 & sSDID=76e8...
POST body    上述公共参数 + iFlowId=<alias[token]> + g_tk=hash33(skey)
             + e_code=0 & g_code=0 & eas_url=<页面URL> & eas_refer=
             + sMiloTag=AMS-dnf-MMDDHHMMSS-xxxxxx-1082548-<iFlowId>
             + needGopenid=1 & isPreengage=1 & ams_targetappid=wx59d0befe3cd8bedb
             + sData（如 query=true / iTier=0）
成功判据     flowRet.iRet == 0 且 modRet.ret == 0
数据位置     details.jData（绑定查询也可在顶层 jData）
流程顺序     bindQuery(1277876) → init(1277885) → welcome/share/tasks/exchange/double → lottery
```
