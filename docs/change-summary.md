# 本轮改动总览（2026-12-07，历史归档）

返回 [README](../README.md)。

> ⚠️ 本文是 v1.5.0 → v1.8.0 时期的历史归档，仅用于回顾扫码统一化与分发链路的演进；当前版本能力与逐版本明细请以 [变更记录](../CHANGELOG.md) 及各专题文档为准。

本文把当时会话中散落在 `CHANGELOG.md` 与各专题文档里的改动按主题收拢，便于快速回顾和交接；逐版本明细仍以 [变更记录](../CHANGELOG.md) 为准。

本轮主线是**扫码登录统一化 + 免重复登录**（v1.5.0 → v1.8.0），配套修复了**分发链路**（v1.3.0 → v1.4.4）。最终效果：QQ 主态、道聚城、助手三条渠道主用纯 HTTP 扫码，不依赖浏览器内核；论坛与心悦随主态/道聚城登录**自动补齐**，通常不必再单独扫码。

## 1. 版本与主题对照

| 版本 | 主题 | 关键变化 |
| --- | --- | --- |
| v1.3.0 | 三平台打包发布 · 无头投屏 | PyInstaller 单文件 + SHA256SUMS；`QrSession(channel=...)` 覆盖四渠道；`app/paths.py` 统一数据目录 |
| v1.4.0 | Docker Hub 镜像 | `docker.yml` 构建推送 `kylo94c/activate_helper`；两个 compose 改为拉远端镜像 |
| v1.4.1 | Release 修复 | PyInstaller 命令改单行（YAML 行尾续行被折叠成转义空格）；移除 `daily.yml` 定时任务 |
| v1.4.2 | Actions 升级 | checkout / setup-uv / artifact / gh-release / Docker 官方 action 全部升到 Node 24 兼容版 |
| v1.4.3 | macOS 构建修复 | runner 从 `macos-14` 改 `macos-15`，避免 arm64 构建被跳过 |
| v1.4.4 | Windows 双击体验 | 无参数启动默认 `ui --show`，异常打印 traceback 并暂停等回车 |
| v1.5.0 | 助手扫码转正 | 纯 HTTP QQ 扫码换 `userId`/`token`，`/game/chatroles` 补 `roleId` 三件套；网页回填降为备用 |
| v1.5.1 | 账号一致性修复 | 新增 `qq_plain()` 比较账号，修复前导零导致的串号误判 |
| v1.6.0 | QQ 主态扫码转正 | `xlogin → ptqrshow → ptqrlogin → jump URL` 拿 `uin/skey`；`hybrid` 兜底也走这条链 |
| v1.7.0 | 道聚城扫码转正 | 移动端 OAuth `response_type=token`，回调 fragment 直接给 `openid`/`access_token`；修复 `merge_qc_cookies` 串号 |
| v1.8.0 | 论坛/心悦自动补齐 | 主态 skey 静默登录论坛、道聚城票据复用为心悦；`auto_fill_derived()` 串联到所有写库点 |

## 2. 三条纯 HTTP 扫码链路

| 渠道 | 入口模块 | 链路要点 | 写入凭证 | 降级方式 |
| --- | --- | --- | --- | --- |
| 助手凭证 | `app/sessions/qq_http_qr.py` | `m_authorize → xlogin → ptqrshow → ptqrlogin → /user/login → /game/chatroles` | `helper_userId` / `helper_token` / `helper_roleId`（= `uniqueRoleId`） | 网页回填 / 助手分享链接导入 |
| QQ 主态 | `app/sessions/qq_main_qr.py` | appid `21000127` / daid `8`，扫码成功后访问 jump URL 落地 `.qq.com` 的 `uin`/`skey` | `uin` / `skey` | 弹窗「备用：浏览器扫码」 |
| 道聚城 | `app/sessions/djc_mobile_qr.py` | `m_authorize`（client_id `1101958653`）→ `ptqrshow` → `ptqrlogin`，fragment 返回票据 | `openid` / `access_token` | 弹窗「备用：浏览器扫码」或 `qc-import` |

共同特性：

- 二维码由服务端直接返回 PNG 并在 Web UI 投屏，**不需要 Playwright 或浏览器窗口**，宿主机、单文件版与容器行为一致。
- 扫码均校验 QQ 号与当前账号一致（兼容 `o` 前缀与前导 0）；道聚城回调没带 `uin` 时跳过校验。
- CLI 入口：`qr-login --http`（`qq_main_qr.png`）、`qc-login --http`（`djc_mobile_qr.png`）；助手扫码只在 Web UI 提供。
- `DNF_HELPER_QR_TRUST_ENV` 默认为 `false`，开启后同时作用于**助手与 QQ 主态**两条纯 HTTP 扫码；代理环境才需要打开。

## 3. 账号一致性：`qq_plain()` 与 `qq_number()` 分工

- 账号库里的 `uin` 常是 `o0903467977`（`o` 前缀 + 数字前导 0），手机扫码返回纯数字 `903467977`。原先只去字母前缀的比较会误报串号。
- 新增 `qq_plain()`（在 `app/http/tencent.py`）：去字母前缀 + 去掉数字前导 0，**专用于账号一致性比较**。应用点：助手扫码、QQ 主态扫码、道聚城回调校验、`accounts.merge_qc_cookies`。
- `qq_number()` 语义不变（只去字母前缀、保留前导 0），**专供 sDjcSign 签名**，不要混用。

## 4. 论坛与心悦：随主态/道聚城登录自动补齐

| 派生链路 | 实现 | 触发点 | 失败处理 |
| --- | --- | --- | --- |
| 主态 skey → 论坛 | `app/sessions/bbs_silent_login.py` 的 `collect_bbs_cookie_via_skey()` | QQ 主态扫码/账密登录写库后 | 静默跳过，点「浏览器登录」才走浏览器扫码 |
| 道聚城票据 → 心悦 | `app/sessions/credential_reuse.py` 的 `xinyue_from_djc()` | 道聚城扫码/导入写库后 | 静默跳过，点「浏览器登录」才走浏览器扫码 |

- 服务层 `app/ui/services.py` 新增 `auto_fill_derived()`，在**所有登录写库点**（扫码、账密、导入、投屏、薄封装）统一串联两条链路；论坛/心悦按钮本身也先尝试补齐，凑不齐才降级浏览器扫码。
- 论坛静默登录的唯一成功判据是落地 `*_auth`；xlogin 页面上的 `ptui_loginuin` / `defaultUin` **不可靠**（实测 skey 有效时也可能没有），已废弃作为判据。加 skey 形态快筛（`@` 开头且长度 ≥10）避免假 skey 触发真实网络请求。
- 心悦票据复用会校验 appid：WPE 网关当前接受道聚城体系 `1101958653`，不匹配才回退历史 `101478665`；URL / act_id / biz_id / `parse_wpe_data()` / 已领取文案统一在 `app/activities/xinyue_wpe_common.py`。

## 5. skey 失效后的重登与兜底

- 自动账密重登暂未启用：账号页「验证」与「一键扫码重登」检测到 skey 失效时直接弹纯 HTTP 二维码；`hybrid` / `qr_login` / `auto_login` / `by_hand` 配置与保存的密码继续保留，供后续恢复自动登录使用。
- 活动执行前预检仍为只读：发现失效时给出提示并跳过账号，后台任务不会弹二维码。
- 容器内同样走纯 HTTP 扫码。道聚城、助手票据过期需重新扫码；论坛/心悦重新扫码主态/道聚城后会自动补齐。
- 道域 `skey` 单独存为 `djc_skey`：移动端扫码不访问 daoju.qq.com，**不写入也不覆盖**它，签到所需 `p_tk` 仍从已有值派生。

## 6. 代码地图

| 文件 | 作用 |
| --- | --- |
| `src/app/sessions/qq_http_qr.py` | 助手凭证纯 HTTP QQ 扫码（协议基元也供其他链路复用） |
| `src/app/sessions/qq_main_qr.py` | QQ 主态 `uin/skey` 纯 HTTP 扫码 |
| `src/app/sessions/djc_mobile_qr.py` | 道聚城 `openid/access_token` 移动端 OAuth 扫码 |
| `src/app/sessions/bbs_silent_login.py` | skey 静默登录论坛、Cookie 探测与 `*_auth` 判定 |
| `src/app/sessions/credential_reuse.py` | 道聚城票据 → 心悦凭证的纯函数 |
| `src/app/ui/services.py` | `MainQrSession` / `DjcQrSession` / `HelperQrSession` 投屏；`auto_fill_derived()` |
| `src/app/http/tencent.py` | `qq_plain()` / `qq_number()` 两种账号标识语义 |
| `src/app/activities/xinyue_wpe_common.py` | WPE appid 兼容与公共解析 |
| `packaging/entrypoint.py`、`app/paths.py` | 打包入口 `freeze_support()`；源码/打包版路径统一 |

## 7. 用户可感知的变化

| 场景 | 之前 | 现在 |
| --- | --- | --- |
| 登录 QQ 主态 / 道聚城 / 助手 | 依赖 Playwright 与浏览器窗口，容器需投屏 | 主用纯 HTTP 扫码，页面投屏二维码；浏览器扫码为备用 |
| 助手凭证 | 需打开 App 分享并复制链接 | 手机 QQ 扫码后自动写入三件套 |
| 论坛 / 心悦 | 每个渠道单独扫码 | 随主态/道聚城登录自动补齐，失败才扫码 |
| 多账号 `o` 前缀 + 前导 0 | 扫码被误判「与当前账号不一致」 | 统一用 `qq_plain()` 比较 |
| Docker 部署 | 需要本地 `docker build` | `docker compose pull` 拉 CI 推送的镜像 |
| Windows 双击 exe | 控制台一闪而过 | 默认启动 Web UI，失败保留报错 |
| GitHub Actions 每日任务 | 页面上有「每日领取」 | 已移除，保留系统 cron 与 Docker ofelia |

## 8. 关键决策与踩坑记录

1. **道聚城网页 OAuth 路线放弃**：`login_jump` 只是 `qclogin_success` 的 postMessage 页，父页面 form POST `oauth2.0/authorize` 返回 gbk「前置跳转页」HTML，还需再解析一层 JS；改为移动端 `response_type=token`，fragment 直接给票据。
2. **`ptqrlogin` 参数差异**：助手 `m_authorize` 透传的 `pt_openlogin_data` 不能照搬到网页版道聚城扫码，否则回 code 7「提交参数错误」；两条链路的参数集按各自协议事实维护。
3. **论坛判据误报**：曾以 xlogin 页的 `ptui_loginuin` / `defaultUin` 判断「快捷登录态：否」，实测 skey 有效时也可能没有；改为只看 `*_auth`。
4. **道域与 QQ 域 skey 隔离**：两者互不覆盖，避免每天互相顶掉；`p_tk` 只从 `djc_skey` 派生。
5. **打包/发布**：入口必须先 `freeze_support()`；PyInstaller 命令在 YAML 里不能用行尾 `\` 续行；Actions JS action 升到 Node 24 兼容版；macOS arm64 用 `macos-15`。
6. **实验分支保留**：`experiment/http-qr-login`、`experiment/qq-main-http-qr`、`experiment/djc-http-qr`、`experiment/silent-login-bbs-xinyue` 记录协议验证过程，主线只保留验证通过的实现。

## 9. 验证状态

- `make test`：**450 passed**；`make lint`：ruff 全绿；`make type`：mypy strict 82 个源文件全绿。
- Docker 镜像构建、容器内 CLI / Web UI `/health`、三平台 Release 配置均已在本地或 CI 验证。
- 调试期间用过的真实票据仅用于协议验证，不要复用或转发；`.env` 与 `data/` 始终留在 gitignore 中。

## 10. 相关文档

- [登录流程速查](login-guide.md)：最短上手路径与排障
- [登录态与凭证管理](credentials.md)：字段、CLI 与降级方式
- [Web UI 使用指南](web-ui.md)：按钮位置与容器模式
- [打包与发布](packaging.md)：三平台 Release 与 Docker 镜像
- [变更记录](../CHANGELOG.md)：逐版本明细
