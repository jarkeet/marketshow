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

CCC 信用分化提供 CCC−BB 剪刀差（bp）、CCC/BB 倍数、CCC/B/BB/整体 HY 四线对比三个视图。四条 ICE OAS 和 DGS10 按同日有效工作日对齐，变化窗口为 20/40 个共同交易日；BB 为零时比率留空。各指标独立使用连续四档，不设置额外中间类别。CCC 边界为750/1,000/1,500 bp，剪刀差为500/850/1,200 bp，比率为3/4.5/6倍，恰等于边界归较高档。这些是衔接用户原经验表的项目显示参数，不是统计校准或官方标准。动态信号区分尾部高压、阶梯传染预警、良性修复与恶性传染迹象，不直接判定系统性危机。新口径单独缓存为 `us_ccc_tiering_v2_cache.json`，不混用旧 CCC−HY 缓存。FRED 自 2026 年 4 月起仅提供滚动三年 ICE 数据，页面展示实际覆盖，不计算 1996 年以来历史分位；完整历史需另接同口径数据源。

2026-12-10 阈值核查：[FRED 的 CCC OAS 定义](https://fred.stlouisfed.org/series/BAMLH0A3HYC)未给出市场状态分档；[RPIA 2024Q2 研究第4页](https://rpia.ca/docs/default-source/newsletters/credit-market-themes-in-5-charts---q2-2024.pdf)及[Xponance 2026Q3 研究](https://www.xponance.com/the-bill-comes-due-q3-2026-fixed-income-review-and-outlook/)支持用 CCC/BB 比率讨论信用分化，但未提供本页整套固定阈值。研究用途、原始数据定义与项目分档参数需分别理解，不能用这些链接声称四档阈值已经得到验证。

SLOOS 使用美联储净变化幅度定义，按收紧/放宽方向展开为九档：≤−50%、(−50%,−20%)、[−20%,−10%)、[−10%,−5%)、[−5%,5%]、(5%,10%]、(10%,20%]、(20%,50%)、≥50%。大中型企业与小企业的最新标签、历史提示和规则表共用定义。2026-12-10重新查阅[美联储2026年4月调查脚注3](https://www.federalreserve.gov/data/sloos/sloos-202604.htm)、[2026年10月调查](https://www.federalreserve.gov/data/sloos/sloos-202610.htm)和[2023年6月货币政策报告](https://www.federalreserve.gov/monetarypolicy/2023-06-mpr-part1.htm)后，页面改为“信贷环境含义”和“看盘要点”，不再展示分档历史频率、回测结论或未经验证的股票操作建议。第三、四列是官方定义与报告的阅读提示，不是美联储衰退或买卖评级。净比例衡量变化方向和覆盖面，不是标准的绝对水平；正值回落仍可能是净收紧。

SLOOS 两条 FRED 原始序列从1990年二季度开始，默认展示全部历史（截至2026年四季度为147期），另提供近20年范围。ALFRED 日历已核实的季度按发布日期绘制实心点；缺少发布日期记录的早期季度保留原始值，按统计季度首日定位为空心点，提示明确注明“非发布日期”。此类早期记录适合观察信用周期，不能把季度首日视为当时已知的数据发布时间用于回测；全部历史值仍是当前修订口径。

此前的 SLOOS 历史统计脚本 `scripts/audit_sloos_history.py` 及 `data/sloos_backtest/` 输入和结果保留备查，当前页面不引用这些统计，也不自动执行回测。

美债曲线改按用户《完整评级与实战分析手册》执行，旧版说明由新手册替换。FRED `T10Y3M` 为主裁判，`T10Y2Y` 为前哨；官方期限利差乘100转换为bp。主曲线五档为 `<−50`、`[−50,0)`、`[0,50)`、`[50,150]`、`>150` bp，依次用深红、橙、黄、绿、蓝实线着色；前哨用灰色虚线。另可切换按牛陡、熊陡、牛平、熊平分段着色，异向或单端变化不硬归四形态。

动态窗口为20/60个有效观测日；连续倒挂跨满30/90个自然日分别确认1/3个月持续性。“近期结束深度倒挂”定义为曾低于−50bp且持续倒挂满30日的阶段结束后60个有效日内；“快速牛陡”要求两端均下行、短端降幅更大且所选窗口利差扩大至少25bp。上述数值将手册模糊术语落成可调整参数，不是官方评级标准。`src/market_yield_curve.py` 统一生成静态、动态和按优先级匹配的组合状态，页面20/60日按钮共用结果。

组合规则先检查倒挂后快速牛陡与信用压力，再检查持续性及双曲线背离。HY严格大于500bp或SLOOS任一企业组严格大于20%可确认手册红灯；未满足则显示待信用确认。信用仅取截至曲线日期已发布的最近记录：HY/BB有效期7日，SLOOS有效期150日，发布日期未核实的季度不参与确认。绿灯还要求HY<400bp、BB<300bp且20日走阔<25bp、SLOOS未超20%；熊陡的复苏或债务压力属性需要外部证据，不能由两条收益率自动推断。

长短端DGS报价用于解释驱动力；FRED期限利差先更新时，只用财政部同日CSV补齐末端缺报价，不覆盖既有历史。与官方利差偏差超过2bp的端点留空，保留官方水位；缺端点时不生成动态形态。历史按截至该日的当前修订数据解释，不是当时数据版本回测。手册概率只标为参考区间，不输出或冒充[纽约联储概率模型](https://www.newyorkfed.org/medialibrary/media/research/capital_markets/ycfaq.pdf)。新缓存使用 `us_curve2_manual_v3_cache.json`、`us_curve3_manual_v3_cache.json`。

## 大师持仓数据

在总览点击「搜索大师」，可以按中文名、英文名或机构名搜索 GuruTrack 公开目录。确认添加后，主体会保存在本机跟踪列表中，并出现在总览和详情页的投资人选择框。

打开或切换投资人时，服务读取对应的 GuruTrack 公开 HTML，并解析页面内嵌的持仓与变动。总览使用此前成功读取的快照，上游暂时不可用时也可展示同一主体和报告期的缓存。缓存位于 `data/gurutrack_holdings.sqlite3`。

挪威央行投资管理页采用 GuruTrack 的美国上市证券披露口径。对于分批载入的上游页面，表格展示 HTML 中可解析的明细，并标明已载入的条目数。

## 运行单元测试

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p "test_*.py"
```
