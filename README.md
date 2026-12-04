# MarketShow

**MarketShow** 是一个面向 A 股与跨市场投研的本地可视化看板与 AI Agent 金融数据工作区，将**可独立运行的市场监控看板（`market-dashboard/`）**与**跨工具通用的金融 Agent Skills（`.agents/skills/`）**解耦整合在同一仓库中。

---

## 一、项目架构

### 目录结构

```text
marketshow/
├── README.md                          # 项目总览文档
├── .gitignore                         # 忽略虚拟环境与运行时数据缓存
├── .gitmodules                        # 上游 Skill 子模块配置（a-stock-data）
├── .agents/
│   └── skills/                        # 跨工具通用 Agent Skills（Antigravity / ChatGPT / Codex / Cursor）
│       ├── a-stock-data/              # [Git Submodule] 上游 A 股 15 层免费数据 Skill
│       ├── hithink-finance/           # 同花顺金融数据官方 REST API Skill
│       └── report-search/             # 爱问财研报语义检索 Skill
└── market-dashboard/                  # 独立运行的 A 股市场监控与估值看板源码
    ├── src/                           # 核心 Python 源码（采集、计算、渲染与本地 Web 服务）
    ├── templates/                     # HTML 页面模板（指数估值、ETF 监控、估值回测）
    ├── assets/                        # 前端静态资源（CSS / JS / Logo）
    ├── tests/                         # 单元测试（ETF 监控、热榜解析等）
    ├── scripts/                       # Windows 浏览器启动辅助脚本
    ├── data/                          # 运行时缓存（CSV / JSON / SQLite）与生成的 HTML（Git 忽略）
    ├── .venv/                         # 本地 Python 3.11+ 虚拟环境（Git 忽略）
    ├── run_dashboard.sh               # macOS / Linux 一键启动脚本
    ├── run_dashboard.ps1              # Windows PowerShell 一键启动脚本
    └── run_dashboard.cmd              # Windows 双击启动入口
```

### 看板核心模块与页面路由

启动本地服务（默认 `http://127.0.0.1:8765/`）后提供以下页面与能力：

| 路由 | 页面 / 模块 | 核心脚本 | 说明 |
| :--- | :--- | :--- | :--- |
| `/` | 市场情绪仪表盘 | `src/market_sentiment_dashboard.py`<br>`src/market_intraday_sentiment.py` | 综合情绪、成交额量能、全市场广度、涨跌分布、行业热力图、1小时热榜、龙虎榜、资金流与 A/港/美/韩跨市场自选股（60 秒自动刷新） |
| `/indices/` | 指数估值 | `src/market_index_valuation.py`<br>`src/market_valuation.py` | 沪深300、中证500/800/1000、上证50、科创50、红利、医药及港股核心指数估值与历史分位 |
| `/fear-greed/` | A 股恐惧贪婪指数 | `src/market_fear_greed.py` | 短期情绪 6 项指标（含 2015 至今全市场真实宽度与涨跌停回溯）+ 五宽基价格压力，对标中证全指（`000985`） |
| `/equity-bond-spread/` | 股债利差 / 股债比 | `src/market_hs300_equity_bond.py` | 沪深300 & 中证500 股债利差（ERP）与股债比多周期分位走势 |
| `/buffett-index/` | 中国巴菲特指数 | `src/market_buffett_index.py` | 沪深总市值 / 滚动 4 季 GDP，近 10 年滚动分位五档色带（无未来函数） |
| `/etf-monitor/` | 汪汪队 ETF 买盘监控 | `src/market_etf_monitor.py` | 宽基 ETF 分时成交额异常、份额变动与历史回放证据（SQLite 实时采集） |

---

## 二、拉取、启动与同步

### 1. 首次克隆项目（含子模块）

```bash
git clone --recurse-submodules https://github.com/jarkeet/marketshow.git
cd marketshow
```

如果克隆时忘记加 `--recurse-submodules`，可补执行：

```bash
git submodule update --init --recursive
```

### 2. 环境准备与一键启动

需 Python 3.11+，首次在 `market-dashboard/` 下安装依赖：

```bash
cd market-dashboard
python3 -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install numpy pandas requests openpyxl xlrd pypdf
```

- **macOS / Linux 一键启动**：
  ```bash
  ./run_dashboard.sh
  ```
- **Windows 一键启动**：
  双击 `run_dashboard.cmd`，或在 PowerShell 中运行：
  ```powershell
  .\run_dashboard.ps1
  ```

> 启动脚本会自动检测 `.venv`、清理残留旧进程、刷新盘中快照与各专题指标、启动本地服务并打开浏览器，之后每 60 秒自动刷新；按 `Ctrl + C` 停止。

### 3. 日常拉取与同步上游 Skill

- **拉取主仓库更新（含子模块指针）**：
  ```bash
  git pull --recurse-submodules
  ```
- **将 `a-stock-data` Skill 同步至原始上游仓库最新版**：
  ```bash
  git submodule update --remote .agents/skills/a-stock-data
  git add .agents/skills/a-stock-data
  git commit -m "chore: bump a-stock-data skill to latest upstream"
  git push
  ```

### 4. 运行单元测试

```bash
cd market-dashboard
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p "test_*.py"
```

---

## 三、Agent Skills 概览与数据接口来源

本项目将所有 AI Agent Skills 统一维护在 `.agents/skills/`（开放标准路径，兼容 **Antigravity、ChatGPT / Codex、Cursor** 等工具）：

| Skill | 定位与核心能力 | 主要数据接口来源 | 鉴权要求 | 维护方式 |
| :--- | :--- | :--- | :--- | :--- |
| **[a-stock-data](.agents/skills/a-stock-data/SKILL.md)** | 15 层 A 股全栈免费数据工具集：行情/K线/逐笔、复权因子、筹码分布、财务三表/F10、公告、打板池、ETF 期权、期货大宗、宏观利率、事件驱动、可转债等，内置限流与备用源降级 | 腾讯财经、通达信官网/mootdx、百度股市通、新浪财经、东方财富、同花顺、巨潮资讯、财联社、华尔街见闻、央视网、baostock、申万、中证/国证指数、沪深北交易所、五家期货交易所、上金所、人民银行、国家统计局、中债/中国货币网 | **免 Key（免费）**<br>（仅语义研报搜索可选爱问财 Key） | Git Submodule，直接跟踪 [simonlin1212/a-stock-data](https://github.com/simonlin1212/a-stock-data) |
| **[hithink-finance](.agents/skills/hithink-finance/SKILL.md)** | 同花顺金融数据官方 REST API Wiki 与路由：A 股行情/财报/估值/集合竞价/涨跌停/龙虎榜、指数板块、公募基金净值与持仓、期货期权、港股新股、金融资讯与 Market Dumps | 同花顺金融数据官方网关（`https://fuyao.aicubes.cn/api/...`） | 需本机配置 `HITHINK_FINANCE_API_KEY`（申请：`https://fuyao.aicubes.cn/admin/`） | 源自 [Hithink-Tech-Org/Financial-API](https://github.com/Hithink-Tech-Org/Financial-API)，随主仓库管理 |
| **[report-search](.agents/skills/report-search/SKILL.md)** | 主流投研机构研报自然语言语义检索：按公司、行业、评级、目标价、时间窗口检索研报摘要、盈利预测与核心逻辑 | 同花顺爱问财 OpenAPI 网关（`https://openapi.iwencai.com/v1/comprehensive/search`） | 需本机配置 `IWENCAI_API_KEY`（申请：`https://www.iwencai.com/skillhub`） | SkillHub CLI 安装，随主仓库管理 |

> **安全约定**：所有 API 密钥（`HITHINK_FINANCE_API_KEY`、`IWENCAI_API_KEY`）仅保存在本机用户环境变量（如 `~/.zshenv`、`~/.zshrc`）或用户级凭据目录中，**严禁写入项目代码或提交至 Git**。
