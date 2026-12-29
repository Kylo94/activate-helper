# 阿拉德小管家

> 🌐 **项目主页**：[https://kylo94.github.io/activate-helper/](https://kylo94.github.io/activate-helper/) — 特性展示、实机截图与下载入口

<p align="center">
  <img src="src/app/assets/icon.png" alt="阿拉德小管家图标" width="128">
</p>

**阿拉德小管家** —— DNF「蚊子腿」活动领取助手。把多账号、登录态、活动执行与运行记录集中到一处；活动以声明式 JSON 描述为主，需要私有签名或复杂流程时用 Python 适配器扩展。提供桌面设置面板、Web UI 与 CLI 三种使用方式，支持本地运行与 Docker 部署。

> 图标为爪印 + 对勾徽章，寓意「一键领取」。图标资源由 `packaging/render_icon.py` 用纯标准库生成 PNG/ICO/ICNS（不依赖第三方绘图库，CI 构建前自动重新生成），`src/app/assets/icon.svg` 为等形矢量源。

当前版本：`6.2.29`

## 主要特性

- **桌面启动器**：打包版双击即可打开原生 GUI，检测环境（含服务端口与浏览器内核状态）、按需下载浏览器（带进度与安装校验）、设置定时领取与开机自启，默认不显示终端；统一承担客户端热更新与重启、活动包更新与重启主服务、激活码与授权状态显示（发现新版本会弹窗展示更新内容并可直接更新），以及数据目录迁移与冗余清理。Web 界面只保留工作台、账号、运行记录、活动定义 / 调试四个业务页签。
- **多账号管理**：登录态加密后存本地 SQLite，可先建账号再逐步补齐各渠道凭证；默认配置账号按「大号/主号优先，无主次关系则按账号创建顺序」选取。
- **配置化活动与动态活动包**：JSON 步骤执行器负责常规活动，Python 适配器处理私有签名与复杂流程；授权服务端可下发收费活动插件（需授权）与客户端源码热更新（免费、无需授权），无需重装整包；登录态按活动所需渠道预检，skey 过期不牵连道聚城/论坛/心悦/助手活动。
- **Web 工作台**：执行进度直接画在活动卡片上（进度条扫满 + 状态配色 + 明细弹窗），视口跟随当前卡片滚动；设置弹窗按账号独立保存，活动设置由插件 schema 通用渲染。
- **自动角色绑定**：从道聚城读取已绑定角色，自动完成活动页的大区/角色绑定。
- **运行可追溯**：每次执行都落运行记录，区分业务跳过、业务失败与内部异常。
- **精简打包**：所有平台只发布精简版（不含浏览器驱动与内核），日常扫码领取开箱即用；需要浏览器兜底时在启动器「浏览器内核」页手动点击下载，优先复用系统 Chrome/Edge，没有才下载 Chromium（支持国内镜像）。

## 快速开始

**打包版**：从 GitHub Releases 下载对应平台的单个文件即可（Windows `.exe`、Linux 无后缀可执行文件、macOS `.zip` 内含 `.app`），不含浏览器内核。首次用到浏览器功能时，在启动器「诊断 → 管理内核」页选择已安装的系统 Chrome/Edge/Chromium（只补约 40–52MB 驱动），或下载独立 Chromium 内核（约 136–184MB，国内镜像优先）后切换；Web UI 顶栏「管理内核」提供同样页面，下载期间关闭页面不中断。

内置浏览器的作用是登录态兜底，日常领取本身不依赖它：QQ 主态、道聚城、助手凭证的扫码走纯 HTTP，论坛由主态 skey 静默补齐、心悦复用道聚城票据，都不需要浏览器。只有在下列场景才用到浏览器内核——扫码弹窗里的**「备用：浏览器扫码」**（打开腾讯原登录页扫码，可用已记住的头像快捷登录、补齐道域 skey）、论坛/心悦自动补齐失败后的浏览器兜底，以及少数依赖 JS 渲染的页面；自动账密重登当前暂停。

双击打开启动器，在「更新」页检查客户端/活动包更新、在「授权」页查看或提交激活码；点「启动服务」后在后台启动 Web UI，按钮就地变绿并切换为「打开应用主页」；在 Web「账号」页配置登录态，在「工作台」页选择活动并运行。设置面板的环境检测会检查服务端口，被占用时自动改用空闲端口，不会因端口冲突启动失败；左侧「诊断 → 管理内核」页可在已安装系统浏览器间切换，独立内核默认未下载并带下载按钮（进度条展示，关闭页面不中断）；「诊断 → 数据目录」页可查看占用、清理旧热更新版本与重复数据、迁移数据目录或单独修改数据目录位置。详见 [打包与发布](docs/packaging.md) 与 [登录流程速查](docs/login-guide.md)。

**开发环境（源码）**：需要 Python 3.12+ 与 `uv`。先安装依赖：

```bash
uv sync                             # 如需扫码登录再加 uv sync --group qr
```

两种界面，按需要选一个启动：

```bash
uv run python -m app.cli desktop    # 桌面设置面板（tkinter，与打包版双击看到的一致）
uv run python -m app.cli ui         # Web UI，浏览器访问 http://127.0.0.1:8080
uv run python -m app.cli ui --show  # Web UI 启动后自动打开浏览器；可加 --host / --port 改监听
```

桌面设置面板可检测环境、按需下载浏览器内核、设置定时领取与开机自启；点面板里的「启动服务」会在后台拉起 Web UI，再点「打开应用主页」进入（在「账号」页配置登录态、「工作台」页选活动运行）。不用界面、直接在命令行一键领取用 `uv run python -m app.cli run --all`（定时任务场景）。登录态加密密钥首次启动时自动生成并持久化，无需手动配置。完整命令参数见 [CLI 命令参考](docs/cli-reference.md)，Web UI 页面与扫码登录见 [Web UI 使用指南](docs/web-ui.md)。没有启动器（源码 / Docker / Linux 无桌面）时：Web UI 右上角「维护」弹窗可激活授权、同步活动包、下载客户端热更新并查看版本/数据目录/内核；定时领取用 `uv run python -m app.cli schedule set --time 08:00`，运行诊断用 `uv run python -m app.cli doctor`。

## 文档

| 文档 | 内容 |
| --- | --- |
| [Web UI 使用指南](docs/web-ui.md) | 界面功能、表单编辑器与单步调试、扫码登录、Docker 部署 |
| [CLI 命令参考](docs/cli-reference.md) | 全部命令与参数、执行语义与运行记录字段 |
| [登录流程速查](docs/login-guide.md) | 各渠道登录方式、缓存复用与排障 |
| [登录态与凭证管理](docs/credentials.md) | 凭证种类、保存与验证、自动重登 |
| [配置与安全](docs/configuration.md) | `DNF_*` 环境变量、通知与安全注意事项 |
| [活动配置文档](docs/activity-config.md) | JSON 字段、步骤类型、表达式与认证插件 |
| [活动日期与时间窗](docs/activity-dates.md) | 时间窗判定规则与实时活动清单查询方式 |
| [活动配置编辑器使用教程](docs/activity-editor.md) | 从零新建活动的逐步示例 |
| [活动生成记录](docs/activity-generation/) | 各活动从链接到脚本的完整逆向、接口与验证记录 |
| [活动通用化架构调研](docs/activity-architecture-research.md) | 现有活动与活动脚本的边界分析、通用架构与活动生成流水线建议 |
| [架构说明](docs/architecture.md) | 目录结构与一次运行的调用链 |
| [定时执行指南](docs/scheduling.md) | 内置 schedule、systemd、系统 cron 与 Docker ofelia 定时执行 |
| [打包与发布](docs/packaging.md) | 精简版打包、Docker 镜像、Release 触发方式 |
| [常见问题](docs/faq.md) | 高频问题与排障 |
| [变更记录](CHANGELOG.md) | 各版本变更明细 |

本机使用时建议把 Web UI 监听限制在回环地址，不要暴露到公网。

## 开发

```bash
make test    # uv run pytest
make lint    # uv run ruff check .
make type    # uv run mypy src
make run     # uv run python -m app.cli
```
