# 打包与发布

本项目提供三种运行形态：**源码运行**（`uv run`）、**GitHub Releases 单文件打包版**与 **Docker Hub 镜像**。三者共用同一套代码、数据库格式与登录态加密方式。

## Docker 镜像（GitHub 构建）

仅推送整包 tag（`vX.Y.0`，补丁位为 0）时，`.github/workflows/docker.yml` 与 Release workflow 同时触发：前者用根目录 `Dockerfile` 构建 `linux/amd64` 镜像并推送到 Docker Hub；补丁版本 `vX.Y.Z`（Z 非 0）只走客户端热更新，不触发镜像构建。

| 标签 | 用途 |
| --- | --- |
| `kylo94c/activate_helper:latest` | Compose 默认拉取，始终指向最近一次成功构建 |
| `kylo94c/activate_helper:X.Y.Z` | 固定版本，回滚或复现时改用此标签（如 `6.1.0`） |

前置条件：仓库 Settings → Secrets and variables → Actions 配置 `DOCKERHUB_USERNAME`（用户名）与 `DOCKERHUB_TOKEN`（Access Token，勿用账号密码）。tag 版本必须与 `pyproject.toml` 的 `version` 一致，否则 workflow 主动失败；手动触发（workflow_dispatch）按当前 pyproject 版本构建推送。

部署端只需 `docker-compose.yml`、`.env` 与数据目录，不 clone 源码、不本地构建：

```bash
docker compose pull
docker compose up -d
```

`docker-compose.yml` 设了 `pull_policy: always`；`docker-compose.cron.yml` 的 setup 与 ofelia 任务容器同样拉取远端镜像（任务容器带 `--pull=always`）。数据仍在宿主机 `./data` 或命名卷 `dnf-data`，不会写进镜像。需要本地调试镜像时也可 `docker build -t kylo94c/activate_helper:dev .`，但发布只走 CI。

## 打包版：仅精简版

推送整包 tag（`vX.Y.0`，补丁位为 0）后，GitHub Actions 自动为三个平台构建**精简版**并发布 Release；**不再构建内置浏览器的完整版**：

| 平台 | Runner | 产物 |
| --- | --- | --- |
| Windows x64 | `windows-latest` | `dnf-helper-<版本>-windows-x64.exe` |
| Linux x64 | `ubuntu-22.04` | `dnf-helper-<版本>-linux-x64` |
| macOS arm64 | `macos-15` | `dnf-helper-<版本>-macos-arm64.zip`（内含 `.app`） |

产物文件名会带上版本号（如 `dnf-helper-6.1.0-windows-x64.exe`），下载后能直接分辨版本；包内可执行文件仍叫 `dnf-helper` / `dnf-helper.exe` / `dnf-helper.app`，不随版本变化。构建前会由 `packaging/render_icon.py` 重新生成图标资源。

- **全部精简打包**：Windows / Linux 是 PyInstaller 单文件，macOS 是 `.app` 应用包（均为 `packaging/dnf-helper.spec` 产出，macOS 再由 `packaging/build_app.py` 压成 zip）。所有包都**不含 Playwright 驱动与浏览器内核**；需要浏览器能力时，在客户端启动器的「诊断 → 管理内核」页**手动点击「下载独立内核」**：从授权服务器免费拉取对应平台的 Playwright 驱动（Python 包 + 同步 API 所需的 greenlet 扩展 + node + cli.js，约 40–52MB）到 `~/.dnf-helper/playwright-runtime/`，随后优先复用系统已装的 Google Chrome / Microsoft Edge（Playwright 通过 `channel` 驱动，无需再下内核）；没有系统浏览器才下载 Chromium（约 136–184MB，不再附带 Headless Shell，无头扫码使用 Chromium 新无头模式）。
- 下载的内核统一放在用户数据目录 `~/.dnf-helper/browsers/`；旧版 `.local-browsers` 或 exe 同级旧 `browsers/` 中已有的内核会自动迁移复用，启动时只在真正下载内核时才按需创建目录，不再在 exe 同级自动生成 `browsers/`。日常扫码领取完全不需要内核。

**内置浏览器（Playwright Chromium）的作用**——只用于登录态获取，活动领取本身不依赖它：

| 能力 | 说明 | 需要浏览器 |
| --- | --- | --- |
| 手机扫码登录（QQ 主态 / 道聚城 / 助手） | 页面投屏二维码，手机确认即写入凭证，宿主机与容器一致 | 否（纯 HTTP） |
| 论坛 / 心悦自动补齐 | 主态 skey 静默登录论坛、道聚城票据复用为心悦凭证 | 否（自动补齐失败才降级浏览器） |
| **账密自动登录** | 当前暂停，保存的密码仅保留给后续版本；失效时直接弹二维码 | 暂不使用 |
| **打开原网页扫码 / 头像快捷登录** | 扫码弹窗的「备用：浏览器扫码」打开腾讯原登录页；固定 profile 记住已登录账号，下次显示头像，点一下即可登录；道聚城移动端扫码不写道域 skey，此方式可补 | 是 |
| 论坛 / 心悦浏览器兜底 | 自动补齐失败时点「浏览器登录」，浏览器打开对应页面扫码或复用头像 | 是 |

浏览器 profile 固定在 `~/.dnf-helper/browser-profile/`（持久化），删除该目录可清除头像等浏览器登录态，不影响数据库凭证。容器内无图形界面，所有需要浏览器的能力都不可用，会提示改用纯 HTTP 扫码；详见 [无头环境的登录](#无头环境的登录) 与 [登录流程速查](login-guide.md)。

双击 exe（无命令行参数）显示的是 tkinter 桌面设置面板（终端默认隐藏，窗口固定 700×580 并居中）。面板按使用频次分三层：顶部常驻状态带显示当前版本号、热更新版本与服务状态胶囊（版本徽章可点击，弹出屏幕居中的更新历史弹窗浏览各历史热更新版本与说明；使用须知、定时领取说明、浏览器内核说明等弹窗也统一为同风格居中弹窗，按 Esc 或右上角按钮关闭），侧栏底部常驻「最近更新」摘要（客户端 / 活动包最后更新时间，导航项优先布局不会被摘要挤出）；中间为左侧分级目录 + 右侧内容页——「常用」组的「服务与更新」放主服务与更新卡片（首屏默认），「计划任务」组收「定时领取」「启动选项」（开机自启与「后台运行」，勾选显示「✓」对号），「诊断」组收「运行环境」（完整环境检测，浏览器内核未安装时提示「可选下载」）与「管理内核」（已安装系统浏览器之间一键切换，独立内核默认未下载、可后台下载并切换，关闭页面不中断下载）；底部常驻「退出」。「更新」卡片会在启动器打开时自动只读检查客户端热更新与活动脚本包，也可随时点「检查更新」/「立即更新」；发现新版本时启动器会主动弹出「发现新版本」确认框，列出客户端热更新 / 活动脚本包的版本号与完整更新内容，点「是」直接进入下载校验流程，点「否」暂缓并可在「更新」页手动更新（同一版本只提示一次，失败后重试会再次提示）；下载与校验全程显示进度条，完成后进度条置满并弹窗告知结果（客户端热更新点「重启客户端」只重启启动器（先停旧主服务且不自动拉起，需手动点「启动服务」）；活动脚本包点「重启主服务」时按钮与右上角胶囊先显示「启动中」动画，`/health` 就绪后才恢复绿色运行态）。启动器拉起的 Web 服务带 `DNF_LAUNCHER_UPDATE_CHECKED=1` 标记，首页不再重复弹更新提示；Docker / 直接 `python -m app.cli ui` 仍保留 Web 启动检测与进度条。点「启动服务」后 Web UI 在**独立后台子进程**里启动，面板主线程不阻塞，**不自动弹浏览器、也不弹引导弹窗**；启动后主按钮就地变绿并切换为「打开应用主页」，状态胶囊同步转绿，点击才打开浏览器（端口漂移会从日志解析真实地址）。窗口启动时居中显示，按钮/卡片/胶囊均采用圆角现代样式与系统无衬线字体。面板实时显示「● 主服务运行中 / ○ 主服务未启动」，底部有「后台运行」勾选（默认开启，持久化在 `launcher-prefs.json`）：**勾选时点「退出」或关窗口会询问是否同时关闭后台服务**，选「是」彻底关闭服务与程序，选「否」最小化到任务栏（服务继续后台运行，点任务栏图标可恢复面板），选「取消」返回面板；**不勾选时点退出直接关闭后台服务并彻底退出，不再询问**。重新打开面板能识别后台服务并提供「打开应用主页」或「关闭服务」。环境检测会检查服务端口（默认 8080），被占用时自动向上改用空闲端口，启动日志写入用户数据目录的 `desktop-service.log`，pid 记在 `desktop-service.state.json`，不会因端口冲突失败；浏览器内核检测后才显示动作——已安装显示就绪，未安装才出现「下载浏览器」按钮（首次下载显示驱动与内核进度条，完成后复核内核是否真的就位）。「诊断 → 数据目录」显示当前目录路径、总占用与 Top 条目，只读扫描旧热更新版本、嵌套重复数据、Web/浏览器缓存与临时文件，支持勾选清理、「更改目录并迁移」（在所选文件夹下新建 `.dnf-helper` 子目录，复制校验后切换，旧目录保留可回退）与「修改目录」（只重新指定数据目录、不复制旧数据，用于选错位置后修正）；热更新检查与下载弹窗均显示服务端签名的一行简短更新内容。带参数时仍走原 CLI（定时任务用 `run --all`）。入口在 `packaging/entrypoint.py`，桌面模块在 `src/app/desktop/`。图标由 `packaging/render_icon.py` 纯标准库生成（PNG/ICO/ICNS，CI 构建前自动重新生成），spec 用 `app.ico`、Web UI 用 `icon.png`。

Release 还附带 `SHA256SUMS.txt`，下载后可核对完整性。tag 版本必须与 `pyproject.toml` 的 `version` 一致，否则 workflow 会主动失败，避免发错版本。

打包版无需 Python 或 uv，下载后直接运行：

```bash
# 以下以 6.1.0 为例，实际文件名中的版本号与下载的 Release 版本一致。

# Linux（裸可执行文件）
chmod +x dnf-helper-6.1.0-linux-x64
./dnf-helper-6.1.0-linux-x64 --help
./dnf-helper-6.1.0-linux-x64 ui

# Windows（PowerShell）
.\dnf-helper-6.1.0-windows-x64.exe --help
.\dnf-helper-6.1.0-windows-x64.exe ui

# macOS（zip 解压得到 dnf-helper.app，双击即可；命令行走包内可执行文件）
./dnf-helper.app/Contents/MacOS/dnf-helper --help
./dnf-helper.app/Contents/MacOS/dnf-helper ui
```

### macOS .app 安装包

macOS 产物是真正的 `.app` 应用包（PyInstaller onedir + BUNDLE），可以像普通 Mac 软件一样双击打开、拖进 Dock 或 `/Applications`。**不需要安装**：程序数据统一写在 `~/.dnf-helper/`，与 `.app` 所在目录无关，放下载文件夹直接双击即可，拖进 `Applications` 纯属个人习惯。

从 GitHub 下载的 zip 解压后，`.app` 带 `com.apple.quarantine` 隔离属性，首次双击可能被 Gatekeeper 拦下（"无法验证开发者"）。二选一处理：

```bash
# 方式一：终端去掉隔离属性（推荐，一劳永逸）
xattr -dr com.apple.quarantine dnf-helper.app
open dnf-helper.app

# 方式二：系统设置 → 隐私与安全性 → 找到被拦截的提示 → 「仍要打开」
```

去掉隔离后双击 `dnf-helper.app` 会弹出与 Windows 相同的 TK 设置面板；点「启动服务」后在后台启动，再点「打开应用主页」访问 `http://127.0.0.1:8080`（端口被占用会自动上移，按钮会从日志解析真实地址）。未签名/未公证的 `.app` 每次换机器首次打开都要做一次上述放行，这是 macOS 的常态，不是程序故障。

Windows 直接双击 `dnf-helper-<版本>-windows-x64.exe`（无命令行参数）先打开原生桌面设置面板，可检测环境、按需手动下载浏览器内核、配置定时领取、开机自启与「后台运行」（显示「✓」对号），左侧「更新」页带进度条统一检测/下载客户端热更新与活动脚本包，「授权」页管理激活码与授权状态；点面板里的「启动服务」后，Web UI 在后台启动并显示「主服务：后台运行中」，按钮变成「打开应用主页」（点击才开浏览器）；退出时按「后台运行」勾选决定是否询问：勾选时可选最小化到任务栏让服务继续后台跑（或选「是」彻底关闭），不勾选则直接关闭服务并退出；重开面板点「关闭服务」也可停止。打包版终端默认隐藏，启动失败时用错误弹窗显示原因；从终端带参数运行则打印完整 traceback，交互终端下停在「按回车键关闭窗口...」方便复制报错，正常退出或非交互终端（后台任务 / CI）不会停留——这类场景请显式传子命令。源码环境没有桌面面板，用 `uv run python -m app.cli desktop` 打开同一面板（见 [CLI 参考](cli-reference.md)）。

### 启动器职责与页面

从 v3.6.0 起，更新与授权统一收敛到桌面启动器，Web 只保留「工作台 / 账号 / 运行记录 / 活动定义 / 调试」四个业务页签：

| 启动器页面 | 职责 |
| --- | --- |
| **主服务** | 启动 / 关闭后台 Web 服务、打开应用主页 |
| **更新** | 统一检查与下载客户端热更新（免费）和活动脚本包（需授权），显示版本与一行简短更新内容；点击顶部版本徽章可查看服务端下发的全部更新历史（当前/最新版本带标记）；客户端更新后点「重启客户端」重启启动器面板（不自动启动主服务，需手动点「启动服务」）；活动包更新后若主服务正在运行，点「重启主服务」让新活动注册生效（重启期间按钮与状态胶囊显示「启动中」动画，就绪后恢复绿色；不重启启动器，登录态与授权不受影响） |
| **授权** | 查看本机授权状态与到期/剩余时间、输入激活码直接激活（只绑定当前机器码，不选账号、不校验本地 QQ）、已授权时二次确认同码叠加/换码覆盖、复制用户群号、只读查看使用须知 |
| **计划任务 / 诊断** | 定时领取、启动选项、运行环境、管理内核（系统浏览器切换 / 独立内核下载）、数据目录迁移与清理 |

**为什么活动包更新需要重启主服务**：`remote.sync()` 在启动器进程把新活动写入缓存并在该进程内重新注册；正在运行的 Web 主服务是独立子进程，其内存中的活动注册表不会自动刷新。因此活动包更新成功后，启动器会提示并启用「重启主服务」按钮，仅重启后台 Web 子进程即可加载新活动；主服务未运行时无需重启，下次启动自动生效。

### 客户端热更新（不重装更新客户端）

打包版内置启动引导器，可在不重新下载整包的情况下更新客户端自身的 `app` 代码：

1. 上传并发布热更新包：在客户端仓库执行 `uv run python packaging/publish_hotfix.py`（或 `make hotfix-publish`），跨平台把 `src/app` 下的 `.py` / 内置活动定义 `.json` 与 `pyproject.toml` 上传到服务器 `data/client_app`，调用服务端 `client-bundle-publish` 生成签名清单并递增版本，再回读清单逐文件校验 sha256；也可在服务端仓库执行 `./client_publish.sh`（同样动作，面向 macOS / Linux），或在管理后台「活动包 → 客户端热更新包」查看版本并手动发布。整包版本（`X.Y.0`）会被脚本拒绝并提示改走 tag 打包。
2. 启动器启动时只读检查客户端热更新与活动包更新，发现新版会弹窗列出各更新版本号与完整更新内容，确认（或稍后在「更新」页点「立即更新」）即可下载；也可执行 `client-update` / `activities-sync`。**客户端热更新对所有用户免费、无需 license**；只有付费活动包（`activities-sync`）需要授权，激活码与授权状态也在启动器「授权」页查看与提交。下载包经 Ed25519 验签与逐文件 sha256 校验后原子写入用户目录 `~/.dnf-helper/app_update/`，并显示服务端签名的一行简短更新内容与「重启客户端」按钮；`vN` 版本目录按数字只保留当前生效版 + 1 个回退版，旧版可在启动器「诊断 → 数据目录」清理。仅通过引导器启动的进程（打包版 / `boot_main` / Docker）会加载覆盖层，直接 `python -m app.cli` 源码开发运行不加载覆盖层、不提示。
3. 启动时 `src/app_update_boot.py` 会在任何 `app` 模块导入前校验并挂载覆盖层（`sys.meta_path` 优先加载）；覆盖层缺失/损坏/不兼容自动回退内置代码，不影响启动。原生 `cryptography` 扩展缺失时（如旧 Windows exe 报 `No module named cryptography.hazmat.bindings._rust`）自动回退纯标准库 Ed25519 验签，不阻塞引导。**防降级校验**：启动器安装与引导器加载都会比较热更新包的 `client_version` 与当前内置客户端版本，低于当前客户端的旧包（如服务端残留的 3.x 包）一律忽略，避免新版客户端被旧热更新覆盖；已落盘的旧覆盖目录同样跳过并回退到内置代码。
4. **Windows 重启与进程隔离**：PyInstaller 6.x onefile 的 `_PYI_ARCHIVE_FILE` / `_PYI_APPLICATION_HOME_DIR` 会让子进程复用父进程的 `_MEI` 临时目录；重启客户端与启动后台主服务时均设置 `PYINSTALLER_RESET_ENVIRONMENT=1`，Windows 冻结版以独立分离进程启动，避免新旧进程争抢同一解压目录导致「failed to remove temporary directory _MEI...」或重启后随机缺 `.pyd`。

**能热更新什么**：`src/app` 下的纯 Python 源码（含 `ui/`、`activities/builtin/`、`sessions/` 等）、内置活动定义 JSON、`pyproject.toml` 版本号——绝大多数功能修复与界面调整都覆盖。**哪些仍须整包发版**：`packaging/entrypoint.py` 引导逻辑、`pyproject.toml` 依赖 / Python 版本、原生扩展与打包资源形态变更；热更新包协议不兼容时客户端会拒绝安装并提示更新整包。**注意**：可从免费热更新自愈的最低整包基线是 **v4.0.0**。v3.0.0 及更早客户端的 `app_update.check_update()` / `sync()` 在请求 `/api/v1/client-bundle` 前会先做 license 前置校验，未激活时直接返回「无已激活账号」、根本不发请求，所以即使服务端早已把客户端热更新免费开放，未激活的旧客户端也无法拉到包并自愈；v4.0.0 还包含 PyInstaller 重启隔离、spec 收集 `_rust` 与引导器纯标准库验签兜底等内核级修复。这类问题**热更新解决不了，必须重新触发 GitHub Actions 打包并下载新客户端整包**。客户端检查更新失败/需整包升级时会在启动器「更新」页给出明确原因，不再静默显示「已是最新版本」。

**发布节奏约定**：补丁版本（patch，`vX.Y.Z` 且 Z 非 0）只把最后一位数字加一并发布客户端热更新包，不触发 GitHub Actions 打包；需要重新整包发版时把次版本号加一并保持补丁位为 0（`vX.Y.0`），打对应 tag 触发三平台整包、Release 与 Docker 镜像。整包会把此前补丁版本热更新的全部客户端代码固化进安装包；`v4.0.0` 是首个整合全部热更新成果、修复 Windows 重启与内核下载路径并重建三平台整包与镜像的版本。推送 tag 后由 GitHub Actions 构建三平台安装包；若遇到热更新解决不了的问题，须明确告知用户「重新触发 GitHub 打包并下载新客户端整包」，不要反复发小热更新包让旧内核用户空等。

### 数据落在哪里

打包后 `__file__` 指向临时解压目录（每次启动都变），因此可写数据统一放到用户目录：

| 数据 | 路径 |
| --- | --- |
| SQLite 数据库 | `~/.dnf-helper/dnf_helper_local.db` |
| 可编辑活动定义 | `~/.dnf-helper/definitions/`（首次启动自动复制内置定义作为基线；用户未改动的内置种子会随版本更新/清理，改过的与自建文件保留） |
| 浏览器 profile | `~/.dnf-helper/browser-profile/` |
| 桌面主服务日志 | `~/.dnf-helper/desktop-service.log` |
| 后台服务状态（pid） | `~/.dnf-helper/desktop-service.state.json`（面板重开据此识别后台服务） |

Windows 对应 `%USERPROFILE%\.dnf-helper\`。可用 `DNF_USER_DATA_DIR` 改数据库与 activity 定义目录，用 `DNF_DEFINITIONS_DIR` 单独指定定义目录，用 `DNF_DATABASE_URL` 单独指定数据库；打包版还可在启动器「诊断 → 数据目录」直接更改并迁移（复制校验后切换，旧目录保留可回退），并勾选清理旧热更新版本、嵌套重复数据、缓存与临时文件。只读资源（内置 JSON、RSA 公钥）打进单文件内部，无需额外文件。

### 首次扫码登录

QQ 主态、道聚城与助手凭证的扫码不需要浏览器内核，打包版开箱即用；论坛由主态 skey 静默登录、心悦复用道聚城票据，也随二者自动补齐、无需浏览器内核。所有打包版都不含 Playwright 浏览器内核（避免安装包过大）；只有论坛/心悦**自动补齐失败后的浏览器兜底**、COLG 论坛 QQ 扫码或各扫码弹窗里的「备用：浏览器扫码」才需要，届时在启动器「诊断 → 管理内核」页**手动点击「下载独立内核」**（也可先切换已安装的系统浏览器，只补约 50MB 驱动）：先补齐 Playwright 驱动并优先复用系统 Chrome/Edge，没有系统浏览器才从**国内镜像**（npmmirror，实测约 16~30 秒）下载 Chromium，失败回退官方源；`PLAYWRIGHT_BROWSERS_PATH` 统一指向用户数据目录 `~/.dnf-helper/browsers/`（旧 `.local-browsers` 或 exe 同级旧 `browsers/` 自动迁移；启动时不创建目录，不再在 exe 同级生成 `browsers/`），避免冻结版 Python 驱动与 Node CLI 下载目录不一致导致「内核下载完成但未检测到 Chromium」；下载期间显示源、百分比与速度，安装前自动清理中断留下的半成品目录，完成后复核可执行文件确实存在并在失败时给出具体路径。命令行提前准备可用：

```bash
./dnf-helper-* qr-login --name 大号 --http   # QQ 主态：纯 HTTP，无需浏览器
./dnf-helper-* qc-login --account 1 --http   # 道聚城：纯 HTTP，无需浏览器
./dnf-helper-* qr-login --name 大号          # 浏览器扫码，需 Playwright
```

无头服务器 / Docker 下没有图形界面，走 Web UI 的二维码投屏（见下文），账密登录会自动禁用。

## 无头环境的登录

判断条件是 `/.dockerenv` 存在或 `DNF_IN_DOCKER` 非空。容器模式下 UI 显示「🐳 容器模式」标记，登录行为变化：

| 渠道 | 宿主机（有头） | 无头 / 容器 |
| --- | --- | --- |
| QQ 主态 | 纯 HTTP 扫码（页面投屏二维码，无需浏览器）；弹窗可切「备用：浏览器扫码」 | 同左：无需浏览器内核，扫码后校验 QQ 与账号一致 |
| 道聚城 | 纯 HTTP 扫码（页面投屏二维码）；弹窗可切「备用：浏览器扫码」补道域 skey | 同左：无需浏览器内核，扫码只写 openid/access_token |
| DNF 论坛 | 随 QQ 主态登录用 skey 静默补齐；失败才弹浏览器扫码 | 同左：纯 HTTP 静默，无需浏览器内核 |
| 心悦 | 随道聚城登录复用票据；失败才弹浏览器扫码 | 同左：纯 HTTP 复用，无需浏览器内核 |
| 助手凭证 | 纯 HTTP QQ 扫码（页面投屏二维码，扫码后自动换票据、补角色） | 同左：无需浏览器内核，扫码后校验 QQ 与账号一致 |
| 账密登录 | 有头浏览器填写并提交 | 禁用并提示改用扫码 |
| 登录态失效 | 直接弹纯 HTTP 扫码二维码 | 同左，二维码投屏到 Web UI |

QQ 主态、道聚城与助手凭证的二维码由服务端直接返回 PNG，链路在 `app/sessions/qq_main_qr.py`、`app/sessions/djc_mobile_qr.py` 与 `app/sessions/qq_http_qr.py`，UI 侧由 `app/ui/services.py` 的 `MainQrSession` / `DjcQrSession` / `HelperQrSession` 投屏，不依赖 Playwright。道聚城的移动端 OAuth 不写道域 `skey`，`djc_skey` 沿用已有值。

论坛与心悦在登录写库后**自动补齐**：`app/sessions/bbs_silent_login.py` 用主态 skey 走纯 HTTP 静默登录论坛（访问论坛首页落地 `*_auth`），`app/sessions/credential_reuse.py` 把道聚城票据映射为心悦凭证，服务层 `auto_fill_derived()` 串联两者——都不依赖 Playwright。只有自动补齐失败时，论坛/心悦按钮才降级到浏览器投屏（实现在 `app/sessions/headless_qr.py` 的渠道表 + `QrSession(channel=...)`）。

已存凭证仍会先尝试复用：论坛 Cookie 用 HTTP 探测，有效则直接跳过；心悦复用道聚城票据，有效则免扫码。道聚城主用扫码每次重换票据，不走浏览器回灌。

## 本地构建

```bash
uv sync --group build
uv run pyinstaller --noconfirm --clean \
  --distpath dist --workpath build packaging/dnf-helper.spec
./dist/dnf-helper --help
```

打包配置在 `packaging/`：

- `dnf-helper.spec`：声明入口、活动定义 JSON、RSA 公钥与 NiceGUI / segno 资源；`hiddenimports` 用 `collect_submodules("app")` 收进全部业务模块——授权服务端下发的 `.py` 插件在运行时才 import `plugin_api` / `milo_common` 等公共层，静态分析看不到，漏收会让收费插件在打包版静默缺失（JSON 活动不受影响，因此不易察觉）；
- `entrypoint.py`：最先调用 `multiprocessing.freeze_support()`，避免冻结环境里 NiceGUI 派生子进程时重新解析 CLI 参数。

打包版收费插件加载可用一个临时入口验证：冻结程序里 `import app.activities.remote` 后调 `register_cached_activities()`，打印 `registry.paid_codes()`，确认服务端下发的 `.py` 插件 code 都在（不 Insert 源码目录到 `sys.path`，否则会从源码加载而掩盖打包缺模块的问题）。

本地构建产物只能在本平台运行（Windows 需在 Windows 上构建，macOS arm64 需在 arm64 上构建），这也是 CI 用三平台矩阵的原因。

## 发布流程

先判断这次改动属于哪一类：

| 类型 | 判断标准 | 发布方式 |
| --- | --- | --- |
| **补丁版本**（`vX.Y.Z`，Z 非 0） | 只改 `src/app` 下纯 Python / 内置定义 / 版本号；或仅活动、文档、服务端改动 | 不触发整包打包，仅将最后一位数字加一。提交推送 `master` 后**自动完成**：在客户端仓库执行 `uv run python packaging/publish_hotfix.py`（`make hotfix-publish`）发布客户端热更新包（见上文「客户端热更新」）；活动改动在服务端仓库执行 `./publish.sh`；可按惯例打 tag 存档（不会触发 Actions） |
| **整包版本**（`vX.Y.0`，补丁位为 0） | `packaging/entrypoint.py` 引导器、`pyproject.toml` 依赖 / Python 版本、原生扩展、打包资源形态变更、热更新协议升级，或其他需要重新整包分发的改动 | 将次版本号加一并保持补丁位为 0（如 `6.0.17` → `6.1.0`），打 `vX.Y.0` tag 并推送，触发 CI 构建三平台整包、Release 与 Docker 镜像 |

通用步骤（两种版本都要做）：

1. 完成改动并按项目规则推算版本：先改 `pyproject.toml` 的 `[project].version` 并运行 `uv lock` 同步 `uv.lock`，再执行 `make version-sync` 自动同步 `README.md` 与文档/配置中的版本声明，最后补写 `CHANGELOG.md` 最新条目；
2. 提交并推送 `master`；按惯例打 tag 并推送（补丁版本 tag 只作版本存档，不触发打包）：

   ```bash
   git tag vX.Y.Z   # 换成实际版本号，须与 pyproject.toml 一致
   git push origin vX.Y.Z
   ```

3. 补丁版本：执行 `uv run python packaging/publish_hotfix.py`（或 `make hotfix-publish`）发布客户端热更新（等价于服务端仓库的 `./client_publish.sh`，脚本会拒绝整包版本）；整包版本：只要 tag `vX.Y.0` 推上 GitHub，Actions 自动构建，打开仓库 Actions 页面确认「发布打包版本」与「构建并推送 Docker 镜像」运行状态，构建完成后 Release 自动发布、镜像推送到 Docker Hub。

**每次改动后的固定动作（2026-12-27 约定）**：改代码 → 按规则递增版本并用 `make version-sync` 同步声明与 CHANGELOG → 提交推送 `master` → 补丁版本直接发布热更新包；整包版本打 `vX.Y.0` tag 推送触发打包与镜像。发布动作无需再向用户确认。

发布 workflow 在 `.github/workflows/release.yml`，Docker workflow 在 `.github/workflows/docker.yml`，两者都只由整包 tag（`v[0-9]+.[0-9]+.0`，如 `v6.1.0`）触发，补丁版本 tag 不会触发整包打包或镜像构建；也都支持在 Actions 页面手动触发（`workflow_dispatch`，按 `pyproject.toml` 当前版本构建并发布，用于需要临时重打整包的场景）；日常 push 不会发 Release 或推镜像。

## 版本号同步

版本号**唯一真源**是 `pyproject.toml` 的 `[project].version`，运行时 `APP_VERSION` 也由它自动读取。所有需要随版本变化的声明都登记在 `packaging/sync_version.py` 的 `RULES` 中，分两类：

- `full`（当前完整版本，如 `6.1.0`）：`README.md` 的「当前版本」、`CHANGELOG.md` 最新条目、`uv.lock` 项目版本。
- `release`（当前整包基线 `X.Y.0`，补丁位为 0，如 `6.1.0`）：整包文件名与 Docker 镜像标签示例——因为只有 `vX.Y.0` 会触发 Release 与镜像推送，补丁版本没有对应产物标签。

```bash
make version-check   # 校验所有声明，不一致时返回非零（pytest 也会自动执行）
make version-sync    # 自动同步所有可修复位置，CHANGELOG/uv.lock 需人工或 uv lock 维护
```

新增「当前版本」或「版本示例」类声明时，必须同步在 `RULES` 中登记规则，否则不会被自动校验；历史归档（如 `docs/change-summary.md`）、发布历史（`CHANGELOG.md` 旧条目、Git tag）与测试 mock 版本不属于同步范围，不得纳入规则。
