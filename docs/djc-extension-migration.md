# 道聚城扩展功能迁移核对（P1-7）

对照旧版 `djc_helper` v22.17.0 的道聚城（DJC / igw 接口）扩展能力，逐项核对"兑换 / 许愿 / 手游礼包 / 余额流水查询"的迁移可行性。核对基于旧版源码逐行分析，不触网、不修改环境。

## 结论速览

| 能力 | 旧版实现 | 新版状态 | 决策 |
| --- | --- | --- | --- |
| **余额查询** | `djc_helper.query_balance` → `app.bean.balance` | ✅ 已迁移为诊断活动 `djc_balance`；此前也用于登录态探测 | **已迁移**（本次） |
| DNF 聚豆兑换 | `exchange_djc_items` → `i_buy.cgi`（旧版注释"目前仍可用"） | ❌ 未迁移 | **暂不迁移**：需用户配置商品清单（iGoodsId/count/actionId 等），新版无此配置体系；且涉及真实消费，风险高 |
| 许愿（有理想任务） | `make_wish` → `app.demand.*` 四个接口 | ❌ 未迁移 | **暂不迁移**：硬编码依赖绑定王者荣耀且必须安卓渠道，限制多；旧版默认开启但实际多数账号无绑定会跳过 |
| 手游礼包（礼包达人） | `take_mobile_game_gift` → `app.package.*` | ❌ 未迁移 | **暂不迁移**：旧版源码有 `fixme` 标注"请求签名校验未通过"，可用性存疑 |
| 余额流水查询 | `query_money_flow` → `app.bean.water` | ❌ 未迁移 | **不迁移**：旧版主流程中两处调用均已注释，属死代码 |
| QQ 空间集卡 | `ark_lottery` | ❌ 未迁移 | **不迁移**：活动结束时间 2025-02-14，已入墓地 |

> 取舍原则：只迁移"只读、低风险、无需新增复杂用户配置"的能力。涉及真实消费（兑换）
> 或依赖额外账号绑定（许愿/手游礼包）的功能，需先有明确需求和可用性验证，避免移植一堆
> 跑不通或误消费的代码。

---

## 已迁移：余额查询活动 `djc_balance`

- 文件：`src/app/activities/builtin/djc_balance.py`
- 接口：`app.bean.balance`（复用 `build_balance_url` / `build_djc_headers` / `make_djc_sign_v2`）
- 依赖：QC 登录态（openid/access_token）；未导入时软跳过
- 行为：只读查询，解析 `balance`（当前余额）与 `allin`（历史累计获取），写入运行详情
- 默认不启用（诊断用途），手动执行：
  `uv run python -m app.cli run --account <id> --activity djc_balance`
- 单元测试：`tests/test_djc_balance.py`（成功解析 / 缺 QC 跳过 / 登录失效 / 网络异常 / 业务失败，5 项）

---

## 后续若要迁移其余能力的接口清单（供参考）

以下为旧版源码中核对到的确切接口与参数，供将来决策时直接取用。

### 兑换（DNF 旧接口）

- URL：`https://apps.game.qq.com/cgi-bin/daoju/v3/hs/i_buy.cgi`
- 关键参数：`iGoodsSeqId`、`iZone`（服务区）、`lRoleId`（角色 code）、`rolename`（URL 编码）、`iActionId=2594`、`_biz_code=dnf`、`g_tk`（由 skey 派生）
- Cookie：uin + skey（`base_cookies`），**不是** QC
- 配置：`config.toml` 的 `[[account_configs.exchange_items]]`，默认一项 `iGoodsId="753"`、`count=2`
- 旧版源码：`djc_helper.py:1123-1199`，注释明确"目前仍可用"

### 许愿

- 四个 igw service：
  - `app.goods.list`（查许愿道具）
  - `app.demand.user.demand`（查已有许愿）
  - `app.demand.delete`（删除已有许愿）
  - `app.demand.create`（提交许愿）
- Cookie：QC（openid/access_token）
- 硬编码：`bizCode="yxzj"`（王者荣耀），需绑定且非 iOS；`sGetterDream` 为固定文案
- 特判返回码：`-6114`（条件不满足）、`-8735`（业务未开放）
- 旧版源码：`djc_helper.py:938-1041`

### 手游礼包

- 接口：`app.package.list`（查礼包）、`app.package.receive`（领取）
- 关键参数：`bizcode`、`iruleId`、`sPartition`、`roleCode`、`sRoleName`、`channelID`、`platid`
- Cookie：QC
- 已知问题：旧版 `djc_helper.py:922-923` 的 `fixme` 注释——"请求签名校验未通过"，尚未解决

### 余额流水（不迁移）

- 接口：`app.bean.water`，参数 `starttime`/`endtime`（YYYYMMDDhhmmss，跨度约 5 个月）
- 调用点在旧版主流程中已注释（`djc_helper.py:773`、`787`），无配置开关

---

## 核对方法（可复现）

```bash
# 旧版接口定义
grep -n "balance\|money_flow\|exchangeItems\|query_wish\|package.receive" D:/Workspace/Documents/projects/djc_helper/urls.py
# 旧版实现
grep -n "def query_balance\|def exchange_djc_item\|def make_wish\|def take_mobile_game_gift" D:/Workspace/Documents/projects/djc_helper/djc_helper.py
# 新版已迁移活动
grep -rn "app.bean.balance\|djc_balance" D:/Workspace/Documents/projects/activate-helper/src/app/
```
