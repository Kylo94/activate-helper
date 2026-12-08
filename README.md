# dnf-helper

<p align="center">
  <img src="src/app/assets/icon.png" alt="DNF 蚊子腿助手图标" width="128">
</p>

DNF「蚊子腿」活动领取工具，提供 **CLI** 与 **Web UI** 两种形态。把多账号、登录态、活动执行与运行记录收拢到一个界面里，普通活动用 JSON 声明即可新增，复杂接口保留 Python 适配器。

> 图标为爪印 + 对勾徽章，寓意「一键领取」。源码在 `src/app/assets/icon.svg`，由 `packaging/render_icon.py` 纯标准库渲染出 PNG/ICO，不依赖第三方绘图库。

- 当前版本：`1.25.0`
- 运行形态：本地 CLI 或浏览器 Web UI（NiceGUI），SQLite 文件持久化；可 Docker 部署
- 活动定义：`src/app/activities/definitions/*.json`，详见 [活动配置文档](docs/activity-config.md)

## 它能做什么

1. **本地扫码登录**、账号密码登录或手动导入浏览器 Cookie，登录态加密后存在本地 SQLite；可先只建账号名，再逐步补登各类凭证。
2. **多账号**独立管理，每个账号各自保存登录态、设备指纹和活动开关。
3. **双引擎 + 配置化**：IDE 与 HTTP 活动都由 JSON 描述，共用同一套步骤执行器；少数需要私有签名或复杂流程的活动由 Python 适配器实现。
4. **自动角色绑定**：读取道聚城已绑定的 DNF 角色，自动完成活动页的大区/角色绑定。
5. **失败可追溯**：每次「账号 × 活动」执行都落一条运行记录，区分业务跳过、业务失败和内部异常。

## 安装

| 项 | 要求 |
| --- | --- |
| Python | 3.12+（见 `.python-version`） |
| 包管理 | `uv` |
| 扫码登录 | 可选依赖 `playwright` + 本机图形浏览器 |
| 系统 | Windows / macOS / Linux（含无头服务器与 Docker） |

```bash
uv sync                 # 安装依赖（含 dev 组）
uv sync --group qr      # 如需扫码登录，额外装 playwright
uv sync --group build   # 如需本地打包单文件，额外装 pyinstaller
```

**免环境打包版**：GitHub Releases 为 Windows / Linux / macOS 三个平台各提供两种形态（推送 `v*` tag 自动构建发布）：

| 形态 | 产物 | 说明 |
| --- | --- | --- |
| 精简版 | `dnf-helper-<平台>` / `.exe` | 单文件，体积小；首次扫码时按需下载浏览器内核（约 130MB） |
| 完整版 | `dnf-helper-<平台>-full.zip` | exe + 内置 Chromium，解压即用，无需联网下载浏览器 |

双击 exe 打开的是**原生桌面设置面板**（无终端窗口），可检测环境、查看/下载浏览器内核、设置每天定时领取与开机自启；点「启动主程序」才打开浏览器 Web UI。带参数的命令行入口照常可用（定时任务用 `run --all`）。首次数据落在 `~/.dnf-helper/`（可用 `DNF_USER_DATA_DIR` 覆盖）。源码运行与打包版共用同一套登录态格式，可互相迁移数据目录。

**Docker 镜像**：推送 `v*` tag 后，GitHub Actions 自动构建镜像并推送到 Docker Hub `kylo94c/activate_helper`（`latest` 与版本号标签）；`docker compose up -d` 直接从 Docker Hub 拉取，无需本地源码或 `docker build`。仓库需配置 `DOCKERHUB_USERNAME` / `DOCKERHUB_TOKEN` 两个 Actions secrets，详见 [打包与发布](docs/packaging.md)。

准备 `.env`（可选，可从 `.env.example` 复制；不配也能直接运行）：

```dotenv
DNF_TIMEZONE=Asia/Shanghai
```

登录态加密密钥**无需手动生成**：首次启动时程序自动生成并保存到数据库同目录的 `secret.key`，之后自动复用。如果想自己指定，在 `.env` 里加 `DNF_SECRET_KEY=<至少 16 位的随机字符串>`（如 `python -c "import secrets; print(secrets.token_urlsafe(48))"`），显式配置优先于自动生成。然后初始化数据库：

```bash
uv run python -m app.cli init
```

> **密钥只生成一次。** 更换密钥或只搬数据库不搬 `secret.key`，已保存的登录态都无法解密，必须重新导入。`.env`、`data/` 均已在 `.gitignore` 中。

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
```

如果更喜欢图形界面，启动 Web UI 后在「账号」页完成登录、在「工作台」页勾选活动并运行即可：

```bash
uv run python -m app.cli ui                              # http://127.0.0.1:8080
uv run python -m app.cli ui --host 0.0.0.0 --port 9000 --show
```

## 开发

```bash
make test               # uv run pytest
make lint               # uv run ruff check .
make type               # uv run mypy src
make run                # uv run python -m app.cli
```

当前测试 488 个，全部通过；静态检查 ruff 与 mypy（strict，88 个源文件）均无问题。

新增 IDE/HTTP 活动：在 `src/app/activities/definitions/` 放一个 JSON 文件即可，加载器会自动注册，CLI 无需改动；需要私有签名或复杂流程的活动在 `builtin/` 下写 Python 适配器。

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [Web UI 使用指南](docs/web-ui.md) | 四个页面、表单编辑器与单步调试、扫码登录（本地/容器）、Docker 部署、定时执行入口 |
| [CLI 命令参考](docs/cli-reference.md) | 全部命令与参数、账号与活动开关、执行语义与运行记录字段 |
| [本轮改动总览](docs/change-summary.md) | 扫码登录统一化与免重复登录、分发链路修复的主题汇总与关键决策 |
| [活动生成记录](docs/activity-generation/dnf_column_subscribe.md) | 从分享链接逆向接口、生成「专栏订阅有礼」脚本与测试的全过程 |
| [gbot 活动生成记录](docs/activity-generation/dnf_miracle_gift.md) | 从 gbot/Ceiba 页面还原 WPE 网关接口，生成「神迹冒险家见面礼」脚本与测试的全过程 |
| [卡赞里程碑活动生成记录](docs/activity-generation/kazan_milestone.md) | 从独立 H5 官网还原两段式鉴权与里程碑接口，生成「卡赞预约里程碑」脚本与测试的全过程 |
| [微信签到活动生成记录](docs/activity-generation/wechat_circle_signin.md) | 从二维码识别、微信 XWeb Inspector 抓包到 ACS 签到/领奖接口还原，生成「微信游戏圈签到有礼」脚本与测试的全过程 |
| [START 云游戏活动生成记录](docs/activity-generation/start_dnf_cloud_welfare.md) | 从 START SPA bundle 还原 query-act / PaasFlow 任务与抽奖链路，生成「START DNF云游戏福利」脚本与测试的全过程 |
| [心悦赏光杯活动生成记录](docs/activity-generation/xinyue_shangguang_cup.md) | 从 tgclub/Ceiba bundle 还原 WPE 资格 flow 与动态 holdList 领取链路，生成「心悦赏光杯」脚本与测试的全过程 |
| [DNF WeGame 嘉年华活动生成记录](docs/activity-generation/dnf_wegame_carnival.md) | 从 Milo act.desc.js 还原 token→flowId 映射与 amesvr 资格/领取链路，生成「DNF WeGame嘉年华」脚本与测试的全过程 |
| [DNF 井盖杯挑战赛活动生成记录](docs/activity-generation/dnf_cover_challenge.md) | 从 Milo act.desc.js 还原 token→flowId 映射，生成见面礼/任务经验/战令奖励领取脚本与测试的全过程 |
| [登录流程速查](docs/login-guide.md) | 最省事的登录配置、五渠道快捷入口、缓存复用与 skey 自动重登全流程、排障速查 |
| [登录态与凭证管理](docs/credentials.md) | 扫码/Cookie/账密登录、自动重登方式、QC 与助手三件套、助手 QQ 扫码登录（主用）/网页回填（备用）、论坛/心悦凭证、登录态验证 |
| [配置与安全](docs/configuration.md) | 全部 `DNF_*` 环境变量、Webhook 通知、安全注意事项 |
| [架构与活动清单](docs/architecture.md) | 目录结构、一次 `run` 的调用链、当前活动与前置条件 |
| [常见问题](docs/faq.md) | 密钥、登录态、角色绑定、活动时间窗等高频问题 |
| [活动配置文档](docs/activity-config.md) | JSON 全部字段、七种步骤类型、表达式与认证插件、变量系统、条件与循环、新增活动步骤 |
| [活动日期清单](docs/activity-dates.md) | 当前所有活动的起止时间、开放/结束状态与长期活动说明 |
| [活动配置编辑器使用教程](docs/activity-editor.md) | 从零新建活动的逐步示例 |
| [定时执行指南](docs/scheduling.md) | 系统 cron / Docker ofelia（GitHub Actions 定时形态暂移除，后续重做） |
| [打包与发布](docs/packaging.md) | 三平台单文件打包、Docker Hub 镜像构建与拉取、tag 触发 Release、数据目录与无头登录 |
| [变更记录](CHANGELOG.md) | 各版本变更明细 |

本机使用时建议把 Web UI 监听限制在回环地址，不要暴露到公网；完整安全说明见 [配置与安全](docs/configuration.md)。
