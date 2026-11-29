"""
Shared State Blackboard (SystemContextHub)
Fast, read-only, DB-first cross-module context hub connecting:
- 4-Account Virtual Paper Books (SHORT_TERM / MID_TERM / LONG_TERM / ETF_DCA)
- Real Positions & Cross-Sleeve Risk Warnings
- Today's Paper-to-Real Mirror Signals
- AI Screener 7-Day Queue & Strategy Dynamic Weights / Fuse Status
- Recent Backtest Snapshots & Analysis Reports (with strict Dual-Track Hygiene for SCREENER)
- Agent Core Memory Bank Count

Zero extra LLM calls and zero mandatory live network calls; every sub-source is guarded
with safe try/except so offline/empty DB runs never fail.
"""
import datetime
import logging
import re
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import desc
from sqlalchemy.orm import Session

from database import (
    AgentMemory,
    AnalysisReport,
    BacktestRunRecord,
    EtfDcaPaperLog,
    EtfDcaPaperPlan,
    Position,
    ScreenerRecommendationRecord,
    Stock,
    StockPaperPosition,
    StockPaperTradeLog,
    StrategyWeightRecord,
    bj_now,
)

logger = logging.getLogger(__name__)


class SystemContextHub:
    """Read-only, DB-first Shared State Blackboard for multi-agent coordination."""

    EQUITY_MODES = ("SHORT_TERM", "MID_TERM", "LONG_TERM")
    ALL_MODES = ("SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA")
    TOOLS_COUNT = 12
    BOARD_LABELS = {
        "SH_MAIN": "上证综指",
        "CHINEXT": "创业板指",
        "STAR50": "科创50",
    }

    @staticmethod
    def _normalize_symbol(raw: Optional[str]) -> Optional[str]:
        if not raw:
            return None
        text = str(raw).strip()
        m = re.search(r"(\d{6})", text)
        if m:
            return m.group(1)
        return text or None

    @staticmethod
    def _clean_excerpt(text: Optional[str], max_len: int = 120) -> str:
        if not text:
            return ""
        cleaned = re.sub(r"```[\s\S]*?```", " ", str(text))
        cleaned = re.sub(r"[#*>`_\-\|]+", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if len(cleaned) > max_len:
            return cleaned[: max_len - 1].rstrip() + "…"
        return cleaned

    @staticmethod
    def _get_today_dates() -> Set[str]:
        dates: Set[str] = {bj_now().strftime("%Y-%m-%d")}
        try:
            from services.market_data import MarketDataService

            latest_td = MarketDataService.get_latest_trading_date()
            if latest_td:
                dates.add(str(latest_td)[:10])
        except Exception:
            pass
        return dates

    @classmethod
    def build_shared_snapshot(
        cls,
        db: Session,
        consumer: str = "COORDINATOR",
        focus_symbol: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Collect structured cross-module facts purely from local DB state (no LLM calls,
        no blocking live quote loops). Safe try/except around every sub-source.
        """
        from services.portfolio_risk import PortfolioRiskService
        from services.screener_tracker import ScreenerTrackerService
        from services.stock_paper_engine import StockPaperEngine

        consumer_u = str(consumer or "COORDINATOR").strip().upper()
        focus_sym = cls._normalize_symbol(focus_symbol)
        now_dt = bj_now()
        updated_at = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        cutoff_7d = (now_dt.date() - datetime.timedelta(days=7)).strftime("%Y-%m-%d")

        # 1. Accounts Summary (4 sleeves)
        accounts_summary: List[Dict[str, Any]] = []
        open_equity_rows: List[StockPaperPosition] = []
        all_etf_plans: List[EtfDcaPaperPlan] = []
        try:
            open_equity_rows = (
                db.query(StockPaperPosition)
                .filter(StockPaperPosition.status == "OPEN")
                .order_by(desc(StockPaperPosition.id))
                .all()
            )
            closed_equity_rows = (
                db.query(StockPaperPosition.account_mode, StockPaperPosition.realized_pnl)
                .filter(StockPaperPosition.status == "CLOSED")
                .all()
            )
            all_etf_plans = db.query(EtfDcaPaperPlan).order_by(desc(EtfDcaPaperPlan.id)).all()

            open_by_mode: Dict[str, List[StockPaperPosition]] = {m: [] for m in cls.EQUITY_MODES}
            for p in open_equity_rows:
                m = StockPaperEngine._normalize_mode(
                    p.account_mode
                    or StockPaperEngine.resolve_account_mode(
                        p.strategy_id or "", p.tier_code or "", p.symbol
                    )
                )
                if m not in cls.EQUITY_MODES:
                    m = "MID_TERM"
                open_by_mode[m].append(p)

            realized_by_mode: Dict[str, float] = {m: 0.0 for m in cls.EQUITY_MODES}
            for row_mode, row_pnl in closed_equity_rows:
                m = StockPaperEngine._normalize_mode(row_mode)
                if m not in cls.EQUITY_MODES:
                    m = "MID_TERM"
                realized_by_mode[m] += float(row_pnl or 0.0)

            for mode in cls.ALL_MODES:
                profile = StockPaperEngine.ACCOUNT_PROFILES[mode]
                try:
                    rt = StockPaperEngine.get_account_runtime_params(db, mode)
                except Exception:
                    rt = dict(profile)
                init_cap = float(rt.get("initial_capital") or profile["initial_capital"])
                max_pos = int(rt.get("max_positions") or profile["max_positions"])

                if mode == "ETF_DCA":
                    active_plans = [pl for pl in all_etf_plans if pl.status == "ACTIVE"]
                    open_cost = round(sum(float(pl.cost_basis or 0.0) for pl in all_etf_plans), 2)
                    total_invested = round(sum(float(pl.total_invested or 0.0) for pl in all_etf_plans), 2)
                    realized = round(sum(float(pl.realized_pnl or 0.0) for pl in all_etf_plans), 2)
                    cash = round(max(0.0, init_cap - open_cost + realized), 2)
                    open_symbols = [
                        {
                            "symbol": pl.symbol,
                            "name": pl.name,
                            "tranches_bought": int(pl.tranches_bought or 0),
                            "base_tranches": int(pl.base_tranches or 20),
                            "avg_cost": float(pl.avg_cost or 0.0),
                            "total_invested": round(float(pl.total_invested or 0.0), 2),
                            "tp_stage": int(pl.tp_stage or 0),
                        }
                        for pl in active_plans
                    ]
                    runtime_brief = {
                        "hard_stop_loss_pct": None,
                        "max_entry_pct": rt.get("max_entry_pct", 55.0),
                        "tp1_pct": rt.get("tp1_pct", 0.18),
                        "tp2_pct": rt.get("tp2_pct", 0.32),
                        "tail_drawdown_pct": rt.get("tail_drawdown_pct", 0.12),
                        "evolution_version": int(rt.get("evolution_version") or 1),
                        "in_cooldown": bool(rt.get("in_cooldown")),
                    }
                    open_cnt = len(active_plans)
                else:
                    mode_open = open_by_mode[mode]
                    open_cost = round(sum(float(p.cost_basis or 0.0) for p in mode_open), 2)
                    total_invested = open_cost
                    realized = round(realized_by_mode[mode], 2)
                    cash = round(max(0.0, init_cap - open_cost + realized), 2)
                    open_symbols = [
                        {
                            "symbol": p.symbol,
                            "name": p.name,
                            "entry_date": p.entry_date,
                            "entry_price": float(p.entry_price or 0.0),
                            "shares": int(p.shares or 0),
                            "stop_loss_price": p.stop_loss_price,
                            "target_price": p.target_price,
                            "bars_held": int(p.bars_held or 0),
                            "max_holding_bars": int(p.max_holding_bars or profile["max_holding_bars"]),
                            "strategy_id": p.strategy_id,
                        }
                        for p in mode_open
                    ]
                    runtime_brief = {
                        "default_stop_loss_pct": rt.get("default_stop_loss_pct", profile.get("default_stop_loss_pct")),
                        "default_take_profit_pct": rt.get("default_take_profit_pct", profile.get("default_take_profit_pct")),
                        "exit_ma_period": int(rt.get("exit_ma_period") or profile.get("exit_ma_period", 20)),
                        "max_holding_bars": int(rt.get("max_holding_bars") or profile.get("max_holding_bars", 45)),
                        "evolution_version": int(rt.get("evolution_version") or 1),
                        "in_cooldown": bool(rt.get("in_cooldown")),
                    }
                    open_cnt = len(mode_open)

                accounts_summary.append(
                    {
                        "account_mode": mode,
                        "label": profile["label"],
                        "open_count": open_cnt,
                        "max_positions": max_pos,
                        "slots_left": max(0, max_pos - open_cnt),
                        "virtual_cash": cash,
                        "total_invested": total_invested,
                        "realized_pnl": realized,
                        "runtime_params": runtime_brief,
                        "open_symbols": open_symbols,
                    }
                )
        except Exception as e:
            logger.debug(f"ContextHub accounts_summary error: {e}")
            if not accounts_summary:
                for mode in cls.ALL_MODES:
                    prof = StockPaperEngine.ACCOUNT_PROFILES[mode]
                    accounts_summary.append(
                        {
                            "account_mode": mode,
                            "label": prof["label"],
                            "open_count": 0,
                            "max_positions": prof["max_positions"],
                            "slots_left": prof["max_positions"],
                            "virtual_cash": prof["initial_capital"],
                            "total_invested": 0.0,
                            "realized_pnl": 0.0,
                            "runtime_params": {},
                            "open_symbols": [],
                        }
                    )

        # 2. Focus Symbol Status (when focus_symbol is provided)
        focus_symbol_status: Optional[Dict[str, Any]] = None
        if focus_sym:
            try:
                real_pos = (
                    db.query(Position)
                    .filter(Position.symbol == focus_sym, Position.current_volume > 0)
                    .first()
                )
                real_status: Dict[str, Any] = (
                    {
                        "held": True,
                        "volume": int(real_pos.current_volume or 0),
                        "cost_price": float(real_pos.cost_price or 0.0),
                        "strategy_tag": real_pos.strategy_tag or "持仓",
                    }
                    if real_pos
                    else {"held": False}
                )

                paper_matches = []
                for p in open_equity_rows:
                    if p.symbol == focus_sym:
                        m = StockPaperEngine._normalize_mode(
                            p.account_mode
                            or StockPaperEngine.resolve_account_mode(
                                p.strategy_id or "", p.tier_code or "", p.symbol
                            )
                        )
                        if m not in cls.EQUITY_MODES:
                            m = "MID_TERM"
                        paper_matches.append(
                            {
                                "account_mode": m,
                                "label": StockPaperEngine.ACCOUNT_PROFILES[m]["label"],
                                "entry_date": p.entry_date,
                                "entry_price": float(p.entry_price or 0.0),
                                "shares": int(p.shares or 0),
                                "stop_loss_price": p.stop_loss_price,
                                "target_price": p.target_price,
                                "strategy_id": p.strategy_id,
                                "bars_held": int(p.bars_held or 0),
                                "max_holding_bars": int(p.max_holding_bars or 0),
                            }
                        )

                dca_matches = [
                    {
                        "plan_id": pl.id,
                        "strategy_id": pl.strategy_id,
                        "status": pl.status,
                        "tranches_bought": int(pl.tranches_bought or 0),
                        "base_tranches": int(pl.base_tranches or 20),
                        "avg_cost": float(pl.avg_cost or 0.0),
                        "current_shares": int(pl.current_shares or 0),
                        "total_invested": round(float(pl.total_invested or 0.0), 2),
                        "tp_stage": int(pl.tp_stage or 0),
                    }
                    for pl in all_etf_plans
                    if pl.symbol == focus_sym and (pl.status == "ACTIVE" or int(pl.current_shares or 0) > 0)
                ]

                rec_matches_raw = (
                    db.query(ScreenerRecommendationRecord)
                    .filter(
                        ScreenerRecommendationRecord.symbol == focus_sym,
                        ScreenerRecommendationRecord.recommend_date >= cutoff_7d,
                    )
                    .order_by(desc(ScreenerRecommendationRecord.id))
                    .limit(3)
                    .all()
                )
                screener_matches = [
                    {
                        "recommend_date": r.recommend_date,
                        "tier_category": r.tier_category,
                        "recommend_price": r.recommend_price,
                        "stop_loss_price": r.stop_loss_price,
                        "target_price": r.target_price,
                        "status": r.status,
                        "core_thesis": (r.core_thesis or "")[:100],
                    }
                    for r in rec_matches_raw
                ]

                focus_symbol_status = {
                    "symbol": focus_sym,
                    "real_position": real_status,
                    "paper_positions": paper_matches,
                    "etf_dca_plans": dca_matches,
                    "recent_screener_picks": screener_matches,
                }
            except Exception as e:
                logger.debug(f"ContextHub focus_symbol_status error: {e}")

        # 3. Cross-Sleeve Warnings (DB-first duplicate symbols + sector concentration)
        cross_sleeve_warnings: List[str] = []
        try:
            holdings: List[Dict[str, Any]] = []
            sym_to_modes: Dict[str, List[str]] = {}
            sym_to_name: Dict[str, str] = {}

            for p in open_equity_rows:
                m = StockPaperEngine._normalize_mode(
                    p.account_mode
                    or StockPaperEngine.resolve_account_mode(
                        p.strategy_id or "", p.tier_code or "", p.symbol
                    )
                )
                if m not in cls.EQUITY_MODES:
                    m = "MID_TERM"
                cb = float(p.cost_basis or 0.0)
                holdings.append({"symbol": p.symbol, "name": p.name or p.symbol, "mode": m, "basis": cb})
                sym_to_name[p.symbol] = p.name or p.symbol
                if m not in sym_to_modes.setdefault(p.symbol, []):
                    sym_to_modes[p.symbol].append(m)

            for pl in all_etf_plans:
                if pl.status != "ACTIVE" and int(pl.current_shares or 0) <= 0:
                    continue
                cb = float(pl.cost_basis or pl.total_invested or 0.0)
                holdings.append({"symbol": pl.symbol, "name": pl.name or pl.symbol, "mode": "ETF_DCA", "basis": cb})
                sym_to_name[pl.symbol] = pl.name or pl.symbol
                if "ETF_DCA" not in sym_to_modes.setdefault(pl.symbol, []):
                    sym_to_modes[pl.symbol].append("ETF_DCA")

            for sym, modes in sym_to_modes.items():
                if len(modes) >= 2:
                    labels = [StockPaperEngine.ACCOUNT_PROFILES[m]["label"] for m in modes if m in StockPaperEngine.ACCOUNT_PROFILES]
                    cross_sleeve_warnings.append(
                        f"跨账本重叠持仓：{sym_to_name.get(sym, sym)}({sym}) 同时持有于 {' + '.join(labels)}，注意控制总暴露"
                    )

            all_syms = list(sym_to_modes.keys())
            stock_ind_map: Dict[str, str] = {}
            if all_syms:
                for s_row in db.query(Stock).filter(Stock.symbol.in_(all_syms)).all():
                    if s_row.industry:
                        stock_ind_map[s_row.symbol] = s_row.industry

            total_basis = sum(max(h["basis"], 0.0) for h in holdings)
            sector_agg: Dict[str, Dict[str, Any]] = {}
            for h in holdings:
                sec = PortfolioRiskService._classify_asset_sector(
                    h["symbol"], h["name"], stock_ind_map.get(h["symbol"], "")
                )
                bucket = sector_agg.setdefault(sec, {"basis": 0.0, "count": 0, "symbols": []})
                bucket["basis"] += max(h["basis"], 0.0)
                bucket["count"] += 1
                if h["symbol"] not in bucket["symbols"]:
                    bucket["symbols"].append(h["symbol"])

            for sec, data in sector_agg.items():
                if sec == "宽基指数ETF" or len(holdings) < 2:
                    continue
                w_pct = (data["basis"] / total_basis * 100.0) if total_basis > 0 else (data["count"] / len(holdings) * 100.0)
                if w_pct >= 40.0 and data["count"] >= 2:
                    cross_sleeve_warnings.append(
                        f"跨账本行业集中预警：【{sec}】合计占比 {w_pct:.1f}% ({data['count']}只: {','.join(data['symbols'][:4])})，警惕同板块共振回撤"
                    )
        except Exception as e:
            logger.debug(f"ContextHub cross_sleeve_warnings error: {e}")

        # 4. Today's Mirror Signals (StockPaperTradeLog + EtfDcaPaperLog)
        today_mirror_signals: List[Dict[str, Any]] = []
        try:
            today_dates = cls._get_today_dates()
            stk_logs = (
                db.query(StockPaperTradeLog)
                .filter(StockPaperTradeLog.trade_date.in_(list(today_dates)))
                .order_by(desc(StockPaperTradeLog.id))
                .limit(20)
                .all()
            )
            for lg in stk_logs:
                m = StockPaperEngine._normalize_mode(lg.account_mode)
                if m not in cls.EQUITY_MODES:
                    m = "MID_TERM"
                today_mirror_signals.append(
                    {
                        "id": f"STK-{lg.id}",
                        "account_mode": m,
                        "account_label": StockPaperEngine.ACCOUNT_PROFILES[m]["label"],
                        "action": lg.action,
                        "symbol": lg.symbol,
                        "name": lg.name,
                        "trade_date": lg.trade_date,
                        "price": lg.price,
                        "shares": lg.shares,
                        "amount": lg.amount,
                        "reason": (lg.reason or "")[:120],
                    }
                )
            etf_logs = (
                db.query(EtfDcaPaperLog)
                .filter(EtfDcaPaperLog.trade_date.in_(list(today_dates)))
                .order_by(desc(EtfDcaPaperLog.id))
                .limit(20)
                .all()
            )
            for lg in etf_logs:
                today_mirror_signals.append(
                    {
                        "id": f"DCA-{lg.id}",
                        "account_mode": "ETF_DCA",
                        "account_label": StockPaperEngine.ACCOUNT_PROFILES["ETF_DCA"]["label"],
                        "action": lg.action,
                        "symbol": lg.symbol,
                        "name": lg.name,
                        "trade_date": lg.trade_date,
                        "price": lg.price,
                        "shares": lg.shares,
                        "amount": lg.amount,
                        "reason": (lg.reason or "")[:120],
                    }
                )
        except Exception as e:
            logger.debug(f"ContextHub today_mirror_signals error: {e}")

        # 5. Screener Recent 7-Day Picks (top 5) & Strategy Weights / Fused List
        screener_and_weights: Dict[str, Any] = {
            "recent_picks": [],
            "active_strategies": [],
            "fused_strategies": [],
            "fused_details": [],
        }
        try:
            recent_recs = (
                db.query(ScreenerRecommendationRecord)
                .filter(ScreenerRecommendationRecord.recommend_date >= cutoff_7d)
                .order_by(desc(ScreenerRecommendationRecord.id))
                .limit(25)
                .all()
            )
            seen_syms: Set[str] = set()
            picks_out: List[Dict[str, Any]] = []
            for r in recent_recs:
                if r.symbol in seen_syms:
                    continue
                seen_syms.add(r.symbol)
                s_meta = ScreenerTrackerService.normalize_strategy_name(r.core_thesis, r.tier_category)
                is_dca = bool(getattr(r, "is_dca_candidate", False))
                resolved_mode = StockPaperEngine.resolve_account_mode(
                    strategy_id=s_meta["strategy_id"],
                    tier_code=r.scope or r.tier_category or "",
                    symbol=r.symbol,
                    is_dca=is_dca,
                )
                picks_out.append(
                    {
                        "symbol": r.symbol,
                        "name": r.name,
                        "recommend_date": r.recommend_date,
                        "tier_category": r.tier_category,
                        "account_mode": resolved_mode,
                        "strategy_id": s_meta["strategy_id"],
                        "recommend_price": r.recommend_price,
                        "stop_loss_price": r.stop_loss_price,
                        "target_price": r.target_price,
                        "status": r.status,
                        "is_dca_candidate": is_dca,
                    }
                )
                if len(picks_out) >= 5:
                    break

            weights_rows = (
                db.query(StrategyWeightRecord)
                .order_by(StrategyWeightRecord.weight.desc(), StrategyWeightRecord.id.asc())
                .all()
            )
            active_list: List[Dict[str, Any]] = []
            fused_names: List[str] = []
            fused_details: List[Dict[str, Any]] = []
            for w in weights_rows:
                w_item = {
                    "strategy_id": w.strategy_id,
                    "strategy_name": w.strategy_name,
                    "tier": w.tier,
                    "weight": int(w.weight or 0),
                    "win_rate": round(float(w.win_rate or 0.0), 1),
                    "total_samples": int(w.total_samples or 0),
                    "is_active": bool(w.is_active),
                    "fuse_reason": w.fuse_reason or "",
                }
                if w.is_active is False:
                    fused_names.append(f"{w.strategy_name}({w.strategy_id})")
                    fused_details.append(w_item)
                else:
                    active_list.append(w_item)

            screener_and_weights = {
                "recent_picks": picks_out,
                "active_strategies": active_list,
                "fused_strategies": fused_names,
                "fused_details": fused_details,
            }
        except Exception as e:
            logger.debug(f"ContextHub screener_and_weights error: {e}")

        # 6. Recent Backtests (top 3)
        recent_backtests: List[Dict[str, Any]] = []
        try:
            bt_rows = (
                db.query(BacktestRunRecord)
                .order_by(desc(BacktestRunRecord.created_at), desc(BacktestRunRecord.id))
                .limit(3)
                .all()
            )
            for bt in bt_rows:
                recent_backtests.append(
                    {
                        "id": bt.id,
                        "strategy_id": bt.strategy_id,
                        "strategy_name": bt.strategy_name,
                        "target_desc": bt.target_desc or bt.symbol or bt.pool_type or "",
                        "total_return_pct": round(float(bt.total_return_pct or 0.0), 2),
                        "max_drawdown_pct": round(float(bt.max_drawdown_pct or 0.0), 2),
                        "sharpe_ratio": round(float(bt.sharpe_ratio or 0.0), 2),
                        "win_rate": round(float(bt.win_rate or 0.0), 1),
                        "created_at": bt.created_at.strftime("%Y-%m-%d %H:%M") if bt.created_at else "",
                    }
                )
        except Exception as e:
            logger.debug(f"ContextHub recent_backtests error: {e}")

        # 7. Recent Reports (latest 3; STRICT DUAL-TRACK HYGIENE for SCREENER)
        recent_reports: List[Dict[str, Any]] = []
        try:
            rpt_query = db.query(AnalysisReport)
            if consumer_u == "SCREENER":
                rpt_query = rpt_query.filter(~AnalysisReport.report_type.ilike("%REVIEW%"))
            rpt_rows = (
                rpt_query.order_by(desc(AnalysisReport.generated_at), desc(AnalysisReport.id))
                .limit(3)
                .all()
            )
            for r in rpt_rows:
                r_type = str(r.report_type or "REPORT")
                if consumer_u == "SCREENER" and "REVIEW" in r_type.upper():
                    continue
                raw_title = (r.input_summary or "").strip()
                title = raw_title[:80] if raw_title else r_type
                recent_reports.append(
                    {
                        "id": r.id,
                        "report_type": r_type,
                        "title": title,
                        "created_at": r.generated_at.strftime("%Y-%m-%d %H:%M") if r.generated_at else "",
                        "excerpt": cls._clean_excerpt(r.content_md, max_len=120),
                    }
                )
        except Exception as e:
            logger.debug(f"ContextHub recent_reports error: {e}")

        # 8. Memory Count
        memory_count = 0
        try:
            memory_count = int(db.query(AgentMemory).count() or 0)
        except Exception as e:
            logger.debug(f"ContextHub memory_count error: {e}")

        # 9. Cycle Phase & Historical Analogs (lazy import, offline-safe)
        cycle_phase: Dict[str, Any] = {
            "available": False,
            "overall_phase": None,
            "overall_phase_label": None,
            "boards": [],
            "divergence": {},
            "top_analogs": [],
            "gearing_overlay": {},
        }
        try:
            from services.cycle_playbook import CyclePlaybookEngine

            c_snap = CyclePlaybookEngine.get_cycle_snapshot(db, force_refresh=False) or {}
            if c_snap:
                raw_boards = c_snap.get("board_states") or {}
                boards_list: List[Dict[str, Any]] = []
                for b_code in ("SH_MAIN", "CHINEXT", "STAR50"):
                    bs = raw_boards.get(b_code) if isinstance(raw_boards, dict) else None
                    if not isinstance(bs, dict):
                        continue
                    boards_list.append(
                        {
                            "board": b_code,
                            "label": bs.get("label") or cls.BOARD_LABELS.get(b_code, b_code),
                            "phase": bs.get("phase") or "RANGE_ROTATION",
                            "phase_label": bs.get("phase_label") or "",
                            "hist_pct_3y": bs.get("hist_pct_3y"),
                            "ma250_diff_pct": bs.get("ma250_diff_pct"),
                            "turnover_state": bs.get("turnover_state") or "NORMAL",
                            "data_ok": bool(bs.get("data_ok", False)),
                        }
                    )

                raw_analogs = c_snap.get("analogs") or {}
                top_analogs: List[Dict[str, Any]] = []
                if isinstance(raw_analogs, dict):
                    for b_code in ("SH_MAIN", "CHINEXT", "STAR50"):
                        items = raw_analogs.get(b_code) or []
                        if isinstance(items, list) and items:
                            a0 = items[0] if isinstance(items[0], dict) else {}
                            lessons = a0.get("lessons") or []
                            first_lesson = lessons[0] if isinstance(lessons, list) and lessons else (str(lessons) if lessons else "")
                            top_analogs.append(
                                {
                                    "board": b_code,
                                    "board_label": cls.BOARD_LABELS.get(b_code, b_code),
                                    "title": a0.get("title") or "",
                                    "node_date": a0.get("node_date") or "",
                                    "similarity": a0.get("similarity"),
                                    "lesson": cls._clean_excerpt(first_lesson, max_len=80),
                                }
                            )
                elif isinstance(raw_analogs, list):
                    seen_b: Set[str] = set()
                    for a0 in raw_analogs:
                        if not isinstance(a0, dict):
                            continue
                        b_code = str(a0.get("board") or "")
                        if b_code in seen_b:
                            continue
                        seen_b.add(b_code)
                        lessons = a0.get("lessons") or []
                        first_lesson = lessons[0] if isinstance(lessons, list) and lessons else (str(lessons) if lessons else "")
                        top_analogs.append(
                            {
                                "board": b_code,
                                "board_label": cls.BOARD_LABELS.get(b_code, b_code),
                                "title": a0.get("title") or "",
                                "node_date": a0.get("node_date") or "",
                                "similarity": a0.get("similarity"),
                                "lesson": cls._clean_excerpt(first_lesson, max_len=80),
                            }
                        )

                raw_ov = c_snap.get("gearing_overlay") or {}
                gearing_clean: Dict[str, Dict[str, Any]] = {}
                if isinstance(raw_ov, dict):
                    for m_key in cls.ALL_MODES:
                        ov = raw_ov.get(m_key)
                        if isinstance(ov, dict):
                            gearing_clean[m_key] = {
                                "position_cap_multiplier": ov.get("position_cap_multiplier"),
                                "allow_new_entries": ov.get("allow_new_entries", True),
                                "trailing_trigger_adj": ov.get("trailing_trigger_adj"),
                                "note": ov.get("note") or "",
                                "screener_hint": ov.get("screener_hint") or "",
                            }

                cycle_phase = {
                    "available": True,
                    "overall_phase": c_snap.get("overall_phase") or "RANGE_ROTATION",
                    "overall_phase_label": c_snap.get("overall_phase_label") or "",
                    "boards": boards_list,
                    "divergence": c_snap.get("divergence") or {},
                    "top_analogs": top_analogs,
                    "gearing_overlay": gearing_clean,
                }
        except Exception as e:
            logger.debug(f"ContextHub cycle_phase skipped: {e}")

        return {
            "consumer": consumer_u,
            "focus_symbol": focus_sym,
            "updated_at": updated_at,
            "accounts_summary": accounts_summary,
            "focus_symbol_status": focus_symbol_status,
            "cross_sleeve_warnings": cross_sleeve_warnings,
            "today_mirror_signals": today_mirror_signals,
            "screener_and_weights": screener_and_weights,
            "recent_backtests": recent_backtests,
            "recent_reports": recent_reports,
            "memory_count": memory_count,
            "cycle_phase": cycle_phase,
        }

    @classmethod
    def _format_account_line(cls, acc: Dict[str, Any], include_holdings: bool = False) -> str:
        mode = acc["account_mode"]
        rt = acc.get("runtime_params") or {}
        if mode == "ETF_DCA":
            rule_str = f"零止损/分位≤{rt.get('max_entry_pct', 55)}% / TP1 +{int(round(float(rt.get('tp1_pct', 0.18))*100))}%"
        else:
            rule_str = f"SL {rt.get('default_stop_loss_pct', -6.0)}%/MA{rt.get('exit_ma_period', 20)}/{rt.get('max_holding_bars', 45)}日"
        base = (
            f"- {acc['label']}[{mode}]: 槽位 {acc['open_count']}/{acc['max_positions']} "
            f"| 虚拟现金 ¥{acc['virtual_cash']:,.0f} | 在投 ¥{acc['total_invested']:,.0f} "
            f"| 已实现 ¥{acc['realized_pnl']:+,.0f} ({rule_str})"
        )
        if include_holdings and acc.get("open_symbols"):
            syms_brief = "、".join(f"{o['name']}({o['symbol']})" for o in acc["open_symbols"][:5])
            base += f" | 在持: {syms_brief}"
        return base

    @classmethod
    def _format_focus_block(cls, focus: Dict[str, Any]) -> str:
        sym = focus["symbol"]
        lines = [f"### 🎯 当前聚焦标的 `{sym}` 全系统状态"]
        rp = focus.get("real_position") or {}
        if rp.get("held"):
            lines.append(
                f"- **实盘持仓**: 已持 {rp['volume']} 股，成本 ¥{rp['cost_price']:.2f}（标签: {rp.get('strategy_tag', '持仓')}）"
            )
        else:
            lines.append("- **实盘持仓**: 当前未持有")

        papers = focus.get("paper_positions") or []
        if papers:
            p_desc = "；".join(
                f"{p['label']}({p['account_mode']}, 入场¥{p['entry_price']:.2f}, 止损¥{p.get('stop_loss_price') or '-'}, 目标¥{p.get('target_price') or '-'}, 已持{p['bars_held']}日)"
                for p in papers
            )
            lines.append(f"- **个股模拟盘在持**: {p_desc}")

        dcas = focus.get("etf_dca_plans") or []
        if dcas:
            d_desc = "；".join(
                f"定投计划#{d['plan_id']}({d['strategy_id']}, 已定投{d['tranches_bought']}/{d['base_tranches']}期, 均价¥{d['avg_cost']:.3f}, 阶段{d['tp_stage']})"
                for d in dcas
            )
            lines.append(f"- **ETF定投模拟盘**: {d_desc}")

        if not papers and not dcas:
            lines.append("- **四账模拟盘**: 当前未在任一模拟账本持仓/定投")

        recs = focus.get("recent_screener_picks") or []
        if recs:
            r0 = recs[0]
            lines.append(
                f"- **近7日选股器推选**: {r0['recommend_date']} [{r0['tier_category']}] 推选价¥{r0['recommend_price']} (状态:{r0['status']}, 止损¥{r0.get('stop_loss_price') or '-'}, 目标¥{r0.get('target_price') or '-'})"
            )
        return "\n".join(lines)

    @classmethod
    def _format_cycle_block(cls, cycle_phase: Optional[Dict[str, Any]], consumer: str = "COORDINATOR") -> str:
        """Compact A-share 3-board cycle phase & historical analog block for all consumers."""
        if not isinstance(cycle_phase, dict) or not cycle_phase.get("available"):
            return ""
        overall_lbl = cycle_phase.get("overall_phase_label") or cycle_phase.get("overall_phase") or "未知"
        boards = cycle_phase.get("boards") or []
        div = cycle_phase.get("divergence") or {}
        analogs = cycle_phase.get("top_analogs") or []
        ov_map = cycle_phase.get("gearing_overlay") or {}

        lines = [f"### 🌀 A股三大板指周期定位 & 历史相似拐点"]
        b_parts: List[str] = []
        for b in boards:
            pct = b.get("hist_pct_3y")
            ma_diff = b.get("ma250_diff_pct")
            pct_s = f"3Y分位{pct:.0f}%" if isinstance(pct, (int, float)) else "分位-"
            ma_s = f"偏MA250 {ma_diff:+.1f}%" if isinstance(ma_diff, (int, float)) else "MA250-"
            vol_s = b.get("turnover_state") or "NORMAL"
            b_parts.append(f"{b['label']}[{b.get('phase_label') or b.get('phase')} | {pct_s}/{ma_s}/量能{vol_s}]")
        lines.append(f"- **综合周期**: {overall_lbl}" + (f" | {' ; '.join(b_parts)}" if b_parts else ""))
        if div.get("note"):
            lines.append(f"- **板指分化**: {div.get('mode', '')} — {div['note']}")

        if consumer == "SCREENER":
            hints = []
            for m_key in cls.ALL_MODES:
                h = (ov_map.get(m_key) or {}).get("screener_hint")
                if h:
                    hints.append(f"{m_key}: {h}")
            if hints:
                lines.append("- **周期选股提示**: " + " | ".join(hints))
            return "\n".join(lines)

        if analogs:
            a_parts = []
            for a in analogs[:3]:
                sim = f"({a['similarity']}%)" if a.get("similarity") is not None else ""
                lesson_s = f" → 经验: {a['lesson']}" if a.get("lesson") else ""
                a_parts.append(f"{a['board_label']}似「{a['title']}」{sim}{lesson_s}")
            lines.append("- **历史相似拐点**: " + "；".join(a_parts))

        ov_notes = []
        for m_key in cls.ALL_MODES:
            ov = ov_map.get(m_key) or {}
            note = ov.get("note")
            if note:
                flag = "暂停开新仓" if ov.get("allow_new_entries") is False else "允许开仓"
                ov_notes.append(f"{m_key}({flag}): {note}")
        if ov_notes:
            lines.append("- **四账周期换挡**: " + " | ".join(ov_notes))

        return "\n".join(lines)

    @classmethod
    def format_blackboard_for_prompt(
        cls,
        db: Session,
        consumer: str = "COORDINATOR",
        focus_symbol: Optional[str] = None,
    ) -> str:
        """
        Format the shared blackboard snapshot into a lean (~300-500 token) consumer-tailored markdown block.
        Supported consumers: COORDINATOR | SINGLE_STOCK | PORTFOLIO | TRADE_REVIEW | SCREENER.
        """
        consumer_u = str(consumer or "COORDINATOR").strip().upper()
        snap = cls.build_shared_snapshot(db, consumer=consumer_u, focus_symbol=focus_symbol)
        accounts = snap.get("accounts_summary") or []
        warnings = snap.get("cross_sleeve_warnings") or []
        mirrors = snap.get("today_mirror_signals") or []
        sw = snap.get("screener_and_weights") or {}
        fused = sw.get("fused_strategies") or []
        active_strats = sw.get("active_strategies") or []
        recent_picks = sw.get("recent_picks") or []
        backtests = snap.get("recent_backtests") or []
        reports = snap.get("recent_reports") or []
        focus = snap.get("focus_symbol_status")
        cycle_block = cls._format_cycle_block(snap.get("cycle_phase"), consumer=consumer_u)

        lines: List[str] = []

        # Strict Dual-Track Hygiene for SCREENER: objective slots + cross-sleeve warnings + strategy weights + objective cycle ONLY
        if consumer_u == "SCREENER":
            if cycle_block:
                lines.append(cycle_block)
            lines.append("#### 1) 四账模拟盘客观槽位与运行时参数")
            for a in accounts:
                lines.append(cls._format_account_line(a, include_holdings=True))

            lines.append("#### 2) 跨账本重叠与行业集中度预警（选股避拥挤参考）")
            if warnings:
                for w in warnings[:5]:
                    lines.append(f"- ⚠️ {w}")
            else:
                lines.append("- 暂无跨账本重复持仓或单一行业过度集中预警")

            lines.append("#### 3) 量化战法动态权重与熔断状态")
            if fused:
                lines.append(f"- 🚨 **已熔断战法（严禁作为主推依据）**: {'、'.join(fused)}")
            else:
                lines.append("- 当前无熔断战法")
            if active_strats:
                top_s = " | ".join(
                    f"{s['strategy_name']}(权重{s['weight']}, 胜率{s['win_rate']}%)"
                    for s in active_strats[:6]
                )
                lines.append(f"- **活跃高权战法**: {top_s}")
            return "\n".join(lines)

        # SINGLE_STOCK: focus_symbol_status front and center
        if consumer_u == "SINGLE_STOCK":
            if focus:
                lines.append(cls._format_focus_block(focus))
            if cycle_block:
                lines.append(cycle_block)
            lines.append("#### 四账模拟盘槽位快照")
            slot_brief = " | ".join(
                f"{a['label']} {a['open_count']}/{a['max_positions']}(余¥{a['virtual_cash']:,.0f})"
                for a in accounts
            )
            lines.append(f"- {slot_brief}")
            if warnings:
                lines.append("- **跨账本风控预警**: " + "；".join(warnings[:3]))
            if fused:
                lines.append(f"- **当前熔断战法**: {'、'.join(fused)}")
            return "\n".join(lines)

        # TRADE_REVIEW: emphasize 4-account paper performance & today_mirror_signals for Real vs Paper discipline
        if consumer_u == "TRADE_REVIEW":
            if cycle_block:
                lines.append(cycle_block)
            lines.append("#### 1) 四账模拟盘纪律绩效对照（实盘 vs 模拟盘标尺）")
            for a in accounts:
                lines.append(cls._format_account_line(a, include_holdings=True))

            lines.append("#### 2) 今日四账模拟盘触发信号（可对照实盘执行纪律）")
            if mirrors:
                for m in mirrors[:6]:
                    lines.append(
                        f"- [{m['account_label']}] {m['action']} {m['name']}({m['symbol']}) ¥{m['price']} × {m['shares']}股 — {m['reason']}"
                    )
            else:
                lines.append("- 今日暂无新增模拟盘调仓镜像信号")

            if warnings:
                lines.append("#### 3) 跨账本风控预警")
                for w in warnings[:4]:
                    lines.append(f"- ⚠️ {w}")
            if fused:
                lines.append(f"- 🚨 **当前已熔断战法**: {'、'.join(fused)}")
            if backtests:
                bt_brief = " | ".join(
                    f"{b['strategy_name']}({b['target_desc']}): 收益{b['total_return_pct']:+.1f}%/回撤{b['max_drawdown_pct']:.1f}%/夏普{b['sharpe_ratio']:.2f}"
                    for b in backtests[:2]
                )
                lines.append(f"- **近期回测参照**: {bt_brief}")
            return "\n".join(lines)

        # COORDINATOR / PORTFOLIO: full concise cross-module snapshot
        if focus:
            lines.append(cls._format_focus_block(focus))
        if cycle_block:
            lines.append(cycle_block)

        lines.append("#### 1) 四账模拟盘实时态势")
        for a in accounts:
            lines.append(cls._format_account_line(a, include_holdings=True))

        lines.append("#### 2) 今日可镜像信号 & 跨账本风控")
        if mirrors:
            for m in mirrors[:5]:
                lines.append(
                    f"- 🪞 [{m['account_label']}] {m['action']} {m['name']}({m['symbol']}) ¥{m['price']}×{m['shares']}股 ({m['reason'][:60]})"
                )
        else:
            lines.append("- 今日模拟盘暂无新增 BUY/SELL 镜像信号")
        if warnings:
            for w in warnings[:4]:
                lines.append(f"- ⚠️ {w}")
        else:
            lines.append("- 跨账本风控正常（无重叠持仓与行业过度集中预警）")

        lines.append("#### 3) 选股器近7日队列 & 战法熔断")
        if recent_picks:
            picks_s = " | ".join(
                f"{p['name']}({p['symbol']}/{p['account_mode']}/{p['status']})"
                for p in recent_picks[:5]
            )
            lines.append(f"- **近7日推选**: {picks_s}")
        else:
            lines.append("- 近7日暂无新增选股器推选记录")
        if fused:
            lines.append(f"- 🚨 **已熔断战法**: {'、'.join(fused)}")
        elif active_strats:
            top_s = "、".join(f"{s['strategy_name']}(权{s['weight']})" for s in active_strats[:4])
            lines.append(f"- **主力活跃战法**: {top_s}")

        if backtests:
            bt_s = " | ".join(
                f"{b['strategy_name']}({b['target_desc']}): {b['total_return_pct']:+.1f}%, 回撤{b['max_drawdown_pct']:.1f}%, 夏普{b['sharpe_ratio']:.2f}"
                for b in backtests[:3]
            )
            lines.append(f"- **近期回测快照**: {bt_s}")

        if reports:
            r_s = " | ".join(
                f"[{r['report_type']} {r['created_at']}] {r['title']}: {r['excerpt'][:60]}"
                for r in reports[:3]
            )
            lines.append(f"- **近期AI研报**: {r_s}")

        lines.append(f"- **核心记忆库**: 当前沉淀 {snap.get('memory_count', 0)} 条交易铁律与习惯记忆")
        return "\n".join(lines)

    @classmethod
    def get_blackboard_api_summary(cls, db: Session) -> Dict[str, Any]:
        """Return clean JSON summary for GET /api/v1/ai/context-hub."""
        snap = cls.build_shared_snapshot(db, consumer="COORDINATOR")
        accounts_brief = [
            {
                "account_mode": a["account_mode"],
                "label": a["label"],
                "open_count": int(a.get("open_count") or 0),
                "max_positions": int(a.get("max_positions") or 0),
                "realized_pnl": round(float(a.get("realized_pnl") or 0.0), 2),
            }
            for a in (snap.get("accounts_summary") or [])
        ]
        sw = snap.get("screener_and_weights") or {}
        warnings = snap.get("cross_sleeve_warnings") or []
        reports = snap.get("recent_reports") or []
        cp = snap.get("cycle_phase") or {}
        cycle_board_phases = [
            {
                "board": b["board"],
                "label": b["label"],
                "phase_label": b.get("phase_label") or "",
                "hist_pct_3y": b.get("hist_pct_3y"),
            }
            for b in (cp.get("boards") or [])
        ]

        return {
            "status": "success",
            "updated_at": snap.get("updated_at") or bj_now().strftime("%Y-%m-%d %H:%M:%S"),
            "tools_count": cls.TOOLS_COUNT,
            "memory_count": int(snap.get("memory_count") or 0),
            "accounts_brief": accounts_brief,
            "today_mirror_count": len(snap.get("today_mirror_signals") or []),
            "cross_sleeve_warning_count": len(warnings),
            "cross_sleeve_warnings": warnings,
            "recent_screener_count": len(sw.get("recent_picks") or []),
            "fused_strategies": list(sw.get("fused_strategies") or []),
            "latest_report_title": reports[0]["title"] if reports else None,
            "cycle_overall_phase": cp.get("overall_phase"),
            "cycle_overall_phase_label": cp.get("overall_phase_label"),
            "cycle_board_phases": cycle_board_phases,
        }
