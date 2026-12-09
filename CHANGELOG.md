# Changelog

本项目所有重要变更都会记录在此文件中。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [1.36.0] - 2026-12-09

### 新增

- 收费机制 P2（活动热更新）：新增 `activities/remote.py`，带 license 三头拉取服务端活动包，内置 Ed25519 公钥验 manifest 签名 + 逐文件 sha256 校验，原子写入独立缓存目录 `paid_activities/`（与可编辑 definitions 隔离）。
- 活动基类新增 `tier` 字段；registry 新增 paid 独立注册/卸载通道，与 JSON 热重载隔离。收费活动时间窗映射到类属性，到期自动归档、runner 拒绝执行。
- CLI `activities-sync` 从占位改为真实同步；Web UI「授权与更新」页「立即同步」可用，启动自动同步（可用 `license_sync_on_start` 关闭）；看板对收费活动显示「PRO」角标。
- 使用权与拉取权分离：license 过期/删除只阻止再拉取，已缓存且未结束的活动照常可用。

> 说明：本版本仍在 1.x 免费开发阶段；首批收费活动注入服务端后再随 v2.0 正式启用。

## [1.35.1] - 2026-12-09

### 修复

- `DNF_LICENSE_SERVER_URL` 默认值临时写死为 `http://127.0.0.1:18090`（开发期本机服务端），Web UI「授权与更新」页可直接调试，不再显示「收费功能未启用」。正式发布前须改回正式域名或用 `.env` 覆盖。
- 调整两处测试：`license_server_url` 为空的降级用例改为显式传空，不再依赖默认值。

## [1.35.0] - 2026-12-09

### 新增

- 收费机制 P1（授权地基）：新增 `license.py`（license Fernet 加密存储、Ed25519 离线验签、QQ/机器码双重绑定、按 QQ 独立保存）、`machine_id.py`（多平台硬件码采集与本地缓存）、`licenses` 表。
- CLI 新增 `license-activate` / `license-status`，Web UI 新增「授权与更新」页（账号选择、激活码输入、到期显示）；服务端地址未配置时整页显示未启用，不影响免费用户。
- 配置新增 `DNF_LICENSE_SERVER_URL` / `DNF_LICENSE_SYNC_ON_START`（留空则收费功能关闭）。

> 说明：本版本仍在 1.x 免费阶段，授权功能默认关闭；活动热更新（P2）与首个收费版本 v2.0 待后续实现。

## [1.34.1] - 2026-12-09

### 修复

- 恢复「回流引导秘籍」活动：右侧「全民礼」挂件实测仍可领取，移除无依据的 2026-06-11 ~ 11-26 时间窗与不可用标记，按长期有效处理；步骤文案改为「记录浏览（全民礼前置）」「领取全民礼」。
- 新增 `docs/activity-generation/dnf_recall_guide.md`，记录挂件领取链路（记录浏览 → 领取）、状态语义与「无官方截止日期」的判定依据；同步活动日期清单、架构表与 CLI 参考。

## [1.34.0] - 2026-12-09

### 新增

- 绑定手机活动新增百宝库兑换设置：活动设置页「百宝库设置」可按账号选择 7 个兑换道具之一（纯净的增幅书 / +7装备增幅券 / 装备提升礼盒 / 灵魂武器自选礼盒 / 华丽的徽章神秘礼盒 / 王者契约礼包 / 抗疲劳秘药）与最多兑换次数；积分不足或已达上限自动跳过，也可选「不自动兑换」并只在活动页手动兑换。设置存进 `activity_extra.bind_phone_exchange_index/count`，默认维持原来的装备提升礼盒 1 次。兑换窗口按用户给出日期写入 2025-07-01 ~ 2029-03-31 23:59。
- 论坛签到新增积分商城检测：签到后读取 `dnf.gamebbs.qq.com/plugin.php?id=auction`，当前商品全部「已结束」时给出「积分暂无法兑换」提示，出现可兑换商品时列出首个商品名并提示前往网页自行兑换。
- JSON 引擎的活动专属参数现已注入变量表：CLI `activity-extra` 或活动设置写入的 `activity_extra.*` 可在步骤里用 `{activity_extra.key}` 读取；缺失键保留字面量，须用 `safe_int` / `json_get_default` 兜底（绑定手机兑换按此实现，不影响既有活动）。

### 变更

- 神迹冒险家见面礼补上官方时间窗 2026-09-30 ~ 2026-12-29（此前按常驻处理）；START 云游戏福利移除 2032 占位截止时间，按用户确认改为长期有效。活动日期清单、架构表与凭证文档同步。
- 测试：新增百宝库兑换（道具下标、次数上限积分不足、关闭自动兑换、设置模块）、论坛商城到期/可兑换两态、两项时间窗断言；全量 666 项通过，ruff/mypy 干净。

## [1.33.1] - 2026-12-09

### 变更

- 工作台活动卡片改为**统一尺寸的紧凑布局**（132px 高）：卡面只保留勾选框、名称、上次状态、有效期、「一次完成 / 需手动」徽章与运行/设置/详情入口，不再挤入说明全文、人工条件、上次日志和原址链接，避免不同活动的卡片高低不一与内容重叠。
- 点击卡片标题或「详情」打开共用的详情弹窗，按需展示完整说明、人工前置条件、不可用原因、上次结果与日志正文、活动原址链接，并可直接运行或跳转设置。
- 实测 18 张卡片高度全部为 132px，详情弹窗内容完整无溢出；全量 657 项测试通过，ruff/mypy 干净。

## [1.33.0] - 2026-12-09

### 新增

- 工作台活动卡片新增 `one_time` / `manual_notes` 元数据：一次性奖励显示「一次完成」徽章，脚本无法代替的前置条件（游戏内行为、活动页手动绑定、短信验证、微信内授权等）单独显示「需手动」提示；Python 活动在类上声明，JSON 活动写在定义顶层，活动设置表单也可编辑。
- 已为现有活动补齐标注：专栏订阅 / 奇迹礼物 / 回流引导 / 卡赞里程碑为一次完成；编年史、战令挑战、手机绑定、WeGame 狂欢、START 云游戏、微信圈签到、心悦嘉年华、心悦镖局等写明具体前置条件。混合型活动（首次奖励 + 每月任务）不标一次性，避免误导。

### 变更

- 重构工作台活动卡片：以活动名称、说明和领取状态为主，不再显示引擎类型、活动 code 与截断日志正文（完整结论在状态徽章悬浮提示，完整日志在执行日志区与运行记录页）；有效期与上次运行时间收进信息行，运行/设置改文字按钮，原活动网页改为「活动原址 ↗」文字链接。
- 卡片网格列宽调整为 300px，说明两行截断，人工条件独立提示块，状态色与归档灰化保留；截图确认无溢出与重叠。
- 测试：新增元数据透传、一次性清单、表单字段与卡片结构断言；全量 656 项通过，ruff/mypy 干净。

## [1.32.3] - 2026-12-09

### 修复

- 修复 v1.32.2 去噪过头：礼包全部已领完/无资格时，「遍历礼包资格 / 领取每日幸运币 / 逐次抽奖」等领取任务的步骤行被整行吞掉，用户只看到查询行、误以为活动没跑。现在用「子树是否含 op/query」区分领取任务与内部判断：领取型分支/循环即使无动作也显示一行跳过结论（如「无可领取项（已领取或条件不满足）」「幸运币不足 10，本次未抽奖」），纯 set / 判断分支继续静默，循环内的判断不单独冒泡避免刷屏。
- 测试：新增「全部已领完时每个领取任务仍有一行结论」，心悦嘉年华 18 项，全量 650 项通过。

## [1.32.2] - 2026-12-09

### 修复

- 执行日志去噪：用户只需看到「领到了什么 / 为什么没领到」。配置引擎的 `set`、纯判断 `branch`、循环容器不再刷 UI 行；`foreach`/`repeat` 只聚合实质结果，并剔除已冒泡的失败行避免重复显示。此前 `branch` 用 `details[-1]` 导致 40006 失败文案错位挂到「检查登录态」下、且重复两遍的问题一并修复。`details` 摘要（RunRecord）保持不变。
- 心悦嘉年华 `on_error` 文案改为白话：如「领取失败（40006：今日已领或角色未匹配），已跳过该项」，保留错误码便于排查。日志从 20+ 行降到 7 行，失败原因一眼可见。
- 测试：新增「UI 步骤只显示结果」用例（内部步骤静默、失败独立成行且不与父步骤重复），心悦嘉年华 17 项，全量 649 项通过。

## [1.32.1] - 2026-12-09

### 修复

- 心悦嘉年华领奖 40006「礼包领取失败，请稍后重试」：根因是 WPE 领奖请求未携带绑定角色，且 `game_open_id` 必须是去前导 0 的 `qq_plain()`（实调对比确认：`0903467977` 仍 40006，`903467977` 领取成功）。新增 `optional_role` 自动解析道聚城角色并构造结构化 `role`，`game_open_id` 用 `{qq_plain}`。
- 单项领奖失败不再中断整批：领奖/抽奖 op 增加 40006/限频/未绑定角色软跳规则，后续每日幸运币、余额查询、抽奖继续执行；WPE 写操作节流从 0.3s 提到 2.0s。
- 步骤可见性：配置引擎的 `foreach`/`repeat` 子步骤原本不上报 UI 事件，跳过/失败被父步骤 success 覆盖；现在只把子步骤的 `skipped`/`failed` 冒泡成独立行（`success` 仍聚合），能直接看到「领取专属礼-flow:xxxx / skipped / 40006」。
- 测试：新增角色字段校验、单项失败后继续执行、失败步骤冒泡三项；心悦嘉年华测试共 16 项，全量 648 项通过。

## [1.32.0] - 2026-12-09

### 新增

- 心悦嘉年华（`xinyue_carnival`）补齐三块玩法：① 每日抽奖次数领取——flow 535081/535082「+10幸运币」各领 1 次；② 抽奖点击——查 flow 535086 幸运币余额，按 `balance // 10` 用 flow 535083「抽奖1次」逐次抽，未绑定角色/次数不足时记详情并提前结束循环；③ 积分名次领取——flow 535678「立即领取」加 12/18 10:00 子时间窗，未开放或有资格不满足时只跳过该项、不影响其他领取。
- 配置表达式白名单新增 `floor_div`（整除），用于按幸运币余额算可抽奖次数。

### 变更

- 心悦嘉年华的专属礼遍历改为只领 flow 535013 等普通礼包；535081/535082/535678 单列处理，避免与原「total=1 全领」逻辑重复触发。积分名次奖励不再在 12/18 前发出无效请求。

## [1.31.0] - 2026-12-09

### 新增

- 心悦嘉年华（`xinyue_carnival`）：心悦 tgclub「DNF·心悦嘉年华」活动，从 WPE 资格 flow 534981 的 `holdList` 动态领取 `total=1` 的嘉年华专属礼/小助手专属礼礼包；按 flow 黑名单排除幸运转盘（消耗幸运币）、积分池、报名/更新积分任务，避免误领。时间窗 2026-11-26 10:00 ~ 2026-12-23 23:59。需 `xy_openid`/`xy_token` 或 QQ 主态登录态，复用 WPE 公共鉴权与 appid 回退。
- 通用 HTTP 引擎支持双层响应成功码判定：`ok_field`/`code_field`/`bad_field` 支持点号路径且途经的 JSON 字符串自动解析（`data.ret`），错误文案从内层 `data` 兜底取；无点号字段行为不变，既有活动不受影响。

## [1.30.3] - 2026-12-09

### 修复

- TK 面板默认窗口 `620x560` 高度不足，底部「开机自动启动」「退出」按钮被裁切到可视区外。默认尺寸调为 `640x680`（实测控件请求高度约 507，留足 DPI/字体缩放余量）。
- TK 面板此前允许拖拽缩放窗口，现通过 `resizable(False, False)` 完全禁用（尺寸固定，避免布局被压变形）。窗口配置提取为 `configure_window()` 纯函数便于测试。

## [1.30.2] - 2026-12-09

### 新增

- TK 面板「下载浏览器」旁边新增常驻的「浏览器内核说明」按钮：说清浏览器内核不是必需品、纯 HTTP 扫码/领奖不需要它，以及只有浏览器扫码降级、验证码页面、JS 渲染页等场景才需要；并说明精简版按需下载、完整版已内置。

### 修复

- 打包版 TK 面板版本一直显示 `0.18.0`：根因是 `core/constants.py` 的 `_detect_version()` 在 PyInstaller 冻结环境读不到 `importlib.metadata`，回退到 v0.18.0 时代硬编码的旧值。现改为把 `pyproject.toml` 作为资源打进包，冻结环境优先用 `tomllib` 读包内版本；元数据也读不到时兜底 `unknown`，不再显示看似真实实则过时的版本号。用真实构建的 `.app` 产物验证读出 `1.30.1`（构建时版本）正确。
- Windows 上 TK 面板点「下载浏览器」会失败：`browser_manager._driver_paths()` 与之前的 `build_full.py` 同类问题，写死 Playwright 驱动文件名 `node`，Windows 实际是 `node.exe`。现按 `os.name` 选择。

## [1.30.1] - 2026-12-09

### 修复

- Windows 完整版构建再次失败：上一版修好 `node.exe` 后流程走到末尾，但 `build_full.py` 成功消息里的中文在 Windows runner 的默认 cp1252 控制台编码下抛 `UnicodeEncodeError`（zip 实际已生成，进程却以退出码 1 失败）。修复双保险：Release workflow 顶层设 `PYTHONIOENCODING: utf-8` 覆盖所有 Python 进程的 stdout（含异常堆栈），`build_full.py` / `build_app.py` / `render_icon.py` 的成功消息改为纯 ASCII。新增回归测试断言消息字面量可被 cp1252 编码，并用真实 cp1252 stdout 跑通 build 验证。

## [1.30.0] - 2026-12-09

### 新增

- macOS 产物改为真正的 `.app` 应用包（PyInstaller onedir + BUNDLE），可像普通 Mac 软件一样双击打开、拖进 Dock 或 Applications；版本号从 `pyproject.toml` 读取写入 `Info.plist`，图标用纯标准库渲染的 `app.icns`。精简版发布为 `dnf-helper-macos-arm64.zip`（内含 `.app`），完整版把 Chromium 预下载到 `.app/Contents/MacOS/browsers/` 后压缩；入口 `configure_bundled_browser()` 查 `sys.executable` 同目录，天然适配 .app 布局。Windows / Linux 的单文件形态不变。
- 文档补齐 macOS 运行说明：`.app` 首次打开的 `com.apple.quarantine` 放行两种方式、无需拖进 Applications、命令行入口路径。

### 修复

- Release workflow 的「上传构建产物」此前只上传精简版，完整版 zip 从未进入 Release。改为上传 `release/*`，两种形态都会发布（校验和与发布步骤本就是 `dnf-helper-*` 通配，同步生效）。

## [1.29.7] - 2026-12-09

### 修复

- Windows 完整版打包失败：根因是 `packaging/build_full.py` 的 `_driver()` 写死 Playwright 驱动文件名为 `node`，而 Windows 上该文件是 `node.exe`，导致误判「Playwright 驱动不完整」、`build_full.py` 以退出码 1 失败。现按 `os.name` 选择 `node.exe`/`node`，错误信息带上完整路径便于诊断；新增跨平台回归测试（假 driver 目录真实调用 `_driver()`，分别验证 Windows 只存在 `node.exe`、非 Windows 只存在 `node`）。
- 注：macOS job 长时间停留在 `Waiting for a runner` 属 GitHub Actions runner 排队，非代码问题；v1.29.6 的 macOS 构建不受此 Windows 专属 bug 影响。

## [1.29.6] - 2026-12-08

### 修复

- 修复 `release.yml` 语法错误导致 GitHub Actions 解析失败（`#L1 Line 80 Col 14`）：完整版打包步骤误把 bash 的 `${var%.exe}` 后缀截断写进了 GitHub Actions 表达式，导致 `${{` 未闭合、`%` 非法运算符，整个 workflow 无法加载。改为在 bash 中先把 `${{ matrix.asset }}` 赋给局部变量再做截断，GHA 表达式只负责注入 matrix 值。表达式闭合与 YAML 解析均已本地校验通过。

## [1.29.5] - 2026-12-08

### 修复

- 绑定手机活动不再要求用户先在活动页手动绑定大区角色。IDE 引擎新增软性自动绑定（`optional_role`）：有 QC 凭证时复用 `RoleBindingService` 自动提交绑定，无凭证或绑定失败只记详情、不跳过整个活动，原有活动页提示继续生效。
- 真实账号端到端验证：道聚城角色查询成功，活动角色已绑定，后续领奖流程全部正常。

## [1.29.4] - 2026-12-08

### 新增

- 桌面设置面板「定时领取」区新增「说明」按钮，弹窗解释定时任务由系统调度执行 `run --all`、不依赖 TK 面板与主服务、错过不补跑、登录态失效会跳过、程序路径变更后需重设，以及如何查看运行记录。

## [1.29.3] - 2026-12-08

### 修复

- 井盖杯挑战赛：累计经验不足 1000 时 30 级战令奖励全部不发请求，该分支此前不输出步骤日志，UI 里看起来像完全没检查战令。现补一条「战令奖励」跳过步骤，写明当前经验、距下一级还差多少经验与未达标级数。
- 重复任务日志里的剩余次数改为「可领 N 次」，避免与实际领取次数混淆。

## [1.29.2] - 2026-12-08

### 变更

- 删除已淘汰的井盖杯决斗场（`dnf_jinggai_pk_gift`）：官方页 404、活动 ID 失效且一直标记为不可用，移除活动定义 JSON 与对应测试，看板不再显示该禁用活动；仍在运营的井盖杯挑战赛（`dnf_cover_challenge`）不受影响。同步清理文档中以该活动为例的引用。

## [1.29.1] - 2026-12-08

### 修复

- 井盖杯挑战赛（`dnf_cover_challenge`）此前实际领不到经验/奖励，根因有两个：① 真实网关把 `jHolds`/`totalUexp` 放在 `modRet.jData`，而公共层 `jdata()` 只解析 `details.jData`/顶层 `jData`，导致资格与经验判断全部失效（旧测试假数据恰好用错格式所以没暴露）；② 脚本无脑领取四周见面礼，第4周未开放时服务端返回「暂未开放领取」被判硬失败，直接中断后续每日/每周任务与战令领取列表。
- `milo_common.jdata()` 改为按 `modRet.jData` → `details.jData` → 顶层 `jData` 顺序取第一个非空 dict；错误分级把「暂未开放/尚未开放/未到领取时间」等归为可预期跳过。
- 井盖杯脚本按官网四周开放时间窗领取见面礼（未开放只跳过、不发请求），每日/每周任务与战令奖励逐项列出「任务名 + 经验值」，任何单项失败都软跳过不中断。真实账号端到端验证：第1/2周「领取已结束」、第3周「未满足」、第4周「未开放」均跳过，成功领取每日任务经验 +100。

## [1.29.0] - 2026-12-08

### 新增

- 桌面设置面板新增独立的主服务进程管理：点「打开主服务」后 Web UI 在后台子进程启动，TK 主线程不再被 `ui.run()` 阻塞，窗口保持可响应；面板实时显示「主服务：已打开 / 未启动」，并提供「关闭服务」按钮，退出面板时也会一并关闭服务。服务日志写入用户数据目录的 `desktop-service.log`。

### 变更

- 自动账密重登暂未启用：账号页「验证」或「一键扫码重登」发现 skey 失效时直接弹纯 HTTP 二维码，不再读取保存的密码做后台重登。已保存的密码与 `login_mode` 配置继续保留，供后续恢复自动登录复用；手动「立即账密登录」入口保留。

## [1.28.3] - 2026-12-08

### 修复

- 撤销 v1.28.1/v1.28.2 对验证码 iframe 的强制放大：真实账号端到端实测确认，腾讯新版点选/滑动验证码 `#tcaptcha_iframe_dy` 的 iframe 自然尺寸 300×230，内部按 2 倍（600×460）高清渲染，图片与「确定」按钮都在内部画布内、由组件自身缩放，强行把 iframe 撑到 560×440 会让内部画布暴涨到 2880×1920，导致图片被裁、按钮被挤出视口——即「图片只显示一半、看不到提交按钮」的成因。现 `reveal_captcha()` 不再修改 iframe 的 width/height，只把外层容器 fixed 居中并清除父级 transform/overflow 裁切，让组件按自然尺寸完整呈现；`trigger_captcha()` 主动触发风控验证码的逻辑保留。

## [1.28.2] - 2026-12-08

### 修复

- QQ 风控验证码根本不弹出：用真实账号端到端复现发现，ptlogin 触发风控后只把 `pt.plogin.needShowNewVc`/`needVc` 置为 true，验证码区 `#newVcodeArea`/`#verifyArea` 仍是 `display:none`，页面只报「你还没有输入验证码！」却不显示验证码；此前 `wait_and_reveal_captcha` 只被动查找已存在的验证码 iframe，从不主动触发，导致验证码永远不出现、用户无法完成验证。现新增 `trigger_captcha()`：检测到风控标志且验证码 iframe 未出现时主动调用 `pt.plogin.showNewVC()`（新版滑动/点选）或 `showVC()`（传统字符），触发后立即查找并放大。真实账号实测：验证码自动弹出并放大到 560×440，点选题两张大图完整可见、无裁切。注意此修复需重新打包/更新版本后才生效，旧 exe 内仍是旧逻辑。

## [1.28.1] - 2026-12-08

### 修复

- 登录态验证取消与状态恢复：验证触发的账密自动重登此前未接入 `LoginCancel`，用户关闭 Web UI 页面或有头浏览器窗口后后台线程仍等到 300 秒超时、验证按钮一直显示加载中；现将取消器透传到 `verify_session_with_relogin → auto_relogin`，监听浏览器 context close 事件，`do_verify` 捕获取消原因并显示提示，`finally` 恢复按钮状态。所有有头登录路径统一支持「关闭浏览器即取消」。
- 点选宫格验证码显示不全：点击登录后异步插入的验证码此前只检查一次、iframe 默认尺寸过小，6 宫格只显示 2 张且提交按钮不可见；现轮询最多 20 秒等待验证码出现，把 iframe 放大到至少 560×440 并清除 frame 内 transform/overflow 裁切，滑动验证码与宫格验证码统一处理。

## [1.28.0] - 2026-12-08

### 新增

- 工作台活动卡片新增「打开原活动网页」外链按钮：卡片信息有限，点该按钮在新标签打开对应官网活动页查看规则与奖励详情。链接来源：Python 活动新增可选 `homepage` 类属性（有独立活动页的活动填官方页面 URL），JSON 活动回退用配置顶层 `url`；没有独立活动页的常驻入口（签到/余额/编年史等）两类都留空，按钮自动隐藏。用真实 `<a target="_blank">` 渲染，不受浏览器弹窗拦截影响。

## [1.27.3] - 2026-12-08

### 修复

- 登录等待阻塞问题：① 有头浏览器登录（账密/扫码/论坛/心悦/道聚城的 `wait_for_*`）原本只靠 300 秒 deadline 轮询，用户在 Web UI 取消或直接关闭网页后后台线程仍一直等待、浏览器不关闭，现引入协作式取消信号 `LoginCancel`：页面 `on_disconnect` 与各登录弹窗取消时立即触发，等待循环每轮检查并抛出 `LoginCancelled`，`run.io_bound` 线程在数秒内干净退出、finally 关闭浏览器，UI 静默结束不误报失败；② 二维码投屏弹窗的「取消」按钮此前只停会话与定时器、未关闭弹窗，必须点空白处（遮罩）才生效，现改为取消时既清理又真正关闭弹窗；页面断开同时停止所有投屏会话。

## [1.27.2] - 2026-12-08

### 修复

- 账密自动重登的三个显示/参数问题：① 账号密码登录原复用扫码的 `style=34` 小窗，表单与登录按钮被裁切、需点空白处才出现，改用 `style=20` 整页登录框并在填表前把 ptlogin 表单 fixed 居中；② QQ 号输入框前多一个 0——cookie uin 常写成 `o0903...`，此前只去字母前缀、保留数字前导 0，现统一用 `qq_plain()` 去前导 0（手动补登与自动重登均覆盖）；③ 点击登录后点选宫格验证码只显示 1 张半、看不到提交按钮——`reveal_captcha` 原只处理滑动验证码且仅 scrollIntoView，现扩充宫格验证码 selector 并对验证码 iframe 做 fixed 居中放大，整块验证码与确认按钮完整可见。

## [1.27.1] - 2026-12-08

### 文档

- README 新增「下载版本选择」说明：精简版（`浏览器按需下载`）与完整版（内置 Chromium、解压即用）的文件名、浏览器内核差异与适合人群，并说明日常扫码/自动补齐无需浏览器、哪些场景才用到浏览器内核。
- `packaging.md` 增加版本选择表与内置浏览器能力清单（账密自动登录、打开原网页扫码与头像快捷登录、道域 skey 补齐、论坛/心悦兜底、纯 HTTP 登录路径），明确浏览器只用于登录态获取、容器限制与 profile 位置。
- `login-guide.md` 新增「什么时候需要浏览器内核」一节，按场景对照是否需要浏览器，补齐此前散落在各渠道小节的能力说明。

## [1.27.0] - 2026-12-08

### 新增

- 桌面启动器端口检测与自动避让：环境检测新增服务端口项，显示 8080 是否可用、占用时提示将自动改用的端口；Web UI 启动时统一从期望端口向上找空闲端口（最多 100 个）真正绑定，并据此设置分享回填地址与启动日志，桌面版双击不再因端口占用失败。`--port` 仍可指定期望端口，占用同样自动避让。

### 修复

- 桌面启动器浏览器动作区改为检测结果驱动：不再常驻「浏览器状态 / 下载浏览器」按钮；检测后已安装显示「已就绪」，未安装才出现「下载浏览器」按钮，下载中会隐藏按钮并显示进度，避免误点重复下载。

## [1.26.1] - 2026-12-08

### 修复

- 文档对照代码补齐过期内容：`packaging.md` 修正双击行为（先显示桌面设置面板，点「启动主程序」才开 Web UI，与 `entrypoint.py` 一致）、修正两个 workflow 的触发条件（release.yml 也支持手动触发）、去掉写死的旧版本号示例；`web-ui.md`、`packaging.md` 的版本示例更新为当前版本。
- `faq.md` 与 `activity-editor.md` 的「四种步骤类型」改为七种，并在编辑器教程里补齐 `foreach` / `branch` / `set` 三种步骤的字段说明，与代码 `form_editor.py` 及 `activity-config.md` 一致。

## [1.26.0] - 2026-12-08

### 新增

- 开发环境可直接启动桌面设置面板：`uv run python -m app.cli desktop`，与打包版双击看到的 tkinter 面板一致（环境检测、浏览器内核状态与下载、定时领取、开机自启）；点面板「启动主程序」才接着打开 Web UI。此前该面板只能在打包版双击触发，源码环境没有入口。

## [1.25.2] - 2026-12-08

### 修复

- README 补全开发环境启动方式：明确 `uv sync` 后 `uv run python -m app.cli ui` 启动并访问 `http://127.0.0.1:8080`，补充 `--show` 自动打开浏览器、`--host` / `--port` 改监听，以及 `run --all` 命令行一键领取入口，并指向 Web UI 与 CLI 子文档。

## [1.25.1] - 2026-12-08

### 调整

- README 精简为作品简介：只保留项目定位、主要特性、快速开始与文档索引，详细用法全部收敛到子文档。
- 移除 README 中的活动清单与逐条活动生成记录链接，避免活动上下线后文档过时；测试数量、源文件数量等易过时数据也不再写死在 README。

## [1.25.0] - 2026-12-08

### 新增

- 桌面启动器：打包版双击 exe 不再显示终端，改为原生 tkinter/ttk 设置面板，提供环境检测、浏览器内核状态与下载、每天定时领取、开机自启、启动主程序；点「启动主程序」才打开浏览器 Web UI，带参数的 CLI 路径（定时任务用 `run --all`）保持不变。模块在 `src/app/desktop/`，入口在 `packaging/entrypoint.py`；Windows 用任务计划程序+注册表 Run 键，macOS 用 launchd，Linux 用 crontab/XDG，均做了可测试的平台降级。
- 双版本打包：Release 为每个平台发布精简版（单文件 exe，浏览器按需下载）与完整版（`-full.zip`，内置 Chromium 解压即用）。入口自动探测同目录 `browsers/` 并设置 `PLAYWRIGHT_BROWSERS_PATH`。
- 应用图标：新增爪印+对勾徽章（SVG 源 + 纯标准库渲染的 PNG/ICO），spec 与 Web UI favicon 已接入，README 顶部展示。

### 说明

- 打包版 `console=False` 后，Windows 上带参数的 CLI 输出不再显示到终端；定时任务建议把输出重定向到日志文件。GUI 路径的启动错误改用弹窗显示，避免窗口一闪而过看不到原因。

## [1.24.3] - 2026-12-08

### 修复

- 终端用户（Windows/macOS/Linux 打包版、Docker）首次运行不再要求手动生成 `DNF_SECRET_KEY`。此前启动校验把该密钥当必填项，用户没有 Python 环境也无法双击 exe 配 `.env`，一启动就被「请设置足够强的 DNF_SECRET_KEY」挡住。现在密钥留空时由程序首次运行自动生成并持久化到数据库同目录的 `secret.key`（源码 `data/`、打包版 `~/.dnf-helper/`、Docker `/data/`），后续自动复用；显式配置的密钥仍优先，老用户已有登录态不受影响。补 6 项密钥生成/复用/持久化路径测试。

## [1.24.2] - 2026-12-08

### 变更

- `release.yml` 新增 `workflow_dispatch`，可在 Actions 页面手动触发三平台打包；手动运行时按 `pyproject.toml` 版本发布，不再要求必须来自 tag push。Release 步骤显式指定 `tag_name` / `name`，避免手动运行时生成 `master` 版本。此版本按用户明确要求推 tag 触发构建，作为「仅 major 推 tag」规则的例外。

## [1.24.1] - 2026-12-08

### 修复

- 修复心悦特权专区周礼包在一键领取时持续失败的问题：维护检测（flow 131143）与紧随其后的周礼包（flow 130742）间隔为 0，触发 WPE 网关频率限制，服务端用「礼包领取失败，请稍后重试」挡回；手机端手动点击有天然间隔所以能成功。现在所有 WPE 调用统一保留 2 秒最小间隔，并对「操作过于频繁 / 请稍后重试 / 稍后再试」按 2/4/8 秒退避重试；内层 `data.msg` 的限频也不再被 `check_business=False` 的维护检测误判为成功。补 3 项回归测试。

## [1.24.0] - 2026-12-08

### 新增

- 心悦赏光杯从 Python 适配器迁移为 JSON 配置驱动：`foreach` 遍历动态 `holdList`，`branch` / `set` 过滤可领礼包，`repeat` 控制重复领取，WPE 认证与 appid 回退复用公共插件。原 Python 适配器保留作协议参考，不再注册。
- 表达式白名单新增 `json_get_default` 与 `coalesce`，便于配置处理可选字段与双凭证回退。
- COLG Cookie 导入支持 DevTools Application → Cookies 表格，自动转成请求头并过滤非 colg/qq 域名。
- 新增 [活动日期清单](docs/activity-dates.md)，集中列出限时、已结束与长期活动的起止时间。

## [1.23.3] - 2026-12-08

### 修复

- 修复账号页三项扩展凭证（微信云游戏票据、START 云游戏 Token、COLG 论坛 Cookie）没有挂到「其他登录 / 导入方式」折叠区、而是显示在页面底部的问题：`refresh_extra_credentials()` 的 `render_row()` 现在显式以该折叠区容器为父节点创建行。

## [1.23.2] - 2026-12-08

### 修复

- 账号页把「其他登录 / 导入方式」折叠区移回「登录渠道」卡片内部，微信云游戏票据、START 云游戏 Token 与 COLG 论坛 Cookie 不再出现在页面下部的独立卡片中。

## [1.23.1] - 2026-12-08

### 变更

- 用户文档、代码注释、界面文案与测试说明改为完全独立的表述：移除来源叙述与迁移对照，新增活动的步骤改为从活动页、bundle 与接口自行取证。历史 CHANGELOG 记录保持原样。

## [1.23.0] - 2026-12-08

### 新增

- 账号页「登录渠道」只显示 QQ / 道聚城 / DNF 论坛 / 心悦 / 助手；微信云游戏票据与 START 云游戏 Token 的输入入口移入「其他登录 / 导入方式」，并在该区展示导入状态。
- 「其他登录 / 导入方式」新增独立的 `colg_cookie` 导入与清除入口，与 DNF 论坛 `bbs_cookie` 分开存放；COLG 活动监控脚本新增 `--account-id`，可直接读取加密凭证库，保留 `--cookie-file` / `--html` 两种兼容路径。

## [1.22.0] - 2026-12-08

### 新增

- JSON 活动引擎新增 `foreach`（遍历查询列表）、`branch`（条件分支流程）、`set`（白名单安全表达式）三种步骤类型；`extract` 支持 `list`/`dict`/`any` 与数组下标路径，变量渲染支持 `{item.id}`。循环内 `break_codes` 优先于软跳过，便于按已领取文案提前结束。
- 新增认证插件注册表与 `milo` / `start` / `ceiba` / `helper_hmac` 四种插件：Milo 自动加 `g_tk` 与 Referer，START 读取 `start_token`，心悦 WPE 支持 QQ 主态回退与 Ceiba `T-*` 头，助手接口自动写 `Clsq-Verify` 并可按配置追加 HMAC 签名字段。HTTP 配置新增 `optional_role`，有角色则用、无角色不阻断。
- 表单编辑器支持新增步骤类型、认证方式与提取类型；活动配置文档同步七种步骤、表达式白名单、认证插件与 `optional_role`。测试 530 → 539 passed，ruff 与 mypy strict 全绿（97 文件）。

### 修复

- 按用户新规则调整活动生成策略：长期/常驻活动默认 Python；有明确时限的活动优先 JSON，确实无法表达才 Python。本地 skill 新增 COLG 活动汇总帖监控脚本，可识别登录墙、提取活动链接并与现有活动对照；该脚本位于 `.workbuddy/`，按约定不随仓库提交。

## [1.21.2] - 2026-12-08

### 修复

- 修正 `dnf_column_subscribe` 的误设时间窗：分享页 `activityInfo` 的 `startTime`/`endTime`（2026-06-12 / 08-26）前端只存不用，过期后公开接口仍返回 `status=0` 与可领任务，因此移除起止日期，按长期专栏订阅入口处理。
- 完善本地活动生成 skill：改为 **JSON 优先**，新增 `assets/activity_template.json` 与字段说明，要求逐条记录选 Python 的原因；时间窗字段必须确认被前端展示/服务端拦截才采信。skill 位于 `.workbuddy/`，按约定不随仓库提交。

## [1.21.1] - 2026-12-08

### 修复

- 完善本地活动生成 skill：把「开始与结束日期必须成对取证并写入适配器/JSON」和「活动角色绑定默认自动完成，不能自动必须写清根因」固化为交付硬条件；模板、参考文档与抓取脚本同步增加时间窗字段和日期命中输出，避免后续活动再漏配时间窗或误让用户手动绑定。该 skill 位于 `.workbuddy/skills/dnf-activity-generator/`，按项目约定不随仓库提交。

## [1.21.0] - 2026-12-08

### 修复

- 修复 `dnf_cover_challenge` / `dnf_wegame_carnival` 的「未绑定活动角色」：此前误判 Milo 托管弹层不可脚本化。实证 `ams_md5str/ams_checkparam` 来自 AMS 角色查询接口，现有 `RoleBindingService.resolve_role_with_proof()` 用纯 HTTP 即可拿到；新增 `milo_common.ensure_role_bound()` 自动提交绑定 flow，道聚城未绑定 DNF 角色时才跳过。

### 新增

- `Activity` 基类新增 `start_time` / `end_time`、`window_status()` / `in_window()`；runner 在时间窗外直接跳过，不再打服务端。已为 7 个有官方窗口的 Python 活动写入真实起止日期（专栏订阅 6/12–8/26、井盖杯 11/26–12/27、WeGame 嘉年华 11/27–12/23、赏光杯 12/4–12/25、卡赞 11/20–12/31、微信签到 11/26–12/23、START 至 2032/7/31）；长期活动逐项注明无官方时间窗的原因。
- UI 时间窗状态改为优先读 Python 适配器日期，再回退 JSON `time_windows`；已结束活动自动归档。测试 528 → 530 passed，ruff 与 mypy strict 全绿。

## [1.20.0] - 2026-12-08

### 新增

- 新增 `dnf_cover_challenge`（DNF井盖杯挑战赛）：从 `dnf.qq.com/cp/a20261126covers` 的 Milo act.desc.js 还原 token→flowId 映射，自动领取四周见面礼、每日/每周/重复任务战令经验与 1–30 级战令奖励。
- `milo_common.call()` 支持 `page_url` 覆盖 `eas_url`/`Referer`，并补充「未完成/未达到/次数不足/活动已结束」等未达成文案的错误分级，便于其他白模板活动复用。
- 战令 11–20/21–30 级按活动页 `teamList` 人数解锁，脚本不会自动创建队伍（加入后不可退出）；游戏内决斗场行为、组队邀请与排行榜奖励不在自动化范围。
- 新增活动生成记录 `docs/activity-generation/dnf_cover_challenge.md`，同步 README 索引、架构表与 CLI 文档；测试 517 → 528 passed。按用户要求暂不做手动真实账号测试，仅用无效凭证确认接口参数与错误语义。

## [1.19.0] - 2026-12-08

### 新增

- 新增 `dnf_wegame_carnival`（DNF WeGame嘉年华）：从 `dnf.qq.com/cp/a20261102wegame` 的 Milo SDK 还原 act.desc.js 链路，自动领取见面礼、6 项游园会任务硬币、10 档硬币兑换、4 档加倍奖励，并按当日剩余次数消耗幸运抽奖。
- 新增 `app/activities/milo_common.py`：封装 Milo/AMS 白模板公共协议（token→flowId 由活动 desc 提供、g_tk 派生、公共参数、资格判定与错误分级）；活动内不硬编码 amesvr 请求细节。
- 角色绑定依赖 Milo 托管弹层的 `ams_md5str/ams_checkparam`，纯 HTTP 无法复现；未绑定时脚本明确跳过并提示先在活动页绑定一次。任务 2–5 的游戏内行为与邀请组队不在自动化范围。
- 新增活动生成记录 `docs/activity-generation/dnf_wegame_carnival.md`，同步 README 索引、架构表与 CLI 文档；测试 508 → 517 passed，ruff 与 mypy strict 全绿。按用户要求暂不做手动真实账号测试，仅用无效凭证确认接口参数与错误语义。

## [1.18.0] - 2026-12-08

### 新增

- 新增 `xinyue_shangguang_cup`（心悦赏光杯）：从 tgclub/Ceiba 页面模块 `35575` 还原 activity_id=31743、biz_id=tgclub 与资格 flow 540244，运行时按 `holdList` 的动态 flow key 领取全部可领礼包，不硬编码礼包 ID。
- 心悦赏光杯复用 WPE 网关鉴权：优先 `xy_openid`/`xy_token`（appid 1101958653，仅 appid 不匹配时回退历史 appid），否则回退 QQ 主态 uin/skey；能解析道聚城角色时随请求携带，未绑定时按页面默认行为继续。已领取、白名单、无角色、登录失效与限频分别归类为跳过或对应错误。
- 新增活动生成记录 `docs/activity-generation/xinyue_shangguang_cup.md`，同步 README 索引、架构表与 CLI 文档；测试 497 → 508 passed。按用户要求暂不做手动真实账号测试，仅用无登录态请求确认 WPE 返回 `7006 tourist mode`。

## [1.17.0] - 2026-12-08

### 新增

- 新增 `start_dnf_cloud_welfare`（START DNF云游戏福利）：从 `my.start.qq.com/act/my_activity_v2?group_id=7&act_id=320` 逆向配置驱动活动，运行时解析 `query-act` 下发的任务元数据与抽奖 flow，自动领取每日/每周/每月任务与会员礼包，并消耗任务赠送的抽奖券。
- 新增 START 协议公共层 `app/activities/start_common.py`：覆盖 `start_token` 解析、`query-act`、`PaasFlow`、任务状态/领取、抽奖券查询/抽奖与错误分级；账号页新增「START 云游戏 → 导入 Token」渠道入口。
- 新增活动生成记录 `docs/activity-generation/start_dnf_cloud_welfare.md`，同步 README 索引、架构表、凭证/登录/CLI 文档；测试 491 → 497 passed，ruff 与 mypy strict 全绿。
- 真实验证边界：无登录态实调确认 `query-act` 可读、`PaasFlow` 返回 `22001`；有副作用接口尚未用真实 `start_token` 端到端验证。

## [1.16.2] - 2026-12-08

### 修复

- 微信扫码回填的默认活动链接补全 `act_query_str`（含「签到有礼」的 `kid`）并去掉 `wechat_pkgid=lite_circlecenter`，避免扫码后打开圈子首页 / LiteApp 而不是签到有礼，也更便于在普通 H5 里复制链接。
- 中间页和账号页文案同步指向「打开签到有礼」，并补充 LiteApp 无复制菜单时删除 `wechat_pkgid` 的提示；测试断言覆盖默认链接带 `kid`。

## [1.16.1] - 2026-12-08

### 修复

- 扫码回填二维码的局域网地址探测不再被 Docker/VPN 虚拟网卡带偏：原先 UDP「出网网卡」探测在装有 VPN（如 `utun` 的 `172.20.0.1`）时会拿到 172 段，手机无法访问。改为优先用 `getaddrinfo(hostname)` 解析物理网卡，与各网卡候选一起按网段打分（192.168 > 10 > 172，网关地址 `.0/.255` 与回环/链路本地降级）选出真实局域网地址，本机已从 `172.20.0.1` 修正为 `192.168.31.127`。仍可用 `DNF_SHARE_RELAY_HOST` 手动覆盖。
- 补充候选 IP 打分/选择测试，覆盖 Docker 172 段、桥接网关、回环兜底等场景；全套 491 passed / ruff 全绿 / mypy strict 88 文件全绿。

## [1.16.0] - 2026-12-08

### 新增

- 微信游戏票据支持扫码回填：复用助手凭证的 HMAC 令牌 + 二维码 + 手机中间页框架，把「必须带票据才能用、却又只能从手机微信复制」的 `wechat_game_url` 改成手机端直接提交写库，PC 端无需手动粘贴。账号页「微信游戏」渠道动作升级为「扫码回填」弹窗，手动粘贴保留在「其他登录/导入方式 → 微信链接回填」。
- 中间页内置签到有礼活动 H5 入口（`realnameversion=1` 防跳 LiteApp），地址可用 `DNF_WECHAT_ACT_URL` 覆盖，页面上也可直接修改；提交时用 `parse_wechat_game_url` 强校验 `uin/key/pass_ticket`，缺票据的分享链接一律拒绝。
- 扫码回填测试新增微信页渲染、URL 生成、票据提交与拒绝对比；全套质量门通过。

## [1.15.0] - 2026-12-08

### 新增

- Web UI 账号页「登录渠道」新增「微信游戏 → 导入链接」专用入口与弹窗，粘贴链接时自动校验 `uin/key/pass_ticket` 是否齐全，不用再到「其他登录/导入方式」里找通用「写入凭证」按钮。渠道就绪度也能一眼看到微信凭证是否已配置。

## [1.14.1] - 2026-12-08

### 修复

- 微信签到凭证获取不再依赖 ADB/XWeb Inspector：微信内置浏览器「… → 复制链接」的当前页 URL 已含全套票据，可直接写入 `wechat_game_url`；「发送给文件传输助手」的 `comm/openlink` 包装链接也会自动解开内层 `url=` 提取票据。
- 补充 URL 直链 / openlink / 缺票据三种解析测试，共 14 项。

## [1.14.0] - 2026-12-07

### 新增

- 微信游戏圈签到有礼：微信号未绑定 DNF 角色时，复用道聚城绑定角色自动提交 `action_save_partition_info`，绑定生效后继续领取签到档位奖励；大区 ID 与道聚城 `service_id` 同构，无需手动选区服。
- 自动绑定失败、道聚城无角色或绑定状态未生效时按跳过处理，不阻断每日签到；微信侧 QQ 互联授权（走微信内嵌小程序）仍需手动完成一次，之后长期有效。

### 测试

- 微信签到活动测试 8 → 11 项（自动绑定成功、无道聚城角色、绑定未生效）；全套 485 passed / ruff 全绿 / mypy strict 88 文件全绿。

## [1.13.0] - 2026-12-07

### 新增

- 新增「微信游戏圈签到有礼」活动（`wechat_circle_signin`）：首个微信生态活动。二维码解出的是微信游戏圈 ACS 入口，原「每日抽补给」（aid=618853）已结束，实际可做的是「签到有礼」（aid=658894）；自动每日签到并领取已达成档位奖励，未绑定 DNF 角色/活动结束/今日已签到按跳过处理。
- 新增 `wechat_game_url` 扩展凭证与 `wechat_acs_common.py`：从微信 DevTools 复制带 `uin/key/pass_ticket` 的完整页面 URL，脚本提取票据后调用 `getacsactinfo` / `acsactionexec`；公共模块供后续微信 ACS 活动复用。
- 新增 [微信签到活动生成记录](docs/activity-generation/wechat_circle_signin.md)：记录二维码识别、XWeb Inspector 抓取、ACS 接口表、状态语义与实调限制；README 文档索引、架构活动表、凭证文档与 CLI 活动数同步。

### 修复

- 微信票据 URL 缺少鉴权参数、活动已结束、登录态失效、重复签到、未绑定角色等场景都有明确跳过/错误分级，避免把微信会话问题误报为活动脚本故障。
- 质量门 482 passed / ruff 全绿 / mypy strict 88 文件全绿。真实领奖未做副作用验证：测试微信号未绑定 DNF 角色，点击领取会跳转绑定页；文档已标注。

## [1.12.0] - 2026-12-07

### 新增

- 卡赞预约里程碑新增**端游角色自动绑定**：复用道聚城角色（`service_id`=卡赞 area、`role_id`=roleId），经 `/api/role/list` 确认角色存在后自动 `/api/role/bind`；手游暂无可靠数据源仍提示手动绑定。新增公共模块 `kazan_common.py` 集中两段式鉴权、角色绑定与写接口节流，供后续卡赞后台活动复用。

### 修复

- 修复卡赞领奖「请求过于频繁，请稍后重试」导致连领中断：写接口统一加 1.5s 节流 + 限频 2/4/8s 指数退避（最多 3 次），持续限频归类 `RISK_CONTROL`。端到端实测端游连续领取 5 项全部成功到账。
- 新增 5 项测试（自动绑定、角色不在列表跳过、限频退避、持续限频、服务端失败）；质量门 474 passed / ruff 全绿 / mypy strict 86 文件全绿。

## [1.11.0] - 2026-12-07

### 新增

- 新增「卡赞预约里程碑」活动（`kazan_milestone`）：从独立 H5 官网还原卡赞后台两段式鉴权（道聚城票据 appid 1101958653 换 JWT + `x-auth-token`）与里程碑接口，自动领取端游/手游各 6 档可领礼包；未预约、未绑定角色、已领取、未达成按跳过处理。
- 新增 [卡赞里程碑活动生成记录](docs/activity-generation/kazan_milestone.md)：完整记录 bundle 清单、两段式鉴权实测、接口表、里程碑状态语义、实现决策与手写步骤；README 文档索引、架构活动表、CLI 活动数同步。
- 质量门 469 passed / ruff 全绿 / mypy strict 85 文件全绿。登录/状态/里程碑/角色查询与无效 ID 错误语义已实调验证；有效档位真实领取需先在游戏内绑定角色，文档中已标注。

## [1.10.0] - 2026-12-07

### 新增

- 新增「神迹冒险家见面礼」活动（`dnf_miracle_gift`）：按 gbot/Ceiba 页面还原心悦 WPE 网关 `/amp2.WPESrv/WPEIndex` 的资格查询与四个领奖 flow，支持心悦/道聚城票据与 QQ uin/skey 两种鉴权，已领取/未达成按跳过处理。
- 新增 [gbot 活动生成记录](docs/activity-generation/dnf_miracle_gift.md)：完整记录 bundle 清单、flowId 表、两层响应结构、鉴权头、只读实调结果与手写步骤；README 文档索引与架构活动表同步。
- 质量门 462 passed / ruff 全绿 / mypy strict 84 文件全绿。四个领奖 flow 未做真实副作用调用，文档中已标注。

## [1.9.0] - 2026-12-07

### 新增

- 新增「专栏订阅有礼」活动（`dnf_column_subscribe`）：从分享链接逆向出 `/zangyi/share/subcolumn`、`/zangyi/dnf/subcloumn`、`/yoyo/subinfocolumn` 三条接口，自动订阅未订阅专栏、按个人/全站订阅里程碑领奖，复用助手三件套与道聚城绑定角色；已领取/未达成按跳过处理，登录态失效明确分类。
- 新增项目级 agent 技能 `dnf-activity-generator`：抓取活动页 HTML/bundle/chunk、检索接口候选、判断 JSON 配置或 Python 适配器、生成实现与测试的完整工作流，附手写模板与活动编写约定。
- 新增 [活动生成记录](docs/activity-generation/dnf_column_subscribe.md)：完整记录链接分析、接口表、状态语义、实现决策、验证结果与手写步骤；README 文档索引与架构活动表同步。
- 质量门 455 passed / ruff 全绿 / mypy strict 83 文件全绿。当前助手票据已失效，订阅与领奖的实调需在重新扫码后验证，文档中已标注。

## [1.8.1] - 2026-12-07

### 文档

- 新增 [本轮改动总览](docs/change-summary.md)：按主题收拢 v1.3.0–v1.8.0 的扫码登录统一化与分发链路修复，包含三条纯 HTTP 扫码链路、`qq_plain()` 分工、论坛/心悦自动补齐、代码地图、关键决策与验证状态。
- 同步文档遗留项：README 测试数/源文件数更新为 450/82；`DNF_HELPER_QR_TRUST_ENV` 补齐对 QQ 主态扫码的作用；架构文档移除过时的 GitHub Actions 定时与 playwright 描述，编年史推荐方式改为扫码；打包示例 tag 更新为 `v1.8.1`。

## [1.8.0] - 2026-12-07

### 新增

- 论坛与心悦凭证随主态/道聚城登录自动补齐：QQ 主态扫码登录后用已存 skey 纯 HTTP 静默登录论坛写入 `bbs_cookie`，道聚城扫码后把 `openid`/`access_token` 复用为 `xy_openid`/`xy_token`，均无需单独扫码、不依赖浏览器内核，宿主机与容器一致（用户观察的「点开登录可自动化」）。
- 服务层新增 `auto_fill_derived()` 在登录写库后串联两条派生链路，失败静默降级；论坛/心悦按钮也改为先静默补齐、失败才走浏览器扫码兜底。
- 新增 `app/sessions/bbs_silent_login.py`（静默登录，废弃不可靠的 xlogin 快捷登录判据，以 `*_auth` 落地为唯一成功标准）与 `app/sessions/credential_reuse.py`（票据复用纯函数）。

## [1.7.0] - 2026-12-07

### 新增

- 道聚城 QC 登录改用纯 HTTP 移动端 OAuth 扫码作为主用方式：`m_authorize`（appid `1101958653`）→ `xlogin` → `ptqrshow` → `ptqrlogin`，回调 fragment 直接给 `openid`/`access_token`，无需 Playwright 或浏览器内核，宿主机与容器行为一致。浏览器扫码保留为扫码弹窗里的「备用：浏览器扫码」。
- 这条链路不访问 daoju.qq.com，不会写入道域 `skey`：写库时保留账号已有的 `djc_skey`，签到所需的 `p_tk` 派生不受影响；全新账号可用备用浏览器扫码或 `qc-import` 补一次。回调偶然带 `uin` 时做账号一致性校验。
- CLI `qc-login` 新增 `--http` 参数，二维码存到当前目录 `djc_mobile_qr.png`；默认仍为浏览器扫码以保持兼容。
- 同步更新 `docs/login-guide.md`、`docs/credentials.md`、`docs/cli-reference.md`、`docs/web-ui.md`、`docs/packaging.md` 的道聚城登录说明。

### 修复

- `merge_qc_cookies` 的账号一致性比较改用 `qq_plain()`，修复账号 `uin` 为 `o0903467977`、扫码返回 `903467977` 时被误判串号的问题（签名用的 `qq_number()` 语义不变）。

## [1.6.0] - 2026-12-07

### 新增

- QQ 主态登录改用纯 HTTP 扫码作为主用方式：`xlogin → ptqrshow → ptqrlogin → jump URL` 直接投屏二维码，手机 QQ 确认后把 `uin/skey` 合并进账号，无需 Playwright 或浏览器内核，宿主机与容器行为一致。扫码校验 QQ 与账号一致（兼容 `o` 前缀与前导 0）；浏览器扫码保留为弹窗内「备用：浏览器扫码」。
- `hybrid` 账密重登失败后的二维码兜底同步切到纯 HTTP 链路。
- CLI `qr-login` 新增 `--http` 参数，二维码保存为当前目录 `qq_main_qr.png`；默认仍为浏览器扫码以保持兼容。
- `DNF_HELPER_QR_TRUST_ENV` 现同时控制 QQ 主态与助手凭证两条纯 HTTP 扫码。
- 更新 `docs/login-guide.md`、`docs/credentials.md`、`docs/cli-reference.md`、`docs/web-ui.md`、`docs/packaging.md` 的登录说明。

## [1.5.1] - 2026-12-07

### 修复

- 助手 QQ 扫码登录的账号一致性校验误判：账号 `uin` 常存为 `o0903467977`（cookie 的 `o` + 数字前导 0），扫码返回纯数字 `903467977`，原比较只去字母前缀导致误报「与当前账号不一致」。新增 `qq_plain()` 专用于一致性比较（去字母前缀 + 数字前导 0），同时修复 HTTP 扫码与手机 WebView 抓取两处校验；`qq_number()` 保持原语义不变，避免破坏 sDjcSign 签名契约。

## [1.5.0] - 2026-12-07

### 新增

- 助手凭证新增「扫码登录」主用方式：页面投屏二维码，手机 QQ 扫码后纯 HTTP 换取 openid/access_token，再换助手 `userId`/`token`，并用 `/game/chatroles` 取主角色补齐 `helper_roleId`，三件套自动写入账号。无需浏览器内核、无需打开助手 App 或复制分享链接，宿主机与容器都可用；扫码校验 QQ 号与账号 `uin` 一致，防止串号。
- 原「扫码回填」（网页跳转助手、粘贴分享链接）降为备用，保留在扫码弹窗的「备用：网页回填」及「其他登录 / 导入方式 → 助手网页回填」。
- 新增 `DNF_HELPER_QR_TRUST_ENV`：代理环境才开启系统代理，默认关闭避免干扰腾讯直连。
- 更新 `docs/login-guide.md`、`docs/credentials.md`、`docs/web-ui.md` 与 README 的登录说明。

## [1.4.4] - 2026-12-07

### 修复

- Windows 双击 exe 一闪而过：打包入口在无参数启动时默认执行 `ui --show`，直接打开 Web UI；启动失败会打印完整 traceback 并停在「按回车键关闭窗口...」，正常退出与非交互终端不暂停。更新 `docs/packaging.md` 说明双击行为。

## [1.4.3] - 2026-12-07

### 修复

- 将 Release workflow 的 macOS arm64 runner 从已不受支持的 `macos-14` 改为官方当前支持的 `macos-15`，避免 `The configuration 'macos-14-arm64-us-xl' is not supported` 导致 macOS 构建被取消、`release` job 被跳过。同步更新 `docs/packaging.md` 中的 runner 表格。

## [1.4.2] - 2026-12-07

### 修复

- 将 GitHub Actions 依赖升级到 Node 24 兼容版本：`actions/checkout`、`actions/upload-artifact`、`actions/download-artifact`、`softprops/action-gh-release`、`astral-sh/setup-uv` 以及 Docker 官方 buildx / login / build-push action。消除 runner 上 `Node.js 20 is deprecated` 警告，Release 与 Docker workflow 的输入参数保持兼容。

## [1.4.1] - 2026-12-07

### 修复

- **GitHub Release 打包失败**：`release.yml` 的 PyInstaller 命令写在 YAML 普通标量里并用行尾 `\` 接续，YAML 折叠换行后 `\` 变成转义空格，spec 文件被当成多余参数，Windows 报 `unrecognized arguments: packaging/dnf-helper.spec`。改为单行命令，三平台构建步骤不再受影响；重新推送 tag 后 Release 会按 tag 生成并显示产物。

### 移除

- **GitHub Actions 定时任务**：删除 `.github/workflows/daily.yml`，Actions 页面不再显示「每日领取」；后续会重新设计定时执行形态。当前保留宿主机 cron 与 Docker ofelia 两种方式，README、`docs/web-ui.md`、`docs/scheduling.md`、`docs/architecture.md` 已同步。

## [1.4.0] - 2026-12-07

### 新增

- **Docker 镜像由 GitHub Actions 构建并推送**：推送 `vX.Y.Z` tag 后，`.github/workflows/docker.yml` 校验 tag 与 `pyproject.toml` 版本一致，用根目录 `Dockerfile` 构建 `linux/amd64` 镜像并推送到 Docker Hub `kylo94c/activate_helper:latest` 与 `:X.Y.Z`；需预先配置 `DOCKERHUB_USERNAME` / `DOCKERHUB_TOKEN` 两个 Actions secrets。
- `docker-compose.yml` 与 `docker-compose.cron.yml` 移除本地 `build`，统一从 Docker Hub 拉取镜像：Compose 设 `pull_policy: always`，ofelia 任务容器带 `--pull=always`；部署端只需 compose 文件与 `.env`，不再依赖源码。

### 修复

- Dockerfile 先复制 `src/` 再 `uv sync`，让项目以 editable 方式装入 venv，避免镜像里 `uv run` 找不到 `app` 包；Chromium 在构建阶段安装完成，运行时不再下载。
- 更新 README、`docs/web-ui.md`、`docs/scheduling.md`、`docs/packaging.md`、`docs/architecture.md` 的 Docker 部署说明，统一为拉取镜像流程。
- 本地实测镜像构建成功，验证容器内 CLI 帮助、活动加载与 Web UI `/health`（healthy）；351 项测试、ruff 与 mypy strict（77 个源文件）全绿，两个 compose 配置与 workflow YAML 解析通过。

## [1.3.0] - 2026-12-07

### 新增

- **GitHub Release 自动打包**：推送 `vX.Y.Z` tag 后，Actions 自动为 Windows x64 / Linux x64 / macOS arm64 构建 PyInstaller 单文件可执行文件并发布 Release，附带 SHA256SUMS.txt；tag 与 pyproject 版本不一致时直接失败。打包配置在 `packaging/`（spec + 带 `multiprocessing.freeze_support()` 的入口），构建依赖固化为 `build` 组。
- **无头环境全渠道二维码投屏**：原先只有 QQ 主态支持投屏，道聚城/论坛/心悦在无头环境会直接失败。新增 `app/sessions/headless_qr.py` 统一渠道表（入口 URL / viewport / 二维码定位 / 凭证判定），`QrSession(channel=...)` 支持四个渠道；容器内渠道按钮自动切投屏，写库复用既有业务规则。
- 新增 `app/paths.py` 统一源码与打包版路径：只读资源走 `_MEIPASS`，可写数据（SQLite / 自定义定义 / 浏览器 profile）落 `~/.dnf-helper/`，可用 `DNF_USER_DATA_DIR` 覆盖；解决单文件版每次启动数据丢失的问题。

### 修复

- 打包版 Web UI 启动报 `invalid choice: 'from multiprocessing...'`：入口补 `freeze_support()`，避免冻结环境子进程重复解析 CLI 参数。
- 文档审计遗留项：README 测试数 330→351、编辑器文档「第 5 个页面」/「禁用收纳」旧称、CLI status 缺 `skipped`、预检未提 hybrid、scheduling 与 faq 的重复扫码描述、配置文档缺 `DNF_USER_DATA_DIR` 等 5 个变量。
- 新增 16 项测试（无头渠道判定 / 凭证映射 / 路径解析），共 351 项通过；本地实测 PyInstaller 构建（38MB 单文件）并验证 CLI、活动加载、Web UI 与健康检查均正常，数据正确落到用户目录。

## [1.2.2] - 2026-12-07

### 文档

- 新增 [登录流程速查](docs/login-guide.md)：最省事的登录配置、五渠道快捷入口、缓存复用与 skey 自动重登全流程、排障速查；接入 README 文档索引与凭证文档交叉引用。

## [1.2.1] - 2026-12-07

### 修复

- 助手凭证扫码回填提交后，PC 端自动刷新渠道状态并弹出提示，无需手动刷新页面。
- 助手凭证行只保留「扫码回填」一个按钮；手动粘贴链接入口保留在「其他登录 / 导入方式 → 助手链接」。
- 道聚城/心悦登录时把数据库已保存票据回灌浏览器，票据仍有效时无需再次扫码；论坛先探测已存 Cookie，有效则直接复用。
- 论坛扫码后登录 iframe 消失但 Cookie 未写入时自动刷新页面（最多 3 次），不再需要手动按 F5。

## [1.2.0] - 2026-12-07

### 新增

- **级联重登 `hybrid` 并设为默认登录方式**：skey 失效时先用保存的 QQ 密码在后台账密重登并复验；失败则**自动弹出扫码登录**兜底，无需再点按钮。未保存密码时直接扫码。保留 `qr_login` / `auto_login` / `by_hand` 兼容旧数据；CLI `login-mode --mode` 增加 `hybrid`。后台执行（runner）同样按 hybrid/auto_login 尝试账密。

### 修复

- **扫码回填唤起助手按钮无效**：原先默认用未经验证的 Android intent（只按包名唤起、不进活动页）。现改为从 `dnf.txmmp.cn` 官方活动页挖到的 scheme `dnfgamehelper://webopenapi/startapp?action=20002&gameId=1006&url=https://game.bilibili.com/nslg/gw/h5/`，唤起 App 并直达三国活动页；仍可用 `DNF_HELPER_APP_SCHEME` 覆盖。
- **账号页渠道按钮点击无反应**：`open_channel()` 是同步函数，却调用 `do_qr` / `with_account` 等 coroutine，返回的 coroutine 从未被 await，表现为点击无效。改为 async 并正确 await 各登录动作。
- **登录入口割裂混乱**：「一次性账密登录」与「登录方式设置」两个弹窗合并为账号页「登录渠道」卡片右上角的单一「登录设置」弹窗，一处管理默认重登方式、QQ 密码（保存/删除）与立即账密登录；旧的两个折叠区按钮移除。
- 补 2 项 hybrid 重登测试（账密成功走复验、失败返回二维码兜底标记），共 335 项测试通过；浏览器验证新弹窗与渠道按钮、手机页 scheme 正确、无 console error。

## [1.1.0] - 2026-12-07

### 新增

- **助手凭证扫码回填**：账号页「助手凭证」行新增「扫码回填」按钮，弹出绑定当前账号的二维码（30 分钟有效）。手机与电脑同局域网扫码打开轻量中间页：第 1 步点按钮唤起 DNF 助手 App 去活动页分享并复制链接，第 2 步把链接粘贴回页面提交，凭证自动写回账号，免除电脑与手机间手动传链接。
  - 二维码内容含 HMAC 签名、绑定账号与过期时间，篡改或过期即失效；提交接口复用 `parse_helper_share_url` + `set_credential`。
  - 手机页面为纯 HTML，不依赖 websocket；唤起链接默认按 Android 包名 `com.tencent.gamehelper.dnf` 用 intent 唤起（不依赖未公开的 scheme），可用 `DNF_HELPER_APP_SCHEME` 覆盖，页面上也允许手动改。
  - 局域网地址默认取本机网卡 IP + UI 端口，可用 `DNF_SHARE_RELAY_HOST` 覆盖；探测到回环地址时界面给出配置提示。
  - 新增 `segno` 依赖（纯 Python 二维码）；补 3 项令牌/二维码/提交接口测试，端到端验证凭证落库，并用浏览器验证按钮与二维码弹窗；共 333 项测试通过。

## [1.0.6] - 2026-12-07

### 修复

- **账号页登录入口不可见**：登录渠道行右侧原先只有「…」图标，看不出可以执行登录。现改为显式按钮：QQ 主态「扫码登录」、道聚城「QC 登录」、DNF 论坛「论坛登录」、心悦「心悦登录」、助手凭证「导入链接」，原有登录动作不变。渠道动作文案与图标集中到 `app.ui.services`，补 1 项测试并用浏览器验证五个按钮及「导入链接」弹窗。

## [1.0.5] - 2026-12-07

### 修复

- **账号页添加/删除反馈异常**：页面重载后全局订阅列表残留旧客户端回调，通知账号变更时旧控件已删除，触发 `The client this element belongs to has been deleted`；添加账号被误报「添加失败」，删除账号则没有即时反馈。
  - 账号变更订阅改为按 NiceGUI client 隔离，客户端删除时自动退订，单个回调异常也不影响其他页面；页面重建时清空当前客户端旧订阅。
  - 添加账号只把落库失败归为「添加失败」，成功后立即提示并刷新账号列表；删除账号立即提示成功/失败并刷新列表与顶部就绪度。
  - 新增 3 项客户端订阅隔离回归测试（329 项全绿），并用浏览器验证页面重载后的添加/删除全流程。

## [1.0.4] - 2026-12-07

### 修复

- **迁移保真审计后的协议层集中化**：完成一轮只读审计并按优先级修复旧版隐式契约隐患。
  - 配置驱动活动的 `auth: xinyue` 原先只写死新 appid、不走回退，可能复现 `appid校验不通过`；现与固定活动共用 `post_wpe` 的 appid 回退，并补非 appid 错误不重试测试。
  - 心悦 WPE 的 URL、act_id、biz_id、`data` 解析与「已领取」文案统一到 `app.activities.xinyue_wpe_common`，消除两份适配器重复定义与文案分叉。
  - 新增 `app.activities.sign_errors`，集中 sDjcSign 签名失效识别与提示；签到、余额、角色绑定、配置驱动 HTTP 活动共用，避免旧版 CHANGELOG 中出现过的签名密钥变更只在签到里可见。
  - 收窄签到登录态关键词，避免「活动已过期/礼包失效」被误判为 `LOGIN_INVALID`；补充角色绑定 JSONP 响应解析测试。
  - 清理签到模块未使用的 `S_VERSION_NAME` 死常量，同步更新架构/凭证/活动配置文档，移除文档中已下架的心悦 app 表述。
- 新增 4 项回归测试（326 项全绿）。

## [1.0.3] - 2026-12-07

### 修复

- **心悦 WPE `appid校验不通过` 回归**：心悦特权专区礼包与荣耀镖局共用 WPE 网关，当前网关实际接受道聚城体系票据（appid `1101958653`）；旧实现固定发送心悦 appid `101478665`，导致两个活动同时失败。新增 `app.activities.xinyue_wpe_common` 统一构造鉴权头：优先 `1101958653`，仅在服务端明确报 `appid校验不通过` 时回退 `101478665`，两种活动与配置驱动 HTTP 客户端共用；加入 appid 回退回归测试。实测真实账号 131053 查询从 `ret=7001` 恢复为 `ret=0`。

## [1.0.2] - 2026-12-07

### 修复

- **活动设置页分组顺序与默认折叠状态纠正**：调整为 📝 脚本活动（最上、默认展开）/ 🔒 不可修改（固定活动，居中、默认折叠）/ 📦 已禁用 / 不可用（最下、默认折叠）。顺序与默认展开状态统一由 `services.SETTING_GROUPS` 维护，工作台齿轮跳转仍强制展开目标活动所在组；首屏默认选中脚本活动，避免误展开固定/禁用组。同步修正账号页文档中已下架的心悦密文导入说明。

## [1.0.1] - 2026-12-07

### 重构

- **活动设置页列表按三组互斥归类**：🔒 不可修改（Python 固定活动）/ 📦 已禁用/不可用（折叠收纳）/ 📝 脚本活动，每组带计数与说明。代码层在 `services.ActivitySettingItem.group` 与 `group_setting_items()` 统一分组逻辑（归档优先 → 固定活动 → 脚本活动），UI 只按组渲染；齿轮跳转会自动展开目标活动所在组。

## [1.0.0] - 2026-12-07

### 移除（不兼容变更）

- **下架心悦 app G 分兑换（抓包密文回放）功能**：加密在 App native 层完成，仓库无算法/密钥，只能回放用户抓包 body，且每个兑换每天仅能抓一次，维护成本远高于收益。
  - 移除 `xinyue_app` 活动、`app_cipher.py` 密文整理工具与 `xyapp-import` CLI 命令。
  - 移除账号页「心悦密文」导入弹窗与 `services.import_cipher()`；历史存入的 `xyapp_body_*` 凭证不再被读取，可在账号页手动删除。
  - 荣耀镖局不受影响——它走 WPE 明文接口，本就不需要密文。

## [0.37.1] - 2026-12-07

### 修复

- **工作台卡片「运行」也会聚焦执行日志**：此前只有顶部「开始」会自动滚动到日志区；卡片运行走 `asyncio.create_task` 后台任务，缺少客户端上下文导致 `ui.run_javascript` 静默失败。改为在按钮上叠加浏览器端 `js_handler` 直接滚动，两个入口行为一致。

## [0.37.0] - 2026-12-07

### 新增

- **荣耀镖局活动（`xinyue_escort`）**：澄清「镖局需要抓包密文」的误解——它走心悦 WPE 明文接口，只需心悦票据 + 道聚城绑定角色，与心悦 app 的 native 加密 body 是两条链路，adb/WebView 抓包对密文无效。
  - 照搬旧版流程：维护检测 → 组队（可选）→ 三档运镖（131323/131322/131305）→ 队伍幸运加成（131432）→ 抽奖（131324，次数查 131051）→ 自己/队友任务状态查询。
  - 已领取/未组队/维护等分支区分 success、skipped、failed；组队查询与抽奖带频率控制。
  - 组队三种模式：`off`（默认仅个人）、`manual`（用 `xy_team_code` 手动互组，纯官方接口）、`auto`（旧版作者的第三方匹配服务，默认关闭，带两周满勤门槛）。
  - 活动设置页新增「镖局设置」弹窗配置组队模式、队伍 ID 与第三方服务地址。
- 新增 15 项回归测试（322 项全绿）。

## [0.36.2] - 2026-12-07

### Fixed
- **开始执行后看不到日志**：点「开始」自动把执行日志平滑滚动到视野内；后台任务无客户端上下文时静默跳过，不影响执行。
- **展开归档撑高正常卡片**：归档折叠区原先嵌在活动网格内，展开时同一行卡片被拉高。现在归档区独立渲染在网格外，展开前后正常卡片高度不变（实测 175px → 175px）。
- **全选会执行过期/归档活动**：全选只切换可运行活动的勾选框，批量执行的 code 列表也按可运行集合过滤；归档活动即便被脚本置真也不会进入执行。新增纯函数 `selectable_checked()` 与回归测试。
- 全套 **307 passed**，ruff / mypy 全绿；浏览器实测全选后归档 0/3 勾选、正常 9/9 勾选。

## [0.36.1] - 2026-12-07

### Fixed
- **工作台操作栏位置**：「全选 / 全不选 / 开始 / 终止」从卡片下方移到页面顶部独立操作栏；活动卡片缩小（网格 340→250px、padding 与字号同步收紧），一屏可看更多活动。
- **齿轮跳转不选中活动**：点工作台卡片齿轮现在带上活动 code，活动设置页自动选中对应项，不再停在默认活动。
- **固定活动无法设置**：活动设置页左侧原先只列 `definitions/*.json`（脚本活动），Python 适配器实现的固定活动（编年史、签到、心悦、小酱油、余额等）完全缺席。现在统一列出全部活动并标注来源；固定活动隐藏 JSON 编辑/调试区，但保留专属参数（编年史设置可用）。
- 新增 3 项回归测试（全部活动入列、来源标注、齿轮跳转预填），全套 **306 passed**，ruff / mypy 全绿。

## [0.36.0] - 2026-12-07

### Added
- **Web UI 重构为四页结构**：工作台（看板+执行合并）、账号、活动设置（活动专属参数+定义编辑）、运行记录。顶部新增全局账号选择器与登录态就绪度提示，切换账号后四页统一刷新。
- **按账号记忆活动勾选**：勾选结果落到数据库凭证，下次进入工作台自动恢复，不必每次重新全选。
- 新增 `src/app/ui/state.py`（全局账号状态与订阅）与 `src/app/ui/chronicle_settings.py`（编年史设置弹窗复用）。

### Fixed
- **账号切换后顶部就绪度不刷新**：NiceGUI `select` 回传的字符串 key 未被 `selected_account_id()` 识别，导致一直回退到第一个账号。现统一转 int 校验，并新增 7 项回归测试。
- **助手设置散落在账号卡片中**：编年史等专属参数改到「活动设置」页统一入口；账号页原始 key 收进高级凭证折叠区。
- **编年史设置弹窗打开慢**：抽离公共弹窗组件并改为先打开占位、后台加载列表，不再阻塞界面。
- 文档同步：`README.md`、`docs/web-ui.md` 改为四页结构描述；`.gitignore` 排除 `.workbuddy/` 与 `.nicegui/`。
- 全套 **303 passed**，ruff / mypy（strict，72 个源文件）全绿。

## [0.35.6] - 2026-12-07

### Fixed
- **兑换失败场景全部静默**：原代码对碎片不足、等级不够、已兑完、道具下架、兑换接口失败、单次上限截断等情况一律 `continue`/`break`，运行记录只显示"兑换道具 0 次"，无法排查。现在逐项写明原因（如"高价道具 碎片不足（余额 25，需 100/次）""高等级道具 等级不足（当前 LV5，需 LV20）""已兑完道具 已达上限 2/2"），并补齐未配置清单、余额查询失败、配置格式错误等提示。
- **"查询兑换列表"步骤只有 running 没有终态**：补上 success/skipped 状态，UI 执行记录不再卡在"运行中"。
- 新增 3 项回归测试覆盖上述失败场景，全套 **296 passed**，ruff / mypy 全绿。

## [0.35.5] - 2026-12-07

### Fixed
- **编年史兑换余额判定错误**：进一步抓包确认 `list/exchange` 顶层只有 `exp`（累计经验，等于 `getUserActivityTopInfo` 的 `totalExp`=608），**没有** `point`；可消费碎片余额实际是 `getUserActivityTopInfo().point`（实测 144）。兑换段原从 `list/exchange` 读 `point` 恒为 0，导致余额永远判为不足、道具全部跳过。现改为按旧版脚本同款从 `getUserActivityTopInfo().point` 读取（抽奖段本来就是这么读的，保持不变）；若误用 `exp` 则会高估约 3 倍并狂兑，已加回归测试守住。
- 新增 1 项回归测试（余额不足时不得用顶层 exp 当余额狂兑），全套 **293 passed**，ruff / mypy 全绿。

## [0.35.4] - 2026-12-07

### Fixed
- **编年史兑换列表读取为空**：真实 `list/exchange` 响应把 `gifts`/`level`/`point` 放在顶层（与 `list/basic` 同款坑），旧代码只读 `data.gifts`，导致设置弹窗显示 0 项、活动执行也找不到兑换项。新增 `_exchange_payload()` 兼容顶层/嵌套两种结构，UI 读取与活动兑换段统一使用；实测账号 1 从 0 项恢复到 10 项。
- **编年史设置弹窗打开慢**：原来在 async 函数里 `await` 网络请求完成后才 `dlg.open()`，窗口迟迟不出现。现在同步构建完整弹窗并立即打开，列表区显示转圈占位，再用 `ui.timer(0, ..., once=True)` 在后台加载并填充，不阻塞界面。
- 新增 2 项回归测试（顶层 gifts 解析 / 活动兑换读取顶层 gifts），全套 **292 passed**，ruff / mypy 全绿。

## [0.35.3] - 2026-12-07

### Fixed
- **论坛二维码扫不到**：v0.35.0 把论坛登录窗口缩到 560×680 后，400×400 的 ptlogin 二维码 iframe 位于 x=399，右半边被裁掉 239px。现在论坛/心悦登录恢复 1440×960 大视口，并新增 `reveal_login_frame()`：检测到二维码 iframe 超出视口时放大窗口、用 JS 直接把它 fixed 到正中央（实测中心从 (599,359) 移到 (720,480)，与大窗口中心重合）。`scrollIntoView` 对 fixed 定位的 iframe 无效，已弃用。
- **心悦扫码浏览器报错/空白**：v0.35.0 把心悦活动页也改成了 560×680 小窗口（与道聚城纯登录页不同，它是完整活动页），恢复大视口并加二维码居中兜底。注：本地直连被腾讯 567 安全策略拦截，无法复现验证，请用户实测确认。
- 新增 2 项回归测试（裁切时放大居中 / 完整可见时不动作），全套 **290 passed**，ruff / mypy 全绿。

## [0.35.2] - 2026-12-07

### Fixed
- **文档与代码对齐**：CLI 命令表补上 `helper-cdp-import`；活动清单补上 `djc_balance` 并标注 `dnf_lucky_coin` 已禁用；修正不可用活动数为 3 个；mypy 源文件数 65 → 70；配置表补充 `DNF_APP_NAME`/`DNF_IN_DOCKER` 并修正数据库默认路径表述。

## [0.35.1] - 2026-12-07

### Changed
- **README 瘦身**：从 665 行精简到约 100 行，只保留快速介绍、安装、五分钟上手、Web UI 启动、开发命令与文档索引。
- **详细文档拆分**：原 README 内容迁移到 `docs/web-ui.md`、`cli-reference.md`、`credentials.md`、`configuration.md`、`architecture.md`、`faq.md`；交叉链接已修正，内容无遗漏。顺带修正 README 中的测试数量（213 → 288）。

## [0.35.0] - 2026-12-07

### Added
- **持久化浏览器登录态**：所有登录页（QQ 扫码/道聚城/论坛/心悦/账密）改用固定 profile `~/.dnf-helper/browser-profile`，登录态跨运行保留。首次扫码/账密成功后，QQ ptlogin 会显示已登录头像，后续可直接点头像登录，不必每次扫码。登录 cookie 保存在本机该目录（类似浏览器记住登录）。

### Changed
- 论坛、心悦登录窗口从 1440×960 改为 560×680 小窗口，与 QQ 扫码/道聚城一致；轮询期间检测到滑动验证码会自动放大到 1440×960 并滚动到可视区域。

## [0.34.7] - 2026-12-07

### Fixed
- **道聚城头像登录点不动**：`focus_login_frame` 之前用 `position:fixed` + `transform` 挪动 `.loginframe`，导致点击坐标与 iframe 事件坐标错位——头像列表明明存在（实测 `#qlogin_list` count=1）却点不动。改为只滚动 iframe 进视口、隐藏其他元素，不修改 iframe 定位。

## [0.34.6] - 2026-12-07

### Fixed
- **QQ 扫码窗口过大**：扫码 style=34 登录框改用 560×680 小窗口，不再是 1440×960 大浏览器。
- **道聚城点头像后卡在「QQ正在登录中…」**：回退"直接打开 OAuth 顶层页"的做法——实验确认 OAuth 回调依赖商城父页面处理 postMessage，顶层打开会卡住。改回商城首页点登录按钮弹 iframe，并用 JS 隐藏 `.loginframe` 之外的元素（保留父页面 DOM），视觉上只显示登录框且不破坏回调流程。

## [0.34.5] - 2026-12-07

### Changed
- **道聚城登录窗口缩小**：OAuth 授权页改用 560×680 小窗口（其他登录保持 1440×960 以支持验证码），不再打开大浏览器窗口展示整页；检测到滑动验证码时会自动放大窗口。

## [0.34.4] - 2026-12-07

### Fixed
- **道聚城登录改为 OAuth 授权页直开**：`qc-login` 之前打开商城首页再点 `#unlogin > a`，用户看到整页商城且点击经常不生效。抓 iframe 结构确认登录框本质是 `graph.qq.com/oauth2.0/authorize?client_id=1101958653&redirect_uri=daoju.qq.com/connect/qc_redirect.html`，现在直接打开这个 URL——页面只有「QQ帐号安全登录 + 道聚城授权」登录框，无商城整页、无需点击入口。已验证页面结构正确。

## [0.34.3] - 2026-12-07

### Fixed
- **道聚城登录框自动弹出**：`qc-login` 之前只做一次 `#unlogin a` 点击且静默吞掉异常，页面异步加载没完成时点空，用户看到整页商城且需手动点登录。现在对齐原项目节奏：先等 `#unlogin` 可见、静置 3 秒，再点 `#unlogin > a`，并确认 `.loginframe` 弹出；失败时明确提示手动登录，不再静默。

## [0.34.2] - 2026-12-07

### Fixed
- **扫码登录改为小窗口**：ptlogin URL 从 `style=20`（整页）改为 `style=34`（限定大小-格式美化），与原项目同款小登录框，不再整页扫码。
- **验证码显示不全**：所有 Playwright 登录页统一设置 1440×960 viewport，并在账密提交后检测 `#tcaptcha_iframe_dy`（含嵌套 iframe），自动滚动到可视区域居中，避免滑动验证码被裁切导致无法完成验证。

### Docs
- 实验确认「一次 QQ 扫码同时建立 QQ 域与道聚城登录态」不可行：QQ 扫码拿 skey 后，跳道聚城仍需单独扫码/授权才能下发 openid/access_token。两套登录态保持独立。

## [0.34.1] - 2026-12-07

### Fixed
- **太初之路累计抽奖奖励参数错误**：flow 646571 之前传 `index=1/2/...`，服务端报 `缺少必填参数: sLevelKey [iRet=1000]`。读活动页 JS（`js/tgodp.js` 的 `ltyGift`）确认真实参数是 `sLevelKey=String(ltyRequire[index])`，即门槛次数 `3/6/9/12/16/20/24/28`。已修正 8 档参数，实测「累计抽奖奖励 1（3 次）」从失败变为完成。
- **执行日志父节点重复长文**：有子步骤时父节点只显示「｜」前的简短结论（如"编年史处理完成"），详情只在子步骤里展示；无子步骤的活动保留完整说明。

## [0.34.0] - 2026-12-07

### Fixed
- **签到礼物自动领取打通**：之前调用 yoyo `signcumulativereward` 返回成功但 `giftStatus` 不变。读 H5 bundle 确认真实路径是 peak `/peak/send/sign`，参数由 `sendGifts(type=3)` 构造：`sLbcode`（礼物 code）、`serverName`/`roleName`（来自当前角色）、`exNum=1`、`date=YYYY-MM-DD`（礼物 `sDays` 转格式）。不再依赖抓包/逆向。
  - 实测接口行为：日期格式错 → `date format err`；未来日期 → `date gt now`；已领 → `200007 已经领取过了`，证明参数正确。
  - 代码跳过未来日期礼物，`code in (0, 200, 200007)` 视为成功，兼容已领状态与本地 `giftStatus` 滞后。

## [0.33.3] - 2026-12-07

### Fixed
- **CDP 抓取不再误连系统浏览器**：`browser_webview_devtools_remote_<pid>` 里的 PID 属于 `com.android.browser`，之前被误当成助手 WebView。现在先按 PID 校验进程归属 `com.tencent.gamehelper.dnf`，只接受助手自己的调试 socket；检测不到时 1 秒内快速失败并提示改用分享链接导入，不再等 120 秒。release 版助手通常不开 WebView 调试，README/UI/CLI 已将分享链接导入设为主路径，CDP 降级为实验性备用。

## [0.33.2] - 2026-12-07

### Fixed
- **adb 查找不再依赖 PATH**：`helper-cdp-import` 在交互式终端里报「未找到 adb（PATH 里没有）」，即使 `~/Library/Android/sdk/platform-tools/adb` 存在。现在按 PATH → `ANDROID_HOME`/`ANDROID_SDK_ROOT` → 各平台默认 SDK 路径自动查找，并新增 `--adb /绝对路径/adb` 显式指定。实测精简 PATH 环境仍能正常找到 adb 并列出 WebView 页面。

## [0.33.1] - 2026-12-07

### Fixed
- **助手 CDP 抓取的 adb 诊断**：`helper-cdp-import` 之前在 adb 状态变化时只报笼统的「没有已授权的 adb 设备」。现在错误信息带 adb 路径、`adb devices` 原始输出和授权提示；轮询期间动态重发现 WebView 调试 socket（避免页面重建后映射失效），超时时列出实际看到的页面标题/URL，便于判断该打开哪个页面。实测：当前手机停在 `dnf.txmmp.cn` 时能准确提示而非误报设备离线。

### Docs
- 调研确认助手三件套（`userId`/`token`/`uniqueRoleId`）是 App 私域票据：H5 bundle 只消费 URL 里的票据，没有网页端 login/oauth/扫码换票接口；直接用 QQ 登录态访问 `dzhu.qq.com/fe/dnf/calculation4.0/` 不会注入票据。扫码/账密只能拿 QQ 域 skey/openid/access_token，换不到三件套。ADB/WebView 抓取与分享链接导入仍是目前唯二可行的自动获取路径。

## [0.33.0] - 2026-12-07

### Added
- **助手凭证手机自动抓取**：新增 `helper-cdp-import` 命令与 Web UI「手机自动抓取」入口。通过 adb + Android WebView DevTools 协议读取助手 App 里编年史 H5 页面的完整 URL，自动解析 `userId`/`token`/`uniqueRoleId` 并写入凭证，同时校验 URL 中的 QQ 与目标账号一致，防止多账号串号。无需手动复制链接、无需抓包、无需 root/Hook；旧分享链接导入保留为备用方式。

## [0.32.11] - 2026-12-07

### Fixed
- **等级奖励真正领到手**：0.32.10 修好 401 后仍领不到奖励，真实凭证排查发现两个独立问题：
  1. `list/basic` 的 `basic1List`/`basic2List` 在响应**顶层**而非 `data` 字段里，代码从 `data` 取导致拿到 0 项、从未发起领取；
  2. 旧版 peak 模板的空参数（`isLock`/`iCard`/`iNum`/`exNum`/`appid`/`date_chronicle_sign_in` 等）会让 `send/basic` 返回 `code=51 请升级APP到最新版本后再尝试`。
  改为兼容顶层/`data` 两种响应结构，并按 H5 同款只带 yvOp 公共参数 + appidTask + 业务参数。实测一次运行领取 27 份等级奖励，账号显示的 32 份未领取全部清空。

## [0.32.10] - 2026-12-07

### Fixed
- **peak 接口 401 根因修复**：等级奖励的 `list/basic` 一直返回 401 `api sig verification failed`。用真实凭证复现确认：GET 签名被 `make_signature` 提前 `quote_plus`，再由 requests 对 params 编码一次，导致 `sig` 里的 `+`/`/`/`=` 被二次编码成 `%2B`/`%2F`/`%3D`。改为 GET/POST 都返回原始 base64，由 requests 编码一次。实测 `list/basic` 从 401 恢复为 200。同时新增回归测试防止签名再次被提前编码。

## [0.32.9] - 2026-12-07

### Added
- **领取日志增强**：`领取任务经验` 步骤现在列出：①助手签到状态（今日是否签到、礼物是否领取）；②任务列表明细（每个任务的 ID/名称/初始状态/type/领取经验，逐行展示）；③领取汇总（哪几个任务领到了多少经验）。便于排查"UI 显示领取但脚本跳过"类问题。

## [0.32.8] - 2026-12-07

### Fixed
- **领取判断不再依赖 mStatus**：用户实测"查看地区排行榜"点领取后经验 21→33（+12），但 `getUserTaskList` 的 mStatus 仍是 1，说明接口状态与实际可领状态有缓存/延迟。改为对所有任务都尝试 `doactionincrexp(actionId)`，以返回的 `data>0` 作为真实领取成功的判据（已领过返回 data=0，无害）。这修复了排行榜等任务" UI 显示领取但脚本跳过"的问题。

## [0.32.7] - 2026-12-07

### Fixed
- **任务经验领取失败修复**：实测发现点亮后服务端状态同步有延迟，立刻刷新会拿到旧状态（mStatus=0）导致不领取；现在点亮后等 1 秒再刷新。另外 `doactionincrexp` 只传 `actionId` 就能领到经验（实测返回 data=562），多传 `accType`/`accessToken` 会干扰判定，已去掉。

## [0.32.6] - 2026-12-07

### Added
- **地区排行榜任务点亮**：真机抓包发现点"【周】查看地区排行榜"的"去完成"会请求 `POST api.dnfhelper.qq.com/near/getlbsranklist`（code=0, type=1, myCode=0）。已在 `DnfHelperApi` 增加 `lbs_ranklist()` 并接入浏览点亮流程，覆盖排行榜类任务。

## [0.32.5] - 2026-12-07

### Added
- **浏览/圈子类任务自动点亮**：通过真机 logcat 抓包发现，这类 `taskType=1` 任务不是靠 actionreport，而是靠服务端把"助手主站业务访问行为"关联到任务：
  - `043 浏览内容` → `POST api.dnfhelper.qq.com/report/reportexposure`（mode=info_click/exposure，infoIds=内容ID）
  - `045 圈子详情` → `POST /moment/detail`（momentId=动态ID）
- 新增 `app/http/dnfhelper_api.py`：封装助手主站明文接口（无 HMAC 签名，仅需 `Gh-Header` 标识），从 `moment/hottopiclist` 动态获取 momentId/iInfoId，模拟浏览点亮任务。
- 实测验证：手动点 043/045 后 mStatus 从 0→2；重放 reportexposure/moment/detail 明文请求返回 `result:0`。008 用 actionreport 实测也能点亮（0→2）。

### Fixed
- 之前误判"浏览类任务只能靠 auto.js 完成"——实际用户直觉正确，就是靠 HTTP 访问动作判定。现在浏览/圈子类任务可纯 HTTP 完成，只剩刷图/登录游戏需游戏内完成。

## [0.32.4-fix5] - 2026-12-07

### Fixed
- **签到动作补全**：H5 领签到礼物前，若当天未签到会先点签到任务（001）走 `doactionincrexp` 完成签到，再领礼物。之前脚本直接领礼物跳过了签到动作，导致未签到日领不到礼物、任务不点亮。现在按 H5 同款流程先签到再领。

## [0.32.4-fix4] - 2026-12-07

### Fixed
- **任务完成判定修正**：抓真实任务列表确认 H5 规则：只有 `taskType=2 && mStatus=0` 的任务点"去完成"才调 `actionreport`（`008` 例外），`taskType=1` 的浏览/排行榜/游戏内任务靠真实打开页面点亮，之前误对全部任务上报导致"上报成功但一个没完成"。现在按 H5 规则上报，并明确列出需打开 App 页面（可 auto.js）和需游戏内完成的任务 ID。领取经验只对 `mStatus=2` 的真实可领任务调用。

## [0.32.4-fix3] - 2026-12-07

### Fixed
- **编年史 401 真正根因（脏凭证）**：用真实凭证拦截实际请求逐字段比对，定位三个签名参数错误：`userId` 混入了空格（`4 43716527`）、`uin` 带前导 0（`0903467977`，H5 用 `903467977`）、`uniqueRoleId` 误用了道聚城 roleId（`48100914`，应为助手链接的 `1644324338`）。已统一清洗并修正字段来源，实测请求参数与有效样本逐字段一致，接口返回 200。
- peak GET 401 不再抛异常打断活动，改为显示"跳过"。

## [0.32.4] - 2026-12-07

### Fixed
- **编年史 401 根因修复**：用真实凭证复现请求确认，服务端返回 `api sig verification failed` 401 的唯一原因是签名参数集里多了 `cGameId`/`cCurrentGameId`/`cClientVersionCode`/`getNavUaStr` 等字段。已移除这些错误注入，yoyo POST 只用 yvOp 公共参数签名（实测返回 200）。同时保留 `Clsq-Verify: base64(token;uin;userId)` 请求头以贴近 H5（实测非必需但无害）。

### Added
- **任务按钮自动点击**：按 H5 的"去完成 → 刷新列表 → 领经验"流程，模拟点击签到/分享/地区排行榜/浏览内容/圈子详情页等交互任务（`actionreport`），随后 `doactionincrexp` 领取经验。刷图 3 次同样会点击上报，但经验能否领取由服务端判定；游戏内未完成时透传服务端"任务未完成"提示。

### Tests
- 新增 `Clsq-Verify` 头、POST 注入参数、"去完成"全量上报例外规则、"任务未完成"提示透传测试；全套 **263 passed**，ruff / mypy 全绿。

## [0.32.3] - 2026-12-06

### Fixed
- **编年史兑换列表 401**：`list/exchange`/`send/exchange`、`list/basic`/`send/basic`、`send/lottery` 改回原工程的 peak GET 签名链路（`/peak/{api}`，`code=200` 视为成功）；yoyo POST 只保留签到、任务经验、QQ 绑定与搭档绑定接口。设置弹窗读取兑换列表不再返回 401。

### Tests
- 新增 peak GET 读取回归测试；全套 **261 passed**，ruff / mypy 全绿。

## [0.32.2] - 2026-12-06

### Changed
- **编年史兑换清单改为多选列表**：「编年史设置」弹窗会调用 `list/exchange` 拉取当前可兑换道具，逐项显示名称、消耗碎片、剩余次数与等级要求；勾选并设次数即可，保存顺序按列表从上到下（优先级从高到低），不再要求手写 JSON。读取失败时给出提示，其他设置仍可保存。

### Tests
- 全套 **260 passed**，ruff / mypy 全绿。

## [0.32.1] - 2026-12-06

### Added
- **编年史设置 UI 入口**：账号凭证页「通用凭证」区新增「编年史设置」弹窗，可直接配置固定搭档 userId/昵称、兑换清单 JSON 与碎片抽奖开关；保存时校验 JSON 格式并写入/清除对应凭证，无需手记 credential key。

### Tests
- 全套 **260 passed**，ruff / mypy 全绿。

## [0.32.0] - 2026-12-06

### Added
- **编年史扩展能力**：在原有签到礼物、任务经验、累计签到奖励基础上，新增等级奖励领取（`list/basic` + `send/basic`）、按配置兑换道具（`list/exchange` + `send/exchange`）、碎片抽奖（`send/lottery`）、编年史与 QQ 自动绑定/查询（`getcheatguardbinding` + `bindcheatguard`）、固定搭档绑定（`bindUserPartner`）。
- 新增可选凭证：`helper_partner_userId` / `helper_partner_name`（固定搭档）、`helper_exchange_items`（JSON 兑换清单）、`helper_lottery`（`1`/`true` 开启抽奖）。
- 编年史活动补齐步骤级进度显示，每个阶段都能在日志里看到完成/跳过状态。

### Changed
- **任务上报白名单**：只对 `047/008/049` 三个已确认有效的周任务调用 `actionreport`；其余任务只尝试领取经验，不再发无效上报。

### Tests
- 新增 4 项编年史回归测试；全套 **260 passed**，ruff / mypy 全绿。

## [0.31.1] - 2026-12-06

### Changed
- **Web UI「登录态验证」支持自动重登**：账号凭证页点「验证」后，若 `skey` 明确失效且该账号为 `auto_login` 并已保存密码，会自动账密重登一次并重新验证，不再只给提示。其他登录方式（`qr_login` / `by_hand`）仍保持只读探测，展示重登引导。CLI `verify` 行为不变，仍是纯只读探测。
- 手动「一键重登」后的复验不再重复触发自动重登，避免循环。

### Tests
- 新增 2 项自动重登时机测试；全套 **259 passed**，ruff / mypy 全绿。

## [0.31.0] - 2026-12-06

### Changed
- **活动看板与执行控制按方案 A 分工**：看板保留状态、启用开关与统计，卡片按钮改为「跳转并立即执行」；执行控制页改为统一执行入口，活动列表用紧凑勾选行（名称 + 最近结果徽章），不再重复看板的大卡片信息。
- 抽出共用 `ActivityPicker` 组件：两页共用账号选择、可用活动聚合、默认勾选与全选/全不选逻辑，避免重复实现。
- 看板点执行后自动切到执行页并直接开始，不再需要二次点击「开始执行」。

### Tests
- 全套 **257 passed**，ruff / mypy 全绿。

## [0.30.2] - 2026-12-06

### Fixed
- **日志重复**：内置 Python 活动没有细粒度步骤时，结束后不再额外打印「执行完成」汇总行（任务标题已包含结果），避免同一内容出现两次；执行中仍保留步骤占位。
- **心悦特权专区状态细分**：`131143` 同时用于维护检测与返利领取，「暂无可领取的返利」属于正常跳过，不再报「维护检测异常」；「本周/本月已经取过一次」按已领取跳过，不再标记为失败。

### Tests
- 新增 2 项回归测试；全套 **257 passed**，ruff / mypy 全绿。

## [0.30.1] - 2026-12-06

### Fixed
- **心悦特权专区等级与领取判定**：`131053` 返回的 `value` 是 xytype（3=心悦VIP1…7=心悦VIP5，10=特邀会员），此前误按 0/1/2-3 分档，导致显示的 VIP 等级不对、周/月礼包可能选错 flow。现在按原工程 `dao.XinYueInfo` 对齐映射并显示中文等级名。
- **领取不再误报成功**：WPE 外层 `ret=0` 不代表业务成功（维护/频繁/失败常藏在 `msg` 与 `data.ret`）。现在检查内外层状态，失败明确记「未领取成功」或「已领取过，跳过」，不再出现实际没领到却显示「已领取」。同时为心悦特权专区补上步骤级进度显示。

### Tests
- 新增 4 项心悦 WPE 回归测试（等级分档、特邀会员、内层失败、维护提示）；全套 **255 passed**，ruff / mypy 全绿。

## [0.30.0] - 2026-12-06

### Added
- **执行日志结构化**：任务一开始就上报「正在执行」，不再等跑完才看到；每个任务在日志里展开为步骤列表，实时显示 ⏳ 进行中 / ✅ 完成 / ⏭ 跳过 / ❌ 失败，循环步骤合并为一行避免刷屏。内置 Python 活动没有 JSON 步骤时补一行汇总。批次结束时先消费完剩余事件再输出「✔ 执行完成」，修正完成日志抢在最后一条任务日志之前的问题。

### Tests
- 新增步骤进度回调的引擎级测试与批量事件顺序测试；全套 **251 passed**，ruff / mypy 全绿。

## [0.29.3] - 2026-12-06

### Fixed
- **其他活动同类软跳过缺口**：系统排查全部活动定义后，补齐井盖杯「登录游戏【每日任务】」「【二期】排名奖励」、回流引导秘籍「记录浏览」「领取奖励」、土罐幸运金币「领登录任务奖励」「领分享任务奖励」的 `on_error`。这些步骤此前遇到 `参与条件尚未达成` 会中断整个活动，现在改为记友好 detail 并继续后续步骤。内置 Python 活动已逐项核对，未发现同类遗漏。

### Tests
- 新增井盖杯登录任务运行时回归测试，以及配置级审计测试（防止前置步骤漏配软跳过）；全套 **250 passed**，ruff / mypy 全绿。

## [0.29.2] - 2026-12-06

### Fixed
- **DNF通关太初之路日志过早中断**：`dnf_luodiye.json` 的「每日活跃好礼领取」与「记录浏览指定页面」两步在服务端返回 `参与条件尚未达成 [iRet=2003]` 时按失败处理，导致后续补签、抽奖与累计奖励全部不执行，日志只留下前几步 detail。现在为这两步补充 `on_error` 软跳过规则，记录明确提示后继续执行后续步骤。

### Tests
- 新增两条回归测试；全套 **248 passed**，ruff / mypy 全绿。

## [0.29.1] - 2026-12-06

### Changed
- **docs 目录只保留用户文档**：「活动配置文档」「编辑器使用教程」「定时执行指南」及其截图继续留在 `docs/`；应用宝自动化评估、新旧两版全量对比、道聚城扩展迁移核对、v0.4.1 专项说明等开发级文档移到 `.codebuddy/dev-docs/`（已 gitignore，仅本地保留供开发参考）。README 与 CHANGELOG 中对应链接同步移除。

## [0.29.0] - 2026-12-06

### Added
- **执行控制页隐藏已禁用的活动**：已手动禁用、标记不可用或时间窗全部结束的活动不再出现在执行勾选列表，避免误选后白跑；无可活动账号时给出空状态提示。

### Fixed
- **账号凭证页账密登录入口重复**：移除 QQ／道聚城 QC／心悦分组中的三个「账密登录」按钮，改为「通用凭证」区唯一入口，弹窗内选择登录目标（QQ／道聚城 QC／心悦）；一次性登录与「登录方式」中的自动重登密码设置明确区分。

### Docs
- README 同步更新账号凭证页功能表、一次性账密登录入口说明及自动重登描述。

### Tests
- 全套 **246 passed**，ruff / mypy 全绿。

## [0.28.0] - 2026-12-06

### Added
- **登录方式选择（对齐原工程 `login_mode`）**：按账号配置 `qr_login`（默认，扫码重登）/ `auto_login`（账密自动重登）/ `by_hand`（手动）。Web UI 账号凭证页「登录方式」按钮可设置与删除密码；CLI 新增 `login-mode --account --mode --password --clear-password`。
- **`auto_login` 自动重登**：执行前预检到 skey 失效时，用加密保存的 QQ 密码自动账密重登一次再验证；UI「一键重登」也按方式走账密或扫码。密码经 `DNF_SECRET_KEY` 加密存储，不出现在凭证列表/日志。

### Docs
- README 新增「登录方式选择」表格、CLI 示例与**保存密码的利弊**：利（无人值守、批量执行不中断）vs 弊（本机可解密、换密钥需重录、滑块仍需人工、容器不可用）。

### Tests
- 新增登录方式读写、密码加密不展示、自动重登前置条件等测试；全套 **246 passed**，ruff / mypy 全绿。

## [0.27.0] - 2026-12-06

### Added
- **skey 失效一键扫码重登**：Web UI「登录态验证」发现失效后显示「一键扫码重登」按钮，扫码后自动写回该账号并重新验证；CLI 对应 `qr-login --account <账号ID>`（原 `--name` 仍可用）。容器内复用现有二维码投屏，等价于原工程 `djc_helper` 的 `update_skey_qr_login`，但不保存密码。

### Fixed
- **skey 探测桩切到原工程的长期 IDE 活动**：`iActivityId=3_Rsi2sk` / `iFlowId=414203` / 预置 `sIdeToken=HL2qNl`（原工程注释预计 2029-03-31 结束），实测过期 skey 返回明确的 `ret=101`；替代原业务 amesvr flow `321961`（过期时可能返回 `88888` 无法判定）。探测桩自身结束/维护（300/301/302）归为「无法判定」而非失效。

### Tests
- 新增长期 IDE 探测桩参数与探针调用测试；全套 **242 passed**，ruff / mypy 全绿。

## [0.26.0] - 2026-12-04

### Fixed
- **账密登录无法使用**：Web UI 的 `do_login` 改为 `async` + `run.io_bound`，不再阻塞 NiceGUI 事件循环、不再与 Playwright sync API 冲突；Docker 容器无图形界面时自动禁用账密按钮并提示改用扫码投屏。
- **每天登录态失效**：道聚城域 `skey` 单独存为 `djc_skey` / `djc_p_skey`，`qc-login` 不再覆盖 QQ(dnf.qq.com) 域 `skey`，两套票据互不顶替；`p_tk` 派生（签到/余额/角色绑定/QC 验证）统一优先用道域 `skey`，老数据自动回退。
- **登录态探测有副作用**：移除 `verify` 里的 `app.login.user.first` 登录事件调用（可能改变服务端会话且 `Set-Cookie` 不落库），改为纯只读探测（余额查询 + AMS flow）。

### Notes
- 未实现 access_token 静默续期：道聚城 QC 登录不走标准 QQ OAuth 换票，且未保存 client_secret；过期后仍需重新扫码/`qc-login`，工具不保存密码、不自动重登。

### Tests
- 新增分域 skey 存储与老数据回退、探测无副作用、探测用道域 skey 派生 p_tk 等回归测试；全套 **241 passed**，ruff / mypy 全绿。

## [0.25.2] - 2026-12-03

### Added
- **活动配置新增 `disabled` 字段**：编辑器基础信息区提供「禁用此活动」开关，与 `unavailable_reason` 任一生效即注册为不可用（执行前拦截）。
- **看板归档折叠区**：不可用/手动禁用/时间窗全部结束的活动归入下方「已归档 / 不可用活动」折叠区，卡片灰化、启用与执行按钮禁用；到期归档纯 UI 展示，不修改 JSON，更新时间窗后自动恢复。
- **编辑器定义列表禁用收纳区**：`disabled=true` 或 `unavailable_reason` 非空的活动定义灰化后收进左侧「📦 禁用收纳」折叠区，展开仍可编辑，取消禁用后自动回到主列表。

### Fixed
- 编辑器「禁用此活动」开关与 `unavailable_reason` 语义统一：开关初始值任一禁用字段生效即为开；关闭开关时同时清空 `disabled` 与 `unavailable_reason`，填写不可用原因时自动同步开关状态。

### Tests
- 新增 disabled 注册生效、归档判定（禁用/不可用/到期/未到期）、定义列表禁用字段读取等回归测试；全套 **237 passed**，ruff / mypy 全绿。

## [0.25.1] - 2026-12-03

### Added
- 账号页新增「道聚城绑定角色」卡片：点击「查询绑定角色」展示当前账号绑定的 DNF 角色、角色 ID 与查询诊断详情，便于定位活动角色绑定问题。

### Fixed
- 道聚城角色列表查询（`app.role.bind_list`）迁移到新版 IGW URL/签名格式：64 位设备号、毫秒 `djcRequestId`、`p_tk`、`make_djc_sign_v2`，修复活动执行时误判「道聚城未绑定 DNF 角色」。
- 活动页 `desc()` 未提供 `bind_area` 模板时（如活动页改版），改为继续检查道聚城绑定角色；查到则放行活动，不再直接跳过。
- 井盖杯决斗场（`dnf_jinggai_pk_gift`）官方活动页已下线（活动 ID `85_1WsfV3` 失效、页面 404），标记 `unavailable_reason`：看板显示不可用、执行前拦截，避免每天刷失败记录。

### Tests
- 新增 UI 绑定角色查询、活动页无绑定模板时角色存在/不存在、井盖杯不可用注册等回归测试；全套 **234 passed**，ruff / mypy 全绿。

## [0.25.0] - 2026-12-03

### Fixed
- **道聚城每日签到恢复可用**：通过反编译 v5.0.7.38 APK 确认 `sDjcSign` 明文拼接规则
  （`账号标识 + "+" + sDeviceID + "+" + 毫秒时间戳 + "+" + appVersion`），
  修复根因——此前误把微秒时间戳（仅 `djcRequestId` 用）传给了签名，导致服务端验签失败返回「访问人数过多」。
- 签到链路从旧 AMS `amesvr` flow 迁移到新版 IGW `app.sign.query/checkin/receive/record`；
  客户端参数更新为 `appVersion=5007038` / `sVersionName=v5.0.7.38` / `osVersion=Android-34`，
  设备号改为 64 位 hex，URL 新增 `p_tk`（由道域 skey 派生）。
- 重复领取的幂等响应（`获取每日签到礼包单版本new异常`）视为已领取成功，不再报错。
- 查询签到记录（`app.sign.record`）作为诊断步骤，返回「非法请求」时只记录详情，不影响签到主流程。
- 登录态验证（`app.bean.balance` / `app.login.user.first`）与余额查询同步切换到新版签名与 URL 格式。
- `qc-login` / `qc-import` / Web UI 对应入口现在保存道域 `skey`/`p_skey`（用于派生 `p_tk`）；
  旧 32 位设备号自动迁移为 64 位。
- Proxyman 等抓包工具的系统代理会导致 Python HTTPS 证书校验失败（`self-signed certificate in certificate chain`），
  验证前需关闭系统代理或配置 `REQUESTS_CA_BUNDLE` 信任抓包 CA。

### Tests
- 新版签到四步流程、时间戳单位、重复领取幂等、记录查询软失败等回归测试；全套 **230 passed**，ruff / mypy 全绿。

## [0.24.0] - 2026-12-04

### Added
- **账号密码登录**：账号凭证页在 QQ、道聚城、心悦三个分组新增「账密登录」按钮，复用 djc_helper 的 ptlogin 流程，`normal` / `djc` / `xinyue` 三种模式分别写入 QQ 登录态、QC 凭证、心悦票据；密码只用于本次登录，不入库。
- **登录 UI 分组**：原横向按钮排改为分组卡片网格（QQ 扫码 / 道聚城 QC / 论坛 / 心悦 / 助手链接 / 通用凭证），每组带序号、说明和操作按钮，按钮底部对齐；窄屏自动换列。

### Changed
- 道聚城客户端版本按最新 Android APK 更新为 `appVersion=178` / `sVersionName=v5.0.4.0`；新增 `make_djc_sign_v2()`（首段用 openid），签到活动临时按新签名尝试。
- 「访问人数过多」不再当繁忙重试，改为确定失败并提示「换时间重试无效，需更新签名密钥或 appVersion」。

### Fixed
- **道聚城聚豆余额**：实际响应把 `balance` / `allin` 放在 `data` 里，修正解析；字段缺失时报错并带响应片段，不再显示「成功但为 —」。
- **论坛登录**：检测到 `*_auth` cookie 后自动刷新页面再取 cookie，绕过论坛扫码后跳错误页、必须手动刷新才能登录的问题。
- **Ctrl+C 退出**：`uvicorn` / `uvloop` 下中断 Web UI 不再打印 `CancelledError` / `KeyboardInterrupt` 调用栈，改为输出「已停止。」并以 130 退出。

### 道聚城签到状态（暂停适配中）
- 服务端拒绝当前签名（「访问人数过多」）。AES key、RSA 公钥、appVersion、首段（QQ 号 / openid / 空串）、请求头（uin/skey、QC）均已按最新版 APK 反编译核对，仍未通过。
- **关键线索**：官方 `djc_helper` 至今仍用 `QQ号 + appVersion=149` 的旧签名且能工作；我们最初用同组合失败。对比发现 `sDeviceID` 格式不同——官方用 **UUID 格式（36 位带横线）**，我们用 **32 位 hex**。下一步优先验证这一差异。
- 活动已标记 `unavailable_reason`，UI 置灰，避免每天刷失败记录。

## [0.23.0] - 2026-12-04

### Added
- **账号先建后登**：Web UI「添加账号」只需填写账号名即可创建，Cookie 改为选填；未登录账号在列表显示「未登录」，稍后可用「扫码登录(QQ)」补录登录态。
- 扫码登录（含容器二维码投屏）优先写入当前选中的账号，不再总是新建账号；空账号导入 QC 登录态时会从 cookie 补上 QQ 号。
- 账号凭证页新增推荐登录顺序提示，按钮按 `扫码登录(QQ) → 道聚城登录 → 论坛登录 → 心悦扫码 → 助手链接` 排列。

### Changed
- QQ 扫码与按名称重复导入 cookie 改为**按字段合并**登录态，不再整包覆盖 `openid` / `access_token`；各登录方式互不冲掉，操作顺序不再影响道聚城验证结果。

### Fixed
- **道聚城登录**：打开商城后自动点击登录入口（`#unlogin a`）进入登录 iframe，无需手动找按钮；自动点击失败时才需手动操作。
- **论坛登录**：检测到 `*_auth` cookie 后自动刷新页面一次再读取最终 cookie，绕过论坛扫码后跳错误页、必须手动刷新才能登录的问题。
- **Ctrl+C 退出**：`uvicorn` / `uvloop` 下中断 Web UI 不再打印 `CancelledError` / `KeyboardInterrupt` 调用栈，改为输出「已停止。」并以 130 退出。
- 空账号执行活动时提示改为「请先扫码登录(QQ)或导入 Cookie」。

### Tests
- 新增 6 项回归测试（仅名称建号、扫码补录、串号拒绝、QC 补录、合并保留 QC、论坛自动刷新），全套 **219 passed**，ruff / mypy 全绿。

## [0.22.0] - 2026-12-04

### Added
- **零散缺口收尾**（P2-11）：
  - `activity_settings.extra_json` 接入实际用途：新增 `set_activity_extra` / `get_activity_extra` API 与 CLI `activity-extra` 命令，执行时以 `activity_extra.<key>` 注入上下文凭证，供需要活动级参数的自定义活动读取（不影响启用状态）。
  - Web UI 账号页新增「QC导入」（粘贴 cookie 弹窗）/「QC清除」按钮，与 CLI 的 `qc-import` / `qc-clear` 对齐。
- **修复 UI 调试 device_id 不持久化**：`build_activity_context` 生成 device_id 后 UI 调试路径未 commit，导致每次调试换设备指纹；现显式提交，device_id 稳定复用。

### Tests
- `test_accounts.py` 新增 extra 往返测试，`test_runner.py` 新增 device_id 持久化 + extra 注入测试；Playwright 冒烟确认 QC 按钮与弹窗正常；全套 **213 passed**，ruff / mypy 全绿。

## [0.21.0] - 2026-12-04

### Fixed
- **不可用活动语义统一**（P2-10）：修正「配置化活动 `unavailable_reason` 非空时直接不注册」与文档「看板显示不可用原因」的矛盾——现在配置化活动（IDE/HTTP）也**仍注册但标记不可用**，看板与 `activities` 命令显示原因，runner 执行前拦截，符合注册表既有的"不可用但仍展示"语义。
- `dnf_recall_guide`（回流引导秘籍）补 `unavailable_reason`，看板/CLI 明确显示「官方窗口已结束，待返场」，不再让人误以为可运行；返场时更新时间窗并清空该字段即可。
- 同步修正 README / activity-config / activity-editor / 表单编辑器相关文案。

### Tests
- `tests/test_registry.py` 新增过期活动注册但不可用的断言，全套 **211 passed**，ruff / mypy 全绿。

## [0.20.0] - 2026-12-04

### Added
- **表单编辑器补 `break_codes` 字段**（P2-9）：repeat 步骤新增「提前结束关键词（逗号分隔）」输入，与引擎早已支持的 `break_codes` / `break_detail` 闭环；Playwright 确认字段在展开的 repeat 步骤中正常渲染。

### Tests
- `tests/test_form_editor.py` 新增校验保留与引擎跳出行为两项测试，全套 **210 passed**，ruff / mypy 全绿。

## [0.19.0] - 2026-12-04

### Fixed
- **文档与版本一致性清理**（P2-8）：
  - `activity-config.md`：修正 `engine` 只写 ide 的错误（实际支持 ide/http）、补全 HTTP method 列表（`POST_FORM_TEXT`）、修正顶层必填与引擎校验规则、把"重启 CLI 生效"改为准确的"UI 保存即热重载 / CLI 下次启动读取"说明。
  - README：修正"不开放任何网络端口"与 UI 默认监听 `0.0.0.0:8080` 的矛盾，给出本机只监听 `127.0.0.1` 的安全建议。
  - `core/constants.py`：`APP_VERSION` 不再硬编码 0.1.0，改为从包元数据读取（回退值与当前版本一致），避免与 pyproject 漂移。
  - `core/timeutil.py`：修正指向不存在 `docs/design/...` 的文档路径。

## [0.18.0] - 2026-12-04

### Added
- **道聚城余额查询迁移**（P1-7）：新增诊断型活动 `djc_balance`（`app.bean.balance` 只读接口），解析当前聚豆余额与历史累计获取量，依赖 QC 登录态、默认不启用。注册活动增至 12 个。
- **道聚城扩展迁移核对文档**：逐项核对兑换 / 许愿 / 手游礼包 / 余额流水的旧版实现、接口、登录态与失效标注，给出迁移/暂缓决策与接口清单；README 与全量对比文档加入口链接（该开发文档已从 docs 移出）。
  - 兑换（需商品配置+真实消费）、许愿（依赖王者荣耀绑定）、手游礼包（旧版有签名 bug）、流水（死代码）判定暂不迁移。

### Tests
- 新增 `tests/test_djc_balance.py`（解析/跳过/登录失效/网络异常/业务失败，5 项），全套 **208 passed**，ruff / mypy 全绿。

## [0.17.0] - 2026-12-04

### Changed
- **Web UI 执行页支持多账号批量执行**（P1-6）：账号选择器改为多选，任务 = 勾选活动 × 每个选中账号（笛卡尔积），活动列表取所有选中账号的并集、默认勾选任一账号启用的活动；日志头部显示账号数与任务总数。看板「执行此活动」跳转仍按单账号预填。

### Tests
- Playwright 无头冒烟：多账号执行页渲染正常、多选下拉标注「账号（可多选）」、活动列表与按钮齐全、无 console 错误；全套 203 passed，ruff / mypy 全绿。

## [0.16.0] - 2026-12-04

### Added
- **执行结果 Webhook 通知**（P1-5）：`run` 结束后推送汇总（成功/跳过/失败数 + 每项明细）。
  - 新模块 `app/notify.py`：支持企业微信群机器人、钉钉群机器人（含加签）、Telegram Bot、自建服务（通用 JSON）；`auto` 按 URL 自动识别平台。
  - CLI `run` 与 Web UI 批量执行均接入，登录态拦截也计入通知；通知失败绝不影响领取主流程。
  - 6 项可配置项 `DNF_WEBHOOK_*`，默认关闭；README 配置表与 `.env.example` 已同步。

### Tests
- 新增 `tests/test_notify.py`（平台识别、汇总统计、payload 构造、失败吞掉、开关逻辑），全套 **203 passed**，ruff / mypy 全绿。

## [0.15.0] - 2026-12-04

### Added
- **失败重试与退避策略**（P1-4）：
  - `HttpClient` 请求级重试改为**指数退避**（`backoff * 2^n`），且最后一次失败不再空等；退避可注入，便于测试。
  - `runner` 新增**活动级重试**：仅对明确的 `NETWORK` 错误重跑整轮活动，重试次数与退避基数由配置控制，重试记录写入运行详情。
  - 新增 4 项可配置项：`DNF_HTTP_TIMEOUT`、`DNF_HTTP_RETRIES`、`DNF_RETRY_BACKOFF`、`DNF_ACTIVITY_RETRIES`（README / `.env.example` 已同步）。
  - 顺带修复 `http/client.py` 历史遗留的 CR 换行符问题。

### Tests
- 新增 `tests/test_retry.py`（指数退避、瞬时故障恢复、活动网络重试、业务错误不重试）；全套 **197 passed**，ruff / mypy 全绿。

## [0.14.0] - 2026-12-04

### Added
- **定时执行示例与指南**（P0-3）：补齐自动化调度的最后一块。
  - `docs/scheduling.md`：系统 cron / Windows 任务计划、Docker + ofelia、GitHub Actions 三种方式的完整配置，含时间调整、验证方法与"无法完全无人值守"的诚实说明。
  - `.github/workflows/daily.yml`：每日北京时间 08:00 的定时任务示例，采用 **self-hosted runner**，凭证库永不上传 GitHub；支持手动触发与并发保护。
  - `docker-compose.cron.yml`：ofelia 定时容器示例，与主数据卷共用登录态与运行记录。
  - README 的 Docker 部署章节与文档树加入口链接。

## [0.13.0] - 2026-12-04

### Added
- **登录态失效预警与重登引导**（P0-2）：预检拦截时按**失效的具体一侧**给出可执行引导，不再是笼统的"请重新登录"。
  - `relogin_hint(result)` 区分三种情况：仅 QQ（skey）失效 → `qr-login` / `import-cookie`；仅道聚城（QC）失效 → `qc-login` / `qc-import`；两侧都失效 → 依次执行。
  - CLI `verify` 失效时打印引导命令；`run` 拦截原因同步带上针对性引导。
  - Web UI 账号页验证结果下方就地显示醒目的橙色引导条，验证通过或重新检测时自动隐藏。

### Tests
- `test_session_verify.py` 新增 `relogin_hint` 三分支测试；`test_runner.py` 更新拦截文案断言，193 passed，ruff / mypy 全绿。

## [0.12.0] - 2026-12-04

### Added
- **运行记录三态分级**（P0-1）：新增独立 `skipped` 状态，把「已领取 / 未绑定角色 / 未导入 QC / 不在时间窗 / 活动维护 / 条件未达」从 success 中分离，统计不再虚高。
  - `ActivityResult.skip()` 工厂与 `skipped` 字段；`ALREADY_DONE` / `NOT_ELIGIBLE` 两类 `ActivityError` 也按跳过落库。
  - 全部内置活动与配置化引擎的软跳过返回点改用显式 `skip()`。
  - 看板与运行记录页新增「跳过」徽章/筛选与「最近跳过」统计；CLI `records` 原样显示状态。

### Tests
- `test_runner.py` 新增显式跳过、已达成异常跳过用例，190 passed，ruff / mypy 全绿。

## [0.11.0] - 2026-12-03

### Added
- **活动配置编辑器使用教程**：新增 `docs/activity-editor.md`，按界面讲表单编辑各区块（基础信息 / 时间窗口 / 请求定义 / 执行步骤）、键值表与条件抽取的填法、CRUD 与热重载、表单/JSON 互转、按步骤调试，并给出「从零做一个 HTTP 活动」的完整示例；README 目录、架构树与 FAQ 均加链接。
- **教程配图**：`docs/images/` 下 7 张真实界面截图（总览、区块展开、步骤详情、新建弹窗、JSON 模式、调试面板、验证进度），替换原先的 ASCII 布局图，教程全部改为图文对照。
- **登录态验证进度反馈**：`verify_login_session` / `check_account_session` / `services.verify_session` 增加可选 `on_progress` 阶段回调（CLI 不传，行为不变）。
- **应用宝评估文档补充概念澄清**：应用宝评估文档新增「Androws 是不是安卓系统 / 抛开它还有哪些安卓能用」一节，配 2 张 SVG 示意图，说明子系统式 / 模拟器式 / 独立安卓系统三种形态的区别、WSA 已停止支持的事实，以及模拟器 / Android Studio 模拟器 / Android-x86 / 真机等可选方案与抓包可行性（该开发文档已从 docs 移出）。
- **新旧两版全量功能对比**：新增开发级全量对比文档，逐项对比旧版 `djc_helper` v22.17.0 与本项目 v0.11.0：11 个活跃活动一一对应、旧版 59 个近期过期 + 65 个墓地活动 + 约 50 个僵尸开关全部未迁移的清单、登录/调度/UI/配置/部署/独立小工具的全量差异、新版独有能力、按 P0~P3 分级的开发缺口与迁移完成度评估；README 加链接（该文档已从 docs 移出）。

### Changed
- **账号凭证页验证体验**：点击「验证」后按钮立即进入 loading 并防重复点击，结果标签就地显示「正在检查道聚城登录态… → 正在检查 QQ 登录态（skey）… → 正在汇总…」的阶段进度；完成后同一位置显示最终结论并着正/负色。结果标签从右栏顶部移入「登录态验证」卡片内、紧邻按钮，不再出现在页面最上方。进度由后台线程入队、`ui.timer` 投递到事件循环，避免跨线程更新控件。

### Tests
- `test_session_verify.py` 新增进度回调阶段测试与无回调兼容测试。全套 **188 passed**，ruff / mypy 全绿。

## [0.10.0] - 2026-12-03

### Added
- **活动配置页改为表单式编辑**（默认模式）：按配置结构分层填写，不再要求手写 JSON。
  - 基础信息（code / 名称 / 引擎 / URL / 说明）按引擎切换显示 `activity_id`、自动绑定角色、必需凭证等专属字段。
  - 时间窗口、请求定义、执行步骤均为可折叠区块，支持新增、删除、上下移动；`repeat` 的循环体可递归添加子步骤。
  - `params` / `vars` / `headers` / `on_error` 等以「键 → 值」行表格化编辑；`when` 按「变量 → 操作符 → 值」、`extract` 按变量名 / 路径 / 类型 / 默认值逐条配置。
  - 保留「JSON 源码」视图，表单改动实时同步，切回表单自动解析重建；校验、保存热重载、单步调试均复用同一份配置。

### Fixed
- 执行页「全选」按钮点不动：图标 `select_none` 不是当前 Material Icons 字体的有效名称，ligature 退化成 189px 文本并溢出覆盖「全选」按钮；换成有效的 `check_box_outline_blank`，并限制按钮内图标 span 最大宽度防止复发。
- 表单 / JSON 模式切回表单后内容不可见：改用元素 `set_visibility()` 切换容器显示状态。
- 步骤类型切换后字段区重建顺序错误（旧 host 已被清空仍被复用）。

## [0.9.0] - 2026-12-03

### Added
- **活动配置页（UI 第 5 个 Tab）**：按 `definitions/*.json` 结构对活动做增删改查。
  - 左侧紧凑定义列表（引擎图标、code、步骤/请求数、校验错误标记），右侧 CodeMirror JSON 编辑器（语法高亮 + 自动换行）。
  - 新建弹窗可生成最小可运行模板（HTTP / IDE 两种）；删除需二次确认；保存前统一校验，写盘用临时文件 + `replace` 原子替换。
  - 保存后立即热重载注册表（不重启 UI/CLI 进程），看板与中文名缓存同步刷新；文件名/code 冲突、路径穿越均被拒绝。
- **按步骤调试**：选账号后「开始调试 → 下一步 / 全部执行 / 重置」，`repeat` 按迭代逐条展开，`when` 不满足显示「跳过」；每步展示状态、耗时、请求详情、响应内容、变量快照。请求头/凭证/签名脱敏，界面明确提示真实请求副作用。
- **配置目录持久化**：新增 `DNF_DEFINITIONS_DIR` 环境变量，指向挂载卷时首次启动自动复制内置定义作为基线；`docker-compose.yml` 给出挂载示例注释。

### Changed
- `config_loader` 抽出 `validate_config_data()` / `parse_config_text()`，UI 保存校验与启动加载共用同一套规则；坏配置会明确报出 JSON 行列号。
- `configured_ide._execute_steps()` 拆出 `_execute_one_step()`，调试器与正式执行共用步骤语义，避免行为漂移。
- `IdeClient` / `ConfiguredHttpClient` 增加可选 `trace`，记录渲染后的请求与响应供调试面板展示。
- `runner.build_activity_context()` 抽出上下文构造，UI 调试与正式执行复用同一套登录态/凭证读取逻辑。
- README：五个页面说明、活动配置与调试操作、Docker 定义目录持久化说明。

### Tests
- 新增 `test_definition_store.py`（CRUD/校验/冲突/路径穿越/热重载）与 `test_debugger.py`（变量提取、when 跳过、repeat 展开、 skip/failure、请求快照、脱敏），全套 **179 passed**，ruff/mypy 全绿。
- Playwright 冒烟：活动配置页渲染、校验、真实账号单步调试（请求/响应/变量卡）；隔离临时目录下新建→保存→删除→重载全链路。

## [0.8.0] - 2026-12-03

### Changed
- **UI 全面改版**（用户反馈「活动显示英文、账号页太分散、主题不好看」）：
  - **统一主题系统**：新增 `src/app/ui/theme.py`，用 CSS 变量集中管理配色/圆角/阴影，靛蓝渐变顶栏、玻璃拟态卡片、状态徽章、统计卡、终端风日志，亮/暗双主题一键切换（顶栏按钮）。
  - **活动全链路中文名**：services 增加 `activity_name_map()/activity_name()`（取注册表 `Activity.name`，带缓存），`RunEvent`/`RecordRow` 增加 `name` 字段；执行日志、运行记录、看板、勾选列表全部显示中文名，code 降级为副标题。
  - **账号凭证页重构**：从 5 个纵向大卡片改为左右分栏——左栏紧凑账号列表（一行一个 + 头像 + 添加弹窗），右栏凭证表格（脱敏值 + 删除）+ 7 个登录/导入按钮（一行排开）+ 验证结果条。所有表单收进弹窗，页面不再冗长。
  - **看板**：统计概览（全部/已启用/最近成功/失败）+ 三列自适应活动网格卡片，左边框按状态着色，hover 抬升。
  - **执行日志**：`ui.log` 改为富文本 `ui.html`，按状态着色（成功绿/失败红/跳过黄），中文活动名 + 耗时 + 账号；清空日志单独按钮。
  - **运行记录**：中文活动名 + 彩色状态徽章（Quasar `body-cell-status` slot 渲染）。

### Fixed
- 回调前向引用：`runner_page`/`accounts_page` 改为「函数先行定义 + UI 元素 holder 承载」，消除 mypy `used-before-def` 与 ruff `F821`。

### Tests
- 新增 `test_ui.py` 中文名映射测试 2 项。全套 **165 passed**，ruff/mypy 全绿。Playwright 无头浏览器冒烟：首页/四 Tab 全部渲染、中文名可见、无 console/page 错误。

## [0.7.2] - 2026-12-03

### Fixed

- **小酱油 `TypeError` 彻底修复**：v0.7.1 只修了 `async` 接口的 `certificate` 提取，遗漏了 `ask` 接口。`answer["result"]["answer"][i]["content"]` 同样假设 `result` 是 dict，服务端维护/风控时返回字符串触发 `TypeError: string indices must be integers`，被外层 `except` 吞掉后误记为「已领取（TypeError）」。新增 `_extract_answer_content()` 逐层做类型判断，任何非预期形态统一返回空串并明确标注「异常回包或已领取」；JSON 解析失败单独捕获标注。新增 12 条参数化测试覆盖字符串/None/缺失/空列表/越界/非 dict 元素等形态。
- **论坛签到「今日已签到」不再误报失败**：根因是 signin 的 message 正则用了 `(?!plugin_)` 负向前瞻，把 Discuz 的「今日已签到」提示码 `plugin_jryq` 一并排除，导致 `message` 提取为空、判定失败（真实回包是完整 HTML 提示页，`messagetext` 内为 `plugin_jryq`）。参照旧版 djc_helper（只要 `messagetext` 有内容即算成功）修正：正则去掉负向前瞻；HTTP 引擎新增通用 `bad_field` / `bad_values` 失败判定（优先于 ok_field），JSON 用 `bad_field=error` + `bad_values=[plugin_groupontallow]` 精确判定权限不足；`done_tokens` 增加 `plugin_jryq` 走软跳过。真实凭证端到端验证：从 `failed` 变为 `success｜论坛签到已完成`。

### Added

- HTTP 引擎新增 `bad_field` / `bad_values` 失败判定能力（与 `ok_field/ok_values` 对称），用于「成功与失败共用同一响应容器」的场景。

### Tests

- 新增/更新 `tests/test_xiaojiangyou.py`（21 项）、`tests/test_http_activity.py`（含 `plugin_jryq` 已签到页、真实 HTML 形态、`plugin_groupontallow` 失败页）。全套 **163 passed**，ruff / mypy 全绿。

### Note

- 本轮依据一次完整的 11 活动运行日志分类：限流（djc_daily_sign ret=-1，旧版明确标注为「未过期」）、论坛权限（plugin_groupontallow）、前置条件未达成（iRet=2003）、窗口外跳过、已领取/绑定缺失均为正常信号；两个真实代码缺陷（小酱油 TypeError、论坛已签到误判）已在本版修复。

## [0.7.1] - 2026-12-03

### Fixed

- **小酱油活动不再因异常回包记为 internal 失败**：`xiaoyue/service/async` 在维护或风控时会把 `result` 返回成字符串（如「系统繁忙」），原代码 `info.get("result", {}).get(...)` 触发 `AttributeError: 'str' object has no attribute 'get'`，被 runner 记为 internal。新增 `_extract_certificate()` 做类型判断，非 dict 一律降级为内置默认凭证；同时加固问答环节——礼包内容解析后非 dict 直接跳过，并把 `AttributeError` 纳入预期异常捕获。新增 `tests/test_xiaojiangyou.py` 覆盖 6 种 result 形态。

### Added

- **执行前自动预检登录态**：CLI 与 Web UI 的批量执行在每个账号开始前调用 `preflight_session()` 做一次只读探测（复用 `verify` 的判定）。服务端明确判定失效（invalid）时跳过该账号全部活动并给出「请先重新登录」提示，不再让每个活动各自报业务错误；`unknown`（未导入 QC 凭证、网络异常）不拦截，避免误杀纯凭证类活动。预检按账号缓存，批量执行只探测一次；Web UI 失效任务显示 🔒 标记并只上报一条说明。新增 `tests/test_runner.py`（4 项）与 `tests/test_ui.py`（2 项）覆盖。

### Note

- 本轮依据运行日志分类排查：`risk_control` 限流、论坛 `plugin_groupontallow` 用户组权限、`iRet=2003` 前置条件未达成、时间窗跳过均为正常现象；仅小酱油 internal 异常为真实代码缺陷。
- 参考旧版 djc_helper 确认 skey 寿命约「几小时到一天」（`check_first_run.py`），旧版每次启动与运行前都会 `check_skey_expired()` 并在失效时自动重登（`qr_login`/`auto_login`）。当前项目已具备探测与明确提示，但**未实现自动重登**，失效仍需手动执行 `qr-login` / `import-cookie`。

## [0.7.0] - 2026-12-03

### Added

- **Web UI（NiceGUI 4.1）**：新增跨平台图形界面，与 CLI 共用全部业务逻辑和数据库。四个页面：活动看板（引擎/时间窗/启用开关/最近状态）、账号凭证（增删改/登录态验证/凭证管理/各类登录）、执行控制（批量执行 + 实时日志 + 中止）、运行记录（筛选/耗时/失败原因/清理）。支持亮色/暗色主题、状态自动刷新。
- **Docker 部署**：新增 `Dockerfile` / `docker-compose.yml` / `.dockerignore`，含 Playwright Chromium、数据卷持久化、`/health` 健康检查、腾讯域名 `NO_PROXY` 防 502。
- **二维码投屏登录**：容器内无图形桌面，改用 headless Playwright 加载 QQ 登录页，实时截取 `#qrlogin_img` 二维码投屏到 Web 页面（每 2 秒刷新），手机扫码后自动入库；本地运行仍弹有头浏览器。手动导入 Cookie 作为兜底。
- CLI 新增 `ui` 命令：`--host` / `--port` / `--show`。
- 新增 `tests/test_ui.py` 覆盖 UI 服务层纯逻辑。

### Note

- UI 层通过 `run.io_bound` 在后台线程执行耗时操作，日志经队列由 `ui.timer` 在事件循环线程消费，避免阻塞与跨线程更新控件。
- 页面使用显式 `@ui.page('/')` 注册（NiceGUI 4.x 在 `python -m` 下 auto-index page 的 root 回调不绑定，会导致首页卡住）。

## [0.6.2] - 2026-12-02

### Fixed

- **编年史签到从 401 恢复**：根因不是签名算法失效——用 2025-06 版助手 H5（calculation4.0）的真实抓包样本验证，HMAC-SHA1 算法、密钥 `nKJH89hh@...`、tghappid `1000045` 与当前实现完全一致。真正原因是签到走的 `GET /peak/list/sign`、`/peak/send/sign` 旧接口已废弃，恒返回 `api sig verification failed`（401）。签到查询改用新版 `POST /yoyo/dnf/getusersigninrecord` + `getmonthsigngifts`，签到礼物领取改用 `signcumulativereward`，均以 yoyo POST + 原参数集提交。任务经验接口（getUserTaskList/actionreport/doactionincrexp）保持不变，实测可正常领取 6 项。
- 新增 `tests/test_dnf_chronicle.py`：用真实抓包样本锁定签名算法，防止密钥/编码被误改；并断言活动基址指向 yoyo 而非废弃的 peak。

### Note

- 探测过程确认：编年史所有 yoyo 只读接口（签到记录、礼物配置、活动信息、任务列表）用当前签名与旧参数集即可拿到 `returnCode:0` 和真实数据；请求体里的 `getNavUaStr` 含空格时须用 `%20` 而非 `+`（否则验签失败），当前参数集不含该字段，不受影响。

## [0.6.1] - 2026-12-02

### Fixed

- **论坛签到接口响应解析**：活动返回 HTML 提示页而非 JSON，原先报「响应不是合法 JSON」。新增 `POST_FORM_TEXT`（表单 POST + 文本解析）方法，从 `messagetext` 提示框提取消息；权限不足页（`plugin_groupontallow`）不再被误判为成功。修正 `_check_ok` 中 `raw` 短路优先于 `ok_field` 的判定顺序。
- **助手凭证获取方式更新**：旧版文档说的「生日活动分享链接」已失效；实测可用的方式是 DNF 助手「三国谋定天下」活动页 → 分享到微博 → 复制带 `userId/token/uniqueRoleId` 的链接。已同步到解析器错误提示与 README。

### Note

- 实测：论坛 Cookie 与心悦票据可正常抓取；心悦特权专区、土罐幸运金币活动可正常执行。编年史接口返回 `api sig verification failed`，旧版 HMAC 签名在当前服务端已失效，待抓包确认新算法（不影响其他活动）。
- 国内腾讯接口不应走环境代理：若出现 `502 Bad Gateway`，执行时加 `NO_PROXY=*` 绕过代理即可。

## [0.6.0] - 2026-12-02

### Added

- **凭证获取自动化**：新增 `helper-link-import`（从 DNF 助手分享链接解析 userId/token/uniqueRoleId，无需手机抓包）、`bbs-login`（浏览器登录论坛自动写入 `bbs_cookie`）、`xinyue-login`（浏览器扫码心悦特权专区自动写入 `xy_openid`/`xy_token`）、`xyapp-import`（整理抓包密文为连续十六进制并校验起始字节）。
- 浏览器内核检测逻辑抽到 `sessions/browser.py`，四个登录命令共用自动下载与国内镜像回退；同时修复 `qc-login` 未检测浏览器内核的问题。

### Changed

- 扩展凭证文档补充四类凭证的具体获取步骤；心悦 app 密文仍只能半自动（客户端加密，仓库无算法/密钥）。

## [0.5.1] - 2026-12-02

### Fixed

- **道聚城签到从「不可用」恢复**：根因是凭证用错——旧版 `sign_in_and_take_awards` 的 POST 未传 `use_this_cookies`，实际走 uin/skey 的 base_cookie，`g_tk` 亦由 skey 派生；新版误用 QC 头导致 `-5315`/`88888`。改用 `build_headers(uin, skey)` 后实测查询 flow `321961` 返回 `ret=0`。签到 flow 当前持续返回「访问人数过多！请稍后再试！」（重试 3 次仍如此），属服务端限流而非凭证问题；限流解除后即可正常签到。
- `djc_daily_sign` 不再强制要求 QC 凭证，只需 skey。

### Added

- **编年史从占位改为可用实现**：移植 HMAC-SHA1 签名（`chronicle_sign.py`），实现签到列表/领签到奖/任务经验/抽奖；userId/token/uniqueRoleId 通过 `credential-set` 配置（与旧版抓包方式一致）。自动匹配搭档依赖作者自建服务，未实现。
- **心悦 app 从占位改为可用实现**：新增 `post_bytes` 发原始字节，用户把抓包密文转十六进制存为 `xyapp_body_*` 凭证即可回放，与旧版模式一致。

### Changed

- 全部 11 个活动现在都可用；`activities` 命令保留「不可用及原因」的显示逻辑以备将来。

## [0.5.0] - 2026-12-02

### Added

- 新增通用 HTTP 活动引擎（`engine=http`）：`ConfiguredHttpClient` + `ConfiguredHttpActivity`，支持 GET/GET_TEXT/POST_FORM/POST_JSON、五种认证（none/skey/qc/djc_sign/xinyue）、JSON/JSONP/正则响应解析、`{变量}` 渲染。与 IDE 引擎共用步骤执行器（`StepClient` 协议）。
- 新增扩展凭证框架：`extra_credentials` 表 + `credential-set` / `credentials` / `credential-clear` 命令，独立存放论坛 Cookie、助手三件套、心悦票据，加密存储、按账号隔离、删号级联清理。
- 接入 5 个活动：土罐的幸运金币（HTTP）、DNF 论坛签到（HTTP）、回流引导秘籍（IDE）、小酱油周礼包（Python 适配器）、心悦特权专区（Python 适配器）。
- 占位注册 3 个不可用活动并说明原因：`dnf_chronicle`、`xinyue_app`、`djc_daily_sign`；`activities` 命令现在显示不可用原因。

### Changed

- `activities` 命令改为列出全部活动（含不可用及原因），便于查看接入全貌。
- 文档更新：README 补扩展凭证章节、命令表、架构与活动表；`activity-config.md` 新增 HTTP 引擎章节。

### Fixed

- `config_loader` 恢复 skip 步骤不校验 flow_id 的正确行为（多引擎改造时曾引入回归）。

## [0.4.1] - 2026-12-02

> 本次修复的完整背景、行为对照与验证结果见 CHANGELOG 对应条目（专项说明已从 docs 移出）。

### Added

- `op` 步骤支持 `on_error` 软跳过：服务端返回自定义关键词时记友好 detail 并继续执行后续步骤，不中断整个活动；用于「玩家需手动完成前置行为」的任务。

### Changed

- 井盖杯每日/每周任务（在线时长、消耗疲劳、决斗场等）与落地页补签任务配置 `on_error`，条件未达成时记明确提示（如「今日在线时长不足30分钟」）而非 `failed`，后续任务与抽奖照常执行。
- 井盖杯时间窗修正为 5 个互斥窗口（4 个周次 + 排名奖励段），`rank_open` 内嵌为各窗口变量，避免多窗口同时命中导致步骤重复执行。

### Fixed

- 修复 `dnf_jinggai_pk_gift.json` 时间窗重叠导致同一 flow 被重复请求的问题。

## [0.4.0] - 2026-12-02

### Added

- JSON 活动引擎新增 `kind=repeat` 循环步骤：支持 `count`/`count_var` 次数来源、`index_var` 序号变量（1-based）、嵌套 `steps` 与 `break_codes` 提前跳出；次数硬上限 100。
- 所有步骤支持 `delay` 秒数限频等待与 `vars` 步骤级常量，支持在 `flow_id`/`params`/`label` 中渲染变量。
- 新增 `dnf_luodiye`（DNF落地页活动）：领见面礼/每日活跃礼/补签任务，按剩余次数循环抽奖并领取 8 档累计奖励，有效期至 2027-01-06。
- 井盖杯决斗场补全每日/每周任务、排名奖励时间门与 30 档累计奖励循环（1~10 单人、11~20 双人、21~30 三人）。
- 新增活动 JSON 配置专项文档 `docs/activity-config.md`：覆盖顶层字段、四类步骤、变量系统、`when` 条件、时间窗口、角色绑定、完成码语义、加载校验规则与从旧版 `djc_helper` 迁移活动的方法。

### Changed

- `is_done_message` 扩充完成码：`8001`（未满足领取条件）、`未加入过小队` 视为已达成；循环内遇到这两类提示会提前结束后续档位。
- 井盖杯決斗场时间窗拆为 4 个见面礼周次 + 1 个排名奖励开放段（2026-12-21 起）。
- 重写 `README.md`：补全命令总览与参数、登录态管理、账号与活动开关、运行记录字段与失败语义、架构调用链、当前活动表及常见问题，并将 JSON 配置细节指向独立文档。

### Fixed

- 落地页 `eas_url` 按旧版 `preprocess_eas_url` 规则去掉 `index.html`，避免 token 校验失败。
- `activity-enable` 传入不存在的活动 code 时，`get_activity` 改为抛 `ValueError`，由 CLI 转成友好提示，不再输出裸 `KeyError` 堆栈；`runner` 同步适配。
- README 补充扫码登录的安装步骤：`uv sync --group qr` 后，浏览器内核由 `qr-login` 首次运行时自动检测安装（官方源失败自动回退 npmmirror 镜像），无需手动下载。
- `qr_login.collect_cookies` 新增 `_ensure_browser`：Chromium 缺失时自动下载，官方源失败回退国内镜像，两者都失败时给出可复制的手动安装命令。

## [0.3.0] - 2026-12-02

### Added

- JSON 活动引擎新增 `kind=query` 步骤：执行查询 flow 后按 `extract` 抽取整型/字符串/布尔变量，供后续步骤使用。
- JSON 活动引擎新增 `when` 条件与 `kind=skip` 早停步骤，支持 `eq/ne/gt/gte/lt/lte/in/exists` 判断与 `else_detail` 分支说明。
- 查询步骤新增 `on_error` 映射，可把「未绑定大区」等账号状态提示转成成功跳过，而非执行失败。

### Changed

- `dnf_bind_phone` 从 Python 特例迁移为 `definitions/dnf_bind_phone.json`，所有当前可运行活动统一由 JSON 配置驱动。
- 仓库结构整理：移除根目录下的旧版原型代码，`dnf-helper/` 的子项目提升为仓库根目录；项目版本升至 0.3.0。
- 查询响应缺少顶层字段（如 `jData`）时仍按解析失败处理，字段缺失才使用配置里的 `default`。

### Removed

- `app.activities.builtin.dnf_bind_phone` Python 活动模块。

### Fixed

- 配置加载器允许 `skip` 步骤不提供 `flow_id`，但仍要求提供 `label`。

## [0.2.0] - 2026-12-02

### Added

- `records-clear` 命令，支持清理全部运行记录或只清理指定账号的记录。
- `qc-login` 与 `qc-import` 命令，用于补充道聚城 `openid/access_token`，并与已有 `uin/skey` 合并保存。
- `qc-clear` 命令，用于清除错误 QC 凭证。
- 新增 `dnf_jinggai_pk_gift` 活动的 JSON 配置：`definitions/dnf_jinggai_pk_gift.json`。
- 新增 JSON 活动配置加载器 `app.activities.config_loader` 与通用 IDE 引擎 `app.activities.configured_ide`。
- 新增 `app.activities.ide.IdeClient`，统一管理 IDE 活动描述、`sIdeToken`、表单请求和已领取态。
- 新增 `app.services.role_binding.RoleBindingService`，支持从道聚城绑定角色自动绑定到 IDE 活动。

### Changed

- 普通 IDE 活动改为 JSON 配置驱动；Python 只维护通用引擎和少数特殊活动。
- `dnf_bind_phone` 改用共享 `IdeClient`，移除活动内重复的请求封装。
- QC 凭证导入改为只合并 QC 字段，避免覆盖 `uin/skey`。

### Fixed

- QC 凭证导入会校验浏览器 QQ 标识与目标账号一致，避免不同 QQ 串号。
- 角色查询接口兼容 JS 对象字面量返回格式。
- 自动角色绑定修正 `sCheckparam` 编码方式，真实活动已验证通过。

## [0.1.0] - 2026-12-02

### Added

- 本地 CLI 入口 `app.cli`，支持初始化、账号管理、活动开关、登录态验证、活动执行和运行记录查看。
- 本地扫码登录模块 `app.sessions.qr_login`，通过本机浏览器获取并保存登录态。
- 手动导入 cookie 命令 `import-cookie`，支持从完整 cookie 字符串中解析 `uin/skey/openid/access_token`。
- 本地账号服务 `app.accounts`，统一管理账号、登录态和活动开关。
- `activity_settings` 模型，支持按账号启用或关闭活动。
- `cookies_enc` 字段，用于加密保存完整 cookie。
- `dnf_bind_phone` 活动：领首次绑定奖励、发送每月积分、用代币券兑换增肥器。
- `djc_daily_sign` 活动框架占位，并明确标记服务端仍要求 App 登录态。
- SQLite 本地存储、登录态加密、业务时区工具和完整测试体系。
- 全新项目文档 `README.md`。

### Changed

- 项目形态调整为本地运行的单用户 CLI 工具。
- `runner.py` 改为只按本地账号维度执行活动。
- `config.py` 移除服务端部署参数，仅保留本地运行所需配置。
- `db.py` 改为按当前 ORM 模型创建全新 SQLite 库。
- `security.py` 只保留登录态加密能力。
- 依赖清单移除 FastAPI、Uvicorn、Jinja2、Alembic、pytest-asyncio 与 HTTP 测试客户端。
- Playwright 调整为扫码登录的可选依赖组。

### Removed

- Web 页面、注册登录、会话 Cookie、admin 权限与所有多用户模型。
- Docker、Docker Compose 与公网部署配置。
- Alembic 旧迁移链。
- 服务器版健康检查与 Web 流程测试。
- 不再兼容已有的服务器版 SQLite 数据库。

### Fixed

- 扫码登录改用 QQ 登录专用 `xlogin` 入口，严格等待真正的 `skey`，不再用 `p_skey` 代替。
- 扫码登录支持 `p_uin` 作为 `uin` 兜底，并在等待时输出已发现的 cookie 名便于诊断。
- 绑定手机活动将“未绑定大区/角色”识别为账号状态提示，不再记为执行失败。
- 绑定手机活动将“error num”“10001 已领取过”等模糊重复错误视为已结算跳过，并在失败信息中附带服务端返回码。
