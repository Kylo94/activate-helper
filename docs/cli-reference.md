# CLI 命令参考

所有命令形式：`uv run python -m app.cli <command> [options]`（安装后也可用 `uv run dnf-helper`）。返回 [README](../README.md)。

## 命令总览

| 命令 | 作用 | 主要参数 |
| --- | --- | --- |
| `init` | 初始化本地数据库 | — |
| `qr-login` | QQ 主态扫码登录并保存账号 | `--name` 或 `--account` 二选一（`--account` 用于失效重登到已有账号），`--timeout` 默认 300 秒；`--http` 走纯 HTTP 扫码（二维码存当前目录 `qq_main_qr.png`，无需浏览器），不加则用浏览器扫码 |
| `import-cookie` | 从浏览器 Cookie 导入 | `--name` 必填，`--cookie` 必填，`--uin` 可选 |
| `qc-login` | 扫码补充道聚城 QC 凭证 | `--account` 必填，`--timeout` 默认 300 秒；`--http` 走纯 HTTP 扫码（只写 openid/access_token，保留已有道域 skey），不加则走浏览器并写入道域 skey |
| `qc-import` | 手动合并 QC 凭证 | `--account`、`--cookie` 必填 |
| `qc-clear` | 清除账号 QC 凭证 | `--account` 必填 |
| `credential-set` | 写入扩展凭证（助手/心悦/论坛） | `--account`、`--key`、`--value` 必填 |
| `credentials` | 列出账号扩展凭证（值脱敏） | `--account` 必填 |
| `credential-clear` | 删除一条扩展凭证 | `--account`、`--key` 必填 |
| `login-mode` | 查看/设置登录方式与自动重登密码 | `--account` 必填；`--mode` / `--password` / `--clear-password` 可选 |
| `helper-link-import` | 从助手分享链接导入 helper 三件套 | `--account`、`--url` 必填 |
| `helper-cdp-import` | 实验性：从助手 WebView 抓取票据（多数 release 版不可用） | `--account` 必填，`--timeout` 默认 120 秒，`--adb` 可选 |
| `bbs-login` | 浏览器登录论坛并写入 `bbs_cookie` | `--account` 必填，`--timeout` 默认 300 秒 |
| `xinyue-login` | 浏览器扫码心悦页面并写入票据 | `--account` 必填，`--timeout` 默认 300 秒 |
| `accounts` | 列出全部账号 | — |
| `account-remove` | 删除账号及其登录态、凭证、开关、记录 | 位置参数 `account_id` |
| `verify` | 探测 skey / 道聚城 QC / 助手三套登录态是否有效 | `--account` 必填 |
| `activities` | 列出所有活动（含不可用及原因，以及从服务端同步缓存到本地的活动） | — |
| `activity-enable` | 为账号启用活动 | `--account`、`--activity` 必填 |
| `activity-disable` | 为账号关闭活动 | `--account`、`--activity` 必填 |
| `activity-extra` | 设置/查看账号某活动的额外参数 | `--account`、`--activity` 必填；`--json` 传 JSON 对象则写入，不传则查看 |
| `run` | 执行活动 | `--account` 或 `--all` 二选一必填，`--activity` 可选 |
| `records` | 查看运行记录 | `--limit` 默认 20 |
| `records-clear` | 清理运行记录 | `--account` 可选，不填清全部 |
| `ui` | 启动 Web UI | `--host` 默认 `0.0.0.0`，`--port` 默认 8080（被占用时自动向上找空闲端口，实际端口见启动日志），`--show` 自动开浏览器 |
| `desktop` | 启动桌面设置面板（tkinter，与打包版双击一致） | —；窗口居中显示，圆角现代控件；面板「启动服务」在后台拉起 Web UI（不弹浏览器、不弹引导弹窗，按钮就地变绿并变「打开应用主页」），常驻版本与服务状态带 + 侧栏分级目录（常用：服务与更新；计划任务：定时领取 / 启动选项；诊断：运行环境 / 浏览器内核）+ 最近更新时间摘要；「后台运行」勾选（显示「✓」对号）时退出会询问是否同时关闭后台服务（选「否」最小化到任务栏、服务继续跑；未勾选则直接关闭服务并彻底退出），重开可识别并停止；「更新」卡片带进度条检测/下载客户端热更新与活动脚本包，显示「主服务：后台运行中 / 未启动」，环境检测显示服务端口状态（占用时提示将自动改用） |
| `license-activate` | 用激活码为账号激活授权 | `--account`、`--code` 必填 |
| `license-status` | 查看账号授权状态 | `--account` 可选，不填则列出全部 |
| `activities-sync` | 从授权服务器同步收费活动，逐阶段打印进度并清理已过期缓存 | `--account` 可选，不填则取第一个有有效授权的账号 |

## 账号与活动开关

```bash
uv run python -m app.cli accounts               # 列出账号
uv run python -m app.cli account-remove 1       # 删除账号

uv run python -m app.cli activities             # 列出可用活动
uv run python -m app.cli activity-enable --account 1 --activity dnf_luodiye
uv run python -m app.cli activity-disable --account 1 --activity dnf_luodiye
```

**没有启用记录的活动不会执行**（`run --account` 和 `run --all` 都遵守这个规则）；用 `--activity` 显式指定时不受开关限制。

**活动级额外参数**：某些自定义活动需要账号专属参数（如兑换商品 ID），可用 `activity-extra` 设置，执行时以 `activity_extra.<key>` 注入上下文凭证：

```bash
uv run python -m app.cli activity-extra --account 1 --activity my_exchange \
  --json '{"goods_id": "753", "count": 2}'
uv run python -m app.cli activity-extra --account 1 --activity my_exchange  # 查看
```

`activities` 会列出全部活动并标注可用性；`unavailable_reason` 非空或 JSON 里设了 `disabled=true` 时显示不可用且无法运行。当前 20 个活动中，仅 `dnf_lucky_coin`（土罐的幸运金币，时间窗已过且 `disabled=true`）不可用，其余可用；`dnf_recall_guide`（回流引导秘籍）原按推断时间窗标为不可用，用户实测右侧挂件仍可领取，已改为长期有效；`dnf_column_subscribe`（专栏订阅有礼）需助手三件套与道聚城绑定角色，`dnf_miracle_gift`（神迹冒险家见面礼）需心悦/道聚城票据或 QQ 登录态，`kazan_milestone`（卡赞预约里程碑）需道聚城 QQ 互联票据、已预约并绑定端游/手游角色，`wechat_circle_signin`（微信游戏圈签到有礼）需 `wechat_game_url` 凭证；微信侧 QQ 互联授权需先在微信内授权一次，之后脚本会用道聚城绑定角色自动完成绑定并领奖；`start_dnf_cloud_welfare`（START DNF云游戏福利）需 `start_token` 凭证，任务与抽奖流程会从活动配置动态读取；`xinyue_shangguang_cup`（心悦赏光杯）需 `xy_openid`/`xy_token` 或 QQ 主态登录态，领取 flow 从资格列表动态读取；`xinyue_carnival`（心悦嘉年华）同样需 `xy_openid`/`xy_token` 或 QQ 主态登录态，从资格列表领取 `total=1` 的专属礼礼包，按 flow 黑名单排除幸运转盘/积分池/报名任务。`dnf_wegame_carnival`（DNF WeGame嘉年华）走 Milo/AMS 白模板 amesvr，需 QQ 主态 skey（或 QC 互联凭证）且已在活动页绑定角色；见面礼/任务/兑换/加倍/抽奖流程由 act.desc.js 的 token 映射得到。`dnf_cover_challenge`（DNF井盖杯挑战赛）同样走 Milo/AMS 白模板，需 QQ 主态 skey（或 QC 互联凭证）且已在活动页绑定角色；脚本按资格领取四周见面礼、任务经验与战令奖励，11–30 级需活动页已有对应人数队伍。

## 执行与运行记录

```bash
uv run python -m app.cli run --account 1 --activity dnf_luodiye  # 指定账号+活动
uv run python -m app.cli run --account 1                          # 账号的全部已启用活动
uv run python -m app.cli run --all                                # 所有账号的已启用活动

uv run python -m app.cli records --limit 50
uv run python -m app.cli records-clear --account 1
```

> **执行前自动预检登录态**：每个账号在开始前做一次只读探测（与 `verify` 命令同款）。服务端明确判定失效时，若 `hybrid` / `auto_login` 已保存 QQ 密码会先尝试一次后台账密重登并复验；仍失败则跳过该账号的全部活动并给出重登引导，不会让每个活动各自报业务错误；未导入 QC 或网络异常导致的「无法判定」不拦截，避免误杀纯凭证类活动。后台任务无人值守，不会弹二维码。预检结果按账号缓存，批量执行只探测一次。Web UI 的批量执行同样适用，失效账号显示 🔒 标记。

一次执行 = 一条 `RunRecord`，字段含义：

| 字段 | 说明 |
| --- | --- |
| `status` | `running` / `success` / `skipped`（已领取、条件未达等可预期跳过）/ `failed` |
| `category` | 失败分类：`login_invalid`、`risk_control`、`not_eligible`、`server`、`network`、`internal`、`already_done` |
| `message` | 用户可读结论，最多 2000 字符；失败前的已完成步骤会附在后面 |

失败语义有两种，写新活动时必须遵守：

- **短路返回** `ActivityResult(False, ...)`：一个业务请求都没发、因配置/账号状态不该继续，算失败。
- **抛出** `ActivityError`：请求已发出、服务端明确拒绝，由 runner 按 `kind` 分类落库。

一个容易踩的点：**配置里的「跳过」场景（未导入 QC、未绑定角色、不在活动时间窗）当前按 `success=True` 返回**，所以在运行记录里算成功。要统计「真实领取成功数」时需注意区分 `message`。
