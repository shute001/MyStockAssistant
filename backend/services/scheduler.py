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


def start_scheduler():
    """Start APScheduler background runner"""
    if not scheduler.running:
        from apscheduler.triggers.combining import OrTrigger
        from apscheduler.triggers.cron import CronTrigger

        # 08:35 Mon-Fri: Pre-market global overnight & China/US policy briefing + WeChat push
        scheduler.add_job(
            run_premarket_macro_briefing,
            trigger=CronTrigger(day_of_week="mon-fri", hour=8, minute=35),
            id="daily_premarket_briefing",
            replace_existing=True
        )

        scheduler.add_job(
            run_daily_portfolio_analysis,
            trigger=CronTrigger(day_of_week="mon-fri", hour=settings.SCHEDULER_CRON_HOUR, minute=settings.SCHEDULER_CRON_MINUTE),
            id="daily_portfolio_analysis",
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


