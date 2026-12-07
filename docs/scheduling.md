# 定时执行指南

本助手是"手动跑一次"的工具，但你大概率希望它每天自动领取。本文给出三种定时方式，
按你的运行环境选一种即可。三者都基于同一个 CLI 命令 `run --all`（执行所有账号的启用活动），
因此登录态、运行记录、活动开关的语义与手动执行完全一致。

> 无论哪种方式，都先确认两件事：
> 1. 已用 `qr-login` / `import-cookie` 导入登录态，且 `activity-enable` 启用了目标活动；
> 2. 登录态会过期（skey 几小时到一天）。若已保存 QQ 密码且登录方式为 `hybrid` / `auto_login`，执行前预检会先后台账密重登；失败则给出重登引导。未保存密码时需**定期重新扫码**（见文末说明）。

---

## 方式一：宿主机系统 cron / 任务计划（最简单）

适合 CLI 本地运行（Windows 用「任务计划程序」，Linux/macOS 用 crontab）。

**Linux / macOS（crontab）**：

```bash
# 编辑当前用户的 crontab
crontab -e

# 每天北京时间 08:00 执行（假设项目在 ~/projects/activate-helper）
0 8 * * * cd ~/projects/activate-helper && NO_PROXY='*' uv run python -m app.cli run --all >> ~/dnf-helper.log 2>&1
```

**Windows（任务计划程序）**：

- 程序：`C:\path\to\uv.exe`
- 参数：`run python -m app.cli run --all`
- 起始位置（工作目录）：`D:\Workspace\Documents\projects\activate-helper`
- 触发器：每天 08:00
- 建议在「条件」里取消"只有在计算机使用交流电源时才启动"，否则笔记本可能不执行。

这种方式下，日志写到重定向文件（`>> xxx.log 2>&1`），随时 `tail -f` 查看。

---

## 方式二：Docker + ofelia 定时容器

适合已经用 Docker 部署的场景。仓库提供 `docker-compose.cron.yml` 作为示例；镜像由 GitHub Actions 推送到 Docker Hub（`kylo94c/activate_helper`），不本地构建：

```bash
# 1. 确保 .env 配好（含 DNF_SECRET_KEY）
# 2. 拉取镜像
docker compose -f docker-compose.cron.yml pull
# 3. 首次准备：初始化数据库并扫码登录
docker compose -f docker-compose.cron.yml --profile setup run --rm setup \
  uv run --no-sync python -m app.cli init
# （扫码登录需进容器交互，或先用宿主机 CLI 对同一个 data 卷完成登录）

# 4. 启动定时调度器
docker compose -f docker-compose.cron.yml up -d
```

`ofelia` 每天 UTC 00:00（北京时间 08:00）启动一次性 dnf-helper 容器执行 `run --all`，跑完自动退出。
定时任务与准备步骤共用命名卷 `dnf-data`，登录态和运行记录是同一份；任务容器带 `--pull=always`，每次都跑 Docker Hub 上的最新镜像。

调整时间：改 `docker-compose.cron.yml` 里的 `OFELIA_JOB_DAILY_SCHEDULE`（标准 5 段 cron，UTC 时区）。

> 注意：ofelia 需要挂载宿主机 `/var/run/docker.sock` 来启动任务容器，
> 这在 Linux/macOS 上开箱即用；Windows Docker Desktop 也支持，但路径是模拟的，
> 若遇到问题，建议优先用「方式一」或「方式三」。

---

## 方式三：GitHub Actions（自托管 runner）

提供 `.github/workflows/daily.yml` 示例。关键点：

- **必须用 self-hosted runner**，不能用 GitHub 托管的 ubuntu runner。
  因为 `data/*.db` 存的是加密登录态，即使加密也不应上传到公开仓库；
  自托管让数据库和 `.env` 始终留在本机。
- 在仓库 `Settings → Actions → Runners` 按提示把 runner 装在项目目录**之外**，
  并确保本机已装 `uv`、已 `uv sync`、已配置 `.env` 且完成一次扫码登录。
- 默认每天 UTC 00:00（北京时间 08:00）执行，也可在 Actions 页面手动触发。

把 workflow 里的 cron 改成你需要的时间即可。

---

## 关于"完全无人值守"

严格来说做不到永久无人值守，因为：

- **QQ skey 会过期**（几小时到一天）。保存了密码时，`hybrid` / `auto_login` 会在预检阶段后台账密重登，
  成功率取决于是否有滑块/短信验证；没有密码或账密失败时仍需扫码——这是腾讯的登录机制，
  没有任何工具能合法地"永久免扫码"；
- 本项目在预检时会明确判定失效并跳过账号（而不是用失效凭证硬刷、制造一堆失败记录），
  同时在 CLI 输出与 Web UI 上给出针对性重登引导（见 [登录流程速查](login-guide.md)）。

因此现实的运维节奏是：**每隔几天重新扫码一次**，其余时间交给定时任务。
如果你跑了几天发现某账号连续跳过，先执行 `verify --account <id>` 看是哪一侧失效，再按引导重登。

---

## 验证定时任务是否生效

不用等到第二天，手动触发一次即可：

```bash
# CLI 方式
uv run python -m app.cli run --all

# 查看结果
uv run python -m app.cli records --limit 20
```

若 `records` 里有新的运行记录，说明命令本身没问题，定时配置只是时间问题。
状态为 `skipped` 的记录表示"已领取/条件未达"等非故障跳过，不计入真实领取数。
