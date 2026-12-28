# 配置与安全

返回 [README](../README.md)。

## 环境变量

所有配置通过 `DNF_` 前缀的环境变量读取；环境变量优先级高于 `.env` 文件。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `DNF_SECRET_KEY` | 空（留空自动生成） | 登录态加密密钥；留空时首次启动自动生成并保存到数据库同目录的 `secret.key`，后续复用。显式填写需至少 16 位、非占位值 |
| `DNF_TIMEZONE` | `Asia/Shanghai` | 业务时区，用于「今天/本月」判定与时间窗口 |
| `DNF_DATABASE_URL` | 源码：项目根 `data/dnf_helper_local.db`；打包版：`~/.dnf-helper/dnf_helper_local.db` | SQLite 路径 |
| `DNF_USER_DATA_DIR` | 空（源码用项目 `data/`，打包版用 `~/.dnf-helper/`） | 数据根目录（数据库、密钥、登录态、活动定义、热更新与浏览器 profile）；打包版也可在启动器「诊断 → 数据目录」点「更改目录并迁移」，偏好写入 `launcher-prefs.json` 的 `data_dir` 并自动设置该变量；选中的文件夹仅作存放位置，数据会放进其下新建的 `.dnf-helper` 子目录，不与原有文件混合；另有「修改目录」/ `data-set-dir` 只重新指定目录而不复制旧数据，用于选错位置后修正 |
| `DNF_DEFINITIONS_DIR` | 空（用内置定义） | 自定义活动定义目录；容器/打包版建议指向持久卷 |
| `DNF_SHARE_RELAY_HOST` | 空（自动探测本机网卡 IP + 回填端口） | 扫码回填的中间页访问地址，如 `192.168.1.9:8081` |
| `DNF_SHARE_RELAY_PORT` | `0`（UI 端口 + 1，如 `8081`） | 扫码回填专用监听端口：Web UI 只监听回环时，会自动在 `0.0.0.0` 上额外起一个只提供 `/share-relay` 与 `/api/share-relay/submit` 的小监听（不暴露任何 UI 页面）；用 `--host 0.0.0.0` 或 Docker 部署时直接复用主服务端口，无需设置 |
| `DNF_HELPER_APP_SCHEME` | 空（用官方三国活动页 scheme） | 扫码回填页唤起助手 App 的自定义链接 |
| `DNF_HELPER_QR_TRUST_ENV` | `false` | 助手与 QQ 主态两条纯 HTTP 扫码是否走系统代理；默认关闭避免代理干扰腾讯直连，仅代理环境需要开启 |
| `DNF_LICENSE_SERVER_URL` | `https://kylols.top` | 授权与活动包/客户端热更新服务地址；本地调试可覆盖 |
| `DNF_LICENSE_SYNC_ON_START` | `true` | 启动时是否自动同步授权与活动包（首页更新检测与手动同步仍可用） |
| `DNF_APP_UPDATE_DIR` | 空（`<数据目录>/app_update/`） | 客户端热更新覆盖层目录，由 `app_update_boot` 在导入 `app` 前读取；`vN` 版本目录按数字只保留当前生效版 + 1 个回退版 |
| `DNF_APP_NAME` | `dnf-helper` | 应用名（内部使用） |
| `DNF_IN_DOCKER` | 空 | 由 `docker-compose.yml` 设为 `1`，UI 据此切换容器模式（二维码投屏、禁用账密登录） |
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

**执行结果通知**：开启 `.env` 里的 `DNF_WEBHOOK_ENABLED=true` 并填入 `DNF_WEBHOOK_URL` 后，每次 `run` 结束会推送一条汇总（成功/跳过/失败数 + 每项明细）。支持企业微信群机器人、钉钉群机器人（加签填 `DNF_WEBHOOK_SECRET`）、Telegram Bot 和自建服务（通用 JSON `{"title","text"}`）；`auto` 会按 URL 自动识别平台。通知失败不会影响领取结果。配合定时执行（见 [定时执行指南](scheduling.md)）可在每天领取后自动收到汇报。

## 安全说明

- 工具默认只在本机运行；Web UI 默认监听 `127.0.0.1:8080`。需要 Docker / 局域网访问时显式传 `--host 0.0.0.0`，此时**自动启用访问口令鉴权**：可在 `.env` 配置 `DNF_WEB_AUTH_PASSWORD`，留空则首次启动自动生成随机口令写入数据目录 `web_auth.json` 并打印在启动日志中（登录页输入该口令即可，会话 cookie 7 天有效）。默认回环监听时，为让手机扫码回填仍可用，会在 `0.0.0.0` 的「UI 端口 + 1」（默认 8081，可用 `DNF_SHARE_RELAY_PORT` 指定）上额外起一个仅含回填两条路由的小监听，其余路径一律 404，完整 Web UI 仍只在本机可访问。**请不要直接暴露到公网**，对外仍建议配合防火墙/反代与 HTTPS。CLI 命令本身不开放任何端口。
- Web 会话 cookie 的签名密钥与登录态加密主密钥 `DNF_SECRET_KEY` **独立派生**；即使会话 cookie 被伪造，也不等于拿到凭证解密密钥。
- `skey`、`openid`、`access_token` 和完整 Cookie 经加密密钥派生后入库。密钥默认由程序首次运行自动生成，存到数据库同目录的 `secret.key`（源码版 `data/secret.key`、打包版 `~/.dnf-helper/secret.key`、Docker `/data/secret.key`），权限仅当前用户可读写；也可在 `.env` 里用 `DNF_SECRET_KEY` 显式指定。
- **密钥文件要与数据库一起备份/迁移**：只搬数据库不搬 `secret.key`，已保存的登录态会因无法解密而全部失效，需重新导入。
- 不要把 `.env`、`data/` 或数据库文件提交到版本库（已配置 gitignore）。
- 不要在公共电脑上保存他人账号登录态。
- 登录态失效后重新扫码或导入，不要复用过期 Cookie。
