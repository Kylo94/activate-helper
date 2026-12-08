# dnf-helper

<p align="center">
  <img src="src/app/assets/icon.png" alt="DNF 蚊子腿助手图标" width="128">
</p>

DNF「蚊子腿」活动领取助手。把多账号、登录态、活动执行与运行记录集中到一处；活动以声明式 JSON 描述为主，需要私有签名或复杂流程时用 Python 适配器扩展。提供桌面设置面板、Web UI 与 CLI 三种使用方式，支持本地运行与 Docker 部署。

> 图标为爪印 + 对勾徽章，寓意「一键领取」。SVG 源在 `src/app/assets/icon.svg`，由 `packaging/render_icon.py` 用纯标准库渲染出 PNG/ICO，不依赖第三方绘图库。

当前版本：`1.27.0`

## 主要特性

- **桌面设置面板**：打包版双击即可打开原生 GUI，检测环境、查看/下载浏览器内核、设置定时领取与开机自启，默认不显示终端。
- **多账号管理**：登录态加密后存本地 SQLite，可先建账号再逐步补齐各渠道凭证。
- **配置化活动**：JSON 步骤执行器负责常规活动，Python 适配器处理私有签名与复杂流程，新增活动无需改动 CLI。
- **自动角色绑定**：从道聚城读取已绑定角色，自动完成活动页的大区/角色绑定。
- **运行可追溯**：每次执行都落运行记录，区分业务跳过、业务失败与内部异常。
- **双版本发布**：每个平台提供精简版（浏览器按需下载）与完整版（内置 Chromium，解压即用）。

## 快速开始

**打包版**：从 GitHub Releases 下载对应平台的精简版或完整版。双击打开设置面板，点「启动主程序」进入 Web UI；在「账号」页配置登录态，在「工作台」页选择活动并运行。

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

桌面设置面板可检测环境、查看/下载浏览器内核、设置定时领取与开机自启；点面板里的「启动主程序」会接着打开 Web UI（在「账号」页配置登录态、「工作台」页选活动运行）。不用界面、直接在命令行一键领取用 `uv run python -m app.cli run --all`（定时任务场景）。登录态加密密钥首次启动时自动生成并持久化，无需手动配置。完整命令参数见 [CLI 命令参考](docs/cli-reference.md)，Web UI 页面与扫码登录见 [Web UI 使用指南](docs/web-ui.md)。

## 文档

| 文档 | 内容 |
| --- | --- |
| [Web UI 使用指南](docs/web-ui.md) | 界面功能、表单编辑器与单步调试、扫码登录、Docker 部署 |
| [CLI 命令参考](docs/cli-reference.md) | 全部命令与参数、执行语义与运行记录字段 |
| [登录流程速查](docs/login-guide.md) | 各渠道登录方式、缓存复用与排障 |
| [登录态与凭证管理](docs/credentials.md) | 凭证种类、保存与验证、自动重登 |
| [配置与安全](docs/configuration.md) | `DNF_*` 环境变量、通知与安全注意事项 |
| [活动配置文档](docs/activity-config.md) | JSON 字段、步骤类型、表达式与认证插件 |
| [活动配置编辑器使用教程](docs/activity-editor.md) | 从零新建活动的逐步示例 |
| [架构说明](docs/architecture.md) | 目录结构与一次运行的调用链 |
| [定时执行指南](docs/scheduling.md) | 系统 cron 与 Docker ofelia 定时执行 |
| [打包与发布](docs/packaging.md) | 双版本打包、Docker 镜像、Release 触发方式 |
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
