// 接口返回的固定文字：资产名、情景说明、性格问卷、利差台规则、各页口径说明。
// 后端改了这些文字，i18n-consistency.spec.ts 会拿 docs/api_samples 核对出来。

/** 资产全称与简称 */
export const assetNames: Record<string, string> = {
  '沪深300指数': 'CSI 300 Index', '沪深300': 'CSI 300',
  '中证500指数': 'CSI 500 Index', '中证500': 'CSI 500',
  '上证红利ETF（510880）': 'SSE Dividend ETF (510880)', '上证红利': 'SSE Dividend',
  '恒生指数（盈富基金2800.HK）': 'Hang Seng Index (Tracker Fund 2800.HK)', '恒生指数': 'Hang Seng',
  '标普500指数（SPY ETF）': 'S&P 500 (SPY ETF)', '标普500': 'S&P 500',
  '纳斯达克100指数（QQQ ETF）': 'Nasdaq-100 (QQQ ETF)', '纳指100': 'Nasdaq-100',
  '欧洲斯托克50指数（FEZ ETF）': 'EURO STOXX 50 (FEZ ETF)', '欧股50': 'EURO STOXX 50',
  '日本股票（iShares MSCI日本ETF·EWJ）': 'Japan Equity (iShares MSCI Japan ETF, EWJ)', '日本股票': 'Japan Equity',
  '韩国股票（iShares MSCI韩国ETF·EWY）': 'Korea Equity (iShares MSCI Korea ETF, EWY)', '韩国股票': 'Korea Equity',
  '10年期国债期货（主力连续）': 'China 10Y Bond Futures (front continuous)', '10Y国债期货': 'China 10Y Futures',
  '中债1-3年期国债（合成总回报）': 'China 1-3Y Government Bonds (synthetic total return)', '1-3年国债': 'China 1-3Y Govt',
  '中债AAA级中短期票据·3年（合成总回报）': 'China AAA 3Y Notes (synthetic total return)', 'AAA中短票': 'China AAA Notes',
  '美国10年期国债期货（ZN）': 'US 10Y Treasury Futures (ZN)', '美10Y期货': 'US 10Y Futures',
  '美元投资级公司债（LQD ETF）': 'US Investment-Grade Bonds (LQD ETF)', '美元IG债': 'US IG Bonds',
  '螺纹钢期货（主力连续）': 'Rebar Futures (front continuous)', '螺纹钢': 'Rebar',
  '沪铜期货（上期所主力连续）': 'SHFE Copper Futures (front continuous)', '沪铜': 'SHFE Copper',
  'WTI原油期货（CL）': 'WTI Crude Futures (CL)', 'WTI原油': 'WTI Crude',
  '布伦特原油期货（BZ）': 'Brent Crude Futures (BZ)', '布伦特': 'Brent',
  'CME黄金期货（GC）': 'CME Gold Futures (GC)', '黄金': 'Gold',
  'CME白银期货（SI）': 'CME Silver Futures (SI)', '白银': 'Silver',
  '美元兑人民币（在岸CNY代理）': 'USD/CNY (onshore proxy)', '美元/人民币': 'USD/CNY',
  '欧元兑美元': 'Euro / US Dollar', '欧元/美元': 'EUR/USD',
  '美元兑日元': 'US Dollar / Japanese Yen', '美元/日元': 'USD/JPY',
  '英镑兑美元': 'British Pound / US Dollar', '英镑/美元': 'GBP/USD',
  '澳元兑美元': 'Australian Dollar / US Dollar', '澳元/美元': 'AUD/USD',
  '美元兑加元': 'US Dollar / Canadian Dollar', '美元/加元': 'USD/CAD',
}

export const dictData: Record<string, string> = {
  ...assetNames,

  // ---- 情景说明（scenarios.json）----
  '最近公布的 5 月 PMI 为 53.4，CPI 同比降到 2.74%，落在复苏象限。价格趋势和宏观象限都看多中国股票，股债利差却接近三年低位，提示股票偏贵。适合看方法之间意见相左时，分歧怎样折算成权重。':
    'The latest published figures, for May, are PMI 53.4 and CPI down to 2.74%; in the recovery quadrant. Price trends and the macro quadrant both favor China equity, while the equity risk premium sits near a three-year low and says stocks are expensive. Shows how disagreement between methods turns into weights.',
  '最近公布的 9 月 PMI 为 47.8，CPI 同比升到 6.36%，落在滞胀象限。中外股票趋势向下、商品向上，股债利差却接近三年高位，提示股票便宜。适合检验行情恶劣时各方法的方向。':
    'The latest published figures, for September, are PMI 47.8 and CPI up to 6.36%; in the stagflation quadrant. Trends point down for equities and up for commodities, while the equity risk premium sits near a three-year high and says stocks are cheap. Tests where each method points in a bad market.',
  '最近公布的 5 月 PMI 为 52.3，CPI 同比升到 3.30%，落在过热象限。宏观象限看多商品、看空中国债券，价格趋势的方向正好相反。适合看两种方法相互抵消时的结果。':
    'The latest published figures, for May, are PMI 52.3 and CPI up to 3.30%; in the overheat quadrant. The macro quadrant favors commodities over China bonds and price trends say the exact opposite. Shows what happens when two methods cancel out.',

  // ---- 性格问卷（personality_quiz.json）----
  '组合单月下跌8%，你的第一反应更接近？': 'Your portfolio falls 8% in one month. What is your first reaction?',
  '逢低加仓，机会来了': 'Buy the dip, this is an opportunity', '持有观望，按纪律办事': 'Hold and stick to the plan',
  '减一部分仓，先降波动': 'Trim to bring volatility down', '大部分止损离场': 'Cut most of it and step aside',
  '你更愿意接受哪种收益路径？': 'Which return path would you rather accept?',
  '年化15%但可能回撤25%': '15% a year with a possible 25% drawdown', '年化10%回撤15%': '10% a year with a 15% drawdown',
  '年化7%回撤8%': '7% a year with an 8% drawdown', '年化4%几乎无回撤': '4% a year with almost no drawdown',
  '你评估一笔配置成败的自然周期是？': 'Over what horizon do you judge an allocation?',
  '三年以上': 'Three years or more', '一年': 'One year', '一个季度': 'One quarter', '一个月以内': 'Within a month',
  '面对短期噪音行情，你倾向于？': 'How do you handle short-term noise?',
  '完全忽略，盯长期逻辑': 'Ignore it and watch the long-term case', '记录但不动作': 'Note it but do nothing',
  '小幅动态微调': 'Make small adjustments', '快进快出捕捉波段': 'Trade in and out to catch the swings',
  '某资产连续上涨三个月，你更可能？': 'An asset has risen three months in a row. What do you do?',
  '顺势加仓，强者恒强': 'Add, strength begets strength', '持有不动': 'Hold', '部分止盈': 'Take some profit',
  '反手减仓等回调': 'Cut and wait for a pullback',
  '你更认同哪句话？': 'Which saying do you agree with most?',
  '趋势是你的朋友': 'The trend is your friend', '别接下落的刀': 'Never catch a falling knife',
  '均值回归是万有引力': 'Mean reversion is gravity', '人弃我取': 'Buy what others throw away',
  '年终复盘时你最在意的指标是？': 'Which figure matters most in your year-end review?',
  '绝对收益率': 'Absolute return', '相对基准超额': 'Excess return over the benchmark', '夏普比率': 'Sharpe ratio',
  '两只产品让你选？': 'Which of these products would you pick?',
  '收益前10%但波动大': 'Top 10% returns, high volatility', '收益前30%波动中等': 'Top 30% returns, medium volatility',
  '收益中游回撤小': 'Average returns, small drawdowns', '几乎不亏但收益平庸': 'Almost never loses, modest returns',
  '远航舰长': 'Voyage Captain', '稳进舵手': 'Steady Helmsman', '价值猎手': 'Value Hunter', '时间的朋友': 'Friend of Time',
  '风口冲浪者': 'Wave Surfer', '敏捷骑手': 'Agile Rider', '逆势狙击手': 'Contrarian Marksman', '波段守望者': 'Swing Watcher',
  '稳健船长': 'Prudent Captain', '压舱石': 'Ballast', '耐心播种者': 'Patient Sower', '守护者': 'Guardian',
  '谨慎追风者': 'Careful Wind Chaser', '雷达哨兵': 'Radar Sentry', '防守反击手': 'Counterattacker', '堡垒建造师': 'Fortress Builder',

  // ---- 利差台 ----
  '|z|≥1.5 开仓 · z 回到 0.5 以内平仓 · 腿按波动率倒数配平':
    'Open at |z| ≥ 1.5 · close when z is back within 0.5 · legs sized by inverse volatility',
  '贵金属内部相对价值：金银对数比价的 1 年 z-score': 'Relative value within precious metals: one-year z-score of the log gold/silver ratio',
  '同一能源链两端的价差回归': 'Mean reversion between the two crude benchmarks',
  '沪深300 / 中证500 风格轮动比价': 'Size rotation: CSI 300 versus CSI 500',
  '中美利率期货比价（利差代理）': 'China versus US bond futures, a proxy for the rate spread',
  '工业金属对黑色系的相对强弱': 'Industrial metals versus ferrous metals',
  '当日收盘定仓并按同一收盘成交，次日起计损益；每个策略两腿名义合计 10% 净值，开平仓按成交名义收取 10bp':
    'Positions are set and filled at the same close and earn from the next day; both legs of a strategy add up to 10% of NAV; 10 bp charged on traded notional',
  '独立叠加账本，默认不改变核心配置权重': 'a separate overlay ledger that does not change the core weights',
  '宏观事件日历来自旧版静态页；策略数字由当前引擎从价格面板现算':
    'The macro calendar comes from an earlier static page; strategy figures are computed live from the price panel',

  // ---- 各页口径说明 ----
  'Demo 合成数据回测，委员会组合与基准同窗同成本口径':
    'Backtest on synthetic demo data; the committee portfolio and the benchmarks share the same window and cost basis',
  '每个调仓日只使用截至当日收盘可见的数据，并按当日收盘价成交；参数全程固定，不逐年重新拟合':
    'Each rebalance uses only data visible at that day\'s close and trades at that close; parameters stay fixed and are not refitted from year to year',
  'Demo 合成数据；所有数字来自 DecisionRecord 与价格面板，无 LLM 生成数字。':
    'Synthetic demo data; every figure comes from the DecisionRecord and the price panel, none from an LLM.',
  '持有期 21 个交易日，α 未扣交易成本；观点命中 = P 加权超额收益方向 vs 观点倾斜方向；桶立场命中 = 桶内资产等权超额收益方向 vs 最终立场方向（中性不计）；全部由确定性代码从 point-in-time 价格解算。':
    'Holding period: 21 trading days; alpha is before trading costs. A view hits when its P-weighted excess return has the same sign as its tilt. A bucket stance hits when the equal-weighted excess return of the bucket has the same sign as the stance (neutral excluded). All resolved by deterministic code from point-in-time prices.',

  // ---- 「资产 + 上限」组合词的后半段 ----
  '明细资产上限': ' cap',
}
