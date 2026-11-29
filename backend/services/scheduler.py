import logging
import datetime
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from database import SessionLocal, Position, Watchlist, Stock, AnalysisReport, bj_now
from services.market_data import MarketDataService
from services.llm_engine import MultiLLMEngine
from config import settings

logger = logging.getLogger(__name__)

scheduler = AsyncIOScheduler()

async def run_daily_portfolio_analysis():
    """Daily post-market auto-analysis task running at 15:15 on open trading days"""
    if not MarketDataService.is_trading_day():
        logger.info("Skipping daily portfolio analysis: today is a non-trading holiday/weekend.")
        return
    logger.info("Starting daily automated post-market stock analysis task...")
    db = SessionLocal()
    try:
        positions = db.query(Position).filter(Position.current_volume > 0).all()
        watchlists = db.query(Watchlist).all()

        portfolio_payload = []
        for pos in positions:
            stock = db.query(Stock).filter(Stock.symbol == pos.symbol).first()
            name = stock.name if stock else pos.symbol
            indicators = MarketDataService.get_stock_indicators_summary(pos.symbol, name)
            indicators["cost_price"] = pos.cost_price
            indicators["current_volume"] = pos.current_volume
            portfolio_payload.append(indicators)

        watchlist_payload = []
        for w in watchlists:
            stock = db.query(Stock).filter(Stock.symbol == w.symbol).first()
            name = stock.name if stock else w.symbol
            indicators = MarketDataService.get_stock_indicators_summary(w.symbol, name)
            indicators["category"] = w.category
            indicators["target_buy_price"] = w.target_buy_price
            watchlist_payload.append(indicators)

        if not portfolio_payload and not watchlist_payload:
            logger.info("No positions or watchlist stocks found for auto-analysis.")
            return

        macro_context = MarketDataService.get_market_macro_context()
        prompt = MultiLLMEngine.build_portfolio_prompt(portfolio_payload, watchlist_payload, macro_context=macro_context)

        # Collect complete report content
        report_content = ""
        async for chunk in MultiLLMEngine.generate_analysis_stream(db, prompt):
            report_content += chunk

        # Save to Database
        active_cfg = MultiLLMEngine.get_active_config(db)
        report = AnalysisReport(
            report_type="DAILY_PORTFOLIO",
            provider_model=active_cfg["model"],
            input_summary=str(len(portfolio_payload)) + " positions",
            content_md=report_content,
            generated_at=bj_now()
        )
        db.add(report)
        db.commit()
        logger.info(f"Daily analysis report saved successfully. Report ID: {report.id}")

    except Exception as e:
        logger.error(f"Error in daily portfolio analysis scheduler: {e}")
    finally:
        db.close()

async def run_condition_check():
    """Periodic stop-loss / take-profit condition monitor (only active during trading hours)"""
    from services.market_data import MarketDataService
    if not MarketDataService.is_trading_time():
        return

    from database import PositionCondition
    from services.condition_engine import ConditionEngine
    db = SessionLocal()
    try:
        # Fast preliminary check: only proceed if there are active, untriggered conditions
        active_count = db.query(PositionCondition.id).filter(
            PositionCondition.is_active == True,
            PositionCondition.is_triggered == False
        ).count()
        if active_count > 0:
            await ConditionEngine.evaluate_all_conditions(db)
    except Exception as e:
        logger.error(f"Error in condition monitor scheduler: {e}")
    finally:
        db.close()

async def run_premarket_macro_briefing(push_wechat: bool = True):
    """Daily pre-market global overnight & China/US policy briefing running at 08:35 on open trading days"""
    if not MarketDataService.is_trading_day():
        logger.info("Skipping pre-market briefing: today is a non-trading holiday/weekend.")
        return
    logger.info("Starting daily 08:35 pre-market global & policy briefing task...")
    db = SessionLocal()
    try:
        from database import PushConfig
        from services.notifier import send_wechat_notification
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

        report_content = ""
        async for chunk in MultiLLMEngine.generate_analysis_stream(
            db,
            prompt,
            system_prompt="你是一位精炼、客观、重纪律的 A 股盘前策略总监，擅长将隔夜美股、汇率美债与中美政策精准传导至用户持仓应对。",
            temperature=0.45,
        ):
            report_content += chunk

        # Prepend deterministic pre-market risk benchmark table so user sees exact stop/MA20 lines at a glance
        premarket_table = build_deterministic_action_table(
            db=db,
            macro_context=macro_context,
            account_fund_info=account_fund_info,
            mode="PREMARKET",
        )
        if premarket_table:
            report_content = premarket_table + "\n\n---\n\n" + report_content

        active_cfg = MultiLLMEngine.get_active_config(db)
        regime_info = macro_context.get("macro_regime") or {}
        summary_tag = f"盘前外盘与政策早报 ({regime_info.get('label', '宏观中性')} {regime_info.get('score', 50)}分, {len(pos_payload)}持仓)"

        report = AnalysisReport(
            report_type="PREMARKET_BRIEFING",
            provider_model=active_cfg["model"],
            input_summary=summary_tag,
            content_md=report_content,
            generated_at=bj_now(),
        )
        db.add(report)
        db.commit()
        logger.info(f"Pre-market briefing saved successfully. Report ID: {report.id}")

        if push_wechat:
            push_cfg = db.query(PushConfig).first()
            if push_cfg and push_cfg.is_enabled and push_cfg.secret_key:
                try:
                    title = f"🌅 A股盘前早报 | {regime_info.get('label', '宏观中性')} ({bj_now().strftime('%m-%d')})"
                    await send_wechat_notification(
                        title=title,
                        content_md=report_content,
                        channel=push_cfg.channel,
                        secret_key=push_cfg.secret_key,
                    )
                    logger.info("Pre-market briefing pushed to WeChat successfully.")
                except Exception as pe:
                    logger.warning(f"Failed pushing pre-market briefing to WeChat: {pe}")
    except Exception as e:
        logger.error(f"Error in pre-market briefing scheduler: {e}")
    finally:
        db.close()


def build_deterministic_action_table(
    db,
    macro_context: dict,
    account_fund_info: dict,
    mode: str = "LATE_SESSION",
) -> str:
    """
    Generate a deterministic Markdown execution table for held positions & active buy-alerts.
    Used at the top of both 08:35 Pre-Market Briefing and 14:40 Late-Session Golden Window Briefing.
    """
    from database import PositionCondition
    from services.portfolio_risk import PositionSizingCalculator

    regime_info = (macro_context or {}).get("macro_regime") or {}
    m_score = int(regime_info.get("score", 50))
    m_regime = regime_info.get("regime", "NEUTRAL")
    gate = PositionSizingCalculator.get_macro_position_gate(m_score, m_regime)

    total_assets = float((account_fund_info or {}).get("total_assets") or 200000.0)
    avail_cash = float((account_fund_info or {}).get("available_cash") or 0.0)
    raw_pr = str((account_fund_info or {}).get("position_ratio") or "0").replace("%", "").strip()
    try:
        curr_pos_pct = float(raw_pr)
    except Exception:
        curr_pos_pct = 0.0

    positions = db.query(Position).filter(Position.current_volume > 0).all()
    buy_conds = (
        db.query(PositionCondition)
        .filter(
            PositionCondition.is_active == True,
            PositionCondition.is_triggered == False,
            PositionCondition.condition_type.in_(["BUY_PRICE_REACHED", "TARGET_BUY_PRICE"]),
        )
        .all()
    )
    all_syms = list({p.symbol for p in positions} | {c.symbol for c in buy_conds})
    quotes_map = MarketDataService.get_batch_realtime_quotes(all_syms) if all_syms else {}

    title_hdr = (
        f"## ⏰ 14:40 尾盘黄金 20 分钟实战执行清单 ({bj_now().strftime('%Y-%m-%d %H:%M')})"
        if mode == "LATE_SESSION"
        else f"## 📋 今日持仓风控价位速查表 ({bj_now().strftime('%Y-%m-%d')})"
    )
    lines = [
        title_hdr,
        f"> 🧭 **宏观总仓位闸门**：{gate['guidance']} | 当前账户仓位 **{curr_pos_pct:.1f}%** / 可用资金 **¥{avail_cash:,.0f}**",
        "",
    ]

    if positions:
        lines.append("### 💼 在手持仓操作指令")
        lines.append("| 标的 | 现价 / 今日 | 持仓盈亏 | ATR硬止损 / MA20 | 建议执行动作 |")
        lines.append("|---|---|---|---|---|")
        for p in positions:
            stock = db.query(Stock).filter(Stock.symbol == p.symbol).first()
            q = quotes_map.get(p.symbol, {})
            name = q.get("name") or (stock.name if stock else p.symbol)
            ind = MarketDataService.get_stock_indicators_summary(p.symbol, name, db=db, preloaded_quote=q)
            curr_p = float(q.get("current_price") or ind.get("current_price") or p.cost_price or 0.0)
            pct_str = q.get("pct_chg") or ind.get("pct_chg") or "0.00%"
            cost_p = float(p.cost_price or curr_p or 1.0)
            profit_pct = round(((curr_p - cost_p) / cost_p) * 100.0, 2) if cost_p > 0 else 0.0
            atr14 = float(ind.get("atr14") or (curr_p * 0.025))
            ma10 = float(ind.get("ma10") or 0.0)
            ma20 = float(ind.get("ma20") or 0.0)
            atr_sl = round(max(cost_p * 0.93, min(cost_p * 0.975, cost_p - 2.0 * atr14)), 2)

            if curr_p <= atr_sl or profit_pct <= -7.0:
                action = f"🛑 **触及硬止损底线**，建议立即卖出清仓 ({p.current_volume}股)"
            elif ma20 > 0 and curr_p < ma20 * 0.995:
                half_shares = int((p.current_volume / 2) // 100) * 100
                sell_hint = f"减仓 {half_shares}股 或清仓" if half_shares >= 100 else f"清仓 {p.current_volume}股"
                action = f"⚠️ **有效跌破MA20生命线**，建议 14:45~14:57 {sell_hint}"
            elif profit_pct >= 12.0 and ma10 > cost_p:
                action = f"🎯 **浮盈保护**：继续持有，移动止损上移至 MA10 (¥{ma10:.2f})"
            elif profit_pct >= 6.0:
                action = f"🛡️ **盈利抬升**：继续持有，成本保护止损 ¥{cost_p:.2f}"
            else:
                action = f"✅ **形态正常**：继续持有，严守硬止损 ¥{atr_sl:.2f}"

            ma20_txt = f"¥{ma20:.2f}" if ma20 > 0 else "-"
            lines.append(
                f"| **{name}** (`{p.symbol}`) | ¥{curr_p:.2f} ({pct_str}) | **{profit_pct:+.2f}%** | ¥{atr_sl:.2f} / {ma20_txt} | {action} |"
            )
    else:
        lines.append("- 当前空仓（无在手持仓）。")

    if buy_conds and mode == "LATE_SESSION":
        lines.append("")
        lines.append("### 🎯 观察池尾盘买点核验与以损定量测算")
        lines.append("| 标的 | 现价 / 目标买价 | ATR止损位 | 建议买入股数 / 金额 | 尾盘核验结论 |")
        lines.append("|---|---|---|---|---|")
        for c in buy_conds[:10]:
            q = quotes_map.get(c.symbol, {})
            curr_p = float(q.get("current_price") or 0.0)
            target_p = float(c.target_value or 0.0)
            if curr_p <= 0 or target_p <= 0:
                continue
            ind = MarketDataService.get_stock_indicators_summary(c.symbol, c.name, db=db, preloaded_quote=q)
            atr14 = float(ind.get("atr14") or (curr_p * 0.025))
            ma20 = float(ind.get("ma20") or 0.0)
            sizing = PositionSizingCalculator.calculate_order_plan(
                symbol=c.symbol,
                entry_price=curr_p,
                atr14=atr14,
                total_assets=total_assets,
                available_cash=avail_cash,
                current_position_ratio_pct=curr_pos_pct,
                macro_score=m_score,
                macro_regime=m_regime,
                is_etf=bool(ind.get("is_etf")),
            )
            in_zone = curr_p <= target_p * 1.01
            above_ma20 = (ma20 <= 0 or curr_p >= ma20 * 0.99)
            if in_zone and above_ma20 and sizing["suggested_shares"] > 0:
                verdict = "🟢 **尾盘企稳达标**，可 14:45~14:57 分批建仓"
            elif in_zone and not above_ma20:
                verdict = "🚫 **跌破MA20形态走弱**，暂缓建仓防接飞刀"
            elif in_zone and sizing["suggested_shares"] == 0:
                verdict = f"⏸️ 触及买点但{sizing['sizing_note']}"
            else:
                verdict = f"⏳ 未到目标区 (距买点 {((curr_p - target_p)/target_p*100):+.1f}%)"

            lines.append(
                f"| **{c.name}** (`{c.symbol}`) | ¥{curr_p:.2f} / ¥{target_p:.2f} | ¥{sizing['stop_loss_price']:.2f} ({sizing['stop_loss_pct']}%) | "
                f"**{sizing['suggested_shares']}股** (¥{sizing['suggested_amount_rmb']:,.0f}) | {verdict} |"
            )

    return "\n".join(lines)


async def run_late_session_action_briefing(push_wechat: bool = True, force: bool = False) -> dict:
    """
    Phase 3: 14:40 Late-Session Golden 20-Minute Action Briefing.
    Gives users confirmed near-close actions (MA20 breakdown exits + confirmed entries with ATR position sizing)
    20 minutes before 15:00 A-share close, avoiding T+1 intraday whipsaw traps.
    """
    if not force and not MarketDataService.is_trading_day():
        logger.info("Skipping 14:40 late-session briefing: non-trading day.")
        return {"status": "skipped", "reason": "non-trading day"}

    logger.info("Starting 14:40 late-session golden window action briefing...")
    db = SessionLocal()
    try:
        from database import PushConfig
        from services.notifier import send_wechat_notification
        from routers.account import get_account_fund_summary

        macro_context = MarketDataService.get_market_macro_context(force_refresh=True)
        account_fund_info = get_account_fund_summary(db)
        action_table_md = build_deterministic_action_table(
            db=db,
            macro_context=macro_context,
            account_fund_info=account_fund_info,
            mode="LATE_SESSION",
        )

        # Also step all active Track 1 Stock Swing Paper positions at 14:40 and append triggered exits grouped by account_mode
        try:
            from services.stock_paper_engine import StockPaperEngine
            stock_step = StockPaperEngine.step_all_stock_positions(db)
            stock_acts = (stock_step or {}).get("triggered_actions") or []
            if stock_acts:
                mode_headers = [
                    ("SHORT_TERM", "⚡ 短线账本今日触发调仓（可同步实盘）"),
                    ("MID_TERM", "📈 中线账本今日触发调仓（可同步实盘）"),
                    ("LONG_TERM", "🏛️ 长线账本今日触发调仓（可同步实盘）"),
                ]
                grouped_acts = {"SHORT_TERM": [], "MID_TERM": [], "LONG_TERM": []}
                for act in stock_acts:
                    raw_mode = str(act.get("account_mode") or "MID_TERM").strip().upper()
                    if raw_mode not in grouped_acts:
                        raw_mode = "MID_TERM"
                    grouped_acts[raw_mode].append(act)

                stock_lines = []
                for m_key, m_title in mode_headers:
                    m_acts = grouped_acts.get(m_key) or []
                    if not m_acts:
                        continue
                    stock_lines.append("")
                    stock_lines.append(f"### {m_title}")
                    for act in m_acts:
                        sym = act.get("symbol", "")
                        nm = act.get("name") or sym
                        px = float(act.get("price") or act.get("exit_price") or 0.0)
                        sh = int(act.get("shares") or 0)
                        ret_pct = act.get("return_pct")
                        reason = act.get("reason") or act.get("exit_reason") or "触发风控平仓"
                        ret_txt = f" ({float(ret_pct):+.2f}%)" if ret_pct is not None else ""
                        badge = "🔴 模拟卖出" if str(act.get("action", "SELL")).upper() == "SELL" else "🟢 模拟买入"
                        stock_lines.append(
                            f"- **{badge} {nm} (`{sym}`)**: ¥{px:.2f} × **{sh}股**{ret_txt} — {reason}"
                        )
                if stock_lines:
                    action_table_md += "\n" + "\n".join(stock_lines)
        except Exception as stock_paper_err:
            logger.warning(f"14:40 Track 1 stock paper step skipped: {stock_paper_err}")

        # Also step all active ETF DCA Paper-Trading plans at 14:40 and append triggered mirror-trade directives
        try:
            from services.etf_dca_paper import EtfDcaPaperService
            dca_step = await EtfDcaPaperService.evaluate_and_step_all_plans(db, push_wechat=False)
            dca_acts = dca_step.get("triggered_actions") or []
            if dca_acts:
                dca_lines = ["", "### 🛡️ ETF定投账本今日触发调仓（可同步实盘）"]
                for act in dca_acts:
                    badge = "🟢 定投加仓" if act["action"] == "BUY" else "🔴 分批止盈"
                    dca_lines.append(f"- **{badge} {act['name']} (`{act['symbol']}`)**: ¥{act['price']:.3f} × **{act['shares']}股** — {act['reason']}")
                action_table_md += "\n" + "\n".join(dca_lines)
        except Exception as dca_err:
            logger.warning(f"14:40 ETF DCA paper step skipped: {dca_err}")

        # Short AI risk/execution summary (optional, graceful fallback if no LLM key)
        ai_note = ""
        try:
            prompt = (
                f"现在是 A 股 14:40 尾盘黄金 20 分钟决策窗口。请基于以下由量化系统生成的【14:40 尾盘实战执行清单】，"
                f"用 150~250 字给出 3 条简洁犀利的尾盘执行提醒（严禁修改表格中的止损价和建议股数）：\n\n{action_table_md}"
            )
            async for chunk in MultiLLMEngine.generate_analysis_stream(
                db,
                prompt,
                system_prompt="你是严谨的 A 股尾盘执行风控官，只讲重点动作和风险提示。",
                temperature=0.3,
            ):
                ai_note += chunk
        except Exception as llm_err:
            logger.warning(f"Late-session AI note fallback: {llm_err}")

        full_md = action_table_md + (f"\n\n### 🧠 AI 尾盘执行纪律提醒\n{ai_note.strip()}" if ai_note.strip() else "")
        active_cfg = MultiLLMEngine.get_active_config(db)
        regime_info = (macro_context or {}).get("macro_regime") or {}
        report = AnalysisReport(
            report_type="LATE_SESSION_ACTION",
            provider_model=active_cfg["model"],
            input_summary=f"14:40 尾盘实战执行清单 ({regime_info.get('label', '宏观中性')} {regime_info.get('score', 50)}分)",
            content_md=full_md,
            generated_at=bj_now(),
        )
        db.add(report)
        db.commit()

        pushed = False
        if push_wechat:
            push_cfg = db.query(PushConfig).first()
            if push_cfg and push_cfg.is_enabled and push_cfg.secret_key:
                try:
                    title = f"⏰ 14:40 A股尾盘执行清单 | {regime_info.get('label', '宏观中性')} ({bj_now().strftime('%m-%d')})"
                    res = await send_wechat_notification(
                        title=title,
                        content_md=full_md,
                        channel=push_cfg.channel,
                        secret_key=push_cfg.secret_key,
                    )
                    pushed = (res.get("status") == "success")
                except Exception as pe:
                    logger.warning(f"Failed pushing 14:40 briefing: {pe}")

        return {"status": "success", "report_id": report.id, "pushed": pushed, "content_md": full_md}
    except Exception as e:
        logger.error(f"Error in 14:40 late-session briefing: {e}")
        return {"status": "error", "detail": str(e)}
    finally:
        db.close()


async def run_daily_core_universe_sync():
    """Post-market 15:40 incremental K-line sync for Core Universe (CSI300/CSI500 + 30 Core ETFs)."""
    if not MarketDataService.is_trading_day():
        return
    import asyncio
    from services.core_universe import CoreUniverseService
    try:
        res = await asyncio.to_thread(CoreUniverseService.sync_core_universe_klines, None, 150, 6)
        logger.info(f"Daily core universe K-line sync finished: {res}")
    except Exception as e:
        logger.error(f"Error in daily core universe K-line sync: {e}")


def _run_tiered_evolution_check_sync() -> dict:
    """Synchronous worker for 15:50 tiered evolution check (records PROPOSED audit logs ONLY, never auto-applies)."""
    import json
    from database import PaperEvolutionAuditLog, ScreenerStrategyConfig
    from services.screener_tracker import ScreenerTrackerService

    today = bj_now().date()
    weekday = today.weekday()  # 0=Mon .. 4=Fri
    if weekday > 4:
        return {"status": "skipped", "reason": "weekend"}

    due_modes = []
    if weekday == 4:
        due_modes.append("SHORT_TERM")

    next_weekday = today + datetime.timedelta(days=3 if weekday == 4 else 1)
    is_month_end_weekday = next_weekday.month != today.month
    if is_month_end_weekday:
        due_modes.append("MID_TERM")
        if today.month in (3, 6, 9, 12):
            due_modes.append("LONG_TERM")

    if not due_modes:
        return {"status": "skipped", "reason": "no tiered cadence due today"}

    db = SessionLocal()
    recorded = []
    try:
        now_dt = bj_now()
        today_start = now_dt.replace(hour=0, minute=0, second=0, microsecond=0)

        for mode in due_modes:
            try:
                cfg_key = ScreenerTrackerService.MODE_CONFIG_KEYS.get(mode)
                cfg = (
                    db.query(ScreenerStrategyConfig)
                    .filter(ScreenerStrategyConfig.config_key == cfg_key)
                    .first()
                )
                cooldown_until = getattr(cfg, "cooldown_until", None) if cfg else None
                if cooldown_until and cooldown_until > now_dt:
                    logger.info(f"[15:50 Evolution Check] Skipping {mode}: in cooldown until {cooldown_until}")
                    continue

                # Avoid duplicate PROPOSED audit logs on the same day
                existing_today = (
                    db.query(PaperEvolutionAuditLog)
                    .filter(
                        PaperEvolutionAuditLog.account_mode == mode,
                        PaperEvolutionAuditLog.status == "PROPOSED",
                        PaperEvolutionAuditLog.created_at >= today_start,
                    )
                    .first()
                )
                if existing_today:
                    continue

                proposal = ScreenerTrackerService.propose_backtest_gated_evolution(
                    db=db,
                    account_mode=mode,
                    force_offline=False,
                )
                sample_gate = proposal.get("sample_gate") or {}
                if not sample_gate.get("ready", False):
                    logger.info(
                        f"[15:50 Evolution Check] Skipping {mode}: sample gate not ready "
                        f"({sample_gate.get('current', 0)}/{sample_gate.get('required', 0)})"
                    )
                    continue

                audit_row = PaperEvolutionAuditLog(
                    account_mode=mode,
                    version=int(proposal.get("evolution_version") or 1),
                    status="PROPOSED",
                    before_params_json=json.dumps(proposal.get("current_config") or {}, ensure_ascii=False),
                    after_params_json=json.dumps(proposal.get("proposed_config") or {}, ensure_ascii=False),
                    metrics_json=json.dumps(
                        {
                            "sample_gate": sample_gate,
                            "gate_status": proposal.get("gate_status"),
                            "approved_by_gate": proposal.get("approved_by_gate"),
                            "diagnostics": proposal.get("diagnostics"),
                            "backtest_comparison": proposal.get("backtest_comparison"),
                        },
                        ensure_ascii=False,
                    ),
                    summary=f"[定时进化巡检待人工审阅 | {proposal.get('gate_status', 'OFFLINE_SKIPPED')}] {proposal.get('proposed_summary') or ''}"[:500],
                    created_at=bj_now(),
                )
                db.add(audit_row)
                db.commit()
                recorded.append({"account_mode": mode, "audit_log_id": audit_row.id, "gate_status": proposal.get("gate_status")})
                logger.info(f"[15:50 Evolution Check] Recorded PROPOSED audit log #{audit_row.id} for {mode} (never auto-applied).")
            except Exception as mode_err:
                db.rollback()
                logger.warning(f"[15:50 Evolution Check] Mode {mode} failed: {mode_err}")
    finally:
        db.close()

    return {"status": "success", "due_modes": due_modes, "recorded": recorded}


async def _job_tiered_evolution_check():
    """
    Lightweight weekday 15:50 tiered evolution check:
    - Friday -> SHORT_TERM
    - Last trading weekday of month -> MID_TERM
    - Quarter-end trading weekday -> LONG_TERM
    Records PROPOSED PaperEvolutionAuditLog only when sample gate is ready & not in cooldown (NEVER auto-applied).
    """
    if not MarketDataService.is_trading_day():
        return
    import asyncio
    try:
        res = await asyncio.to_thread(_run_tiered_evolution_check_sync)
        logger.info(f"Tiered evolution check finished: {res}")
    except Exception as e:
        logger.error(f"Error in 15:50 tiered evolution check: {e}")


def _run_track_policy_reactions_sync():
    db = SessionLocal()
    try:
        from services.cycle_playbook import CyclePlaybookEngine
        count = CyclePlaybookEngine.track_policy_reactions(db, lookback_days=30)
        return {"status": "success", "tracked": count}
    except Exception as e:
        logger.error(f"track_policy_reactions sync error: {e}")
        return {"status": "error", "error": str(e)}
    finally:
        db.close()


async def _job_track_policy_reactions():
    """Weekday 15:45 post-market policy reaction tracking (T+1/T+5/T+20 across 3 boards)."""
    if not MarketDataService.is_trading_day():
        return
    import asyncio
    try:
        res = await asyncio.to_thread(_run_track_policy_reactions_sync)
        logger.info(f"Policy reactions tracking finished: {res}")
    except Exception as e:
        logger.error(f"Error in 15:45 policy reactions tracking job: {e}")


def _run_auto_archive_inflections_sync():
    db = SessionLocal()
    try:
        from services.cycle_playbook import CyclePlaybookEngine
        count = CyclePlaybookEngine.auto_archive_new_inflections(db)
        return {"status": "success", "archived": count}
    except Exception as e:
        logger.error(f"auto_archive_new_inflections sync error: {e}")
        return {"status": "error", "error": str(e)}
    finally:
        db.close()


async def _job_auto_archive_inflections():
    """Friday 16:05 weekly scan for confirmed new swing extremes to auto-archive into cycle library."""
    if not MarketDataService.is_trading_day():
        return
    import asyncio
    try:
        res = await asyncio.to_thread(_run_auto_archive_inflections_sync)
        logger.info(f"Auto-archive cycle inflections finished: {res}")
    except Exception as e:
        logger.error(f"Error in Friday 16:05 auto-archive inflections job: {e}")


def start_scheduler():
    """Start APScheduler background runner"""
    if not scheduler.running:
        from apscheduler.triggers.combining import OrTrigger
        from apscheduler.triggers.cron import CronTrigger

        # 08:35 Mon-Fri: Pre-market global overnight & China/US policy briefing + deterministic risk table
        scheduler.add_job(
            run_premarket_macro_briefing,
            trigger=CronTrigger(day_of_week="mon-fri", hour=8, minute=35),
            id="daily_premarket_briefing",
            replace_existing=True
        )

        # 14:40 Mon-Fri: Late-session Golden 20-Minute Action Briefing (T+1 friendly confirmed execution)
        scheduler.add_job(
            run_late_session_action_briefing,
            trigger=CronTrigger(day_of_week="mon-fri", hour=14, minute=40),
            id="daily_late_session_briefing",
            replace_existing=True
        )

        scheduler.add_job(
            run_daily_portfolio_analysis,
            trigger=CronTrigger(day_of_week="mon-fri", hour=settings.SCHEDULER_CRON_HOUR, minute=settings.SCHEDULER_CRON_MINUTE),
            id="daily_portfolio_analysis",
            replace_existing=True
        )

        # 15:40 Mon-Fri: Incremental post-market K-line sync for Hybrid Core Universe
        scheduler.add_job(
            run_daily_core_universe_sync,
            trigger=CronTrigger(day_of_week="mon-fri", hour=15, minute=40),
            id="daily_core_universe_sync",
            replace_existing=True
        )

        # 15:45 Mon-Fri: Track T+1/T+5/T+20 policy market reactions across SH_MAIN / CHINEXT / STAR50
        scheduler.add_job(
            _job_track_policy_reactions,
            trigger=CronTrigger(day_of_week="mon-fri", hour=15, minute=45),
            id="daily_cycle_policy_reactions",
            replace_existing=True
        )

        # 15:50 Mon-Fri: Lightweight tiered evolution proposal check (records PROPOSED audit log for human review, never auto-applies)
        scheduler.add_job(
            _job_tiered_evolution_check,
            trigger=CronTrigger(day_of_week="mon-fri", hour=15, minute=50),
            id="tiered_evolution_check",
            replace_existing=True
        )

        # 16:05 Fri: Weekly scan for confirmed new swing extremes to auto-archive into historical cycle library
        scheduler.add_job(
            _job_auto_archive_inflections,
            trigger=CronTrigger(day_of_week="fri", hour=16, minute=5),
            id="weekly_cycle_auto_archive",
            replace_existing=True
        )

        # Strictly schedule condition checks during A-share trading windows (Mon-Fri 09:15-11:30, 13:00-15:00)
        # Outside these trading hours and on weekends, the scheduler does NOT trigger at all.
        trading_hours_trigger = OrTrigger([
            CronTrigger(day_of_week="mon-fri", hour="9", minute="15-59", second="0,30"),
            CronTrigger(day_of_week="mon-fri", hour="10", second="0,30"),
            CronTrigger(day_of_week="mon-fri", hour="11", minute="0-30", second="0,30"),
            CronTrigger(day_of_week="mon-fri", hour="13-14", second="0,30"),
            CronTrigger(day_of_week="mon-fri", hour="15", minute="0", second="0"),
        ])
        scheduler.add_job(
            run_condition_check,
            trigger=trading_hours_trigger,
            id="condition_check_monitor",
            replace_existing=True
        )
        scheduler.start()
        logger.info(f"Scheduler started. Daily analysis scheduled for {settings.SCHEDULER_CRON_HOUR}:{settings.SCHEDULER_CRON_MINUTE} Mon-Fri. Condition monitor runs only during A-share trading hours.")


