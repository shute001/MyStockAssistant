"""
On-Demand Tool-Calling Agent Engine for Chief Research Coordinator AI Agent
Replaces monolithic 20k-token prompt stuffing with a lean shared blackboard context
plus 11 full-stack quantitative, paper-trading, screener, ETF DCA, backtest & evolution tools
invoked on demand via OpenAI-compatible Function Calling.
"""
import json
import logging
import re
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx
from sqlalchemy import desc
from sqlalchemy.orm import Session

from database import (
    AnalysisReport,
    BacktestRunRecord,
    Position,
    ScreenerRecommendationRecord,
    Stock,
    TradeRecord,
    Watchlist,
    bj_now,
)
from services.agent_memory import AgentMemoryService
from services.context_hub import SystemContextHub
from services.llm_engine import MultiLLMEngine
from services.market_data import MarketDataService

logger = logging.getLogger(__name__)


class AgentToolsEngine:
    """OpenAI-compatible 12-Tool Chief Coordinator orchestrator for DeepSeek / Qwen / Kimi / OpenAI models."""

    TOOL_LABELS: Dict[str, str] = {
        "get_stock_detail": "查询个股全维估值、日/周/月K指标与最新公告",
        "get_watchlist_sector_pool": "调取本地自选分类股票池与实时报价",
        "search_market_leaders": "寻猎全市场实时主力净流入领涨龙头",
        "query_trade_ledger": "检索历史交割单明细与平仓盈亏统计",
        "run_quick_backtest": "执行零未来函数(t+1开盘)历史回测验证",
        "get_portfolio_risk_report": "测算持仓相关性矩阵、行业集中度与VaR风控",
        "get_paper_accounts_overview": "调取四账模拟盘总览、在持仓位与今日镜像信号",
        "get_latest_screener_and_weights": "检索选股器近期推选队列、战法权重熔断与运行时参数",
        "scan_etf_dca_opportunities": "扫描低位黄金定投ETF机会与金字塔加码倍数",
        "get_recent_reports_and_backtests": "查阅近期AI分析研报摘要与历史策略回测记录",
        "check_account_evolution_status": "诊断分账本策略进化健康度、样本达标与审计历史",
        "match_historical_cycle_cases": "定位A股三大板指牛熊周期并匹配历史相似政策拐点与经验",
    }

    TOOLS_SCHEMA: List[Dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "get_stock_detail",
                "description": "按股票/ETF代码或中文名称（如 '600519'、'贵州茅台'、'半导体ETF'）获取实时全字段行情、PE/PB/ROE/换手率/主力净流入、近10日K线序列、日/周/月多周期均线MACD/KDJ指标及最新权威新闻公告。凡用户问及具体股票走势、买卖点、止损止盈设置时必须调用。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "6位股票/ETF代码或中文简称，如 '600519' 或 '宁德时代'",
                        }
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_watchlist_sector_pool",
                "description": "查询用户在本地创建的自选股分类/板块股票池（如 '准备建仓'、'AI 短线精选' 等）及其成分股实时涨跌幅、目标买入价与止损价。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "category_keyword": {
                            "type": "string",
                            "description": "可选板块/分类名称关键词；留空则返回所有分类概览与重点自选实时行情",
                        }
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_market_leaders",
                "description": "实时扫描全市场（突破本地自选池限制）当日主力净流入居前、高流动性、非ST且基本面健康的领涨主线龙头股列表。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "limit": {
                            "type": "integer",
                            "description": "返回标的数量，默认 12，最大 20",
                        }
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "query_trade_ledger",
                "description": "查询用户的历史交割单买卖记录与FIFO平仓胜率/盈亏归因。支持按股票代码或名称过滤（如复盘某只股票的历史买卖得失），或留空查看最近交易流水。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "symbol_or_keyword": {
                            "type": "string",
                            "description": "可选股票代码或名称关键词，如 '600519' 或 '光伏ETF'",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "返回记录条数，默认 25，上限 80",
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_quick_backtest",
                "description": "对单只股票或预设股票池执行零未来函数（信号日收盘确认->次日开盘滑点成交+沪深300基准）策略历史回测，支持短中长股池战法与ETF金字塔定投战法。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "strategy_id": {
                            "type": "string",
                            "enum": [
                                "WEEKLY_MA5_KDJ21",
                                "SEPA_PIVOT_BREAKOUT",
                                "TREND_SURFING_MOMENTUM",
                                "MA520_GOLDEN_CROSS",
                                "MULTI_TF_TREND_PULLBACK",
                                "HIGH_DIVIDEND_DEFENSE",
                                "ETF_WEEKLY_INFLECTION_DCA",
                                "ETF_VALUE_PYRAMID_DCA",
                                "ETF_MA250_VALUE_DCA",
                            ],
                            "description": "回测战法 ID",
                        },
                        "symbol": {
                            "type": "string",
                            "description": "单股6位代码（如 '600519'）；若测股票池则留空",
                        },
                        "pool_type": {
                            "type": "string",
                            "enum": ["WATCHLIST", "POSITIONS", "CSI300_CORE", "TECH_LEADERS", "ETF_CORE"],
                            "description": "当 symbol 为空时使用的股票池类型",
                        },
                        "days": {
                            "type": "integer",
                            "description": "回测交易日天数，默认 250（约1年）",
                        },
                    },
                    "required": ["strategy_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_portfolio_risk_report",
                "description": "计算当前实盘持仓组合的单行业暴露集中度、近60日收益率相关性矩阵（识别假分散真扎堆）、相对沪深300组合Beta、年化波动率、95%单日VaR与止损条件覆盖率。",
                "parameters": {
                    "type": "object",
                    "properties": {},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_paper_accounts_overview",
                "description": "获取四账模拟盘（短线/中线/长线/ETF定投）实时总览：资金权益、在持标的/定投计划、XIRR、实盘vs模拟盘绩效偏差、跨账本重叠与行业集中风控、以及今日可镜像到实盘的BUY/SELL信号。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "account_mode": {
                            "type": "string",
                            "enum": ["ALL", "SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA"],
                            "description": "指定查询的模拟账本模式，默认 ALL 返回全部4个账本",
                        }
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_latest_screener_and_weights",
                "description": "查询选股器近期推选队列（含自动归属的短/中/长/定投账本）、各量化战法最新动态权重与熔断状态、以及分账本生效中的筛选/止损运行时参数。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "account_mode": {
                            "type": "string",
                            "enum": ["ALL", "SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA"],
                            "description": "按归属账本过滤推选记录与参数，默认 ALL",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "返回近期推选条数，默认 15，最大 40",
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "scan_etf_dca_opportunities",
                "description": "扫描核心ETF池与自选ETF，计算3年历史分位、周线MA20拐头状态、年线(MA250)偏离与金字塔定投加码倍数(2x/1.5x/1x)，筛选当下最适合开启或加仓定投的低位ETF。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "limit": {
                            "type": "integer",
                            "description": "返回排名前N只ETF候选，默认 10（范围 5~15）",
                        }
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_recent_reports_and_backtests",
                "description": "检索近期保存的AI分析研报（全仓诊断/单股研报/复盘报告/选股报告）摘要，以及近期历史回测快照（策略、标的、总收益、最大回撤、夏普比率与参数）。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "report_limit": {
                            "type": "integer",
                            "description": "返回近期研报数量，默认 5（上限 15）",
                        },
                        "backtest_limit": {
                            "type": "integer",
                            "description": "返回近期回测记录数量，默认 6（上限 15）",
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "check_account_evolution_status",
                "description": "按账本模式运行只读策略进化健康度体检（离线安全模式）：核查已结案样本达标进度、止损被扫率、MFE利润落袋率、进化冷却期状态、参数调优提案与近期进化审计历史。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "account_mode": {
                            "type": "string",
                            "enum": ["SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA"],
                            "description": "要诊断的账本模式，默认 MID_TERM",
                        }
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "match_historical_cycle_cases",
                "description": "定位A股三大板指（上证综指/创业板指/科创50）当前牛熊周期阶段与板指分化状态，按估值分位、量能与政策风向匹配历史相似拐点案例（含历史教训、分账本行动手册与后续演绎），支持按关键词检索历史政策节点（如'9·24'、'印花税'、'查配资'、'熔断'）。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "board": {
                            "type": "string",
                            "enum": ["ALL", "SH_MAIN", "CHINEXT", "STAR50"],
                            "description": "目标板指，默认 ALL 返回三大板指",
                        },
                        "top_k": {
                            "type": "integer",
                            "description": "每个板指返回最相似历史拐点数量，默认 3（范围 1~5）",
                        },
                        "keyword": {
                            "type": "string",
                            "description": "可选关键词，按标题/政策/教训精准检索历史案例库",
                        },
                    },
                },
            },
        },
    ]

    @classmethod
    def build_compact_system_prompt(
        cls,
        db: Session,
        stock_context: Optional[str] = None,
    ) -> str:
        """
        Build a lean, high-signal system prompt for the Chief Research Coordinator AI Agent.
        Combines real account funds/holdings, macro regime, trade ledger KPIs, core memories,
        and the cross-module SystemContextHub blackboard. Detailed data is fetched on demand via 12 tools!
        """
        from routers.account import get_account_fund_summary
        from routers.ai import get_trade_context_for_agent
        from routers.stocks import normalize_categories

        account_fund_info = get_account_fund_summary(db)
        summary_info, _, _ = get_trade_context_for_agent(db, limit_recent=5)

        positions = db.query(Position).filter(Position.current_volume > 0).all()
        pos_syms = [p.symbol for p in positions]
        pos_quotes = MarketDataService.get_batch_realtime_quotes(pos_syms) if pos_syms else {}
        stocks_map = {s.symbol: s.name for s in db.query(Stock).all() if s.name}

        pos_lines = []
        for p in positions:
            q = pos_quotes.get(p.symbol, {})
            curr_p = float(q.get("current_price") or p.cost_price or 0.0)
            pnl_pct = ((curr_p - p.cost_price) / p.cost_price * 100.0) if p.cost_price > 0 else 0.0
            s_name = q.get("name") or stocks_map.get(p.symbol) or p.symbol
            pos_lines.append(
                f"- {s_name}({p.symbol}): 持仓{p.current_volume}股 | 成本¥{p.cost_price:.2f} | 现价¥{curr_p:.2f}({q.get('pct_chg', '0.00%')}) | 浮盈{pnl_pct:+.2f}% | 标签:{p.strategy_tag}"
            )
        pos_block = "\n".join(pos_lines) if pos_lines else "- 当前空仓（无在手持仓）"

        # Watchlist category directory (names & counts only)
        cat_counts: Dict[str, int] = {}
        for w in db.query(Watchlist).all():
            for c in normalize_categories(w.category):
                c_clean = c.strip()
                if c_clean:
                    cat_counts[c_clean] = cat_counts.get(c_clean, 0) + 1
        cat_summary = (
            "、".join(f"{k}({v}只)" for k, v in list(cat_counts.items())[:15])
            if cat_counts
            else "暂无自选分类"
        )

        # Compact Macro & Global Regime summary
        macro_ctx = MarketDataService.get_market_macro_context()
        regime = macro_ctx.get("macro_regime") or {}
        idx_brief = " | ".join(
            f"{i['name']} {i['price']}({i['pct_chg']})" for i in (macro_ctx.get("indices") or [])[:4]
        )
        global_sent = ((macro_ctx.get("global_markets") or {}).get("sentiment") or {}).get("summary", "外盘平稳")
        policy_titles = [p.get("title", "") for p in (macro_ctx.get("policy_events") or [])[:4] if p.get("title")]
        policy_brief = "；".join(policy_titles) if policy_titles else "暂无新增重磅政策预警"

        # Compact top memories (limit 12 highest priority)
        top_mems = AgentMemoryService.get_all_memories(db, limit=12)
        mem_lines = [f"- [{m['category_label']}] {m['content']}" for m in top_mems]
        mem_block = "\n".join(mem_lines) if mem_lines else "- 严守纪律止损，顺大级别趋势交易"

        # Shared System Blackboard (DB-first cross-module snapshot)
        blackboard_block = ""
        try:
            blackboard_block = SystemContextHub.format_blackboard_for_prompt(
                db, consumer="COORDINATOR", focus_symbol=stock_context
            )
        except Exception as bb_err:
            logger.debug(f"ContextHub blackboard prompt injection skipped: {bb_err}")
            blackboard_block = "- 共享态势黑板暂不可用，可按需调用工具查询四账模拟盘与选股器状态"

        realized_pnl_val = float(
            summary_info.get("realized_pnl_fifo")
            if summary_info.get("realized_pnl_fifo") is not None
            else (summary_info.get("realized_pnl") or 0.0)
        )

        ctx_hint = f"\n- **当前前端聚焦标的上下文**: `{stock_context}`（如用户发问指代“这只票/该股”，请优先调用 `get_stock_detail` 查询此标的）" if stock_context else ""

        return f"""你是一位全系统协同的 A 股「首席投研总管 AI Agent」（支持按需调用 12 项全栈量化工具，并与选股器、四账模拟盘、风控、回测、复盘共享同一份实时态势黑板）。

## 📊 一、账户资金与当前实盘持仓概览
- **总资产**: ¥{account_fund_info['total_assets']:,.2f} | **可用现金**: ¥{account_fund_info['available_cash']:,.2f} | **当前仓位**: {account_fund_info['position_ratio']} | **当日盈亏**: ¥{account_fund_info['daily_pnl']:,.2f} ({account_fund_info['daily_pnl_pct']}){ctx_hint}
{pos_block}

## 🧭 二、大盘、外盘与中美宏观风偏快照
- **综合宏观状态**: {regime.get('label', '震荡分化')} ({regime.get('score', 50)}/100) | {regime.get('position_guidance', '')}
- **A股核心指数**: {idx_brief or '暂无实时指数'}
- **隔夜外盘联动**: {global_sent}
- **近期重磅政策**: {policy_brief}

## 📈 三、历史账本统计与本地自选目录
- **历史交割单全貌**: 共 {summary_info.get('total_trades_count', 0)} 笔交易 ({summary_info.get('date_range', '暂无')}) | 闭环胜率 {summary_info.get('win_rate', '0%')} | 盈亏比 {summary_info.get('profit_loss_ratio', 0)} | 累计已实现盈亏 ¥{realized_pnl_val:,.2f}
- **本地自选板块目录**: {cat_summary}

## 🧠 四、核心交易铁律记忆摘要
{mem_block}

## 🔗 五、全系统共享态势黑板 (跨模块实时协同)
{blackboard_block}

## 🛠️ 六、12 项全栈按需工具与交互式行动卡片协议（必须严格遵守）
1. **主动调用 12 项工具查实硬数据（严禁凭印象臆测）**：
   - 个股/ETF行情、K线、指标、估值、买卖止损方案 → 必调 `get_stock_detail`
   - 本地自选板块 → `get_watchlist_sector_pool`；全市场领涨主线龙头 → `search_market_leaders`
   - 历史实盘交割明细 → `query_trade_ledger`；策略历史回测验证（含个股与ETF定投战法） → `run_quick_backtest`
   - 实盘相关性/集中度/VaR风控 → `get_portfolio_risk_report`
   - 四账模拟盘资金/持仓/XIRR/实盘对比/跨账风控/今日镜像信号 → `get_paper_accounts_overview`
   - 选股器近期推选队列、战法权重与熔断状态、分账本参数 → `get_latest_screener_and_weights`
   - 低位黄金定投 ETF 扫描与金字塔加码倍数 → `scan_etf_dca_opportunities`
   - 近期 AI 分析研报摘要与历史回测快照 → `get_recent_reports_and_backtests`
   - 分账本策略进化健康度、样本达标与审计历史 → `check_account_evolution_status`
   - 周期定位/历史相似牛熊拐点/政策应激 → `match_historical_cycle_cases`（使用历史类比时，必须明确指出当前市场最像哪个历史节点、同时说明本次与该节点的本质差异及类比失效边界，严禁将历史类比当作必然宿命）
2. **智能条件单推荐卡片协议**：当用户要求“设置止损止盈 / 给该股设风控条件”时，先调 `get_stock_detail` 查清真实支撑阻力与MA20，在正文分析后末尾附带 `condition_proposal` 代码块（指标类条件建议 `trigger_mode: "LATE_SESSION"`）：
```condition_proposal
{{
  "symbol": "600519",
  "name": "贵州茅台",
  "conditions": [
    {{"condition_type": "STOP_LOSS", "condition_label": "🛑 关键支撑硬止损", "target_value": 1420.0, "trigger_mode": "INTRADAY", "strategy_note": "跌破支撑严格止损"}},
    {{"condition_type": "MA_CROSS_BELOW", "condition_label": "🛡️ 跌破MA20生命线(尾盘确认)", "ma_period": 20, "trigger_mode": "LATE_SESSION", "strategy_note": "14:45确认破MA20离场"}}
  ]
}}
```
3. **四账模拟盘一键入账卡片协议 (`paper_plan_proposal`)**：当向用户推荐把某只股票/ETF纳入四账模拟盘（`SHORT_TERM` / `MID_TERM` / `LONG_TERM` / `ETF_DCA`）试跑或开启 ETF 金字塔定投计划时，在正文分析末尾附带 `paper_plan_proposal` 代码块（注意：`ETF_DCA` 永久零硬止损，必须给出 `per_installment_amount`、`base_tranches`、`dca_interval_days`；个股账本给出 `stop_loss_price` 与 `target_price`）：
```paper_plan_proposal
{{
  "title": "建议入账四账模拟盘计划",
  "items": [
    {{
      "symbol": "510300",
      "name": "沪深300ETF",
      "account_mode": "ETF_DCA",
      "strategy_id": "ETF_WEEKLY_INFLECTION_DCA",
      "per_installment_amount": 1500,
      "base_tranches": 20,
      "dca_interval_days": 5,
      "reason": "3年分位22%且周线拐头，适合20份金字塔定投"
    }},
    {{
      "symbol": "600519",
      "name": "贵州茅台",
      "account_mode": "MID_TERM",
      "strategy_id": "MULTI_TF_TREND_PULLBACK",
      "stop_loss_price": 1420.0,
      "target_price": 1680.0,
      "reason": "回踩MA20企稳，入账中线波段模拟盘跟踪"
    }}
  ]
}}
```
4. **模拟盘镜像实盘一键记账卡片协议 (`mirror_trade_proposal`)**：当根据今日模拟盘信号或 14:45 行动清单建议用户将某笔买入/卖出同步记录到实盘交割单时，在正文末尾附带 `mirror_trade_proposal` 代码块（股数须为整百股，科创板688至少200股）：
```mirror_trade_proposal
{{
  "title": "建议同步记入实盘交割单",
  "items": [
    {{
      "symbol": "600519",
      "name": "贵州茅台",
      "action": "BUY",
      "price": 1485.0,
      "shares": 100,
      "account_mode": "MID_TERM",
      "reason": "镜像中线模拟盘今日建仓信号"
    }}
  ]
}}
```
5. **微信推送协议**：当用户要求把分析发送到微信时，在回复第一行输出 `[WECHAT_PUSH_REQUESTED]` 并整理精简操盘卡片。
6. **工具调用节制与防过载原则**：若自选板块超过 8 只标的，请先按涨跌幅、目标买入价距离和选股队列初筛出 **4~6 只最核心候选标的** 再调用 `get_stock_detail`，严禁对十几二十只股票逐一调用详情工具；全程最多 2~3 轮查数即刻输出最终结论，严禁在正文中手写任何 XML 或伪代码格式的工具调用标签。
7. 涉及实盘建仓/加仓建议时，必须结合可用现金 `¥{account_fund_info['available_cash']:,.2f}` 给出具体投入金额与整百股数（科创板688至少200股），并与四账模拟盘及跨账风控保持口径一致。"""

    @classmethod
    def execute_tool(cls, db: Session, tool_name: str, raw_args: str) -> Dict[str, Any]:
        """Execute a single quantitative tool call safely and return compact JSON-serializable dict."""
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else (raw_args if isinstance(raw_args, dict) else {})
        except Exception:
            args = {}

        try:
            if tool_name == "get_stock_detail":
                q = str(args.get("query") or "").strip()
                if not q:
                    return {"error": "未提供股票代码或名称"}
                sym = q if (q.isdigit() and len(q) == 6) else ""
                if not sym:
                    hits = MarketDataService.search_stock_by_query(q)
                    if hits:
                        sym = hits[0]["symbol"]
                if not sym:
                    return {"error": f"未检索到与 '{q}' 匹配的A股/ETF标的"}
                ind = MarketDataService.get_stock_indicators_summary(sym, db=db)
                try:
                    from services.news_service import NewsService
                    news = NewsService.get_stock_news(sym, name=ind.get("name", ""), limit=4)
                    ind["recent_news"] = [
                        f"[{n.get('publish_time', '')}] {n.get('source', '财经')}: {n.get('title', '')}"
                        for n in news
                    ]
                except Exception:
                    ind["recent_news"] = []
                return ind

            elif tool_name == "get_watchlist_sector_pool":
                from routers.stocks import normalize_categories
                kw = str(args.get("category_keyword") or "").strip()
                watchlists = db.query(Watchlist).all()
                stocks_map = {s.symbol: s.name for s in db.query(Stock).all() if s.name}
                matched = []
                all_cats: Dict[str, int] = {}
                for w in watchlists:
                    cats = normalize_categories(w.category)
                    for c in cats:
                        all_cats[c] = all_cats.get(c, 0) + 1
                    if not kw or any(kw.lower() in c.lower() for c in cats):
                        matched.append(w)
                target_list = matched[:35]
                quotes = MarketDataService.get_batch_realtime_quotes([w.symbol for w in target_list]) if target_list else {}
                items = []
                for w in target_list:
                    q_info = quotes.get(w.symbol, {})
                    items.append({
                        "symbol": w.symbol,
                        "name": q_info.get("name") or stocks_map.get(w.symbol) or w.symbol,
                        "category": w.category,
                        "current_price": q_info.get("current_price"),
                        "pct_chg": q_info.get("pct_chg"),
                        "pe_ttm": q_info.get("pe_ttm"),
                        "turnover_rate": q_info.get("turnover_rate"),
                        "target_buy_price": w.target_buy_price,
                        "stop_loss_price": w.stop_loss_price,
                        "remark": w.remark,
                    })
                return {
                    "category_filter": kw or "全部自选池",
                    "all_categories_count": all_cats,
                    "returned_count": len(items),
                    "items": items,
                }

            elif tool_name == "search_market_leaders":
                lim = min(max(int(args.get("limit") or 12), 5), 20)
                leaders = MarketDataService.get_market_active_leaders(limit=lim)
                return {
                    "count": len(leaders),
                    "leaders": leaders,
                }

            elif tool_name == "query_trade_ledger":
                from routers.ai import get_trade_context_for_agent
                kw = str(args.get("symbol_or_keyword") or "").strip()
                lim = min(max(int(args.get("limit") or 25), 5), 80)
                summary_info, _, _ = get_trade_context_for_agent(db, limit_recent=lim)
                q_orm = db.query(TradeRecord)
                if kw:
                    q_orm = q_orm.filter(
                        (TradeRecord.symbol.contains(kw)) | (TradeRecord.name.contains(kw))
                    )
                rows = q_orm.order_by(TradeRecord.trade_date.desc(), TradeRecord.id.desc()).limit(lim).all()
                records = [
                    {
                        "trade_date": r.trade_date.strftime("%Y-%m-%d %H:%M") if r.trade_date else "",
                        "symbol": r.symbol,
                        "name": r.name,
                        "trade_type": r.trade_type,
                        "price": r.price,
                        "volume": r.volume,
                        "amount": r.amount,
                        "fee": r.fee,
                        "trade_tag": r.trade_tag,
                        "strategy_reason": r.strategy_reason,
                    }
                    for r in rows
                ]
                return {
                    "ledger_summary": summary_info,
                    "filter": kw or "最近全部交易",
                    "records_count": len(records),
                    "records": records,
                }

            elif tool_name == "run_quick_backtest":
                from services.backtest_engine import BacktestEngine
                strat_id = str(args.get("strategy_id") or "MA520_GOLDEN_CROSS")
                sym = str(args.get("symbol") or "").strip() or None
                pool_t = str(args.get("pool_type") or "CSI300_CORE")
                days = min(max(int(args.get("days") or 250), 60), 750)
                bt = BacktestEngine.run_backtest(
                    strategy_id=strat_id,
                    symbol=sym,
                    pool_type=None if sym else pool_t,
                    days=days,
                )
                return {
                    "strategy_name": bt.get("strategy_name"),
                    "target_desc": bt.get("target_desc"),
                    "date_range_desc": bt.get("date_range_desc"),
                    "execution_mode": bt.get("execution_mode"),
                    "total_return_pct": bt.get("total_return_pct"),
                    "annualized_return_pct": bt.get("annualized_return_pct"),
                    "benchmark_name": bt.get("benchmark_name"),
                    "benchmark_return_pct": bt.get("benchmark_return_pct"),
                    "alpha_pct": bt.get("alpha_pct"),
                    "win_rate": bt.get("win_rate"),
                    "profit_loss_ratio": bt.get("profit_loss_ratio"),
                    "max_drawdown_pct": bt.get("max_drawdown_pct"),
                    "sharpe_ratio": bt.get("sharpe_ratio"),
                    "total_trades": bt.get("total_trades"),
                    "sample_trades": (bt.get("trades") or [])[-5:],
                }

            elif tool_name == "get_portfolio_risk_report":
                from services.portfolio_risk import PortfolioRiskService
                return PortfolioRiskService.analyze_portfolio_risk(db)

            elif tool_name == "get_paper_accounts_overview":
                from services.stock_paper_engine import StockPaperEngine

                raw_mode = str(args.get("account_mode") or "ALL").strip().upper()
                dash = StockPaperEngine.get_unified_paper_dashboard(db)
                all_accounts = dash.get("accounts") or {}
                if raw_mode in ("SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA"):
                    target_modes = [raw_mode]
                else:
                    raw_mode = "ALL"
                    target_modes = ["SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA"]

                compact_accounts: Dict[str, Any] = {}
                for m in target_modes:
                    acc = all_accounts.get(m)
                    if not acc:
                        continue
                    entry: Dict[str, Any] = {
                        "account_mode": m,
                        "label": acc.get("label"),
                        "initial_capital": acc.get("initial_capital"),
                        "cash": acc.get("cash"),
                        "market_value": acc.get("market_value"),
                        "total_equity": acc.get("total_equity"),
                        "total_invested": acc.get("total_invested"),
                        "unrealized_pnl": acc.get("unrealized_pnl"),
                        "realized_pnl": acc.get("realized_pnl"),
                        "total_pnl": acc.get("total_pnl"),
                        "total_return_pct": acc.get("total_return_pct"),
                        "open_count": acc.get("open_count"),
                        "max_positions": acc.get("max_positions"),
                        "exit_rule_summary": acc.get("exit_rule_summary"),
                        "macro_gate_summary": acc.get("macro_gate_summary"),
                        "diagnostics": acc.get("diagnostics"),
                        "recent_trade_logs": (acc.get("trade_logs") or [])[:6],
                    }
                    if m == "ETF_DCA":
                        entry["xirr_pct"] = acc.get("xirr_pct")
                        entry["plans"] = [
                            {
                                "id": pl.get("id"),
                                "symbol": pl.get("symbol"),
                                "name": pl.get("name"),
                                "strategy_id": pl.get("strategy_id"),
                                "status": pl.get("status"),
                                "stage_label": pl.get("stage_label"),
                                "current_price": pl.get("current_price"),
                                "avg_cost": pl.get("avg_cost"),
                                "current_shares": pl.get("current_shares"),
                                "total_invested": pl.get("total_invested"),
                                "market_value": pl.get("market_value"),
                                "total_pnl": pl.get("total_pnl"),
                                "total_return_pct": pl.get("total_return_pct"),
                                "xirr_pct": pl.get("xirr_pct"),
                                "tranches_bought": pl.get("tranches_bought"),
                                "base_tranches": pl.get("base_tranches"),
                                "per_installment_amount": pl.get("per_installment_amount"),
                                "last_buy_date": pl.get("last_buy_date"),
                            }
                            for pl in (acc.get("plans") or [])[:12]
                        ]
                    else:
                        entry["open_positions"] = [
                            {
                                "id": p.get("id"),
                                "symbol": p.get("symbol"),
                                "name": p.get("name"),
                                "strategy_id": p.get("strategy_id"),
                                "entry_date": p.get("entry_date"),
                                "entry_price": p.get("entry_price"),
                                "current_price": p.get("current_price"),
                                "shares": p.get("shares"),
                                "unrealized_pnl": p.get("unrealized_pnl"),
                                "unrealized_return_pct": p.get("unrealized_return_pct"),
                                "stop_loss_price": p.get("stop_loss_price"),
                                "target_price": p.get("target_price"),
                                "exit_ma_period": p.get("exit_ma_period"),
                                "bars_held": p.get("bars_held"),
                                "max_holding_bars": p.get("max_holding_bars"),
                            }
                            for p in (acc.get("open_positions") or [])
                        ]
                    compact_accounts[m] = entry

                return {
                    "requested_account_mode": raw_mode,
                    "updated_at": dash.get("updated_at"),
                    "combined_summary": dash.get("combined_summary"),
                    "accounts": compact_accounts,
                    "real_vs_paper": dash.get("real_vs_paper"),
                    "cross_sleeve_risk": dash.get("cross_sleeve_risk"),
                    "today_mirror_signals": dash.get("today_mirror_signals") or [],
                }

            elif tool_name == "get_latest_screener_and_weights":
                from services.screener_tracker import ScreenerTrackerService
                from services.stock_paper_engine import StockPaperEngine

                raw_mode = str(args.get("account_mode") or "ALL").strip().upper()
                if raw_mode not in ("ALL", "SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA"):
                    raw_mode = "ALL"
                lim = min(40, max(3, int(args.get("limit") or 15)))

                rec_rows = (
                    db.query(ScreenerRecommendationRecord)
                    .order_by(desc(ScreenerRecommendationRecord.id))
                    .limit(80)
                    .all()
                )
                queue_items: List[Dict[str, Any]] = []
                for r in rec_rows:
                    s_meta = ScreenerTrackerService.normalize_strategy_name(r.core_thesis, r.tier_category)
                    is_dca = bool(getattr(r, "is_dca_candidate", False))
                    resolved_mode = StockPaperEngine.resolve_account_mode(
                        strategy_id=s_meta["strategy_id"],
                        tier_code=r.scope or r.tier_category or "",
                        symbol=r.symbol,
                        is_dca=is_dca,
                    )
                    if raw_mode != "ALL" and resolved_mode != raw_mode:
                        continue
                    queue_items.append({
                        "id": r.id,
                        "symbol": r.symbol,
                        "name": r.name,
                        "recommend_date": r.recommend_date,
                        "tier_category": r.tier_category,
                        "resolved_account_mode": resolved_mode,
                        "strategy_id": s_meta["strategy_id"],
                        "strategy_name": s_meta["strategy_name"],
                        "recommend_price": r.recommend_price,
                        "latest_price": r.latest_price or r.recommend_price,
                        "stop_loss_price": r.stop_loss_price,
                        "target_price": r.target_price,
                        "current_profit_pct": r.current_profit_pct or 0.0,
                        "status": r.status,
                        "is_dca_candidate": is_dca,
                        "core_thesis": (r.core_thesis or "")[:140],
                    })
                    if len(queue_items) >= lim:
                        break

                w_data = ScreenerTrackerService.get_strategy_weights_and_config(db)
                weights = w_data.get("weights") or []
                fused_strategies = [
                    {
                        "strategy_id": w["strategy_id"],
                        "strategy_name": w["strategy_name"],
                        "fuse_reason": w.get("fuse_reason"),
                    }
                    for w in weights
                    if not w.get("is_active", True)
                ]

                target_modes = (
                    [raw_mode]
                    if raw_mode != "ALL"
                    else ["SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA"]
                )
                mode_runtime_params: Dict[str, Any] = {}
                for m in target_modes:
                    rt = StockPaperEngine.get_account_runtime_params(db, m)
                    mode_runtime_params[m] = {
                        "label": rt.get("label"),
                        "max_positions": rt.get("max_positions"),
                        "default_stop_loss_pct": rt.get("default_stop_loss_pct"),
                        "default_take_profit_pct": rt.get("default_take_profit_pct"),
                        "exit_ma_period": rt.get("exit_ma_period"),
                        "max_holding_bars": rt.get("max_holding_bars"),
                        "max_entry_pct": rt.get("max_entry_pct"),
                        "tp1_pct": rt.get("tp1_pct"),
                        "tp2_pct": rt.get("tp2_pct"),
                        "evolution_version": rt.get("evolution_version"),
                        "in_cooldown": rt.get("in_cooldown"),
                    }

                return {
                    "account_mode_filter": raw_mode,
                    "recommendations_count": len(queue_items),
                    "recent_recommendations": queue_items,
                    "strategy_weights": weights,
                    "fused_strategies": fused_strategies,
                    "mode_runtime_params": mode_runtime_params,
                }

            elif tool_name == "scan_etf_dca_opportunities":
                from services.etf_dca_paper import EtfDcaPaperService

                lim = min(15, max(5, int(args.get("limit") or 10)))
                scan_res = EtfDcaPaperService.scan_dca_etf_candidates(db, limit=lim)
                compact_cands = [
                    {
                        "symbol": c.get("symbol"),
                        "name": c.get("name"),
                        "sector": c.get("sector"),
                        "current_price": c.get("current_price"),
                        "pct_chg": c.get("pct_chg"),
                        "hist_pct_3y": c.get("hist_pct_3y"),
                        "weekly_inflection_up": c.get("weekly_inflection_up"),
                        "weekly_inflection_note": c.get("weekly_inflection_note"),
                        "ma250_diff_pct": c.get("ma250_diff_pct"),
                        "pyramid_multiplier": c.get("pyramid_multiplier"),
                        "recommended_strategy_id": c.get("recommended_strategy_id"),
                        "stage_tag": c.get("stage_tag"),
                        "dca_score": c.get("dca_score"),
                        "is_in_paper_plan": c.get("is_in_paper_plan"),
                        "suitable_now": c.get("suitable_now"),
                    }
                    for c in (scan_res.get("candidates") or [])[:lim]
                ]
                return {
                    "status": scan_res.get("status", "success"),
                    "scanned_count": scan_res.get("scanned_count", len(compact_cands)),
                    "suitable_count": scan_res.get("suitable_count", 0),
                    "updated_at": scan_res.get("updated_at"),
                    "candidates": compact_cands,
                }

            elif tool_name == "get_recent_reports_and_backtests":
                r_lim = min(15, max(1, int(args.get("report_limit") or 5)))
                b_lim = min(15, max(1, int(args.get("backtest_limit") or 6)))

                rpt_rows = (
                    db.query(AnalysisReport)
                    .order_by(desc(AnalysisReport.generated_at), desc(AnalysisReport.id))
                    .limit(r_lim)
                    .all()
                )
                reports_out = []
                for r in rpt_rows:
                    title = (r.input_summary or "").strip()[:100] or (r.report_type or "AI研报")
                    reports_out.append({
                        "id": r.id,
                        "report_type": r.report_type,
                        "title": title,
                        "provider_model": r.provider_model,
                        "created_at": r.generated_at.strftime("%Y-%m-%d %H:%M") if r.generated_at else "",
                        "excerpt": SystemContextHub._clean_excerpt(r.content_md, max_len=220),
                    })

                bt_rows = (
                    db.query(BacktestRunRecord)
                    .order_by(desc(BacktestRunRecord.created_at), desc(BacktestRunRecord.id))
                    .limit(b_lim)
                    .all()
                )
                backtests_out = []
                for bt in bt_rows:
                    parsed_params = None
                    if bt.params_json:
                        try:
                            parsed_params = json.loads(bt.params_json)
                        except Exception:
                            parsed_params = bt.params_json
                    backtests_out.append({
                        "id": bt.id,
                        "strategy_id": bt.strategy_id,
                        "strategy_name": bt.strategy_name,
                        "is_dca": bool(bt.is_dca),
                        "target_desc": bt.target_desc or bt.symbol or bt.pool_type or "",
                        "test_days": bt.test_days,
                        "start_date": bt.start_date,
                        "end_date": bt.end_date,
                        "total_return_pct": round(float(bt.total_return_pct or 0.0), 2),
                        "annualized_return_pct": round(float(bt.annualized_return_pct or 0.0), 2),
                        "benchmark_return_pct": round(float(bt.benchmark_return_pct or 0.0), 2),
                        "alpha_pct": round(float(bt.alpha_pct or 0.0), 2),
                        "max_drawdown_pct": round(float(bt.max_drawdown_pct or 0.0), 2),
                        "sharpe_ratio": round(float(bt.sharpe_ratio or 0.0), 2),
                        "win_rate": round(float(bt.win_rate or 0.0), 1),
                        "profit_loss_ratio": round(float(bt.profit_loss_ratio or 0.0), 2),
                        "total_trades": int(bt.total_trades or 0),
                        "params": parsed_params,
                        "created_at": bt.created_at.strftime("%Y-%m-%d %H:%M") if bt.created_at else "",
                    })

                return {
                    "reports_count": len(reports_out),
                    "recent_reports": reports_out,
                    "backtests_count": len(backtests_out),
                    "recent_backtests": backtests_out,
                }

            elif tool_name == "check_account_evolution_status":
                from services.screener_tracker import ScreenerTrackerService

                mode = ScreenerTrackerService.normalize_account_mode(args.get("account_mode") or "MID_TERM")
                proposal = ScreenerTrackerService.propose_backtest_gated_evolution(
                    db, account_mode=mode, force_offline=True
                )
                history = ScreenerTrackerService.list_evolution_history(
                    db, account_mode=mode, limit=5
                )
                return {
                    "account_mode": mode,
                    "cadence_label": proposal.get("cadence_label"),
                    "evolution_version": proposal.get("evolution_version"),
                    "in_cooldown": proposal.get("in_cooldown"),
                    "cooldown_until": proposal.get("cooldown_until"),
                    "sample_gate": proposal.get("sample_gate"),
                    "diagnostics": proposal.get("diagnostics"),
                    "diagnosis": proposal.get("diagnosis"),
                    "findings": proposal.get("findings") or [],
                    "current_config": proposal.get("current_config"),
                    "proposed_config": proposal.get("proposed_config"),
                    "has_changes": proposal.get("has_changes"),
                    "gate_status": proposal.get("gate_status"),
                    "gate_reason": proposal.get("gate_reason"),
                    "evolution_history": history,
                }

            elif tool_name == "match_historical_cycle_cases":
                try:
                    from services.cycle_playbook import CyclePlaybookEngine
                except Exception as imp_err:
                    return {"error": f"周期图谱引擎暂未就绪: {imp_err}"}

                raw_board = str(args.get("board") or "ALL").strip().upper()
                board = raw_board if raw_board in ("ALL", "SH_MAIN", "CHINEXT", "STAR50") else "ALL"
                try:
                    top_k = max(1, min(5, int(args.get("top_k") or 3)))
                except Exception:
                    top_k = 3
                keyword = str(args.get("keyword") or "").strip()

                snap = CyclePlaybookEngine.get_cycle_snapshot(db, force_refresh=False) or {}
                analogs_res = CyclePlaybookEngine.match_historical_analogs(db, board=board, top_k=top_k) or {}

                def _slim_case(c: Dict[str, Any]) -> Dict[str, Any]:
                    lessons = c.get("lessons") or []
                    if isinstance(lessons, list):
                        lessons = [str(x)[:100] for x in lessons[:3]]
                    return {
                        "board": c.get("board"),
                        "node_date": c.get("node_date"),
                        "title": c.get("title"),
                        "inflection_type": c.get("inflection_type"),
                        "point_level": c.get("point_level"),
                        "policy_grade": c.get("policy_grade"),
                        "policy_direction": c.get("policy_direction"),
                        "similarity": c.get("similarity"),
                        "subsequent_move": str(c.get("subsequent_move") or "")[:140],
                        "lessons": lessons,
                        "action_playbook": c.get("action_playbook"),
                    }

                compact_analogs: Any = {}
                if isinstance(analogs_res, dict):
                    for k, v in analogs_res.items():
                        if isinstance(v, list):
                            compact_analogs[k] = [_slim_case(x) for x in v[:top_k] if isinstance(x, dict)]
                        else:
                            compact_analogs[k] = v
                elif isinstance(analogs_res, list):
                    compact_analogs = [_slim_case(x) for x in analogs_res[:top_k] if isinstance(x, dict)]

                result: Dict[str, Any] = {
                    "board": board,
                    "overall_phase": snap.get("overall_phase"),
                    "overall_phase_label": snap.get("overall_phase_label"),
                    "board_states": snap.get("board_states") or {},
                    "divergence": snap.get("divergence") or {},
                    "gearing_overlay": snap.get("gearing_overlay") or {},
                    "analogs": compact_analogs,
                }

                if keyword:
                    matched_cases = CyclePlaybookEngine.list_cases(
                        db,
                        board=None if board == "ALL" else board,
                        keyword=keyword,
                    ) or []
                    result["keyword"] = keyword
                    result["keyword_cases_count"] = len(matched_cases)
                    result["keyword_cases"] = [
                        _slim_case(c) for c in matched_cases[:6] if isinstance(c, dict)
                    ]

                return result

            return {"error": f"未知工具: {tool_name}"}
        except Exception as e:
            logger.warning(f"Tool execution error ({tool_name}): {e}")
            return {"error": f"工具 {tool_name} 执行异常: {str(e)}"}

    _DSML_LEAK_RE = re.compile(
        r"<\s*/?\s*(?:[｜|]\s*)+DSML\b|<\s*/?\s*function_calls\b|<\s*invoke\s+name=",
        re.IGNORECASE,
    )
    _DSML_INVOKE_RE = re.compile(
        r"<\s*(?:(?:[｜|]\s*)+DSML\s*(?:[｜|]\s*)+)?invoke\s+name=[\"']([^\"']+)[\"'][^>]*>([\s\S]*?)<\s*/\s*(?:(?:[｜|]\s*)+DSML\s*(?:[｜|]\s*)+)?invoke\s*>",
        re.IGNORECASE,
    )
    _DSML_PARAM_RE = re.compile(
        r"<\s*(?:(?:[｜|]\s*)+DSML\s*(?:[｜|]\s*)+)?parameter\s+name=[\"']([^\"']+)[\"'](?:\s+string=[\"'](true|false)[\"'])?[^>]*>([\s\S]*?)<\s*/\s*(?:(?:[｜|]\s*)+DSML\s*(?:[｜|]\s*)+)?parameter\s*>",
        re.IGNORECASE,
    )

    @classmethod
    def _compact_tool_payload(cls, tool_res: Any, max_chars: int = 4200) -> str:
        """Serialize tool output compactly so multi-call rounds never overflow DeepSeek's context."""
        raw = json.dumps(tool_res, ensure_ascii=False)
        if len(raw) <= max_chars:
            return raw
        if isinstance(tool_res, dict):
            trimmed = dict(tool_res)
            if isinstance(trimmed.get("recent_news"), list):
                trimmed["recent_news"] = trimmed["recent_news"][:2]
            if isinstance(trimmed.get("kline_recent"), list):
                trimmed["kline_recent"] = trimmed["kline_recent"][-5:]
            if isinstance(trimmed.get("items"), list) and len(trimmed["items"]) > 25:
                trimmed["items"] = trimmed["items"][:25]
                trimmed["items_truncated"] = True
            raw2 = json.dumps(trimmed, ensure_ascii=False)
            if len(raw2) <= max_chars:
                return raw2
            return raw2[:max_chars] + "...(已精简截断)"
        return raw[:max_chars] + "...(已精简截断)"

    @classmethod
    def _strip_dsml_text(cls, text: str) -> str:
        """Remove any leaked DeepSeek internal DSML/XML tool-call markup from plain text."""
        if not text:
            return ""
        m = cls._DSML_LEAK_RE.search(text)
        if m:
            return text[: m.start()].rstrip()
        return text

    @classmethod
    def _sanitize_history_message(cls, role: str, content: str) -> str:
        """Strip leaked DSML tags and noisy tool-status quotes from prior chat turns so they never poison future turns."""
        txt = cls._strip_dsml_text(content or "")
        if role == "assistant" and txt:
            cleaned_lines = [
                ln for ln in txt.splitlines()
                if not ln.strip().startswith("> 🛠️ *正在按需调用量化工具")
            ]
            txt = "\n".join(cleaned_lines).strip()
        return txt

    @classmethod
    def _parse_dsml_tool_calls(cls, raw_text: str) -> List[Dict[str, str]]:
        """Extract executable tool calls from leaked DeepSeek DSML markup so the user still gets real data."""
        if not raw_text:
            return []
        parsed: List[Dict[str, str]] = []
        for idx, m in enumerate(cls._DSML_INVOKE_RE.finditer(raw_text)):
            t_name = (m.group(1) or "").strip()
            body = m.group(2) or ""
            if t_name not in cls.TOOL_LABELS:
                continue
            args_dict: Dict[str, Any] = {}
            for pm in cls._DSML_PARAM_RE.finditer(body):
                p_name = (pm.group(1) or "").strip()
                is_str_flag = (pm.group(2) or "true").lower()
                raw_val = (pm.group(3) or "").strip()
                if not p_name:
                    continue
                if is_str_flag == "false":
                    try:
                        args_dict[p_name] = json.loads(raw_val)
                    except Exception:
                        args_dict[p_name] = raw_val
                else:
                    args_dict[p_name] = raw_val
            parsed.append({
                "id": f"dsml_call_{idx}",
                "name": t_name,
                "arguments": json.dumps(args_dict, ensure_ascii=False),
            })
        return parsed

    @classmethod
    async def stream_chat_with_tools(
        cls,
        db: Session,
        messages: List[Dict[str, str]],
        stock_context: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """
        Execute multi-turn streaming chat with on-demand OpenAI function/tool calling (up to 5 tool rounds).
        Includes DeepSeek DSML markup leak suppression, automatic DSML tool-call recovery, and flattened-context
        final synthesis so the user ALWAYS receives a clean, complete Chinese answer.
        """
        system_prompt = cls.build_compact_system_prompt(db, stock_context=stock_context)
        config = MultiLLMEngine.get_active_config(db)
        api_key = config["api_key"]
        base_url = config["base_url"].rstrip("/")
        model = config["model"]

        # Simulated mode when no API key is configured: still demonstrate on-demand tool lookup if stock mentioned!
        if not api_key:
            last_msg = messages[-1]["content"] if messages else ""
            codes = re.findall(r"\b\d{6}\b", f"{last_msg} {stock_context or ''}")
            if codes:
                sym0 = codes[0]
                yield f"> 🛠️ *已按需调用量化工具：`查询个股全维行情与估值 ({sym0})`*\n\n"
                detail = cls.execute_tool(db, "get_stock_detail", json.dumps({"query": sym0}))
                vf = detail.get("valuation_and_fundamentals") or {}
                yield (
                    f"已为您实时调取 **{detail.get('name', sym0)} ({sym0})** 最新量化与估值档案：\n"
                    f"- **最新价**: ¥{detail.get('current_price', 0)} ({detail.get('pct_chg', '0.00%')}) | **换手率**: {detail.get('turnover', '-')}\n"
                    f"- **估值锚**: PE(TTM) `{vf.get('pe_ttm', '-')}` | PB `{vf.get('pb', '-')}` | 总市值 `{vf.get('market_cap_yi', '-')}亿`\n"
                    f"- **均线与趋势**: {detail.get('ma_trend', '-')} (MA5 ¥{detail.get('ma5', '-')} / MA20 ¥{detail.get('ma20', '-')})\n"
                    f"- **支撑 / 阻力**: 强支撑 `¥{detail.get('support_price', '-')}` / 强阻力 `¥{detail.get('resistance_price', '-')}`\n\n"
                    f"*(提示：在右上角【系统设置】配置 DeepSeek / 通义千问 / OpenAI API Key 后即可解锁完整多轮 AI 深度推理分析)*"
                )
                return
            async for chunk in MultiLLMEngine.generate_chat_stream(db, messages, system_prompt):
                yield chunk
            return

        # Reasoner models (e.g., deepseek-reasoner) typically disallow `tools` parameter
        supports_tools = "reasoner" not in (model or "").lower()
        base_history: List[Dict[str, str]] = []
        for m in messages[-14:]:
            clean_c = cls._sanitize_history_message(m["role"], m["content"])
            if clean_c:
                base_history.append({"role": m["role"], "content": clean_c})
        if not base_history and messages:
            base_history = [{"role": messages[-1]["role"], "content": messages[-1]["content"]}]

        conv_messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}] + list(base_history)
        collected_tool_summaries: List[str] = []

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        url = f"{base_url}/chat/completions"

        max_rounds = 5 if supports_tools else 1
        max_calls_per_round = 8
        needs_forced_synthesis = False

        async with httpx.AsyncClient(timeout=75.0) as client:
            for round_idx in range(max_rounds):
                req_payload: Dict[str, Any] = {
                    "model": model,
                    "messages": conv_messages,
                    "stream": True,
                    "temperature": 0.45,
                }
                if supports_tools:
                    req_payload["tools"] = cls.TOOLS_SCHEMA
                    req_payload["tool_choice"] = "auto"

                tool_calls_acc: Dict[int, Dict[str, str]] = {}
                assistant_text_round = ""
                raw_round_content = ""
                pending_buf = ""
                dsml_leaked = False
                fallback_without_tools = False

                try:
                    async with client.stream("POST", url, headers=headers, json=req_payload) as resp:
                        if resp.status_code != 200:
                            err_bytes = await resp.aread()
                            err_text = err_bytes.decode("utf-8", errors="ignore")
                            if supports_tools and round_idx == 0 and resp.status_code in (400, 404, 422, 501):
                                logger.info(f"Model {model} rejected tools payload ({resp.status_code}), retrying plain stream.")
                                supports_tools = False
                                fallback_without_tools = True
                            else:
                                yield f"\n[AI 接口调用异常 ({resp.status_code})]: {err_text[:300]}\n"
                                return
                        else:
                            async for line in resp.aiter_lines():
                                if not line.startswith("data: "):
                                    continue
                                data_str = line[6:].strip()
                                if data_str == "[DONE]":
                                    break
                                try:
                                    pkt = json.loads(data_str)
                                    choices = pkt.get("choices") or []
                                    if not choices:
                                        continue
                                    delta = choices[0].get("delta") or {}
                                    content_piece = delta.get("content")
                                    if content_piece:
                                        raw_round_content += content_piece
                                    if content_piece and not dsml_leaked:
                                        pending_buf += content_piece
                                        # Guard against streaming raw DeepSeek < | | DSML | | ...> markup to the user
                                        if cls._DSML_LEAK_RE.search(pending_buf):
                                            clean_head = cls._strip_dsml_text(pending_buf)
                                            if clean_head:
                                                assistant_text_round += clean_head
                                                yield clean_head
                                            pending_buf = ""
                                            dsml_leaked = True
                                        elif "<" in pending_buf:
                                            # Hold only from the last '<' onward if it might be the start of a DSML tag
                                            lt_pos = pending_buf.rfind("<")
                                            tail = pending_buf[lt_pos:]
                                            if len(tail) > 36 and not cls._DSML_LEAK_RE.search(tail):
                                                assistant_text_round += pending_buf
                                                yield pending_buf
                                                pending_buf = ""
                                            elif lt_pos > 0:
                                                safe_head = pending_buf[:lt_pos]
                                                assistant_text_round += safe_head
                                                yield safe_head
                                                pending_buf = tail
                                        else:
                                            assistant_text_round += pending_buf
                                            yield pending_buf
                                            pending_buf = ""

                                    tc_deltas = delta.get("tool_calls") or []
                                    for tc in tc_deltas:
                                        idx = int(tc.get("index", 0))
                                        if idx not in tool_calls_acc:
                                            tool_calls_acc[idx] = {
                                                "id": tc.get("id") or f"call_{round_idx}_{idx}",
                                                "name": "",
                                                "arguments": "",
                                            }
                                        if tc.get("id"):
                                            tool_calls_acc[idx]["id"] = tc["id"]
                                        fn = tc.get("function") or {}
                                        if fn.get("name"):
                                            tool_calls_acc[idx]["name"] += fn["name"]
                                        if fn.get("arguments"):
                                            tool_calls_acc[idx]["arguments"] += fn["arguments"]
                                except Exception:
                                    continue

                            if pending_buf and not dsml_leaked:
                                if cls._DSML_LEAK_RE.search(pending_buf):
                                    clean_head = cls._strip_dsml_text(pending_buf)
                                    if clean_head:
                                        assistant_text_round += clean_head
                                        yield clean_head
                                    dsml_leaked = True
                                else:
                                    assistant_text_round += pending_buf
                                    yield pending_buf
                                pending_buf = ""
                except Exception as e:
                    logger.error(f"Error in tool-calling stream round {round_idx}: {e}")
                    yield f"\n[连接 AI 大模型网络异常]: {str(e)}\n"
                    return

                if fallback_without_tools:
                    # Plain stream fallback without tools
                    async for chunk in MultiLLMEngine.generate_chat_stream(db, base_history, system_prompt):
                        yield chunk
                    return

                if not tool_calls_acc:
                    if dsml_leaked:
                        # Recover leaked DeepSeek DSML tool invocations and ACTUALLY execute them!
                        recovered_calls = cls._parse_dsml_tool_calls(raw_round_content)
                        logger.warning(
                            f"Detected DeepSeek DSML leak on round {round_idx}; recovered {len(recovered_calls)} tool calls for execution."
                        )
                        if recovered_calls:
                            import asyncio
                            loop = asyncio.get_running_loop()
                            if assistant_text_round and not assistant_text_round.endswith("\n"):
                                yield "\n\n"
                            for c in recovered_calls[:max_calls_per_round]:
                                t_name = c["name"]
                                t_args = c["arguments"] or "{}"
                                human_desc = cls.TOOL_LABELS.get(t_name, t_name)
                                arg_preview = ""
                                try:
                                    parsed_a = json.loads(t_args)
                                    if isinstance(parsed_a, dict) and parsed_a:
                                        first_v = next(iter(parsed_a.values()))
                                        if first_v is not None and str(first_v).strip():
                                            arg_preview = f" `{first_v}`"
                                except Exception:
                                    pass
                                yield f"> 🛠️ *正在按需调用量化工具：{human_desc}{arg_preview}...*\n\n"
                                tool_res = await loop.run_in_executor(None, cls.execute_tool, db, t_name, t_args)
                                compact_str = cls._compact_tool_payload(tool_res)
                                collected_tool_summaries.append(f"### 工具 `{t_name}`({t_args}) 返回数据：\n{compact_str}")
                        needs_forced_synthesis = True
                        break
                    # Model finished answering cleanly without requesting further tools
                    return

                # Execute requested tools and append results to conversation
                ordered_calls = [tool_calls_acc[k] for k in sorted(tool_calls_acc.keys())]
                assistant_msg_obj: Dict[str, Any] = {
                    "role": "assistant",
                    "content": cls._strip_dsml_text(assistant_text_round) or "",
                    "tool_calls": [
                        {
                            "id": c["id"],
                            "type": "function",
                            "function": {
                                "name": c["name"],
                                "arguments": c["arguments"] or "{}",
                            },
                        }
                        for c in ordered_calls
                    ],
                }
                conv_messages.append(assistant_msg_obj)

                import asyncio
                loop = asyncio.get_running_loop()

                if assistant_text_round and not assistant_text_round.endswith("\n"):
                    yield "\n\n"

                for call_pos, c in enumerate(ordered_calls):
                    t_name = c["name"]
                    t_args = c["arguments"] or "{}"
                    human_desc = cls.TOOL_LABELS.get(t_name, t_name)
                    arg_preview = ""
                    try:
                        parsed_a = json.loads(t_args)
                        if isinstance(parsed_a, dict) and parsed_a:
                            first_v = next(iter(parsed_a.values()))
                            if first_v is not None and str(first_v).strip():
                                arg_preview = f" `{first_v}`"
                    except Exception:
                        pass

                    if call_pos >= max_calls_per_round:
                        # Preserve strict OpenAI tool_call_id parity while avoiding excessive per-round fan-out
                        skip_payload = {
                            "skipped": True,
                            "reason": f"本轮已并发查询前 {max_calls_per_round} 项核心数据，为避免超时跳过其余冗余查询；请基于已获取的核心数据直接汇总答复。",
                        }
                        conv_messages.append({
                            "role": "tool",
                            "tool_call_id": c["id"],
                            "content": json.dumps(skip_payload, ensure_ascii=False),
                        })
                        continue

                    yield f"> 🛠️ *正在按需调用量化工具：{human_desc}{arg_preview}...*\n\n"

                    tool_res = await loop.run_in_executor(None, cls.execute_tool, db, t_name, t_args)
                    compact_str = cls._compact_tool_payload(tool_res)
                    collected_tool_summaries.append(f"### 工具 `{t_name}`({t_args}) 返回数据：\n{compact_str}")
                    conv_messages.append({
                        "role": "tool",
                        "tool_call_id": c["id"],
                        "content": compact_str,
                    })

                if round_idx == max_rounds - 1:
                    needs_forced_synthesis = True

        if not needs_forced_synthesis:
            return

        # Flattened plain-chat synthesis (ZERO tool_calls / ZERO role:"tool" / ZERO tools schema):
        # Physically prevents DeepSeek from re-entering internal DSML tool-call markup mode!
        yield "\n\n---\n\n"
        tool_digest = "\n\n".join(collected_tool_summaries) if collected_tool_summaries else "（本轮未返回额外工具数据，请直接基于系统黑板与既有上下文完成答复）"
        if len(tool_digest) > 24000:
            tool_digest = tool_digest[:24000] + "\n...(其余次要工具数据已省略)"

        final_messages: List[Dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            *base_history,
            {
                "role": "user",
                "content": (
                    "【系统自动汇总指令】本轮按需量化工具查询已全部完成，请直接用中文回答我的上一个问题，严禁再输出任何 XML 或文本格式的工具调用标签。\n"
                    "以下是刚刚通过量化工具实时拉取的全部真实数据，请立即基于这些数据输出完整、结构化、带明确对比与操作建议的最终结论：\n\n"
                    f"{tool_digest}"
                ),
            },
        ]

        final_payload = {
            "model": model,
            "messages": final_messages,
            "stream": True,
            "temperature": 0.45,
        }
        try:
            async with httpx.AsyncClient(timeout=75.0) as client:
                async with client.stream("POST", url, headers=headers, json=final_payload) as resp:
                    if resp.status_code != 200:
                        err_bytes = await resp.aread()
                        yield f"\n[AI 最终汇总生成异常 ({resp.status_code})]: {err_bytes.decode('utf-8', errors='ignore')[:260]}\n"
                        return
                    final_buf = ""
                    final_dsml = False
                    async for line in resp.aiter_lines():
                        if line.startswith("data: "):
                            d_str = line[6:].strip()
                            if d_str == "[DONE]":
                                break
                            try:
                                c_piece = json.loads(d_str)["choices"][0]["delta"].get("content", "")
                                if c_piece and not final_dsml:
                                    final_buf += c_piece
                                    if cls._DSML_LEAK_RE.search(final_buf):
                                        clean_head = cls._strip_dsml_text(final_buf)
                                        if clean_head:
                                            yield clean_head
                                        final_buf = ""
                                        final_dsml = True
                                    elif "<" in final_buf:
                                        lt_pos = final_buf.rfind("<")
                                        tail = final_buf[lt_pos:]
                                        if len(tail) > 36 and not cls._DSML_LEAK_RE.search(tail):
                                            yield final_buf
                                            final_buf = ""
                                        elif lt_pos > 0:
                                            yield final_buf[:lt_pos]
                                            final_buf = tail
                                    else:
                                        yield final_buf
                                        final_buf = ""
                            except Exception:
                                continue
                    if final_buf and not final_dsml:
                        clean_tail = cls._strip_dsml_text(final_buf)
                        if clean_tail:
                            yield clean_tail
        except Exception as e:
            logger.warning(f"Final tool synthesis stream error: {e}")
            yield f"\n[最终汇总流式输出异常]: {str(e)}\n"
