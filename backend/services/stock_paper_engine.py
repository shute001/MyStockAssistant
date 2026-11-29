"""
Multi-Sleeve 4-Account Virtual Paper-Trading Engine & Unified Paper Center Service (Option C).
Maintains 4 isolated strategy sleeves:
- SHORT_TERM (⚡ 短线账本, ¥100k, max 3 slots, MA10, 10d time-stop, SL<=5.5%, RISK_OFF<=20% auto-pause)
- MID_TERM   (📈 中线账本, ¥200k, max 4 slots, MA20, 45d swing, SL<=7.5%, RISK_OFF<=30%)
- LONG_TERM  (🏛️ 长线账本, ¥200k, max 5 slots, MA60 -3%, 250d review, SL<=12%, counter-cyclical RISK_OFF<=80%)
- ETF_DCA    (🛡️ 定投账本, ¥120k, max 4 plans, zero hard SL, pyramid add-ons, 3-stage TP, XIRR)

Features realistic A-share transaction friction (0.10% slippage, 0.025% bilateral commission min ¥5,
0.05% sell-only stamp duty / 0% ETF, board-lot rounding 200 STAR / 100 others, strict T+1),
live DB-driven evolved parameter loading (`get_account_runtime_params`), cross-sleeve risk audit,
today's mirroring signals, and 7-day screener routing queue.
"""
import copy
import datetime
import json
import logging
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import desc, or_
from sqlalchemy.orm import Session

from database import (
    EtfDcaPaperLog,
    EtfDcaPaperPlan,
    ScreenerRecommendationRecord,
    ScreenerStrategyConfig,
    Stock,
    StockPaperPosition,
    StockPaperTradeLog,
    TradeRecord,
    bj_now,
)
from services.etf_dca_paper import EtfDcaPaperService
from services.market_data import MarketDataService
from services.portfolio_risk import PortfolioRiskService

logger = logging.getLogger(__name__)


class StockPaperEngine:
    """Multi-Sleeve 4-Account Virtual Paper-Trading Engine & Unified Paper Center Service."""

    EQUITY_MODES: Tuple[str, ...] = ("SHORT_TERM", "MID_TERM", "LONG_TERM")
    ALL_MODES: Tuple[str, ...] = ("SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA")

    ACCOUNT_PROFILES: Dict[str, Dict[str, Any]] = {
        "SHORT_TERM": {
            "label": "⚡ 短线账本",
            "config_key": "ACCOUNT_SHORT",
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
            "min_sample_required": 15,
            "cadence_label": "周度进化",
            "exit_rule_summary": "SL≤5.5% · 破MA10 · 10日时间止损",
            "macro_gate_summary": "熊市休眠(≤20%) / 中性60% / 进攻85%",
        },
        "MID_TERM": {
            "label": "📈 中线账本",
            "config_key": "ACCOUNT_MID",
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
            "min_sample_required": 10,
            "cadence_label": "月度进化",
            "exit_rule_summary": "SL≤7.5% · 破MA20 · 45日波段",
            "macro_gate_summary": "防御30% / 中性70% / 进攻85%",
        },
        "LONG_TERM": {
            "label": "🏛️ 长线账本",
            "config_key": "ACCOUNT_LONG",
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
            "min_sample_required": 6,
            "cadence_label": "季度体检",
            "exit_rule_summary": "宽止损12% · 破MA60(-3%) · 250日复检",
            "macro_gate_summary": "逆周期防御80% / 中性75% / 进攻60%",
        },
        "ETF_DCA": {
            "label": "🛡️ 定投账本",
            "config_key": "ACCOUNT_DCA",
            "initial_capital": 120000.0,
            "max_positions": 4,
            "hard_stop_loss_pct": None,
            "max_entry_pct": 55.0,
            "tp1_pct": 0.18,
            "tp2_pct": 0.32,
            "tail_drawdown_pct": 0.12,
            "min_sample_required": 0,
            "cadence_label": "半年回测PK",
            "exit_rule_summary": "永久零止损 · 金字塔加码 · 三档分批止盈",
            "macro_gate_summary": "3年历史百分位≤55%分批吸筹",
        },
    }

    INITIAL_VIRTUAL_CAPITAL: float = 500000.0  # Sum of SHORT_TERM(100k) + MID_TERM(200k) + LONG_TERM(200k)
    MAX_POSITIONS: int = 12                    # Sum of 3 + 4 + 5
    COMMISSION_RATE: float = 0.00025
    MIN_COMMISSION: float = 5.0
    STAMP_DUTY_RATE: float = 0.0005
    SLIPPAGE_RATE: float = 0.0010

    ETF_DCA_STRATEGIES: Set[str] = {
        "ETF_WEEKLY_INFLECTION_DCA",
        "ETF_VALUE_PYRAMID_DCA",
        "ETF_MA250_VALUE_DCA",
    }

    SHORT_TERM_STRATEGIES: Set[str] = {
        "LEADER_DIVERGENCE_DIP",
        "SEPA_PIVOT_BREAKOUT",
        "SHORT_DIVERGENCE",
        "BREAKTHROUGH_VCP",
    }

    MID_TERM_STRATEGIES: Set[str] = {
        "MULTI_TF_TREND_PULLBACK",
        "MA_TREND_PULLBACK",
        "MID_MA20_TREND",
        "MID_TERM_KDJ21_WEEKLY_MA5",
        "WEEKLY_MA5_KDJ21",
        "WEEKLY_MA5_KDJ",
        "TREND_SURFING_MOMENTUM",
        "WEEKLY_VOLUME_PULLBACK_MA20",
    }

    LONG_TERM_STRATEGIES: Set[str] = {
        "HIGH_DIVIDEND_DEFENSE",
        "DIVIDEND_VALUE",
        "ETF_MOMENTUM_GRID",
        "ETF_GRID_DYNAMIC",
        "ETF_GRID",
    }

    @staticmethod
    def _is_etf_symbol(symbol: str) -> bool:
        return str(symbol or "").startswith(("51", "159", "56", "58", "15", "16", "501"))

    @staticmethod
    def _min_lot_shares(symbol: str) -> int:
        return 200 if str(symbol or "").startswith(("688", "689")) else 100

    @classmethod
    def _normalize_mode(cls, account_mode: Optional[str], default: str = "MID_TERM") -> str:
        m = str(account_mode or "").strip().upper()
        if m in cls.ACCOUNT_PROFILES:
            return m
        if m in ("SHORT", "ACCOUNT_SHORT"):
            return "SHORT_TERM"
        if m in ("MID", "ACCOUNT_MID"):
            return "MID_TERM"
        if m in ("LONG", "LONG_TERM_ETF", "ACCOUNT_LONG"):
            return "LONG_TERM"
        if m in ("DCA", "ACCOUNT_DCA"):
            return "ETF_DCA"
        return default

    @classmethod
    def _mode_filter_clause(cls, model_cls, mode: str):
        if mode == "MID_TERM":
            return or_(model_cls.account_mode == "MID_TERM", model_cls.account_mode.is_(None))
        return model_cls.account_mode == mode

    @classmethod
    def resolve_account_mode(
        cls,
        strategy_id: str = "",
        tier_code: str = "",
        symbol: str = "",
        is_dca: bool = False,
    ) -> str:
        """Deterministically route a strategy/pick into SHORT_TERM | MID_TERM | LONG_TERM | ETF_DCA."""
        if is_dca:
            return "ETF_DCA"

        s_id = str(strategy_id or "").strip().upper()
        t_raw = str(tier_code or "").strip()
        t_code = t_raw.upper()

        if s_id in cls.ETF_DCA_STRATEGIES or s_id.endswith("_DCA") or t_code == "ETF_DCA":
            return "ETF_DCA"
        if s_id in cls.SHORT_TERM_STRATEGIES:
            return "SHORT_TERM"
        if s_id in cls.LONG_TERM_STRATEGIES:
            return "LONG_TERM"
        if s_id in cls.MID_TERM_STRATEGIES:
            return "MID_TERM"

        if "DCA" in t_code or "定投" in t_raw:
            return "ETF_DCA"
        if "SHORT" in t_code or "短线" in t_raw:
            return "SHORT_TERM"
        if "LONG" in t_code or "长线" in t_raw or "红利" in t_raw or "防御" in t_raw:
            return "LONG_TERM"
        if "MID" in t_code or "中线" in t_raw or "波段" in t_raw:
            return "MID_TERM"

        return "MID_TERM"

    @classmethod
    def _is_dca_pick(cls, pick: Dict[str, Any]) -> bool:
        if pick.get("is_dca_candidate") is True:
            return True
        strategy_id = str(pick.get("strategy_id") or "").strip().upper()
        if strategy_id in cls.ETF_DCA_STRATEGIES or strategy_id.endswith("_DCA"):
            return True
        sym = MarketDataService.format_symbol(str(pick.get("symbol") or ""))
        cand = pick.get("candidate") or {}
        is_etf = bool(pick.get("is_etf")) or bool(cand.get("is_etf")) or cls._is_etf_symbol(sym)
        if is_etf and pick.get("stop_loss_price") is None and "定投" in str(pick.get("core_thesis") or ""):
            return True
        if is_etf and pick.get("stop_loss_price") is None and strategy_id not in cls.LONG_TERM_STRATEGIES:
            return True
        if is_etf and "定投" in str(pick.get("core_thesis") or ""):
            return True
        return False

    @classmethod
    def get_account_runtime_params(cls, db: Session, account_mode: str) -> Dict[str, Any]:
        """
        Merge ACCOUNT_PROFILES[mode] with live ScreenerStrategyConfig.params_json from DB
        so evolved parameters immediately take effect in execution and risk sizing.
        """
        mode = cls._normalize_mode(account_mode)
        params = copy.deepcopy(cls.ACCOUNT_PROFILES[mode])
        params["account_mode"] = mode

        cfg_key = params["config_key"]
        row = (
            db.query(ScreenerStrategyConfig)
            .filter(ScreenerStrategyConfig.config_key == cfg_key)
            .first()
        )
        if row is not None:
            # First pull synced scalar columns (non-DCA only for stop_loss)
            if mode != "ETF_DCA":
                if row.default_stop_loss_pct is not None:
                    params["default_stop_loss_pct"] = float(row.default_stop_loss_pct)
                if row.default_take_profit_pct is not None:
                    params["default_take_profit_pct"] = float(row.default_take_profit_pct)
            if row.min_amount_wan is not None:
                params["min_amount_wan"] = float(row.min_amount_wan)
            if row.min_etf_amount_wan is not None:
                params["min_etf_amount_wan"] = float(row.min_etf_amount_wan)
            if row.short_momentum_low is not None:
                params["short_momentum_low"] = float(row.short_momentum_low)
            if row.short_momentum_high is not None:
                params["short_momentum_high"] = float(row.short_momentum_high)
            if row.require_weekly_ma20 is not None:
                params["require_weekly_ma20"] = bool(row.require_weekly_ma20)

            # Then overlay structured params_json (takes highest precedence)
            if row.params_json:
                try:
                    parsed = json.loads(row.params_json)
                    if isinstance(parsed, dict):
                        for k, v in parsed.items():
                            if k == "macro_caps" and isinstance(v, dict) and isinstance(params.get("macro_caps"), dict):
                                merged_caps = dict(params["macro_caps"])
                                merged_caps.update({str(mk).upper(): float(mv) for mk, mv in v.items()})
                                params["macro_caps"] = merged_caps
                            elif v is not None or k == "hard_stop_loss_pct":
                                params[k] = v
                except Exception as e:
                    logger.warning(f"Failed parsing params_json for {cfg_key}: {e}")

            params["evolution_version"] = int(row.evolution_version or 1)
            params["last_evolution_summary"] = row.last_evolution_summary
            params["cooldown_until"] = row.cooldown_until.strftime("%Y-%m-%d %H:%M:%S") if row.cooldown_until else None
            params["in_cooldown"] = bool(row.cooldown_until and row.cooldown_until > bj_now())
        else:
            params["evolution_version"] = 1
            params["last_evolution_summary"] = None
            params["cooldown_until"] = None
            params["in_cooldown"] = False

        # Hard invariant for ETF_DCA: zero hard stop-loss
        if mode == "ETF_DCA":
            params["hard_stop_loss_pct"] = None
            params.pop("default_stop_loss_pct", None)
        else:
            # Ensure hard_sl_cap and default_stop_loss_pct remain consistent if hard_stop_loss_pct was evolved
            if "hard_stop_loss_pct" in params and params["hard_stop_loss_pct"] is not None:
                try:
                    hsl = abs(float(params["hard_stop_loss_pct"]))
                    if hsl > 1.0:
                        hsl = hsl / 100.0
                    params["hard_sl_cap"] = round(hsl, 4)
                except Exception:
                    pass

        # Cycle gearing overlay (conservative, reversible, offline-safe)
        try:
            from services.cycle_playbook import CyclePlaybookEngine

            c_snap = CyclePlaybookEngine.get_cycle_snapshot(db, force_refresh=False) or {}
            overall_phase = str(c_snap.get("overall_phase") or "").strip()
            overall_phase_label = str(c_snap.get("overall_phase_label") or "").strip()
            if overall_phase:
                overlay_map = CyclePlaybookEngine.get_gearing_overlay(overall_phase) or {}
                ov = overlay_map.get(mode) if isinstance(overlay_map, dict) else None
                if isinstance(ov, dict):
                    cap_mult = ov.get("position_cap_multiplier")
                    if cap_mult is not None and isinstance(params.get("macro_caps"), dict):
                        mult_f = float(cap_mult)
                        params["macro_caps"] = {
                            str(mk).upper(): round(max(0.0, min(100.0, float(mv) * mult_f)), 1)
                            for mk, mv in params["macro_caps"].items()
                        }
                    tt_adj = ov.get("trailing_trigger_adj")
                    if tt_adj is not None and mode != "ETF_DCA" and params.get("trailing_trigger_pct") is not None:
                        params["trailing_trigger_pct"] = round(
                            max(0.03, float(params["trailing_trigger_pct"]) + float(tt_adj)),
                            4,
                        )
                    params["cycle_allow_new_entries"] = bool(ov.get("allow_new_entries", True))
                    params["cycle_phase"] = overall_phase
                    params["cycle_phase_label"] = overall_phase_label
                    params["cycle_overlay_note"] = str(ov.get("note") or "")
        except Exception as cyc_err:
            logger.debug(f"Cycle gearing overlay skipped for {mode}: {cyc_err}")

        # Re-assert ETF_DCA zero-stop-loss invariant unconditionally
        if mode == "ETF_DCA":
            params["hard_stop_loss_pct"] = None
            params.pop("default_stop_loss_pct", None)

        return params

    @classmethod
    def get_virtual_cash(cls, db: Session, account_mode: Optional[str] = None) -> float:
        """
        Compute virtual cash for a single sleeve (SHORT_TERM / MID_TERM / LONG_TERM / ETF_DCA),
        or aggregated across all 3 equity sleeves when account_mode is None.
        """
        if account_mode is None:
            return round(sum(cls.get_virtual_cash(db, m) for m in cls.EQUITY_MODES), 2)

        mode = cls._normalize_mode(account_mode)
        init_cap = float(cls.ACCOUNT_PROFILES[mode]["initial_capital"])

        if mode == "ETF_DCA":
            plans = db.query(EtfDcaPaperPlan).all()
            open_cost_sum = sum(float(p.cost_basis or 0.0) for p in plans)
            realized_sum = sum(float(p.realized_pnl or 0.0) for p in plans)
            return round(max(0.0, init_cap - open_cost_sum + realized_sum), 2)

        mode_clause = cls._mode_filter_clause(StockPaperPosition, mode)
        open_positions = (
            db.query(StockPaperPosition)
            .filter(StockPaperPosition.status == "OPEN", mode_clause)
            .all()
        )
        closed_positions = (
            db.query(StockPaperPosition)
            .filter(StockPaperPosition.status == "CLOSED", mode_clause)
            .all()
        )
        open_cost_sum = sum(float(p.cost_basis or 0.0) for p in open_positions)
        closed_pnl_sum = sum(float(p.realized_pnl or 0.0) for p in closed_positions)
        return round(max(0.0, init_cap - open_cost_sum + closed_pnl_sum), 2)

    @classmethod
    def _size_equity_order(
        cls,
        symbol: str,
        exec_price: float,
        atr14: float,
        runtime_params: Dict[str, Any],
        virtual_equity: float,
        virtual_cash: float,
        headroom_pct: float,
        custom_stop_price: Optional[float] = None,
        custom_target_price: Optional[float] = None,
        is_etf: bool = False,
        allow_min_lot_fallback: bool = False,
    ) -> Tuple[int, float, float]:
        """
        Compute sleeve-specific (shares, stop_loss_price, target_price) strictly from
        the sleeve's own virtual_equity, virtual_cash, risk_per_trade_pct, hard_sl_cap, and macro headroom.
        Never uses real-account order_sizing_plan.suggested_shares.
        """
        precision = 3 if is_etf else 2
        min_lot = cls._min_lot_shares(symbol)

        default_sl_ratio = abs(float(runtime_params.get("default_stop_loss_pct") or -6.0)) / 100.0
        hard_sl_cap = float(runtime_params.get("hard_sl_cap") or default_sl_ratio)
        if hard_sl_cap > 1.0:
            hard_sl_cap = hard_sl_cap / 100.0
        hard_sl_cap = max(0.025, min(0.25, hard_sl_cap))

        min_allowed_sl = round(exec_price * (1.0 - hard_sl_cap), precision)
        max_allowed_sl = round(exec_price * 0.975, precision)

        if custom_stop_price is not None and 0 < float(custom_stop_price) < exec_price:
            stop_loss_p = max(min_allowed_sl, min(max_allowed_sl, round(float(custom_stop_price), precision)))
        elif atr14 and atr14 > 0:
            atr_sl = round(exec_price - 2.0 * float(atr14), precision)
            stop_loss_p = max(min_allowed_sl, min(max_allowed_sl, atr_sl))
        else:
            sl_ratio = min(default_sl_ratio, hard_sl_cap)
            stop_loss_p = round(exec_price * (1.0 - sl_ratio), precision)

        default_tp_ratio = abs(float(runtime_params.get("default_take_profit_pct") or 18.0)) / 100.0
        if custom_target_price is not None and float(custom_target_price) > exec_price:
            target_p = round(float(custom_target_price), precision)
        else:
            target_p = round(exec_price * (1.0 + default_tp_ratio), precision)

        risk_pct = float(runtime_params.get("risk_per_trade_pct") or 0.012)
        if risk_pct > 0.2:
            risk_pct = risk_pct / 100.0
        max_single_pct = float(runtime_params.get("max_single_pos_pct") or 0.30)
        if max_single_pct > 1.0:
            max_single_pct = max_single_pct / 100.0

        risk_budget_rmb = virtual_equity * risk_pct
        risk_per_share = max(exec_price - stop_loss_p, exec_price * 0.025)
        risk_implied_budget = (risk_budget_rmb / risk_per_share) * exec_price
        single_cap_rmb = virtual_equity * max_single_pct
        macro_headroom_rmb = virtual_equity * (max(0.0, headroom_pct) / 100.0)
        affordable_cash = max(0.0, virtual_cash - cls.MIN_COMMISSION)

        allowed_budget = min(risk_implied_budget, single_cap_rmb, macro_headroom_rmb, affordable_cash)
        shares = int((allowed_budget / (exec_price * (1.0 + cls.COMMISSION_RATE))) // 100) * 100

        if shares < min_lot and allow_min_lot_fallback:
            fallback_cap = min(single_cap_rmb, macro_headroom_rmb, affordable_cash)
            if fallback_cap >= exec_price * min_lot * (1.0 + cls.COMMISSION_RATE):
                shares = min_lot

        if shares < min_lot:
            return 0, stop_loss_p, target_p

        return shares, stop_loss_p, target_p

    @classmethod
    def auto_open_from_screener_picks(
        cls,
        db: Session,
        picks: List[Dict[str, Any]],
        macro_regime: str = "NEUTRAL",
    ) -> List[Dict[str, Any]]:
        """
        Route AI screener structured picks into their respective equity sleeve
        (SHORT_TERM / MID_TERM / LONG_TERM), skipping ETF_DCA candidates (which belong to Track 2 DCA queue).
        Enforces per-sleeve max_positions, virtual_cash, macro_caps (incl. SHORT_TERM RISK_OFF pause),
        per-sleeve (account_mode, symbol) dedup, and sleeve-isolated risk-budget sizing.
        """
        if not picks:
            return []

        today_str = MarketDataService.get_latest_trading_date()
        regime_u = str(macro_regime or "NEUTRAL").upper()

        # Preload per-sleeve state
        sleeve_state: Dict[str, Dict[str, Any]] = {}
        for mode in cls.EQUITY_MODES:
            runtime = cls.get_account_runtime_params(db, mode)
            mode_clause = cls._mode_filter_clause(StockPaperPosition, mode)
            open_pos = (
                db.query(StockPaperPosition)
                .filter(StockPaperPosition.status == "OPEN", mode_clause)
                .all()
            )
            open_syms = {p.symbol for p in open_pos}
            open_cost = sum(float(p.cost_basis or 0.0) for p in open_pos)
            cash = cls.get_virtual_cash(db, mode)
            init_cap = float(runtime.get("initial_capital") or cls.ACCOUNT_PROFILES[mode]["initial_capital"])
            equity = max(cash + open_cost, init_cap * 0.25)
            pos_ratio_pct = round((open_cost / max(equity, 1.0)) * 100.0, 2)
            max_pos = int(runtime.get("max_positions") or cls.ACCOUNT_PROFILES[mode]["max_positions"])
            sleeve_state[mode] = {
                "runtime": runtime,
                "open_syms": open_syms,
                "open_cost": open_cost,
                "cash": cash,
                "equity": equity,
                "pos_ratio_pct": pos_ratio_pct,
                "slots_left": max(0, max_pos - len(open_pos)),
            }

        opened: List[Dict[str, Any]] = []
        skipped_reasons: List[Dict[str, Any]] = []
        cls.last_auto_open_skips = skipped_reasons

        for pick in picks:
            if not isinstance(pick, dict):
                continue

            sym = MarketDataService.format_symbol(str(pick.get("symbol") or ""))
            if not sym:
                continue

            is_dca = cls._is_dca_pick(pick)
            tier_code = str(pick.get("tier_code") or pick.get("scope_tag") or "").strip().upper()
            strategy_id = str(pick.get("strategy_id") or "").strip().upper()

            account_mode = cls.resolve_account_mode(
                strategy_id=strategy_id,
                tier_code=tier_code,
                symbol=sym,
                is_dca=is_dca,
            )
            if account_mode == "ETF_DCA" or account_mode not in cls.EQUITY_MODES:
                continue

            st = sleeve_state[account_mode]
            runtime = st["runtime"]
            if runtime.get("cycle_allow_new_entries") is False:
                phase_lbl = runtime.get("cycle_phase_label") or runtime.get("cycle_phase") or ""
                ov_note = runtime.get("cycle_overlay_note") or ""
                skip_reason = f"周期换挡暂停开新仓({phase_lbl}): {ov_note}".strip(": ")
                skipped_reasons.append({
                    "account_mode": account_mode,
                    "symbol": sym,
                    "reason": skip_reason,
                })
                logger.info(f"[Multi-Sleeve Paper] Skip {account_mode} {sym}: {skip_reason}")
                continue
            if st["slots_left"] <= 0 or st["cash"] < 500.0:
                continue
            if sym in st["open_syms"]:
                continue

            macro_caps = runtime.get("macro_caps") or cls.ACCOUNT_PROFILES[account_mode]["macro_caps"]
            cap_pct = float(macro_caps.get(regime_u, macro_caps.get("NEUTRAL", 70.0)))
            if bool(runtime.get("auto_pause_in_risk_off")) and regime_u == "RISK_OFF" and st["pos_ratio_pct"] >= cap_pct:
                continue
            headroom_pct = max(0.0, cap_pct - st["pos_ratio_pct"])
            if headroom_pct <= 1.0:
                continue

            cand = pick.get("candidate") or {}
            is_etf = bool(pick.get("is_etf")) or bool(cand.get("is_etf")) or cls._is_etf_symbol(sym)
            precision = 3 if is_etf else 2

            raw_price = float(
                pick.get("recommend_price")
                or pick.get("entry_price")
                or pick.get("current_price")
                or cand.get("current_price")
                or 0.0
            )
            if raw_price <= 0:
                q = MarketDataService.get_realtime_quote(sym)
                raw_price = float(q.get("current_price") or 0.0)
            if raw_price <= 0:
                continue

            exec_price = round(raw_price * (1.0 + cls.SLIPPAGE_RATE), precision)
            min_lot = cls._min_lot_shares(sym)
            if st["cash"] < exec_price * min_lot + cls.MIN_COMMISSION:
                continue

            raw_sl = pick.get("stop_loss_price")
            custom_sl = float(raw_sl) if (raw_sl is not None and 0 < float(raw_sl) < exec_price) else None
            raw_tp = pick.get("target_price")
            custom_tp = float(raw_tp) if (raw_tp is not None and float(raw_tp) > exec_price) else None
            atr14 = float(pick.get("atr14") or cand.get("atr14") or 0.0)

            shares, stop_loss_p, target_p = cls._size_equity_order(
                symbol=sym,
                exec_price=exec_price,
                atr14=atr14,
                runtime_params=runtime,
                virtual_equity=st["equity"],
                virtual_cash=st["cash"],
                headroom_pct=headroom_pct,
                custom_stop_price=custom_sl,
                custom_target_price=custom_tp,
                is_etf=is_etf,
                allow_min_lot_fallback=False,
            )
            if shares < min_lot:
                continue

            gross = round(shares * exec_price, 2)
            fee = max(round(gross * cls.COMMISSION_RATE, 2), cls.MIN_COMMISSION)
            cost_basis = round(gross + fee, 2)
            if cost_basis > st["cash"]:
                shares = int((st["cash"] - cls.MIN_COMMISSION) / (exec_price * (1.0 + cls.COMMISSION_RATE)) // 100) * 100
                if shares < min_lot:
                    continue
                gross = round(shares * exec_price, 2)
                fee = max(round(gross * cls.COMMISSION_RATE, 2), cls.MIN_COMMISSION)
                cost_basis = round(gross + fee, 2)

            eff_strategy_id = strategy_id or (
                "SEPA_PIVOT_BREAKOUT" if account_mode == "SHORT_TERM"
                else ("HIGH_DIVIDEND_DEFENSE" if account_mode == "LONG_TERM" else "MULTI_TF_TREND_PULLBACK")
            )
            eff_tier = tier_code or account_mode
            name = str(pick.get("name") or cand.get("name") or MarketDataService.get_stock_name(sym) or sym)

            exit_ma_period = int(runtime.get("exit_ma_period") or cls.ACCOUNT_PROFILES[account_mode]["exit_ma_period"])
            max_holding_bars = int(runtime.get("max_holding_bars") or cls.ACCOUNT_PROFILES[account_mode]["max_holding_bars"])
            trailing_trigger_pct = float(
                runtime.get("trailing_trigger_pct")
                if runtime.get("trailing_trigger_pct") is not None
                else cls.ACCOUNT_PROFILES[account_mode]["trailing_trigger_pct"]
            )
            trailing_drawdown_pct = float(
                runtime.get("trailing_drawdown_pct")
                if runtime.get("trailing_drawdown_pct") is not None
                else cls.ACCOUNT_PROFILES[account_mode]["trailing_drawdown_pct"]
            )

            pos = StockPaperPosition(
                account_mode=account_mode,
                symbol=sym,
                name=name,
                strategy_id=eff_strategy_id,
                tier_code=eff_tier,
                macro_regime=regime_u,
                entry_date=today_str,
                entry_price=exec_price,
                shares=shares,
                cost_basis=cost_basis,
                stop_loss_price=round(stop_loss_p, precision),
                target_price=round(target_p, precision),
                trailing_high=exec_price,
                trailing_trigger_pct=trailing_trigger_pct,
                trailing_drawdown_pct=trailing_drawdown_pct,
                exit_ma_period=exit_ma_period,
                max_holding_bars=max_holding_bars,
                bars_held=0,
                status="OPEN",
                realized_pnl=0.0,
                return_pct=0.0,
                mfe_pct=0.0,
                mae_pct=0.0,
                sl_swept=None,
                created_at=bj_now(),
                updated_at=bj_now(),
            )
            db.add(pos)
            db.flush()

            label = cls.ACCOUNT_PROFILES[account_mode]["label"]
            reason_txt = (
                f"{label}自动建仓 [{eff_strategy_id} | {regime_u}] "
                f"止损¥{pos.stop_loss_price:.2f} / 目标¥{pos.target_price:.2f} / MA{exit_ma_period}"
            )
            log = StockPaperTradeLog(
                position_id=pos.id,
                account_mode=account_mode,
                symbol=sym,
                name=name,
                action="BUY",
                trade_date=today_str,
                price=exec_price,
                shares=shares,
                amount=gross,
                fee=fee,
                strategy_id=eff_strategy_id,
                macro_regime=regime_u,
                return_pct=None,
                net_profit=None,
                reason=reason_txt[:300],
                created_at=bj_now(),
            )
            db.add(log)

            st["cash"] = round(max(0.0, st["cash"] - cost_basis), 2)
            st["open_cost"] += cost_basis
            st["pos_ratio_pct"] = round((st["open_cost"] / max(st["equity"], 1.0)) * 100.0, 2)
            st["open_syms"].add(sym)
            st["slots_left"] -= 1

            opened.append({
                "position_id": pos.id,
                "account_mode": account_mode,
                "account_label": label,
                "symbol": sym,
                "name": name,
                "strategy_id": eff_strategy_id,
                "tier_code": eff_tier,
                "macro_regime": regime_u,
                "entry_date": today_str,
                "entry_price": exec_price,
                "shares": shares,
                "cost_basis": cost_basis,
                "stop_loss_price": pos.stop_loss_price,
                "target_price": pos.target_price,
                "exit_ma_period": exit_ma_period,
                "max_holding_bars": max_holding_bars,
            })

        if opened:
            try:
                db.commit()
                logger.info(f"[Multi-Sleeve Paper] Auto-opened {len(opened)} virtual positions.")
            except Exception as e:
                db.rollback()
                logger.error(f"[Multi-Sleeve Paper] Commit failed while opening positions: {e}")
                return []

        return opened

    @classmethod
    def manual_open_position(
        cls,
        db: Session,
        symbol: str,
        name: Optional[str],
        account_mode: str,
        strategy_id: Optional[str] = None,
        stop_loss_price: Optional[float] = None,
        target_price: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Open a simulated position directly into SHORT_TERM / MID_TERM / LONG_TERM,
        respecting that sleeve's available virtual cash, slot limit, dedup, and live runtime params.
        """
        mode = cls._normalize_mode(account_mode, default="")
        if mode not in cls.EQUITY_MODES:
            raise ValueError(f"不支持的个股账本模式: {account_mode}（仅支持 SHORT_TERM / MID_TERM / LONG_TERM）")

        sym = MarketDataService.format_symbol(str(symbol or ""))
        if not sym:
            raise ValueError("请输入有效的股票或ETF代码")

        runtime = cls.get_account_runtime_params(db, mode)
        profile = cls.ACCOUNT_PROFILES[mode]
        label = profile["label"]

        mode_clause = cls._mode_filter_clause(StockPaperPosition, mode)
        open_positions = (
            db.query(StockPaperPosition)
            .filter(StockPaperPosition.status == "OPEN", mode_clause)
            .all()
        )
        max_positions = int(runtime.get("max_positions") or profile["max_positions"])
        if any(p.symbol == sym for p in open_positions):
            raise ValueError(f"{sym} 已在 {label} 持仓中，请勿重复建仓")
        if len(open_positions) >= max_positions:
            raise ValueError(f"{label} 持仓槽位已满 ({len(open_positions)}/{max_positions})，请先平仓腾出槽位")

        virtual_cash = cls.get_virtual_cash(db, mode)
        open_cost = sum(float(p.cost_basis or 0.0) for p in open_positions)
        init_cap = float(runtime.get("initial_capital") or profile["initial_capital"])
        virtual_equity = max(virtual_cash + open_cost, init_cap * 0.25)

        q = MarketDataService.get_realtime_quote(sym)
        raw_price = float(q.get("current_price") or 0.0)
        if raw_price <= 0:
            df = MarketDataService.get_stock_kline(sym, days=15, db=db, preloaded_quote=q, allow_mock=False)
            if df is not None and not df.empty:
                raw_price = float(df.iloc[-1]["close"] or 0.0)
        if raw_price <= 0:
            raise ValueError(f"无法获取 {sym} 的有效实时行情，请稍后重试")

        is_etf = cls._is_etf_symbol(sym)
        precision = 3 if is_etf else 2
        exec_price = round(raw_price * (1.0 + cls.SLIPPAGE_RATE), precision)
        min_lot = cls._min_lot_shares(sym)
        if virtual_cash < exec_price * min_lot + cls.MIN_COMMISSION:
            raise ValueError(
                f"{label} 可用现金不足（当前 ¥{virtual_cash:,.2f}，买入1手({min_lot}股)需约 ¥{exec_price * min_lot + cls.MIN_COMMISSION:,.2f}）"
            )

        shares, stop_loss_p, target_p = cls._size_equity_order(
            symbol=sym,
            exec_price=exec_price,
            atr14=0.0,
            runtime_params=runtime,
            virtual_equity=virtual_equity,
            virtual_cash=virtual_cash,
            headroom_pct=100.0,
            custom_stop_price=stop_loss_price,
            custom_target_price=target_price,
            is_etf=is_etf,
            allow_min_lot_fallback=True,
        )
        if shares < min_lot:
            raise ValueError(f"{label} 资金或风控上限不足以买入1手({min_lot}股)")

        gross = round(shares * exec_price, 2)
        fee = max(round(gross * cls.COMMISSION_RATE, 2), cls.MIN_COMMISSION)
        cost_basis = round(gross + fee, 2)
        if cost_basis > virtual_cash:
            shares = int((virtual_cash - cls.MIN_COMMISSION) / (exec_price * (1.0 + cls.COMMISSION_RATE)) // 100) * 100
            if shares < min_lot:
                raise ValueError(f"{label} 可用现金不足以支付含手续费成本")
            gross = round(shares * exec_price, 2)
            fee = max(round(gross * cls.COMMISSION_RATE, 2), cls.MIN_COMMISSION)
            cost_basis = round(gross + fee, 2)

        resolved_name = name or q.get("name") or MarketDataService.get_stock_name(sym) or sym
        eff_strategy_id = (
            str(strategy_id).strip().upper()
            if strategy_id
            else (
                "SEPA_PIVOT_BREAKOUT" if mode == "SHORT_TERM"
                else ("HIGH_DIVIDEND_DEFENSE" if mode == "LONG_TERM" else "MULTI_TF_TREND_PULLBACK")
            )
        )
        today_str = MarketDataService.get_latest_trading_date()
        exit_ma_period = int(runtime.get("exit_ma_period") or profile["exit_ma_period"])
        max_holding_bars = int(runtime.get("max_holding_bars") or profile["max_holding_bars"])
        trailing_trigger_pct = float(
            runtime.get("trailing_trigger_pct")
            if runtime.get("trailing_trigger_pct") is not None
            else profile["trailing_trigger_pct"]
        )
        trailing_drawdown_pct = float(
            runtime.get("trailing_drawdown_pct")
            if runtime.get("trailing_drawdown_pct") is not None
            else profile["trailing_drawdown_pct"]
        )

        pos = StockPaperPosition(
            account_mode=mode,
            symbol=sym,
            name=resolved_name,
            strategy_id=eff_strategy_id,
            tier_code=mode,
            macro_regime="NEUTRAL",
            entry_date=today_str,
            entry_price=exec_price,
            shares=shares,
            cost_basis=cost_basis,
            stop_loss_price=round(stop_loss_p, precision),
            target_price=round(target_p, precision),
            trailing_high=exec_price,
            trailing_trigger_pct=trailing_trigger_pct,
            trailing_drawdown_pct=trailing_drawdown_pct,
            exit_ma_period=exit_ma_period,
            max_holding_bars=max_holding_bars,
            bars_held=0,
            status="OPEN",
            realized_pnl=0.0,
            return_pct=0.0,
            mfe_pct=0.0,
            mae_pct=0.0,
            sl_swept=None,
            created_at=bj_now(),
            updated_at=bj_now(),
        )
        db.add(pos)
        db.flush()

        reason_txt = (
            f"{label}手动入账 [{eff_strategy_id}] 止损¥{pos.stop_loss_price:.2f} / "
            f"目标¥{pos.target_price:.2f} / MA{exit_ma_period}"
        )
        log = StockPaperTradeLog(
            position_id=pos.id,
            account_mode=mode,
            symbol=sym,
            name=resolved_name,
            action="BUY",
            trade_date=today_str,
            price=exec_price,
            shares=shares,
            amount=gross,
            fee=fee,
            strategy_id=eff_strategy_id,
            macro_regime="NEUTRAL",
            return_pct=None,
            net_profit=None,
            reason=reason_txt[:300],
            created_at=bj_now(),
        )
        db.add(log)
        db.commit()
        db.refresh(pos)

        return {
            "status": "success",
            "position_id": pos.id,
            "account_mode": mode,
            "account_label": label,
            "symbol": sym,
            "name": resolved_name,
            "strategy_id": eff_strategy_id,
            "entry_date": today_str,
            "entry_price": exec_price,
            "shares": shares,
            "cost_basis": cost_basis,
            "stop_loss_price": pos.stop_loss_price,
            "target_price": pos.target_price,
            "exit_ma_period": exit_ma_period,
            "max_holding_bars": max_holding_bars,
            "message": f"已在 {label} 模拟建仓 {resolved_name}({sym}) {shares}股 @ ¥{exec_price}",
        }

    @classmethod
    def _close_position_internal(
        cls,
        db: Session,
        pos: StockPaperPosition,
        market_price: float,
        exit_date: str,
        exit_reason: str,
    ) -> Dict[str, Any]:
        """Execute simulated sell with realistic slippage, commission, and stamp duty."""
        mode = cls._normalize_mode(
            pos.account_mode or cls.resolve_account_mode(pos.strategy_id or "", pos.tier_code or "", pos.symbol)
        )
        if not pos.account_mode:
            pos.account_mode = mode
        label = cls.ACCOUNT_PROFILES[mode]["label"]

        is_etf = cls._is_etf_symbol(pos.symbol)
        precision = 3 if is_etf else 2
        exec_sell_p = max(round(float(market_price) * (1.0 - cls.SLIPPAGE_RATE), precision), 0.01)
        shares = int(pos.shares or 0)
        gross = round(exec_sell_p * shares, 2)
        comm = max(round(gross * cls.COMMISSION_RATE, 2), cls.MIN_COMMISSION)
        stamp = 0.0 if is_etf else round(gross * cls.STAMP_DUTY_RATE, 2)
        total_fee = round(comm + stamp, 2)
        net_proceeds = round(gross - total_fee, 2)

        cost_basis = float(pos.cost_basis or (pos.entry_price * shares))
        realized_pnl = round(net_proceeds - cost_basis, 2)
        return_pct = round((realized_pnl / max(cost_basis, 1e-6)) * 100.0, 2)

        pos.status = "CLOSED"
        pos.exit_date = exit_date
        pos.exit_price = exec_sell_p
        pos.exit_reason = exit_reason[:300]
        pos.realized_pnl = realized_pnl
        pos.return_pct = return_pct
        pos.updated_at = bj_now()

        log = StockPaperTradeLog(
            position_id=pos.id,
            account_mode=mode,
            symbol=pos.symbol,
            name=pos.name,
            action="SELL",
            trade_date=exit_date,
            price=exec_sell_p,
            shares=shares,
            amount=gross,
            fee=total_fee,
            strategy_id=pos.strategy_id,
            macro_regime=pos.macro_regime or "NEUTRAL",
            return_pct=return_pct,
            net_profit=realized_pnl,
            reason=exit_reason[:300],
            created_at=bj_now(),
        )
        db.add(log)

        return {
            "action": "SELL",
            "account_mode": mode,
            "account_label": label,
            "position_id": pos.id,
            "symbol": pos.symbol,
            "name": pos.name,
            "price": exec_sell_p,
            "shares": shares,
            "fee": total_fee,
            "return_pct": return_pct,
            "net_profit": realized_pnl,
            "reason": exit_reason,
        }

    @classmethod
    def step_all_stock_positions(cls, db: Session) -> Dict[str, Any]:
        """
        Evaluate all OPEN equity StockPaperPositions across SHORT_TERM / MID_TERM / LONG_TERM:
        - Enforces strict A-share T+1 (entry_date < today_str), updates trailing_high, mfe_pct, mae_pct, bars_held.
        - Uses each position's own account_mode, exit_ma_period, trailing_trigger_pct, trailing_drawdown_pct,
          max_holding_bars, and ma_break_tol (0.970 for LONG_TERM, 0.992 otherwise).
        - Exit priority:
          (a) Hard stop-loss (curr_p <= stop_loss_price)
          (b) Trailing stop (peak_profit >= trailing_trigger_pct and curr_p <= trailing_high * (1 - trailing_drawdown_pct))
          (c) MA breakdown (curr_p < ma_val * ma_break_tol when bars_held >= 2)
          (d) Target profit hit (curr_p >= target_price)
          (e) Max holding bars expiry (bars_held >= max_holding_bars)
        - Checks recently stopped-out positions (sl_swept is None) for 10-bar rebound > entry_price.
        """
        open_positions = db.query(StockPaperPosition).filter(StockPaperPosition.status == "OPEN").all()
        sl_check_positions = (
            db.query(StockPaperPosition)
            .filter(
                StockPaperPosition.status == "CLOSED",
                StockPaperPosition.sl_swept.is_(None),
            )
            .all()
        )
        sl_check_positions = [p for p in sl_check_positions if "止损" in str(p.exit_reason or "")]

        all_syms = list({p.symbol for p in open_positions} | {p.symbol for p in sl_check_positions})
        if not all_syms:
            return {"status": "success", "evaluated": 0, "triggered_actions": []}

        quotes_map = MarketDataService.get_batch_realtime_quotes(all_syms)
        today_str = MarketDataService.get_latest_trading_date()
        runtime_cache: Dict[str, Dict[str, Any]] = {
            m: cls.get_account_runtime_params(db, m) for m in cls.EQUITY_MODES
        }
        kline_cache: Dict[str, Any] = {}
        triggered_actions: List[Dict[str, Any]] = []

        def _get_kline(sym: str):
            if sym not in kline_cache:
                try:
                    kline_cache[sym] = MarketDataService.get_stock_kline(
                        sym,
                        days=300,
                        db=db,
                        preloaded_quote=quotes_map.get(sym),
                        allow_mock=False,
                    )
                except Exception as e:
                    logger.debug(f"StockPaperEngine kline fetch failed for {sym}: {e}")
                    kline_cache[sym] = None
            return kline_cache[sym]

        for pos in open_positions:
            q = quotes_map.get(pos.symbol, {})
            df = _get_kline(pos.symbol)
            has_df = df is not None and not df.empty and "close" in df.columns
            if has_df:
                df = df.drop_duplicates(subset=["date"], keep="last").sort_values("date").reset_index(drop=True)

            curr_p = float(q.get("current_price") or (df.iloc[-1]["close"] if has_df else 0.0) or 0.0)
            if curr_p <= 0:
                continue

            mode = cls._normalize_mode(
                pos.account_mode or cls.resolve_account_mode(pos.strategy_id or "", pos.tier_code or "", pos.symbol)
            )
            if not pos.account_mode:
                pos.account_mode = mode
            profile = cls.ACCOUNT_PROFILES[mode]
            rt = runtime_cache.get(mode, profile)

            entry_p = max(float(pos.entry_price or 0.0), 1e-6)
            is_etf = cls._is_etf_symbol(pos.symbol)
            precision = 3 if is_etf else 2
            exit_ma_period = int(pos.exit_ma_period or rt.get("exit_ma_period") or profile["exit_ma_period"])
            max_holding_bars = int(pos.max_holding_bars or rt.get("max_holding_bars") or profile["max_holding_bars"])
            ma_break_tol = float(rt.get("ma_break_tol") or (0.970 if mode == "LONG_TERM" else 0.992))
            trailing_trigger = float(
                pos.trailing_trigger_pct
                if pos.trailing_trigger_pct is not None
                else (rt.get("trailing_trigger_pct") if rt.get("trailing_trigger_pct") is not None else profile["trailing_trigger_pct"])
            )
            trailing_drawdown = float(
                pos.trailing_drawdown_pct
                if pos.trailing_drawdown_pct is not None
                else (rt.get("trailing_drawdown_pct") if rt.get("trailing_drawdown_pct") is not None else profile["trailing_drawdown_pct"])
            )
            if trailing_trigger > 1.0:
                trailing_trigger /= 100.0
            if trailing_drawdown > 1.0:
                trailing_drawdown /= 100.0

            ma_val = 0.0
            if has_df and "date" in df.columns:
                post_bars = df[df["date"].astype(str) > str(pos.entry_date)]
                bars_held = len(post_bars)
                if str(pos.entry_date) < today_str and bars_held == 0:
                    bars_held = max(int(pos.bars_held or 0), 1)

                post_max_high = float(post_bars["high"].max()) if (not post_bars.empty and "high" in post_bars.columns) else curr_p
                post_min_low = float(post_bars["low"].min()) if (not post_bars.empty and "low" in post_bars.columns) else curr_p
                peak_high = max(float(pos.trailing_high or entry_p), entry_p, curr_p, post_max_high)
                trough_low = min(entry_p, curr_p, post_min_low)

                ma_col = f"ma{exit_ma_period}"
                if ma_col in df.columns and df.iloc[-1].get(ma_col) is not None:
                    try:
                        val = float(df.iloc[-1][ma_col])
                        if val > 0 and val == val:  # non-NaN
                            ma_val = val
                    except Exception:
                        ma_val = 0.0
                if ma_val <= 0 and len(df) >= exit_ma_period:
                    ma_val = float(df["close"].astype(float).tail(exit_ma_period).mean())
            else:
                bars_held = int(pos.bars_held or 0)
                if str(pos.entry_date) < today_str:
                    bars_held = max(bars_held + 1, 1)
                peak_high = max(float(pos.trailing_high or entry_p), entry_p, curr_p)
                trough_low = min(entry_p, curr_p)

            mfe_pct = round(((peak_high - entry_p) / entry_p) * 100.0, 2)
            mae_pct = round(((trough_low - entry_p) / entry_p) * 100.0, 2)

            pos.trailing_high = round(peak_high, precision)
            pos.mfe_pct = max(float(pos.mfe_pct or 0.0), mfe_pct)
            pos.mae_pct = min(float(pos.mae_pct or 0.0), mae_pct)
            pos.bars_held = bars_held

            # Strict A-share T+1 rule: only exit strictly after entry_date
            exit_reason: Optional[str] = None
            if str(pos.entry_date) < today_str:
                peak_profit_pct = ((peak_high - entry_p) / entry_p) * 100.0
                # (a) Hard stop-loss
                if pos.stop_loss_price and curr_p <= float(pos.stop_loss_price):
                    exit_reason = f"触及硬止损位 ¥{float(pos.stop_loss_price):.2f} 纪律止损"
                # (b) Trailing stop
                elif peak_profit_pct >= (trailing_trigger * 100.0) and curr_p <= peak_high * (1.0 - trailing_drawdown):
                    exit_reason = (
                        f"移动止盈触发 (峰值浮盈+{peak_profit_pct:.1f}%, "
                        f"自高点¥{peak_high:.2f}回撤≥{trailing_drawdown * 100.0:.1f}%)"
                    )
                # (c) MA breakdown (bars_held >= 2)
                elif ma_val > 0 and bars_held >= 2 and curr_p < ma_val * ma_break_tol:
                    exit_reason = (
                        f"跌破MA{exit_ma_period}趋势线 "
                        f"(现价¥{curr_p:.2f} < MA{exit_ma_period}¥{ma_val:.2f}×{ma_break_tol:.3f})"
                    )
                # (d) Target profit hit
                elif pos.target_price and curr_p >= float(pos.target_price):
                    exit_reason = f"达成目标止盈位 ¥{float(pos.target_price):.2f} 落袋止盈"
                # (e) Max holding bars expiry
                elif bars_held >= max_holding_bars:
                    exit_reason = f"达到最大持仓周期 ({max_holding_bars}交易日) 到期平仓"

            if exit_reason:
                act = cls._close_position_internal(db, pos, curr_p, today_str, exit_reason)
                triggered_actions.append(act)
            else:
                pos.return_pct = round(((curr_p - entry_p) / entry_p) * 100.0, 2)
                pos.updated_at = bj_now()

        # Evaluate post-stop-loss sweep (whether price rebounded > entry_price within 10 bars after SL)
        for spos in sl_check_positions:
            if not spos.exit_date:
                continue
            df = _get_kline(spos.symbol)
            if df is None or df.empty or "date" not in df.columns:
                continue
            df = df.drop_duplicates(subset=["date"], keep="last").sort_values("date").reset_index(drop=True)
            after_sl = df[df["date"].astype(str) > str(spos.exit_date)].head(10)
            if after_sl.empty:
                continue
            high_col = "high" if "high" in after_sl.columns else "close"
            max_rebound = float(after_sl[high_col].astype(float).max())
            if max_rebound > float(spos.entry_price or 0.0):
                spos.sl_swept = True
                spos.updated_at = bj_now()
            elif len(after_sl) >= 10:
                spos.sl_swept = False
                spos.updated_at = bj_now()

        try:
            db.commit()
        except Exception as e:
            db.rollback()
            logger.error(f"[Multi-Sleeve Paper] Commit failed in step_all_stock_positions: {e}")

        return {
            "status": "success",
            "evaluated": len(open_positions),
            "triggered_actions": triggered_actions,
        }

    @classmethod
    def manual_close_position(cls, db: Session, pos_id: int) -> Dict[str, Any]:
        """Simulate immediate manual close of an OPEN StockPaperPosition at live quote."""
        pos = db.query(StockPaperPosition).filter(StockPaperPosition.id == pos_id).first()
        if not pos:
            raise ValueError(f"未找到编号为 {pos_id} 的模拟持仓")
        if pos.status != "OPEN":
            raise ValueError(f"{pos.name}({pos.symbol}) 当前状态为 {pos.status}，无法重复平仓")

        q = MarketDataService.get_realtime_quote(pos.symbol)
        curr_p = float(q.get("current_price") or 0.0)
        if curr_p <= 0:
            df = MarketDataService.get_stock_kline(pos.symbol, days=15, db=db, preloaded_quote=q, allow_mock=False)
            if df is not None and not df.empty:
                curr_p = float(df.iloc[-1]["close"] or 0.0)
        if curr_p <= 0:
            curr_p = float(pos.entry_price)

        today_str = MarketDataService.get_latest_trading_date()
        act = cls._close_position_internal(db, pos, curr_p, today_str, "用户手动模拟平仓")
        db.commit()
        return {
            "status": "success",
            "position_id": pos.id,
            "account_mode": act["account_mode"],
            "account_label": act["account_label"],
            "symbol": pos.symbol,
            "name": pos.name,
            "exit_price": act["price"],
            "realized_pnl": act["net_profit"],
            "return_pct": act["return_pct"],
            "fee": act["fee"],
            "message": f"已模拟平仓 {pos.name}({pos.symbol})，成交价 ¥{act['price']}，净盈亏 ¥{act['net_profit']:+.2f} ({act['return_pct']:+.2f}%)",
        }

    @classmethod
    def reset_stock_book(cls, db: Session, account_mode: Optional[str] = None) -> Dict[str, Any]:
        """
        Reset virtual equity book(s):
        - If account_mode is specified (SHORT_TERM / MID_TERM / LONG_TERM), resets ONLY that sleeve.
        - If account_mode is None, resets all 3 equity sleeves.
        """
        if account_mode:
            mode = cls._normalize_mode(account_mode, default="")
            if mode not in cls.EQUITY_MODES:
                raise ValueError(f"不支持重置的账本模式: {account_mode}（仅支持 SHORT_TERM / MID_TERM / LONG_TERM）")
            profile = cls.ACCOUNT_PROFILES[mode]
            mode_pos_clause = cls._mode_filter_clause(StockPaperPosition, mode)
            pos_ids = [r[0] for r in db.query(StockPaperPosition.id).filter(mode_pos_clause).all()]

            log_clauses = [cls._mode_filter_clause(StockPaperTradeLog, mode)]
            if pos_ids:
                log_clauses.append(StockPaperTradeLog.position_id.in_(pos_ids))
            deleted_logs = db.query(StockPaperTradeLog).filter(or_(*log_clauses)).delete(synchronize_session=False)
            deleted_positions = db.query(StockPaperPosition).filter(mode_pos_clause).delete(synchronize_session=False)
            db.commit()
            return {
                "status": "success",
                "account_mode": mode,
                "deleted_positions": deleted_positions,
                "deleted_logs": deleted_logs,
                "initial_capital": profile["initial_capital"],
                "message": f"已重置 {profile['label']}，恢复初始虚拟本金 ¥{profile['initial_capital']:,.0f}",
            }

        deleted_logs = db.query(StockPaperTradeLog).delete()
        deleted_positions = db.query(StockPaperPosition).delete()
        db.commit()
        return {
            "status": "success",
            "account_mode": "ALL",
            "deleted_positions": deleted_positions,
            "deleted_logs": deleted_logs,
            "initial_capital": cls.INITIAL_VIRTUAL_CAPITAL,
            "message": f"已重置全部三个个股模拟账本（短线+中线+长线），恢复初始总本金 ¥{cls.INITIAL_VIRTUAL_CAPITAL:,.0f}",
        }

    @classmethod
    def compute_stock_diagnostics(cls, db: Session, account_mode: Optional[str] = None) -> Dict[str, Any]:
        """
        Compute settled diagnostics for all equity sleeves (account_mode=None) or a specific sleeve:
        win rate, profit_factor, expectancy, SL sweep rate, MFE capture, sample_gate readiness,
        and (strategy_id, macro_regime) attribution breakdown.
        """
        from services.screener_tracker import ScreenerTrackerService

        mode: Optional[str] = cls._normalize_mode(account_mode, default="") if account_mode else None
        if mode == "":
            mode = None

        q = db.query(StockPaperPosition).filter(StockPaperPosition.status == "CLOSED")
        if mode in cls.EQUITY_MODES:
            q = q.filter(cls._mode_filter_clause(StockPaperPosition, mode))
        closed_positions = q.all()

        settled_count = len(closed_positions)
        wins = [p for p in closed_positions if float(p.realized_pnl or 0.0) > 0]
        losses = [p for p in closed_positions if float(p.realized_pnl or 0.0) <= 0]

        win_rate = round((len(wins) / settled_count) * 100.0, 1) if settled_count > 0 else 0.0
        avg_win_pct = round(sum(float(p.return_pct or 0.0) for p in wins) / len(wins), 2) if wins else 0.0
        avg_loss_pct = round(sum(abs(float(p.return_pct or 0.0)) for p in losses) / len(losses), 2) if losses else 0.0
        w_prob = (len(wins) / settled_count) if settled_count > 0 else 0.0
        expectancy_pct = round(w_prob * avg_win_pct - (1.0 - w_prob) * avg_loss_pct, 2) if settled_count > 0 else 0.0

        gross_profit = sum(float(p.realized_pnl or 0.0) for p in wins)
        gross_loss = sum(abs(float(p.realized_pnl or 0.0)) for p in losses)
        if gross_loss > 1e-6:
            profit_factor = round(gross_profit / gross_loss, 2)
        elif gross_profit > 0:
            profit_factor = 99.0
        else:
            profit_factor = 0.0

        sl_positions = [p for p in closed_positions if "止损" in str(p.exit_reason or "")]
        sl_eval = [p for p in sl_positions if p.sl_swept is not None]
        sl_swept_cnt = sum(1 for p in sl_eval if p.sl_swept is True)
        sl_sweep_rate_pct = round((sl_swept_cnt / len(sl_eval)) * 100.0, 1) if sl_eval else 0.0

        mfe_vals = [float(p.mfe_pct or 0.0) for p in closed_positions]
        avg_mfe_pct = round(sum(mfe_vals) / len(mfe_vals), 2) if mfe_vals else 0.0

        captures: List[float] = []
        for p in closed_positions:
            mfe = float(p.mfe_pct or 0.0)
            if mfe >= 1.0:
                ret = float(p.return_pct or 0.0)
                cap = max(0.0, min(100.0, (ret / mfe) * 100.0))
                captures.append(cap)
        avg_mfe_capture_pct = round(sum(captures) / len(captures), 1) if captures else 0.0

        min_sample_required = (
            int(cls.ACCOUNT_PROFILES[mode]["min_sample_required"])
            if mode in cls.ACCOUNT_PROFILES
            else 10
        )
        sample_ready = settled_count >= min_sample_required

        # Build (strategy_id, macro_regime) attribution table
        buckets: Dict[tuple, Dict[str, Any]] = {}

        def _ensure_bucket(s_id: str, regime: str, source_tag: str) -> Dict[str, Any]:
            key = (s_id, regime)
            if key not in buckets:
                meta = ScreenerTrackerService.CANONICAL_STRATEGIES.get(s_id, {})
                buckets[key] = {
                    "strategy_id": s_id,
                    "strategy_name": meta.get("strategy_name", s_id),
                    "macro_regime": regime,
                    "source": source_tag,
                    "settled": 0,
                    "win_count": 0,
                    "loss_count": 0,
                    "returns": [],
                    "win_rets": [],
                    "loss_rets": [],
                    "sl_eval": 0,
                    "sl_swept": 0,
                    "captures": [],
                }
            return buckets[key]

        for p in closed_positions:
            s_id = p.strategy_id or "MULTI_TF_TREND_PULLBACK"
            reg = (p.macro_regime or "NEUTRAL").upper()
            b = _ensure_bucket(s_id, reg, "PAPER_BOOK")
            b["settled"] += 1
            ret = float(p.return_pct or 0.0)
            b["returns"].append(ret)
            if float(p.realized_pnl or 0.0) > 0:
                b["win_count"] += 1
                b["win_rets"].append(max(0.0, ret))
            else:
                b["loss_count"] += 1
                b["loss_rets"].append(abs(ret))
            if "止损" in str(p.exit_reason or "") and p.sl_swept is not None:
                b["sl_eval"] += 1
                if p.sl_swept:
                    b["sl_swept"] += 1
            if float(p.mfe_pct or 0.0) >= 1.0:
                b["captures"].append(max(0.0, min(100.0, (ret / float(p.mfe_pct)) * 100.0)))

        # If paper book has no closed positions yet for this scope, surface settled ScreenerRecommendationRecord
        if not buckets:
            settled_recs = (
                db.query(ScreenerRecommendationRecord)
                .filter(
                    ScreenerRecommendationRecord.status.in_(["HIT_TARGET", "HIT_STOP_LOSS", "CLOSED"]),
                )
                .all()
            )
            for r in settled_recs:
                if getattr(r, "is_dca_candidate", False):
                    continue
                s_meta = ScreenerTrackerService.normalize_strategy_name(r.core_thesis, r.tier_category)
                s_id = s_meta["strategy_id"]
                rec_mode = cls.resolve_account_mode(
                    strategy_id=s_id,
                    tier_code=r.scope or r.tier_category or "",
                    symbol=r.symbol,
                    is_dca=False,
                )
                if mode and rec_mode != mode:
                    continue
                reg = (getattr(r, "macro_regime", None) or "NEUTRAL").upper()
                b = _ensure_bucket(s_id, reg, "SCREENER_TRACKER")
                b["settled"] += 1
                ret = float(r.current_profit_pct or 0.0)
                b["returns"].append(ret)
                is_win = r.status == "HIT_TARGET" or (r.status == "CLOSED" and ret > 0)
                if is_win:
                    b["win_count"] += 1
                    b["win_rets"].append(max(0.0, ret))
                else:
                    b["loss_count"] += 1
                    b["loss_rets"].append(abs(ret))
                mfe = float(r.max_profit_pct or 0.0)
                if mfe >= 1.0:
                    b["captures"].append(max(0.0, min(100.0, (ret / mfe) * 100.0)))

        by_regime: List[Dict[str, Any]] = []
        for b in buckets.values():
            n = b["settled"]
            wr = round((b["win_count"] / n) * 100.0, 1) if n > 0 else 0.0
            aw = (sum(b["win_rets"]) / len(b["win_rets"])) if b["win_rets"] else 0.0
            al = (sum(b["loss_rets"]) / len(b["loss_rets"])) if b["loss_rets"] else 0.0
            wp = b["win_count"] / n if n > 0 else 0.0
            exp = round(wp * aw - (1.0 - wp) * al, 2) if n > 0 else 0.0
            avg_r = round(sum(b["returns"]) / n, 2) if n > 0 else 0.0
            sl_sr = round((b["sl_swept"] / b["sl_eval"]) * 100.0, 1) if b["sl_eval"] > 0 else 0.0
            cap_r = round(sum(b["captures"]) / len(b["captures"]), 1) if b["captures"] else 0.0
            by_regime.append({
                "strategy_id": b["strategy_id"],
                "strategy_name": b["strategy_name"],
                "macro_regime": b["macro_regime"],
                "source": b["source"],
                "settled": n,
                "win_count": b["win_count"],
                "loss_count": b["loss_count"],
                "win_rate": wr,
                "avg_return_pct": avg_r,
                "expectancy_pct": exp,
                "sl_sweep_rate_pct": sl_sr,
                "avg_mfe_capture_pct": cap_r,
            })

        by_regime.sort(key=lambda x: (x["settled"], x["expectancy_pct"]), reverse=True)

        return {
            "account_mode": mode or "ALL",
            "min_sample_required": min_sample_required,
            "sample_ready": sample_ready,
            "settled_count": settled_count,
            "win_count": len(wins),
            "loss_count": len(losses),
            "win_rate": win_rate,
            "profit_factor": profit_factor,
            "avg_win_pct": avg_win_pct,
            "avg_loss_pct": avg_loss_pct,
            "expectancy_pct": expectancy_pct,
            "sl_count": len(sl_positions),
            "sl_swept_count": sl_swept_cnt,
            "sl_sweep_rate_pct": sl_sweep_rate_pct,
            "avg_mfe_pct": avg_mfe_pct,
            "avg_mfe_capture_pct": avg_mfe_capture_pct,
            "by_regime": by_regime,
        }

    @classmethod
    def _compute_real_vs_paper(
        cls,
        db: Session,
        paper_return_pct: float,
        paper_win_rate: float,
        paper_settled_count: int,
    ) -> Dict[str, Any]:
        """Compare equity paper return/win-rate against real TradeRecord ledger (weighted-average cost matching)."""
        trades = db.query(TradeRecord).order_by(TradeRecord.trade_date.asc(), TradeRecord.id.asc()).all()
        total_trades = len(trades)
        buys = [t for t in trades if str(t.trade_type or "").upper() == "BUY"]
        sells = [t for t in trades if str(t.trade_type or "").upper() == "SELL"]
        planned_cnt = sum(1 for t in trades if t.is_planned is not False)
        planned_rate = round((planned_cnt / total_trades) * 100.0, 1) if total_trades > 0 else 100.0

        cost_pool: Dict[str, Dict[str, float]] = {}
        sell_rets: List[float] = []
        real_win_sells = 0
        for t in trades:
            sym = t.symbol
            t_type = str(t.trade_type or "").upper()
            vol = int(t.volume or 0)
            price = float(t.price or 0.0)
            fee = float(t.fee or 0.0)
            if vol <= 0 or price <= 0:
                continue
            pool = cost_pool.setdefault(sym, {"vol": 0.0, "cost": 0.0})
            if t_type == "BUY":
                pool["vol"] += vol
                pool["cost"] += price * vol + fee
            elif t_type == "SELL" and pool["vol"] > 0:
                avg_c = pool["cost"] / pool["vol"]
                matched_vol = min(vol, pool["vol"])
                cost_slice = avg_c * matched_vol
                proceeds = price * matched_vol - fee
                ret_p = ((proceeds - cost_slice) / max(cost_slice, 1e-6)) * 100.0
                sell_rets.append(ret_p)
                if ret_p > 0:
                    real_win_sells += 1
                pool["vol"] = max(0.0, pool["vol"] - matched_vol)
                pool["cost"] = max(0.0, pool["cost"] - cost_slice)

        real_return_pct = round(sum(sell_rets) / len(sell_rets), 2) if sell_rets else 0.0
        real_win_rate = round((real_win_sells / len(sell_rets)) * 100.0, 1) if sell_rets else 0.0
        return_gap_pct = round(real_return_pct - paper_return_pct, 2)

        if not sell_rets and paper_settled_count == 0:
            diagnosis = "实盘与模拟盘均在积累结案样本，建议先运行一段时间多账户对照。"
        elif not sell_rets:
            diagnosis = f"实盘暂无已配对卖出记录（总交易 {total_trades} 笔，计划内执行率 {planned_rate}%），可先以模拟盘纪律为参照。"
        elif return_gap_pct < -2.0:
            diagnosis = (
                f"实盘平均收益 ({real_return_pct:+.2f}%) 落后模拟盘 ({paper_return_pct:+.2f}%) "
                f"{abs(return_gap_pct):.2f}%，计划内执行率 {planned_rate}%，需警惕盘中情绪化偏离纪律。"
            )
        elif return_gap_pct > 2.0:
            diagnosis = (
                f"实盘平均收益 ({real_return_pct:+.2f}%) 跑赢模拟盘 ({paper_return_pct:+.2f}%) "
                f"+{return_gap_pct:.2f}%，执行节奏与选时表现优异。"
            )
        else:
            diagnosis = (
                f"实盘 ({real_return_pct:+.2f}%) 与模拟盘 ({paper_return_pct:+.2f}%) 表现基本同步"
                f"（偏差 {return_gap_pct:+.2f}%），计划内执行率 {planned_rate}%。"
            )

        return {
            "paper_return_pct": paper_return_pct,
            "paper_win_rate": paper_win_rate,
            "paper_settled_count": paper_settled_count,
            "real_return_pct": real_return_pct,
            "real_win_rate": real_win_rate,
            "real_trade_count": total_trades,
            "real_buy_count": len(buys),
            "real_sell_count": len(sells),
            "real_matched_sells": len(sell_rets),
            "planned_execution_rate_pct": planned_rate,
            "return_gap_pct": return_gap_pct,
            "diagnosis": diagnosis,
        }

    @classmethod
    def _compute_cross_sleeve_risk(
        cls,
        db: Session,
        open_items_by_mode: Dict[str, List[Dict[str, Any]]],
        etf_plans: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Scan all open positions across SHORT_TERM, MID_TERM, LONG_TERM + active ETF_DCA plans
        to detect cross-sleeve duplicate symbols and sector concentration risk.
        """
        holdings: List[Dict[str, Any]] = []
        sym_to_accounts: Dict[str, List[str]] = {}
        sym_to_name: Dict[str, str] = {}

        for mode in cls.EQUITY_MODES:
            for item in open_items_by_mode.get(mode, []):
                sym = item["symbol"]
                name = item["name"]
                mv = float(item.get("market_value") or 0.0)
                holdings.append({"symbol": sym, "name": name, "account_mode": mode, "market_value": mv})
                sym_to_name[sym] = name
                if mode not in sym_to_accounts.setdefault(sym, []):
                    sym_to_accounts[sym].append(mode)

        for plan in etf_plans:
            if plan.get("status") != "ACTIVE" and int(plan.get("current_shares") or 0) <= 0:
                continue
            sym = plan["symbol"]
            name = plan["name"]
            mv = float(plan.get("market_value") or 0.0)
            holdings.append({"symbol": sym, "name": name, "account_mode": "ETF_DCA", "market_value": mv})
            sym_to_name[sym] = name
            if "ETF_DCA" not in sym_to_accounts.setdefault(sym, []):
                sym_to_accounts[sym].append("ETF_DCA")

        warnings: List[str] = []
        duplicate_symbols: List[Dict[str, Any]] = []
        for sym, accs in sym_to_accounts.items():
            if len(accs) >= 2:
                acc_labels = [cls.ACCOUNT_PROFILES[a]["label"] for a in accs if a in cls.ACCOUNT_PROFILES]
                warn_txt = f"跨账本重叠持仓：{sym_to_name.get(sym, sym)}({sym}) 同时出现在 {' + '.join(acc_labels)}，请注意总仓位暴露"
                duplicate_symbols.append({
                    "symbol": sym,
                    "name": sym_to_name.get(sym, sym),
                    "accounts": accs,
                    "account_labels": acc_labels,
                    "warning": warn_txt,
                })
                warnings.append(warn_txt)

        all_syms = list(sym_to_accounts.keys())
        stock_ind_map: Dict[str, str] = {}
        if all_syms:
            for s_row in db.query(Stock).filter(Stock.symbol.in_(all_syms)).all():
                if s_row.industry:
                    stock_ind_map[s_row.symbol] = s_row.industry

        total_mv = sum(h["market_value"] for h in holdings)
        sector_agg: Dict[str, Dict[str, Any]] = {}
        for h in holdings:
            raw_ind = stock_ind_map.get(h["symbol"], "")
            sec = PortfolioRiskService._classify_asset_sector(h["symbol"], h["name"], raw_ind)
            bucket = sector_agg.setdefault(sec, {"sector": sec, "market_value": 0.0, "count": 0, "symbols": []})
            bucket["market_value"] += h["market_value"]
            bucket["count"] += 1
            if h["symbol"] not in bucket["symbols"]:
                bucket["symbols"].append(h["symbol"])

        sector_exposures: List[Dict[str, Any]] = []
        for sec, data in sector_agg.items():
            mv = round(data["market_value"], 2)
            w_pct = round((mv / total_mv) * 100.0, 2) if total_mv > 0 else 0.0
            is_overweight = bool(sec != "宽基指数ETF" and len(holdings) >= 2 and w_pct >= 40.0)
            sector_exposures.append({
                "sector": sec,
                "market_value": mv,
                "weight_pct": w_pct,
                "is_overweight": is_overweight,
                "count": data["count"],
                "symbols": data["symbols"],
            })
            if is_overweight:
                warnings.append(
                    f"跨账本行业集中预警：【{sec}】合计市值 ¥{mv:,.0f}，占全部模拟在持市值 {w_pct:.1f}%，警惕同板块共振回撤"
                )

        sector_exposures.sort(key=lambda x: x["market_value"], reverse=True)

        return {
            "duplicate_symbols": duplicate_symbols,
            "sector_exposures": sector_exposures,
            "warnings": warnings,
        }

    @classmethod
    def get_unified_paper_dashboard(cls, db: Session) -> Dict[str, Any]:
        """
        Return Multi-Sleeve 4-Account Paper Trading Dashboard JSON contract:
        - Backward-compatible: combined_summary, stock_track, etf_track, real_vs_paper
        - Option C Multi-Sleeve: accounts (SHORT_TERM, MID_TERM, LONG_TERM, ETF_DCA),
          cross_sleeve_risk, today_mirror_signals, screener_routing_queue
        """
        from services.screener_tracker import ScreenerTrackerService

        open_positions = (
            db.query(StockPaperPosition)
            .filter(StockPaperPosition.status == "OPEN")
            .order_by(desc(StockPaperPosition.id))
            .all()
        )
        closed_positions_recent = (
            db.query(StockPaperPosition)
            .filter(StockPaperPosition.status == "CLOSED")
            .order_by(desc(StockPaperPosition.id))
            .limit(100)
            .all()
        )
        all_closed_rows = (
            db.query(StockPaperPosition.account_mode, StockPaperPosition.realized_pnl)
            .filter(StockPaperPosition.status == "CLOSED")
            .all()
        )
        trade_logs = (
            db.query(StockPaperTradeLog)
            .order_by(desc(StockPaperTradeLog.id))
            .limit(150)
            .all()
        )

        open_syms = list({p.symbol for p in open_positions})
        quotes_map = MarketDataService.get_batch_realtime_quotes(open_syms) if open_syms else {}

        open_items_all: List[Dict[str, Any]] = []
        open_items_by_mode: Dict[str, List[Dict[str, Any]]] = {m: [] for m in cls.EQUITY_MODES}
        open_cost_by_mode: Dict[str, float] = {m: 0.0 for m in cls.EQUITY_MODES}
        mkt_val_by_mode: Dict[str, float] = {m: 0.0 for m in cls.EQUITY_MODES}
        open_mode_syms: Set[Tuple[str, str]] = set()

        for p in open_positions:
            mode = cls._normalize_mode(
                p.account_mode or cls.resolve_account_mode(p.strategy_id or "", p.tier_code or "", p.symbol)
            )
            if mode not in cls.EQUITY_MODES:
                mode = "MID_TERM"
            label = cls.ACCOUNT_PROFILES[mode]["label"]
            q = quotes_map.get(p.symbol, {})
            is_etf = cls._is_etf_symbol(p.symbol)
            precision = 3 if is_etf else 2
            curr_p = float(q.get("current_price") or p.entry_price or 0.0)
            mv = round(curr_p * int(p.shares or 0), 2)
            cb = float(p.cost_basis or 0.0)
            unr_pnl = round(mv - cb, 2)
            unr_ret_pct = round((unr_pnl / max(cb, 1e-6)) * 100.0, 2) if cb > 0 else 0.0

            mkt_val_by_mode[mode] += mv
            open_cost_by_mode[mode] += cb
            open_mode_syms.add((mode, p.symbol))

            s_meta = ScreenerTrackerService.CANONICAL_STRATEGIES.get(p.strategy_id or "", {})
            item = {
                "id": p.id,
                "account_mode": mode,
                "account_label": label,
                "symbol": p.symbol,
                "name": q.get("name") or p.name,
                "strategy_id": p.strategy_id,
                "strategy_name": s_meta.get("strategy_name", p.strategy_id),
                "tier_code": p.tier_code,
                "macro_regime": p.macro_regime or "NEUTRAL",
                "entry_date": p.entry_date,
                "entry_price": round(float(p.entry_price or 0.0), precision),
                "current_price": round(curr_p, precision),
                "pct_chg": q.get("pct_chg") or "0.00%",
                "shares": p.shares,
                "cost_basis": round(cb, 2),
                "market_value": mv,
                "unrealized_pnl": unr_pnl,
                "unrealized_return_pct": unr_ret_pct,
                "stop_loss_price": p.stop_loss_price,
                "target_price": p.target_price,
                "trailing_high": p.trailing_high,
                "trailing_trigger_pct": p.trailing_trigger_pct,
                "trailing_drawdown_pct": p.trailing_drawdown_pct,
                "exit_ma_period": p.exit_ma_period or cls.ACCOUNT_PROFILES[mode]["exit_ma_period"],
                "max_holding_bars": p.max_holding_bars or cls.ACCOUNT_PROFILES[mode]["max_holding_bars"],
                "bars_held": p.bars_held or 0,
                "mfe_pct": p.mfe_pct or 0.0,
                "mae_pct": p.mae_pct or 0.0,
                "created_at": p.created_at.strftime("%Y-%m-%d %H:%M") if p.created_at else "",
            }
            open_items_all.append(item)
            open_items_by_mode[mode].append(item)

        closed_pnl_by_mode: Dict[str, float] = {m: 0.0 for m in cls.EQUITY_MODES}
        for row_mode, row_pnl in all_closed_rows:
            m = cls._normalize_mode(row_mode)
            if m not in cls.EQUITY_MODES:
                m = "MID_TERM"
            closed_pnl_by_mode[m] += float(row_pnl or 0.0)

        closed_items_all: List[Dict[str, Any]] = []
        closed_items_by_mode: Dict[str, List[Dict[str, Any]]] = {m: [] for m in cls.EQUITY_MODES}
        for p in closed_positions_recent:
            m = cls._normalize_mode(p.account_mode or cls.resolve_account_mode(p.strategy_id or "", p.tier_code or "", p.symbol))
            if m not in cls.EQUITY_MODES:
                m = "MID_TERM"
            c_item = {
                "id": p.id,
                "account_mode": m,
                "account_label": cls.ACCOUNT_PROFILES[m]["label"],
                "symbol": p.symbol,
                "name": p.name,
                "strategy_id": p.strategy_id,
                "tier_code": p.tier_code,
                "macro_regime": p.macro_regime or "NEUTRAL",
                "entry_date": p.entry_date,
                "entry_price": p.entry_price,
                "exit_date": p.exit_date,
                "exit_price": p.exit_price,
                "shares": p.shares,
                "bars_held": p.bars_held or 0,
                "realized_pnl": round(float(p.realized_pnl or 0.0), 2),
                "return_pct": round(float(p.return_pct or 0.0), 2),
                "mfe_pct": p.mfe_pct or 0.0,
                "mae_pct": p.mae_pct or 0.0,
                "sl_swept": p.sl_swept,
                "exit_reason": p.exit_reason,
            }
            closed_items_all.append(c_item)
            if len(closed_items_by_mode[m]) < 30:
                closed_items_by_mode[m].append(c_item)

        log_items_all: List[Dict[str, Any]] = []
        log_items_by_mode: Dict[str, List[Dict[str, Any]]] = {m: [] for m in cls.EQUITY_MODES}
        for lg in trade_logs:
            m = cls._normalize_mode(lg.account_mode)
            if m not in cls.EQUITY_MODES:
                m = "MID_TERM"
            l_item = {
                "id": lg.id,
                "position_id": lg.position_id,
                "account_mode": m,
                "account_label": cls.ACCOUNT_PROFILES[m]["label"],
                "symbol": lg.symbol,
                "name": lg.name,
                "action": lg.action,
                "trade_date": lg.trade_date,
                "price": lg.price,
                "shares": lg.shares,
                "amount": lg.amount,
                "fee": lg.fee,
                "strategy_id": lg.strategy_id,
                "macro_regime": lg.macro_regime or "NEUTRAL",
                "return_pct": lg.return_pct,
                "net_profit": lg.net_profit,
                "reason": lg.reason,
                "created_at": lg.created_at.strftime("%Y-%m-%d %H:%M") if lg.created_at else "",
            }
            log_items_all.append(l_item)
            if len(log_items_by_mode[m]) < 50:
                log_items_by_mode[m].append(l_item)

        # Build per-sleeve account summaries for the 3 equity sleeves
        accounts: Dict[str, Dict[str, Any]] = {}
        for mode in cls.EQUITY_MODES:
            profile = cls.ACCOUNT_PROFILES[mode]
            rt = cls.get_account_runtime_params(db, mode)
            init_cap = float(rt.get("initial_capital") or profile["initial_capital"])
            max_pos = int(rt.get("max_positions") or profile["max_positions"])
            open_cb = round(open_cost_by_mode[mode], 2)
            mv = round(mkt_val_by_mode[mode], 2)
            realized = round(closed_pnl_by_mode[mode], 2)
            unrealized = round(mv - open_cb, 2)
            total_pnl = round(realized + unrealized, 2)
            cash = round(max(0.0, init_cap - open_cb + realized), 2)
            total_eq = round(cash + mv, 2)
            ret_pct = round((total_pnl / max(init_cap, 1.0)) * 100.0, 2)
            mode_diag = cls.compute_stock_diagnostics(db, account_mode=mode)

            accounts[mode] = {
                "account_mode": mode,
                "label": profile["label"],
                "initial_capital": init_cap,
                "cash": cash,
                "market_value": mv,
                "total_equity": total_eq,
                "total_invested": open_cb,
                "unrealized_pnl": unrealized,
                "realized_pnl": realized,
                "total_pnl": total_pnl,
                "total_return_pct": ret_pct,
                "open_count": len(open_items_by_mode[mode]),
                "max_positions": max_pos,
                "exit_rule_summary": profile["exit_rule_summary"],
                "macro_gate_summary": profile["macro_gate_summary"],
                "cadence_label": profile["cadence_label"],
                "runtime_params": rt,
                "diagnostics": mode_diag,
                "open_positions": open_items_by_mode[mode],
                "closed_positions": closed_items_by_mode[mode],
                "trade_logs": log_items_by_mode[mode],
            }

        # Aggregate stock_track (100% backward compatible)
        stock_initial_capital = round(sum(accounts[m]["initial_capital"] for m in cls.EQUITY_MODES), 2)
        stock_cash = round(sum(accounts[m]["cash"] for m in cls.EQUITY_MODES), 2)
        stock_mkt_val = round(sum(accounts[m]["market_value"] for m in cls.EQUITY_MODES), 2)
        stock_unrealized = round(sum(accounts[m]["unrealized_pnl"] for m in cls.EQUITY_MODES), 2)
        stock_realized = round(sum(accounts[m]["realized_pnl"] for m in cls.EQUITY_MODES), 2)
        stock_total_pnl = round(stock_realized + stock_unrealized, 2)
        stock_equity = round(stock_cash + stock_mkt_val, 2)
        stock_return_pct = round((stock_total_pnl / max(stock_initial_capital, 1.0)) * 100.0, 2)
        stock_max_pos = sum(accounts[m]["max_positions"] for m in cls.EQUITY_MODES)

        diagnostics = cls.compute_stock_diagnostics(db)

        stock_track = {
            "initial_capital": stock_initial_capital,
            "cash": stock_cash,
            "market_value": stock_mkt_val,
            "equity": stock_equity,
            "realized_pnl": stock_realized,
            "unrealized_pnl": stock_unrealized,
            "total_pnl": stock_total_pnl,
            "total_return_pct": stock_return_pct,
            "max_positions": stock_max_pos,
            "open_count": len(open_items_all),
            "open_positions": open_items_all,
            "closed_positions": closed_items_all[:50],
            "trade_logs": log_items_all[:100],
            "diagnostics": diagnostics,
        }

        # Track 2: ETF DCA Paper Book + AI Screener ETF DCA Candidates
        etf_data = EtfDcaPaperService.list_paper_plans(db)
        etf_plans = etf_data.get("plans", [])
        active_etf_plan_syms = {
            r.symbol for r in db.query(EtfDcaPaperPlan).filter(EtfDcaPaperPlan.status == "ACTIVE").all()
        }
        dca_recs = (
            db.query(ScreenerRecommendationRecord)
            .filter(ScreenerRecommendationRecord.is_dca_candidate == True)
            .order_by(desc(ScreenerRecommendationRecord.id))
            .limit(40)
            .all()
        )
        seen_dca_syms: Set[str] = set()
        dca_candidates_from_screener: List[Dict[str, Any]] = []
        for r in dca_recs:
            if r.symbol in seen_dca_syms:
                continue
            seen_dca_syms.add(r.symbol)
            s_meta = ScreenerTrackerService.normalize_strategy_name(r.core_thesis, r.tier_category)
            dca_candidates_from_screener.append({
                "id": r.id,
                "symbol": r.symbol,
                "name": r.name,
                "strategy_id": s_meta["strategy_id"],
                "strategy_name": s_meta["strategy_name"],
                "recommend_date": r.recommend_date,
                "recommend_price": r.recommend_price,
                "latest_price": r.latest_price or r.recommend_price,
                "current_profit_pct": r.current_profit_pct or 0.0,
                "macro_regime": getattr(r, "macro_regime", None) or "NEUTRAL",
                "status": r.status or "DCA_WATCH",
                "core_thesis": r.core_thesis,
                "is_in_paper_plan": r.symbol in active_etf_plan_syms,
            })
            if len(dca_candidates_from_screener) >= 15:
                break

        etf_track = {
            "status": etf_data.get("status", "success"),
            "summary": etf_data.get("summary", {}),
            "plans": etf_plans,
            "dca_candidates_from_screener": dca_candidates_from_screener,
        }

        etf_sum = etf_track["summary"]
        etf_invested = float(etf_sum.get("total_invested") or 0.0)
        etf_mkt_val = float(etf_sum.get("total_market_value") or 0.0)
        etf_pnl = float(etf_sum.get("total_pnl") or 0.0)
        etf_active_cnt = int(etf_sum.get("active_count") or 0)
        etf_xirr = etf_sum.get("xirr_pct")

        etf_profile = cls.ACCOUNT_PROFILES["ETF_DCA"]
        etf_rt = cls.get_account_runtime_params(db, "ETF_DCA")
        etf_init_cap = float(etf_rt.get("initial_capital") or etf_profile["initial_capital"])
        etf_open_cost = round(sum(float(pl.get("cost_basis") or 0.0) for pl in etf_plans), 2)
        etf_realized = round(sum(float(pl.get("realized_pnl") or 0.0) for pl in etf_plans), 2)
        etf_unrealized = round(sum(float(pl.get("unrealized_pnl") or 0.0) for pl in etf_plans), 2)
        etf_cash = round(max(0.0, etf_init_cap - etf_open_cost + etf_realized), 2)
        etf_total_equity = round(etf_cash + etf_mkt_val, 2)

        etf_recent_logs_raw = db.query(EtfDcaPaperLog).order_by(desc(EtfDcaPaperLog.id)).limit(50).all()
        etf_trade_logs = [
            {
                "id": lg.id,
                "plan_id": lg.plan_id,
                "account_mode": "ETF_DCA",
                "account_label": etf_profile["label"],
                "symbol": lg.symbol,
                "name": lg.name,
                "action": lg.action,
                "trade_date": lg.trade_date,
                "price": lg.price,
                "shares": lg.shares,
                "amount": lg.amount,
                "fee": lg.fee,
                "tranche_no": lg.tranche_no,
                "hist_pct": lg.hist_pct,
                "multiplier": lg.multiplier,
                "return_pct": lg.return_pct,
                "net_profit": lg.net_profit,
                "reason": lg.reason,
                "created_at": lg.created_at.strftime("%Y-%m-%d %H:%M") if lg.created_at else "",
            }
            for lg in etf_recent_logs_raw
        ]

        completed_etf_cnt = sum(1 for pl in etf_plans if pl.get("status") == "COMPLETED")
        accounts["ETF_DCA"] = {
            "account_mode": "ETF_DCA",
            "label": etf_profile["label"],
            "initial_capital": etf_init_cap,
            "cash": etf_cash,
            "market_value": round(etf_mkt_val, 2),
            "total_equity": etf_total_equity,
            "total_invested": round(etf_invested, 2),
            "unrealized_pnl": etf_unrealized,
            "realized_pnl": etf_realized,
            "total_pnl": round(etf_pnl, 2),
            "total_return_pct": float(etf_sum.get("total_return_pct") or 0.0),
            "xirr_pct": etf_xirr,
            "open_count": etf_active_cnt,
            "max_positions": int(etf_rt.get("max_positions") or etf_profile["max_positions"]),
            "exit_rule_summary": etf_profile["exit_rule_summary"],
            "macro_gate_summary": etf_profile["macro_gate_summary"],
            "cadence_label": etf_profile["cadence_label"],
            "runtime_params": etf_rt,
            "diagnostics": {
                "account_mode": "ETF_DCA",
                "min_sample_required": 0,
                "sample_ready": True,
                "settled_count": completed_etf_cnt,
                "xirr_pct": etf_xirr,
            },
            "plans": etf_plans,
            "trade_logs": etf_trade_logs,
        }

        # Combined summary (backward-compatible + 4-account totals)
        combined_capital = round(stock_initial_capital + etf_invested, 2)
        combined_pnl = round(stock_total_pnl + etf_pnl, 2)
        combined_equity = round(combined_capital + combined_pnl, 2)
        combined_return_pct = round((combined_pnl / max(combined_capital, 1.0)) * 100.0, 2)

        combined_summary = {
            "total_initial_capital": combined_capital,
            "total_budget_capital": round(stock_initial_capital + etf_init_cap, 2),
            "total_equity": combined_equity,
            "total_cash": round(stock_cash + etf_cash, 2),
            "total_market_value": round(stock_mkt_val + etf_mkt_val, 2),
            "total_pnl": combined_pnl,
            "total_return_pct": combined_return_pct,
            "stock_equity": stock_equity,
            "stock_pnl": stock_total_pnl,
            "stock_return_pct": stock_return_pct,
            "etf_total_invested": round(etf_invested, 2),
            "etf_market_value": round(etf_mkt_val, 2),
            "etf_pnl": round(etf_pnl, 2),
            "etf_return_pct": float(etf_sum.get("total_return_pct") or 0.0),
            "etf_xirr_pct": etf_xirr,
            "stock_open_count": len(open_items_all),
            "etf_active_count": etf_active_cnt,
            "total_active_positions": len(open_items_all) + etf_active_cnt,
        }

        real_vs_paper = cls._compute_real_vs_paper(
            db=db,
            paper_return_pct=stock_return_pct,
            paper_win_rate=diagnostics["win_rate"],
            paper_settled_count=diagnostics["settled_count"],
        )

        # Cross-sleeve risk audit (duplicate symbols & sector concentration across all 4 sleeves)
        cross_sleeve_risk = cls._compute_cross_sleeve_risk(db, open_items_by_mode, etf_plans)

        # Today's mirroring signals across all 4 sleeves
        today_trading = MarketDataService.get_latest_trading_date()
        today_calendar = bj_now().strftime("%Y-%m-%d")
        today_dates = {today_trading, today_calendar}

        today_mirror_signals: List[Dict[str, Any]] = []
        for lg in log_items_all:
            if str(lg.get("trade_date") or "") in today_dates:
                today_mirror_signals.append({
                    "id": f"STK-{lg['id']}",
                    "account_mode": lg["account_mode"],
                    "account_label": lg["account_label"],
                    "action": lg["action"],
                    "symbol": lg["symbol"],
                    "name": lg["name"],
                    "trade_date": lg["trade_date"],
                    "price": lg["price"],
                    "shares": lg["shares"],
                    "amount": lg["amount"],
                    "reason": lg["reason"],
                })
        for lg in etf_trade_logs:
            if str(lg.get("trade_date") or "") in today_dates:
                today_mirror_signals.append({
                    "id": f"DCA-{lg['id']}",
                    "account_mode": "ETF_DCA",
                    "account_label": etf_profile["label"],
                    "action": lg["action"],
                    "symbol": lg["symbol"],
                    "name": lg["name"],
                    "trade_date": lg["trade_date"],
                    "price": lg["price"],
                    "shares": lg["shares"],
                    "amount": lg["amount"],
                    "reason": lg["reason"],
                })

        # Recent 7-day Screener Routing Queue
        cutoff_date = (bj_now().date() - datetime.timedelta(days=7)).strftime("%Y-%m-%d")
        recent_recs = (
            db.query(ScreenerRecommendationRecord)
            .filter(ScreenerRecommendationRecord.recommend_date >= cutoff_date)
            .order_by(desc(ScreenerRecommendationRecord.id))
            .limit(60)
            .all()
        )
        seen_queue_keys: Set[Tuple[str, str]] = set()
        screener_routing_queue: List[Dict[str, Any]] = []
        for r in recent_recs:
            s_meta = ScreenerTrackerService.normalize_strategy_name(r.core_thesis, r.tier_category)
            is_dca = bool(getattr(r, "is_dca_candidate", False))
            resolved_mode = cls.resolve_account_mode(
                strategy_id=s_meta["strategy_id"],
                tier_code=r.scope or r.tier_category or "",
                symbol=r.symbol,
                is_dca=is_dca,
            )
            q_key = (resolved_mode, r.symbol)
            if q_key in seen_queue_keys:
                continue
            seen_queue_keys.add(q_key)

            if resolved_mode == "ETF_DCA":
                in_paper = r.symbol in active_etf_plan_syms
                skip_hint = "已在盘中" if in_paper else "待转入定投账本"
            else:
                in_paper = (resolved_mode, r.symbol) in open_mode_syms
                acc_info = accounts[resolved_mode]
                if in_paper:
                    skip_hint = "已在盘中"
                elif acc_info["open_count"] >= acc_info["max_positions"]:
                    skip_hint = "槽位已满"
                else:
                    skip_hint = "待手动入账"

            screener_routing_queue.append({
                "id": r.id,
                "symbol": r.symbol,
                "name": r.name,
                "strategy_id": s_meta["strategy_id"],
                "strategy_name": s_meta["strategy_name"],
                "recommend_date": r.recommend_date,
                "recommend_price": r.recommend_price,
                "latest_price": r.latest_price or r.recommend_price,
                "stop_loss_price": r.stop_loss_price,
                "target_price": r.target_price,
                "core_thesis": r.core_thesis,
                "is_dca_candidate": is_dca,
                "resolved_account_mode": resolved_mode,
                "account_label": cls.ACCOUNT_PROFILES[resolved_mode]["label"],
                "in_paper_account": in_paper,
                "skip_hint": skip_hint,
            })

        return {
            "status": "success",
            "updated_at": bj_now().strftime("%Y-%m-%d %H:%M:%S"),
            "combined_summary": combined_summary,
            "stock_track": stock_track,
            "etf_track": etf_track,
            "real_vs_paper": real_vs_paper,
            "accounts": accounts,
            "cross_sleeve_risk": cross_sleeve_risk,
            "today_mirror_signals": today_mirror_signals,
            "screener_routing_queue": screener_routing_queue,
        }
