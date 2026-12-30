# ruff: noqa: E501  —— 下方 CSS 字符串包含长行样式规则，折行会破坏样式语义
"""UI 主题：统一配色、渐变、卡片与终端风日志样式。

集中管理所有视觉样式，通过 :func:`inject` 在页面构建时注入一次 CSS。
配色参考现代仪表盘：靛蓝主色 + 柔和中性灰 + 语义状态色，亮/暗双主题。

设计原则：
- 用 CSS 变量承载颜色，深浅主题只覆盖变量，组件类名保持不变。
- 卡片/徽章/日志等复用语义 class，页面层只写结构不写颜色。
"""

from __future__ import annotations

import json
from pathlib import Path

from nicegui import ui

# 主色板（NiceGUI/Quasar 语义色）—— 与桌面启动器统一为同一套蓝
PRIMARY = "#2563EB"
SECONDARY = "#00B8A9"
ACCENT = "#F5A524"
POSITIVE = "#16A34A"
NEGATIVE = "#EF4444"
WARNING = "#F59E0B"
INFO = "#3B82F6"

_CSS = """
<style>
:root {
  --ah-primary: #2563EB;
  --ah-primary-soft: rgba(37,99,235,.12);
  --ah-secondary: #00B8A9;
  --ah-accent: #F5A524;
  --ah-positive: #16A34A;
  --ah-negative: #EF4444;
  --ah-warning: #F59E0B;
  --ah-caution: #EA580C;
  --ah-info: #3B82F6;
  --ah-bg: #F5F7FB;
  --ah-surface: #FFFFFF;
  --ah-surface-2: #F8FAFF;
  --ah-border: #E2E8F0;
  --ah-text: #1E293B;
  --ah-text-dim: #64748B;
  --ah-shadow: 0 1px 2px rgba(15,23,42,.04), 0 10px 28px -14px rgba(15,23,42,.18);
  --ah-shadow-hover: 0 2px 6px rgba(15,23,42,.06), 0 22px 44px -18px rgba(37,99,235,.28);
  --ah-radius: 18px;
}
/* NiceGUI 切换暗色时 body 挂载的是 body--dark（Quasar），不是 nicegui-dark-mode；
   同时保留旧选择器作兜底，确保 --ah-* 变量随主题一起切到暗色。 */
body.body--dark, body.nicegui-dark-mode, .nicegui-dark-mode {
  --ah-primary: #60A5FA;
  --ah-primary-soft: rgba(96,165,250,.16);
  --ah-secondary: #2DD4BF;
  --ah-accent: #FBBF24;
  --ah-positive: #4ADE80;
  --ah-negative: #F87171;
  --ah-warning: #FBBF24;
  --ah-caution: #FB923C;
  --ah-info: #60A5FA;
  --ah-bg: #0E1120;
  --ah-surface: #191E33;
  --ah-surface-2: #212841;
  --ah-border: #2E3552;
  --ah-text: #E8EBF7;
  --ah-text-dim: #9AA3C0;
  --ah-shadow: 0 1px 2px rgba(0,0,0,.3), 0 12px 30px -12px rgba(0,0,0,.5);
  --ah-shadow-hover: 0 4px 10px rgba(0,0,0,.35), 0 22px 48px -16px rgba(96,165,250,.3);
}

/* 全局背景与字体 */
body {
  background:
    radial-gradient(1100px 520px at 8% -8%, color-mix(in srgb, var(--ah-primary) 10%, transparent), transparent 62%),
    radial-gradient(900px 480px at 96% 0%, color-mix(in srgb, var(--ah-secondary) 8%, transparent), transparent 60%),
    var(--ah-bg) !important;
  background-attachment: fixed !important;
  color: var(--ah-text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
               "Microsoft YaHei", Roboto, sans-serif;
  -webkit-font-smoothing: antialiased;
  text-rendering: optimizeLegibility;
}
.ah-page { padding: 24px clamp(16px, 4vw, 44px) 44px; max-width: 1480px; margin: 0 auto; }

/* 顶部渐变导航 */
.ah-header {
  background:
    radial-gradient(760px 240px at 88% -10%, rgba(196,181,253,.38), transparent 72%),
    radial-gradient(520px 210px at 6% 120%, rgba(125,211,252,.32), transparent 70%),
    linear-gradient(118deg, #0EA5E9 0%, #3B82F6 40%, #6366F1 76%, #8B5CF6 100%) !important;
  color: #fff !important;
  border-bottom: 1px solid rgba(255,255,255,.18);
  box-shadow: 0 12px 32px -14px rgba(79,70,229,.55), 0 2px 0 rgba(255,255,255,.08) inset !important;
  padding: 12px clamp(14px, 2.4vw, 28px) 14px !important;
  margin-bottom: 16px !important;
}
/* 单行顶栏：品牌 / 页签 / 工具区垂直居中，同一水平线 */
.ah-header-bar {
  flex-wrap: nowrap !important;
  min-height: 60px;
  align-items: center;
}
.ah-header-brand { flex: 0 0 auto; }
/* 页签占满品牌与工具区之间的空间并水平居中，不再贴左 */
.ah-header-tabs { align-self: center; flex: 1 1 auto; justify-content: center !important; }
.ah-header-tools { flex: 0 0 auto; }
@media (max-width: 1180px) {
  .ah-header-bar { flex-wrap: wrap !important; row-gap: 8px; }
  .ah-header-tabs { order: 3; width: 100%; flex: 1 1 100%; justify-content: center !important; }
  .ah-header-tools { margin-left: auto; }
}
.ah-brand-mark {
  width: 40px; height: 40px; border-radius: 13px; flex: none;
  display: inline-flex !important; align-items: center; justify-content: center;
  background: linear-gradient(145deg, rgba(255,255,255,.28), rgba(255,255,255,.08));
  border: 1px solid rgba(255,255,255,.3);
  box-shadow: 0 6px 16px -6px rgba(0,0,0,.35), inset 0 1px 0 rgba(255,255,255,.25);
  backdrop-filter: blur(10px);
}
.ah-header .q-tab, .ah-header .q-btn { color: rgba(255,255,255,.92) !important; }
.ah-brand-title { font-size: 1.28rem; font-weight: 800; letter-spacing: .4px; line-height: 1.2; }
.ah-brand-sub { font-size: .72rem; opacity: .74; letter-spacing: .3px; }
.ah-header-chip {
  background: rgba(255,255,255,.14) !important;
  color: #fff !important; border-radius: 999px;
  padding: 3px 11px; font-size: .72rem; font-weight: 600;
  border: 1px solid rgba(255,255,255,.2);
  backdrop-filter: blur(10px);
}
.ah-run-account-btn { min-width: 190px; text-transform: none; }
.ah-badge-run-summary { background: rgba(127,127,127,.14); }
.ah-header-health { cursor: pointer; text-transform: none; font-weight: 500; }
.ah-header-health:hover { background: rgba(255,255,255,.28) !important; }
.ah-header-clock {
  font-family: "Bahnschrift", "DIN Alternate", "HarmonyOS Sans SC",
               "Segoe UI", "Consolas", monospace;
  font-size: 1.45rem; font-weight: 600; line-height: 1;
  font-variant-numeric: tabular-nums; letter-spacing: 2.5px;
  padding: 5px 14px !important; background: rgba(255,255,255,.16) !important;
  border: 1px solid rgba(255,255,255,.28);
  text-shadow: 0 1px 10px rgba(255,255,255,.35);
}
.ah-header .q-switch { color: #fff !important; }
.ah-header-account { width: 180px; }
.ah-header .ah-header-account .q-field__native,
.ah-header .ah-header-account .q-field__label,
.ah-header .ah-header-account .q-field__control:before { color: #fff !important; }
.ah-header .ah-header-account .q-field__control:before { border-color: rgba(255,255,255,.5) !important; }
.ah-header .ah-header-account .q-icon { color: #fff !important; }
.ah-tabs .q-tab {
  text-transform: none; font-weight: 600; letter-spacing: .2px;
  min-height: 46px; padding: 0 18px; border-radius: 12px 12px 0 0;
  transition: background .18s ease, color .18s ease;
}
.ah-tabs .q-tab:hover { background: var(--ah-primary-soft); }
.ah-tabs .q-tab--active { color: var(--ah-primary) !important; }
.ah-tabs .q-tab__indicator { height: 3px; border-radius: 3px 3px 0 0; background: var(--ah-primary) !important; }
/* 页签：紧凑药丸，选中白底收窄并拉开间距，切换时不会视觉粘连 */
.ah-header .ah-tabs { gap: 22px; }
.ah-header .ah-tabs .q-tab {
  min-height: 38px; min-width: 88px; padding: 0 16px;
  justify-content: center; border-radius: 10px;
  color: rgba(255,255,255,.8) !important;
  transition: background .18s ease, color .18s ease, box-shadow .18s ease, transform .18s ease;
}
.ah-header .ah-tabs .q-tab .q-tab__content { min-width: 0; }
.ah-header .ah-tabs .q-tab:hover {
  background: rgba(255,255,255,.16) !important; color: #fff !important;
}
.ah-header .ah-tabs .q-tab--active {
  background: rgba(255,255,255,.95) !important; color: #4338CA !important;
  box-shadow: 0 5px 14px -7px rgba(30,27,75,.55), inset 0 1px 0 #fff;
}
.ah-header .ah-tabs .q-tab--active .q-icon { color: #4F46E5 !important; }
.ah-header .ah-tabs .q-tab__indicator { display: none; }

/* 通用卡片 */
.ah-card {
  background: var(--ah-surface) !important;
  border: 1px solid color-mix(in srgb, var(--ah-border) 88%, transparent);
  border-radius: var(--ah-radius) !important;
  box-shadow: var(--ah-shadow) !important;
  transition: transform .18s ease, box-shadow .18s ease, border-color .18s ease;
}
.ah-card:not(.ah-activity-card):not(.ah-account-panel):hover {
  border-color: color-mix(in srgb, var(--ah-primary) 22%, var(--ah-border));
}
.ah-card-hover:hover {
  transform: translateY(-2px);
  box-shadow: var(--ah-shadow-hover) !important;
  border-color: var(--ah-primary);
}
.ah-title { font-size: 1.22rem; font-weight: 800; color: var(--ah-text); letter-spacing: -.01em; }
.ah-section-title {
  font-size: .95rem; font-weight: 700; color: var(--ah-text);
  display: flex; align-items: center; gap: 8px;
  letter-spacing: -.005em;
}
.ah-section-title::before {
  content: ""; width: 4px; height: 17px; border-radius: 4px;
  background: linear-gradient(180deg, var(--ah-primary), var(--ah-secondary));
  box-shadow: 0 0 10px color-mix(in srgb, var(--ah-primary) 40%, transparent);
}
.ah-muted { color: var(--ah-text-dim); }
.ah-scroll-area { overflow-y: auto; overflow-x: hidden; min-height: 0; }
/* 通用设置弹窗：多选排序（拖动左侧手柄调整兑换优先级） */
/* 设置弹窗字段列：除兑换列表外的常驻设置不参与滚动，列表独占剩余空间并内部滚动 */
.ah-settings-fields > * { flex: 0 0 auto; }
.ah-sort-list {
  display: flex; flex-direction: column; gap: 4px;
  flex: 1 1 auto; min-height: 72px;
  max-height: min(40vh, 360px); overflow-y: auto; overflow-x: hidden; padding-right: 4px;
}
.ah-settings-fields > .ah-sort-list { flex: 1 1 auto; }
.ah-sort-item {
  display: flex; align-items: flex-start; gap: 2px; width: 100%; flex: none;
  border: 1px solid transparent; border-radius: 10px; padding: 2px 4px;
  background: var(--ah-surface-2);
  transition: background .15s ease, border-color .15s ease;
}
.ah-sort-item:hover { background: var(--ah-primary-soft); }
.ah-sort-item.is-dragging { opacity: .45; border-style: dashed; border-color: var(--ah-border); }
.ah-sort-item.is-drop-target { border-color: var(--ah-primary); background: var(--ah-primary-soft); }
.ah-sort-handle {
  display: inline-flex; align-items: center; justify-content: center; flex: none;
  width: 22px; height: 28px; color: var(--ah-text-dim); cursor: grab;
  border-radius: 6px; transition: color .15s ease, background .15s ease;
}
.ah-sort-handle:hover { color: var(--ah-text); background: var(--ah-surface); }
.ah-sort-handle:active { cursor: grabbing; }
.ah-sort-handle.is-disabled { pointer-events: none; opacity: .35; }
.ah-divider { border-color: var(--ah-border) !important; }

/* 统计小卡 */
.ah-stat {
  --ah-tone: var(--ah-primary);
  position: relative; overflow: hidden;
  background: linear-gradient(135deg, color-mix(in srgb, var(--ah-tone) 9%, var(--ah-surface)) 0%, var(--ah-surface) 68%) !important;
  border: 1px solid color-mix(in srgb, var(--ah-tone) 18%, var(--ah-border));
  border-radius: 15px; padding: 13px 18px 12px; min-width: 122px;
  box-shadow: 0 1px 2px rgba(15,23,42,.03), 0 10px 22px -16px rgba(15,23,42,.25);
  transition: transform .18s ease, box-shadow .18s ease;
}
.ah-stat:hover { transform: translateY(-2px); box-shadow: var(--ah-shadow) !important; }
.ah-stat::before {
  content: ""; position: absolute; left: 0; top: 13px; bottom: 13px;
  width: 3px; border-radius: 0 3px 3px 0; background: var(--ah-tone);
}
.ah-stat-value { font-size: 1.72rem; font-weight: 800; line-height: 1; color: var(--ah-tone); font-variant-numeric: tabular-nums; letter-spacing: -.02em; }
.ah-stat-label { font-size: .72rem; color: var(--ah-text-dim); margin-top: 5px; font-weight: 600; }
.ah-stat-primary { --ah-tone: var(--ah-primary); }
.ah-stat-positive { --ah-tone: var(--ah-positive); }
.ah-stat-warning { --ah-tone: var(--ah-warning); }
.ah-stat-negative { --ah-tone: var(--ah-negative); }
.ah-relogin-hint {
  color: var(--ah-warning);
  background: color-mix(in srgb, var(--ah-warning) 10%, transparent);
  border-left: 3px solid var(--ah-warning);
  padding: 6px 10px;
  border-radius: 4px;
  line-height: 1.5;
}

/* 徽章 / 状态标签 */
.ah-badge {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 2px 10px; border-radius: 999px; font-size: .72rem; font-weight: 600;
  background: color-mix(in srgb, var(--ah-surface-2) 82%, var(--ah-surface));
  color: var(--ah-text-dim);
  border: 1px solid color-mix(in srgb, var(--ah-border) 80%, transparent);
  white-space: nowrap; line-height: 1.5;
}
.ah-badge-primary { background: var(--ah-primary-soft); color: var(--ah-primary); border-color: transparent; }
.ah-badge-positive { background: rgba(22,163,74,.13); color: var(--ah-positive); border-color: transparent; }
.ah-badge-negative { background: rgba(239,68,68,.13); color: var(--ah-negative); border-color: transparent; }
.ah-badge-warning { background: rgba(245,158,11,.15); color: var(--ah-warning); border-color: transparent; }
.ah-badge-caution {
  background: color-mix(in srgb, var(--ah-caution) 16%, transparent);
  color: var(--ah-caution);
  border-color: transparent;
}
.ah-badge-info { background: rgba(59,130,246,.13); color: var(--ah-info); border-color: transparent; }

/* 工作台活动抽屉：卡片默认收起，标题给出概况，展开才占页面高度 */
.ah-activity-drawer {
  background: var(--ah-surface) !important;
  border: 1px solid var(--ah-border);
  border-radius: var(--ah-radius) !important;
  box-shadow: var(--ah-shadow) !important;
}
.ah-activity-drawer > .q-expansion-item__container > .q-item {
  min-height: 52px; font-weight: 700; padding: 0 16px;
  background: linear-gradient(90deg, color-mix(in srgb, var(--ah-primary) 7%, transparent), transparent 62%);
  border-radius: var(--ah-radius) var(--ah-radius) 0 0;
}
.ah-activity-drawer > .q-expansion-item__container > .q-item .q-item__label {
  font-size: .98rem; letter-spacing: -.01em;
}
.ah-activity-drawer .q-expansion-item__content { padding-top: 2px; }

/* 活动列表内的勾选工具条：分段胶囊按钮，替代原先简陋的纯文字按钮 */
.ah-activity-toolbar { padding: 2px 2px 0; }
.ah-toolbar-title {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: .74rem; font-weight: 700; letter-spacing: .08em;
  color: var(--ah-text-dim);
}
.ah-toolbar-title::before {
  content: ""; width: 6px; height: 6px; border-radius: 50%;
  background: var(--ah-primary); box-shadow: 0 0 0 3px var(--ah-primary-soft);
}
.ah-select-group {
  display: inline-flex; align-items: center; gap: 2px;
  padding: 3px; border-radius: 999px;
  background: var(--ah-surface-2);
  border: 1px solid color-mix(in srgb, var(--ah-border) 90%, transparent);
  box-shadow: inset 0 1px 2px rgba(15,23,42,.05);
}
.ah-select-group .ah-select-btn {
  min-height: 28px !important; padding: 0 12px !important;
  border-radius: 999px !important;
  font-size: .74rem !important; font-weight: 600 !important;
  color: var(--ah-text-dim) !important;
  background: transparent !important; box-shadow: none !important;
  transition: background .16s ease, color .16s ease, transform .12s ease;
}
.ah-select-group .ah-select-btn .q-icon { font-size: 15px; }
.ah-select-group .ah-select-btn:hover {
  color: var(--ah-primary) !important;
  background: var(--ah-primary-soft) !important;
}
.ah-select-group .ah-select-btn:active { transform: scale(.96); }

/* 工作台活动分区：已启用在上、未启用在下，中间一条横向分隔线；标记极淡，不抢卡片视觉 */
.ah-activity-columns { display: flex; flex-direction: column; align-items: stretch; gap: 16px; }
.ah-activity-col { display: flex; flex-direction: column; gap: 8px; width: 100%; }
.ah-activity-col-caption {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: .72rem; font-weight: 700; letter-spacing: .08em;
  color: var(--ah-text-dim); opacity: .9; padding-left: 2px;
}
.ah-activity-col-caption::before {
  content: ""; width: 6px; height: 6px; border-radius: 50%;
  background: var(--ah-primary); box-shadow: 0 0 0 3px var(--ah-primary-soft);
}
.ah-activity-col-sep {
  flex: 0 0 1px; align-self: stretch; width: 100%;
  background: var(--ah-border); opacity: .7;
}

/* 工作台活动卡片：所有卡片同尺寸，卡面只放结论，详情按需弹窗 */
.ah-activity-grid {
  display: grid; gap: 12px;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  grid-auto-rows: minmax(150px, auto);
}
.ah-activity-card {
  position: relative; overflow: hidden;
  height: 100%; box-sizing: border-box; min-width: 0;
  background: linear-gradient(180deg, var(--ah-surface) 0%, color-mix(in srgb, var(--ah-surface-2) 62%, var(--ah-surface)) 100%) !important;
  border: 1px solid color-mix(in srgb, var(--ah-border) 82%, transparent);
  border-left: 3px solid var(--ah-border);
  border-radius: 16px !important;
  padding: 13px 14px 12px;
  display: flex; flex-direction: column; gap: 8px;
  box-shadow: 0 1px 2px rgba(15,23,42,.03), 0 10px 24px -18px rgba(15,23,42,.35) !important;
  transition: transform .18s ease, box-shadow .18s ease, border-color .18s ease;
}
.ah-activity-card:hover {
  transform: translateY(-2px);
  border-color: color-mix(in srgb, var(--ah-primary) 28%, var(--ah-border));
  box-shadow: 0 2px 4px rgba(15,23,42,.04), 0 20px 38px -20px rgba(37,99,235,.38) !important;
}
.ah-activity-card.is-success { border-left-color: var(--ah-positive); }
.ah-activity-card.is-skipped { border-left-color: var(--ah-warning); }
.ah-activity-card.is-warning { border-left-color: var(--ah-caution); }
.ah-activity-card.is-failed  { border-left-color: var(--ah-negative); }
.ah-activity-card.is-off     { border-left-color: color-mix(in srgb, var(--ah-text-dim) 45%, var(--ah-border)); }
.ah-activity-card.is-running {
  border-color: var(--ah-info) !important;
  border-left-color: var(--ah-info) !important;
  box-shadow: 0 0 0 2px var(--ah-primary-soft), var(--ah-shadow) !important;
}
.ah-activity-card.ah-archived {
  border-left-color: var(--ah-text-dim);
  opacity: .58;
  filter: grayscale(.9);
}
/* 执行进度：浅色填充从左到右扫满卡片 + 底部进度条，终态颜色即任务结果 */
.ah-card-run-host { position: absolute; inset: 0; pointer-events: none; z-index: 0; }
.ah-card-run { position: absolute; inset: 0; pointer-events: none; }
.ah-card-fill {
  position: absolute; inset: 0 auto 0 0; opacity: .16;
  background: var(--ah-info);
  transition: width .38s ease, background-color .25s ease;
}
.ah-card-bar {
  position: absolute; left: 0; right: 0; bottom: 0; height: 4px;
  background: transparent;
}
.ah-card-bar > div {
  height: 100%; background: var(--ah-info);
  transition: width .38s ease, background-color .25s ease;
}
.ah-card-run[data-status="success"] .ah-card-fill,
.ah-card-run[data-status="success"] .ah-card-bar > div { background: var(--ah-positive); }
.ah-card-run[data-status="skipped"] .ah-card-fill,
.ah-card-run[data-status="skipped"] .ah-card-bar > div,
.ah-card-run[data-status="stopped"] .ah-card-fill,
.ah-card-run[data-status="stopped"] .ah-card-bar > div { background: var(--ah-warning); }
.ah-card-run[data-status="blocked"] .ah-card-fill,
.ah-card-run[data-status="blocked"] .ah-card-bar > div { background: var(--ah-caution); }
.ah-card-run[data-status="failed"] .ah-card-fill,
.ah-card-run[data-status="failed"] .ah-card-bar > div,
.ah-card-run[data-status="error"] .ah-card-fill,
.ah-card-run[data-status="error"] .ah-card-bar > div { background: var(--ah-negative); }
.ah-activity-card > .ah-activity-head,
.ah-activity-card > .ah-activity-meta,
.ah-activity-card > .ah-activity-actions { position: relative; z-index: 1; }
/* 批量领取：仅「未领取（排队等待）」的卡片内容高斯模糊并叠加等待动画；
   当前正在领取与已经领取结束的卡片保持清晰，一眼区分未领取/领取中/已结束。
   标题区（活动名称、标签、状态徽章、明细按钮）始终留在模糊层之上；
   等待动画通过 is-waiting 提到最上层，遮罩透明不挡标题。 */
.ah-activity-card > :not(.ah-card-run-host) { transition: filter .32s ease; }
.ah-activity-card.is-run-blurred > :not(.ah-card-run-host):not(.ah-activity-head) {
  filter: blur(2.5px);
  pointer-events: none;
}
.ah-card-run-host.is-waiting { z-index: 2; }
.ah-card-wait {
  position: absolute; inset: 0;
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 6px; pointer-events: none;
  color: var(--ah-primary); font-size: .74rem; font-weight: 700;
  text-shadow: 0 1px 2px var(--ah-surface);
}
.ah-card-spinner {
  width: 22px; height: 22px; border-radius: 50%;
  border: 2px solid color-mix(in srgb, var(--ah-primary) 22%, transparent);
  border-top-color: var(--ah-primary);
  animation: ah-card-spin .8s linear infinite;
}
@keyframes ah-card-spin { to { transform: rotate(360deg); } }
.ah-activity-head-right {
  flex: 0 0 auto; align-items: flex-end; gap: 4px; margin-left: auto;
}
.ah-activity-head-right .ah-badge { margin-left: 0; }
.ah-activity-head-right .ah-btn { min-height: 24px; padding: 0 6px; }
.ah-detail-ready { color: var(--ah-primary) !important; font-weight: 600; }
.ah-activity-head {
  display: flex; align-items: flex-start; gap: 8px; width: 100%;
  flex: 1 1 auto; min-height: 0; flex-wrap: nowrap !important;
}
.ah-activity-open {
  flex: 1 1 auto; min-width: 0; min-height: 0; overflow: hidden; cursor: pointer;
}
.ah-activity-heading { min-width: 0; }
.ah-activity-tags {
  display: flex; align-items: center; gap: 5px 6px; min-width: 0;
  flex-wrap: wrap !important; white-space: normal;
}
.ah-activity-name {
  font-size: .95rem; font-weight: 700; color: var(--ah-text);
  letter-spacing: -.01em; line-height: 1.3;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.ah-activity-tags .ah-badge { flex: 0 0 auto; font-size: .64rem; padding: 1px 8px; }
.ah-activity-name { flex: 1 1 100%; }
.ah-badge-paid { font-size: .68rem !important; padding: 1px 7px !important; }
.ah-activity-status {
  flex: 0 0 auto; margin-left: auto; font-weight: 700;
  box-shadow: 0 2px 8px -4px rgba(15,23,42,.2);
}
.ah-badge-session {
  background: color-mix(in srgb, var(--ah-info) 14%, transparent);
  color: var(--ah-info); border-color: transparent;
}
.ah-badge-session-critical {
  background: color-mix(in srgb, var(--ah-warning) 18%, transparent);
  color: var(--ah-warning); border-color: transparent;
  font-weight: 700;
}
.ah-badge-paid {
  background: rgba(168,85,247,.16); color: #c084fc; border-color: transparent;
  font-weight: 700; letter-spacing: .04em;
}
.ah-activity-meta {
  display: flex; align-items: center; gap: 6px; width: 100%;
  flex-wrap: nowrap !important;
  padding-top: 8px;
  border-top: 1px dashed color-mix(in srgb, var(--ah-border) 78%, transparent);
  font-size: .7rem; color: var(--ah-text-dim);
  white-space: nowrap; overflow: hidden;
}
.ah-activity-actions {
  display: flex; align-items: center; gap: 8px; width: 100%;
  flex-wrap: nowrap !important; margin-top: auto;
}
.ah-activity-actions .ah-btn {
  flex: 0 0 calc(50% - 4px); min-height: 34px; border-radius: 10px !important;
  font-size: .8rem; font-weight: 600; letter-spacing: .2px;
  transition: transform .16s ease, box-shadow .16s ease, background .16s ease, border-color .16s ease;
}
/* 运行：主色渐变实心按钮，与卡片留白形成清晰主操作 */
.ah-activity-run {
  color: #fff !important;
  background: linear-gradient(135deg, #2563EB 0%, #3B82F6 100%) !important;
  box-shadow: 0 6px 14px -8px rgba(37,99,235,.85), inset 0 1px 0 rgba(255,255,255,.24) !important;
}
.ah-activity-run .q-btn__content,
.ah-activity-run .q-btn__content .q-icon { color: #fff !important; }
/* 运行按钮始终固定占卡片左半宽，右侧无论有无设置按钮宽度都不变 */
.ah-activity-actions .ah-activity-run { flex: 0 0 calc(50% - 4px); width: calc(50% - 4px); }
.ah-activity-run:not(.q-btn--disabled):not(.disabled):hover {
  transform: translateY(-1px);
  background: linear-gradient(135deg, #1D4ED8 0%, #2563EB 100%) !important;
  box-shadow: 0 10px 20px -8px rgba(37,99,235,.65), inset 0 1px 0 rgba(255,255,255,.24) !important;
}
.ah-activity-run.q-btn--disabled,
.ah-activity-run.disabled {
  color: var(--ah-text-dim) !important;
  background: var(--ah-surface-2) !important;
  box-shadow: none !important; transform: none;
  opacity: .62; cursor: not-allowed;
}
/* 设置：中性描边按钮，悬停才染主色，避免和警告色混淆 */
.ah-activity-settings {
  color: var(--ah-text) !important;
  background: var(--ah-surface) !important;
  border: 1px solid color-mix(in srgb, var(--ah-border) 95%, transparent) !important;
  box-shadow: 0 1px 2px rgba(15,23,42,.04) !important;
}
.ah-activity-settings:not(.q-btn--disabled):not(.disabled):hover {
  color: var(--ah-primary) !important;
  border-color: color-mix(in srgb, var(--ah-primary) 45%, var(--ah-border)) !important;
  background: var(--ah-primary-soft) !important;
  transform: translateY(-1px);
}
.ah-activity-settings.q-btn--disabled,
.ah-activity-settings.disabled {
  color: var(--ah-text-dim) !important;
  background: var(--ah-surface-2) !important;
  border-color: color-mix(in srgb, var(--ah-border) 70%, transparent) !important;
  box-shadow: none !important; transform: none;
  opacity: .62; cursor: not-allowed;
}
.ah-activity-detail-btn { color: var(--ah-text-dim) !important; }
.ah-activity-detail-btn:hover { color: var(--ah-primary) !important; background: var(--ah-primary-soft) !important; }

/* 活动详情弹窗：卡面省略的内容在这里完整展示 */
.ah-detail-card { min-width: min(560px, 90vw); max-width: min(720px, 92vw); }
.ah-detail-title { font-size: 1.05rem; font-weight: 700; }
.ah-detail-section {
  width: 100%; gap: 4px; padding: 8px 10px; border-radius: 10px;
  background: var(--ah-surface-2); border: 1px solid var(--ah-border);
}
.ah-detail-label { font-size: .72rem; font-weight: 700; color: var(--ah-text-dim); }
.ah-detail-text {
  font-size: .84rem; line-height: 1.55; color: var(--ah-text);
  white-space: pre-line;
}
.ah-detail-warning { border-left: 3px solid var(--ah-warning); }
.ah-detail-negative { border-left: 3px solid var(--ah-negative); }
.ah-detail-message {
  max-height: 120px; overflow-y: auto; white-space: pre-wrap; word-break: break-all;
  font-size: .78rem; line-height: 1.5; color: var(--ah-text-dim);
}
/* 领取完成弹窗 */
.ah-result-card { min-width: min(360px, 88vw); }
.ah-result-stats { font-size: .95rem; font-weight: 600; color: var(--ah-text); }

/* 活动设置页列表仍用 code 小字，工作台卡片不再显示 */
.ah-activity-code {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: .65rem; color: var(--ah-text-dim);
}

/* 登录方式分组卡片 */
.ah-login-grid {
  display: grid; gap: 12px; width: 100%;
  grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
}
.ah-login-group {
  display: flex; flex-direction: column; gap: 8px; min-width: 0;
  background: var(--ah-surface-2); border: 1px solid var(--ah-border);
  border-radius: 14px; padding: 12px 14px;
}
.ah-login-group-head { display: flex; align-items: center; gap: 8px; }
.ah-login-step {
  width: 24px; height: 24px; border-radius: 8px; flex: 0 0 24px;
  display: inline-flex !important; align-items: center; justify-content: center;
  background: var(--ah-primary-soft); color: var(--ah-primary);
  font-size: .75rem; font-weight: 800; padding: 0 !important;
}
.ah-login-group-title { font-size: .9rem; font-weight: 700; }
.ah-login-group-desc {
  flex: 1 1 auto; font-size: .74rem; line-height: 1.5; color: var(--ah-text-dim);
}
.ah-login-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-top: auto; }

/* 账号行 */
.ah-account-row {
  display: flex; align-items: center; gap: 10px; padding: 10px 12px;
  border-radius: 12px; border: 1px solid var(--ah-border); cursor: pointer;
  background: var(--ah-surface); transition: all .16s ease;
}
.ah-account-row:hover { border-color: var(--ah-primary); background: var(--ah-primary-soft); }
.ah-account-row.is-selected {
  border-color: var(--ah-primary); background: var(--ah-primary-soft);
  box-shadow: inset 3px 0 0 var(--ah-primary);
}
.ah-avatar {
  width: 36px; height: 36px; border-radius: 10px; flex: 0 0 auto;
  display: flex; align-items: center; justify-content: center;
  background: linear-gradient(135deg, var(--ah-primary), var(--ah-secondary));
  color: #fff; font-weight: 700; font-size: .9rem;
}
.ah-account-chip { align-items: center; gap: 2px !important; }
.ah-account-chip .ah-btn { border-radius: 999px; }
.ah-channel-row { border-bottom: 1px solid var(--ah-border); }
.ah-channel-row:last-child { border-bottom: none; }
/* 登录渠道卡片：2 列 × 2 行，四张卡片共用同一套内部结构 */
.ah-channel-grid {
  display: grid; gap: 10px 12px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-items: stretch;
}
@media (max-width: 720px) {
  .ah-channel-grid { grid-template-columns: 1fr; }
}
.ah-channel-cell {
  display: flex; flex-direction: column; gap: 7px;
  padding: 13px 15px;
  border: 1px solid color-mix(in srgb, var(--ah-border) 85%, transparent);
  border-radius: 13px;
  background: linear-gradient(160deg, var(--ah-surface) 0%, var(--ah-surface-2) 100%);
  min-width: 0;
  transition: border-color .16s ease, box-shadow .16s ease, transform .16s ease;
}
.ah-channel-cell.ah-channel-primary { border-left: 3px solid var(--ah-primary); }
.ah-channel-cell.is-ready { border-left-color: var(--ah-positive); }
.ah-channel-cell.is-bad { border-left-color: var(--ah-negative); }
.ah-channel-cell.is-pending { border-left-color: var(--ah-warning); }
.ah-channel-cell:hover {
  box-shadow: 0 10px 24px -16px rgba(15,23,42,.38);
  border-color: color-mix(in srgb, var(--ah-primary) 28%, var(--ah-border));
  transform: translateY(-1px);
}
.ah-channel-cell.ah-channel-derived { opacity: .78; }
.ah-channel-head { display: flex; align-items: center; gap: 6px; min-height: 22px; }
.ah-channel-title { flex: 1; min-width: 0; line-height: 1.3; }
.ah-channel-badge {
  flex: none; padding: 1px 7px; border-radius: 999px;
  font-size: .68rem; font-weight: 700; line-height: 1.5;
  color: var(--ah-text-dim); background: var(--ah-surface-2);
  border: 1px solid var(--ah-border);
}
.ah-channel-badge.is-ok {
  color: var(--ah-positive); background: rgba(22,163,74,.12);
  border-color: rgba(22,163,74,.25);
}
.ah-channel-badge.is-bad {
  color: var(--ah-negative); background: rgba(239,68,68,.12);
  border-color: rgba(239,68,68,.28);
}
.ah-channel-badge.is-pending {
  color: var(--ah-warning);
  background: color-mix(in srgb, var(--ah-warning) 12%, transparent);
  border-color: color-mix(in srgb, var(--ah-warning) 35%, transparent);
}
.ah-channel-badge.is-optional {
  background: color-mix(in srgb, var(--ah-text-dim) 14%, transparent);
  color: var(--ah-text-dim);
}
.ah-channel-cell.is-optional { border-left-color: var(--ah-text-dim); }

.ah-run-account-list {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
}
.ah-run-account-chip {
  display: inline-flex; align-items: center; padding: 2px 10px 2px 4px;
  border: 1px solid var(--ah-border); border-radius: 999px;
  background: var(--ah-surface-2); min-height: 32px;
}
.ah-run-account-chip .q-checkbox__label { font-size: .82rem; font-weight: 600; }
.ah-run-account-chip:has(.q-checkbox[aria-checked="true"]) {
  border-color: color-mix(in srgb, var(--ah-primary) 50%, var(--ah-border));
  background: var(--ah-primary-soft);
}
.ah-channel-desc {
  font-size: .75rem; line-height: 1.4; color: var(--ah-text-dim);
  min-height: 1.4em;
}
.ah-channel-note {
  font-size: .72rem; line-height: 1.4; color: var(--ah-text-dim);
  padding: 4px 8px; border-radius: 6px;
  background: var(--ah-primary-soft); white-space: normal;
}
.ah-channel-actions {
  display: flex; align-items: stretch; gap: 8px;
  margin-top: auto; padding-top: 4px;
}
.ah-channel-action { flex: 1 1 0; min-width: 0; }
.ah-channel-action .q-btn__content {
  flex-wrap: nowrap; white-space: nowrap; font-size: .78rem;
}
/* 道聚城绑定角色：紧跟「登录渠道」标题右侧的空白处 */
.ah-role-inline {
  border-left: 1px solid var(--ah-border); padding-left: 12px;
}

/* 执行日志：清爽的任务结果列表（保留 .ah-terminal 供滚动跟随 JS 使用） */
.ah-terminal {
  background: var(--ah-surface-2) !important;
  border: 1px solid var(--ah-border); border-radius: 14px;
  padding: 10px 12px; height: 380px; overflow: auto;
  font-size: .84rem !important; line-height: 1.6; color: var(--ah-text) !important;
}
/* 工作台日志默认收紧，把首屏高度让给活动列表；执行时仍可滚动查看 */
.ah-log-card .ah-terminal { height: 220px; }
.ah-terminal::-webkit-scrollbar { width: 8px; height: 8px; }
.ah-terminal::-webkit-scrollbar-thumb { background: var(--ah-border); border-radius: 8px; }
.ah-log-ok   { color: var(--ah-positive) !important; }
.ah-log-fail { color: var(--ah-negative) !important; }
.ah-log-warn { color: var(--ah-warning) !important; }
.ah-log-info { color: var(--ah-info) !important; }
.ah-log-time { color: var(--ah-text-dim) !important; font-variant-numeric: tabular-nums; }
.ah-log-name { color: var(--ah-text) !important; font-weight: 700; }

/* 单个任务结果：一张卡，状态色左边条，结论为主、明细在卡内展开 */
.ah-task {
  margin: 0 0 6px;
  background: var(--ah-surface); border: 1px solid var(--ah-border);
  border-left: 3px solid var(--ah-border); border-radius: 10px;
  overflow: hidden;
}
.ah-task:has(.ah-log-ok)   { border-left-color: var(--ah-positive); }
.ah-task:has(.ah-log-fail) { border-left-color: var(--ah-negative); }
.ah-task:has(.ah-log-warn) { border-left-color: var(--ah-warning); }
.ah-task-head {
  margin: 0; padding: 8px 10px;
  display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap;
}
/* 仅当结论行是折叠开关（details 的 summary）时显示手型与箭头 */
.ah-task > .ah-task-head { cursor: pointer; list-style: none; }
.ah-task > .ah-task-head::-webkit-details-marker { display: none; }
.ah-task > .ah-task-head:hover { background: var(--ah-surface-2); }
.ah-task[open] > .ah-task-head { border-bottom: 1px solid var(--ah-border); }
.ah-task-summary { flex: 1 1 180px; font-weight: 600; }
.ah-task-stats {
  display: inline-flex; gap: 8px; margin-left: auto;
  font-size: .72rem !important; font-weight: 500; white-space: nowrap;
}
.ah-stat-ok    { color: var(--ah-positive) !important; }
.ah-stat-skip  { color: var(--ah-text-dim) !important; }
.ah-stat-fail  { color: var(--ah-text-dim) !important; }
.ah-stat-fail-on { color: var(--ah-negative) !important; font-weight: 700 !important; }
/* 「明细 N ▾」提示嵌在结论行内，展开时箭头翻转，归属不再产生歧义 */
.ah-detail-hint {
  margin-left: auto; font-size: .72rem !important; white-space: nowrap;
  color: var(--ah-text-dim);
}
.ah-chev { display: inline-block; margin-left: 2px; transition: transform .15s; }
.ah-task[open] .ah-chev { transform: rotate(180deg); }
.ah-step-list {
  margin: 0; padding: 6px 12px 8px 22px;
  font-size: .78rem; color: var(--ah-text-dim);
}
.ah-step-row { display: flex; align-items: baseline; gap: 6px; line-height: 1.6; }
/* 任务提示等含换行的明细按行展示，不被 HTML 折叠成一团 */
.ah-step-row > span:last-child { white-space: pre-line; }
.ah-step-icon { width: 1.2em; flex: none; }

/* 表格 */
.ah-table {
  border-radius: 16px !important; overflow: hidden;
  border: 1px solid color-mix(in srgb, var(--ah-border) 85%, transparent);
  box-shadow: var(--ah-shadow) !important;
}
/* 列宽由列定义 + 剩余空间决定，禁止长文本把整张表撑出横向滚动（全屏时会顶走最右列） */
.ah-table table { table-layout: fixed; width: 100%; }
.ah-table thead tr { background: linear-gradient(180deg, var(--ah-surface-2), color-mix(in srgb, var(--ah-surface-2) 72%, var(--ah-surface))) !important; }
.ah-table th { font-weight: 700 !important; color: var(--ah-text-dim) !important; font-size: .76rem !important; letter-spacing: .04em; }
.ah-table tbody tr { transition: background .14s ease; }
.ah-table tbody tr:hover { background: color-mix(in srgb, var(--ah-primary) 5%, transparent) !important; }
.ah-table th, .ah-table td { overflow: hidden; }
/* 截断宽度跟随所在单元格，不使用 vw：页面有 max-width，vw 放大后反而挤掉右侧按钮 */
.ah-record-message {
  display: block; max-width: 100%; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap;
}

/* 活动配置页 */
.ah-def-list {
  width: 300px; flex: 0 0 300px; max-height: 78vh; overflow: auto;
  background: var(--ah-surface); border: 1px solid var(--ah-border);
  border-radius: var(--ah-radius); box-shadow: var(--ah-shadow);
}
.ah-def-row {
  display: flex; align-items: center; gap: 10px; min-width: 0;
  padding: 9px 10px; border-radius: 11px; border: 1px solid transparent;
  cursor: pointer; transition: all .16s ease;
}
.ah-def-row:hover { background: color-mix(in srgb, var(--ah-primary) 7%, transparent); }
.ah-def-row.is-selected {
  background: linear-gradient(90deg, var(--ah-primary-soft), color-mix(in srgb, var(--ah-primary) 4%, transparent));
  border-color: color-mix(in srgb, var(--ah-primary) 42%, var(--ah-border));
  box-shadow: inset 3px 0 0 var(--ah-primary);
}
.ah-def-row.ah-def-row-archived { opacity: .6; filter: grayscale(.8); }
/* 活动定义分组 */
.ah-def-group { margin-bottom: 10px; }
.ah-def-group-selected {
  border-left: 3px solid var(--ah-primary);
  border-radius: var(--ah-radius);
}
.ah-json-editor { height: 440px; border: 1px solid var(--ah-border); border-radius: 12px; overflow: hidden; }
.ah-json-editor .cm-editor { height: 440px; font-size: .82rem; }
.ah-json-editor .cm-scroller { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; }
.ah-step { border-left: 4px solid var(--ah-border) !important; }
.ah-step.is-success { border-left-color: var(--ah-positive) !important; }
.ah-step.is-failed  { border-left-color: var(--ah-negative) !important; }
.ah-step.is-skipped { border-left-color: var(--ah-warning) !important; }
.ah-step.is-info    { border-left-color: var(--ah-info) !important; }
.ah-flow { border: 1px solid var(--ah-border); border-radius: var(--ah-radius); padding: 6px 10px; }
.ah-flow-row {
  border-left: 4px solid var(--ah-border); border-radius: 8px;
  background: var(--ah-surface-2) !important;
}
.ah-flow-row > .q-expansion-item__container > .q-item {
  min-height: 38px; padding: 4px 8px;
}
.ah-flow-row .q-expansion-item__content { padding: 2px 10px 8px 12px; }
.ah-flow-row.is-running { border-left-color: var(--ah-info); background: rgba(59,130,246,.08); }
.ah-flow-row.is-success { border-left-color: var(--ah-positive); }
.ah-flow-row.is-failed  { border-left-color: var(--ah-negative); }
.ah-flow-row.is-skipped { border-left-color: var(--ah-warning); }
.ah-flow-indent { flex: none; }
.ah-flow-row[data-depth="1"] { margin-left: 16px; }
.ah-flow-row[data-depth="2"] { margin-left: 32px; }
.ah-step-index {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  color: var(--ah-text-dim); font-weight: 700;
}
.ah-debug-code {
  max-height: 260px; overflow: auto; font-size: .74rem !important;
  background: #0B1021 !important; color: #CBD5E1 !important;
  border-radius: 10px; padding: 8px !important;
}

.ah-hidden { display: none !important; }
.ah-mode-active { background: var(--ah-primary-soft) !important; color: var(--ah-primary) !important; }

/* 表单式活动编辑器 */
.ah-form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 8px 14px; width: 100%; }
.ah-form-col { flex: 1 1 260px; min-width: 0; }
.ah-form-subtitle { font-size: .78rem; font-weight: 700; color: var(--ah-primary); margin-top: 10px; margin-bottom: 2px; }
.ah-form-section { background: var(--ah-surface) !important; border: 1px solid var(--ah-border); border-radius: 14px !important; }
.ah-form-section > .q-expansion-item__container > .q-item { min-height: 44px; font-weight: 700; }
.ah-kv-row { min-height: 42px; }
.ah-kv-key { flex: 0 1 180px; min-width: 110px; }
.ah-kv-val { flex: 1 1 240px; min-width: 140px; }
.ah-kv-card { background: var(--ah-surface-2) !important; border: 1px solid var(--ah-border); border-radius: 10px !important; margin-bottom: 8px; }
.ah-form-item { background: var(--ah-surface-2) !important; border: 1px solid var(--ah-border); margin-bottom: 8px; }
.ah-list-item { background: var(--ah-surface-2) !important; border: 1px solid var(--ah-border); border-radius: 10px !important; margin-bottom: 6px; }
.ah-list-item > .q-expansion-item__container > .q-item { min-height: 38px; font-size: .86rem; font-weight: 600; }
.ah-substeps { border-left: 3px solid var(--ah-primary-soft); padding-left: 10px; margin-top: 6px; }

/* 按钮微调 */
.ah-btn { border-radius: 10px !important; font-weight: 600; text-transform: none !important; letter-spacing: .2px; }
/* 活动卡片「活动原址」外链：文字超链接，一眼能看出会打开官方页面 */
.ah-home-link {
  display: inline-flex; align-items: center; gap: 4px;
  color: var(--ah-primary) !important; text-decoration: underline;
  text-underline-offset: 4px; font-size: .95rem; font-weight: 700;
  white-space: nowrap;
}
.ah-home-link::after { content: "↗"; font-size: .8em; text-decoration: none; }
.ah-home-link:hover { color: var(--ah-secondary) !important; }
/* 图标名若不存在于字体，ligature 会退化成超长文本并溢出覆盖相邻按钮；限制其宽度 */
.q-btn__content > span[class=""] { max-width: 24px; overflow: hidden; white-space: nowrap; }

/* ===== 通用：分段切换 / 空态提示 ===== */
.ah-seg {
  display: inline-flex; padding: 2px; gap: 2px; border-radius: 10px;
  background: var(--ah-surface-2); border: 1px solid var(--ah-border);
}
.ah-seg .ah-seg-btn {
  min-height: 28px; padding: 0 12px; border-radius: 8px !important;
  font-size: .76rem; font-weight: 600; color: var(--ah-text-dim) !important;
}
.ah-seg .ah-seg-btn.ah-mode-active {
  background: var(--ah-surface) !important; color: var(--ah-primary) !important;
  box-shadow: 0 1px 3px rgba(15,23,42,.12);
}
.ah-empty-hint {
  display: block; padding: 14px 12px; text-align: center;
  border: 1px dashed var(--ah-border); border-radius: 12px;
}

/* ===== 工作台：登录态总览 ===== */
.ah-session-panel { padding: 14px 16px !important; }
.ah-session-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; width: 100%; }
.ah-session-icon {
  width: 34px; height: 34px; border-radius: 10px; flex: none;
  display: inline-flex; align-items: center; justify-content: center;
  background: var(--ah-primary-soft); color: var(--ah-primary);
}
.ah-session-meta { flex: 1 1 240px; min-width: 0; }
.ah-session-title { font-size: .95rem; font-weight: 700; line-height: 1.25; }
.ah-session-summary { font-size: .74rem; }
.ah-session-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-left: auto; }
.ah-session-grid {
  display: grid; gap: 8px; width: 100%; padding: 10px 0 4px;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
}
.ah-session-tile {
  display: flex; flex-direction: column; gap: 6px; min-width: 0;
  position: relative; overflow: hidden;
  padding: 10px 12px;
  background: linear-gradient(160deg, var(--ah-surface) 0%, var(--ah-surface-2) 100%);
  border: 1px solid color-mix(in srgb, var(--ah-border) 85%, transparent);
  border-radius: 13px;
  transition: border-color .16s ease, box-shadow .16s ease, transform .16s ease;
}
.ah-session-tile:hover {
  border-color: color-mix(in srgb, var(--ah-primary) 45%, var(--ah-border));
  box-shadow: 0 12px 26px -18px rgba(37,99,235,.45);
  transform: translateY(-1px);
}
.ah-session-tile.is-bad { border-color: color-mix(in srgb, var(--ah-negative) 45%, var(--ah-border)); }
/* 检测登录态中：卡片内容高斯模糊 + 居中 loading 遮罩 */
.ah-session-tile.is-checking {
  border-color: color-mix(in srgb, var(--ah-primary) 35%, var(--ah-border));
}
.ah-session-tile.is-checking > *:not(.ah-session-loading) {
  filter: blur(2.5px);
  opacity: .45;
  pointer-events: none;
  user-select: none;
}
.ah-session-loading {
  position: absolute; inset: 0; z-index: 2;
  display: flex; align-items: center; justify-content: center; gap: 8px;
  background: color-mix(in srgb, var(--ah-surface-2) 30%, transparent);
  color: var(--ah-primary); font-size: .72rem; font-weight: 600;
  pointer-events: none;
}
.ah-session-spinner {
  width: 18px; height: 18px; border-radius: 50%;
  border: 2px solid color-mix(in srgb, var(--ah-primary) 22%, transparent);
  border-top-color: var(--ah-primary);
  animation: ah-session-spin .75s linear infinite;
}
.ah-session-loading-text { letter-spacing: .02em; }
@keyframes ah-session-spin { to { transform: rotate(360deg); } }
.ah-session-tile-head { display: flex; align-items: center; gap: 6px; min-width: 0; }
.ah-session-tile-head .q-checkbox { flex: none; margin-right: -4px; }
.ah-session-tile-actions { display: flex; align-items: center; gap: 2px; margin-left: auto; flex: none; }
.ah-session-name { font-size: .82rem; font-weight: 700; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ah-session-id { font-size: .64rem; color: var(--ah-text-dim); font-variant-numeric: tabular-nums; flex: none; }
.ah-session-dots {
  display: flex; flex-wrap: wrap; align-items: center; gap: 3px 9px;
  padding-top: 1px;
}
.ah-dot-item {
  display: inline-flex; align-items: center; gap: 4px; min-width: 0;
  font-size: .64rem; line-height: 1.3; color: var(--ah-text-dim);
  white-space: nowrap; cursor: default;
}
.ah-dot {
  width: 7px; height: 7px; border-radius: 50%; flex: none;
  background: color-mix(in srgb, var(--ah-text-dim) 45%, transparent);
}
.ah-dot-item.is-ok .ah-dot { background: var(--ah-positive); box-shadow: 0 0 0 2px color-mix(in srgb, var(--ah-positive) 22%, transparent); }
.ah-dot-item.is-bad .ah-dot { background: var(--ah-negative); box-shadow: 0 0 0 2px color-mix(in srgb, var(--ah-negative) 22%, transparent); }
.ah-dot-item.is-bad .ah-dot-label { color: var(--ah-negative); }
.ah-dot-item.is-optional .ah-dot { background: color-mix(in srgb, var(--ah-text-dim) 45%, transparent); }
.ah-dot-item.is-optional .ah-dot-label { color: var(--ah-text-dim); }
.ah-session-empty { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 18px 10px; }
.ah-session-foot { display: block; font-size: .7rem; color: var(--ah-text-dim); padding-top: 8px; }

/* ===== 账号页：浏览器标签式账号切换 ===== */
.ah-account-tabbar {
  display: flex; align-items: flex-end; gap: 4px; width: 100%;
  padding: 4px 2px 0; margin-bottom: 0;
  overflow-x: auto; overflow-y: hidden;
  border-bottom: 1px solid var(--ah-border);
}
.ah-account-tab {
  position: relative; display: flex; align-items: center; gap: 6px;
  flex: none; max-width: 240px; min-width: 0;
  padding: 8px 10px 8px 4px; margin-bottom: -1px;
  border: 1px solid transparent; border-bottom: none;
  border-radius: 12px 12px 0 0;
  background: transparent; color: var(--ah-text-dim);
  transition: background .16s ease, color .16s ease, box-shadow .16s ease;
  cursor: pointer;
}
.ah-account-tab:hover { background: var(--ah-surface-2); color: var(--ah-text); }
.ah-account-tab.is-selected {
  z-index: 1; color: var(--ah-text);
  background: var(--ah-surface); border-color: var(--ah-border);
  box-shadow: 0 -6px 16px -10px rgba(37,99,235,.35), inset 0 2px 0 var(--ah-primary);
}
.ah-account-tab.is-selected::after {
  content: ""; position: absolute; left: 0; right: 0; bottom: -1px;
  height: 2px; background: var(--ah-surface);
}
.ah-account-tab.is-dragging { opacity: .5; border-style: dashed; }
.ah-account-tab.is-drop-target {
  border-color: var(--ah-primary); background: var(--ah-primary-soft);
}
.ah-account-panel {
  border-top: none !important;
  border-top-left-radius: 0 !important;
  border-top-right-radius: 0 !important;
  /* 标签栏与内容同属一个 flex 列，默认 gap 1rem；负边距贴合标签下沿，内部留白保证不挤 */
  margin-top: -1rem !important;
  padding-top: 18px !important;
}
.ah-account-drag {
  display: flex; align-items: center; justify-content: center; flex: none;
  width: 18px; height: 24px; color: var(--ah-text-dim); opacity: .35;
  cursor: grab; border-radius: 6px; transition: opacity .15s ease, background .15s ease;
}
.ah-account-tab:hover .ah-account-drag { opacity: .85; }
.ah-account-drag:hover { background: var(--ah-surface-2); }
.ah-account-drag:active { cursor: grabbing; }
.ah-account-tab-pick {
  display: flex; align-items: center; gap: 6px; min-width: 0; cursor: pointer;
}
.ah-account-tab-avatar {
  width: 20px; height: 20px; border-radius: 6px; flex: none;
  display: inline-flex !important; align-items: center; justify-content: center;
  background: linear-gradient(135deg, var(--ah-primary), var(--ah-secondary));
  color: #fff; font-weight: 700; font-size: .66rem;
}
.ah-account-tab .ah-account-item-name {
  font-size: .82rem; font-weight: 600; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap;
}
.ah-account-tab.is-selected .ah-account-item-name { font-weight: 700; }
.ah-account-item-id { font-size: .66rem; color: var(--ah-text-dim); font-variant-numeric: tabular-nums; flex: none; }
.ah-account-item-del { opacity: 0; transition: opacity .15s ease; }
.ah-account-tab:hover .ah-account-item-del,
.ah-account-tab:focus-within .ah-account-item-del,
.ah-account-tab.is-selected .ah-account-item-del { opacity: .85; }

/* ===== 活动脚本页 ===== */
.ah-scripts-page {
  height: calc(100vh - 200px); min-height: 380px;
  display: flex; flex-direction: column; overflow: hidden;
}
.ah-scripts-body { flex: 1 1 auto; min-height: 0; align-items: stretch; }
.ah-def-list {
  width: 288px; flex: 0 0 288px; height: 100%; max-height: 100%;
  min-height: 0; overflow-y: auto; overflow-x: hidden;
  padding: 12px !important; background: var(--ah-surface);
  border: 1px solid var(--ah-border); border-radius: var(--ah-radius);
  box-shadow: var(--ah-shadow);
}
/* 左栏子项不参与收缩：列表按内容自然高度滚动，不被压扁截断 */
.ah-def-list > * { flex: 0 0 auto; }
.ah-scripts-main {
  height: 100%; max-height: 100%; min-height: 0;
  overflow-y: auto; overflow-x: hidden;
  padding-right: 4px;
}
/* 右栏脚本详情整页滚动：卡片保持自身高度，禁止 flex 收缩把内容裁成上下两半 */
.ah-scripts-main > * { flex: 0 0 auto; }
.ah-def-search .q-field__control {
  min-height: 34px; padding: 0 10px; border-radius: 10px;
  background: var(--ah-surface-2);
}
.ah-def-search .q-field__native { font-size: .8rem; }
.ah-def-icon {
  width: 28px; height: 28px; border-radius: 8px; flex: none;
  display: inline-flex; align-items: center; justify-content: center;
  background: var(--ah-surface-2); color: var(--ah-text-dim);
}
.ah-def-row.is-selected .ah-def-icon { background: var(--ah-primary-soft); color: var(--ah-primary); }
.ah-def-row.ah-def-row-error .ah-def-icon { color: var(--ah-negative); }
.ah-editor-card { overflow: hidden; }
.ah-editor-head { padding: 12px 14px !important; gap: 10px !important; }
.ah-editor-actions { gap: 6px !important; }
.ah-editor-body { padding: 12px 14px 14px !important; }
.ah-info-block {
  display: flex; align-items: flex-start; gap: 10px; padding: 12px 14px;
  border-radius: 12px; background: var(--ah-surface-2); border: 1px solid var(--ah-border);
}
.ah-guide-dialog { max-width: min(820px, 94vw); max-height: 86vh; overflow-y: auto; }
.ah-gd-section { margin-top: 16px; }
.ah-gd-h { font-size: .82rem; font-weight: 700; color: var(--ah-text); margin-bottom: 4px; }
.ah-gd-p { font-size: .78rem; line-height: 1.65; color: var(--ah-text-dim); margin: 0; }
.ah-gd-code {
  margin: 8px 0 0; padding: 10px 12px; border-radius: 10px;
  background: var(--ah-surface-2); border: 1px solid var(--ah-border);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: .74rem; line-height: 1.55; white-space: pre; overflow-x: auto;
  color: var(--ah-text);
}
.ah-gd-table { width: 100%; border-collapse: collapse; margin-top: 6px; font-size: .76rem; }
.ah-gd-table th {
  text-align: left; font-weight: 700; color: var(--ah-text-dim);
  padding: 4px 10px 4px 0; white-space: nowrap; vertical-align: top;
}
.ah-gd-table td { padding: 4px 10px 4px 0; vertical-align: top; color: var(--ah-text-dim); line-height: 1.55; }
.ah-gd-table td:first-child {
  color: var(--ah-text); white-space: nowrap; font-weight: 600;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}
.ah-gd-flow {
  display: grid; gap: 8px; margin-top: 8px;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
}
.ah-gd-step { background: var(--ah-surface-2); border: 1px solid var(--ah-border); border-radius: 10px; padding: 8px 10px; }
.ah-gd-step b { display: block; font-size: .78rem; color: var(--ah-text); margin-bottom: 2px; }
.ah-gd-step span { font-size: .72rem; color: var(--ah-text-dim); line-height: 1.5; }

/* ===== 精修：控件与弹窗 ===== */
.q-field--outlined .q-field__control, .q-field--filled .q-field__control {
  border-radius: 11px;
}
.q-field--outlined .q-field__control:before { border-color: color-mix(in srgb, var(--ah-border) 95%, transparent) !important; }
.q-field--outlined.q-field--highlighted .q-field__control:after {
  border-color: var(--ah-primary) !important;
  box-shadow: 0 0 0 3px var(--ah-primary-soft);
}
.q-dialog .q-card, .q-dialog > .q-card {
  border-radius: 20px !important;
  box-shadow: 0 24px 70px -24px rgba(2,6,23,.55), 0 2px 0 rgba(255,255,255,.5) inset !important;
}
.q-menu, .q-select__dropdown {
  border-radius: 12px !important;
  box-shadow: 0 18px 44px -18px rgba(2,6,23,.45) !important;
}
.q-btn.ah-btn { border-radius: 10px !important; }
.q-btn.ah-btn:not(.disabled):hover { filter: brightness(1.03); }
.ah-header .q-btn:not(.q-tab):hover { background: rgba(255,255,255,.16) !important; }

/* 滚动条 */
::-webkit-scrollbar { width: 8px; height: 8px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb {
  background: color-mix(in srgb, var(--ah-text-dim) 32%, transparent);
  border-radius: 10px; border: 2px solid transparent; background-clip: padding-box;
}
::-webkit-scrollbar-thumb:hover { background: color-mix(in srgb, var(--ah-text-dim) 55%, transparent); background-clip: padding-box; }
</style>
"""

# 执行进度跟随当前卡片：服务端在当前活动切换时把对应卡片的
# .ah-card-run[data-active="1"] 置位，浏览器端 MutationObserver 检测到后
# 把该卡片滚到视口中央。只在新卡片成为「当前」时滚一次，不随每个步骤抖动；
# 纯前端实现，不依赖 ui.run_javascript 的客户端上下文（后台任务/timer 里会静默失败）。
_RUN_FOLLOW_JS = """
<script>
(function () {
  if (window.__ahRunFollowLoaded) return;
  window.__ahRunFollowLoaded = true;
  function follow() {
    var active = document.querySelector('.ah-card-run[data-active="1"]');
    if (!active) { window.__ahFollowCode = null; return; }
    var code = active.getAttribute('data-run-code');
    if (!code || code === window.__ahFollowCode) return;
    var card = active.closest('.ah-activity-card');
    if (!card) return;
    window.__ahFollowCode = code;
    card.scrollIntoView({behavior: 'smooth', block: 'center'});
  }
  if (window.MutationObserver) {
    new MutationObserver(follow).observe(document.documentElement, {
      childList: true, subtree: true, attributes: true,
      attributeFilter: ['data-active', 'data-run-code']
    });
  }
  setInterval(follow, 300);
})();
</script>
"""


# 工作台每 30 秒自动刷新会 clear+重建活动卡片网格，页面高度瞬间塌缩，浏览器
# 把窗口滚回顶部。纯前端记住用户最后的滚动位置，检测到活动网格被重建、且当前
# 位置被顶掉时恢复，避免每隔 30 秒跳一次。与 _RUN_FOLLOW_JS 同一套模式：不依赖
# ui.run_javascript 的客户端上下文（timer 里调用会静默失败）。只观察网格直接子节点的
# childList，卡片内进度条更新（subtree）不触发，避免干扰执行时的跟随滚动。
_SCROLL_KEEP_JS = """
<script>
(function () {
  if (window.__ahScrollKeepLoaded) return;
  window.__ahScrollKeepLoaded = true;
  var lastY = window.scrollY || 0;
  var suppress = false;
  window.addEventListener('scroll', function () {
    if (suppress) return;
    var y = window.scrollY || 0;
    if (y > 0) lastY = y;   // 只记非零位置，回顶(0)不覆盖记忆
  }, { passive: true });

  function bind() {
    var area = document.querySelector('.ah-activity-columns');
    if (!area || area.__ahKeepScrollBound) return;
    area.__ahKeepScrollBound = true;
    var debounce;
    var obs = new MutationObserver(function () {
      clearTimeout(debounce);
      debounce = setTimeout(function () {
        var cur = window.scrollY || 0;
        if (lastY > cur + 40) {   // 明显低于记忆位置 → 判定为刷新导致的回顶
          suppress = true;
          try { window.scrollTo(0, lastY); } catch (e) {}
          setTimeout(function () { suppress = false; }, 120);
        }
      }, 60);
    });
    obs.observe(area, { childList: true });
  }
  bind();
  setInterval(bind, 800);   // 抽屉延迟展开 / 页面切换后补绑
})();
</script>
"""


# 活动脚本页：按可视区域精确撑满剩余高度，左右两栏各自滚动，整页不滚动。
_SCRIPTS_FIT_JS = """
<script>
(function () {
  if (window.__ahScriptsFitLoaded) return;
  window.__ahScriptsFitLoaded = true;
  function fit() {
    var pages = document.querySelectorAll('.ah-scripts-page');
    for (var i = 0; i < pages.length; i++) {
      var el = pages[i];
      if (!el.offsetParent) continue;
      var top = el.getBoundingClientRect().top + (window.scrollY || 0);
      var h = Math.max(360, Math.floor(window.innerHeight - top - 44));
      if (Math.abs(el.offsetHeight - h) > 2) el.style.height = h + 'px';
    }
  }
  window.addEventListener('resize', fit);
  setInterval(fit, 500);
  setTimeout(fit, 120);
})();
</script>
"""


# ===== 界面偏好持久化（颜色主题等）：存用户数据目录，跨启动/刷新记忆 =====
UI_PREF_FILENAME = "ui-prefs.json"
_THEME_PREF_KEY = "theme"


def pref_path() -> Path:
    """界面偏好文件路径（放在用户数据目录，跟随数据目录迁移）。"""
    from app.paths import user_data_dir

    return user_data_dir() / UI_PREF_FILENAME


def _read_prefs() -> dict[str, object]:
    try:
        data = json.loads(pref_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_prefs(data: dict[str, object]) -> None:
    path = pref_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8"
    )
    tmp.replace(path)


def load_theme() -> str:
    """读取上次保存的主题：默认 light，只有明确保存 dark 时才用深色。"""
    return "dark" if _read_prefs().get(_THEME_PREF_KEY) == "dark" else "light"


def theme_is_dark() -> bool:
    return load_theme() == "dark"


def save_dark(dark: bool) -> None:
    """保存亮/暗主题选择；写入失败不影响当前页面使用。"""
    try:
        prefs = _read_prefs()
        prefs[_THEME_PREF_KEY] = "dark" if dark else "light"
        _write_prefs(prefs)
    except OSError:
        pass


def inject() -> None:
    """注入主题 CSS 与语义色（每个页面连接调用一次，样式幂等）。"""
    ui.colors(
        primary=PRIMARY,
        secondary=SECONDARY,
        accent=ACCENT,
        positive=POSITIVE,
        negative=NEGATIVE,
        warning=WARNING,
        info=INFO,
    )
    ui.add_head_html(_CSS)
    ui.add_head_html(_RUN_FOLLOW_JS)
    ui.add_head_html(_SCROLL_KEEP_JS)
    ui.add_head_html(_SCRIPTS_FIT_JS)
