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
- 股债利差：`/equity-bond-spread/`
- 巴菲特指数：`/buffett-index/`
- 汪汪队 ETF 买盘监控：`/etf-monitor/`
- 投资人持仓：`/investor-holdings/`

## 投资人持仓数据

打开或切换投资人时，服务读取对应的 GuruTrack 公开 HTML，并解析页面内嵌的持仓与变动。总览使用此前成功读取的快照，上游暂时不可用时也可展示同一主体和报告期的缓存。缓存位于 `data/gurutrack_holdings.sqlite3`。

挪威央行投资管理页采用 GuruTrack 的美国上市证券披露口径。对于分批载入的上游页面，表格展示 HTML 中可解析的明细，并标明已载入的条目数。

## 运行单元测试

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p "test_*.py"
```
