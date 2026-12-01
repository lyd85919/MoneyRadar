# MoneyRadar

国内付费任务（外包 / 兼职 / 招聘）数据采集的可行性验证项目。M0 阶段的目标不是做产品，
而是用真实数据回答一个问题：**这些平台能不能稳定、合规地采到可用任务数据。**

## 当前状态

- 版本：M0.2（工程归档与交付）
- 已接入来源：V2EX、电鸭社区、猿急送
- 已停用来源：无界岛（`enabled = false`，公开检索无法定位站点，详见
  [docs/M0-Report.md](docs/M0-Report.md)）
- 单元测试：74 项全部通过（见 [docs/test-results.txt](docs/test-results.txt)）
- 定时采集：systemd user timer，每日 09:20（Asia/Shanghai）

**范围外**：前端、AI 分析、自动投标、付费 API、绕过验证码/登录墙。

## 快速开始

```bash
cd MoneyRadar
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# 采集全部启用的来源
.venv/bin/python -m moneyradar collect

# 只采集某个来源
.venv/bin/python -m moneyradar collect --source v2ex

# 查看统计（三类任务独立计数、预算口径、外包可承接情况）
.venv/bin/python -m moneyradar stats --days 7

# 生成「今天该看的任务」清单
.venv/bin/python -m moneyradar digest --days 1
.venv/bin/python -m moneyradar digest --days 2 --skill Python --status 可承接 --min-budget 5000
.venv/bin/python -m moneyradar digest --days 1 --out reports/today.md

# 生成单文件静态网页（默认 site/index.html）
.venv/bin/python -m moneyradar site
.venv/bin/python -m moneyradar site --days 7 --out site/index.html

# 导出 JSON（只含统一字段）
.venv/bin/python -m moneyradar export --out data/tasks.json

# 生成脱敏样本（用于提交进仓库）
.venv/bin/python scripts/export_samples.py --limit 10
```

要求 Python 3.11+（使用标准库 `tomllib`）。本机以 Python 3.14.8 验证。

## 目录结构

```
MoneyRadar/
├── config/config.toml        # 配置（来源、限速、DoH、输出路径）
├── moneyradar/
│   ├── models.py             # Task 数据模型（统一字段）
│   ├── config.py             # 配置加载
│   ├── http_client.py        # 重试 / 限速 / 编码嗅探 / DoH / 验证码识别
│   ├── dns.py                # DoH 解析 + 连接期固定 IP
│   ├── rss.py                # RSS 2.0 / Atom 1.0 解析
│   ├── budget.py             # 预算抽取 + 口径判定（项目总价/日薪/月薪/年薪/非人民币/未知）
│   ├── classify.py           # 招聘岗位 / 项目外包 / 社区讨论 分类
│   ├── dedup.py              # 主键 + 内容 hash 去重
│   ├── storage.py            # SQLite 持久化、统计、变更事件、JSON 导出
│   ├── sanitize.py           # 脱敏 + 公开字段白名单
│   ├── digest.py             # 每日可行动清单（筛选 + Markdown 渲染）
│   ├── site.py               # 单文件静态页生成
│   ├── pipeline.py           # 采集编排（单源失败隔离、异常告警）
│   ├── cli.py                # 统一命令行入口
│   └── adapters/             # 每个平台一个适配器
├── scripts/
│   ├── run_daily.sh          # systemd 调用的每日采集包装脚本
│   └── export_samples.py     # 脱敏样本导出
├── deploy/                   # systemd user service / timer
├── tests/                    # 单元测试（标准库 unittest）
├── docs/                     # M0 报告、测试结果
└── data/
    ├── samples/              # 脱敏样本（提交）
    ├── collected/            # 原始采集输出（不提交）
    ├── runs/                 # 定时任务运行日志（不提交）
    └── moneyradar.db         # SQLite（不提交）
```

## 统一字段

每条任务导出 13 个字段（缺失一律为 `null`，绝不编造）：

| 字段 | 说明 |
|---|---|
| `source` | 来源标识（v2ex / eleduck / yuanjisong） |
| `source_id` | 平台内任务 ID |
| `title` | 标题 |
| `description` | 描述（纯文本，截断到合理长度） |
| `budget_min` / `budget_max` | 预算数值 |
| `budget_type` | 预算口径：项目总价 / 日薪 / 月薪 / 年薪 / 非人民币 / 未知 |
| `budget_raw` | 命中的原始预算文本（便于复核） |
| `published_at` | 发布时间（UTC ISO8601） |
| `url` | 原始链接（可追溯） |
| `tags` | 技能 / 平台标签 |
| `task_status` | 任务状态：可承接 / 已关闭 / 未知 |
| `collected_at` | 采集时间（UTC） |

**预算口径为什么要分开**：把「项目总价 3000 元」和「月薪 30000 元」放在一起求平均会
严重失真。`budget_type` 让不同口径的数据永远不混算；无法确认口径时记为「未知」。

**任务状态为什么大量是「未知」**：只有平台显式给出状态时才判定（猿急送列表页的接单按钮、
V2EX API 的 `deleted` 字段）。其余情况一律「未知」，不做推断。

## 每日使用

定时任务每天 09:20 采集完后，生成当天清单：

```bash
.venv/bin/python -m moneyradar digest --days 1 --status 可承接 --min-budget 3000
```

`digest` 会按「可承接 / 状态未知 / 已关闭」分组，并按预算从高到低排列，
同时列出窗口内的变更（状态变化、预算变化、标题变化）。

筛选参数：

| 参数 | 说明 |
|---|---|
| `--days N` | 回看窗口（默认 1 天） |
| `--skill X` | 技能关键词，匹配标签或标题（不区分大小写） |
| `--min-budget N` | 预算下限（按 `budget_max`） |
| `--status S` | 状态筛选，可重复 |
| `--kind K` | 任务类型筛选（项目外包 / 招聘岗位 / 社区讨论） |
| `--source S` | 来源筛选，可重复 |
| `--out path` | 写入 Markdown 文件 |
| `--json` | 输出 JSON |

## 静态网页（本机使用）

```bash
.venv/bin/python -m moneyradar site --open     # 生成并直接打开
.venv/bin/python -m moneyradar site            # 只生成 -> site/index.html
```

产出是**单文件 HTML**：CSS、JS、数据全部内联，不引用任何 CDN / 字体 / 图片，
可以离线打开，不需要服务器。

`site/` 已加入 `.gitignore`：页面只在本机生成，不会弄脏仓库。
定时任务每天采集后会自动重建该页面。

页面功能：

- 按「可承接 / 未知 / 已关闭」显示状态标签
- **时间范围**：今天 / 近 3 天 / 近 7 天 / 全部
- 搜索标题、标签、描述
- 按状态、技能、预算下限筛选
- 按预算从高到低排序

安全性：

- 只输出白名单字段（见 `moneyradar/sanitize.py` 的 `PUBLIC_FIELDS`）
- 邮箱（含 base64 编码邮箱）、手机号、微信/QQ 账号自动脱敏
- 描述截断到 400 字
- 默认 `<meta name="robots" content="noindex,nofollow">`，可用 `--indexable` 关闭

### 如果以后想发布

| 目标 | 做法 |
|---|---|
| 本地查看 | `--open` 或双击 `site/index.html` |
| GitHub Pages | 临时生成到被跟踪的目录并 push，再在 Settings → Pages 指定目录 |
| 任意静态托管 | 上传 `site/index.html`（单文件、无依赖） |

> 公开前请确认页面内容可以二次分发，并保留 `noindex`。

## 变更追踪

数据库新增 `task_events` 表，自动记录：

- `new` —— 首次出现的任务
- `status_changed` —— 可承接 → 已关闭 等
- `budget_changed` —— 预算被修改
- `title_changed` —— 标题被编辑

采集时**只给新任务补详情页**（`known_source_ids`），猿急送的请求量从每轮 64 次降到个位数。
若需要强制刷新所有详情，在配置中设置 `refresh_details = true`。

## 定时采集

```bash
# 安装（已在本机完成）
cp deploy/moneyradar-collect.service deploy/moneyradar-collect.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now moneyradar-collect.timer

# 立即跑一次
systemctl --user start moneyradar-collect.service

# 查看状态与下次触发时间
systemctl --user list-timers moneyradar-collect.timer
journalctl --user -u moneyradar-collect.service -n 50
```

- 触发时间：每日 **09:20 Asia/Shanghai**（`OnCalendar=*-*-* 09:20:00 Asia/Shanghai`）
- `Persistent=true`：关机错过会补跑
- `loginctl enable-linger`：已开启，注销后仍执行
- 每次运行日志：`data/runs/collect_<UTC>.log`，索引：`data/runs/history.tsv`
- 每天自动生成日报：`data/runs/digest-latest.md`（最近 1 天，最多 60 条）

## 合规边界

1. 只用**官方 API / 官方 RSS / 公开可采集页面**；
2. 遇到验证码、登录墙、人机校验一律停止采集并记录原因，**不做绕过**；
3. 电鸭帖子详情页返回阿里云验证码 → 不抓详情，只使用官方 RSS；
4. 猿急送首次访问会下发会话 cookie 并用 JS 重新请求同一 URL，客户端按浏览器等价行为
   接受 cookie 后重试（非验证码、非登录墙）；
5. V2EX 在部分网络下 DNS 被污染，通过 DoH 获取真实 IP 并在连接期固定，只修可达性，
   不改变 Host/SNI，不影响 TLS 校验。

## 测试

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## 已知限制

- 电鸭官方 RSS 只提供最新 25 条，且不含分类、预算、状态；
- V2EX 招聘帖常在一个帖子里列多个岗位与薪资，`budget_*` 取首个命中值，原文见 `budget_raw`；
- 猿急送的发布时间来自详情页「需求版本记录」，只对每轮抓取的前 60 条补齐。
