# CLI 命令参考

所有命令形式：`uv run python -m app.cli <command> [options]`（安装后也可用 `uv run dnf-helper`）。返回 [README](../README.md)。

## 命令总览

| 命令 | 作用 | 主要参数 |
| --- | --- | --- |
| `init` | 初始化本地数据库 | — |
| `qr-login` | QQ 主态扫码登录并保存账号 | `--name` 或 `--account` 二选一（`--account` 用于失效重登到已有账号），`--timeout` 默认 300 秒；`--http` 走纯 HTTP 扫码（二维码存当前目录 `qq_main_qr.png`，无需浏览器），不加则用浏览器扫码（需浏览器内核，缺失时提示安装方式：启动器或 `browser-kernel --install`，不自动下载） |
| `import-cookie` | 从浏览器 Cookie 导入 | `--name` 必填，`--cookie` 必填，`--uin` 可选 |
| `qc-login` | 扫码补充道聚城 QC 凭证 | `--account` 必填，`--timeout` 默认 300 秒；`--http` 走纯 HTTP 扫码（只写 openid/access_token，保留已有道域 skey），不加则走浏览器并写入道域 skey |
| `qc-import` | 手动合并 QC 凭证 | `--account`、`--cookie` 必填 |
| `qc-clear` | 清除账号 QC 凭证 | `--account` 必填 |
| `credential-set` | 写入扩展凭证（助手/心悦/论坛） | `--account`、`--key`、`--value` 必填 |
| `credentials` | 列出账号扩展凭证（值脱敏） | `--account` 必填 |
| `credential-clear` | 删除一条扩展凭证 | `--account`、`--key` 必填 |
| `login-mode` | 查看/设置登录方式与自动重登密码 | `--account` 必填；`--mode` / `--password` / `--clear-password` 可选 |
| `helper-link-import` | 从助手分享链接导入 helper 三件套 | `--account`、`--url` 必填 |
| `helper-login` | QQ 扫码登录 DNF 助手并写入 `helper_userId`/`helper_token`/`helper_roleId`（纯 HTTP，二维码存当前目录 `helper_qr.png`） | `--account` 必填，`--timeout` 默认 180 秒 |
| `helper-renew` | 用已保存的 QQ Connect 票据静默续期助手 `userId/token`，无需重扫 | `--account` 必填 |
| `scan-roles` | 自选大区：并发扫描 DNF 全区角色并可设为账号默认角色 | `--account` 必填；`--region` / `--role-id` / `--workers` 可选 |
| `role-set` | 手动设置或清除账号默认大区/角色 | `--account` 必填；`--role-id`、`--service-id` 等或 `--clear` |
| `role-show` | 查看账号默认大区/角色 | `--account` 必填 |
| `helper-cdp-import` | 实验性：从助手 WebView 抓取票据（多数 release 版不可用） | `--account` 必填，`--timeout` 默认 120 秒，`--adb` 可选 |
| `bbs-login` | 登录论坛并写入 `bbs_cookie`（复用已存 Cookie 与主态静默登录，失败才浏览器扫码） | `--account` 必填，`--timeout` 默认 300 秒；需浏览器内核时提示安装方式（启动器或 CLI） |
| `colg-login` | QQ 扫码登录 COLG 并写入 `colg_cookie`（Web UI 账号页改为页面内投屏二维码，见 [登录流程速查](login-guide.md)） | `--account` 必填，`--timeout` 默认 300 秒；`--http` 走无头二维码投屏（`colg_qr.png`，不弹外部浏览器），均需浏览器内核 |
| `xinyue-login` | 扫码心悦页面并写入票据（优先复用已有道聚城票据） | `--account` 必填，`--timeout` 默认 300 秒；需浏览器内核时提示安装方式（启动器或 CLI） |
| `start-login` | QQ 扫码登录 START 云游戏并写入 `start_token`（纯 HTTP，二维码存当前目录 `start_qr.png`） | `--account` 必填，`--timeout` 默认 180 秒 |
| `accounts` | 列出全部账号 | — |
| `account-remove` | 删除账号及其登录态、凭证、开关、记录 | 位置参数 `account_id` |
| `verify` | 探测 skey / 道聚城 QC / 助手三套登录态是否有效 | `--account` 必填 |
| `activities` | 列出所有活动（含不可用及原因，以及从服务端同步缓存到本地的活动） | — |
| `activity-enable` | 为账号启用活动 | `--account`、`--activity` 必填 |
| `activity-disable` | 为账号关闭活动 | `--account`、`--activity` 必填 |
| `activity-extra` | 设置/查看账号某活动的额外参数 | `--account`、`--activity` 必填；`--json` 传 JSON 对象则写入，不传则查看 |
| `run` | 执行活动 | `--account` 或 `--all` 二选一必填，`--activity` 可选；`--catch-up` 当天补跑（今天尚未成功执行过才执行一次，同一天去重） |
| `daily-status` | 查看最近 3 天执行记录与今天是否待补跑 | `--account` 可选，不填则查看全部账号 |
| `chronicle-partners` | 查看本机编年史搭档状态并按账号顺序两两互绑（写入 `activity_extra.partner_user_id`） | 默认只预览；`--apply` 才写入 |
| `records` | 查看运行记录 | `--limit` 默认 20 |
| `records-clear` | 清理运行记录 | `--account` 可选，不填清全部 |
| `ui` | 启动 Web UI | `--host` 默认 `127.0.0.1`（`0.0.0.0` 等非回环监听自动启用访问口令鉴权），`--port` 默认 8080（被占用时自动向上找空闲端口，实际端口见启动日志），`--show` 自动开浏览器；回环监听时另在 `0.0.0.0:<端口+1>` 起仅含扫码回填路由的小监听（`DNF_SHARE_RELAY_PORT` 可指定端口） |
| `desktop` | 启动桌面设置面板（tkinter，与打包版双击一致） | —；窗口居中显示（700×580），圆角现代控件；面板「启动服务」在后台拉起 Web UI（不弹浏览器、不弹引导弹窗，按钮就地变绿并变「打开应用主页」），常驻版本与服务状态带 + 侧栏分级目录（常用：服务与更新；计划任务：定时领取 / 启动选项；诊断：运行环境 / 管理内核 / 数据目录）+ 最近更新时间摘要，导航项优先布局、不会被底部摘要挤出；「后台运行」勾选（显示「✓」对号）时退出会询问是否同时关闭后台服务（选「否」驻留系统托盘（不支持时回退任务栏最小化，托盘右键可立即补跑）、服务继续跑；未勾选则直接关闭服务并彻底退出），重开可识别并停止；「更新」卡片带进度条与一行简短更新内容检测/下载客户端热更新与活动脚本包，下载完成后出现「重启客户端」按钮，显示「主服务：后台运行中 / 未启动」，环境检测显示服务端口状态（占用时提示将自动改用）；「管理内核」支持已安装系统浏览器切换与独立内核后台下载，显示进度并复核安装；「数据目录」显示占用、检查旧版本/重复数据并支持迁移与勾选清理 |
| `license-activate` | 用激活码为本机激活授权（只绑定机器码，不需要 QQ） | `--code` 必填 |
| `license-status` | 查看本机授权状态（优先机器码授权，兼容旧版按 QQ 保存的授权） | — |
| `activities-sync` | 从授权服务器同步收费活动，逐阶段打印进度并清理已过期缓存（使用本机授权） | — |
| `client-update` | 从授权服务器下载并校验客户端源码热更新包（免费、无需授权；原子写入用户目录，重启生效；旧内核需整包升级时给出明确提示） | — |
| `browser-kernel` | 检测浏览器内核；缺失返回码 2，仅 `--install` 才显式下载安装（与启动器同源显示下载源、速度、进度） | `--install` 可选 |
| `data-status` | 只读查看数据目录占用、顶层条目与可清理的冗余项 | — |
| `data-clean` | 清理数据目录冗余项；默认只预览 | `--key` 可重复指定清理项；`--apply` 才真正删除 |
| `data-migrate` | 迁移数据目录：在 `--target` 文件夹下新建 `.dnf-helper` 子目录再复制校验并切换，不与目标文件夹原有文件混合；旧目录保留可回退；执行前先停后台服务 | `--target` 必填，存放位置的文件夹（实际数据目录为 `<target>/.dnf-helper`） |
| `data-set-dir` | 只重新指定数据目录（不复制旧数据）：用于迁移时选错位置后修正；新目录为空则全新启动（账号/登录态需重新配置），已有 `.dnf-helper` 数据则直接沿用；旧目录数据不删除，重启服务后生效 | `--target` 必填，存放位置的文件夹（实际数据目录为 `<target>/.dnf-helper`） |
| `schedule` | 定时领取：设置/取消/查看每日自动执行（与桌面启动器同一套系统任务：Windows 计划任务 / macOS launchd / Linux crontab，到点执行 `run --all --catch-up`，今天错过时当天可补跑） | `schedule set --time HH:MM`（默认 `08:00`）、`schedule status`、`schedule remove` |
| `doctor` | 运行诊断（只读）：版本与运行形态、数据目录及其来源、数据库、浏览器内核、本机授权、客户端热更新、定时领取、开机自启、活动数量与服务端口 | — |

## 无启动器环境运维（源码 / Docker / Linux 无桌面）

桌面启动器里的功能在无启动器环境下都有等价入口：Web UI 右上角「维护」弹窗（版本、数据目录、内核、授权激活、同步活动包、下载客户端热更新）与下列 CLI 命令。

| 启动器功能 | 无启动器替代方式 |
| --- | --- |
| 授权激活 / 查看状态 | `license-status`、`license-activate --code DH-XXXX-XXXX-XXXX`；或 Web UI 右上角「维护」弹窗 |
| 活动包更新 / 客户端热更新 | `activities-sync`、`client-update`；或 Web UI「维护」弹窗（活动包同步后立即生效；热更新下载后重启生效，Docker 执行 `docker compose restart`） |
| 浏览器内核下载 | `browser-kernel --install`；容器内没有图形界面，纯 HTTP 扫码不需要内核 |
| 定时领取 / 开机自启 | `schedule set --time 08:00`、`schedule status`、`schedule remove`（复用启动器同一套系统任务）；无桌面 Linux 的常驻 Web UI 用 systemd 用户单元模板 `packaging/dnf-helper.service`，或用 `@reboot` cron，见 [定时执行指南](scheduling.md) |
| 数据目录迁移 / 清理 | `data-status`、`data-clean`、`data-migrate --target ...`、`data-set-dir --target ...` |
| 环境诊断 / 排障 | `doctor`（一次输出全部只读诊断项与下一步建议） |

```bash
uv run python -m app.cli doctor
uv run python -m app.cli schedule set --time 08:00
uv run python -m app.cli schedule status
uv run python -m app.cli schedule remove
```

> Docker 容器内由 `boot_main` 启动，支持客户端热更新与活动包同步；容器无图形界面，账号页会自动隐藏「备用：浏览器扫码」等有头浏览器入口，只保留纯 HTTP 扫码、二维码投屏与手工导入。数据目录持久化到 `/data` 并设置 `DNF_USER_DATA_DIR=/data`，服务随容器自动重启（`restart: unless-stopped`）。

## 浏览器内核与数据目录

Web 与 CLI 中需要浏览器内核的登录入口（QQ 主态/道聚城「备用：浏览器扫码」、论坛、心悦、COLG、账密登录）都**只检测、不自动下载**：缺失时按运行形态提示安装方式——打包桌面版回启动窗口（登录器）的「诊断 → 管理内核」页，或 Web UI 顶栏「管理内核」；源码 / Docker / Linux 无桌面等无启动器环境提示执行 `browser-kernel --install`。CLI 也可用 `browser-kernel` 只读检测（未安装返回码 2），或显式执行 `browser-kernel --install` 安装。

CLI 与 Web UI 启动时会先读取 `launcher-prefs.json` 里的 `data_dir` 偏好，与桌面启动器共用同一数据目录（无启动器的容器 / 服务器仍用 `DNF_USER_DATA_DIR`、`DNF_DATABASE_URL` 等环境变量指定）。

```bash
uv run python -m app.cli browser-kernel          # 只读检测
uv run python -m app.cli browser-kernel --install  # 显式下载安装（显示源/速度/进度）
uv run python -m app.cli data-status             # 查看数据目录占用与冗余
uv run python -m app.cli data-clean              # 预览将清理的冗余项
uv run python -m app.cli data-clean --apply      # 真正清理
uv run python -m app.cli data-migrate --target /path/to/parent  # 迁移到 /path/to/parent/.dnf-helper
uv run python -m app.cli data-set-dir --target /path/to/parent  # 只重新指定数据目录（不复制数据）
```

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

`activities` 会列出全部活动（含从授权服务端同步缓存到本地的活动）并标注可用性；`unavailable_reason` 非空或 JSON 里设了 `disabled=true` 时显示不可用且无法运行，超出官方时间窗的活动会自动归档。活动清单随官方开放期与服务端下发变化，具体活动的前置凭证与内容以工作台卡片「详情」为准；常见凭证要求见 [登录态与凭证管理](credentials.md)，时间窗规则见 [活动日期与时间窗](activity-dates.md)。

## 执行与运行记录

```bash
uv run python -m app.cli run --account 1 --activity dnf_luodiye  # 指定账号+活动
uv run python -m app.cli run --account 1                          # 账号的全部已启用活动
uv run python -m app.cli run --all                                # 所有账号的已启用活动
uv run python -m app.cli run --all --catch-up                     # 当天补跑：今天未成功执行过才执行一次
uv run python -m app.cli daily-status                             # 查看最近 3 天执行记录与今天是否待补跑

uv run python -m app.cli records --limit 50
uv run python -m app.cli records-clear --account 1
```

> **执行前按活动预检登录态**：每个账号只做一次只读探测（与 `verify` 命令同款，按账号缓存），再按每个活动声明的 `required_sessions` 渠道决定是否拦截；支持 `skey|qc` 表示任一有效即可。skey 失效只拦依赖 skey 的活动（ AMS/小酱油等），道聚城签到、论坛签到、编年史、心悦、助手/云游戏等不依赖 skey 的活动照常执行；助手三件套失效只拦助手活动，不进报告了事。未导入凭证或网络异常导致的「无法判定」（`unknown`）不拦截，自动账密重登当前暂停，后台任务无人值守不弹二维码。Web UI 批量执行同样按活动显示 🔒 标记与针对性重登引导。

一次执行 = 一条 `RunRecord`，字段含义：

| 字段 | 说明 |
| --- | --- |
| `status` | `running` / `success` / `skipped`（已领取、条件未达等可预期跳过）/ `failed` |
| `category` | 失败分类：`login_invalid`、`risk_control`、`not_eligible`、`server`、`network`、`internal`、`already_done` |
| `message` | 用户可读结论，最多 2000 字符；失败前的已完成步骤会附在后面 |

失败语义有两种，写新活动时必须遵守：

- **短路返回** `ActivityResult(False, ...)`：一个业务请求都没发、因配置/账号状态不该继续，算失败。
- **抛出** `ActivityError`：请求已发出、服务端明确拒绝，由 runner 按 `kind` 分类落库。

一个容易踩的点：配置里的「跳过」场景（未导入 QC、未绑定角色、不在活动时间窗、本次没有可领取奖励）从 v6.2.17 起返回 `ActivityResult.skip(...)`（`success=True, skipped=True`），运行记录与界面统一显示为「跳过」，不再计入真实领取成功；登录态失效归为「警告」（`blocked`），能领但失败归为「失败」。配置活动的判定按可见动作轨迹：隐藏（`hidden`）写接口只是内部实现，不单独作为成功证据；编年史这类全隐藏写接口的活动由可见 `emit` 结论行加 `"reward": true` 表达真实结果。
