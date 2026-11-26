"""
On-Demand Tool-Calling Agent Engine for AI Trading Coach (P2-1)
Replaces monolithic 20k-token prompt stuffing with a ~1.3k-token core context
plus 6 real-time quantitative & portfolio tools invoked on demand via OpenAI-compatible Function Calling.
"""
import json
import logging
import re
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx
from sqlalchemy.orm import Session

from database import Position, Stock, TradeRecord, Watchlist, bj_now
from services.agent_memory import AgentMemoryService
from services.llm_engine import MultiLLMEngine
from services.market_data import MarketDataService

logger = logging.getLogger(__name__)


class AgentToolsEngine:
    """OpenAI-compatible Tool-Calling orchestrator for DeepSeek / Qwen / Kimi / OpenAI models."""

    TOOL_LABELS: Dict[str, str] = {
        "get_stock_detail": "查询个股全维估值、日/周/月K指标与最新公告",
        "get_watchlist_sector_pool": "调取本地自选分类股票池与实时报价",
        "search_market_leaders": "寻猎全市场实时主力净流入领涨龙头",
        "query_trade_ledger": "检索历史交割单明细与平仓盈亏统计",
        "run_quick_backtest": "执行零未来函数(t+1开盘)历史回测验证",
        "get_portfolio_risk_report": "测算持仓相关性矩阵、行业集中度与VaR风控",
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
                "description": "对单只股票或预设股票池执行零未来函数（信号日收盘确认->次日开盘滑点成交+沪深300基准）策略历史回测。",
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
    ]

    @classmethod
    def build_compact_system_prompt(
        cls,
        db: Session,
        stock_context: Optional[str] = None,
    ) -> str:
        """
        Build a lean, high-signal system prompt (~1,200-1,500 tokens instead of ~20,000 tokens).
        Contains account funds, concise active holdings, high-level ledger KPIs, macro regime summary,
        watchlist category directory, and top core rules. Detailed K-lines/news/trades are fetched via tools!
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

        ctx_hint = f"\n- **当前前端聚焦标的上下文**: `{stock_context}`（如用户发问指代“这只票/该股”，请优先调用 `get_stock_detail` 查询此标的）" if stock_context else ""

        return f"""你是一位专业的 A 股量化交易教练 AI Agent（支持实时按需工具调用 Tool-Calling）。

## 📊 一、账户资金与当前实盘持仓概览
- **总资产**: ¥{account_fund_info['total_assets']:,.2f} | **可用现金**: ¥{account_fund_info['available_cash']:,.2f} | **当前仓位**: {account_fund_info['position_ratio']} | **当日盈亏**: ¥{account_fund_info['daily_pnl']:,.2f} ({account_fund_info['daily_pnl_pct']}){ctx_hint}
{pos_block}

## 🧭 二、大盘、外盘与中美宏观风偏快照
- **综合宏观状态**: {regime.get('label', '震荡分化')} ({regime.get('score', 50)}/100) | {regime.get('position_guidance', '')}
- **A股核心指数**: {idx_brief or '暂无实时指数'}
- **隔夜外盘联动**: {global_sent}
- **近期重磅政策**: {policy_brief}

## 📈 三、历史账本统计与本地自选目录
- **历史交割单全貌**: 共 {summary_info.get('total_trades_count', 0)} 笔交易 ({summary_info.get('date_range', '暂无')}) | 闭环胜率 {summary_info.get('win_rate', '0%')} | 盈亏比 {summary_info.get('profit_loss_ratio', 0)} | 累计已实现盈亏 ¥{summary_info.get('realized_pnl', 0):,.2f}
- **本地自选板块目录**: {cat_summary}

## 🧠 四、核心交易铁律记忆摘要
{mem_block}

## 🛠️ 五、按需工具调用与特殊输出协议（必须严格遵守）
1. **主动调用工具查实数据**：
   - 凡询问任意个股/ETF走势、K线、指标、估值或买卖止损方案，**必须先调用 `get_stock_detail`** 获取最新10日K线、日/周/月均线与PE/PB/ROE硬数据，严禁凭印象臆测价格！
   - 凡询问本地自选板块，调用 `get_watchlist_sector_pool`；询问全市场新机会/热点龙头，调用 `search_market_leaders`；复盘历史交易明细，调用 `query_trade_ledger`；验证战法回测表现，调用 `run_quick_backtest`；评估持仓集中度/相关性风控，调用 `get_portfolio_risk_report`。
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
3. **微信推送协议**：当用户要求把分析发送到微信时，在回复第一行输出 `[WECHAT_PUSH_REQUESTED]` 并整理精简操盘卡片。
4. 涉及建仓/加仓建议时，必须结合可用现金 `¥{account_fund_info['available_cash']:,.2f}` 给出具体投入金额与整百股数（科创板688至少200股）。"""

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

            return {"error": f"未知工具: {tool_name}"}
        except Exception as e:
            logger.warning(f"Tool execution error ({tool_name}): {e}")
            return {"error": f"工具 {tool_name} 执行异常: {str(e)}"}

    @classmethod
    async def stream_chat_with_tools(
        cls,
        db: Session,
        messages: List[Dict[str, str]],
        stock_context: Optional[str] = None,
    ) -> AsyncGenerator[str, None]:
        """
        Execute multi-turn streaming chat with on-demand OpenAI function/tool calling (up to 3 tool rounds).
        Automatically falls back to plain streaming chat if the configured model/endpoint does not support `tools`
        (e.g. deepseek-reasoner or legacy custom proxies) or when running in zero-key simulated mode.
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
        conv_messages: List[Dict[str, Any]] = [{"role": "system", "content": system_prompt}] + [
            {"role": m["role"], "content": m["content"]} for m in messages[-14:]
        ]

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        url = f"{base_url}/chat/completions"

        max_rounds = 3 if supports_tools else 1
        async with httpx.AsyncClient(timeout=65.0) as client:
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
                                        assistant_text_round += content_piece
                                        yield content_piece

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
                except Exception as e:
                    logger.error(f"Error in tool-calling stream round {round_idx}: {e}")
                    yield f"\n[连接 AI 大模型网络异常]: {str(e)}\n"
                    return

                if fallback_without_tools:
                    # Plain stream fallback without tools
                    async for chunk in MultiLLMEngine.generate_chat_stream(db, messages, system_prompt):
                        yield chunk
                    return

                if not tool_calls_acc:
                    # Model finished answering directly without requesting further tools
                    return

                # Execute requested tools and append results to conversation
                ordered_calls = [tool_calls_acc[k] for k in sorted(tool_calls_acc.keys())]
                assistant_msg_obj: Dict[str, Any] = {
                    "role": "assistant",
                    "content": assistant_text_round or "",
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

                for c in ordered_calls:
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
                    conv_messages.append({
                        "role": "tool",
                        "tool_call_id": c["id"],
                        "content": json.dumps(tool_res, ensure_ascii=False),
                    })

        # Safety finalization if max_rounds reached and model still hadn't streamed final synthesis
        final_payload = {
            "model": model,
            "messages": conv_messages,
            "stream": True,
            "temperature": 0.45,
        }
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                async with client.stream("POST", url, headers=headers, json=final_payload) as resp:
                    if resp.status_code == 200:
                        async for line in resp.aiter_lines():
                            if line.startswith("data: "):
                                d_str = line[6:].strip()
                                if d_str == "[DONE]":
                                    break
                                try:
                                    c_piece = json.loads(d_str)["choices"][0]["delta"].get("content", "")
                                    if c_piece:
                                        yield c_piece
                                except Exception:
                                    continue
        except Exception as e:
            logger.warning(f"Final tool synthesis stream error: {e}")
