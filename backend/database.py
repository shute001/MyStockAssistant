import datetime

from sqlalchemy import create_engine, event, Column, Integer, String, Float, DateTime, Text, Boolean, ForeignKey, UniqueConstraint

from sqlalchemy.ext.declarative import declarative_base

from sqlalchemy.orm import sessionmaker, relationship

from config import settings



engine = create_engine(

    settings.DATABASE_URL, 

    connect_args={"check_same_thread": False, "timeout": 15} if "sqlite" in settings.DATABASE_URL else {}

)



SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

if "sqlite" in settings.DATABASE_URL:
    @event.listens_for(engine, "connect")
    def _set_sqlite_wal_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=15000;")
            cursor.execute("PRAGMA cache_size=-32000;")
        finally:
            cursor.close()

Base = declarative_base()



def get_db():

    db = SessionLocal()

    try:

        yield db

    finally:

        db.close()



def bj_now():

    """Return China Beijing local time (UTC+8)"""

    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).replace(tzinfo=None)



class Stock(Base):

    __tablename__ = "stocks"



    symbol = Column(String, primary_key=True, index=True)  # e.g., "600519", "000001"

    name = Column(String, index=True)

    market = Column(String, default="A股")  # e.g., 主板/创业板/科创板

    industry = Column(String, nullable=True)

    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)



    positions = relationship("Position", back_populates="stock", cascade="all, delete-orphan")

    watchlists = relationship("Watchlist", back_populates="stock", cascade="all, delete-orphan")



class Position(Base):

    __tablename__ = "positions"



    id = Column(Integer, primary_key=True, index=True)

    symbol = Column(String, ForeignKey("stocks.symbol"), nullable=False)

    cost_price = Column(Float, nullable=False, default=0.0)

    current_volume = Column(Integer, nullable=False, default=0)

    position_ratio = Column(Float, default=0.0)  # 持仓占比 %

    strategy_tag = Column(String, default="长线持有")  # 长线/短线/套牢/高吸低抛

    created_at = Column(DateTime, default=bj_now)

    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)



    stock = relationship("Stock", back_populates="positions")



class Watchlist(Base):

    __tablename__ = "watchlists"



    id = Column(Integer, primary_key=True, index=True)

    symbol = Column(String, ForeignKey("stocks.symbol"), nullable=False)

    category = Column(String, default="观察池")  # 观察池/拟建仓/强支撑

    target_buy_price = Column(Float, nullable=True)

    stop_loss_price = Column(Float, nullable=True)

    remark = Column(Text, nullable=True)

    created_at = Column(DateTime, default=bj_now)



    stock = relationship("Stock", back_populates="watchlists")



class AnalysisReport(Base):

    __tablename__ = "analysis_reports"



    id = Column(Integer, primary_key=True, index=True)

    report_type = Column(String, default="DAILY_PORTFOLIO")  # DAILY_PORTFOLIO / SINGLE_STOCK

    provider_model = Column(String, default="deepseek-chat")

    input_summary = Column(Text, nullable=True)  # 送入 AI 的数据摘要 JSON

    content_md = Column(Text, nullable=False)    # AI 生成的 Markdown 报告

    generated_at = Column(DateTime, default=bj_now)



class LLMConfig(Base):

    __tablename__ = "llm_configs"



    id = Column(Integer, primary_key=True, index=True)

    provider_name = Column(String, unique=True, index=True)  # deepseek, kimi, qwen, custom

    api_key = Column(String, nullable=True)

    base_url = Column(String, nullable=True)

    selected_model = Column(String, default="deepseek-chat")

    is_active = Column(Boolean, default=False)

    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)



class TradeRecord(Base):

    __tablename__ = "trade_records"



    id = Column(Integer, primary_key=True, index=True)

    symbol = Column(String, nullable=False, index=True)

    name = Column(String, nullable=False)

    trade_type = Column(String, nullable=False, default="BUY")  # "BUY" | "SELL"

    price = Column(Float, nullable=False, default=0.0)

    volume = Column(Integer, nullable=False, default=0)

    amount = Column(Float, nullable=False, default=0.0)

    trade_date = Column(DateTime, default=bj_now)

    fee = Column(Float, default=0.0)

    strategy_reason = Column(Text, nullable=True)  # 交易买卖理由/心得总结

    is_planned = Column(Boolean, default=True)      # 是否为计划内交易

    trade_tag = Column(String, default="计划内执行")  # 交易标签 (如: 突破买入/回调建仓/冲动追高/止损出局)

    created_at = Column(DateTime, default=bj_now)



class AgentMemory(Base):

    __tablename__ = "agent_memories"



    id = Column(Integer, primary_key=True, index=True)

    agent_name = Column(String, default="TradeReviewAgent", index=True)

    memory_type = Column(String, default="USER_HABIT")  # USER_HABIT / LESSON_LEARNED / TRADING_STYLE

    content = Column(Text, nullable=False)               # 记忆内容

    importance = Column(Integer, default=3)             # 重要程度 1-5

    source_info = Column(String, nullable=True)          # 产生来源说明 (如 2026-09-02 复盘)

    category = Column(String, default="SHORT_TERM")     # SHORT_TERM (股票短线) | MID_TERM (股票中线) | LONG_TERM (股票长线) | ETF_FUND (ETF/基金) | GENERAL (通用风控)

    created_at = Column(DateTime, default=bj_now)

    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)



class PushConfig(Base):

    __tablename__ = "push_configs"



    id = Column(Integer, primary_key=True, index=True)

    channel = Column(String, default="serverchan", index=True)  # serverchan | pushplus | wechat_work

    secret_key = Column(String, nullable=True)  # SendKey / Token / Webhook URL

    is_enabled = Column(Boolean, default=False)

    auto_push_review = Column(Boolean, default=False)

    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)



class AccountFund(Base):

    __tablename__ = "account_funds"



    id = Column(Integer, primary_key=True, index=True)

    total_assets = Column(Float, default=195305.74)      # 总资产 (元)

    available_cash = Column(Float, default=67316.68)     # 可用金额 (元)

    cash_balance = Column(Float, default=314.13)         # 资金余额 (元)

    withdrawable_cash = Column(Float, default=314.13)    # 可取金额 (元)

    frozen_amount = Column(Float, default=-67002.55)     # 冻结金额 (元)

    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)



class StockKline(Base):

    __tablename__ = "stock_klines"



    id = Column(Integer, primary_key=True, index=True)

    symbol = Column(String, nullable=False, index=True)      # e.g., "600519"

    date = Column(String, nullable=False, index=True)        # e.g., "2026-09-16"

    open = Column(Float, nullable=False)

    close = Column(Float, nullable=False)

    high = Column(Float, nullable=False)

    low = Column(Float, nullable=False)

    volume = Column(Integer, default=0)                      # 成交量

    amount = Column(Float, default=0.0)                      # 成交额

    pct_chg = Column(Float, default=0.0)                     # 涨跌幅 %

    turnover = Column(Float, default=0.0)                    # 换手率 %

    # 均线系统 (短中长)

    ma5 = Column(Float, nullable=True)

    ma10 = Column(Float, nullable=True)

    ma20 = Column(Float, nullable=True)

    ma60 = Column(Float, nullable=True)

    ma120 = Column(Float, nullable=True)                     # 半年线

    ma250 = Column(Float, nullable=True)                     # 年线 (牛熊线)

    # 动量与摆动指标

    macd_dif = Column(Float, nullable=True)

    macd_dea = Column(Float, nullable=True)

    macd_hist = Column(Float, nullable=True)

    kdj_k = Column(Float, nullable=True)

    kdj_d = Column(Float, nullable=True)

    kdj_j = Column(Float, nullable=True)

    rsi6 = Column(Float, nullable=True)

    rsi12 = Column(Float, nullable=True)

    rsi24 = Column(Float, nullable=True)

    boll_up = Column(Float, nullable=True)

    boll_mid = Column(Float, nullable=True)

    boll_down = Column(Float, nullable=True)

    vol_ratio = Column(Float, nullable=True)                 # 量比 (Vol / Vol_MA5)

    created_at = Column(DateTime, default=bj_now)



    __table_args__ = (

        UniqueConstraint('symbol', 'date', name='uq_stock_kline_symbol_date'),

    )





class PositionCondition(Base):

    __tablename__ = "position_conditions"



    id = Column(Integer, primary_key=True, index=True)

    symbol = Column(String, nullable=False, index=True)

    name = Column(String, nullable=False)

    condition_type = Column(String, nullable=False)  # TARGET_PROFIT, STOP_LOSS, MA_CROSS_BELOW, MA_CROSS_ABOVE, MACD_DEATH_CROSS, MACD_GOLDEN_CROSS, TRAILING_STOP

    condition_label = Column(String, nullable=True)  # e.g., "跌破20日均线止损"

    target_value = Column(Float, nullable=True)       # 目标价格或目标百分比

    ma_period = Column(Integer, nullable=True)        # 5, 10, 20, 60, 120, 250

    trail_percent = Column(Float, nullable=True)      # 移动回撤百分比

    highest_price = Column(Float, nullable=True)      # 监控期间最高价

    notify_wechat = Column(Boolean, default=True)

    notify_popup = Column(Boolean, default=True)

    is_active = Column(Boolean, default=True)

    is_triggered = Column(Boolean, default=False)

    triggered_at = Column(DateTime, nullable=True)

    trigger_reason = Column(Text, nullable=True)

    strategy_note = Column(Text, nullable=True)
    trigger_mode = Column(String(20), default="INTRADAY")  # INTRADAY | LATE_SESSION (14:45尾盘确认防洗盘)
    require_ai_recheck = Column(Boolean, default=False)
    ai_recheck_result = Column(String(50), nullable=True)  # CONFIRMED_BUY, AVERTED, PENDING
    ai_recheck_reason = Column(Text, nullable=True)

    created_at = Column(DateTime, default=bj_now)

    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)





class AlertNotification(Base):

    __tablename__ = "alert_notifications"



    id = Column(Integer, primary_key=True, index=True)

    condition_id = Column(Integer, nullable=True, index=True)

    symbol = Column(String, nullable=False, index=True)

    name = Column(String, nullable=False)

    alert_type = Column(String, nullable=False)      # STOP_LOSS, TAKE_PROFIT, MA, MACD, TRAILING

    title = Column(String, nullable=False)

    message = Column(Text, nullable=False)

    trigger_price = Column(Float, nullable=True)

    cost_price = Column(Float, nullable=True)

    profit_ratio = Column(Float, nullable=True)

    is_read = Column(Boolean, default=False, index=True)

    wechat_status = Column(String, default="PENDING") # SENT, FAILED, DISABLED

    created_at = Column(DateTime, default=bj_now)





class ScreenerRecommendationRecord(Base):

    __tablename__ = "screener_recommendations"



    id = Column(Integer, primary_key=True, index=True)

    report_id = Column(Integer, nullable=True, index=True)

    symbol = Column(String(10), nullable=False, index=True)

    name = Column(String(50), nullable=False)

    scope = Column(String(30), default="ALL")  # ALL, SHORT_TERM, MID_TERM, LONG_TERM_ETF

    tier_category = Column(String(50), nullable=False)  # ⚡ 短线交易 / 📈 中线波段 / 🛡️ 长线价值/ETF

    recommend_date = Column(String(20), nullable=False, index=True)  # YYYY-MM-DD

    recommend_price = Column(Float, nullable=False)  # 推荐时的基准市价

    suggested_buy_range = Column(String(50), nullable=True)  # 建议买入区间

    stop_loss_price = Column(Float, nullable=True)  # 建议硬止损位

    target_price = Column(Float, nullable=True)  # 建议止盈目标位

    target_profit_pct = Column(Float, nullable=True)  # 预期目标涨幅%

    core_thesis = Column(Text, nullable=True)  # 核心推选逻辑/战法

    indicators_snapshot = Column(Text, nullable=True)  # 推选时刻的技术指标 JSON 快照

    status = Column(String(20), default="TRACKING", index=True)  # TRACKING, HIT_TARGET, HIT_STOP_LOSS, CLOSED

    latest_price = Column(Float, nullable=True)  # 最新市价

    current_profit_pct = Column(Float, default=0.0)  # 当前累计收益率%

    max_profit_pct = Column(Float, default=0.0)  # 推荐后最高触及涨幅%

    max_loss_pct = Column(Float, default=0.0)  # 推荐后最大回撤跌幅%

    last_evaluated_at = Column(DateTime, nullable=True)

    macro_regime = Column(String(20), default="NEUTRAL")

    is_dca_candidate = Column(Boolean, default=False)

    created_at = Column(DateTime, default=bj_now)

    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)





class ScreenerStrategyConfig(Base):

    __tablename__ = "screener_strategy_configs"



    id = Column(Integer, primary_key=True, index=True)

    config_key = Column(String(50), unique=True, default="CURRENT_FUNNEL_CONFIG")

    min_amount_wan = Column(Float, default=2000.0)  # 最低成交额(万元)

    min_etf_amount_wan = Column(Float, default=1000.0)  # ETF最低成交额(万元)

    short_momentum_low = Column(Float, default=2.0)  # 短线动量下限%

    short_momentum_high = Column(Float, default=6.5)  # 短线动量上限%

    require_weekly_ma20 = Column(Boolean, default=True)  # 是否要求站稳周线MA20生命线

    default_stop_loss_pct = Column(Float, default=-4.5)  # 默认硬止损位%

    default_take_profit_pct = Column(Float, default=12.0)  # 默认目标止盈位%

    params_json = Column(Text, nullable=True)  # 分账户模式完整运行时参数 JSON

    cooldown_until = Column(DateTime, nullable=True)  # 进化后冷却截止时间

    evolution_version = Column(Integer, default=1)  # 进化代数

    last_evolution_summary = Column(Text, nullable=True)  # 最后一次进化理由

    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)


class PaperEvolutionAuditLog(Base):
    """Audit history for per-account tiered parameter evolution proposals, applications, and rollbacks."""

    __tablename__ = "paper_evolution_audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    account_mode = Column(String(30), nullable=False, index=True)  # SHORT_TERM | MID_TERM | LONG_TERM | ETF_DCA
    version = Column(Integer, default=1)
    status = Column(String(20), default="PROPOSED", index=True)    # PROPOSED | APPLIED | ROLLED_BACK | REJECTED
    before_params_json = Column(Text, nullable=True)
    after_params_json = Column(Text, nullable=True)
    metrics_json = Column(Text, nullable=True)
    summary = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=bj_now, index=True)





class StrategyWeightRecord(Base):

    __tablename__ = "strategy_weights"



    id = Column(Integer, primary_key=True, index=True)

    strategy_id = Column(String(50), unique=True, index=True)  # e.g. SHORT_DIVERGENCE

    strategy_name = Column(String(100), nullable=False)

    tier = Column(String(30), default="SHORT_TERM")  # SHORT_TERM / MID_TERM / LONG_TERM_ETF

    weight = Column(Integer, default=50)  # 动态权重 0~100

    win_rate = Column(Float, default=50.0)  # 实盘追踪胜率%

    total_samples = Column(Integer, default=0)  # 追踪样本数

    avg_profit_pct = Column(Float, default=0.0)  # 平均收益率%

    is_active = Column(Boolean, default=True)  # True 正常推荐 / False 触发熔断

    fuse_reason = Column(String(255), default="正常运行")

    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)





class MacroPolicyEvent(Base):

    __tablename__ = "macro_policy_events"

    id = Column(Integer, primary_key=True, index=True)
    event_key = Column(String(128), unique=True, index=True, nullable=False)
    title = Column(String(300), nullable=False)
    summary = Column(Text, nullable=True)
    region = Column(String(20), default="中国", index=True)          # 中国 | 美国 | 全球
    policy_category = Column(String(30), default="产业政策", index=True)  # 货币政策 | 财政政策 | 产业政策 | 关税地缘 | 宏观数据 | 市场监管
    sentiment = Column(String(20), default="中性")                    # 利好 | 利空 | 中性
    affected_sectors = Column(String(255), nullable=True)            # 逗号分隔受影响板块
    importance = Column(Integer, default=4)                          # 1-5
    source = Column(String(50), default="财联社重磅")
    url = Column(String(500), nullable=True)
    published_at = Column(DateTime, default=bj_now, index=True)
    expires_at = Column(DateTime, nullable=False, index=True)
    is_pinned = Column(Boolean, default=False)
    is_manual = Column(Boolean, default=False)
    created_at = Column(DateTime, default=bj_now)


class EconomicCalendarEvent(Base):

    __tablename__ = "economic_calendar_events"

    id = Column(Integer, primary_key=True, index=True)
    event_key = Column(String(160), unique=True, index=True, nullable=False)
    event_date = Column(String(20), nullable=False, index=True)      # YYYY-MM-DD
    event_time = Column(String(10), default="00:00")                 # HH:MM
    country = Column(String(30), default="中国", index=True)
    event_type = Column(String(20), default="DATA")                  # DATA | EVENT | HOLIDAY
    title = Column(String(300), nullable=False)
    importance = Column(Integer, default=3)                          # 1-5
    previous_val = Column(String(50), nullable=True)
    consensus_val = Column(String(50), nullable=True)
    actual_val = Column(String(50), nullable=True)
    surprise_tag = Column(String(30), default="待公布")              # 待公布 | 超预期 | 低于预期 | 符合预期 | 已发布
    impact_note = Column(String(255), nullable=True)
    source = Column(String(50), default="财联社日历")
    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)


class BacktestRunRecord(Base):
    """Persisted backtest snapshots for side-by-side comparison and iterative AI parameter tuning."""

    __tablename__ = "backtest_run_records"

    id = Column(Integer, primary_key=True, index=True)
    strategy_id = Column(String(60), nullable=False, index=True)
    strategy_name = Column(String(120), nullable=False)
    is_dca = Column(Boolean, default=False)
    target_type = Column(String(20), default="POOL")
    symbol = Column(String(20), nullable=True)
    pool_type = Column(String(40), nullable=True)
    target_desc = Column(String(120), nullable=True)
    test_days = Column(Integer, default=500)
    start_date = Column(String(20), nullable=True)
    end_date = Column(String(20), nullable=True)
    initial_capital = Column(Float, default=100000.0)
    params_json = Column(Text, nullable=True)
    total_return_pct = Column(Float, default=0.0)
    annualized_return_pct = Column(Float, default=0.0)
    benchmark_return_pct = Column(Float, default=0.0)
    alpha_pct = Column(Float, default=0.0)
    max_drawdown_pct = Column(Float, default=0.0)
    sharpe_ratio = Column(Float, default=0.0)
    win_rate = Column(Float, default=0.0)
    profit_loss_ratio = Column(Float, default=0.0)
    total_trades = Column(Integer, default=0)
    total_dca_buys = Column(Integer, default=0)
    partial_tp_count = Column(Integer, default=0)
    note = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=bj_now, index=True)


class EtfDcaPaperPlan(Base):
    """Live Paper-Trading ETF DCA Plan (tracks simulated pyramid buys & 3-stage partial take-profits)."""

    __tablename__ = "etf_dca_paper_plans"

    id = Column(Integer, primary_key=True, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    strategy_id = Column(String(60), default="ETF_WEEKLY_INFLECTION_DCA")
    total_budget = Column(Float, default=30000.0)       # 计划总预算 (元)
    base_tranches = Column(Integer, default=20)         # 计划基础份数 (2~200份)
    per_installment_amount = Column(Float, nullable=True)  # 每次基础定投金额 (元, 为空时按总预算÷份数均分)
    dca_interval_days = Column(Integer, default=10)     # 定投间隔交易日 (5=每周, 10=双周, 20=每月)
    dca_weekday = Column(Integer, default=-1)           # -1=不限, 0~4=周一~周五
    max_entry_pct = Column(Float, default=55.0)         # 最高允许定投的历史3年百分位
    tp1_pct = Column(Float, default=0.18)               # 一档分批止盈 (卖30%)
    tp2_pct = Column(Float, default=0.32)               # 二档分批止盈 (再卖50%余仓)
    tail_drawdown_pct = Column(Float, default=0.12)     # 尾仓回撤止盈阈值
    status = Column(String(20), default="ACTIVE", index=True)  # ACTIVE | PAUSED | COMPLETED
    tp_stage = Column(Integer, default=0)               # 0=定投吸筹, 1=已一档止盈, 2=已二档止盈, 3=已清仓结案
    current_shares = Column(Integer, default=0)
    avg_cost = Column(Float, default=0.0)
    cost_basis = Column(Float, default=0.0)             # 当前剩余持仓总成本
    total_invested = Column(Float, default=0.0)         # 历史累计投入总金额
    realized_pnl = Column(Float, default=0.0)           # 累计已落袋净盈亏
    total_fees = Column(Float, default=0.0)
    peak_price = Column(Float, default=0.0)
    tranches_bought = Column(Integer, default=0)
    last_buy_date = Column(String(20), nullable=True)   # YYYY-MM-DD
    last_evaluated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=bj_now, index=True)


class EtfDcaPaperLog(Base):
    """Chronological simulated buy/sell execution log for an ETF DCA Paper Plan."""

    __tablename__ = "etf_dca_paper_logs"

    id = Column(Integer, primary_key=True, index=True)
    plan_id = Column(Integer, ForeignKey("etf_dca_paper_plans.id"), nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    action = Column(String(10), nullable=False)         # BUY | SELL
    trade_date = Column(String(20), nullable=False)
    price = Column(Float, nullable=False)
    shares = Column(Integer, nullable=False)
    amount = Column(Float, nullable=False)
    fee = Column(Float, default=0.0)
    tranche_no = Column(Integer, default=1)
    avg_cost_after = Column(Float, default=0.0)
    hist_pct = Column(Float, nullable=True)
    multiplier = Column(Float, default=1.0)
    return_pct = Column(Float, nullable=True)
    net_profit = Column(Float, nullable=True)
    reason = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=bj_now)


class StockPaperPosition(Base):
    """Multi-Sleeve Virtual Equity Book: Stock Paper-Trading Position (SHORT_TERM / MID_TERM / LONG_TERM)."""

    __tablename__ = "stock_paper_positions"

    id = Column(Integer, primary_key=True, index=True)
    account_mode = Column(String(30), default="MID_TERM", index=True)  # SHORT_TERM | MID_TERM | LONG_TERM
    symbol = Column(String(20), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    strategy_id = Column(String(60), default="MULTI_TF_TREND_PULLBACK", index=True)
    tier_code = Column(String(30), default="MID_TERM")
    macro_regime = Column(String(20), default="NEUTRAL", index=True)
    entry_date = Column(String(20), nullable=False, index=True)      # YYYY-MM-DD
    entry_price = Column(Float, nullable=False)
    shares = Column(Integer, nullable=False)
    cost_basis = Column(Float, nullable=False)                       # 含佣金与滑点总成本
    stop_loss_price = Column(Float, nullable=True)
    target_price = Column(Float, nullable=True)
    trailing_high = Column(Float, default=0.0)
    trailing_trigger_pct = Column(Float, nullable=True)
    trailing_drawdown_pct = Column(Float, nullable=True)
    exit_ma_period = Column(Integer, default=20)
    max_holding_bars = Column(Integer, default=45)
    bars_held = Column(Integer, default=0)
    status = Column(String(20), default="OPEN", index=True)          # OPEN | CLOSED
    exit_date = Column(String(20), nullable=True)
    exit_price = Column(Float, nullable=True)
    exit_reason = Column(String(300), nullable=True)
    realized_pnl = Column(Float, default=0.0)
    return_pct = Column(Float, default=0.0)
    mfe_pct = Column(Float, default=0.0)                             # Max Favorable Excursion %
    mae_pct = Column(Float, default=0.0)                             # Max Adverse Excursion %
    sl_swept = Column(Boolean, nullable=True)                        # Whether price rebounded > entry within 10 bars after SL
    created_at = Column(DateTime, default=bj_now, index=True)
    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)


class StockPaperTradeLog(Base):
    """Chronological simulated BUY/SELL trade log for Multi-Sleeve Equity Paper Books."""

    __tablename__ = "stock_paper_trade_logs"

    id = Column(Integer, primary_key=True, index=True)
    position_id = Column(Integer, ForeignKey("stock_paper_positions.id"), nullable=False, index=True)
    account_mode = Column(String(30), default="MID_TERM", index=True)
    symbol = Column(String(20), nullable=False, index=True)
    name = Column(String(80), nullable=False)
    action = Column(String(10), nullable=False)                      # BUY | SELL
    trade_date = Column(String(20), nullable=False)
    price = Column(Float, nullable=False)
    shares = Column(Integer, nullable=False)
    amount = Column(Float, nullable=False)
    fee = Column(Float, default=0.0)
    strategy_id = Column(String(60), nullable=True)
    macro_regime = Column(String(20), default="NEUTRAL")
    return_pct = Column(Float, nullable=True)
    net_profit = Column(Float, nullable=True)
    reason = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=bj_now, index=True)


class HistoricalCycleCase(Base):
    """Curated & auto-archived A-share historical bull/bear inflection cases (SH_MAIN / CHINEXT / STAR50)."""

    __tablename__ = "historical_cycle_cases"

    id = Column(Integer, primary_key=True, index=True)
    case_key = Column(String(100), unique=True, index=True, nullable=False)
    board = Column(String(20), index=True, nullable=False)           # SH_MAIN | CHINEXT | STAR50
    index_symbol = Column(String(20), nullable=False)                # sh000001 | sz399006 | sh000688
    cycle_group = Column(String(120), default="")
    inflection_type = Column(String(40), index=True, nullable=False) # POLICY_BOTTOM | MARKET_BOTTOM | BULL_LAUNCH | MID_CORRECTION | COOLING_SIGNAL | BULL_TOP | BEAR_CAPITULATION
    node_date = Column(String(20), index=True, nullable=False)       # YYYY-MM-DD
    window_start = Column(String(20), nullable=True)
    window_end = Column(String(20), nullable=True)
    point_level = Column(Float, nullable=True)
    point_confidence = Column(String(20), default="EXACT")           # EXACT | APPROX
    title = Column(String(200), nullable=False)
    policy_grade = Column(String(10), default="B")                   # S | A | B
    policy_direction = Column(String(20), default="NEUTRAL")         # EASING | TIGHTENING | NEUTRAL
    payload_json = Column(Text, nullable=True)                       # Full serialized case dict
    is_builtin = Column(Boolean, default=True)
    is_auto_archived = Column(Boolean, default=False)
    verified_status = Column(String(20), default="UNVERIFIED")       # UNVERIFIED | VERIFIED | MISMATCH | NO_DATA
    verified_point = Column(Float, nullable=True)
    verified_note = Column(String(300), nullable=True)
    created_at = Column(DateTime, default=bj_now, index=True)
    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)


class PolicyReactionRecord(Base):
    """Post-policy market reaction tracker (T+1 / T+5 / T+20 across SH_MAIN / CHINEXT / STAR50)."""

    __tablename__ = "policy_reaction_records"

    id = Column(Integer, primary_key=True, index=True)
    policy_event_id = Column(Integer, nullable=True, index=True)     # MacroPolicyEvent.id
    title = Column(String(300), nullable=False)
    published_date = Column(String(20), nullable=False, index=True)  # YYYY-MM-DD
    policy_grade = Column(String(10), default="B")                   # S | A | B
    policy_direction = Column(String(20), default="NEUTRAL")         # EASING | TIGHTENING | NEUTRAL
    board_reactions_json = Column(Text, nullable=True)               # {board: {t1_pct, t5_pct, t20_pct, volume_ratio}}
    reaction_label = Column(String(80), default="待观察")
    created_at = Column(DateTime, default=bj_now, index=True)
    updated_at = Column(DateTime, default=bj_now, onupdate=bj_now)


def init_db():

    Base.metadata.create_all(bind=engine)

    # Ensure missing columns exist for SQLite schema backward compatibility

    try:

        from sqlalchemy import text

        with engine.connect() as conn:

            conn.execute(text("ALTER TABLE trade_records ADD COLUMN is_planned BOOLEAN DEFAULT 1;"))

            conn.commit()

    except Exception:

        pass

    try:

        from sqlalchemy import text

        with engine.connect() as conn:

            conn.execute(text("ALTER TABLE trade_records ADD COLUMN trade_tag VARCHAR DEFAULT '计划内执行';"))

            conn.commit()

    except Exception:

        pass

    # account_funds backward compatibility (in case older DB lacks columns)

    _account_funds_migrations = [

        "ALTER TABLE account_funds ADD COLUMN total_assets REAL DEFAULT 0.0;",

        "ALTER TABLE account_funds ADD COLUMN available_cash REAL DEFAULT 0.0;",

        "ALTER TABLE account_funds ADD COLUMN cash_balance REAL DEFAULT 0.0;",

        "ALTER TABLE account_funds ADD COLUMN withdrawable_cash REAL DEFAULT 0.0;",

        "ALTER TABLE account_funds ADD COLUMN frozen_amount REAL DEFAULT 0.0;",

        "ALTER TABLE account_funds ADD COLUMN updated_at DATETIME;",

    ]

    from sqlalchemy import text

    # position_conditions backward compatibility
    _position_conditions_migrations = [
        "ALTER TABLE position_conditions ADD COLUMN require_ai_recheck BOOLEAN DEFAULT 0;",
        "ALTER TABLE position_conditions ADD COLUMN ai_recheck_result VARCHAR(50);",
        "ALTER TABLE position_conditions ADD COLUMN ai_recheck_reason TEXT;",
        "ALTER TABLE position_conditions ADD COLUMN trigger_mode VARCHAR(20) DEFAULT 'INTRADAY';",
    ]
    for _sql in _position_conditions_migrations:
        try:
            with engine.connect() as conn:
                conn.execute(text(_sql))
                conn.commit()
        except Exception:
            pass

    for _sql in _account_funds_migrations:

        try:

            with engine.connect() as conn:

                conn.execute(text(_sql))

                conn.commit()

        except Exception:

            pass



    try:

        with engine.connect() as conn:

            conn.execute(text("ALTER TABLE agent_memories ADD COLUMN category VARCHAR DEFAULT 'SHORT_TERM';"))

            conn.commit()

    except Exception:

        pass

    # screener_recommendations & Option C Multi-Sleeve 4-Account schema migrations
    _screener_rec_migrations = [
        "ALTER TABLE screener_recommendations ADD COLUMN macro_regime VARCHAR(20) DEFAULT 'NEUTRAL';",
        "ALTER TABLE screener_recommendations ADD COLUMN is_dca_candidate BOOLEAN DEFAULT 0;",
        "ALTER TABLE etf_dca_paper_plans ADD COLUMN per_installment_amount REAL;",
        "ALTER TABLE screener_strategy_configs ADD COLUMN params_json TEXT;",
        "ALTER TABLE screener_strategy_configs ADD COLUMN cooldown_until DATETIME;",
        "ALTER TABLE stock_paper_positions ADD COLUMN account_mode VARCHAR(30) DEFAULT 'MID_TERM';",
        "ALTER TABLE stock_paper_positions ADD COLUMN trailing_trigger_pct REAL;",
        "ALTER TABLE stock_paper_positions ADD COLUMN trailing_drawdown_pct REAL;",
        "ALTER TABLE stock_paper_trade_logs ADD COLUMN account_mode VARCHAR(30) DEFAULT 'MID_TERM';",
    ]
    for _sql in _screener_rec_migrations:
        try:
            with engine.connect() as conn:
                conn.execute(text(_sql))
                conn.commit()
        except Exception:
            pass

    # One-time backfill for legacy stock_paper_positions / stock_paper_trade_logs missing account_mode
    try:
        with engine.connect() as conn:
            conn.execute(text("""
                UPDATE stock_paper_positions
                SET account_mode = CASE
                    WHEN UPPER(COALESCE(tier_code, '')) = 'SHORT_TERM' THEN 'SHORT_TERM'
                    WHEN UPPER(COALESCE(tier_code, '')) IN ('LONG_TERM', 'LONG_TERM_ETF') THEN 'LONG_TERM'
                    ELSE 'MID_TERM'
                END
                WHERE account_mode IS NULL OR TRIM(account_mode) = '';
            """))
            conn.execute(text("""
                UPDATE stock_paper_trade_logs
                SET account_mode = COALESCE(
                    (SELECT p.account_mode FROM stock_paper_positions p WHERE p.id = stock_paper_trade_logs.position_id),
                    'MID_TERM'
                )
                WHERE account_mode IS NULL OR TRIM(account_mode) = '';
            """))
            conn.commit()
    except Exception:
        pass



    # Screener strategy config & dynamic weights initialization

    try:

        import json
        from sqlalchemy.orm import Session

        db = SessionLocal()

        try:

            existing_keys = {
                r[0] for r in db.query(ScreenerStrategyConfig.config_key).all()
            }

            if "CURRENT_FUNNEL_CONFIG" not in existing_keys:

                default_cfg = ScreenerStrategyConfig(

                    config_key="CURRENT_FUNNEL_CONFIG",

                    min_amount_wan=2000.0,

                    min_etf_amount_wan=1000.0,

                    short_momentum_low=2.0,

                    short_momentum_high=6.5,

                    require_weekly_ma20=True,

                    default_stop_loss_pct=-4.5,

                    default_take_profit_pct=12.0,

                    evolution_version=1,

                    last_evolution_summary="系统初始基准量化漏斗参数",

                    updated_at=bj_now()

                )

                db.add(default_cfg)

            mode_seed_configs = [
                {
                    "config_key": "ACCOUNT_SHORT",
                    "min_amount_wan": 3000.0,
                    "min_etf_amount_wan": 1000.0,
                    "short_momentum_low": 2.0,
                    "short_momentum_high": 6.5,
                    "require_weekly_ma20": False,
                    "default_stop_loss_pct": -4.5,
                    "default_take_profit_pct": 10.0,
                    "last_evolution_summary": "⚡ 短线账本初始参数基准 (MA10 · SL≤5.5% · 10日时间止损)",
                    "params": {
                        "initial_capital": 100000.0,
                        "max_positions": 3,
                        "exit_ma_period": 10,
                        "ma_break_tol": 0.992,
                        "max_holding_bars": 10,
                        "default_stop_loss_pct": -4.5,
                        "hard_sl_cap": 0.055,
                        "default_take_profit_pct": 10.0,
                        "trailing_trigger_pct": 0.07,
                        "trailing_drawdown_pct": 0.04,
                        "risk_per_trade_pct": 0.010,
                        "max_single_pos_pct": 0.35,
                        "macro_caps": {"RISK_OFF": 20.0, "NEUTRAL": 60.0, "RISK_ON": 85.0},
                        "auto_pause_in_risk_off": True,
                        "min_amount_wan": 3000.0,
                        "short_momentum_low": 2.0,
                        "short_momentum_high": 6.5,
                        "require_weekly_ma20": False,
                    },
                },
                {
                    "config_key": "ACCOUNT_MID",
                    "min_amount_wan": 2000.0,
                    "min_etf_amount_wan": 1000.0,
                    "short_momentum_low": 1.5,
                    "short_momentum_high": 6.0,
                    "require_weekly_ma20": True,
                    "default_stop_loss_pct": -6.0,
                    "default_take_profit_pct": 18.0,
                    "last_evolution_summary": "📈 中线账本初始参数基准 (MA20 · SL≤7.5% · 45日波段)",
                    "params": {
                        "initial_capital": 200000.0,
                        "max_positions": 4,
                        "exit_ma_period": 20,
                        "ma_break_tol": 0.992,
                        "max_holding_bars": 45,
                        "default_stop_loss_pct": -6.0,
                        "hard_sl_cap": 0.075,
                        "default_take_profit_pct": 18.0,
                        "trailing_trigger_pct": 0.12,
                        "trailing_drawdown_pct": 0.06,
                        "risk_per_trade_pct": 0.012,
                        "max_single_pos_pct": 0.30,
                        "macro_caps": {"RISK_OFF": 30.0, "NEUTRAL": 70.0, "RISK_ON": 85.0},
                        "auto_pause_in_risk_off": False,
                        "min_amount_wan": 2000.0,
                        "short_momentum_low": 1.5,
                        "short_momentum_high": 6.0,
                        "require_weekly_ma20": True,
                    },
                },
                {
                    "config_key": "ACCOUNT_LONG",
                    "min_amount_wan": 1500.0,
                    "min_etf_amount_wan": 1000.0,
                    "short_momentum_low": -3.0,
                    "short_momentum_high": 5.0,
                    "require_weekly_ma20": False,
                    "default_stop_loss_pct": -12.0,
                    "default_take_profit_pct": 35.0,
                    "last_evolution_summary": "🏛️ 长线账本初始参数基准 (MA60 · 宽止损12% · 250日复检)",
                    "params": {
                        "initial_capital": 200000.0,
                        "max_positions": 5,
                        "exit_ma_period": 60,
                        "ma_break_tol": 0.970,
                        "max_holding_bars": 250,
                        "default_stop_loss_pct": -12.0,
                        "hard_sl_cap": 0.12,
                        "default_take_profit_pct": 35.0,
                        "trailing_trigger_pct": 0.25,
                        "trailing_drawdown_pct": 0.10,
                        "risk_per_trade_pct": 0.015,
                        "max_single_pos_pct": 0.25,
                        "macro_caps": {"RISK_OFF": 80.0, "NEUTRAL": 75.0, "RISK_ON": 60.0},
                        "auto_pause_in_risk_off": False,
                        "min_amount_wan": 1500.0,
                        "short_momentum_low": -3.0,
                        "short_momentum_high": 5.0,
                        "require_weekly_ma20": False,
                    },
                },
                {
                    "config_key": "ACCOUNT_DCA",
                    "min_amount_wan": 1000.0,
                    "min_etf_amount_wan": 1000.0,
                    "short_momentum_low": -10.0,
                    "short_momentum_high": 10.0,
                    "require_weekly_ma20": False,
                    "default_stop_loss_pct": None,
                    "default_take_profit_pct": 18.0,
                    "last_evolution_summary": "🛡️ 定投账本初始参数基准 (永久零止损 · 金字塔加码 · 三档分批止盈)",
                    "params": {
                        "initial_capital": 120000.0,
                        "max_positions": 4,
                        "hard_stop_loss_pct": None,
                        "max_entry_pct": 55.0,
                        "tp1_pct": 0.18,
                        "tp2_pct": 0.32,
                        "tail_drawdown_pct": 0.12,
                        "dca_interval_days": 10,
                        "min_etf_amount_wan": 1000.0,
                        "require_weekly_ma20": False,
                    },
                },
            ]

            for seed in mode_seed_configs:
                if seed["config_key"] not in existing_keys:
                    db.add(
                        ScreenerStrategyConfig(
                            config_key=seed["config_key"],
                            min_amount_wan=seed["min_amount_wan"],
                            min_etf_amount_wan=seed["min_etf_amount_wan"],
                            short_momentum_low=seed["short_momentum_low"],
                            short_momentum_high=seed["short_momentum_high"],
                            require_weekly_ma20=seed["require_weekly_ma20"],
                            default_stop_loss_pct=seed["default_stop_loss_pct"],
                            default_take_profit_pct=seed["default_take_profit_pct"],
                            params_json=json.dumps(seed["params"], ensure_ascii=False),
                            evolution_version=1,
                            last_evolution_summary=seed["last_evolution_summary"],
                            updated_at=bj_now(),
                        )
                    )

            db.commit()



            if db.query(StrategyWeightRecord).count() == 0:

                default_weights = [

                    StrategyWeightRecord(strategy_id="LEADER_DIVERGENCE_DIP", strategy_name="持续主线核心分歧低吸战法", tier="SHORT_TERM", weight=65, win_rate=55.0, total_samples=0, is_active=True, fuse_reason="基准稳健"),

                    StrategyWeightRecord(strategy_id="SEPA_PIVOT_BREAKOUT", strategy_name="VCP/欧奈尔枢轴突破战法", tier="SHORT_TERM", weight=60, win_rate=50.0, total_samples=0, is_active=True, fuse_reason="基准稳健"),

                    StrategyWeightRecord(strategy_id="MA_TREND_PULLBACK", strategy_name="均线多头趋势回踩战法", tier="MID_TERM", weight=70, win_rate=60.0, total_samples=0, is_active=True, fuse_reason="主推核心趋势"),

                    StrategyWeightRecord(strategy_id="MID_TERM_KDJ21_WEEKLY_MA5", strategy_name="周线MA5+KDJ(21)低位金叉波段战法", tier="MID_TERM", weight=65, win_rate=55.0, total_samples=0, is_active=True, fuse_reason="基准稳健"),

                    StrategyWeightRecord(strategy_id="TREND_SURFING_MOMENTUM", strategy_name="均线推土机顺势慢牛战法", tier="MID_TERM", weight=65, win_rate=55.0, total_samples=0, is_active=True, fuse_reason="基准稳健"),

                    StrategyWeightRecord(strategy_id="WEEKLY_VOLUME_PULLBACK_MA20", strategy_name="周线倍量回测10/20周线战法", tier="MID_TERM", weight=65, win_rate=55.0, total_samples=0, is_active=True, fuse_reason="基准稳健"),

                    StrategyWeightRecord(strategy_id="ETF_GRID_DYNAMIC", strategy_name="宽基/行业ETF动态网格战法", tier="LONG_TERM_ETF", weight=80, win_rate=70.0, total_samples=0, is_active=True, fuse_reason="高胜率防守底仓"),

                    StrategyWeightRecord(strategy_id="HIGH_DIVIDEND_DEFENSE", strategy_name="PB-ROE高股息防御战法", tier="LONG_TERM_ETF", weight=75, win_rate=65.0, total_samples=0, is_active=True, fuse_reason="防御性价值底仓")

                ]

                db.add_all(default_weights)

                db.commit()

            else:

                from services.screener_tracker import ScreenerTrackerService

                ScreenerTrackerService.migrate_legacy_strategy_weights(db)

        finally:

            db.close()

    except Exception as e:

        print(f"Warning initializing strategy config/weights: {e}")



