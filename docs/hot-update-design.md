# 活动热更新与链接转草稿：可行性验证与实验方案

> 状态：**实验分支 `experiment/hot-update` 上的 PoC，未合并 master**。
> 目的：验证两个想法在"不自建服务器"前提下能否落地。结论：**都能落地，但第二个有明确边界**。

---

## 结论先行

| 想法 | 可行性 | 关键依据 | 边界 |
|---|---|---|---|
| 1. 客户端活动热更新 | ✅ 完全可行 | GitHub 仓库 + raw 文件当"服务器"；项目已有 `DNF_DEFINITIONS_DIR` + `definition_store` + `reload_activities()` 三件套 | 需客户端首次配置一个 manifest URL；私有仓库要 PAT |
| 2. 活动链接 → JSON 草稿 → 编辑器补全 → 热更新 | ✅ 可行，但分两类 | IDE 活动有线上 `flows` 元数据可自动拉取；普通 HTTP 活动可抓页面猜接口 | 非 IDE 活动只能出"骨架"，业务逻辑必须人工确认；**无法做到零人工全自动** |
| 3. Python 级更新提示客户端 | ✅ 可行 | manifest 里的 `min_client_version` 闸门，客户端版本不足直接拒绝并提示 | 只做"提示"，不做自动替换代码（Windows 下占用文件、回滚风险高） |

---

## 一、热更新设计

### 为什么不需要服务器

GitHub 本身就是静态文件托管 + CDN：

- `raw.githubusercontent.com/<owner>/<repo>/<branch>/definitions/manifest.json` 就是"版本接口"。
- 同一目录下的 `*.json` 就是活动定义文件。
- 发布 = 用 GitHub Contents API 提交文件（PoC 已实现），或手动 `git push` 也行。
- 客户端只发普通 HTTPS GET，无需任何自建后端、无需域名、无需备案。

可选：私有仓库时给客户端一个只读 PAT（fine-grained token，**只授予该仓库 contents:read**）。

### 数据流

```
发布端（你）
  本地定义目录 --hub-publish--> GitHub 仓库 definitions/
                                  ├ manifest.json  (sha256 + version + 版本闸门)
                                  └ *.json

客户端（其他人）
  hub-check  --GET manifest.json--> 对比 sha256 → 打印 add/update/conflict
  hub-apply  --GET 变化的 *.json--> 校验 sha256 → 配置校验 → 备份 → 原子写 → 热重载
                                  └ 版本不足 → 拒绝 + 提示升级客户端
```

### 安全措施（都已实现并测试）

1. **版本闸门**：`manifest.min_client_version` 与每个活动的 `min_client_version`。客户端版本不足 → 拒绝应用，避免新 JSON 用了旧引擎不认识的字段导致静默错误。
2. **sha256 逐文件校验**：下载后与 manifest 对比，不匹配就跳过（防 CDN 污染 / 中间人篡改 / 传输出错）。
3. **配置校验**：写入前用与 UI 保存完全相同的 `config_loader.parse_config_text`，坏配置不落盘。
4. **本地改动保护**：`.hub-state` 记录每个托管文件上次拉取的 sha。若用户用编辑器改过（当前 sha ≠ 记录值），判定为 `conflict` 并跳过，**绝不静默覆盖用户的编辑**。
5. **不删本地独有文件**：manifest 里没有的文件不进入更新计划，更不会被删除。
6. **覆盖前备份**：旧文件复制到 `.hub-backup/<name>.<version>.bak`。
7. **跨平台哈希归一化**：Windows 会把 `\n` 写成 `\r\n`，所有 sha256 计算前统一归一化，否则 Windows 下每次都会误判"本地已修改"。
8. **原子写**：临时文件 + `replace()`，中途失败不留半截 JSON。

### 新增命令

```bash
# 客户端
uv run python -m app.cli hub-check                    # 查看远端差异（只读）
uv run python -m app.cli hub-apply --dry-run          # 预演
uv run python -m app.cli hub-apply --yes              # 实际应用（可脚本化）
uv run python -m app.cli hub-apply                    # 交互式确认

# 发布端（你）
uv run python -m app.cli hub-publish --repo Kylo94/activate-activities

# 链接转草稿
uv run python -m app.cli activity-scaffold --url 'https://...'           # 打印草稿 + TODO 清单
uv run python -m app.cli activity-scaffold --url 'https://...' --save    # 存为本地定义
```

### 配置（`.env`）

```ini
# 客户端
DNF_HUB_MANIFEST_URL=https://raw.githubusercontent.com/Kylo94/activate-activities/main/definitions/manifest.json
# 私有仓库时加只读 token：DNF_HUB_TOKEN=github_pat_xxx

# 发布端
DNF_HUB_REPO=Kylo94/activate-activities
DNF_HUB_TOKEN=github_pat_xxx          # fine-grained PAT，仅该仓库 contents:write
DNF_HUB_BRANCH=main
DNF_HUB_PATH=definitions
DNF_HUB_MIN_CLIENT_VERSION=0.23.0     # 写入 manifest 的客户端闸门
```

---

## 二、活动链接 → JSON 草稿

### 两类活动的本质区别

这是"能自动到什么程度"的关键：

**IDE 活动**（`comm.ams.game.qq.com/ide/page/<id>`）：
- 腾讯的活动描述接口 `.../ide/page/<id>` 会返回 `flows`（每个 flow 的 id 与名称）。
- 项目现有的 `IdeClient.desc()` 已经在用这个接口。
- 因此可以自动生成：code、activity_id、url、时间窗占位、**每个 flow 一个 step（含 flow_id 与中文 label）**。
- 草稿**直接通过配置校验**，可立即在编辑器表单模式打开。剩余 TODO：删掉不需要的 flow、调整顺序、设时间窗、补凭证。

**普通 HTTP 活动**：
- 没有统一元数据接口，只能抓页面 HTML 猜请求地址。
- 生成的是**骨架**：requests 里的 query/claim URL（从 HTML 里的 API 链接猜）、steps 骨架、`extract` 默认取 `iRet`。
- TODO 很多：method/params/headers 要抓包核对、完成判定、时间窗、凭证。**这一步省不掉**——领什么、按什么顺序领、什么算领过，属于业务逻辑，工具无法替你判断。

### 为什么不做"全自动"

诚实的边界：即使最理想的 IDE 活动，工具也只能告诉你"有哪些 flow"，不能告诉你"该领哪个、领几次、什么条件下算成功"。这些要你在单步调试器里逐个验证。PoC 的定位是**把 0→60% 的体力活自动化**，剩下 60%→100% 靠编辑器 + 调试器，这已经是最大的省力点。

### 完整工作流

```
1. 出活动 → 拿到活动链接
2. activity-scaffold --url <链接> --save    → 本地草稿（带 TODO 清单）
3. UI 活动配置页 → 选该文件 → 表单模式补全 → 单步调试器验证
4. hub-publish  → 推到 GitHub（只推你验证过的活动）
5. 其他人 hub-apply → 增量拉取 + 热重载，无需装新客户端
6. 若某活动需要新引擎字段 → 提高 min_client_version → 其他人被提示升级客户端
```

---

## 三、PoC 已验证内容

实验分支上新增：

| 文件 | 内容 |
|---|---|
| `src/app/hub.py` | manifest 解析/生成、版本闸门、差异规划、sha 校验、备份、原子写、热重载、GitHub 发布 |
| `src/app/hub_github.py` | 基于 requests 的 fetch/put 实现（与核心解耦，可注入） |
| `src/app/activities/scaffold.py` | IDE/HTTP 两类草稿生成 + TODO 清单 |
| `src/app/core/constants.py` | 修复版本兜底漂移（0.18.0 → 从 pyproject.toml 读取） |
| `src/app/config.py` / `.env.example` | 新增 7 个 `DNF_HUB_*` 配置 |
| `src/app/cli.py` | 新增 4 个命令 |
| `tests/test_hub.py` / `tests/test_scaffold.py` | 16 个离线测试（全程 fake fetch，不联网） |

验证结果：**229 passed / ruff clean / mypy 68 files clean**。

---

## 四、落地前还需做的事（不在本 PoC 范围）

1. **建远端仓库**：如 `Kylo94/activate-activities`，传 `manifest.json` + 定义文件；客户端一律配 public 即可免 token。
2. **UI 入口**：把 hub-check/apply/scaffold 做成按钮（后端逻辑已就绪，目前只有 CLI）。
3. **CI 自动发布**：GitHub Actions 在主仓库活动定义变更时自动同步到活动仓库（也可继续手动 `hub-publish`）。
4. **客户端版本升级引导**：`min_client_version` 命中时，除了打印提示，可附 release 下载链接。
5. **回滚能力**：PoC 有备份，但没做 `hub-rollback` 命令（可从 `.hub-backup/` 手动恢复）。

---

## 五、风险与取舍

- **GitHub 是单点**：仓库被删/改私有，所有客户端更新失效。建议活动仓库独立、开 issue 通知、定期本地备份。
- **raw.githubusercontent.com 在国内可能不稳定**：可加 CDN 镜像地址作为备用 manifest URL（改配置即可，代码无需改）。
- **自动更新活动 = 自动执行外部代码（JSON 配置驱动）**：虽然不是 Python 代码，但恶意 JSON 可以让客户端请求任意 URL。sha256 只保证"与 manifest 一致"，不保证"manifest 可信"——**所以活动仓库的写权限必须只掌握在你手里**，客户端用 public 只读。
