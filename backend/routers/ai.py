import logging
import logging
import json

import datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from fastapi.responses import StreamingResponse

from sqlalchemy.orm import Session

from pydantic import BaseModel

from typing import Optional, List

from database import get_db, Position, Watchlist, Stock, AnalysisReport, TradeRecord, AgentMemory, PushConfig, ScreenerStrategyConfig, StrategyWeightRecord, bj_now

from services.market_data import MarketDataService

from services.llm_engine import MultiLLMEngine

from services.agent_memory import AgentMemoryService

from services.notifier import send_wechat_notification

router = APIRouter(prefix="/ai", tags=["AI Stock Analysis"])

class SingleStockAnalyzeRequest(BaseModel):

    symbol: str

class PortfolioAnalyzeRequest(BaseModel):

    scope: Optional[str] = "ALL"  # "ALL" | "POSITIONS_ONLY" | "CATEGORY:板块名"

class PushReviewRequest(BaseModel):

    report_id: Optional[int] = None

    title: Optional[str] = "📊 AI 股票交易复盘诊断报告"

    content_md: Optional[str] = None


def _safe_blackboard_context(db: Session, consumer: str = "COORDINATOR", focus_symbol: Optional[str] = None) -> str:
    """Safely fetch Shared Context Blackboard markdown snippet, defaulting to empty string on error."""
    try:
        from services.context_hub import SystemContextHub
        return SystemContextHub.format_blackboard_for_prompt(db, consumer=consumer, focus_symbol=focus_symbol)
    except Exception as e:
        logging.getLogger(__name__).warning(f"SystemContextHub blackboard fallback ({consumer}): {e}")
        return ""


@router.get("/context-hub")
def get_ai_context_hub(db: Session = Depends(get_db)):
    """Return read-only cross-module Shared Context Blackboard summary."""
    from services.context_hub import SystemContextHub
    return SystemContextHub.get_blackboard_api_summary(db)


@router.post("/late-session-briefing")
async def trigger_late_session_briefing(push_wechat: bool = Query(False)):
    """Manually trigger the 14:40 Late-Session Golden 20-Minute Action Briefing & execution table."""
    from services.scheduler import run_late_session_action_briefing
    return await run_late_session_action_briefing(push_wechat=push_wechat, force=True)

@router.post("/analyze/portfolio/stream")

async def analyze_portfolio_stream(req: Optional[PortfolioAnalyzeRequest] = None, db: Session = Depends(get_db)):

    """Stream AI analysis for portfolio / specific sectors with market macro & news context"""

    scope = req.scope if (req and req.scope) else "ALL"

    macro_context = MarketDataService.get_market_macro_context()

    

    if scope.startswith("SINGLE:"):

        raw_sym = scope.split("SINGLE:", 1)[1].strip()

        symbol = MarketDataService.format_symbol(raw_sym)

        stock = db.query(Stock).filter(Stock.symbol == symbol).first()

        name = stock.name if stock else MarketDataService.get_stock_name(symbol)

        indicators = MarketDataService.get_stock_indicators_summary(symbol, name)

        

        pos = db.query(Position).filter(Position.symbol == symbol).first()

        if pos:

            indicators["cost_price"] = pos.cost_price

            indicators["current_volume"] = pos.current_volume

            

        scope_label = f"单股【{name} ({symbol})】"

        blackboard_context = _safe_blackboard_context(db, consumer="SINGLE_STOCK", focus_symbol=symbol)

        prompt = MultiLLMEngine.build_single_stock_prompt(symbol, name, indicators, macro_context=macro_context, blackboard_context=blackboard_context)

        item_count_label = f"单股 {symbol}"

    else:

        positions = []

        watchlists = []

        scope_label = "全仓与全部自选"

        def is_valid_symbol(s: str) -> bool:

            s_str = str(s).strip()

            return bool(s_str and len(s_str) == 6 and s_str.isdigit() and s_str != "830000")

        if scope == "ALL":

            raw_positions = db.query(Position).filter(Position.current_volume > 0).all()

            raw_watchlists = db.query(Watchlist).all()

            scope_label = "全仓与全部自选"

        elif scope == "POSITIONS_ONLY":

            raw_positions = db.query(Position).filter(Position.current_volume > 0).all()

            raw_watchlists = []

            scope_label = "我的持仓股专项"

        elif scope == "HORIZON:SHORT":

            raw_positions = db.query(Position).filter(

                Position.current_volume > 0,

                (Position.strategy_tag.like("%短%") | Position.strategy_tag.like("%高吸%") | Position.strategy_tag.like("%博弈%"))

            ).all()

            raw_watchlists = db.query(Watchlist).filter(

                Watchlist.category.like("%短%") | Watchlist.category.like("%龙头%") | Watchlist.category.like("%突破%")

            ).all()

            scope_label = "⚡ 短线博弈专项诊断"

        elif scope == "HORIZON:MID":

            raw_positions = db.query(Position).filter(

                Position.current_volume > 0,

                (Position.strategy_tag.like("%中%") | Position.strategy_tag.like("%波段%") | Position.strategy_tag.like("%趋势%"))

            ).all()

            raw_watchlists = db.query(Watchlist).filter(

                Watchlist.category.like("%中%") | Watchlist.category.like("%波段%") | Watchlist.category.like("%趋势%")

            ).all()

            scope_label = "📈 中线波段趋势专项诊断"

        elif scope == "HORIZON:LONG":

            raw_positions = db.query(Position).filter(

                Position.current_volume > 0,

                (Position.strategy_tag.like("%长%") | Position.strategy_tag.like("%定投%") | Position.strategy_tag.like("%价值%") | Position.strategy_tag.like("%底仓%"))

            ).all()

            raw_watchlists = db.query(Watchlist).filter(

                Watchlist.category.like("%长%") | Watchlist.category.like("%定投%") | Watchlist.category.like("%红利%") | Watchlist.category.like("%ETF%")

            ).all()

            scope_label = "🌱 长线定投与价值专项诊断"

        elif scope.startswith("CATEGORY:"):

            from routers.stocks import normalize_categories

            cat_name = scope.split("CATEGORY:", 1)[1].strip()

            all_w = db.query(Watchlist).all()

            raw_watchlists = [w for w in all_w if cat_name in normalize_categories(w.category)]

            # Cross-reference user holding positions

            held_positions = db.query(Position).filter(Position.current_volume > 0).all()

            pos_by_sym = {p.symbol: p for p in held_positions}

            raw_positions = [pos_by_sym[w.symbol] for w in raw_watchlists if w.symbol in pos_by_sym]

            # Also check if any active position stock matches category

            for p in held_positions:

                stk = db.query(Stock).filter(Stock.symbol == p.symbol).first()

                if stk and stk.industry and (cat_name in stk.industry or stk.industry in cat_name):

                    if not any(w.symbol == p.symbol for w in raw_watchlists):

                        raw_watchlists.append(Watchlist(symbol=p.symbol, category=cat_name))

                        if p not in raw_positions:

                            raw_positions.append(p)

            is_industry = any(kw in cat_name for kw in ["板块", "行业", "概念", "赛道", "半导体", "医药", "芯片", "新能源", "电力", "消费", "军工", "地产", "白酒"])

            scope_label = f"【{cat_name}】板块专项" if is_industry else f"【{cat_name}】自选观察池"

        else:

            raw_positions = db.query(Position).filter(Position.current_volume > 0).all()

            raw_watchlists = db.query(Watchlist).all()

            scope_label = "全仓与全部自选"

        # 1. Filter valid positions and unique by symbol

        seen_pos = set()

        positions = []

        for p in raw_positions:

            if is_valid_symbol(p.symbol) and p.symbol not in seen_pos:

                seen_pos.add(p.symbol)

                positions.append(p)

        pos_symbols = {p.symbol for p in positions}

        # 2. Filter valid watchlists, deduplicate by symbol, and exclude positions in ALL scope

        seen_watch = set()

        watchlists = []

        for w in raw_watchlists:

            if not is_valid_symbol(w.symbol):

                continue

            if scope == "ALL" and w.symbol in pos_symbols:

                # Exclude already-held positions from watchlist to prevent redundant duplicate diagnosis

                continue

            if w.symbol not in seen_watch:

                seen_watch.add(w.symbol)

                watchlists.append(w)

        portfolio_payload = []

        for pos in positions:

            stock = db.query(Stock).filter(Stock.symbol == pos.symbol).first()

            name = stock.name if stock else pos.symbol

            indicators = MarketDataService.get_stock_indicators_summary(pos.symbol, name, db=db)

            indicators["cost_price"] = pos.cost_price

            indicators["current_volume"] = pos.current_volume

            curr_p = indicators.get("current_price") or pos.cost_price or 0.0

            val = round(curr_p * pos.current_volume, 2)

            cost_val = round((pos.cost_price or 0.0) * pos.current_volume, 2)

            indicators["market_value"] = val

            indicators["profit_loss"] = round(val - cost_val, 2)

            indicators["profit_ratio"] = f"{round(((curr_p - pos.cost_price)/pos.cost_price * 100), 2)}%" if pos.cost_price else "0.00%"

            indicators["strategy_tag"] = pos.strategy_tag or "持仓"

            portfolio_payload.append(indicators)

        # Cross-reference with all active positions for user_holding information

        all_active_positions = db.query(Position).filter(Position.current_volume > 0).all()

        pos_by_sym = {p.symbol: p for p in all_active_positions}

        watchlist_payload = []

        for w in watchlists:

            stock = db.query(Stock).filter(Stock.symbol == w.symbol).first()

            name = stock.name if stock else w.symbol

            indicators = MarketDataService.get_stock_indicators_summary(w.symbol, name, db=db)

            indicators["category"] = w.category

            indicators["target_buy_price"] = getattr(w, "target_buy_price", None)

            indicators["stop_loss_price"] = getattr(w, "stop_loss_price", None)

            indicators["remark"] = getattr(w, "remark", None)

            # Cross-reference user's actual holding position

            if w.symbol in pos_by_sym:

                p = pos_by_sym[w.symbol]

                curr_p = indicators.get("current_price") or p.cost_price or 0.0

                val = round(curr_p * p.current_volume, 2)

                cost_val = round((p.cost_price or 0.0) * p.current_volume, 2)

                indicators["user_holding"] = {

                    "is_held": True,

                    "cost_price": p.cost_price,

                    "current_volume": p.current_volume,

                    "market_value": val,

                    "profit_loss": round(val - cost_val, 2),

                    "profit_ratio": f"{round(((curr_p - p.cost_price)/p.cost_price * 100), 2)}%" if p.cost_price else "0.00%",

                    "strategy_tag": p.strategy_tag or "持仓"

                }

            else:

                indicators["user_holding"] = {

                    "is_held": False,

                    "status": "观察中未建仓"

                }

            watchlist_payload.append(indicators)

        blackboard_context = _safe_blackboard_context(db, consumer="PORTFOLIO")

        prompt = MultiLLMEngine.build_portfolio_prompt(portfolio_payload, watchlist_payload, scope_label=scope_label, macro_context=macro_context, blackboard_context=blackboard_context)

        if scope == "POSITIONS_ONLY":

            item_count_label = f"{len(portfolio_payload)}只持仓股专项"

            if len(portfolio_payload) == 0:

                async def empty_positions_generator():

                    msg = "> 💡 **持仓提示**：您当前账户中暂无活跃持仓股票（持仓股数均为 0 或已全部清仓）。\n\n请先在【持仓管理】中录入您的买入持仓，或通过【交易记录】同步交易后，再发起持仓股专项深度量化诊断。"

                    yield msg

                return StreamingResponse(empty_positions_generator(), media_type="text/event-stream")

        elif scope.startswith("HORIZON:"):

            item_count_label = f"{len(portfolio_payload)}持仓, {len(watchlist_payload)}自选"

            if len(portfolio_payload) == 0 and len(watchlist_payload) == 0:

                async def empty_horizon_generator():

                    msg = f"> 💡 **投资周期提示**：当前在【{scope_label}】下未检索到被标记为对应周期策略的标的。\n\n建议前往【持仓管理】为持仓标的设定【投资周期标签】（如⚡短线博弈、📈中线波段、🌱长线定投），或在自选股中归类后再发起专项诊断。"

                    yield msg

                return StreamingResponse(empty_horizon_generator(), media_type="text/event-stream")

        elif scope.startswith("CATEGORY:"):

            item_count_label = f"{len(watchlist_payload)}只板块标的"

            if len(watchlist_payload) == 0:

                async def empty_category_generator():

                    msg = f"> 💡 **板块诊断提示**：当前在分类【{cat_name}】下暂无股票标的。\n\n建议前往【自选股池】将关注的股票归入【{cat_name}】分类，或在自选股卡片中修改分类标签后再发起板块专项诊断。"

                    yield msg

                return StreamingResponse(empty_category_generator(), media_type="text/event-stream")

        else:

            item_count_label = f"{len(portfolio_payload)}持仓, {len(watchlist_payload)}自选"

    async def event_generator():

        fallback_sections = macro_context.get("meta", {}).get("fallback_sections", [])

        quality_preamble = ""

        if fallback_sections:

            quality_preamble = (

                f"> ⚠️ **数据质量提示**：{'、'.join(fallback_sections)}暂不可用，"

                "相应内容为演示回退数据。本报告不会基于该部分给出具体买卖、仓位或价格建议。\n\n"

            )

        report_text = quality_preamble

        if quality_preamble:

            yield quality_preamble

        async for chunk in MultiLLMEngine.generate_analysis_stream(db, prompt):

            report_text += chunk

            yield chunk

        # Auto save completed report to DB with Beijing Time (UTC+8)

        active_cfg = MultiLLMEngine.get_active_config(db)

        report = AnalysisReport(

            report_type="DAILY_PORTFOLIO",

            provider_model=active_cfg["model"],

            input_summary=f"{scope_label} ({item_count_label})",

            content_md=report_text,

            generated_at=bj_now()

        )

        db.add(report)

        db.commit()

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@router.post("/analyze/single/stream")

async def analyze_single_stock_stream(req: SingleStockAnalyzeRequest, db: Session = Depends(get_db)):

    """Stream AI diagnosis for a single stock with market macro & news context"""

    symbol = MarketDataService.format_symbol(req.symbol)

    stock = db.query(Stock).filter(Stock.symbol == symbol).first()

    name = stock.name if stock else symbol

    indicators = MarketDataService.get_stock_indicators_summary(symbol, name)

    macro_context = MarketDataService.get_market_macro_context()

    blackboard_context = _safe_blackboard_context(db, consumer="SINGLE_STOCK", focus_symbol=symbol)

    prompt = MultiLLMEngine.build_single_stock_prompt(symbol, name, indicators, macro_context=macro_context, blackboard_context=blackboard_context)

    return StreamingResponse(MultiLLMEngine.generate_analysis_stream(db, prompt), media_type="text/event-stream")

@router.get("/reports/latest")

def get_latest_report(report_type: Optional[str] = None, db: Session = Depends(get_db)):

    """Get the latest analysis report by report_type"""

    query = db.query(AnalysisReport)

    if report_type:

        query = query.filter(AnalysisReport.report_type == report_type)

    report = query.order_by(AnalysisReport.generated_at.desc()).first()

    if not report:

        return {"status": "none", "report": None}

    dt_str = report.generated_at.strftime("%Y-%m-%d %H:%M:%S") if report.generated_at else ""

    return {

        "status": "success",

        "report": {

            "id": report.id,

            "report_type": report.report_type,

            "provider_model": report.provider_model,

            "input_summary": report.input_summary,

            "content_md": report.content_md,

            "generated_at": dt_str

        }

    }

@router.get("/reports")

def get_reports(limit: int = Query(10, le=50), db: Session = Depends(get_db)):

    """Get historical analysis reports with formatted Beijing Time (UTC+8)"""

    reports = db.query(AnalysisReport).order_by(AnalysisReport.generated_at.desc()).limit(limit).all()

    results = []

    for r in reports:

        dt_str = r.generated_at.strftime("%Y-%m-%d %H:%M:%S") if r.generated_at else ""

        results.append({

            "id": r.id,

            "report_type": r.report_type,

            "provider_model": r.provider_model,

            "input_summary": r.input_summary,

            "content_md": r.content_md,

            "generated_at": dt_str

        })

    return results

@router.get("/reports/{report_id}")

def get_report_detail(report_id: int, db: Session = Depends(get_db)):

    """Get single report detail"""

    report = db.query(AnalysisReport).filter(AnalysisReport.id == report_id).first()

    if not report:

        raise HTTPException(status_code=404, detail="Report not found")

    dt_str = report.generated_at.strftime("%Y-%m-%d %H:%M:%S") if report.generated_at else ""

    return {

        "id": report.id,

        "report_type": report.report_type,

        "provider_model": report.provider_model,

        "input_summary": report.input_summary,

        "content_md": report.content_md,

        "generated_at": dt_str

    }

class MemoryCreateRequest(BaseModel):

    content: str

    memory_type: Optional[str] = "USER_HABIT"

    importance: Optional[int] = 3

    category: Optional[str] = "SHORT_TERM"

class ActivatePlaybookRequest(BaseModel):

    playbook_id: str

class ExtractRulesRequest(BaseModel):

    text: str

    title: Optional[str] = "战法心得文章"

class ApplyOptimizationRequest(BaseModel):

    delete_ids: List[int] = []

    merged_items: Optional[List[dict]] = []

    enhanced_items: Optional[List[dict]] = []

    recommended_items: Optional[List[dict]] = []

def get_trade_context_for_agent(db: Session, limit_recent: int = 150):

    """

    Fetch dataset-wide summary statistics (FIFO P&L, win rate, P/L ratio, date range)

    plus expanded recent trade records sample (up to limit_recent, default 150).

    Prevents AI Agent from falsely assuming only 20-30 trades exist.

    """

    from routers.trades import calculate_trade_ledger

    all_records = db.query(TradeRecord).order_by(TradeRecord.trade_date.asc(), TradeRecord.id.asc()).all()

    total_count = len(all_records)

    

    if total_count == 0:

        summary_info = {

            "dataset_scope": "未找到交割单记录",

            "total_trades_count": 0,

            "date_range": "无交易数据"

        }

        return summary_info, [], set()

    start_date_str = all_records[0].trade_date.strftime("%Y-%m-%d") if all_records[0].trade_date else "未知"

    end_date_str = all_records[-1].trade_date.strftime("%Y-%m-%d") if all_records[-1].trade_date else "未知"

    ledger_stats = calculate_trade_ledger(all_records)

    

    symbol_counts = {}

    for r in all_records:

        stk_name = r.name or r.symbol

        symbol_counts[stk_name] = symbol_counts.get(stk_name, 0) + 1

    top_stocks = sorted(symbol_counts.items(), key=lambda x: x[1], reverse=True)[:10]

    summary_info = {

        "dataset_scope": f"已成功装载用户全量历史交割单总计 {total_count} 笔交易记录",

        "date_range": f"{start_date_str} 至 {end_date_str}",

        "total_trades_count": total_count,

        "realized_pnl_fifo": ledger_stats.get("realized_pnl"),

        "win_rate": f"{ledger_stats.get('win_rate')}%",

        "profit_loss_ratio": ledger_stats.get("profit_loss_ratio"),

        "expectancy_per_trade": ledger_stats.get("expectancy"),

        "total_closed_trades": ledger_stats.get("total_closed_trades"),

        "total_fees": ledger_stats.get("total_fees"),

        "planned_execution_ratio": f"{ledger_stats.get('planned_ratio')}%",

        "most_frequently_traded_stocks": [f"{stk[0]} ({stk[1]}笔)" for stk in top_stocks]

    }

    now = bj_now()

    now_date = now.date()

    this_week_monday = now_date - datetime.timedelta(days=now.weekday())

    last_week_monday = this_week_monday - datetime.timedelta(days=7)

    recent_records = db.query(TradeRecord).order_by(TradeRecord.trade_date.desc(), TradeRecord.id.desc()).limit(limit_recent).all()

    

    this_week_count = 0

    last_week_count = 0

    days_since_last_trade = (now_date - recent_records[0].trade_date.date()).days if (recent_records and recent_records[0].trade_date) else 999

    latest_rec = recent_records[0] if recent_records else None

    latest_str = f"{latest_rec.trade_date.strftime('%Y-%m-%d')} ({latest_rec.name} {latest_rec.trade_type})" if (latest_rec and latest_rec.trade_date) else "暂无"

    trade_payload = []

    unique_symbols = set()

    for t in recent_records:

        unique_symbols.add(t.symbol)

        t_d = t.trade_date.date() if t.trade_date else None

        if t_d and t_d >= this_week_monday:

            period_tag = "本周交易"

            this_week_count += 1

        elif t_d and t_d >= last_week_monday:

            period_tag = "上周交易"

            last_week_count += 1

        else:

            period_tag = "历史代表交易"

        trade_payload.append({

            "symbol": t.symbol,

            "name": t.name,

            "trade_type": t.trade_type,

            "price": t.price,

            "volume": t.volume,

            "amount": t.amount,

            "strategy_reason": t.strategy_reason or "无说明",

            "trade_date": t.trade_date.strftime("%Y-%m-%d %H:%M:%S") if t.trade_date else "",

            "period_tag": period_tag

        })

    summary_info["timing_context"] = {

        "current_review_date": now.strftime("%Y-%m-%d"),

        "this_week_range": f"{this_week_monday.strftime('%Y-%m-%d')} 至 {now_date.strftime('%Y-%m-%d')}",

        "this_week_trades_count": this_week_count,

        "last_week_trades_count": last_week_count,

        "days_since_last_trade": days_since_last_trade,

        "latest_trade_summary": latest_str

    }

    return summary_info, trade_payload, unique_symbols

class AgentChatMessage(BaseModel):

    role: str

    content: str

class AgentChatPayload(BaseModel):

    messages: List[AgentChatMessage]

    stock_context: Optional[str] = None

@router.post("/agent/chat-stream")
async def chat_with_agent_stream(payload: AgentChatPayload, db: Session = Depends(get_db)):
    """Stream multi-turn conversation with AI Trading Coach using P2 On-Demand Tool-Calling Engine."""
    from services.agent_tools import AgentToolsEngine

    messages_payload = [{"role": msg.role, "content": msg.content} for msg in payload.messages]

    async def event_generator():
        response_text = ""
        async for chunk in AgentToolsEngine.stream_chat_with_tools(
            db=db,
            messages=messages_payload,
            stock_context=payload.stock_context,
        ):
            if chunk:
                response_text += chunk
                yield chunk

        last_user_msg = payload.messages[-1].content if payload.messages else ""
        if "[WECHAT_PUSH_REQUESTED]" in response_text or any(
            k in last_user_msg for k in ["推送到微信", "发送到微信", "微信推送", "发到微信", "发微信"]
        ):
            push_cfg = db.query(PushConfig).first()
            if push_cfg and push_cfg.is_enabled and push_cfg.secret_key:
                try:
                    clean_push_content = response_text.replace("[WECHAT_PUSH_REQUESTED]", "").strip()
                    await send_wechat_notification(
                        title=f"🤖 AI 交易教练对话研判 ({bj_now().strftime('%H:%M')})",
                        content_md=clean_push_content,
                        channel=push_cfg.channel,
                        secret_key=push_cfg.secret_key,
                    )
                except Exception:
                    pass

        # P2-1 Memory Hygiene: only extract rules when explicit rule/lesson triggers exist
        if AgentMemoryService.should_extract_from_chat(last_user_msg, response_text):
            conversation_snippet = f"用户问：{last_user_msg}\nAgent答：{response_text}"
            AgentMemoryService.auto_extract_and_evolve(db, conversation_snippet, source_label="Agent 交互对话")

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@router.post("/agent/review-stream")

async def review_trades_agent_stream(db: Session = Depends(get_db)):

    """Stream Trade Review Agent analysis with memory injection & auto-evolution"""

    summary_info, trade_payload, unique_symbols = get_trade_context_for_agent(db, limit_recent=150)

    # Fetch real-time indicators summary for all traded stocks

    traded_stocks_indicators = {}

    for sym in list(unique_symbols)[:8]:

        stk_info = MarketDataService.get_stock_indicators_summary(sym)

        if stk_info and "error" not in stk_info:

            traded_stocks_indicators[sym] = stk_info

    positions = db.query(Position).filter(Position.current_volume > 0).all()

    pos_payload = []

    for p in positions:

        stock = db.query(Stock).filter(Stock.symbol == p.symbol).first()

        pos_payload.append({

            "symbol": p.symbol,

            "name": stock.name if stock else p.symbol,

            "cost_price": p.cost_price,

            "current_volume": p.current_volume,

            "strategy_tag": p.strategy_tag

        })

    macro_context = MarketDataService.get_market_macro_context()

    from routers.account import get_account_fund_summary

    account_fund_info = get_account_fund_summary(db)

    blackboard_context = _safe_blackboard_context(db, consumer="TRADE_REVIEW")

    prompt = MultiLLMEngine.build_trade_review_prompt(

        db, 

        trade_payload, 

        pos_payload, 

        macro_context=macro_context,

        traded_stocks_indicators=traded_stocks_indicators,

        summary_info=summary_info,

        account_fund_info=account_fund_info,

        blackboard_context=blackboard_context

    )

    async def event_generator():

        report_text = ""

        async for chunk in MultiLLMEngine.generate_analysis_stream(

            db, 

            prompt, 

            system_prompt="你是一位专业的 A 股量化交易复盘教练，性格犀利客观，擅长分析用户心理与操盘胜率，帮用户改进交易习惯。"

        ):

            report_text += chunk

            yield chunk

        active_cfg = MultiLLMEngine.get_active_config(db)

        total_rec_count = summary_info.get("total_trades_count", len(trade_payload))

        report = AnalysisReport(

            report_type="TRADE_REVIEW_AGENT",

            provider_model=active_cfg["model"],

            input_summary=f"复盘 Agent 诊断 (全量{total_rec_count}笔交割单, 抽样{len(trade_payload)}笔明细, {len(pos_payload)}持仓)",

            content_md=report_text,

            generated_at=bj_now()

        )

        db.add(report)

        db.commit()

        # Trigger Memory Evolution to learn from this session!

        AgentMemoryService.auto_extract_and_evolve(db, report_text, source_label=f"复盘报告 #{report.id}")

        # Check WeChat Auto Push Config

        push_cfg = db.query(PushConfig).first()

        if push_cfg and push_cfg.is_enabled and push_cfg.auto_push_review and push_cfg.secret_key:

            try:

                await send_wechat_notification(

                    title=f"📊 AI 交易复盘报告 ({bj_now().strftime('%Y-%m-%d %H:%M')})",

                    content_md=report_text,

                    channel=push_cfg.channel,

                    secret_key=push_cfg.secret_key

                )

            except Exception:

                pass

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@router.post("/push-review")

async def push_review_to_wechat(req: PushReviewRequest, db: Session = Depends(get_db)):

    """Push a review report or custom markdown to configured WeChat channel"""

    push_cfg = db.query(PushConfig).first()

    if not push_cfg or not push_cfg.is_enabled or not push_cfg.secret_key:

        raise HTTPException(status_code=400, detail="未开启微信消息推送，请先在设置中填入 SendKey 或 Token 并保存开启")

    content = req.content_md

    if not content and req.report_id:

        rpt = db.query(AnalysisReport).filter(AnalysisReport.id == req.report_id).first()

        if rpt:

            content = rpt.content_md

    if not content:

        last_rpt = db.query(AnalysisReport).filter(AnalysisReport.report_type == "TRADE_REVIEW_AGENT").order_by(AnalysisReport.generated_at.desc()).first()

        if last_rpt:

            content = last_rpt.content_md

    if not content:

        raise HTTPException(status_code=404, detail="未找到可推送的复盘报告内容")

    res = await send_wechat_notification(

        title=req.title or "📊 AI 股票交易复盘诊断报告",

        content_md=content,

        channel=push_cfg.channel,

        secret_key=push_cfg.secret_key

    )

    return res

@router.get("/agent/memories")

def get_agent_memories(

    limit: int = Query(50, le=100), 

    category: Optional[str] = Query(None),

    db: Session = Depends(get_db)

):

    """Fetch Agent memory bank items with optional category filtering"""

    return AgentMemoryService.get_all_memories(db, limit=limit, category=category)

@router.post("/agent/memories")

def create_agent_memory(payload: MemoryCreateRequest, db: Session = Depends(get_db)):

    """Manually add an Agent memory entry"""

    mem = AgentMemoryService.add_memory(

        db=db,

        content=payload.content,

        memory_type=payload.memory_type or "USER_HABIT",

        importance=payload.importance or 3,

        source_info="用户手动添加",

        category=payload.category

    )

    return {"status": "success", "id": mem.id}

@router.delete("/agent/memories/{memory_id}")

def delete_agent_memory(memory_id: int, db: Session = Depends(get_db)):

    """Delete an Agent memory entry"""

    success = AgentMemoryService.delete_memory(db, memory_id)

    if not success:

        raise HTTPException(status_code=404, detail="Memory not found")

    return {"status": "success", "deleted_id": memory_id}

@router.post("/agent/memories/audit")

async def audit_agent_memories(db: Session = Depends(get_db)):

    """AI Audit of Agent memories: identify useless/redundant rules and suggest merges"""

    return await AgentMemoryService.audit_and_optimize(db)

@router.post("/agent/memories/apply-optimization")

def apply_memory_optimization(payload: ApplyOptimizationRequest, db: Session = Depends(get_db)):

    """Apply approved pruning, enhancement, additions and merging changes to the memory vault"""

    return AgentMemoryService.apply_optimization(

        db=db,

        delete_ids=payload.delete_ids,

        merged_items=payload.merged_items,

        enhanced_items=payload.enhanced_items,

        recommended_items=payload.recommended_items

    )

@router.get("/agent/playbooks")

def get_preset_playbooks(db: Session = Depends(get_db)):

    """Fetch preset master playbooks with activation state"""

    active_mems = db.query(AgentMemory).filter(

        AgentMemory.agent_name == AgentMemoryService.AGENT_NAME,

        AgentMemory.memory_type == "MASTER_PLAYBOOK"

    ).all()

    active_contents = {m.content.strip() for m in active_mems}

    playbooks = []

    for pb in AgentMemoryService.PRESET_PLAYBOOKS:

        is_active = pb["content"].strip() in active_contents

        playbooks.append({

            **pb,

            "is_activated": is_active

        })

    return playbooks

@router.post("/agent/playbooks/activate")

def activate_playbook(payload: ActivatePlaybookRequest, db: Session = Depends(get_db)):

    """Activate a preset master playbook into Agent long-term memory"""

    pb = next((p for p in AgentMemoryService.PRESET_PLAYBOOKS if p["id"] == payload.playbook_id), None)

    if not pb:

        raise HTTPException(status_code=404, detail="Playbook not found")

    mem = AgentMemoryService.add_memory(

        db=db,

        content=pb["content"],

        memory_type="MASTER_PLAYBOOK",

        importance=5,

        source_info=f"预置战法:{pb['name']}"

    )

    return {"status": "success", "message": f"已成功将【{pb['name']}】激活注入为 Agent 顶级指导战法！", "id": mem.id}

@router.post("/agent/extract-rules")

async def extract_rules_from_text(payload: ExtractRulesRequest, db: Session = Depends(get_db)):

    """Extract actionable trading rules from text/article using LLM and save into Agent memory"""

    if not payload.text or len(payload.text.strip()) < 10:

        raise HTTPException(status_code=400, detail="文本长度不足，请输入有效的战法/心得内容")

    extracted_rules = await MultiLLMEngine.extract_master_rules_from_text(db, payload.text)

    

    saved_mems = []

    source_label = payload.title or "战法心得文章"

    for rule in extracted_rules:

        mem = AgentMemoryService.add_memory(

            db=db,

            content=rule,

            memory_type="MASTER_PLAYBOOK",

            importance=5,

            source_info=f"文章萃取:{source_label}"

        )

        saved_mems.append({"id": mem.id, "content": mem.content})

    return {

        "status": "success",

        "extracted_rules": extracted_rules,

        "saved_memories": saved_mems

    }

def auto_sync_screener_recommendations_to_watchlist(
    db: Session,
    report_text: str,
    candidate_items: List[dict],
    scope: str = "ALL",
) -> List[dict]:
    from services.screener_engine import auto_sync_screener_recommendations_to_watchlist as _sync_impl
    return _sync_impl(db, report_text, candidate_items, scope=scope)

@router.post("/screener/run-stream")
async def run_stock_screener_agent_stream(
    scope: Optional[str] = Query("ALL", description="Screening scope: ALL | SHORT_TERM | MID_TERM | LONG_TERM_ETF"),
    explore: Optional[bool] = Query(False, description="是否启用动态探索/换一批模式"),
    seed: Optional[int] = Query(None, description="随机种子，用于换一批轮换"),
    include_market_leaders: Optional[bool] = Query(True, description="是否动态注入全市场领涨板块龙头活水池"),
    db: Session = Depends(get_db),
):
    """Stream Stock & ETF Screener Agent report (delegated to modular services.screener_engine)."""
    from services.screener_engine import create_screener_stream_response
    return await create_screener_stream_response(
        scope=scope,
        explore=explore,
        seed=seed,
        include_market_leaders=include_market_leaders,
        db=db,
    )

@router.get("/screener/performance-stats")

def get_screener_performance_stats(

    days: int = 0,

    tier: Optional[str] = None,

    strategy_id: Optional[str] = None,

    limit: int = 500,

    db: Session = Depends(get_db)

):

    """Get aggregated track record and win rate stats for past screener recommendations with multi-period & strategy scorecard"""

    from services.screener_tracker import ScreenerTrackerService

    return ScreenerTrackerService.get_performance_summary(

        db,

        days=days,

        tier=tier,

        strategy_id=strategy_id,

        limit=limit

    )

@router.post("/screener/evolve-stream")

async def run_screener_self_evolution_stream(

    days: int = 0,

    db: Session = Depends(get_db)

):

    """

    Stream Screener Strategy Review & Self-Evolution Report.

    Audits past recommendations vs actual price performance, reflects on winning/losing factors,

    and automatically extracts actionable lessons into Agent Memory.

    """

    from services.screener_tracker import ScreenerTrackerService

    stats = ScreenerTrackerService.get_performance_summary(db, days=days)

    if not stats.get("records"):

        async def empty_generator():

            msg = """# ℹ️ 历史推选跟踪样本库准备中

> 📌 **系统状态**：数据库中尚未沉淀智能选股的真实推选样本。

### 💡 为什么需要推选样本？

AI 策略自进化的核心原理是：**基于实盘实际推荐过的股票，跟踪其实盘后续走势（是否达标止盈、是否触及止损），进而归因并自适应优化选股规则**。

### 🚀 您只需简单两步即可激活：

1. **第一步（生成首批推选）**：点击上方的 **【🎯 智能选股 Agent】** 按钮运行一次选股。系统会自动为您快照记录入选股票的买入基准价、目标止盈与防守止损位；

2. **第二步（实盘走势跟踪）**：系统在后台毫秒级对齐实盘最新行情；

3. **第三步（开启自进化）**：再次点击 **【🔄 胜率复盘与自进化】**，AI 将基于真实涨跌盈亏进行深度归因与策略记忆进化！

"""

            yield msg

        return StreamingResponse(empty_generator(), media_type="text/event-stream")

    prompt = ScreenerTrackerService.build_screener_evolution_prompt(db, days=days)

    async def event_generator():

        report_text = ""

        async for chunk in MultiLLMEngine.generate_analysis_stream(

            db,

            prompt,

            system_prompt="你是一位专业的 A 股量化选股策略总监与风控教练，擅长通过实盘复盘归因得失，动态优化选股规则与防守参数。"

        ):

            if chunk:

                report_text += chunk

                yield chunk

        # Auto save review report

        active_cfg = MultiLLMEngine.get_active_config(db)

        report = AnalysisReport(

            report_type="SCREENER_EVOLUTION_REVIEW",

            provider_model=active_cfg["model"],

            input_summary="智能选股策略实盘胜率复盘与自进化",

            content_md=report_text,

            generated_at=bj_now()

        )

        db.add(report)

        db.commit()

                # 1. Soft evolution: auto extract newly learned rules into agent memory bank

        AgentMemoryService.auto_extract_and_evolve(db, report_text, source_label="选股策略自进化")

        # 2. Hard evolution: apply quantitative funnel config & strategy weights auto-adjustment to SQLite!

        from services.screener_tracker import ScreenerTrackerService

        evo_result = ScreenerTrackerService.apply_auto_evolution(db, report_text=report_text, days=days)

        # 3. Format visual evolution summary card and stream to client

        fused_list = evo_result.get("fused_strategies", [])

        boosted_list = evo_result.get("boosted_strategies", [])

        fused_text = "、".join([f"**{f['name']}** (胜率 {f['win_rate']}%)" for f in fused_list]) if fused_list else "无（当前体系战法健康运行）"

        boosted_text = "、".join([f"**{b['name']}** (胜率 {b['win_rate']}%, 权重 {b['weight']})" for b in boosted_list]) if boosted_list else "基准均衡运行"

        cfg_info = evo_result.get("funnel_config", {})

        closing_card = f"""\n\n---

### 🧬 系统策略自进化执行日志 (硬量化参数与战法权重已完成闭环回写)

- 🔄 **进化迭代版本**: **第 {evo_result.get('version', 1)} 代量化自适应策略系统**

- 📊 **战法权重自适应调优与风控熔断**:

  - 🟢 **重点加权优先推选**: {boosted_text}

  - 🔴 **触发风控熔断暂停**: {fused_text}

- 🎯 **底层初筛漏斗参数动态同步**:

  - 最低成交额门槛: **¥{int(cfg_info.get('min_amount_wan', 2000))} 万元** (已同步更新)

  - 周K线 MA20 趋势过滤: **{"严格执行一票否决" if cfg_info.get('require_weekly_ma20') else "常规放行"}**

  - 默认纪律硬止损基准: **{cfg_info.get('default_stop_loss_pct', -4.5)}%**

- 💡 **自进化决策归因**: {cfg_info.get('summary', '已根据最新实盘胜率自动更新策略库')}

> ✅ **硬闭环状态确认**：底层 Python 筛选引擎参数、战法权重数据库已完成自动持久化回写！下次启动【智能选股 Agent】时将自动采用最新优化后的战法权重与风控规则。

"""

        yield closing_card

    return StreamingResponse(event_generator(), media_type="text/event-stream")

class StrategyWeightToggleRequest(BaseModel):

    strategy_id: str

    is_active: Optional[bool] = None

@router.get("/screener/strategy-weights")

def get_screener_strategy_weights(db: Session = Depends(get_db)):

    """Fetch live strategy weights, circuit breaker states, and funnel config"""

    from services.screener_tracker import ScreenerTrackerService

    return ScreenerTrackerService.get_strategy_weights_and_config(db)

@router.post("/screener/strategy-weights/toggle")

def toggle_strategy_weight_fuse(req: StrategyWeightToggleRequest, db: Session = Depends(get_db)):

    """Manually toggle a strategy's active/fuse state"""

    rec = db.query(StrategyWeightRecord).filter(StrategyWeightRecord.strategy_id == req.strategy_id).first()

    if not rec:

        raise HTTPException(status_code=404, detail="Strategy not found")

    if req.is_active is not None:

        rec.is_active = req.is_active

    else:

        rec.is_active = not rec.is_active

    rec.fuse_reason = "用户手动调整运行状态" if rec.is_active else "用户手动熔断暂停"

    rec.updated_at = bj_now()

    db.commit()

    from services.screener_tracker import ScreenerTrackerService

    return ScreenerTrackerService.get_strategy_weights_and_config(db)

@router.post("/screener/strategy-weights/reset")

def reset_screener_strategy_weights(db: Session = Depends(get_db)):

    """Reset strategy weights and funnel config back to baseline defaults"""

    cfg = db.query(ScreenerStrategyConfig).filter(ScreenerStrategyConfig.config_key == "CURRENT_FUNNEL_CONFIG").first()

    if cfg:

        cfg.min_amount_wan = 2000.0

        cfg.min_etf_amount_wan = 1000.0

        cfg.require_weekly_ma20 = True

        cfg.default_stop_loss_pct = -4.5

        cfg.default_take_profit_pct = 12.0

        cfg.last_evolution_summary = "手动重置为初始基准配置"

        cfg.updated_at = bj_now()

    from services.screener_tracker import ScreenerTrackerService
    ScreenerTrackerService.migrate_legacy_strategy_weights(db)
    weights = db.query(StrategyWeightRecord).all()
    for w in weights:
        meta = ScreenerTrackerService.CANONICAL_STRATEGIES.get(w.strategy_id, {})
        w.weight = meta.get("default_weight", 60)
        w.is_active = True
        w.fuse_reason = "已重置为基准运行状态"
        w.updated_at = bj_now()
    db.commit()

    from services.screener_tracker import ScreenerTrackerService

    return ScreenerTrackerService.get_strategy_weights_and_config(db)

@router.post("/premarket-briefing/stream")
async def generate_premarket_briefing_stream(
    push_wechat: bool = Query(False, description="生成完成后是否同步推送至微信"),
    db: Session = Depends(get_db),
):
    """Stream on-demand Pre-Market Global Overnight & China/US Policy Briefing tailored to user holdings."""
    from routers.account import get_account_fund_summary

    macro_context = MarketDataService.get_market_macro_context(force_refresh=True)
    positions = db.query(Position).filter(Position.current_volume > 0).all()
    watchlists = db.query(Watchlist).limit(15).all()

    pos_symbols = [p.symbol for p in positions]
    quotes_map = MarketDataService.get_batch_realtime_quotes(pos_symbols) if pos_symbols else {}

    pos_payload = []
    for p in positions:
        stock = db.query(Stock).filter(Stock.symbol == p.symbol).first()
        q = quotes_map.get(p.symbol, {})
        pos_payload.append({
            "symbol": p.symbol,
            "name": q.get("name") or (stock.name if stock else p.symbol),
            "industry": stock.industry if stock else None,
            "cost_price": p.cost_price,
            "current_price": q.get("current_price") or p.cost_price,
            "current_volume": p.current_volume,
            "strategy_tag": p.strategy_tag or "持仓",
        })

    watch_payload = []
    for w in watchlists[:12]:
        stock = db.query(Stock).filter(Stock.symbol == w.symbol).first()
        watch_payload.append({
            "symbol": w.symbol,
            "name": stock.name if stock else w.symbol,
            "category": w.category or "自选股",
            "target_buy_price": w.target_buy_price,
        })

    account_fund_info = get_account_fund_summary(db)
    prompt = MultiLLMEngine.build_premarket_briefing_prompt(
        macro_context=macro_context,
        positions=pos_payload,
        watchlists=watch_payload,
        account_fund_info=account_fund_info,
    )
    regime_info = macro_context.get("macro_regime") or {}

    async def event_generator():
        report_text = ""
        async for chunk in MultiLLMEngine.generate_analysis_stream(
            db,
            prompt,
            system_prompt="你是一位精炼、客观、重纪律的 A 股盘前策略总监，擅长将隔夜美股、汇率美债与中美政策精准传导至用户持仓应对。",
            temperature=0.45,
        ):
            report_text += chunk
            yield chunk

        active_cfg = MultiLLMEngine.get_active_config(db)
        report = AnalysisReport(
            report_type="PREMARKET_BRIEFING",
            provider_model=active_cfg["model"],
            input_summary=f"盘前外盘与政策早报 ({regime_info.get('label', '宏观中性')} {regime_info.get('score', 50)}分, {len(pos_payload)}持仓)",
            content_md=report_text,
            generated_at=bj_now(),
        )
        db.add(report)
        db.commit()

        if push_wechat:
            push_cfg = db.query(PushConfig).first()
            if push_cfg and push_cfg.is_enabled and push_cfg.secret_key:
                try:
                    title = f"🌅 A股盘前早报 | {regime_info.get('label', '宏观中性')} ({bj_now().strftime('%m-%d')})"
                    await send_wechat_notification(
                        title=title,
                        content_md=report_text,
                        channel=push_cfg.channel,
                        secret_key=push_cfg.secret_key,
                    )
                except Exception:
                    pass

    return StreamingResponse(event_generator(), media_type="text/event-stream")
