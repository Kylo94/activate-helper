# 常见问题

返回 [README](../README.md)。

## 启动提示 `DNF_SECRET_KEY`

密钥缺失、过短或仍是占位值。生成随机字符串写入 `.env`；注意更换密钥会使旧登录态失效。

## 扫码后没有保存账号

确认浏览器中已完成登录且 Cookie 中存在 `uin`。若只生成了 QC 凭证而没有 `uin/skey`，改用 `import-cookie` 手动导入。

## 提示「请先绑定大区」

这是账号状态问题，不是登录态失效。打开对应活动页，用同一个 QQ 登录并绑定 DNF 大区/角色，再重新执行。若已绑定道聚城角色，工具会尝试自动完成活动页绑定。

## 执行时报登录态失效

```bash
uv run python -m app.cli verify --account <账号ID>
```

若保存了 QQ 密码且为 `hybrid` / `auto_login`，可先试「一键扫码重登」让系统自动恢复；否则按提示重新扫码或重新导入 Cookie。详见 [登录流程速查](login-guide.md)。

## 活动显示「当前不在活动开放时间」

JSON 的 `time_windows` 没覆盖当前日期。时间窗口按 `DNF_TIMEZONE` 判定，确认时区设置和活动实际开放期。

## 想换数据库位置

```bash
export DNF_DATABASE_URL=sqlite:///./data/another.db
uv run python -m app.cli init
```

## 活动配置怎么改

推荐直接用 Web UI 的「活动设置」页编辑（校验 + 保存即生效 + 单步调试），详见 [活动配置与单步调试（UI）](web-ui.md#活动配置与单步调试ui)。编辑器各区块怎么填、如何从零做一个活动，见 [活动配置编辑器使用教程](activity-editor.md)。

手写配置请看 [活动配置文档](activity-config.md)：包含全部顶层字段、四种步骤类型、变量系统、条件操作符、循环与提前跳出、完成码语义，以及从旧版活动迁移的具体做法。
