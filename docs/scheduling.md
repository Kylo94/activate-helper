# 定时执行指南

本助手是"手动跑一次"的工具，但你大概率希望它每天自动领取。本文给出两种定时方式，
按你的运行环境选一种即可。两者都基于同一个 CLI 命令 `run --all --catch-up`（执行所有账号的启用活动；今天尚未成功执行过才补跑一次，同一天去重），
因此登录态、运行记录、活动开关的语义与手动执行完全一致。可用 `daily-status` 查看最近 3 天执行记录与今天是否待补跑。

> GitHub Actions 定时形态已暂移除，后续会重新设计；当前保留桌面启动器「定时领取」、CLI 内置 `schedule`、宿主机 cron / systemd 与 Docker ofelia 几种。打包版双击启动器后在左侧「计划任务 → 定时领取 / 启动选项」可直接设置每日执行时间与开机自启；定时领取页会显示当前是否已设置、下次执行时间与已设置的任务列表，并可在列表中取消；同一时间只保留一个每日任务（任务名 `DnfHelperDailyClaim`），重复设置会覆盖原时间。没有启动器（源码运行、Docker、Linux 无桌面）直接用 `schedule` 命令，无需手写 crontab。

> 无论哪种方式，都先确认两件事：
> 1. 已用 `qr-login` / `import-cookie` 导入登录态，且 `activity-enable` 启用了目标活动；
> 2. 登录态会过期（skey 几小时到一天）。自动账密重登暂未启用，执行前预检发现失效时只跳过依赖该渠道的活动并给出重登引导，其他活动照常执行，因此仍建议**定期重新扫码**（见文末说明）。

---

## 方式一：内置 `schedule` 命令（推荐，无启动器环境）

与桌面启动器「定时领取」复用同一套系统任务：Windows 写任务计划程序、macOS 写 launchd、Linux 写当前用户 crontab；到点直接执行 `run --all --catch-up`，不需要保持 Web UI 或终端开着。

```bash
uv run python -m app.cli schedule set --time 08:00   # 设置每天 08:00 自动领取（默认 08:00）
uv run python -m app.cli schedule status              # 查看当前是否已设置及时间
uv run python -m app.cli schedule remove              # 取消定时领取
```

注意：

- 记录的是设置当天的程序路径；移动项目/虚拟环境后重新执行一次 `schedule set`；
- 关机、睡眠或没开机导致错过当天触发时间时：当天再次运行 `run --all --catch-up`（或在面板/托盘点「立即补跑」）会补跑今天；跨天无法补领昨天，同一天不会重复执行；
- 改完可用 `uv run python -m app.cli doctor` 看「定时领取」一行确认；
- 容器内不要用 `schedule`（cron 在容器里不持久），用下方「方式三：Docker + ofelia」。

## 方式二：宿主机系统 cron / 任务计划（手动配置）

适合 CLI 本地运行（Windows 用「任务计划程序」，Linux/macOS 用 crontab）。

**Linux / macOS（crontab）**：

```bash
# 编辑当前用户的 crontab
crontab -e

# 每天北京时间 08:00 执行（假设项目在 ~/projects/activate-helper）
0 8 * * * cd ~/projects/activate-helper && NO_PROXY='*' uv run python -m app.cli run --all --catch-up >> ~/dnf-helper.log 2>&1
```

**Windows（任务计划程序）**：

- 程序：`C:\path\to\uv.exe`
- 参数：`run python -m app.cli run --all --catch-up`
- 起始位置（工作目录）：`D:\Workspace\Documents\projects\activate-helper`
- 触发器：每天 08:00
- 建议在「条件」里取消"只有在计算机使用交流电源时才启动"，否则笔记本可能不执行。

这种方式下，日志写到重定向文件（`>> xxx.log 2>&1`），随时 `tail -f` 查看。

---

## 方式三：Docker + ofelia 定时容器

适合已经用 Docker 部署的场景。仓库提供 `docker-compose.cron.yml` 作为示例；镜像由 GitHub Actions 推送到 Docker Hub（`kylo94c/activate_helper`），不本地构建：

```bash
# 1. 准备 .env（密钥可留空，程序首次运行自动生成）
# 2. 拉取镜像
docker compose -f docker-compose.cron.yml pull
# 3. 首次准备：初始化数据库并扫码登录
docker compose -f docker-compose.cron.yml --profile setup run --rm setup \
  uv run --no-sync python -m app.cli init
# （扫码登录需进容器交互，或先用宿主机 CLI 对同一个 data 卷完成登录）

# 4. 启动定时调度器
docker compose -f docker-compose.cron.yml up -d
```

`ofelia` 每天 UTC 00:00（北京时间 08:00）启动一次性 dnf-helper 容器执行 `run --all --catch-up`，跑完自动退出。
定时任务与准备步骤共用命名卷 `dnf-data`，登录态和运行记录是同一份；任务容器带 `--pull=always`，每次都跑 Docker Hub 上的最新镜像。

调整时间：改 `docker-compose.cron.yml` 里的 `OFELIA_JOB_DAILY_SCHEDULE`（标准 5 段 cron，UTC 时区）。

> 注意：ofelia 需要挂载宿主机 `/var/run/docker.sock` 来启动任务容器，
> 这在 Linux/macOS 上开箱即用；Windows Docker Desktop 也支持，但路径是模拟的，
> 若遇到问题，建议优先用「方式一」。

---

## 无桌面 Linux：systemd 用户单元与 `@reboot` cron

无桌面 Linux / 服务器上常驻 Web UI（开机自启、崩溃自动重启）推荐 systemd 用户单元，仓库提供模板 [`packaging/dnf-helper.service`](../packaging/dnf-helper.service)：

```bash
mkdir -p ~/.config/systemd/user
cp packaging/dnf-helper.service ~/.config/systemd/user/dnf-helper.service
# 按实际路径修改 WorkingDirectory / ExecStart / Environment 后：
systemctl --user daemon-reload
systemctl --user enable --now dnf-helper.service
sudo loginctl enable-linger "$USER"   # 未登录桌面也随开机启动
journalctl --user -u dnf-helper.service -f
```

没有 systemd 的环境（精简容器、WSL1 等）可用 `@reboot` cron 拉起 Web UI（只启动服务，**不要**用它跑 `run --all`，定时领取请用上面的 `schedule` 或 ofelia）：

```bash
crontab -e
# 追加一行（路径按实际项目位置修改）：
@reboot sleep 15 && cd ~/projects/activate-helper && .venv/bin/python -m app.cli ui --host 127.0.0.1 --port 8080 >> ~/dnf-helper.log 2>&1
```

`schedule set` 在无桌面 Linux 写的是当前用户 crontab（到点执行 `run --all --catch-up`），与 `@reboot` 拉起 Web UI 互不影响。出问题时先运行 `uv run python -m app.cli doctor` 看定时任务、数据目录、授权、内核与端口状态。

## 关于"完全无人值守"

严格来说做不到永久无人值守，因为：

- **QQ skey 会过期**（几小时到一天）。自动账密重登暂未启用，预检发现失效时只跳过依赖 skey 的活动并给出重登引导，
  仍需定期扫码——这是腾讯的登录机制，没有任何工具能合法地"永久免扫码"；
- 本项目在预检时按活动所需渠道明确判定失效并只拦对应活动（而不是用失效凭证硬刷、制造一堆失败记录，也不连带停掉不依赖 skey 的道聚城/论坛/心悦/助手活动），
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
