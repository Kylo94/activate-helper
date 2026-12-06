# dnf-helper

DNF「蚊子腿」活动领取工具，提供 **CLI** 与 **Web UI** 两种形态。把多账号、登录态、活动执行与运行记录收拢到一个界面里，普通活动用 JSON 声明即可新增，复杂接口保留 Python 适配器。

- 当前版本：`0.33.2`
- 运行形态：本地 CLI 或浏览器 Web UI（NiceGUI），SQLite 文件持久化；可 Docker 部署
- 活动定义：`src/app/activities/definitions/*.json`（IDE/HTTP 引擎），详见 [活动配置文档](docs/activity-config.md) 与 [编辑器使用教程](docs/activity-editor.md)；复杂接口在 `src/app/activities/builtin/`

---

## 目录

- [它能做什么](#它能做什么)
- [环境要求与安装](#环境要求与安装)
- [五分钟上手](#五分钟上手)
- [Web UI（图形界面）](#web-ui图形界面)
- [命令总览](#命令总览)
- [登录态](#登录态)
- [账号与活动开关](#账号与活动开关)
- [执行与运行记录](#执行与运行记录)
- [配置](#配置)
- [架构](#架构)
- [当前活动](#当前活动)
- [开发](#开发)
- [安全说明](#安全说明)
- [常见问题](#常见问题)
- [变更记录](#变更记录)

---

## 它能做什么

1. **本地扫码登录**、账号密码登录或手动导入浏览器 Cookie，登录态用 `DNF_SECRET_KEY` 加密后存在本地 SQLite；可先只建账号名，再逐步补登各类凭证。
2. **多账号**独立管理，每个账号各自保存登录态、设备指纹和活动开关。
3. **双引擎 + 配置化**：IDE 活动（`engine=ide`）和 HTTP 活动（`engine=http`）都由 JSON 描述，共用同一套步骤执行器；少数需要私有签名或抓包密文回放的活动由 `builtin/` 下的 Python 适配器实现。
4. **自动角色绑定**：读取道聚城已绑定的 DNF 角色，自动完成活动页的大区/角色绑定。
5. **失败可追溯**：每次「账号 × 活动」执行都落一条运行记录，区分业务跳过、业务失败和内部异常。

### 与其他实现的关系

项目从旧版 CLI 原型重构而来。核心改进是把旧版 `fzls/djc_helper` 里成对硬编码的 `check_xxx_ide()` + `xxx_ide_op()` 方法，抽成声明式 JSON 配置 + 通用执行引擎。新增普通 IDE/HTTP 活动只需写一个 JSON 文件，无需改 Python 代码；涉及私有签名或抓包密文回放的活动仍用 Python 适配器。

---

## 环境要求与安装

| 项 | 要求 |
| --- | --- |
| Python | 3.12+（见 `.python-version`） |
| 包管理 | `uv` |
| 扫码登录 | 可选依赖 `playwright` + 本机图形浏览器 |
| 系统 | Windows / macOS / Linux |

安装依赖：

```bash
uv sync
```

如要使用扫码登录，先装可选依赖：

```bash
uv sync --group qr
```

浏览器内核**无需手动安装**：首次执行 `qr-login` 时会自动检测，缺失时自动下载（官方源失败会自动回退国内镜像）。若自动安装失败，可手动执行 `uv run playwright install chromium`。

准备 `.env`（在项目根目录，可从 `.env.example` 复制）：

```dotenv
DNF_SECRET_KEY=<随机长字符串，至少 16 位>
DNF_TIMEZONE=Asia/Shanghai
DNF_LOG_LEVEL=INFO
DNF_DEBUG=false
```

生成密钥：

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

初始化数据库：

```bash
uv run python -m app.cli init
```

> **密钥只生成一次。** 更换 `DNF_SECRET_KEY` 后，已保存的登录态无法解密，必须重新导入。`.env` 已在 `.gitignore` 中，不会提交。

---

## 五分钟上手

```bash
# 1. 导入登录态（二选一）
uv run python -m app.cli qr-login --name 大号
uv run python -m app.cli import-cookie --name 大号 --cookie 'uin=o123456; skey=xxx'

# 2. 检查登录态
uv run python -m app.cli verify --account 1

# 3. 补充道聚城凭证（自动绑定角色需要，二选一）
uv run python -m app.cli qc-login --account 1
uv run python -m app.cli qc-import --account 1 --cookie 'openid=xxx; access_token=yyy'

# 4. 查看活动、启用并运行
uv run python -m app.cli activities
uv run python -m app.cli activity-enable --account 1 --activity dnf_luodiye
uv run python -m app.cli run --account 1

# 5. 看结果
uv run python -m app.cli records

# 6. （按需）自动获取扩展凭证
uv run python -m app.cli helper-link-import --account 1 --url '助手活动分享链接'
uv run python -m app.cli bbs-login --account 1
uv run python -m app.cli xinyue-login --account 1
```

---

## Web UI（图形界面）

除了命令行，工具还提供基于 [NiceGUI](https://nicegui.io/) 的 Web UI。界面与 CLI **共用同一套业务逻辑和数据库**，两边操作完全互通。

### 启动

```bash
# 本地运行：浏览器访问 http://127.0.0.1:8080
uv run python -m app.cli ui

# 指定地址端口 / 自动打开浏览器
uv run python -m app.cli ui --host 0.0.0.0 --port 9000 --show
```

首次使用可选依赖需先装：`uv sync --group qr`（扫码登录用 Playwright）。

### 五个页面

| 页面 | 功能 |
| --- | --- |
| **活动看板** | 状态与配置中心：全部活动的引擎、时间窗口、启用开关、最近执行状态与结果；点播放按钮跳转执行页并立即开始该活动 |
| **账号凭证** | 账号增删改、登录态验证、扩展凭证写入/查看（脱敏）/删除；登录入口按 QQ／道聚城 QC／论坛／心悦／助手链接分组展示，支持扫码登录、Cookie 导入、助手链接与心悦密文导入；「通用凭证」区统一提供一次性账密登录、登录方式/密码设置与编年史设置（固定搭档/兑换清单/抽奖） |
| **执行控制** | 统一执行入口：复用看板的账号/活动选择规则，紧凑勾选列表展示可用活动与最近结果；账号 × 活动的笛卡尔积批量执行，后台线程运行，日志按任务分组并实时显示每步状态，可中止 |
| **运行记录** | 按账号/状态筛选，查看耗时与失败原因，可清理记录 |
| **活动配置** | 表单式编辑活动定义（可折叠分层结构），也可切 JSON 源码；校验、保存即热重载；选账号后逐步调试，查看请求/响应/变量快照 |

活动看板负责“看状态与配置”，执行控制负责“选择、运行与日志”，两页共用同一套账号选择与活动勾选逻辑。

右上角可切换亮色/暗色主题，页面每 15~30 秒自动刷新状态。

### 活动配置与单步调试（UI）

「活动配置」页左侧是 `definitions/*.json` 文件列表，右侧默认显示**表单编辑器**，可切换「JSON 源码」直接编辑原始文本：

- **表单编辑**（默认）：按配置结构分层填写，不用手写 JSON。
  - 基础信息：code / 中文名 / 引擎 / URL / 活动说明；按引擎显示 `activity_id`、自动绑定角色、必需凭证等字段。
  - 可折叠区块：时间窗口、请求定义、执行步骤，各自支持新增、删除、上下移动；`repeat` 的循环体可递归添加子步骤。
  - 表格化子结构：`params` / `vars` / `headers` / `on_error` 等以「键 → 值」行编辑，`when` 条件按「变量 → 操作符 → 值」逐条配置，`extract` 按变量名 / 字段路径 / 类型 / 默认值配置。
  - 字段改动会实时同步到 JSON，随时点「JSON 源码」查看或继续手工修改；切回表单时会自动解析并重建。
- **增**：点列表右上角 `+`，填活动 code 与中文名，自动生成一份最小可运行模板（HTTP/IDE 可选）。
- **删**：选中后点「删除」，需连点两次确认，避免误删。
- **改 / 查**：点「校验」检查语法与步骤结构；点「保存并生效」写盘并立即重新注册活动，界面中文名与看板同步更新，无需重启。
- **调试**：选账号后点「开始调试」，再点「下一步」逐条执行；`repeat` 会按迭代展开，每步展示状态、耗时、请求详情、响应内容与变量快照。`when` 不满足的步骤显示为「跳过」。请求头/凭证/签名等敏感值已脱敏。

> ⚠️ 调试会**真实调用接口**，可能产生领取副作用。建议先只看请求详情，确认参数无误后再点下一步。需要完全空跑可把配置里的 URL 指向测试环境。

配置字段与步骤语义见 [活动配置文档](docs/activity-config.md)；编辑器的完整操作教程（含从零新建活动的逐步示例）见 [活动配置编辑器使用教程](docs/activity-editor.md)。

### 扫码登录：本地与容器两种模式

- **本地运行**：点「打开浏览器扫码」会弹出有头浏览器，与 CLI 的 `qr-login` 完全一致。
- **Docker 容器**：容器无图形桌面，无法弹窗。UI 自动检测容器环境，改用**二维码投屏**——Playwright 以 headless 加载 QQ 登录页，把二维码图片实时显示在网页上（每 2 秒刷新），你用手机 QQ 扫码即可；扫码完成后登录态自动入库。同时保留「手动粘贴 Cookie」作为兜底。

### Docker 部署

```bash
# 1. 确保 .env 已配置（DNF_SECRET_KEY 等，见「配置」章节）
# 2. 构建并启动
docker compose up -d --build

# 3. 浏览器访问 http://<宿主机IP>:8080
```

`docker-compose.yml` 已配置：

- 端口映射 `8080:8080`，数据卷 `./data:/data` 持久化登录态与运行记录
- 活动定义默认随镜像打包；如需在 UI 里改配置且容器重建后仍保留，设置 `DNF_DEFINITIONS_DIR=/data/definitions` 并把 `./definitions:/data/definitions` 挂进容器（首次启动会自动复制内置定义作为基线，删掉的活动不会被重建）
- 内置 Playwright Chromium 支持二维码投屏
- `NO_PROXY` 包含腾讯域名，避免宿主机代理导致腾讯接口 502
- 健康检查 `/health`，异常自动重启

> 容器内首次启动会下载 Chromium（约 150MB），构建镜像时需能访问 Playwright 下载源。数据库与 `.env` 中的密钥不会打进镜像。

### 定时自动执行

想让活动每天自动领取？三种方式（系统 cron / Docker ofelia / GitHub Actions 自托管 runner）的完整配置和注意事项见 **[定时执行指南](docs/scheduling.md)**，示例文件为 `.github/workflows/daily.yml` 与 `docker-compose.cron.yml`。

---

## 命令总览

所有命令形式：`uv run python -m app.cli <command> [options]`（安装后也可用 `uv run dnf-helper`）。

| 命令 | 作用 | 主要参数 |
| --- | --- | --- |
| `init` | 初始化本地数据库 | — |
| `qr-login` | 浏览器扫码登录并保存账号 | `--name` 或 `--account` 二选一（`--account` 用于失效重登到已有账号），`--timeout` 默认 300 秒 |
| `import-cookie` | 从浏览器 Cookie 导入 | `--name` 必填，`--cookie` 必填，`--uin` 可选 |
| `qc-login` | 扫码补充道聚城 QC 凭证 | `--account` 必填，`--timeout` 默认 300 秒 |
| `qc-import` | 手动合并 QC 凭证 | `--account`、`--cookie` 必填 |
| `qc-clear` | 清除账号 QC 凭证 | `--account` 必填 |
| `credential-set` | 写入扩展凭证（助手/心悦/论坛） | `--account`、`--key`、`--value` 必填 |
| `credentials` | 列出账号扩展凭证（值脱敏） | `--account` 必填 |
| `credential-clear` | 删除一条扩展凭证 | `--account`、`--key` 必填 |
| `login-mode` | 查看/设置登录方式与自动重登密码 | `--account` 必填；`--mode` / `--password` / `--clear-password` 可选 |
| `helper-link-import` | 从助手分享链接导入 helper 三件套 | `--account`、`--url` 必填 |
| `bbs-login` | 浏览器登录论坛并写入 `bbs_cookie` | `--account` 必填，`--timeout` 默认 300 秒 |
| `xinyue-login` | 浏览器扫码心悦页面并写入票据 | `--account` 必填，`--timeout` 默认 300 秒 |
| `xyapp-import` | 整理并写入心悦 app 抓包密文 | `--account`、`--key`、`--body` 必填 |
| `accounts` | 列出全部账号 | — |
| `account-remove` | 删除账号及其登录态、凭证、开关、记录 | 位置参数 `account_id` |
| `verify` | 探测两套登录态是否有效 | `--account` 必填 |
| `activities` | 列出所有活动（含不可用及原因） | — |
| `activity-enable` | 为账号启用活动 | `--account`、`--activity` 必填 |
| `activity-disable` | 为账号关闭活动 | `--account`、`--activity` 必填 |
| `activity-extra` | 设置/查看账号某活动的额外参数 | `--account`、`--activity` 必填；`--json` 传 JSON 对象则写入，不传则查看 |
| `run` | 执行活动 | `--account` 或 `--all` 二选一必填，`--activity` 可选 |
| `records` | 查看运行记录 | `--limit` 默认 20 |
| `records-clear` | 清理运行记录 | `--account` 可选，不填清全部 |
| `ui` | 启动 Web UI | `--host` 默认 `0.0.0.0`，`--port` 默认 8080，`--show` 自动开浏览器 |

---

## 登录态

工具有三类凭证，分别对应不同的接口体系；前两类存在 `login_sessions` 表，第三类存在 `extra_credentials` 表：

| 凭证 | 用途 | 获取方式 |
| --- | --- | --- |
| `uin` + `skey` | IDE 活动请求（绝大多数活动） | 扫码登录或导入浏览器 Cookie |
| `openid` + `access_token` | 道聚城接口、自动角色绑定、小酱油 | QC 登录或手动导入 |
| 扩展凭证（`credential-set` 写入） | 论坛、助手、心悦相关活动 | 抓包 / 浏览器 Cookie，见下表 |

### 扫码登录

需要 playwright 依赖和本机浏览器：

```bash
uv sync --group qr
uv run python -m app.cli qr-login --name 大号 --timeout 180
```

程序打开 QQ 登录专用页面，等待扫码完成后保存 Cookie。工具严格等待真正的 `skey`，不会用 `p_skey` 代替。

**skey 失效后的一键重登**：skey 有效期通常几小时到一天，隔几天失效属正常。Web UI 的「登录态验证」发现失效后：若该账号是 `auto_login` 且已保存密码，会先自动账密重登一次并重新验证；否则结果下方出现「一键扫码重登」按钮 —— 点一下扫码，登录态自动写回该账号并重新验证（容器内自动使用二维码投屏）。CLI 对应 `qr-login --account <账号ID>`。这与原工程 `djc_helper` 的 `update_skey_qr_login` 等价，但不保存密码，需要你扫一次码。

### 登录方式选择（skey 失效自动重登）

skey 有效期通常几小时到一天，隔几天失效属正常。工具对齐原工程 `djc_helper` 的 `login_mode`，按账号配置失效后的重登方式：

| 登录方式 | 失效后行为 | 是否保存密码 | 适用场景 |
| --- | --- | --- | --- |
| `qr_login`（默认） | UI 显示「一键扫码重登」，扫码后自动写回；CLI 用 `qr-login --account <ID>` | 否 | 绝大多数用户；不存密码最安全 |
| `auto_login` | 执行前预检或 UI 点「验证」发现 skey 失效时，**用保存的密码自动账密重登一次**并复验，无需人工；UI「一键重登」也走账密 | **是**（加密存储） | 本地长期挂机、多账号批量执行 |
| `by_hand` | 只给出提示，由你手动导出新 Cookie | 否 | 特殊环境、不希望自动登录 |

设置方式：
- Web UI：账号凭证页 → 「登录方式」按钮，选择方式、可选填写 QQ 密码、可删除已存密码。
- CLI：
  ```bash
  # 查看当前方式
  uv run python -m app.cli login-mode --account 1
  # 设为账密自动重登并保存密码（加密）
  uv run python -m app.cli login-mode --account 1 --mode auto_login --password 'QQ密码'
  # 改回扫码并删除密码
  uv run python -m app.cli login-mode --account 1 --mode qr_login --clear-password
  ```

**保存 QQ 密码的利弊（务必了解）**：

- ✅ 利：skey 失效后完全无人值守，批量执行不会整批跳过；等价于原工程 `auto_login`。
- ⚠️ 弊：密码用 `DNF_SECRET_KEY` 派生的 Fernet 密钥加密后存在本地 SQLite，但**本机任何能读到 `.env` 与数据库的人都能解密**；更换密钥后密码无法解密需重录；滑块/短信验证仍需人工在浏览器窗口完成，无法保证每次都自动成功。
- 🚫 容器/Docker 无图形界面，账密登录（包括自动重登）不可用，会自动回退为提示；这类环境请用 `qr_login` + 二维码投屏。

> 密码不会出现在 `credentials` 列表、UI 凭证表或日志里；只以密文存在 `login_password` 凭证中，可随时用 `--clear-password` 或 UI「删除已存密码」清除。

### 一次性账号密码登录（Web UI）

账号凭证页只在「通用凭证」区保留一个「账密登录」按钮，弹窗内可选登录目标：QQ（写入 uin / skey）、道聚城 QC（写入 openid / access_token）、心悦（写入 xy_openid / xy_token）。填入 QQ 号和密码即可在浏览器中完成登录并回写对应凭证。这种**一次性**登录的密码只用于本次，**不写入数据库或日志**；如需保存密码供自动重登，请使用同一区域的「登录方式」设置。出现滑块验证时需在浏览器窗口手动完成。

> 账密登录需要有头浏览器（手动完成滑块验证），**Docker 容器内不可用**，按钮会自动禁用并提示改用「扫码登录（投屏模式）」。本地运行时登录在后台线程执行，不阻塞界面。

### 手动导入 Cookie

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

### 补充道聚城 QC 凭证

QC 凭证可单独补充，**不会覆盖已有的 `uin/skey`**：

```bash
uv run python -m app.cli qc-login --account 1
uv run python -m app.cli qc-import --account 1 --cookie 'openid=xxx; access_token=yyy'
uv run python -m app.cli qc-clear --account 1     # 填错了清掉重来
```

QC 登录会校验浏览器中的 QQ 标识必须与目标账号一致，不一致直接拒绝，避免串号。

### 扩展凭证（部分活动需要）

论坛签到、土罐幸运金币、心悦特权专区等活动使用**独立于 QQ 的登录态**，与上面两套凭证分开存放在 `extra_credentials` 表，同样加密落库、按账号隔离：

| 凭证名 | 用于 | 推荐获取方式 |
| --- | --- | --- |
| `helper_userId` / `helper_token` / `helper_roleId` | 土罐幸运金币、编年史 | `helper-link-import` 解析助手分享链接（无需抓包） |
| `helper_partner_userId` / `helper_partner_name` | 编年史固定搭档 | 手动填入搭档 userId（可选，昵称仅用于日志） |
| `helper_exchange_items` | 编年史兑换清单 | 在「编年史设置」里勾选道具并设次数；CLI 可写 JSON 数组如 `[{"sLbcode":"ex_0001","count":2}]` |
| `helper_lottery` | 编年史碎片抽奖 | `1` / `true` 开启，默认关闭 |
| `bbs_cookie` | 论坛签到 | `bbs-login` 浏览器登录自动写入 |
| `xy_openid` / `xy_token` | 心悦特权专区、心悦 app | `xinyue-login` 浏览器扫码自动写入 |
| `xyapp_body_<操作名>` | 心悦 app 兑换 | 手机抓包 + `xyapp-import` 整理导入（无法自动） |

```bash
uv run python -m app.cli credentials --account 1       # 值脱敏显示
uv run python -m app.cli credential-clear --account 1 --key bbs_cookie
uv run python -m app.cli credential-set --account 1 --key bbs_cookie --value '手动粘贴的cookie'
```

编年史的可选设置建议在 Web UI 的「账号凭证 → 通用凭证 → 编年史设置」里操作：系统会列出当前可兑换道具，勾选并设次数即可，保存顺序按列表从上到下（即优先级从高到低），不必手写 JSON 或记凭证名。

##### 助手三件套：手机自动抓取（推荐）

助手 App 的 WebView 开启了 DevTools 调试通道，可以直接读到编年史 H5 URL 里的全套票据（`userId`/`token`/`uniqueRoleId`/`openid`/`access_token`），不需要复制链接、不需要抓包、不需要 root/Hook。

1. 用 USB 连接手机，允许 adb 调试；确认 `adb devices` 能看到设备。
2. 在 DNF 助手 App 里打开「**编年有礼 / 编年史**」页面。
3. 执行：

```bash
uv run python -m app.cli helper-cdp-import --account 1
```

脚本会通过 WebView 调试通道自动找到 H5 页面、解析票据、校验 QQ 与账号一致后写入凭证。Web UI 的「账号凭证 → 助手凭证 → 手机自动抓取」是同一功能。需要多账号时，切到对应助手账号后重复即可。

> 前提：手机开启了 WebView 远程调试（助手 App 默认开启）。adb 会从 PATH、`ANDROID_HOME`/`ANDROID_SDK_ROOT`、以及 `~/Library/Android/sdk/platform-tools/adb` 等默认位置自动查找；找不到时可用 `--adb /绝对路径/adb` 指定。若提示「未发现 WebView DevTools 通道」，请确认 App 已打开到编年史页；若提示设备未授权，重新插拔 USB 并在手机上点「允许调试」。

##### 助手三件套：分享链接导入（备用）

1. 打开 DNF 助手 App，进入「**三国谋定天下**」活动页（旧版的生日/塔罗牌入口已失效）。
   - 找不到入口时，可从 `https://dnf.txmmp.cn/` 的「幸运星活动」跳转到助手。
2. 点右上角分享 → 分享到**微博** → 在微博里复制那条分享链接。
3. 复制到的链接形如 `https://game.bilibili.com/nslg/gw/h5/?...&userId=...&token=...&uniqueRoleId=...`，
   **必须同时带 `userId`、`token`、`uniqueRoleId` 三个参数**；只有 `dz_share/xxx/?share=1` 的干净短链不带票据，无法使用。
4. 执行：

```bash
uv run python -m app.cli helper-link-import --account 1 --url '完整链接'
```

工具自动写入 `helper_userId`、`helper_token`、`helper_roleId`。若链接里 `token=` 为空，换一个活动重新分享；拿不到链接时优先用上面的「手机自动抓取」，实在不行才需要手机抓包（HttpCanary，或 VirtualXposed + JustTrustMe + Fiddler）后手动 `credential-set`。

> 多账号不要在同一台手机上依次登录登出取 token——登录下一个账号会使前一个 token 失效。请用应用多开或模拟器多开。

##### 论坛 Cookie 与心悦票据：浏览器登录自动写入

```bash
uv run python -m app.cli bbs-login --account 1        # 打开论坛签到页，登录后自动写入 bbs_cookie
uv run python -m app.cli xinyue-login --account 1     # 打开心悦特权专区，扫码后自动写入 xy_openid/xy_token
```

两个命令复用 `qr-login` 的浏览器内核自动安装逻辑，首次运行也会自动装 Chromium；心悦登录会校验页面 QQ 与账号一致，避免串号。

##### 心悦 app 密文：只能半自动

加密在 App 端完成，仓库没有算法/密钥。用 Fiddler 或 HttpCanary 抓 `a.xinyue.qq.com` 的 POST body，从 `58 59 01 00` 开始复制到末尾：

```bash
uv run python -m app.cli xyapp-import --account 1 --key xyapp_body_复活币 --body '0x58 0x59 0x01 0x00 ...'
```

工具会去掉 `0x`、空格等符号，统一成大写连续十六进制并校验起始字节。密文是否绑定账号/时间无法从代码判断，失败需重新抓包。

缺凭证的活动会**直接跳过并写明缺哪个 key**，不会发出无效请求、也不会记 failed。

### 验证登录态

```bash
uv run python -m app.cli verify --account 1
```

分别探测：

- **skey**：沿用原工程 `djc_helper` 的长期 IDE 探测桩（`iActivityId=3_Rsi2sk` / `iFlowId=414203` / 预置 `sIdeToken=HL2qNl`，原工程注释预计 2029-03-31 结束），`ret=0` 为有效，`ret=101` 为失效。业务 amesvr flow（如 321961）在过期时可能返回 `88888` 无法判定，已弃用；探测桩自身结束/维护时归为「无法判定」而非失效。
- **QC 凭证**：调用道聚城余额查询，`ret=0` 为有效，`-990301` / `-9908` 为失效。

结果写入 `login_sessions` 表。退出码：两套都没有明确失效时返回 0，否则返回 1。

> 注意：QC 余额查询通过只说明凭证格式和基础鉴权没问题；道聚城每日签到还需要道域 `skey`（用于派生 `p_tk`），
> 若扫码登录（QQ 域）未写入道域 skey，需在执行 `qc-login` / `qc-import` 时一并导入。
> 道域 skey 单独存为 `djc_skey`，不会覆盖 QQ 域 `skey`；两套登录态互不干扰，避免每天互相顶掉。
> CLI `verify` 为纯只读探测，不会调用登录事件接口改变服务端会话；Web UI 的「验证」在 `auto_login` 模式下会自动账密重登一次（其他模式仍只读）。登录态过期后请重新扫码、`qc-login`，或按「登录方式」配置自动重登（默认 `qr_login` 不保存密码）。

---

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

`activities` 会列出全部活动并标注可用性；`unavailable_reason` 非空时显示「不可用：原因」且无法运行。当前 12 个活动中，`dnf_recall_guide`（回流引导秘籍）因官方窗口结束、`dnf_jinggai_pk_gift`（井盖杯决斗场）因官方活动页下线标记为不可用，其余可用。

---

## 执行与运行记录

```bash
uv run python -m app.cli run --account 1 --activity dnf_luodiye  # 指定账号+活动
uv run python -m app.cli run --account 1                          # 账号的全部已启用活动
uv run python -m app.cli run --all                                # 所有账号的已启用活动

uv run python -m app.cli records --limit 50
uv run python -m app.cli records-clear --account 1
```

> **执行前自动预检登录态**：每个账号在开始前做一次只读探测（与 `verify` 命令同款）。服务端明确判定失效时，跳过该账号的全部活动并提示重新登录（`qr-login` / `import-cookie`），不会让每个活动各自报业务错误；未导入 QC 或网络异常导致的「无法判定」不拦截，避免误杀纯凭证类活动。预检结果按账号缓存，批量执行只探测一次。Web UI 的批量执行同样适用，失效账号显示 🔒 标记。

一次执行 = 一条 `RunRecord`，字段含义：

| 字段 | 说明 |
| --- | --- |
| `status` | `running` / `success` / `failed` |
| `category` | 失败分类：`login_invalid`、`risk_control`、`not_eligible`、`server`、`network`、`internal`、`already_done` |
| `message` | 用户可读结论，最多 2000 字符；失败前的已完成步骤会附在后面 |

失败语义有两种，写新活动时必须遵守：

- **短路返回** `ActivityResult(False, ...)`：一个业务请求都没发、因配置/账号状态不该继续，算失败。
- **抛出** `ActivityError`：请求已发出、服务端明确拒绝，由 runner 按 `kind` 分类落库。

一个容易踩的点：**配置里的「跳过」场景（未导入 QC、未绑定角色、不在活动时间窗）当前按 `success=True` 返回**，所以在运行记录里算成功。要统计「真实领取成功数」时需注意区分 `message`。

---

## 配置

所有配置通过 `DNF_` 前缀的环境变量读取；环境变量优先级高于 `.env` 文件。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DNF_SECRET_KEY` | 无（必填） | 登录态加密密钥，至少 16 位，不能是占位值 |
| `DNF_TIMEZONE` | `Asia/Shanghai` | 业务时区，用于「今天/本月」判定与时间窗口 |
| `DNF_DATABASE_URL` | `sqlite:///./data/dnf_helper_local.db` | SQLite 路径 |
| `DNF_LOG_LEVEL` | `INFO` | 日志级别 |
| `DNF_DEBUG` | `false` | 为 `true` 时打印 SQL |
| `DNF_HTTP_TIMEOUT` | `15` | 单请求超时秒数 |
| `DNF_HTTP_RETRIES` | `3` | 请求级重试次数（腾讯接口 401/504 与网络异常时重试） |
| `DNF_RETRY_BACKOFF` | `0.5` | 退避基数秒，按指数增长（0.5 → 1 → 2…） |
| `DNF_ACTIVITY_RETRIES` | `2` | 整轮活动遇网络错误时的最多执行次数（含首次） |
| `DNF_WEBHOOK_ENABLED` | `false` | 是否推送执行汇总通知 |
| `DNF_WEBHOOK_URL` | 空 | Webhook 地址（企业微信/钉钉/Telegram/自定义） |
| `DNF_WEBHOOK_TYPE` | `auto` | `auto`/`wecom`/`dingtalk`/`telegram`/`generic`，auto 按 URL 推断 |
| `DNF_WEBHOOK_SECRET` | 空 | 钉钉加签密钥（可选） |
| `DNF_WEBHOOK_TIMEOUT` | `10` | 通知请求超时秒数 |

时间存储统一为 naive UTC，业务判定按 `DNF_TIMEZONE` 换算。改动时区后，活动 JSON 里的时间窗口会按新时区重新判定。

**执行结果通知**：开启 `.env` 里的 `DNF_WEBHOOK_ENABLED=true` 并填入 `DNF_WEBHOOK_URL` 后，每次 `run` 结束会推送一条汇总（成功/跳过/失败数 + 每项明细）。支持企业微信群机器人、钉钉群机器人（加签填 `DNF_WEBHOOK_SECRET`）、Telegram Bot 和自建服务（通用 JSON `{"title","text"}`）；`auto` 会按 URL 自动识别平台。通知失败不会影响领取结果。配合定时执行（见 [定时执行指南](docs/scheduling.md)）可在每天领取后自动收到汇报。

---

## 架构

```text
src/app/
├── cli.py                     # 命令行入口：参数解析与命令分发
├── config.py                  # 配置加载与启动校验（密钥、时区）
├── accounts.py                # 账号、登录态、活动开关的增删查
├── runner.py                  # 执行引擎：装配上下文、捕获异常、落库
├── session_verify.py          # 登录态只读探测
├── crypto.py / security.py    # 签名算法与 Fernet 加解密
├── models/                    # SQLAlchemy ORM（账号/会话/开关/扩展凭证/记录）
├── db.py                      # engine / session / schema
├── sessions/                  # 扫码登录、QC 登录（playwright）
├── http/                      # HTTP 客户端与腾讯接口 URL 构造
├── services/role_binding.py   # 道聚城角色 → 活动角色自动绑定
├── activities/
│   ├── base.py                # Activity 抽象、ActivityContext、ActivityResult
│   ├── registry.py            # 活动注册表
│   ├── step_client.py         # 步骤执行器协议（两套引擎共用）
│   ├── ide.py                 # IDE 请求客户端（token、已领取态）
│   ├── http_client.py         # 通用 HTTP 请求客户端（认证/渲染/JSONP）
│   ├── config_loader.py       # JSON 配置加载与校验（ide / http）
│   ├── configured_ide.py      # IDE 配置驱动执行引擎
│   ├── configured_http.py     # HTTP 配置驱动执行引擎
│   ├── builtin/               # Python 适配器（道聚城签到、编年史、心悦 WPE/app、小酱油）
│   └── definitions/*.json     # ★ 活动定义（新增活动改这里）
├── ui/                        # Web UI（NiceGUI）
│   ├── app.py                 # 页面注册与启动入口
│   ├── services.py            # UI 服务层（复用业务逻辑 + 二维码会话）
│   ├── navigation.py          # 页签导航
│   ├── form_editor.py         # 活动配置表单编辑器（填表式 → JSON）
│   └── pages/                 # 五个页面模块
└── core/                      # 日志、常量、时间工具

Dockerfile / docker-compose.yml # 容器部署（Web UI + 二维码扫码）
data/dnf_helper_local.db       # 本地数据库（已 gitignore）
docs/activity-config.md        # ★ JSON 配置完整参考
docs/activity-editor.md        # ★ 活动配置编辑器操作教程
docs/scheduling.md             # ★ 定时执行指南（cron / Docker / GitHub Actions）
.github/workflows/daily.yml    # 每日定时执行示例（自托管 runner）
docker-compose.cron.yml        # Docker 定时执行示例（ofelia）
```

一次 `run` 的调用链：

```text
cli.run
  └─ runner.run_activity_for_account
       ├─ 解密登录态 + 扩展凭证、构造 ActivityContext
       ├─ get_activity(code)
       │    ├─ engine=ide  → ConfiguredIdeActivity → IdeClient
       │    ├─ engine=http → ConfiguredHttpActivity → ConfiguredHttpClient
       │    └─ Python 活动 → builtin/（签到、编年史、心悦 WPE/app、小酱油）
       ├─ [可选] RoleBindingService 读取道聚城角色
       ├─ Activity.run()
       │    └─ _execute_steps() 逐条执行 JSON steps（两套引擎共用）
       └─ 写 RunRecord（success / failed + category）
```

---

## 当前活动

| code | 名称 | 引擎 | 内容 | 有效期 / 前置 |
| --- | --- | --- | --- | --- |
| `dnf_bind_phone` | 绑定手机活动 | IDE | 首次绑定奖励、每月积分、代币券兑换 | 长期 |
| `dnf_jinggai_pk_gift` | 井盖杯决斗场 | IDE | 见面礼、8 项每日/每周任务、30 档累计奖励、排名奖励 | 官方页已下线（待返场） |
| `dnf_luodiye` | DNF 落地页活动 | IDE | 见面礼、每日活跃礼、补签任务、循环抽奖、8 档累计奖励 | 至 2027-01-06 |
| `dnf_recall_guide` | 回流引导秘籍 | IDE | 记录浏览、领回归礼包 | 窗口已结束（待返场） |
| `dnf_lucky_coin` | 土罐的幸运金币 | HTTP | 每日任务、快速抽奖、挑战奖、积分兑换 | 至 2026-12-06；需助手三件套 |
| `dnf_bbs_signin` | DNF 论坛签到 | HTTP | 论坛每日签到 | 需 `bbs_cookie` |
| `xiaojiangyou` | 小酱油周礼包 | Python | 每周礼包、生日礼包 | 需 QC + 道聚城角色 |
| `xinyue_battle_ground` | 心悦特权专区 | Python | 按等级领周/月礼包、返利勇士币 | 需 `xy_openid`/`xy_token` |
| `djc_daily_sign` | 道聚城每日签到 | Python | 每日签到、聚豆、累计签到奖励 | 需道域 `skey` + QC 登录态；新版 IGW 链路 |
| `dnf_chronicle` | DNF 助手编年史 | Python | 签到奖励、任务经验、等级奖励、兑换、抽奖、QQ 绑定、固定搭档绑定 | 需助手三件套；自动匹配搭档服务已下线 |
| `xinyue_app` | 心悦 app 兑换 | Python | 抓包密文回放兑换 | 需 `xy_openid`/`xy_token` + `xyapp_body_*` 密文 |

几个活动的额外说明：

- **道聚城签到**：走新版 IGW `app.sign.query/checkin/receive/record` 链路，客户端参数对齐 Android v5.0.7.38
  （`appVersion=5007038`、64 位 `sDeviceID`）。`sDjcSign` 明文为
  `账号标识 + "+" + sDeviceID + "+" + 毫秒时间戳 + "+" + appVersion`，经 AES-ECB + RSA/PKCS1 加密后转 hex；
  注意签名用**毫秒**时间戳，而 URL 里的 `djcRequestId` 用**微秒**。依赖道域 `skey`（派生 `p_tk`）与 QC 登录态，
  两个登录态需都有效。重复领取返回「礼包单版本new异常」视为已领取。
- **编年史**：userId/token/uniqueRoleId 需按旧版方式配置（推荐 `helper-link-import`），与旧版一样是账号级配置。脚本可完成签到/礼物、任务经验领取、等级奖励、兑换、抽奖、QQ 绑定与固定搭档绑定；只有周任务 `047/008/049` 会 `actionreport`，其余任务只尝试领取经验不做无效上报。助手签到、浏览资讯、游戏内行为任务无法脚本完成，需手动或 auto.js。自动匹配搭档依赖作者自建服务，现已不可用；有固定搭档时可用 `helper_partner_userId` 让脚本绑定。
- **心悦 app**：加密在 App 端完成，仓库无算法/密钥，只能像旧版一样回放用户抓包密文。把十六进制 body 存成 `xyapp_body_<操作名>` 凭证即可；密文是否与账号/时间绑定无法保证，失败需重新抓包。

凭证的四类获取方式见上文「扩展凭证」；除心悦 app 密文外都可以用命令行自动获取。

配置字段、两套引擎的区别、变量渲染、如何从旧版迁移活动，见 **[活动配置文档](docs/activity-config.md)**。

---

## 开发

```bash
uv sync                 # 安装依赖（含 dev 组）
uv sync --group qr      # 额外装 playwright

make test               # uv run pytest
make lint               # uv run ruff check .
make type               # uv run mypy src
make run                # uv run python -m app.cli
```

当前测试 213 个，全部通过；静态检查 ruff 与 mypy（strict，65 个源文件）均无问题。

新增 IDE/HTTP 活动：在 `src/app/activities/definitions/` 放一个 JSON 文件即可，加载器会自动注册，CLI 无需改动；需要私有签名或抓包回放的活动在 `builtin/` 下写 Python 适配器。配置写错会在启动时抛 `ValueError` 并指出文件和原因。

## 变更记录

版本变更见 [CHANGELOG.md](CHANGELOG.md)。活动 JSON 配置的完整参考见 [docs/activity-config.md](docs/activity-config.md)，编辑器操作教程见 [docs/activity-editor.md](docs/activity-editor.md)。

---

## 安全说明

- 工具默认只在本机运行；Web UI 默认监听 `0.0.0.0:8080`（便于 Docker / 局域网访问），**请不要直接暴露到公网**。只在本机使用时建议 `uv run python -m app.cli ui --host 127.0.0.1` 把监听限制在回环地址，或用防火墙/反代加访问控制。CLI 命令本身不开放任何端口。
- `skey`、`openid`、`access_token` 和完整 Cookie 经 `DNF_SECRET_KEY` 派生密钥加密后入库。
- 不要把 `.env`、`data/` 或数据库文件提交到版本库（已配置 gitignore）。
- 不要在公共电脑上保存他人账号登录态。
- 登录态失效后重新扫码或导入，不要复用过期 Cookie。

---

## 常见问题

### 启动提示 `DNF_SECRET_KEY`

密钥缺失、过短或仍是占位值。生成随机字符串写入 `.env`；注意更换密钥会使旧登录态失效。

### 扫码后没有保存账号

确认浏览器中已完成登录且 Cookie 中存在 `uin`。若只生成了 QC 凭证而没有 `uin/skey`，改用 `import-cookie` 手动导入。

### 提示「请先绑定大区」

这是账号状态问题，不是登录态失效。打开对应活动页，用同一个 QQ 登录并绑定 DNF 大区/角色，再重新执行。若已绑定道聚城角色，工具会尝试自动完成活动页绑定。

### 执行时报登录态失效

```bash
uv run python -m app.cli verify --account <账号ID>
```

按提示重新扫码或重新导入 Cookie。

### 活动显示「当前不在活动开放时间」

JSON 的 `time_windows` 没覆盖当前日期。时间窗口按 `DNF_TIMEZONE` 判定，确认时区设置和活动实际开放期。

### 想换数据库位置

```bash
export DNF_DATABASE_URL=sqlite:///./data/another.db
uv run python -m app.cli init
```

### 活动配置怎么改

推荐直接用 Web UI 的「活动配置」页编辑（校验 + 保存即生效 + 单步调试），详见 [活动配置与单步调试（UI）](#活动配置与单步调试ui)。编辑器各区块怎么填、如何从零做一个活动，见 [活动配置编辑器使用教程](docs/activity-editor.md)。

手写配置请看 [活动配置文档](docs/activity-config.md)：包含全部顶层字段、四种步骤类型、变量系统、条件操作符、循环与提前跳出、完成码语义，以及从旧版活动迁移的具体做法。
