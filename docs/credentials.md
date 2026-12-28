# 登录态与凭证管理

返回 [README](../README.md)。想先看「怎么登录最省事、skey 失效怎么办」，请读 [登录流程速查](login-guide.md)；命令参数见 [CLI 命令参考](cli-reference.md)。

工具有三类凭证，分别对应不同的接口体系；前两类存在 `login_sessions` 表，第三类存在 `extra_credentials` 表：

| 凭证 | 用途 | 获取方式 |
| --- | --- | --- |
| `openid` + `access_token` | 道聚城接口、角色查询/绑定、QC/AMS 托管降级（免 skey）；**优先登录** | 扫码登录（纯 HTTP）或手动导入 |
| `uin` + `skey` | 仅小酱油等少数活动强依赖；聚豆签到 p_tk 派生、论坛签到派生 | 扫码登录或导入浏览器 Cookie（**可选/低优先**） |
| 扩展凭证（`credential-set` 写入） | 助手（编年史等）、论坛、心悦、START 等 | 抓包 / 浏览器 Cookie / 扫码，见下表 |

登录优先级按「必扫 → 按需 → 派生」：先扫道聚城（`openid/access_token`）和助手凭证；QQ 主态只剩小酱油、聚豆签到 p_tk、论坛派生等少数用途，后面再扫也不迟；论坛/心悦随主态/道聚城登录自动补齐。

## 扫码登录

QQ 主态主用纯 HTTP 扫码，不需要 playwright 或浏览器内核：

```bash
uv run python -m app.cli qr-login --name 大号 --http --timeout 180
```

二维码存到当前目录的 `qq_main_qr.png`，手机 QQ 扫码并确认后，`uin/skey` 合并进账号。工具严格等待真正的 `skey`，不会用 `p_skey` 代替；扫码 QQ 与账号 `uin` 不一致时会拒绝写入（兼容 `o` 前缀与前导 0）。Web UI 的「扫码登录」按钮走同一条链路，页面直接投屏二维码。

道聚城 QC 同样走纯 HTTP 扫码，复用移动端 OAuth（appid `1101958653`），不需要浏览器内核：

```bash
uv run python -m app.cli qc-login --account 1 --http --timeout 180
```

二维码存到当前目录的 `djc_mobile_qr.png`，回调直接给 `openid`/`access_token`。这条链路不访问 daoju.qq.com，**不会写入道域 `skey`**，因此签到所需的 `p_tk` 仍从账号已有的 `djc_skey` 派生；新账号可先用弹窗「备用：浏览器扫码」或 `qc-import` 补一次道域 skey。回调里若带 `uin` 会做账号一致性校验（兼容 `o` 前缀与前导 0）。

需要浏览器头像登录时，先装可选依赖再用不带 `--http` 的原命令：

```bash
uv sync --group qr
uv run python -m app.cli qr-login --name 大号 --timeout 180
```

> **持久化浏览器 profile 与已存凭证复用**：浏览器登录页（论坛/心悦/账密及道聚城备用流程）共用固定 profile `~/.dnf-helper/browser-profile`，首次扫码/账密成功后 QQ 会记住该账号，后续打开登录页显示可点击的头像，点一下即可登录。但心悦的 `xy_openid`/`xy_token` 属于**会话 Cookie**，浏览器关闭即丢失，因此仅靠 profile 不足以免扫码。现在登录时会把数据库里已保存的票据回灌浏览器：心悦注入 `xy_openid`/`xy_token`，论坛则先探测已存 `bbs_cookie` 是否有效，有效时直接复用、不打开浏览器；票据失效仍会回到扫码流程。道聚城与 QQ 主态主用纯 HTTP 扫码，不走浏览器 profile。要清除头像/browser 登录态，删除该目录即可（不影响数据库里的凭证）。

**skey 失效后怎么处理**：skey 有效期通常几小时到一天，隔几天失效属正常。执行前预检**按活动所需渠道拦截**（见 `Activity.required_sessions`）：skey 失效只跳过仍强依赖 skey 的活动（小酱油；聚豆签到另要求 qc + skey 派生 p_tk）；IDE/AMS 类活动（绑定手机、回流引导等）在 QC 有效时按 `skey|qc` 走 QC 托管降级，道聚城、论坛签到、编年史、心悦、助手/云游戏等活动照常执行；心悦赏光杯等 `skey|qc` 活动在 QC 有效时仍可运行。论坛/心悦/助手凭证彼此独立，不会被 skey 牵连。助手票据失效时若已保存 `helper_openid/helper_access_token`，会先自动静默续期一次，无需立刻重扫。自动账密重登暂未启用。Web UI 把「验证」与「重登」分在两处：**工作台**最上方的「登录态总览」卡片每次启动服务器后首次进入会自动检测全部账号（也可手动点「一键检测」）做只读探测（只探测已配置凭证的渠道：道聚城 / 助手 / 主态 / 云游戏 / COLG / DNF 论坛 / 心悦；工作台始终展示七个圆点，灰=未登录或未检测、绿=通过、红=失效；COLG 受站点 EdgeOne 风控影响改用无头浏览器只读校验），失效时给出结论并显示「去处理」；**账号页**点对应渠道的「扫码登录」重新扫码（容器内为二维码投屏），扫码成功即写回。账号页进页/切账号后也会自动跑一次同样的只读探测，把「凭证填全」和「登录态有效」分开显示；探测不弹窗、不改凭证，本页「登录渠道」区另有手动「登录态检测」按钮，结果与工作台共享。页头摘要显示「当前配置账号：#ID 名称」，账号以浏览器标签栏切换（选中标签高亮并与下方登录渠道面板相连）。CLI 对应 `qr-login --account <账号ID>`。

## 登录方式配置（自动账密暂未启用）

skey 有效期通常几小时到一天，隔几天失效属正常。账号的 `login_mode` 与密码仍可配置并保留，但当前失效后统一走扫码：

| 登录方式 | 当前失效后行为 | 是否保存密码 | 说明 |
| --- | --- | --- | --- |
| `hybrid`（历史默认） | 直接弹纯 HTTP 扫码二维码 | 可选 | 兼容旧配置，当前按扫码处理 |
| `qr_login` | 直接弹纯 HTTP 扫码二维码；CLI 用 `qr-login --account <ID> --http` | 否 | 当前推荐 |
| `auto_login` | 当前按扫码处理，不再后台账密 | 可选 | 配置保留给后续恢复自动登录 |
| `by_hand` | 当前按扫码处理 | 否 | 特殊环境可继续手动导入 |

设置方式：
- Web UI：账号页 → 卡片「登录渠道」右上角「**登录设置**」。一个弹窗同时管理：默认重登方式、QQ 密码（可选保存/删除）、以及可选的「立即账密登录」。
- CLI：
  ```bash
  # 查看当前方式
  uv run python -m app.cli login-mode --account 1
  # 设为级联重登并保存密码（加密）
  uv run python -m app.cli login-mode --account 1 --mode hybrid --password 'QQ密码'
  # 改回扫码并删除密码
  uv run python -m app.cli login-mode --account 1 --mode qr_login --clear-password
  ```

**保存 QQ 密码的利弊（务必了解）**：

- ✅ 利：配置保留给后续恢复自动登录，届时无需重新录入密码。
- ⚠️ 当前：自动账密重登暂未启用，失效仍需扫码；密码用加密密钥（默认自动生成于 `secret.key`，也可由 `DNF_SECRET_KEY` 指定）派生的 Fernet 密钥加密后存在本地 SQLite，但**本机任何能读到密钥文件与数据库的人都能解密**。
- 🚫 容器/Docker 无图形界面，手动账密登录不可用；这类环境请用 `qr_login` + 二维码投屏。

> 密码不会出现在 `credentials` 列表、UI 凭证表或日志里；只以密文存在 `login_password` 凭证中，可随时用 `--clear-password` 或 UI「删除已存密码」清除。

> 无头环境（Docker / 打包版跑在服务器上）没有图形界面，账密登录不可用；QQ 主态、道聚城与助手凭证走纯 HTTP 扫码（无需浏览器内核）。论坛由主态 skey 静默登录、心悦复用道聚城票据，都随这两个渠道的扫码**自动补齐**，无需浏览器内核；只有自动补齐失败时，论坛/心悦才降级到 Web UI 的浏览器投屏，详见 [打包与发布](packaging.md#无头环境的登录)。

## 一次性账号密码登录（Web UI）

账号页「登录设置」弹窗底部的「立即账密登录」折叠区，可选登录目标：QQ（写入 uin / skey）、道聚城 QC（写入 openid / access_token）、心悦（写入 xy_openid / xy_token）。填入 QQ 号与密码（复用弹窗上方的密码输入框）即可在浏览器中完成登录并回写对应凭证。QQ 号会自动去掉 cookie 里常见的字母前缀与数字前导 0（如 `o0903467977` 按 `903467977` 填写），无需手动清理。这种**一次性**登录的密码只用于本次，**除非在弹窗里点了「保存」否则不写入数据库**；保存的密码当前仅供后续恢复自动登录使用。

账密登录打开的是腾讯整页登录框（非扫码小窗），表单、登录按钮会完整居中显示。出现验证码（滑块拼图或点选宫格）时需在浏览器窗口手动完成；工具会保持腾讯组件的自然尺寸，仅清理父级裁切并居中，避免强行放大小窗导致图片或按钮被裁切。

> 账密登录需要有头浏览器（手动完成滑块验证），**Docker 容器内不可用**，按钮会自动禁用并提示改用「扫码登录（投屏模式）」。本地运行时登录在后台线程执行，不阻塞界面。

## 手动导入 Cookie

从浏览器复制 Cookie 字符串：

```bash
uv run python -m app.cli import-cookie \
  --name 大号 \
  --cookie 'uin=o123456; skey=xxx; openid=yyy; access_token=zzz'
```

若 Cookie 中没有 `uin`，用 `--uin` 显式指定：

```bash
uv run python -m app.cli import-cookie \
  --name 大号 --uin o123456 --cookie 'skey=xxx'
```

## 补充道聚城 QC 凭证

QC 凭证可单独补充，**不会覆盖已有的 `uin/skey`**：

```bash
uv run python -m app.cli qc-login --account 1 --http   # 主用：纯 HTTP 扫码
uv run python -m app.cli qc-login --account 1          # 备用：浏览器扫码，会写入道域 skey
uv run python -m app.cli qc-import --account 1 --cookie 'openid=xxx; access_token=yyy'
uv run python -m app.cli qc-clear --account 1     # 填错了清掉重来
```

`--http` 只写 `openid`/`access_token`，保留已有 `djc_skey`；不加 `--http` 的浏览器登录会同时写入道域 skey。浏览器登录会校验页面中的 QQ 标识必须与目标账号一致，不一致直接拒绝，避免串号；纯 HTTP 扫码在回调带回 `uin` 时也会校验。

## 扩展凭证（部分活动需要）

论坛签到、土罐幸运金币、心悦特权专区、心悦战场等活动使用**独立于 QQ 的登录态**，与上面两套凭证分开存放在 `extra_credentials` 表，同样加密落库、按账号隔离：

| 凭证名 | 用于 | 推荐获取方式 |
| --- | --- | --- |
| `helper_userId` / `helper_token` / `helper_roleId` | 土罐幸运金币、编年史、登仙录·鉴宝（服务端付费活动） | 「助手凭证 → 扫码登录」（主用，纯 HTTP）；`helper-link-import` 备用 |
| `helper_partner_userId` / `helper_partner_name` | 编年史固定搭档 | 手动填入搭档 userId（可选，昵称仅用于日志） |
| `helper_exchange_items` | 编年史兑换清单 | 在「编年史设置」里勾选道具即可，执行时按余额/额度尽量兑换到不能换为止；CLI 可写 JSON 数组如 `[{"sLbcode":"ex_0001"}]`（旧配置里的 `count` 会被忽略） |
| `activity_extra.bind_phone_exchange_index` / `activity_extra.bind_phone_exchange_count` | 绑定手机百宝库自动兑换 | 活动设置页「百宝库设置」选择道具（0–6）与次数；不自动兑换时留空，默认仅自动兑换装备提升礼盒 1 次 |
| `activity_extra.exchange_mode` / `activity_extra.exchange_ids` | 登仙录·鉴宝灵石兑换 | 由服务端活动插件声明的 `SETTINGS_SCHEMA` 生成设置弹窗：在「鉴宝兑换设置」里选模式（默认 `picked` 只兑勾选档位；`auto` 自动全部 / `off` 不自动兑换由用户自选），默认勾选 50Q币 与 +10装备增幅券，勾选档位写 `exchange_ids`；仍兼容旧凭证 `auto_exchange=0` / `exchange_ids` |
| `helper_lottery` | 编年史碎片抽奖 | `1` / `true` 开启，默认关闭 |
| `bbs_cookie` | 论坛签到 | QQ 主态登录后用 skey 静默写入；`bbs-login` 浏览器扫码兜底 |
| `xy_openid` / `xy_token` | 心悦特权专区、心悦战场 | 道聚城登录后自动复用；`xinyue-login` 浏览器扫码兜底 |
| `xy_team_mode` | 心悦战场组队模式 | 活动设置页「心悦战场设置」：`off`（默认，仅个人）/ `local_leader`（谁点设置谁当队长，选本地另一个有登录态账号作队友）/ `local_member`（本地固定队队友，识别已入队时对比当前队长队伍 ID：同队显示「已加入队伍」）/ `manual`（手填队伍 ID 互组，兼容手机端已建队） |
| `xy_team_partner` | 心悦战场本地固定队搭档账号 ID | 在「心悦战场设置」选中本地队友后由双方自动写入；队长与队友各自用自己的登录态调官方接口，队伍 ID 通过本地缓存 `escort_team_cache.json` 交接 |
| `xy_team_code` | 心悦战场手动互组的队伍 ID | 仅 `manual` 模式使用：填队友创建的队伍 ID；在「心悦战场设置」里保存 |
| `wechat_game_url` | 微信游戏圈签到有礼 | **Web 端已去掉微信登录**；仍需该凭证时可在微信内打开活动 H5（带 `realnameversion=1`），右上角「… → 复制链接」复制含 `uin/key/pass_ticket` 的当前页 URL，再用 `credential-set --account 1 --key wechat_game_url --value '完整链接'` 写入（「发送给文件传输助手」的 `openlink` 链接也能识别） |
| `start_token` | START 云游戏 DNF 福利 | **Web UI「账号 → 其他登录 / 导入方式 → START 云游戏」**，获取方式：① 点「QQ 官方登录」纯 HTTP 投屏 QQ 二维码，手机 QQ 扫码后自动完成授权并换取 `start_token`（无需浏览器内核），CLI 等价入口 `start-login --account 1`（二维码存当前目录 `start_qr.png`）；② 若纯 HTTP 授权被风控拦截，点「浏览器登录」用无头浏览器打开授权页、投屏二维码兜底；弹窗内仍保留「手工导入 Token」。不支持主态派生（graph 授权域不认可 QQ 主态 `p_skey`，必须扫码授权换票）。若提示 `100070` 账号安全异常，请关闭代理/切换网络或更换 QQ 账号重试。在电脑浏览器登录 `https://my.start.qq.com/` 后从开发者工具 Cookie 复制 `start_token` 的值（也支持粘贴整段 Cookie，导入时会自动提取）同样有效。Token 失效后重新登录即可 |
| `colg_cookie` | COLG 活动汇总帖监控 | **Web UI「账号 → 其他登录 / 导入方式 → 云游戏 / 论坛凭证输入 → COLG 论坛 Cookie → 登录」**：与 QQ 主态同款扫码登录，点「登录」弹窗直接投屏 COLG 的 QQ 登录二维码，点「登录」会先检测本机是否已装浏览器内核：**已装**才投屏 QQ 二维码，手机 QQ 扫码确认后自动写入 `*_auth` 登录态，无需弹外部浏览器或手工复制 Cookie（另有「刷新二维码」「备用：打开浏览器扫码」与手工粘贴兜底）；**未装**则只显示导入 Cookie 输入框与占位提示「如果想要扫码的话，需要回到登录器安装内核。」，不尝试拉二维码。COLG 登录回调落在 `bbs.colg.cn`，该站前有 EdgeOne 安全校验会拦截纯 HTTP 请求，因此底层需本机 Chromium 完成回调（仅用于通过风控，不弹外部窗口）；二维码与轮询仍走 QQ 侧。命令行等价命令 `colg-login --account 1`。与 `bbs_cookie`（DNF 论坛）分开存放，不可混用；随后用 `--account-id` 让监控脚本直接读取，无需落盘 Cookie 文件 |

```bash
uv run python -m app.cli credentials --account 1       # 值脱敏显示
uv run python -m app.cli credential-clear --account 1 --key bbs_cookie
uv run python -m app.cli credential-set --account 1 --key bbs_cookie --value '手动粘贴的cookie'
```

COLG 活动帖监控直接读取上表保存的 `colg_cookie`，不必再把 Cookie 写入本地文件：

```bash
uv run python .workbuddy/skills/colg-activity-monitor/scripts/colg_activity_monitor.py \
  --account-id 1 --report /tmp/colg-report.md
```

`--html <保存的页面>` 与 `--cookie-file <cookie原文文件>` 仍然可用。

编年史的可选设置建议在 Web UI 的「活动设置 → 活动专属参数 → 编年史设置」里操作：系统会列出当前可兑换道具，勾选即可，执行时会尽量兑换到碎片不足或道具售罄为止（单个道具最多 20 次，防异常的保险上限），保存顺序按列表从上到下（即优先级从高到低：前面的道具先把余额换到不能换，再换后面的），不必手写 JSON 或记凭证名。

### 助手三件套：分享链接导入（备用）

助手的 `userId`/`token`/`uniqueRoleId` 是 App 私域票据；已确认 dzhu.qq.com 没有网页端扫码/账密换票接口，QQ 登录态也换不到这三件套。因此目前最可靠的方式是从助手活动页分享出带票据的链接：

1. 打开 DNF 助手 App，进入「**三国谋定天下**」活动页（以活动页当前入口为准）。
   - 找不到入口时，可从 `https://dnf.txmmp.cn/` 的「幸运星活动」跳转到助手。
2. 点右上角分享 → 分享到**微博** → 在微博里复制那条分享链接。
3. 复制到的链接形如 `https://game.bilibili.com/nslg/gw/h5/?...&userId=...&token=...&uniqueRoleId=...`，
   **必须同时带 `userId`、`token`、`uniqueRoleId` 三个参数**；只有 `dz_share/xxx/?share=1` 的干净短链不带票据，无法使用。
4. 执行：

```bash
uv run python -m app.cli helper-link-import --account 1 --url '完整链接'
```

工具自动写入 `helper_userId`、`helper_token`、`helper_roleId`。若链接里 `token=` 为空，换一个活动重新分享。Web UI 的同功能入口在「账号 → 其他登录 / 导入方式 → 助手链接」。

### 助手三件套：QQ 扫码登录（主用，推荐）

Web UI「账号 → 助手凭证 → 扫码登录」是主用方式：页面投屏二维码，手机 QQ 扫码并确认后自动完成

1. QQ OAuth 换 `openid` / `access_token`（纯 HTTP，不打开浏览器）；
2. `api.dnfhelper.qq.com/user/login` 换助手 `userId` / `token`；
3. `/game/chatroles` 取绑定角色，选主角色补齐 `helper_roleId`（= `uniqueRoleId`）；
4. 三件套写入当前账号，页面自动刷新。

不需要打开助手 App、不需要复制分享链接；宿主机与容器都可用。扫码的 QQ 号与账号 `uin` 不一致时会**拒绝写入**（账号未填 QQ 号则跳过校验）。若代理环境导致直连失败，设 `DNF_HELPER_QR_TRUST_ENV=true` 让请求走系统代理（默认关闭，避免代理干扰腾讯直连）；该开关同时作用于 QQ 主态与助手的纯 HTTP 扫码。命令行等价入口：

```bash
uv run python -m app.cli helper-login --account 1 --timeout 180  # 二维码存当前目录 helper_qr.png
```

失效降级：若扫码失败（如 App 版本变更导致协议参数失效），用下方网页回填或助手链接导入。

### 助手三件套：扫码回填（备用，网页跳转助手）

主用扫码失败时的兜底，用 Web UI 的「其他登录 / 导入方式 → 助手网页回填」（或主用扫码弹窗里的「备用：网页回填」）：

1. 电脑上选中账号，点「扫码回填」，弹出绑定该账号的二维码（30 分钟有效）与手机访问地址。
2. 手机与电脑连**同一局域网**，扫码打开轻量页面：第 1 步点「打开 DNF 助手」进入活动页分享并复制链接；第 2 步把链接粘贴回页面提交。
3. 提交后凭证自动写入二维码绑定的账号，手机页面显示写入结果；PC 端账号页同时自动刷新渠道状态、触发该渠道的登录态复检并弹出「助手凭证已回填」提示，回填弹窗自动关闭，无需手动刷新浏览器。

- 访问地址默认取本机物理网卡 IP + 回填端口（按 `192.168 > 10 > 172` 打分选，避开 Docker/VPN 虚拟网卡与网关地址）。回填端口默认是 UI 端口 + 1（如 `8081`，可用 `DNF_SHARE_RELAY_PORT` 指定）：Web UI 默认只监听 `127.0.0.1`，助手会在 `0.0.0.0` 的该端口额外起一个只包含回填页面与提交接口的小监听；手机连不上时先确认与电脑在同一局域网、防火墙已放行该端口，仍不行再设 `DNF_SHARE_RELAY_HOST=192.168.x.x:8081` 后重启助手。
- 「打开 DNF 助手」默认用官方活动页的 scheme `dnfgamehelper://webopenapi/startapp?action=20002&gameId=1006&url=...`，唤起 App 并直达三国活动页（取自 `dnf.txmmp.cn` 的跳转按钮）；打不开时手动打开助手即可，页面上也允许修改唤起地址。
- 二维码内含 HMAC 签名并绑定账号、带过期时间，改一个字符即失效；提交接口只接受解析成功的带票据链接。

> 多账号不要在同一台手机上依次登录登出取 token——登录下一个账号会使前一个 token 失效。请用应用多开或模拟器多开。

### 微信游戏票据：Web 端已移除

Web 端登录已去掉微信登录：账号页不再有「微信游戏」渠道、「扫码回填 / 链接回填」入口，服务端也不再注册 `/wechat-relay` 与 `/api/wechat-relay/submit`。微信签到/抽奖活动当前是纯提醒（不读 `wechat_game_url`），无需导入；若后续活动确实需要该凭证，可用 `credential-set --account 1 --key wechat_game_url --value '完整链接'` 手动写入，解析时仍会强校验 `uin/key/pass_ticket`。

### 助手三件套：手机自动抓取（实验性，通常不可用）

仅当助手 App 的 WebView 自己开启了 DevTools 调试通道时可用；release 版助手通常不开，命令会快速失败并提示改用分享链接导入。脚本只接受属于助手进程的调试 socket，不会误连系统浏览器。

1. 用 USB 连接手机，允许 adb 调试；在助手 App 里打开编年史页。
2. 执行：

```bash
uv run python -m app.cli helper-cdp-import --account 1
```

adb 会从 PATH、`ANDROID_HOME`/`ANDROID_SDK_ROOT`、以及 `~/Library/Android/sdk/platform-tools/adb` 等默认位置自动查找；找不到时可用 `--adb /绝对路径/adb` 指定。

### 论坛 Cookie 与心悦票据：随主态/道聚城登录自动补齐

论坛和心悦通常不用单独登录：

- 用 `qr-login --http --account 1` 刷新 QQ 主态后，工具用已存 skey 纯 HTTP 静默登录论坛，落地 `*_auth` 后自动写入 `bbs_cookie`。
- 用 `qc-login --http --account 1` 刷新道聚城后，工具把 `openid`/`access_token` 自动复用为 `xy_openid`/`xy_token`；`qc-import` 与 `import-cookie` 同样会触发自动补齐。

两条链路都在登录写库后执行，失败静默跳过、不影响主登录。只有自动补齐失败（skey 失效、道聚城票据缺失）时才用浏览器命令兜底：

```bash
uv run python -m app.cli bbs-login --account 1        # 打开论坛签到页扫码，写入 bbs_cookie
uv run python -m app.cli xinyue-login --account 1     # 打开心悦特权专区扫码，写入 xy_openid/xy_token
```

兜底命令与 Web 共用检测逻辑：内核未安装时提示回启动窗口的「诊断 → 管理内核」页或 Web 顶栏「管理内核」下载，不会自动装 Chromium（需要先显式安装时可执行 `browser-kernel --install`）；心悦登录会校验页面 QQ 与账号一致，避免串号。论坛扫码后 QQ 登录 iframe 会先消失、登录 Cookie 稍后才写入，工具会自动刷新页面最多 3 次，无需手动按 F5。

论坛静默登录的协议实现在 `app/sessions/bbs_silent_login.py`，心悦票据复用的纯函数在 `app/sessions/credential_reuse.py`；服务层 `auto_fill_derived()` 在登录成功后串联两者。

### 心悦战场不需要抓包密文

心悦战场走心悦 WPE 明文接口（`agw.xinyue.qq.com`），只需 `xy_openid`/`xy_token` 和道聚城绑定角色。心悦 app 已能扫码登录，就说明票据已就绪，镖局可直接运行。组队参数在活动设置页的「心悦战场设置」里配置，默认只做个人运镖。

本地固定队用法：谁点「心悦战场设置」谁就是**队长**，从候选列表选中另一个登录态正常、心悦票据齐备的本地账号作为队友。保存时先检测双方登录态，再由队长建队（或在「手动填写已有队伍 ID」里填入手机端已建的队伍号）并把队伍 ID 写入本地队伍缓存，队友按缓存里的 ID 加入。队友端打开设置若识别到已加入队伍，会对比当前队长账号的队伍 ID：一致时显示「✅ 已加入队伍 DNF…（与当前队长同队）」，不同时提示与队长队伍不一致；未加入时可继续绑定本地其他未组队账号，或手填队伍 ID 互组。队伍每周自动解散，日常执行时队长会重建并刷新缓存、队友自动续组。全过程只调用官方 WPE 接口，不含任何第三方匹配服务。

WPE 网关当前校验道聚城体系的票据（appid `1101958653`），并在服务端明确返回 `appid校验不通过` 时自动回退历史心悦 appid `101478665`。appid、活动 URL、act_id、biz_id、`data` 解析与「已领取」文案统一放在 `app/activities/xinyue_wpe_common.py`；心悦特权专区、心悦战场以及配置驱动活动的 `auth: xinyue` 都复用这套兼容逻辑。若 `xy_openid`/`xy_token` 与道聚城 `openid`/`access_token` 一致，属正常情况，不影响 WPE 领取。

> 心悦 app 的 G 分兑换（抓包密文回放）功能已在 v1.0.0 下架，相关活动、`xyapp-import` 命令与账号页「心悦密文」入口均已移除。数据库中历史存入的 `xyapp_body_*` 凭证不再被读取，可在账号页手动删除。

缺凭证的活动会**直接跳过并写明缺哪个 key**，不会发出无效请求、也不会记 failed。

## 验证登录态

```bash
uv run python -m app.cli verify --account 1
```

分别探测：

- **skey**：使用长期 IDE 探测桩（`iActivityId=3_Rsi2sk` / `iFlowId=414203` / 预置 `sIdeToken=HL2qNl`，接口注释预计 2029-03-31 结束），`ret=0` 为有效，`ret=101` 为失效。业务 amesvr flow（如 321961）在过期时可能返回 `88888` 无法判定，已弃用；探测桩自身结束/维护时归为「无法判定」而非失效。
- **QC 凭证**：调用道聚城余额查询，`ret=0` 为有效，`-990301` / `-9908` 为失效。
- **助手凭证**：用 `helper_userId` / `helper_token` 调用 `/game/chatroles` 角色查询，`returnCode=0` 且返回角色列表为有效。实测过期票据可能仍返回 `returnCode=0`，但 `returnMsg=登录态失效，请重新登录`，因此错误文案也判失效；未导入助手凭证归为「无法判定」。

结果写入 `login_sessions` 表。退出码：三套都没有明确失效时返回 0，否则返回 1。

> 注意：QC 余额查询通过只说明凭证格式和基础鉴权没问题；道聚城每日签到还需要道域 `skey`（用于派生 `p_tk`），
> QQ 域扫码与道聚城纯 HTTP 扫码都不会写入道域 skey，需用浏览器版 `qc-login`（不加 `--http`）或 `qc-import` 补一次。
> 道域 skey 单独存为 `djc_skey`，不会覆盖 QQ 域 `skey`；两套登录态互不干扰，避免每天互相顶掉。
> CLI `verify` 为纯只读探测，不会调用登录事件接口改变服务端会话；Web UI 的「验证」当前也不会自动账密重登，发现 skey 失效时直接弹二维码。登录态过期后请按提示重扫 QQ、`qc-login` 或「助手凭证 → 扫码登录」；助手失效时的一键扫码按钮只针对 skey，需手动到凭证区重扫助手。账号页「登录设置」中的重登方式与密码配置会保留给后续恢复自动登录使用。
