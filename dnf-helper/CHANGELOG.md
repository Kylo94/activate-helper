# Changelog

本项目所有重要变更都会记录在此文件中。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Added

- 本地 CLI 入口 `app.cli`，支持初始化、账号管理、活动开关、登录态验证、活动执行和运行记录查看。
- 本地扫码登录模块 `app.sessions.qr_login`，通过本机浏览器获取并保存登录态。
- 手动导入 cookie 命令 `import-cookie`，支持从完整 cookie 字符串中解析 `uin/skey/openid/access_token`。
- 本地账号服务 `app.accounts`，统一管理账号、登录态和活动开关。
- `activity_settings` 模型，支持按账号启用或关闭活动。
- `cookies_enc` 字段，用于加密保存完整 cookie。
- 全新项目文档 `README.md`。
- `records-clear` 命令，支持清理全部运行记录或只清理指定账号的记录。
- `qc-login` 与 `qc-import` 命令，用于补充道聚城 `openid/access_token`，并与已有 `uin/skey` 合并保存。
- `qc-clear` 命令，用于清除错误 QC 凭证。
- QC 凭证导入会校验浏览器 QQ 标识与目标账号一致，避免不同 QQ 串号。
- 新增 `dnf_jinggai_pk_gift` 活动：按业务时区领取井盖杯决斗场当前周次见面礼。
- 抽离 `app.activities.ide.IdeClient`，统一管理 IDE 活动描述、token、请求和已领取态。
- 新增 `app.services.role_binding.RoleBindingService`，支持从道聚城绑定角色自动绑定到 IDE 活动。
- 新增 JSON 活动配置加载器与通用 IDE 引擎；井盖杯见面礼已改为 `definitions/dnf_jinggai_pk_gift.json` 配置驱动。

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

- 清理残留的服务器化代码、空目录和过期缓存目录。
- 测试与静态检查覆盖本地 CLI 架构。
- 扫码登录改用 `dnf.qq.com`，避免道聚城页面只产生 QQ Connect 凭证而不产生 `skey`。
- 扫码登录改用 QQ 登录专用 `xlogin` 入口，严格等待真正的 `skey`，不再用 `p_skey` 代替。
- 扫码登录支持 `p_uin` 作为 `uin` 兜底，并在等待时输出已发现的 cookie 名便于诊断。
- 绑定手机活动将“未绑定大区/角色”识别为账号状态提示，不再记为执行失败。
- 绑定手机活动将“error num”“10001 已领取过”等模糊重复错误视为已结算跳过，并在失败信息中附带服务端返回码。

## [0.1.0] - 2026-12-02

### Added

- 本地 CLI 版本基础能力：多账号、扫码登录、cookie 导入、活动开关、活动执行、运行记录与登录态验证。
- Activity 抽象、注册表、错误分级、签名模块、HTTP 客户端与时间工具。
- SQLite 本地存储和登录态加密。
- `ruff`、`mypy`、`pytest` 质量门槛。
