"""生成单文件静态页（零外部依赖，可直接上传到任意静态托管）。

设计约束：

* **单文件**：CSS / JS / 数据全部内联，不引用任何 CDN、字体或图片；
* **只含脱敏字段**：走 :mod:`moneyradar.sanitize` 的白名单；
* **无构建步骤**：Python 拼字符串即可，浏览器直接打开；
* 默认 `noindex`，避免被搜索引擎收录。
"""

from __future__ import annotations

import html as html_module
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from moneyradar.sanitize import sanitize_record
from moneyradar.storage import Storage

SOURCE_LABELS = {
    "v2ex": "V2EX",
    "eleduck": "电鸭社区",
    "yuanjisong": "猿急送",
    "wujiedao": "无界岛",
}


def collect_site_data(
    storage: Storage,
    days: float | None = None,
    limit: int = 500,
    max_description: int = 400,
) -> list[dict[str, Any]]:
    """从数据库取出可公开的任务（已脱敏、已按白名单裁剪、描述截断）。"""
    since = None
    if days:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = storage.search(since=since, limit=limit)
    result: list[dict[str, Any]] = []
    for row in rows:
        clean = sanitize_record(row)
        description = clean.get("description")
        if isinstance(description, str) and len(description) > max_description:
            clean["description"] = description[:max_description].rstrip() + "…"
        result.append(clean)
    return result


def _json_for_script(payload: Any) -> str:
    """安全地嵌入 <script>：避免数据里的 </script> 提前闭合标签。"""
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return text.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def render_html(
    tasks: list[dict[str, Any]],
    title: str = "MoneyRadar",
    generated_at: str | None = None,
    noindex: bool = True,
) -> str:
    generated = generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = _json_for_script(tasks)
    labels = _json_for_script(SOURCE_LABELS)
    robots = '<meta name="robots" content="noindex,nofollow">' if noindex else ""
    total = len(tasks)
    safe_title = html_module.escape(title)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{robots}
<title>{safe_title}</title>
<style>
:root {{
  --bg: #f6f7f9; --card: #fff; --fg: #1b1f24; --muted: #6b7280;
  --line: #e5e7eb; --accent: #2563eb; --open: #047857; --open-bg: #ecfdf5;
  --closed: #b91c1c; --closed-bg: #fef2f2; --unknown: #6b7280; --unknown-bg: #f3f4f6;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #0f1115; --card: #171a21; --fg: #e6e8eb; --muted: #9aa3af;
    --line: #262b34; --accent: #6ea8fe; --open: #34d399; --open-bg: #0d2a22;
    --closed: #f87171; --closed-bg: #2a1414; --unknown: #9aa3af; --unknown-bg: #1f232b;
  }}
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0; background: var(--bg); color: var(--fg);
  font: 15px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
        "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
}}
header {{ max-width: 960px; margin: 0 auto; padding: 28px 16px 8px; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }}
.sub {{ color: var(--muted); font-size: 13px; }}
.controls {{
  max-width: 960px; margin: 12px auto; padding: 0 16px;
  display: grid; gap: 8px; grid-template-columns: 2fr 1fr 1fr 1fr 1fr;
}}
@media (max-width: 720px) {{ .controls {{ grid-template-columns: 1fr 1fr; }} }}
input, select {{
  width: 100%; padding: 9px 11px; border: 1px solid var(--line); border-radius: 8px;
  background: var(--card); color: var(--fg); font-size: 14px;
}}
input:focus, select:focus {{ outline: 2px solid var(--accent); outline-offset: -1px; }}
.counts {{ max-width: 960px; margin: 4px auto 0; padding: 0 16px; color: var(--muted); font-size: 13px; }}
main {{ max-width: 960px; margin: 8px auto 40px; padding: 0 16px; display: grid; gap: 10px; }}
.card {{
  background: var(--card); border: 1px solid var(--line); border-radius: 12px;
  padding: 14px 16px;
}}
.meta {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; font-size: 12px; color: var(--muted); }}
.pill {{ padding: 1px 8px; border-radius: 999px; font-weight: 600; }}
.pill.open {{ color: var(--open); background: var(--open-bg); }}
.pill.closed {{ color: var(--closed); background: var(--closed-bg); }}
.pill.unknown {{ color: var(--unknown); background: var(--unknown-bg); }}
.card h2 {{ font-size: 16px; margin: 8px 0 6px; line-height: 1.4; }}
.card h2 a {{ color: var(--fg); text-decoration: none; }}
.card h2 a:hover {{ color: var(--accent); text-decoration: underline; }}
.budget {{ font-size: 15px; margin: 2px 0 6px; }}
.budget b {{ color: var(--accent); font-size: 17px; }}
.btype {{ color: var(--muted); font-size: 12px; margin-left: 4px; }}
.tags {{ display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0; }}
.tag {{ font-size: 12px; color: var(--muted); border: 1px solid var(--line); border-radius: 6px; padding: 1px 6px; }}
.desc {{ margin: 6px 0 0; color: var(--muted); font-size: 13px; }}
.empty {{ text-align: center; color: var(--muted); padding: 48px 0; }}
footer {{ max-width: 960px; margin: 0 auto 32px; padding: 0 16px; color: var(--muted); font-size: 12px; }}
</style>
</head>
<body>
<header>
  <h1>{safe_title}</h1>
  <div class="sub">数据来自公开页面，仅供个人参考 · 生成于 <span id="gen"></span></div>
</header>
<div class="controls">
  <input id="q" type="search" placeholder="搜索标题 / 标签 / 描述…" autocomplete="off">
  <select id="status"><option value="">全部状态</option><option>可承接</option><option>未知</option><option>已关闭</option></select>
  <select id="skill"><option value="">全部技能</option></select>
  <input id="minb" type="number" min="0" step="1000" placeholder="预算下限（元）">
  <select id="range">
    <option value="0">全部时间</option>
    <option value="1">今天</option>
    <option value="3" selected>近 3 天</option>
    <option value="7">近 7 天</option>
  </select>
</div>
<div class="counts" id="counts"></div>
<main id="list"></main>
<footer>
  原始链接可点开查看原帖。页面只包含公开字段，邮箱/手机号/账号已脱敏。<br>
  共 {total} 条原始记录。
</footer>
<script id="data" type="application/json">{payload}</script>
<script>
const SOURCES = {labels};
const RAW = JSON.parse(document.getElementById('data').textContent);
document.getElementById('gen').textContent = {json.dumps(generated)};

const $ = (id) => document.getElementById(id);
const state = {{ q: '', status: '', skill: '', min: 0, range: 3 }};
const DAY = 86400000;
const tsOf = (t) => Date.parse(t.collected_at || t.published_at || '');
const inRange = (t, days) => {{
  if (!days) return true;
  const ts = tsOf(t);
  return !isNaN(ts) && ts >= Date.now() - days * DAY;
}};

function esc(s) {{
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}}
function money(t) {{
  if (t.budget_min == null) return '<span class="btype">未标注预算</span>';
  const fmt = (n) => Number(n).toLocaleString('zh-CN');
  const amount = (t.budget_max != null && t.budget_max !== t.budget_min)
    ? fmt(t.budget_min) + '~' + fmt(t.budget_max) : fmt(t.budget_min);
  return '<b>¥' + amount + '</b><span class="btype">' + esc(t.budget_type || '未知') + '</span>';
}}
function statusClass(s) {{
  return s === '可承接' ? 'open' : (s === '已关闭' ? 'closed' : 'unknown');
}}
function matches(t) {{
  if (!inRange(t, state.range)) return false;
  if (state.status && (t.task_status || '未知') !== state.status) return false;
  if (state.min && (t.budget_max == null || t.budget_max < state.min)) return false;
  if (state.skill && !(t.tags || []).includes(state.skill)) return false;
  if (state.q) {{
    const hay = ((t.title || '') + ' ' + (t.description || '') + ' ' + (t.tags || []).join(' ')).toLowerCase();
    if (!hay.includes(state.q)) return false;
  }}
  return true;
}}
function render() {{
  const rows = RAW.filter(matches).sort((a, b) => (b.budget_max || 0) - (a.budget_max || 0));
  const open = rows.filter(t => t.task_status === '可承接').length;
  const closed = rows.filter(t => t.task_status === '已关闭').length;
  const newToday = RAW.filter(t => inRange(t, 1)).length;
  $('counts').textContent = '命中 ' + rows.length + ' 条 · 今日新增 ' + newToday
    + ' · 可承接 ' + open + ' · 已关闭 ' + closed;
  if (!rows.length) {{
    $('list').innerHTML = '<div class="empty">没有符合条件的任务</div>';
    return;
  }}
  $('list').innerHTML = rows.map(t => {{
    const st = t.task_status || '未知';
    const tags = (t.tags || []).slice(0, 8).map(x => '<span class="tag">' + esc(x) + '</span>').join('');
    const date = t.published_at ? t.published_at.slice(0, 10) : '';
    const desc = t.description ? t.description.replace(/\\s+/g, ' ').slice(0, 180) : '';
    return '<article class="card">'
      + '<div class="meta"><span class="pill ' + statusClass(st) + '">' + esc(st) + '</span>'
      + '<span>' + esc(SOURCES[t.source] || t.source) + '</span>'
      + (date ? '<span>' + esc(date) + '</span>' : '')
      + '</div>'
      + '<h2><a href="' + esc(t.url) + '" target="_blank" rel="noopener noreferrer">' + esc(t.title) + '</a></h2>'
      + '<div class="budget">' + money(t) + '</div>'
      + (tags ? '<div class="tags">' + tags + '</div>' : '')
      + (desc ? '<p class="desc">' + esc(desc) + (t.description.length > 180 ? '…' : '') + '</p>' : '')
      + '</article>';
  }}).join('');
}}
function fillSkills() {{
  const set = new Set();
  RAW.forEach(t => (t.tags || []).forEach(x => {{ if (x && x.length <= 24) set.add(x); }}));
  const opts = [...set].sort().map(x => '<option value="' + esc(x) + '">' + esc(x) + '</option>').join('');
  $('skill').innerHTML = '<option value="">全部技能</option>' + opts;
}}
$('q').addEventListener('input', e => {{ state.q = e.target.value.trim().toLowerCase(); render(); }});
$('status').addEventListener('change', e => {{ state.status = e.target.value; render(); }});
$('skill').addEventListener('change', e => {{ state.skill = e.target.value; render(); }});
$('minb').addEventListener('input', e => {{ state.min = Number(e.target.value) || 0; render(); }});
$('range').addEventListener('change', e => {{ state.range = Number(e.target.value) || 0; render(); }});
fillSkills();
render();
</script>
</body>
</html>
"""
