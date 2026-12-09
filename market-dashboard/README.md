# Market Dashboard（A 股市场情绪与估值看板）

独立的 A 股全栈市场监控与估值看板项目，与上游 `a-stock-data` Skill 仓库解耦。

## 目录结构

```text
market-dashboard/
├── src/                # 核心 Python 源码（行情、估值、恐惧贪婪、巴菲特指数、股债利差、ETF 监控、本地服务）
├── templates/          # HTML 页面模板（指数估值、ETF 监控、历史估值回测模板）
├── assets/             # 前端静态资源（CSS / JS / Logo）
├── tests/              # 单元测试
├── scripts/            # Windows 浏览器启动辅助脚本
├── data/               # 运行时数据缓存（CSV / JSON / SQLite）与生成的 HTML 看板
├── run_dashboard.sh    # macOS / Linux 一键启动脚本
├── run_dashboard.ps1   # Windows PowerShell 一键启动脚本
└── run_dashboard.cmd   # Windows 双击启动脚本
```

## 快速启动

### macOS / Linux
```bash
./run_dashboard.sh
```

### Windows
双击 `run_dashboard.cmd`，或在 PowerShell 中运行：
```powershell
.\run_dashboard.ps1
```

启动后默认访问 `http://127.0.0.1:8765/`：
- 市场情绪仪表盘：`/`
- 指数估值：`/indices/`
- 恐惧贪婪指数：`/fear-greed/`
- 美股估值与信用：`/us-valuation-credit/`
- 股债利差：`/equity-bond-spread/`
- 巴菲特指数：`/buffett-index/`
- 汪汪队 ETF 买盘监控：`/etf-monitor/`
- 大师持仓：`/investor-holdings/`

## 美股估值与信用数据

ERP 的完整历史使用 Shiller 月度 P、E、GS10；最新点以最近已发布月份的盈利、同日标普500收盘价（Yahoo Finance）和10年期美债利率（美国财政部）估算，并独立标出盈利月份。末端虚线表示日度估算与月度历史的连接。

巴菲特指标整段采用 [USMacro 日频序列](https://usmacro.com/indicator/buffett_indicator/)，市值随交易日更新，GDP为最新已公布的年化季度值。该口径与原美联储Z.1季度口径不直接可比，分别保存缓存。证券保证金借款余额同比仍读取 [FINRA 官方月度文件](https://www.finra.org/rules-guidance/key-topics/margin-accounts/margin-statistics)，通常在次月第三周发布，数据所属月份和获取时间分别展示。

启动脚本会刷新这些数据；也可在 `data` 目录运行 `../.venv/Scripts/python.exe ../src/market_us_valuation_credit.py`。各源更新失败时沿用其同口径缓存。

## 大师持仓数据

在总览点击「搜索大师」，可以按中文名、英文名或机构名搜索 GuruTrack 公开目录。确认添加后，主体会保存在本机跟踪列表中，并出现在总览和详情页的投资人选择框。

打开或切换投资人时，服务读取对应的 GuruTrack 公开 HTML，并解析页面内嵌的持仓与变动。总览使用此前成功读取的快照，上游暂时不可用时也可展示同一主体和报告期的缓存。缓存位于 `data/gurutrack_holdings.sqlite3`。

挪威央行投资管理页采用 GuruTrack 的美国上市证券披露口径。对于分批载入的上游页面，表格展示 HTML 中可解析的明细，并标明已载入的条目数。

## 运行单元测试

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p "test_*.py"
```
