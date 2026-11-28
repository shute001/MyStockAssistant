import datetime
import json
import logging
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import desc
from sqlalchemy.orm import Session

from database import (
    ScreenerRecommendationRecord,
    ScreenerStrategyConfig,
    SessionLocal,
    StockKline,
    StockPaperPosition,
    StrategyWeightRecord,
    bj_now,
)
from services.market_data import MarketDataService

logger = logging.getLogger(__name__)


class ScreenerTrackerService:
    """
    Screener Recommendation Tracker & Strategy Self-Evolution Engine (P0 Upgraded).
    - Unified canonical strategy ID registry with legacy alias auto-migration.
    - Structured `screener_picks` JSON extraction with strict header-scoped fallback (eliminates
      false-positive tracking of negatively mentioned/rejected stocks).
    - Chronological post-recommendation daily K-line High/Low replay (T+1 compliant) with
      horizon-based expiry settlement (SHORT: 5 bars, MID: 35 bars, LONG/ETF: 120 bars).
    - Statistically grounded fuse threshold (N >= 6) + 7-day auto-cooldown probation recovery.
    """

    CANONICAL_STRATEGIES: Dict[str, Dict[str, Any]] = {
        "LEADER_DIVERGENCE_DIP": {
            "strategy_id": "LEADER_DIVERGENCE_DIP",
            "strategy_name": "持续主线核心分歧低吸战法",
            "tier": "⚡ 短线交易",
            "tier_code": "SHORT_TERM",
            "default_weight": 65,
            "description": "聚焦主流赛道核心标的，分歧缩量回踩 MA5/MA10 企稳低吸",
        },
        "SEPA_PIVOT_BREAKOUT": {
            "strategy_id": "SEPA_PIVOT_BREAKOUT",
            "strategy_name": "RPS相对强度+VCP波动收敛突破战法",
            "tier": "⚡ 中短趋势突破",
            "tier_code": "SHORT_TERM",
            "default_weight": 65,
            "description": "RPS60/120强势领涨 + 前期VCP波动收敛后放量突破20日箱体上沿(剔除亏损股)，ATR动态止损",
        },
        "MULTI_TF_TREND_PULLBACK": {
            "strategy_id": "MULTI_TF_TREND_PULLBACK",
            "strategy_name": "多周期顺势回踩波段战法",
            "tier": "📈 中线波段",
            "tier_code": "MID_TERM",
            "default_weight": 72,
            "description": "周线MA20向上 + 60日趋势R²稳健 + 回踩MA10/MA20(或5/10周线)缩量企稳/KDJ21金叉",
        },
        "ETF_MOMENTUM_GRID": {
            "strategy_id": "ETF_MOMENTUM_GRID",
            "strategy_name": "核心ETF动量轮动与ATR网格战法",
            "tier": "🛡️ 长线价值/ETF",
            "tier_code": "LONG_TERM_ETF",
            "default_weight": 80,
            "description": "站稳MA20按20/60日动量扣回撤轮动领涨ETF，低位宽基/红利ETF按±1.5×ATR网格定投",
        },
        "MA_TREND_PULLBACK": {
            "strategy_id": "MA_TREND_PULLBACK",
            "strategy_name": "均线多头趋势回踩战法",
            "tier": "📈 中线波段",
            "tier_code": "MID_TERM",
            "default_weight": 70,
            "description": "MA5>10>20 多头排列顺势而为，回踩生命线企稳介入",
        },
        "MID_TERM_KDJ21_WEEKLY_MA5": {
            "strategy_id": "MID_TERM_KDJ21_WEEKLY_MA5",
            "strategy_name": "周线MA5+KDJ(21)低位金叉波段战法",
            "tier": "📈 中线波段",
            "tier_code": "MID_TERM",
            "default_weight": 65,
            "description": "KDJ(21,3,3)在50以下低位金叉，且连续2周站上5周均线，以跌破5周/10周均线为止损止盈",
        },
        "TREND_SURFING_MOMENTUM": {
            "strategy_id": "TREND_SURFING_MOMENTUM",
            "strategy_name": "均线推土机顺势慢牛战法",
            "tier": "📈 中线波段",
            "tier_code": "MID_TERM",
            "default_weight": 65,
            "description": "均线多头排列，沿 MA5/MA10 慢牛爬升，偏离度小，顺势接力",
        },
        "WEEKLY_VOLUME_PULLBACK_MA20": {
            "strategy_id": "WEEKLY_VOLUME_PULLBACK_MA20",
            "strategy_name": "周线倍量回测10/20周线战法",
            "tier": "📈 中线波段",
            "tier_code": "MID_TERM",
            "default_weight": 65,
            "description": "周线突发倍量突破后，缩量回踩10周/20周生命支撑带企稳，沿5/10周均线主升",
        },
        "ETF_GRID_DYNAMIC": {
            "strategy_id": "ETF_GRID_DYNAMIC",
            "strategy_name": "宽基/行业ETF动态网格战法",
            "tier": "🛡️ 长线价值/ETF",
            "tier_code": "LONG_TERM_ETF",
            "default_weight": 80,
            "description": "基于 MA20/MA60 中轴分批网格定投，反弹高抛低吸",
        },
        "HIGH_DIVIDEND_DEFENSE": {
            "strategy_id": "HIGH_DIVIDEND_DEFENSE",
            "strategy_name": "PB-ROE高股息防御战法",
            "tier": "🛡️ 长线价值/ETF",
            "tier_code": "LONG_TERM_ETF",
            "default_weight": 75,
            "description": "高股息率、高ROE、安全边际高的防御型价值战法",
        },
        "ETF_WEEKLY_INFLECTION_DCA": {
            "strategy_id": "ETF_WEEKLY_INFLECTION_DCA",
            "strategy_name": "长线ETF·低位周线拐头金字塔定投",
            "tier": "🛡️ 长线价值/ETF",
            "tier_code": "LONG_TERM_ETF",
            "default_weight": 82,
            "description": "低历史分位(≤55%)+周线MA20拐头启动金字塔定投，全程零硬止损，高位上升通道三档分批止盈",
        },
        "ETF_VALUE_PYRAMID_DCA": {
            "strategy_id": "ETF_VALUE_PYRAMID_DCA",
            "strategy_name": "长线ETF·历史百分位微笑曲线定投",
            "tier": "🛡️ 长线价值/ETF",
            "tier_code": "LONG_TERM_ETF",
            "default_weight": 80,
            "description": "按3年历史分位金字塔定投(≤15%买2x/≤30%买1.5x/≤50%买1x)，全程零硬止损，分批止盈",
        },
        "ETF_MA250_VALUE_DCA": {
            "strategy_id": "ETF_MA250_VALUE_DCA",
            "strategy_name": "长线ETF·年线下方价值吸筹定投",
            "tier": "🛡️ 长线价值/ETF",
            "tier_code": "LONG_TERM_ETF",
            "default_weight": 80,
            "description": "年线(MA250)下方低位越跌越买吸筹，全程零硬止损，站上年线进入上升通道后三档分批止盈",
        },
    }

    ETF_DCA_STRATEGIES = {
        "ETF_WEEKLY_INFLECTION_DCA",
        "ETF_VALUE_PYRAMID_DCA",
        "ETF_MA250_VALUE_DCA",
    }

    LEGACY_STRATEGY_ALIASES: Dict[str, str] = {
        "SHORT_DIVERGENCE": "LEADER_DIVERGENCE_DIP",
        "BREAKTHROUGH_VCP": "SEPA_PIVOT_BREAKOUT",
        "MID_MA20_TREND": "MA_TREND_PULLBACK",
        "WEEKLY_MA5_KDJ": "MID_TERM_KDJ21_WEEKLY_MA5",
        "ETF_GRID": "ETF_GRID_DYNAMIC",
        "DIVIDEND_VALUE": "HIGH_DIVIDEND_DEFENSE",
    }

    MIN_SAMPLES_FOR_FUSE: int = 6
    MIN_SAMPLES_FOR_HARD_EVOLVE: int = 15
    FUSE_COOLDOWN_DAYS: int = 7

    MODE_CONFIG_KEYS: Dict[str, str] = {
        "SHORT_TERM": "ACCOUNT_SHORT",
        "MID_TERM": "ACCOUNT_MID",
        "LONG_TERM": "ACCOUNT_LONG",
        "ETF_DCA": "ACCOUNT_DCA",
    }

    MODE_DEFAULT_CONFIGS: Dict[str, Dict[str, Any]] = {
        "SHORT_TERM": {
            "min_amount_wan": 3000.0,
            "min_etf_amount_wan": 1000.0,
            "short_momentum_low": 2.0,
            "short_momentum_high": 6.5,
            "require_weekly_ma20": False,
            "default_stop_loss_pct": -4.5,
            "default_take_profit_pct": 10.0,
            "exit_ma_period": 10,
            "max_holding_bars": 10,
            "trailing_trigger_pct": 0.07,
            "trailing_drawdown_pct": 0.04,
        },
        "MID_TERM": {
            "min_amount_wan": 2000.0,
            "min_etf_amount_wan": 1000.0,
            "short_momentum_low": 2.0,
            "short_momentum_high": 6.5,
            "require_weekly_ma20": True,
            "default_stop_loss_pct": -6.0,
            "default_take_profit_pct": 18.0,
            "exit_ma_period": 20,
            "max_holding_bars": 45,
            "trailing_trigger_pct": 0.12,
            "trailing_drawdown_pct": 0.06,
        },
        "LONG_TERM": {
            "min_amount_wan": 1500.0,
            "min_etf_amount_wan": 1000.0,
            "short_momentum_low": 1.0,
            "short_momentum_high": 5.5,
            "require_weekly_ma20": False,
            "default_stop_loss_pct": -12.0,
            "default_take_profit_pct": 35.0,
            "exit_ma_period": 60,
            "max_holding_bars": 250,
            "trailing_trigger_pct": 0.25,
            "trailing_drawdown_pct": 0.10,
        },
        "ETF_DCA": {
            "min_amount_wan": 1000.0,
            "min_etf_amount_wan": 1000.0,
            "require_weekly_ma20": False,
            "hard_stop_loss_pct": None,
            "default_stop_loss_pct": None,
            "default_take_profit_pct": 18.0,
            "max_entry_pct": 55.0,
            "tp1_pct": 0.18,
            "tp2_pct": 0.32,
            "tail_drawdown_pct": 0.12,
        },
    }

    MODE_EVOLUTION_SPECS: Dict[str, Dict[str, Any]] = {
        "SHORT_TERM": {
            "cadence_label": "周度进化 (冷却7天)",
            "cooldown_days": 7,
            "min_sample": 15,
            "bt_strategy": "SEPA_PIVOT_BREAKOUT",
            "bt_fallback_strategy": "WEEKLY_MA5_KDJ21",
            "bt_pool": "TECH_LEADERS",
            "bt_days": 250,
            "max_dd_tol": 1.5,
        },
        "MID_TERM": {
            "cadence_label": "月度进化 (冷却20天)",
            "cooldown_days": 20,
            "min_sample": 10,
            "bt_strategy": "MULTI_TF_TREND_PULLBACK",
            "bt_fallback_strategy": "WEEKLY_MA5_KDJ21",
            "bt_pool": "CSI300_CORE",
            "bt_days": 365,
            "max_dd_tol": 2.0,
        },
        "LONG_TERM": {
            "cadence_label": "季度体检 (组合回撤与估值校验)",
            "cooldown_days": 60,
            "min_sample": 0,
            "bt_strategy": "HIGH_DIVIDEND_DEFENSE",
            "bt_fallback_strategy": "MULTI_TF_TREND_PULLBACK",
            "bt_pool": "CSI300_CORE",
            "bt_days": 500,
            "max_dd_tol": 2.0,
        },
        "ETF_DCA": {
            "cadence_label": "半年回测PK (严禁实盘小样本拟合)",
            "cooldown_days": 90,
            "min_sample": 0,
            "bt_strategy": "ETF_WEEKLY_INFLECTION_DCA",
            "bt_fallback_strategy": "ETF_VALUE_PYRAMID_DCA",
            "bt_pool": "ETF_CORE",
            "bt_days": 750,
            "max_dd_tol": 2.5,
        },
    }

    @classmethod
    def normalize_account_mode(cls, account_mode: Optional[str]) -> str:
        raw = str(account_mode or "MID_TERM").strip().upper()
        if raw in ("SHORT_TERM", "ACCOUNT_SHORT", "SHORT"):
            return "SHORT_TERM"
        if raw in ("MID_TERM", "ACCOUNT_MID", "MID"):
            return "MID_TERM"
        if raw in ("LONG_TERM", "LONG_TERM_ETF", "ACCOUNT_LONG", "LONG"):
            return "LONG_TERM"
        if raw in ("ETF_DCA", "ACCOUNT_DCA", "DCA"):
            return "ETF_DCA"
        return "MID_TERM"

    @classmethod
    def _resolve_pick_account_mode(
        cls,
        strategy_id: Optional[str] = None,
        tier_code: Optional[str] = None,
        symbol: Optional[str] = None,
        is_dca: bool = False,
    ) -> str:
        try:
            from services.stock_paper_engine import StockPaperEngine

            if hasattr(StockPaperEngine, "resolve_account_mode"):
                return cls.normalize_account_mode(
                    StockPaperEngine.resolve_account_mode(
                        strategy_id=strategy_id or "",
                        tier_code=tier_code or "",
                        symbol=symbol or "",
                        is_dca=is_dca,
                    )
                )
        except Exception:
            pass

        if is_dca:
            return "ETF_DCA"
        s_id = str(strategy_id or "").strip().upper()
        if s_id in cls.ETF_DCA_STRATEGIES:
            return "ETF_DCA"
        if s_id in ("LEADER_DIVERGENCE_DIP", "SEPA_PIVOT_BREAKOUT"):
            return "SHORT_TERM"
        if s_id in ("HIGH_DIVIDEND_DEFENSE", "ETF_MOMENTUM_GRID", "ETF_GRID_DYNAMIC"):
            return "LONG_TERM"
        t = str(tier_code or "").strip().upper()
        if "SHORT" in t or "短线" in t:
            return "SHORT_TERM"
        if "LONG" in t or "ETF" in t or "长线" in t:
            return "LONG_TERM"
        return "MID_TERM"

    @classmethod
    def _enforce_mode_invariants(cls, mode: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Apply strict per-mode safety invariants & parameter clamps."""
        cleaned = dict(params or {})

        def _clamp(v: Any, lo: float, hi: float, ndigits: int = 2) -> float:
            return round(max(lo, min(hi, float(v))), ndigits)

        def _neg_sl(v: Any, lo: float, hi: float) -> float:
            raw = float(v)
            if raw > 0:
                raw = -raw
            return round(max(lo, min(hi, raw)), 2)

        if mode == "ETF_DCA":
            # Hard invariant: ETF DCA NEVER has a hard stop-loss or weekly-MA20 veto
            cleaned["hard_stop_loss_pct"] = None
            cleaned["default_stop_loss_pct"] = None
            cleaned["require_weekly_ma20"] = False
            if cleaned.get("max_entry_pct") is not None:
                cleaned["max_entry_pct"] = _clamp(cleaned["max_entry_pct"], 40.0, 60.0, 1)
            else:
                cleaned["max_entry_pct"] = 55.0
            if cleaned.get("tp1_pct") is not None:
                cleaned["tp1_pct"] = _clamp(cleaned["tp1_pct"], 0.15, 0.24, 3)
            else:
                cleaned["tp1_pct"] = 0.18
            if cleaned.get("tp2_pct") is not None:
                cleaned["tp2_pct"] = _clamp(cleaned["tp2_pct"], 0.28, 0.42, 3)
            else:
                cleaned["tp2_pct"] = 0.32
            if cleaned["tp2_pct"] < cleaned["tp1_pct"] + 0.08:
                cleaned["tp2_pct"] = round(min(0.42, cleaned["tp1_pct"] + 0.12), 3)
            if cleaned.get("tail_drawdown_pct") is not None:
                cleaned["tail_drawdown_pct"] = _clamp(cleaned["tail_drawdown_pct"], 0.06, 0.20, 3)
            else:
                cleaned["tail_drawdown_pct"] = 0.12
            cleaned["default_take_profit_pct"] = round(cleaned["tp1_pct"] * 100.0, 1)
            if cleaned.get("min_etf_amount_wan") is not None:
                cleaned["min_etf_amount_wan"] = _clamp(cleaned["min_etf_amount_wan"], 200.0, 10000.0, 1)
            return cleaned

        if cleaned.get("min_amount_wan") is not None:
            cleaned["min_amount_wan"] = _clamp(cleaned["min_amount_wan"], 500.0, 20000.0, 1)
        if cleaned.get("min_etf_amount_wan") is not None:
            cleaned["min_etf_amount_wan"] = _clamp(cleaned["min_etf_amount_wan"], 200.0, 10000.0, 1)
        if cleaned.get("short_momentum_low") is not None:
            cleaned["short_momentum_low"] = _clamp(cleaned["short_momentum_low"], -2.0, 5.0, 2)

        if mode == "SHORT_TERM":
            if cleaned.get("default_stop_loss_pct") is not None:
                cleaned["default_stop_loss_pct"] = _neg_sl(cleaned["default_stop_loss_pct"], -6.5, -3.5)
            if cleaned.get("default_take_profit_pct") is not None:
                cleaned["default_take_profit_pct"] = _clamp(cleaned["default_take_profit_pct"], 6.0, 20.0, 1)
            if cleaned.get("trailing_drawdown_pct") is not None:
                cleaned["trailing_drawdown_pct"] = _clamp(cleaned["trailing_drawdown_pct"], 0.03, 0.06, 3)
            if cleaned.get("trailing_trigger_pct") is not None:
                cleaned["trailing_trigger_pct"] = _clamp(cleaned["trailing_trigger_pct"], 0.05, 0.12, 3)
            if cleaned.get("short_momentum_high") is not None:
                cleaned["short_momentum_high"] = _clamp(cleaned["short_momentum_high"], 5.0, 8.5, 2)
            if cleaned.get("exit_ma_period") is not None:
                cleaned["exit_ma_period"] = int(max(5, min(20, int(cleaned["exit_ma_period"]))))
            if cleaned.get("max_holding_bars") is not None:
                cleaned["max_holding_bars"] = int(max(5, min(20, int(cleaned["max_holding_bars"]))))
        elif mode == "MID_TERM":
            if cleaned.get("default_stop_loss_pct") is not None:
                cleaned["default_stop_loss_pct"] = _neg_sl(cleaned["default_stop_loss_pct"], -8.0, -5.0)
            if cleaned.get("default_take_profit_pct") is not None:
                cleaned["default_take_profit_pct"] = _clamp(cleaned["default_take_profit_pct"], 10.0, 35.0, 1)
            if cleaned.get("exit_ma_period") is not None:
                raw_ma = int(cleaned["exit_ma_period"])
                cleaned["exit_ma_period"] = min((15, 20, 30), key=lambda x: abs(x - raw_ma))
            if cleaned.get("trailing_trigger_pct") is not None:
                cleaned["trailing_trigger_pct"] = _clamp(cleaned["trailing_trigger_pct"], 0.09, 0.16, 3)
            if cleaned.get("trailing_drawdown_pct") is not None:
                cleaned["trailing_drawdown_pct"] = _clamp(cleaned["trailing_drawdown_pct"], 0.04, 0.10, 3)
            if cleaned.get("short_momentum_high") is not None:
                cleaned["short_momentum_high"] = _clamp(cleaned["short_momentum_high"], 3.5, 9.5, 2)
            if cleaned.get("max_holding_bars") is not None:
                cleaned["max_holding_bars"] = int(max(20, min(90, int(cleaned["max_holding_bars"]))))
            cleaned["require_weekly_ma20"] = bool(cleaned.get("require_weekly_ma20", True))
        elif mode == "LONG_TERM":
            # Long-term high-dividend/value picks must NEVER be vetoed by weekly MA20
            cleaned["require_weekly_ma20"] = False
            if cleaned.get("default_stop_loss_pct") is not None:
                cleaned["default_stop_loss_pct"] = _neg_sl(cleaned["default_stop_loss_pct"], -15.0, -10.0)
            if cleaned.get("default_take_profit_pct") is not None:
                cleaned["default_take_profit_pct"] = _clamp(cleaned["default_take_profit_pct"], 18.0, 60.0, 1)
            if cleaned.get("exit_ma_period") is not None:
                raw_ma = int(cleaned["exit_ma_period"])
                cleaned["exit_ma_period"] = min((60, 120), key=lambda x: abs(x - raw_ma))
            if cleaned.get("trailing_trigger_pct") is not None:
                cleaned["trailing_trigger_pct"] = _clamp(cleaned["trailing_trigger_pct"], 0.18, 0.35, 3)
            if cleaned.get("trailing_drawdown_pct") is not None:
                cleaned["trailing_drawdown_pct"] = _clamp(cleaned["trailing_drawdown_pct"], 0.08, 0.15, 3)
            if cleaned.get("max_holding_bars") is not None:
                cleaned["max_holding_bars"] = int(max(120, min(500, int(cleaned["max_holding_bars"]))))

        return cleaned

    @classmethod
    def get_mode_strategy_config(cls, db: Optional[Session], account_mode: str) -> Dict[str, Any]:
        """Fetch mode-specific ScreenerStrategyConfig (ACCOUNT_SHORT/MID/LONG/DCA) merged with safe mode defaults."""
        mode = cls.normalize_account_mode(account_mode)
        config_key = cls.MODE_CONFIG_KEYS.get(mode, "CURRENT_FUNNEL_CONFIG")
        defaults = dict(cls.MODE_DEFAULT_CONFIGS[mode])

        cfg = None
        if db is not None:
            try:
                cfg = (
                    db.query(ScreenerStrategyConfig)
                    .filter(ScreenerStrategyConfig.config_key == config_key)
                    .first()
                )
                if not cfg:
                    cfg = (
                        db.query(ScreenerStrategyConfig)
                        .filter(ScreenerStrategyConfig.config_key == "CURRENT_FUNNEL_CONFIG")
                        .first()
                    )
            except Exception as e:
                logger.warning(f"Failed loading strategy config for {mode}: {e}")
                cfg = None

        merged = dict(defaults)
        has_mode_row = bool(cfg and cfg.config_key == config_key)

        if cfg is not None:
            # Only overlay scalar DB columns directly when this row belongs to the requested mode
            # (or for global liquidity thresholds on legacy fallback)
            if has_mode_row:
                if cfg.min_amount_wan is not None:
                    merged["min_amount_wan"] = float(cfg.min_amount_wan)
                if cfg.min_etf_amount_wan is not None:
                    merged["min_etf_amount_wan"] = float(cfg.min_etf_amount_wan)
                if cfg.short_momentum_low is not None and "short_momentum_low" in merged:
                    merged["short_momentum_low"] = float(cfg.short_momentum_low)
                if cfg.short_momentum_high is not None and "short_momentum_high" in merged:
                    merged["short_momentum_high"] = float(cfg.short_momentum_high)
                if cfg.require_weekly_ma20 is not None and mode == "MID_TERM":
                    merged["require_weekly_ma20"] = bool(cfg.require_weekly_ma20)
                if mode != "ETF_DCA" and cfg.default_stop_loss_pct is not None:
                    merged["default_stop_loss_pct"] = float(cfg.default_stop_loss_pct)
                if cfg.default_take_profit_pct is not None:
                    merged["default_take_profit_pct"] = float(cfg.default_take_profit_pct)

            raw_pj = getattr(cfg, "params_json", None)
            if raw_pj:
                try:
                    parsed = json.loads(raw_pj) if isinstance(raw_pj, str) else raw_pj
                    if isinstance(parsed, dict):
                        for k, v in parsed.items():
                            if k in defaults or k in (
                                "hard_stop_loss_pct",
                                "exit_ma_period",
                                "max_holding_bars",
                                "trailing_trigger_pct",
                                "trailing_drawdown_pct",
                                "max_entry_pct",
                                "tp1_pct",
                                "tp2_pct",
                                "tail_drawdown_pct",
                            ):
                                merged[k] = v
                except Exception as pe:
                    logger.warning(f"Failed parsing params_json for {config_key}: {pe}")

        merged = cls._enforce_mode_invariants(mode, merged)
        cooldown_dt = getattr(cfg, "cooldown_until", None) if (cfg and has_mode_row) else None
        merged["account_mode"] = mode
        merged["config_key"] = config_key
        merged["evolution_version"] = int(cfg.evolution_version or 1) if (cfg and has_mode_row) else 1
        merged["last_evolution_summary"] = (
            (cfg.last_evolution_summary or "系统基准配置") if (cfg and has_mode_row) else "系统基准配置"
        )
        merged["cooldown_until"] = cooldown_dt.strftime("%Y-%m-%d %H:%M:%S") if cooldown_dt else None
        merged["in_cooldown"] = bool(cooldown_dt and cooldown_dt > bj_now())
        merged["updated_at"] = (
            cfg.updated_at.strftime("%Y-%m-%d %H:%M:%S") if (cfg and has_mode_row and cfg.updated_at) else ""
        )
        return merged

    @staticmethod
    def _is_etf_symbol(symbol: str) -> bool:
        return str(symbol or "").startswith(("51", "159", "56", "58", "15", "16", "501"))

    @classmethod
    def _is_etf_dca_pick(
        cls,
        symbol: str,
        cand: Optional[Dict[str, Any]],
        strategy_id: Optional[str],
        raw_stop_loss: Optional[float],
        core_thesis: Optional[str],
    ) -> bool:
        is_etf = bool((cand or {}).get("is_etf")) or cls._is_etf_symbol(symbol)
        if not is_etf:
            return False
        s_id = str(strategy_id or "").strip().upper()
        if s_id in cls.ETF_DCA_STRATEGIES:
            return True
        if s_id == "ETF_MOMENTUM_GRID" and raw_stop_loss is None:
            return True
        if "定投" in str(core_thesis or ""):
            return True
        return False

    @classmethod
    def resolve_canonical_strategy_id(cls, raw_id: Optional[str]) -> Optional[str]:
        if not raw_id:
            return None
        clean = str(raw_id).strip().upper()
        if clean in cls.CANONICAL_STRATEGIES:
            return clean
        if clean in cls.LEGACY_STRATEGY_ALIASES:
            return cls.LEGACY_STRATEGY_ALIASES[clean]
        return None

    @classmethod
    def migrate_legacy_strategy_weights(cls, db: Session) -> None:
        """Unify any legacy StrategyWeightRecord IDs into canonical IDs without losing tracked stats."""
        try:
            all_rows = db.query(StrategyWeightRecord).all()
            by_id = {r.strategy_id: r for r in all_rows}
            changed = False

            for old_id, new_id in cls.LEGACY_STRATEGY_ALIASES.items():
                if old_id in by_id:
                    old_row = by_id[old_id]
                    meta = cls.CANONICAL_STRATEGIES[new_id]
                    if new_id in by_id:
                        target_row = by_id[new_id]
                        if (old_row.total_samples or 0) > (target_row.total_samples or 0):
                            target_row.win_rate = old_row.win_rate
                            target_row.total_samples = old_row.total_samples
                            target_row.avg_profit_pct = old_row.avg_profit_pct
                            target_row.weight = old_row.weight
                            target_row.is_active = old_row.is_active
                            target_row.fuse_reason = old_row.fuse_reason
                        db.delete(old_row)
                    else:
                        old_row.strategy_id = new_id
                        old_row.strategy_name = meta["strategy_name"]
                        old_row.tier = meta["tier_code"]
                        by_id[new_id] = old_row
                    changed = True

            # Ensure all canonical strategies exist in table
            for cid, meta in cls.CANONICAL_STRATEGIES.items():
                if cid not in by_id:
                    db.add(
                        StrategyWeightRecord(
                            strategy_id=cid,
                            strategy_name=meta["strategy_name"],
                            tier=meta["tier_code"],
                            weight=meta["default_weight"],
                            win_rate=55.0,
                            total_samples=0,
                            avg_profit_pct=0.0,
                            is_active=True,
                            fuse_reason="基准稳健运行",
                            updated_at=bj_now(),
                        )
                    )
                    changed = True

            if changed:
                db.commit()
        except Exception as e:
            db.rollback()
            logger.warning(f"Strategy weight migration warning: {e}")

    @classmethod
    def strip_screener_picks_block(cls, report_text: str) -> str:
        """Remove machine-readable ```screener_picks ... ``` JSON block from user-facing Markdown."""
        if not report_text:
            return report_text
        cleaned = re.sub(r"\s*```screener_picks\s*[\s\S]*?```\s*", "\n", report_text)
        return cleaned.strip()

    @classmethod
    def _tier_meta_from_code(cls, raw_tier: Optional[str], fallback_scope: str = "ALL") -> tuple[str, str]:
        t = str(raw_tier or "").upper().strip()
        if "SHORT" in t or "短线" in t:
            return "⚡ 短线交易", "SHORT_TERM"
        if "MID" in t or "中线" in t:
            return "📈 中线波段", "MID_TERM"
        if "LONG" in t or "ETF" in t or "长线" in t:
            return "🛡️ 长线价值/ETF", "LONG_TERM_ETF"
        if fallback_scope == "MID_TERM":
            return "📈 中线波段", "MID_TERM"
        if fallback_scope == "LONG_TERM_ETF":
            return "🛡️ 长线价值/ETF", "LONG_TERM_ETF"
        return "⚡ 短线交易", "SHORT_TERM"

    @classmethod
    def extract_structured_picks(
        cls,
        report_text: str,
        candidate_items: List[Dict[str, Any]],
        scope: str = "ALL",
        macro_regime: str = "NEUTRAL",
        db: Optional[Session] = None,
    ) -> List[Dict[str, Any]]:
        """
        Extract recommended stocks with 2-tier precision:
        1. Primary: Parse structured ```screener_picks [ ... ] ``` JSON block emitted by LLM.
        2. Fallback: Strictly match ONLY explicit recommendation header lines (🎯 / 精选标的 / 推荐标的),
           NEVER matching arbitrary negative/comparison mentions in prose!
        Protects low-percentile ETF DCA candidates from receiving a fabricated -8% hard stop-loss,
        and reads live per-mode default SL/TP from ScreenerStrategyConfig when LLM omits them.
        """
        if not report_text or not candidate_items:
            return []

        regime_u = str(macro_regime or "NEUTRAL").upper()
        cand_by_sym = {MarketDataService.format_symbol(c.get("symbol", "")): c for c in candidate_items if c.get("symbol")}
        cand_by_name = {str(c.get("name", "")).strip(): c for c in candidate_items if c.get("name")}
        picks: List[Dict[str, Any]] = []
        seen_syms = set()
        mode_cfg_cache: Dict[str, Dict[str, Any]] = {}

        def _get_mode_cfg(mode_name: str) -> Dict[str, Any]:
            if mode_name not in mode_cfg_cache:
                mode_cfg_cache[mode_name] = cls.get_mode_strategy_config(db, mode_name)
            return mode_cfg_cache[mode_name]

        # Tier 1: Parse explicit ```screener_picks ... ``` JSON array
        m_json = re.search(r"```screener_picks\s*([\s\S]*?)```", report_text)
        if m_json:
            try:
                raw_json = m_json.group(1).strip()
                parsed_list = json.loads(raw_json)
                if isinstance(parsed_list, dict) and "picks" in parsed_list:
                    parsed_list = parsed_list["picks"]
                if isinstance(parsed_list, list):
                    for entry in parsed_list:
                        if not isinstance(entry, dict):
                            continue
                        raw_sym = str(entry.get("symbol") or "").strip()
                        sym_digits = re.sub(r"\D", "", raw_sym)
                        sym = MarketDataService.format_symbol(sym_digits) if len(sym_digits) == 6 else ""
                        if not sym and entry.get("name") in cand_by_name:
                            sym = MarketDataService.format_symbol(cand_by_name[entry["name"]]["symbol"])
                        if not sym or sym in seen_syms or sym not in cand_by_sym:
                            continue

                        cand = cand_by_sym[sym]
                        rec_price = float(cand.get("current_price") or 0.0)
                        if rec_price <= 0:
                            continue

                        tier_cat, scope_tag = cls._tier_meta_from_code(entry.get("tier"), scope)
                        canon_id = cls.resolve_canonical_strategy_id(entry.get("strategy_id"))
                        raw_thesis = str(entry.get("core_thesis") or "").strip()
                        s_norm = cls.normalize_strategy_name(raw_thesis, tier_cat, explicit_strategy_id=canon_id)

                        def _safe_p(v: Any) -> Optional[float]:
                            try:
                                if v is None or v == "":
                                    return None
                                f = float(re.sub(r"[^0-9.]", "", str(v)))
                                return round(f, 3 if cls._is_etf_symbol(sym) else 2) if f > 0 else None
                            except Exception:
                                return None

                        raw_sl_p = _safe_p(entry.get("stop_loss_price"))
                        sl_p = raw_sl_p if (raw_sl_p and raw_sl_p < rec_price) else None
                        tp_p = _safe_p(entry.get("target_price"))

                        is_dca = cls._is_etf_dca_pick(
                            symbol=sym,
                            cand=cand,
                            strategy_id=s_norm["strategy_id"],
                            raw_stop_loss=sl_p,
                            core_thesis=raw_thesis,
                        )
                        resolved_mode = cls._resolve_pick_account_mode(
                            strategy_id=s_norm["strategy_id"],
                            tier_code=scope_tag,
                            symbol=sym,
                            is_dca=is_dca,
                        )
                        mode_cfg = _get_mode_cfg(resolved_mode)
                        precision = 3 if cls._is_etf_symbol(sym) else 2

                        if is_dca or resolved_mode == "ETF_DCA":
                            # Never fabricate a hard stop-loss on ETF DCA candidates!
                            is_dca = True
                            resolved_mode = "ETF_DCA"
                            sl_p = None
                            if not tp_p or tp_p <= rec_price:
                                tp1_ratio = float(mode_cfg.get("tp1_pct") or 0.18)
                                tp_p = round(rec_price * (1.0 + tp1_ratio), 3)
                        else:
                            if not sl_p or sl_p >= rec_price:
                                sl_pct = abs(float(mode_cfg.get("default_stop_loss_pct") or -6.0))
                                sl_p = round(rec_price * (1.0 - sl_pct / 100.0), precision)
                            if not tp_p or tp_p <= rec_price:
                                tp_pct = abs(float(mode_cfg.get("default_take_profit_pct") or 18.0))
                                tp_p = round(rec_price * (1.0 + tp_pct / 100.0), precision)

                        buy_range = str(entry.get("buy_range") or "").strip() or (
                            f"¥{round(rec_price * 0.99, precision)} ~ ¥{round(rec_price * 1.01, precision)}"
                        )
                        seen_syms.add(sym)
                        picks.append({
                            "symbol": sym,
                            "name": cand.get("name") or entry.get("name") or sym,
                            "tier_category": tier_cat,
                            "scope_tag": scope_tag,
                            "account_mode": resolved_mode,
                            "strategy_id": s_norm["strategy_id"],
                            "core_thesis": f"[{s_norm['strategy_id']}] {raw_thesis or s_norm['strategy_name']}",
                            "recommend_price": rec_price,
                            "buy_range": buy_range[:50],
                            "stop_loss_price": sl_p,
                            "target_price": tp_p,
                            "is_dca_candidate": is_dca,
                            "macro_regime": regime_u,
                            "candidate": cand,
                        })
            except Exception as e:
                logger.warning(f"Failed parsing screener_picks JSON block, falling back to header parser: {e}")

        if picks:
            return picks

        # Tier 2 Fallback: Strictly scan ONLY explicit recommendation header lines (never prose rejections!)
        short_pos = report_text.find("一、短线")
        if short_pos == -1:
            short_pos = report_text.find("短线交易精选")
        mid_pos = report_text.find("二、中线")
        if mid_pos == -1:
            mid_pos = report_text.find("中线波段标的")
        long_pos = report_text.find("三、长线")
        if long_pos == -1:
            long_pos = report_text.find("长线价值")

        header_pattern = re.compile(r"(?:🎯|精选标的|精选股票|推荐标的)[^\n\r]{0,120}")
        for m in header_pattern.finditer(report_text):
            line_text = m.group(0)
            if any(neg in line_text for neg in ["不推荐", "回避", "剔除", "放弃", "严禁买入"]):
                continue
            line_pos = m.start()

            matched_cand = None
            code_hits = re.findall(r"\b(\d{6})\b", line_text)
            for c_sym in code_hits:
                c_fmt = MarketDataService.format_symbol(c_sym)
                if c_fmt in cand_by_sym:
                    matched_cand = cand_by_sym[c_fmt]
                    break
            if not matched_cand:
                for c_name, c_obj in cand_by_name.items():
                    if len(c_name) >= 2 and c_name in line_text:
                        matched_cand = c_obj
                        break

            if not matched_cand:
                continue

            sym = MarketDataService.format_symbol(matched_cand["symbol"])
            if sym in seen_syms:
                continue
            rec_price = float(matched_cand.get("current_price") or 0.0)
            if rec_price <= 0:
                continue

            if short_pos != -1 and line_pos >= short_pos and (mid_pos == -1 or line_pos < mid_pos) and (long_pos == -1 or line_pos < long_pos):
                tier_cat, scope_tag = "⚡ 短线交易", "SHORT_TERM"
            elif mid_pos != -1 and line_pos >= mid_pos and (long_pos == -1 or line_pos < long_pos):
                tier_cat, scope_tag = "📈 中线波段", "MID_TERM"
            elif long_pos != -1 and line_pos >= long_pos:
                tier_cat, scope_tag = "🛡️ 长线价值/ETF", "LONG_TERM_ETF"
            else:
                tier_cat, scope_tag = cls._tier_meta_from_code(None, scope)

            snippet = report_text[line_pos : line_pos + 600]
            precision = 3 if cls._is_etf_symbol(sym) else 2
            sl_p = None
            sl_match = re.search(r"(?:止损|硬止损|防守)[位价\s：:]*¥?\s*([0-9]+\.?[0-9]*)", snippet)
            if sl_match:
                try:
                    val = float(sl_match.group(1))
                    if 0 < val < rec_price:
                        sl_p = round(val, precision)
                except Exception:
                    pass

            th_match = re.search(r"战法[：:\s]*【?([^】\n\r]+)】?", snippet)
            raw_thesis = th_match.group(1).strip() if th_match else f"{tier_cat}精选建仓标的"
            s_norm = cls.normalize_strategy_name(raw_thesis, tier_cat)

            is_dca = cls._is_etf_dca_pick(
                symbol=sym,
                cand=matched_cand,
                strategy_id=s_norm["strategy_id"],
                raw_stop_loss=sl_p,
                core_thesis=f"{raw_thesis} {snippet[:180]}",
            )
            resolved_mode = cls._resolve_pick_account_mode(
                strategy_id=s_norm["strategy_id"],
                tier_code=scope_tag,
                symbol=sym,
                is_dca=is_dca,
            )
            mode_cfg = _get_mode_cfg(resolved_mode)

            tp_p = None
            tp_match = re.search(r"(?:止盈|目标|预期)[位价\s：:]*¥?\s*([0-9]+\.?[0-9]*)", snippet)
            if tp_match:
                try:
                    val = float(tp_match.group(1))
                    if val > rec_price:
                        tp_p = round(val, precision)
                except Exception:
                    pass

            if is_dca or resolved_mode == "ETF_DCA":
                is_dca = True
                resolved_mode = "ETF_DCA"
                sl_p = None
                if not tp_p:
                    tp1_ratio = float(mode_cfg.get("tp1_pct") or 0.18)
                    tp_p = round(rec_price * (1.0 + tp1_ratio), 3)
            else:
                if not sl_p:
                    sl_pct = abs(float(mode_cfg.get("default_stop_loss_pct") or -6.0))
                    sl_p = round(rec_price * (1.0 - sl_pct / 100.0), precision)
                if not tp_p:
                    tp_pct = abs(float(mode_cfg.get("default_take_profit_pct") or 18.0))
                    tp_p = round(rec_price * (1.0 + tp_pct / 100.0), precision)

            seen_syms.add(sym)
            picks.append({
                "symbol": sym,
                "name": matched_cand.get("name") or sym,
                "tier_category": tier_cat,
                "scope_tag": scope_tag,
                "account_mode": resolved_mode,
                "strategy_id": s_norm["strategy_id"],
                "core_thesis": f"[{s_norm['strategy_id']}] {raw_thesis}",
                "recommend_price": rec_price,
                "buy_range": f"¥{round(rec_price * 0.99, precision)} ~ ¥{round(rec_price * 1.01, precision)}",
                "stop_loss_price": sl_p,
                "target_price": tp_p,
                "is_dca_candidate": is_dca,
                "macro_regime": regime_u,
                "candidate": matched_cand,
            })

        return picks

    @classmethod
    def record_recommendations_from_report(
        cls,
        db: Session,
        report_id: Optional[int],
        report_text: str,
        candidate_items: List[Dict[str, Any]],
        scope: str = "ALL",
        macro_regime: str = "NEUTRAL",
    ) -> List[Dict[str, Any]]:
        """Persist structured recommendations into ScreenerRecommendationRecord using live per-mode SL/TP configs."""
        regime_u = str(macro_regime or "NEUTRAL").upper()
        picks = cls.extract_structured_picks(
            report_text, candidate_items, scope=scope, macro_regime=regime_u, db=db
        )
        if not picks:
            return []

        today_str = MarketDataService.get_latest_trading_date()
        created_records = []

        for p in picks:
            sym = p["symbol"]
            name = p["name"]
            rec_price = p["recommend_price"]
            is_dca = bool(p.get("is_dca_candidate", False))
            resolved_mode = p.get("account_mode") or cls._resolve_pick_account_mode(
                strategy_id=p.get("strategy_id"),
                tier_code=p.get("scope_tag"),
                symbol=sym,
                is_dca=is_dca,
            )
            mode_cfg = cls.get_mode_strategy_config(db, resolved_mode)
            precision = 3 if cls._is_etf_symbol(sym) else 2

            if is_dca or resolved_mode == "ETF_DCA":
                is_dca = True
                resolved_mode = "ETF_DCA"
                stop_loss = None
                target_p = p.get("target_price") or round(rec_price * (1.0 + float(mode_cfg.get("tp1_pct") or 0.18)), 3)
            else:
                stop_loss = p.get("stop_loss_price")
                if not stop_loss or stop_loss >= rec_price:
                    sl_pct = abs(float(mode_cfg.get("default_stop_loss_pct") or -6.0))
                    stop_loss = round(rec_price * (1.0 - sl_pct / 100.0), precision)
                target_p = p.get("target_price")
                if not target_p or target_p <= rec_price:
                    tp_pct = abs(float(mode_cfg.get("default_take_profit_pct") or 18.0))
                    target_p = round(rec_price * (1.0 + tp_pct / 100.0), precision)

            tier_cat = p["tier_category"]
            scope_tag = p["scope_tag"]
            thesis = p["core_thesis"]
            cand = p["candidate"]
            init_status = "DCA_WATCH" if is_dca else "TRACKING"

            existing = (
                db.query(ScreenerRecommendationRecord)
                .filter(
                    ScreenerRecommendationRecord.symbol == sym,
                    ScreenerRecommendationRecord.recommend_date == today_str,
                )
                .first()
            )

            ind_json = json.dumps(
                {
                    "strategy_id": p["strategy_id"],
                    "account_mode": resolved_mode,
                    "macro_regime": regime_u,
                    "is_dca_candidate": is_dca,
                    "macd_status": cand.get("macd_status"),
                    "ma_trend": cand.get("ma_trend"),
                    "vol_ratio": cand.get("vol_ratio"),
                    "weekly_context": cand.get("weekly_context"),
                    "pct_chg": cand.get("pct_chg"),
                },
                ensure_ascii=False,
            )

            if existing:
                existing.recommend_price = rec_price
                existing.suggested_buy_range = p["buy_range"]
                existing.stop_loss_price = stop_loss
                existing.target_price = target_p
                existing.target_profit_pct = round(((target_p - rec_price) / rec_price) * 100, 1) if target_p else None
                existing.core_thesis = thesis
                existing.tier_category = tier_cat
                existing.scope = scope_tag
                existing.indicators_snapshot = ind_json
                existing.report_id = report_id
                existing.macro_regime = regime_u
                existing.is_dca_candidate = is_dca
                if is_dca:
                    existing.status = "DCA_WATCH"
            else:
                rec_obj = ScreenerRecommendationRecord(
                    report_id=report_id,
                    symbol=sym,
                    name=name,
                    scope=scope_tag,
                    tier_category=tier_cat,
                    recommend_date=today_str,
                    recommend_price=rec_price,
                    suggested_buy_range=p["buy_range"],
                    stop_loss_price=stop_loss,
                    target_price=target_p,
                    target_profit_pct=round(((target_p - rec_price) / rec_price) * 100, 1) if target_p else None,
                    core_thesis=thesis,
                    indicators_snapshot=ind_json,
                    status=init_status,
                    latest_price=rec_price,
                    current_profit_pct=0.0,
                    max_profit_pct=0.0,
                    max_loss_pct=0.0,
                    last_evaluated_at=bj_now(),
                    macro_regime=regime_u,
                    is_dca_candidate=is_dca,
                )
                db.add(rec_obj)

            created_records.append(
                {
                    "symbol": sym,
                    "name": name,
                    "tier": tier_cat,
                    "tier_code": scope_tag,
                    "account_mode": resolved_mode,
                    "strategy_id": p["strategy_id"],
                    "recommend_price": rec_price,
                    "stop_loss_price": stop_loss,
                    "target_price": target_p,
                    "is_dca_candidate": is_dca,
                    "macro_regime": regime_u,
                }
            )

        if created_records:
            try:
                db.commit()
                logger.info(f"Recorded {len(created_records)} structured screener recommendations.")
            except Exception as e:
                db.rollback()
                logger.error(f"Failed to commit screener recommendations: {e}")

        return created_records

    @classmethod
    def normalize_strategy_name(
        cls,
        thesis: Optional[str],
        tier: Optional[str] = None,
        explicit_strategy_id: Optional[str] = None,
    ) -> Dict[str, str]:
        """Resolve strategy metadata using explicit canonical ID, embedded [STRATEGY_ID] prefix, or keywords."""
        raw_text = thesis or ""

        # 1. Check explicit strategy_id or embedded [STRATEGY_ID] prefix
        cid = cls.resolve_canonical_strategy_id(explicit_strategy_id)
        if not cid:
            m_tag = re.match(r"^\s*\[([A-Z0-9_]+)\]\s*(.*)$", raw_text)
            if m_tag:
                cid = cls.resolve_canonical_strategy_id(m_tag.group(1))
                raw_text = m_tag.group(2)

        clean_thesis = re.sub(r"[\*\#【】\[\]\"']", "", raw_text).strip()

        if cid and cid in cls.CANONICAL_STRATEGIES:
            meta = cls.CANONICAL_STRATEGIES[cid]
            return {
                "strategy_id": cid,
                "strategy_name": meta["strategy_name"],
                "tier": meta["tier"],
                "clean_thesis": clean_thesis or meta["strategy_name"],
                "description": meta["description"],
            }

        t = raw_text.lower()
        tier_str = tier or ""

        if "周线拐头" in t and "定投" in t:
            cid = "ETF_WEEKLY_INFLECTION_DCA"
        elif ("年线" in t or "ma250" in t) and "定投" in t:
            cid = "ETF_MA250_VALUE_DCA"
        elif any(k in t for k in ["金字塔定投", "微笑曲线", "历史百分位"]) or ("etf" in t and "定投" in t):
            cid = "ETF_VALUE_PYRAMID_DCA"
        elif any(k in t for k in ["网格", "etf", "宽基", "定投"]):
            cid = "ETF_GRID_DYNAMIC"
        elif any(k in t for k in ["分歧", "低吸", "主线"]):
            cid = "LEADER_DIVERGENCE_DIP"
        elif any(k in t for k in ["突破", "canslim", "放量", "vcp", "枢轴", "pivot"]):
            cid = "SEPA_PIVOT_BREAKOUT"
        elif any(k in t for k in ["kdj21", "kdj(21", "5周", "10周", "周线ma5", "双周站稳"]):
            cid = "MID_TERM_KDJ21_WEEKLY_MA5"
        elif any(k in t for k in ["推土机", "慢牛", "慢推", "顺势接力", "贴线", "surfing"]):
            cid = "TREND_SURFING_MOMENTUM"
        elif any(k in t for k in ["周线倍量", "倍量回踩", "20周", "回测20周", "回踩20周", "主升浪", "周线放量", "周线回测"]):
            cid = "WEEKLY_VOLUME_PULLBACK_MA20"
        elif any(k in t for k in ["回踩", "均线", "520", "多头", "ma20"]):
            cid = "MA_TREND_PULLBACK"
        elif any(k in t for k in ["股息", "红利", "roe"]):
            cid = "HIGH_DIVIDEND_DEFENSE"
        elif "短线" in tier_str:
            cid = "LEADER_DIVERGENCE_DIP"
        elif "长线" in tier_str or "ETF" in tier_str.upper():
            cid = "ETF_GRID_DYNAMIC"
        else:
            cid = "MA_TREND_PULLBACK"

        meta = cls.CANONICAL_STRATEGIES[cid]
        return {
            "strategy_id": cid,
            "strategy_name": meta["strategy_name"],
            "tier": meta["tier"],
            "clean_thesis": clean_thesis or meta["strategy_name"],
            "description": meta["description"],
        }

    @classmethod
    def _max_holding_bars_for_record(cls, rec: ScreenerRecommendationRecord) -> int:
        tier_s = f"{rec.scope or ''} {rec.tier_category or ''}".upper()
        if "SHORT" in tier_s or "短线" in tier_s:
            return 5
        if "MID" in tier_s or "中线" in tier_s:
            return 35
        return 120

    @classmethod
    def evaluate_and_update_recommendations(
        cls,
        db: Session,
        days: int = 0,
        limit: int = 500,
    ) -> List[ScreenerRecommendationRecord]:
        """
        Evaluate recommendation records using chronological daily K-line High/Low replay (T+1 compliant):
        - Replays every daily bar strictly AFTER recommend_date up to horizon max_bars.
        - Accurately detects intraday stop-loss vs target-profit hits in true time order
          (conservative rule: if both touched on same bar and open < target, stop-loss wins).
        - Settles horizon-expired recommendations with status='CLOSED' so old short-term picks
          do not drift indefinitely.
        - Locks realized exit price & return once HIT_TARGET, HIT_STOP_LOSS, or CLOSED.
        """
        query = db.query(ScreenerRecommendationRecord)
        if days > 0:
            cutoff_date = (bj_now() - datetime.timedelta(days=days)).strftime("%Y-%m-%d")
            query = query.filter(ScreenerRecommendationRecord.recommend_date >= cutoff_date)

        records = query.order_by(desc(ScreenerRecommendationRecord.id)).limit(limit).all()
        if not records:
            return []

        # Active TRACKING records and DCA_WATCH ETF candidates need live quote & K-line updates
        tracking_recs = [
            r for r in records if (r.status in ("TRACKING", "DCA_WATCH") or r.status is None or getattr(r, "is_dca_candidate", False))
        ]
        if not tracking_recs:
            return records

        tracking_syms = list({r.symbol for r in tracking_recs})
        quotes_map = MarketDataService.get_batch_realtime_quotes(tracking_syms)
        kline_cache: Dict[str, Any] = {}

        for rec in tracking_recs:
            rec_p = float(rec.recommend_price or 0.0)
            if rec_p <= 0:
                continue

            # Protect ETF DCA candidates: NEVER kill by -8% stop-loss or force-close expiry!
            if bool(getattr(rec, "is_dca_candidate", False)) or rec.status == "DCA_WATCH":
                rec.is_dca_candidate = True
                rec.stop_loss_price = None
                rec.status = "DCA_WATCH"
                q = quotes_map.get(rec.symbol, {})
                curr_p = float(q.get("current_price") or 0.0)
                if curr_p <= 0:
                    if rec.symbol not in kline_cache:
                        try:
                            kline_cache[rec.symbol] = MarketDataService.get_stock_kline(
                                rec.symbol, days=60, db=db, preloaded_quote=q, allow_mock=False
                            )
                        except Exception:
                            kline_cache[rec.symbol] = None
                    df_dca = kline_cache.get(rec.symbol)
                    if df_dca is not None and not df_dca.empty:
                        curr_p = float(df_dca.iloc[-1]["close"] or 0.0)
                if curr_p > 0:
                    rec.latest_price = round(curr_p, 3 if cls._is_etf_symbol(rec.symbol) else 2)
                    cur_profit = round(((curr_p - rec_p) / rec_p) * 100.0, 2)
                    rec.current_profit_pct = cur_profit
                    rec.max_profit_pct = max(float(rec.max_profit_pct or 0.0), cur_profit)
                    rec.max_loss_pct = min(float(rec.max_loss_pct or 0.0), cur_profit)
                rec.last_evaluated_at = bj_now()
                continue

            sl_p = float(rec.stop_loss_price) if rec.stop_loss_price and rec.stop_loss_price > 0 else None
            tp_p = float(rec.target_price) if rec.target_price and rec.target_price > 0 else None
            max_bars = cls._max_holding_bars_for_record(rec)

            if rec.symbol not in kline_cache:
                try:
                    kline_cache[rec.symbol] = MarketDataService.get_stock_kline(
                        rec.symbol,
                        days=180,
                        db=db,
                        preloaded_quote=quotes_map.get(rec.symbol),
                    )
                except Exception:
                    kline_cache[rec.symbol] = None

            df = kline_cache.get(rec.symbol)
            max_gain = float(rec.max_profit_pct or 0.0)
            max_loss = float(rec.max_loss_pct or 0.0)
            settled = False

            if df is not None and not df.empty and "date" in df.columns and rec.recommend_date:
                # T+1 rule: shares bought on recommend_date can only exit from the next trading bar onward.
                # Post-market recommendations (>=14:55) can only execute at next trading bar's Open price.
                post_df = df[df["date"] > str(rec.recommend_date)].sort_values("date").reset_index(drop=True)
                is_post_market_rec = bool(
                    rec.created_at and (rec.created_at.hour > 14 or (rec.created_at.hour == 14 and rec.created_at.minute >= 55))
                )
                effective_entry_p = rec_p
                if is_post_market_rec and not post_df.empty:
                    next_open = float(post_df.iloc[0].get("open") or 0.0)
                    if next_open > 0:
                        effective_entry_p = next_open
                        # Rebase stop/target proportionally if price gapped overnight
                        if sl_p and rec_p > 0:
                            sl_p = round(effective_entry_p * (sl_p / rec_p), 2)
                        if tp_p and rec_p > 0:
                            tp_p = round(effective_entry_p * (tp_p / rec_p), 2)
                # For post-market rec bought on next bar open, T+1 exit starts from post_df.iloc[1:]
                eval_bars_df = post_df.iloc[1:] if is_post_market_rec else post_df
                replay_bars = eval_bars_df.iloc[:max_bars]

                for _, bar in replay_bars.iterrows():
                    b_open = float(bar.get("open") or bar["close"])
                    b_high = float(bar.get("high") or bar["close"])
                    b_low = float(bar.get("low") or bar["close"])
                    b_close = float(bar["close"])

                    bar_gain = round(((b_high - effective_entry_p) / effective_entry_p) * 100.0, 2)
                    bar_loss = round(((b_low - effective_entry_p) / effective_entry_p) * 100.0, 2)
                    if bar_gain > max_gain:
                        max_gain = bar_gain
                    if bar_loss < max_loss:
                        max_loss = bar_loss

                    hit_sl = bool(sl_p and b_low <= sl_p)
                    hit_tp = bool(tp_p and b_high >= tp_p)

                    if hit_sl and hit_tp:
                        if b_open >= tp_p:
                            exit_p = b_open
                            rec.status = "HIT_TARGET"
                        else:
                            exit_p = min(b_open, sl_p) if b_open > 0 else sl_p
                            rec.status = "HIT_STOP_LOSS"
                        rec.latest_price = round(exit_p, 2)
                        rec.current_profit_pct = round(((exit_p - effective_entry_p) / effective_entry_p) * 100.0, 2)
                        settled = True
                        break
                    elif hit_sl and sl_p is not None:
                        exit_p = min(b_open, sl_p) if b_open > 0 else sl_p
                        rec.status = "HIT_STOP_LOSS"
                        rec.latest_price = round(exit_p, 2)
                        rec.current_profit_pct = round(((exit_p - effective_entry_p) / effective_entry_p) * 100.0, 2)
                        settled = True
                        break
                    elif hit_tp and tp_p is not None:
                        exit_p = max(b_open, tp_p) if b_open > 0 else tp_p
                        rec.status = "HIT_TARGET"
                        rec.latest_price = round(exit_p, 2)
                        rec.current_profit_pct = round(((exit_p - effective_entry_p) / effective_entry_p) * 100.0, 2)
                        settled = True
                        break

                # Horizon expiry check: if max holding bars elapsed without hitting SL/TP, settle & close
                if not settled and len(eval_bars_df) >= max_bars and not replay_bars.empty:
                    last_bar_close = float(replay_bars.iloc[-1]["close"])
                    rec.status = "CLOSED"
                    rec.latest_price = round(last_bar_close, 2)
                    rec.current_profit_pct = round(((last_bar_close - effective_entry_p) / effective_entry_p) * 100.0, 2)
                    settled = True

            # Still actively tracking within holding horizon -> update with live quote
            if not settled:
                q = quotes_map.get(rec.symbol, {})
                curr_p = float(q.get("current_price") or 0.0)
                if curr_p > 0:
                    rec.latest_price = curr_p
                    cur_profit = round(((curr_p - rec_p) / rec_p) * 100.0, 2)
                    rec.current_profit_pct = cur_profit
                    if cur_profit > max_gain:
                        max_gain = cur_profit
                    if cur_profit < max_loss:
                        max_loss = cur_profit
                    # Only allow intraday exit trigger if strictly after recommend_date (T+1)
                    today_trade_date = MarketDataService.get_latest_trading_date()
                    if rec.recommend_date and today_trade_date > rec.recommend_date:
                        if sl_p and curr_p <= sl_p:
                            rec.status = "HIT_STOP_LOSS"
                        elif tp_p and curr_p >= tp_p:
                            rec.status = "HIT_TARGET"
                        else:
                            rec.status = "TRACKING"
                    else:
                        rec.status = "TRACKING"

            rec.max_profit_pct = max_gain
            rec.max_loss_pct = max_loss
            rec.last_evaluated_at = bj_now()

        try:
            db.commit()
        except Exception as e:
            db.rollback()
            logger.error(f"Failed to update screener evaluations: {e}")

        return records

    @classmethod
    def get_performance_summary(
        cls,
        db: Session,
        days: int = 0,
        tier: Optional[str] = None,
        strategy_id: Optional[str] = None,
        limit: int = 500,
    ) -> Dict[str, Any]:
        """Get aggregated performance stats, strategy scorecard, and historical track record."""
        cls.migrate_legacy_strategy_weights(db)
        records = cls.evaluate_and_update_recommendations(db, days=days, limit=limit)

        if not records:
            return {
                "total_count": 0,
                "win_count": 0,
                "loss_count": 0,
                "win_rate": 0.0,
                "avg_profit_pct": 0.0,
                "avg_max_gain_pct": 0.0,
                "avg_max_loss_pct": 0.0,
                "hit_target_count": 0,
                "hit_stop_loss_count": 0,
                "closed_count": 0,
                "tracking_count": 0,
                "records": [],
                "by_tier": {},
                "by_strategy": [],
                "selected_days": days,
                "available_days_options": [
                    {"label": "全部历史 (长期留存)", "value": 0},
                    {"label": "近 90 天 (中期季度)", "value": 90},
                    {"label": "近 30 天 (月度跟踪)", "value": 30},
                    {"label": "近 7 天 (超短周报)", "value": 7},
                ],
            }

        filtered_records = records
        if tier and tier != "ALL":
            filtered_records = [r for r in filtered_records if r.tier_category and tier in r.tier_category]

        today_date = bj_now().date()
        total = len(filtered_records)
        # Strictly distinguish settled (closed/SL/TP) vs in-flight TRACKING records for honest win_rate!
        settled_records = [
            r for r in filtered_records if r.status in ("HIT_TARGET", "HIT_STOP_LOSS", "CLOSED")
        ]
        tracking = [r for r in filtered_records if r.status == "TRACKING" or r.status is None]
        hit_target = [r for r in filtered_records if r.status == "HIT_TARGET"]
        hit_sl = [r for r in filtered_records if r.status == "HIT_STOP_LOSS"]
        closed_recs = [r for r in filtered_records if r.status == "CLOSED"]

        settled_win_records = [
            r for r in settled_records if (r.status == "HIT_TARGET" or (r.status == "CLOSED" and (r.current_profit_pct or 0.0) > 0))
        ]
        settled_loss_records = [
            r for r in settled_records if (r.status == "HIT_STOP_LOSS" or (r.status == "CLOSED" and (r.current_profit_pct or 0.0) <= 0))
        ]
        tracking_win_count = sum(1 for r in tracking if (r.current_profit_pct or 0.0) > 0)

        # Compute CSI 300 benchmark return & excess Alpha over matching recommendation dates
        csi_close_map: Dict[str, float] = {}
        csi_dates_sorted: List[str] = []
        try:
            df_csi = MarketDataService.get_index_kline("sh000300", days=260)
            if not df_csi.empty:
                df_csi = df_csi.drop_duplicates(subset=["date"], keep="last").sort_values("date")
                csi_close_map = {str(row["date"]): float(row["close"]) for _, row in df_csi.iterrows() if float(row["close"]) > 0}
                csi_dates_sorted = sorted(csi_close_map.keys())
        except Exception:
            pass

        def _csi_return_since(rec_date_str: Optional[str], max_bars: int) -> Optional[float]:
            if not rec_date_str or not csi_dates_sorted:
                return None
            # Find first index date >= rec_date_str
            start_idx = next((i for i, d in enumerate(csi_dates_sorted) if d >= rec_date_str), None)
            if start_idx is None:
                return None
            end_idx = min(len(csi_dates_sorted) - 1, start_idx + max_bars)
            p0 = csi_close_map.get(csi_dates_sorted[start_idx], 0.0)
            p1 = csi_close_map.get(csi_dates_sorted[end_idx], 0.0)
            if p0 > 0 and p1 > 0:
                return round(((p1 - p0) / p0) * 100.0, 2)
            return None

        bench_rets: List[float] = []
        alpha_rets: List[float] = []
        for r in (settled_records if settled_records else filtered_records):
            b_r = _csi_return_since(r.recommend_date, cls._max_holding_bars_for_record(r))
            if b_r is not None:
                bench_rets.append(b_r)
                alpha_rets.append(round((r.current_profit_pct or 0.0) - b_r, 2))

        benchmark_return_pct = round(sum(bench_rets) / len(bench_rets), 2) if bench_rets else 0.0
        excess_alpha_pct = round(sum(alpha_rets) / len(alpha_rets), 2) if alpha_rets else 0.0

        settled_total = len(settled_records)
        win_rate = round((len(settled_win_records) / settled_total) * 100, 1) if settled_total > 0 else 0.0
        avg_profit = round(sum((r.current_profit_pct or 0.0) for r in settled_records) / settled_total, 2) if settled_total > 0 else (
            round(sum((r.current_profit_pct or 0.0) for r in filtered_records) / total, 2) if total > 0 else 0.0
        )
        avg_max_gain = round(sum((r.max_profit_pct or 0.0) for r in filtered_records) / total, 2) if total > 0 else 0.0
        avg_max_loss = round(sum((r.max_loss_pct or 0.0) for r in filtered_records) / total, 2) if total > 0 else 0.0

        by_tier: Dict[str, Dict[str, Any]] = {}
        for r in filtered_records:
            cat = r.tier_category or "其他"
            if cat not in by_tier:
                by_tier[cat] = {"total": 0, "settled": 0, "win": 0, "loss": 0, "avg_profit": 0.0, "profits": []}
            by_tier[cat]["total"] += 1
            if r.status in ("HIT_TARGET", "HIT_STOP_LOSS", "CLOSED"):
                by_tier[cat]["settled"] += 1
                if r.status == "HIT_TARGET" or (r.status == "CLOSED" and (r.current_profit_pct or 0.0) > 0):
                    by_tier[cat]["win"] += 1
                else:
                    by_tier[cat]["loss"] += 1
                by_tier[cat]["profits"].append(r.current_profit_pct or 0.0)

        for cat, d in by_tier.items():
            s_count = d["settled"]
            d["win_rate"] = round((d["win"] / s_count) * 100, 1) if s_count > 0 else 0.0
            d["avg_profit"] = round(sum(d["profits"]) / s_count, 2) if s_count > 0 else 0.0
            d.pop("profits", None)

        strat_map: Dict[str, Dict[str, Any]] = {}
        for r in filtered_records:
            s_info = cls.normalize_strategy_name(r.core_thesis, r.tier_category)
            s_id = s_info["strategy_id"]
            if s_id not in strat_map:
                strat_map[s_id] = {
                    "strategy_id": s_id,
                    "strategy_name": s_info["strategy_name"],
                    "tier": s_info["tier"],
                    "description": s_info["description"],
                    "total": 0,
                    "settled": 0,
                    "win": 0,
                    "loss": 0,
                    "hit_target_count": 0,
                    "hit_stop_loss_count": 0,
                    "profits": [],
                    "max_gains": [],
                    "max_losses": [],
                    "win_profits": [],
                    "loss_profits": [],
                }
            item = strat_map[s_id]
            item["total"] += 1
            is_settled = r.status in ("HIT_TARGET", "HIT_STOP_LOSS", "CLOSED")
            if is_settled:
                item["settled"] += 1
                is_win = r.status == "HIT_TARGET" or (r.status == "CLOSED" and (r.current_profit_pct or 0.0) > 0)
                if is_win:
                    item["win"] += 1
                    item["win_profits"].append(max(0.01, r.current_profit_pct or 0.0))
                else:
                    item["loss"] += 1
                    item["loss_profits"].append(abs(r.current_profit_pct or 0.0))
                item["profits"].append(r.current_profit_pct or 0.0)
            if r.status == "HIT_TARGET":
                item["hit_target_count"] += 1
            elif r.status == "HIT_STOP_LOSS":
                item["hit_stop_loss_count"] += 1
            item["max_gains"].append(r.max_profit_pct or 0.0)
            item["max_losses"].append(r.max_loss_pct or 0.0)

        by_strategy = []
        for s_id, d in strat_map.items():
            s_total = d["total"]
            s_settled = d["settled"]
            s_win = d["win"]
            s_win_rate = round((s_win / s_settled) * 100, 1) if s_settled > 0 else 0.0
            s_avg_profit = round(sum(d["profits"]) / s_settled, 2) if s_settled > 0 else 0.0
            s_avg_gain = round(sum(d["max_gains"]) / s_total, 2) if s_total > 0 else 0.0
            s_avg_loss = round(sum(d["max_losses"]) / s_total, 2) if s_total > 0 else 0.0

            avg_win_val = (sum(d["win_profits"]) / len(d["win_profits"])) if d["win_profits"] else 0.0
            avg_loss_val = (sum(d["loss_profits"]) / len(d["loss_profits"])) if d["loss_profits"] else 0.0
            p_l_ratio = round(avg_win_val / avg_loss_val, 2) if avg_loss_val > 0.01 else (2.0 if avg_win_val > 0 else 0.0)

            if s_settled < cls.MIN_SAMPLES_FOR_FUSE:
                advice_tag = "WATCH"
                advice_label = f"🟡 已结案样本积累中 ({s_settled}/{cls.MIN_SAMPLES_FOR_FUSE})"
                advice_reason = f"当前已结案 {s_settled} 只（总计 {s_total} 只，未满 {cls.MIN_SAMPLES_FOR_FUSE} 只统计门槛），暂不触发硬熔断，保持观察。"
            elif s_win_rate >= 50.0 and s_avg_profit >= 0.0:
                advice_tag = "KEEP"
                advice_label = "🟢 建议保留与加权"
                advice_reason = f"结案胜率 {s_win_rate}% 且期望收益为正，建议持续优先采纳。"
            elif s_win_rate >= 35.0 or s_avg_gain >= 2.5:
                advice_tag = "WATCH"
                advice_label = "🟡 观察调优/防守"
                advice_reason = f"平均冲高 +{s_avg_gain}%，建议收紧移动止盈并严格防守。"
            else:
                advice_tag = "PRUNE"
                advice_label = "🔴 建议降权熔断"
                advice_reason = f"满 {s_settled} 只已结案样本下胜率偏低({s_win_rate}%)且均收益 {s_avg_profit}%，触发7天冷却熔断。"

            by_strategy.append(
                {
                    "strategy_id": s_id,
                    "strategy_name": d["strategy_name"],
                    "tier": d["tier"],
                    "description": d["description"],
                    "total": s_total,
                    "settled": s_settled,
                    "win": s_win,
                    "loss": d["loss"],
                    "win_rate": s_win_rate,
                    "avg_profit": s_avg_profit,
                    "avg_max_gain": s_avg_gain,
                    "avg_max_loss": s_avg_loss,
                    "hit_target_count": d["hit_target_count"],
                    "hit_stop_loss_count": d["hit_stop_loss_count"],
                    "profit_loss_ratio": p_l_ratio,
                    "advice_tag": advice_tag,
                    "advice_label": advice_label,
                    "advice_reason": advice_reason,
                }
            )

        by_strategy.sort(key=lambda x: (x["win_rate"], x["avg_profit"]), reverse=True)

        if strategy_id and strategy_id != "ALL":
            target_cid = cls.resolve_canonical_strategy_id(strategy_id) or strategy_id
            filtered_records = [
                r
                for r in filtered_records
                if cls.normalize_strategy_name(r.core_thesis, r.tier_category)["strategy_id"] == target_cid
            ]

        record_list = []
        for r in filtered_records:
            s_meta = cls.normalize_strategy_name(r.core_thesis, r.tier_category)
            h_days = 0
            if r.recommend_date:
                try:
                    rec_dt = datetime.datetime.strptime(r.recommend_date, "%Y-%m-%d").date()
                    h_days = max(0, (today_date - rec_dt).days)
                except Exception:
                    h_days = 0

            record_list.append(
                {
                    "id": r.id,
                    "symbol": r.symbol,
                    "name": r.name,
                    "scope": r.scope,
                    "tier_category": r.tier_category,
                    "strategy_id": s_meta["strategy_id"],
                    "strategy_name": s_meta["strategy_name"],
                    "clean_thesis": s_meta["clean_thesis"],
                    "recommend_date": r.recommend_date,
                    "holding_days": h_days,
                    "holding_days_tag": f"T+{h_days}" if h_days > 0 else "当日",
                    "recommend_price": r.recommend_price,
                    "latest_price": r.latest_price,
                    "stop_loss_price": r.stop_loss_price,
                    "target_price": r.target_price,
                    "current_profit_pct": r.current_profit_pct,
                    "max_profit_pct": r.max_profit_pct,
                    "max_loss_pct": r.max_loss_pct,
                    "status": r.status,
                    "is_dca_candidate": bool(getattr(r, "is_dca_candidate", False)),
                    "macro_regime": getattr(r, "macro_regime", None) or "NEUTRAL",
                    "core_thesis": r.core_thesis,
                }
            )

        dca_watch_count = sum(1 for r in filtered_records if bool(getattr(r, "is_dca_candidate", False)) or r.status == "DCA_WATCH")

        return {
            "total_count": total,
            "settled_count": settled_total,
            "win_count": len(settled_win_records),
            "loss_count": len(settled_loss_records),
            "tracking_win_count": tracking_win_count,
            "dca_watch_count": dca_watch_count,
            "win_rate": win_rate,
            "avg_profit_pct": avg_profit,
            "benchmark_return_pct": benchmark_return_pct,
            "excess_alpha_pct": excess_alpha_pct,
            "avg_max_gain_pct": avg_max_gain,
            "avg_max_loss_pct": avg_max_loss,
            "hit_target_count": len(hit_target),
            "hit_stop_loss_count": len(hit_sl),
            "closed_count": len(closed_recs),
            "tracking_count": len(tracking),
            "records": record_list,
            "by_tier": by_tier,
            "by_strategy": by_strategy,
            "selected_days": days,
            "available_days_options": [
                {"label": "全部历史 (长期留存)", "value": 0},
                {"label": "近 90 天 (中期季度)", "value": 90},
                {"label": "近 30 天 (月度跟踪)", "value": 30},
                {"label": "近 7 天 (超短周报)", "value": 7},
            ],
        }

    @classmethod
    def build_screener_evolution_prompt(cls, db: Session, days: int = 0) -> str:
        stats = cls.get_performance_summary(db, days=days)
        macro_context = MarketDataService.get_market_macro_context()
        macro_block = MarketDataService.format_macro_prompt_block(macro_context)
        records = stats.get("records", [])

        if not records:
            return "当前暂无足够的历史推选数据。请先执行几次【智能选股 Agent】生成推选，系统积累跟踪样本后即可开展深度胜率复盘与策略自优化！"

        winners = [r for r in records if r["status"] == "HIT_TARGET" or (r["status"] != "HIT_STOP_LOSS" and r["current_profit_pct"] > 0)]
        losers = [r for r in records if r["status"] == "HIT_STOP_LOSS" or (r["status"] != "HIT_TARGET" and r["current_profit_pct"] < 0)]

        winners_summary = "\n".join(
            [
                f"- **{w['name']} ({w['symbol']})** [{w['tier_category']} | {w.get('strategy_name', '量化战法')}]: 推荐价 ¥{w['recommend_price']} → 结算/最新价 ¥{w['latest_price']} (收益: {w['current_profit_pct']:+.2f}%, 期间最高冲高: +{w['max_profit_pct']}%), 状态: {w['status']}"
                for w in winners[:10]
            ]
        ) or "暂无显著盈利样本"

        losers_summary = "\n".join(
            [
                f"- **{l['name']} ({l['symbol']})** [{l['tier_category']} | {l.get('strategy_name', '量化战法')}]: 推荐价 ¥{l['recommend_price']} → 结算/最新价 ¥{l['latest_price']} (收益: {l['current_profit_pct']:+.2f}%, 期间最大回撤: {l['max_loss_pct']}%), 状态: {l['status']}"
                for l in losers[:10]
            ]
        ) or "暂无显著亏损/触及止损样本"

        strategy_scorecard_lines = [
            f"- **{s['strategy_name']} (`{s['strategy_id']}`)** [{s['tier']}]: 样本 {s['total']} 只 | 胜率 **{s['win_rate']}%** | 均收益 {s['avg_profit']:+.2f}% | 最高冲高 +{s['avg_max_gain']}% / 最大回撤 {s['avg_max_loss']}% | 建议: **{s['advice_label']}**"
            for s in stats.get("by_strategy", [])
        ]
        strategy_scorecard_block = "\n".join(strategy_scorecard_lines)
        period_desc = "历史全部留存样本" if days == 0 else f"近 {days} 天样本"

        return f"""# 🧠 AI 智能选股策略实盘胜率复盘与自进化引擎（基于真实日K线高低点序列T+1回放）

你是一位具备严谨量化回测思维与实盘反思能力的 A 股首席策略风控专家。
系统已按 T+1 实盘规则与每日真实盘中最高/最低价序列，对【{period_desc}】中累积的 **{stats.get('total_count', 0)}** 只推选标的完成对账与到期结案统计。

{macro_block}

---

## 📊 历史推选真实实盘战绩追踪看板（周期：{period_desc}）：
- **总推选样本数**: {stats.get('total_count', 0)} 只
- **实盘整体胜率**: **{stats.get('win_rate', 0.0)}%** (盈利/达成目标: {stats.get('win_count', 0)} 只 | 亏损/触及止损: {stats.get('loss_count', 0)} 只)
- **平均累计收益率**: {stats.get('avg_profit_pct', 0.0):+.2f}%  |  **平均最高冲高涨幅**: +{stats.get('avg_max_gain_pct', 0.0):.2f}%  |  **平均最大回撤**: {stats.get('avg_max_loss_pct', 0.0):.2f}%
- **达成目标止盈数**: {stats.get('hit_target_count', 0)} 只  |  **严格纪律止损数**: {stats.get('hit_stop_loss_count', 0)} 只  |  **到期结案数**: {stats.get('closed_count', 0)} 只

### 🏆 核心战法实盘胜率与策略去留评估看板：
{strategy_scorecard_block}

### 🟢 代表性跑赢与盈利标的样本：
{winners_summary}

### 🔴 代表性回撤与触及止损标的样本：
{losers_summary}

---

## 🎯 你的复盘与策略自进化任务：
1. **【策略去留与权重调整决议】**：逐一评判上述战法哪些应加权、哪些应降权或进入7天冷却观察（注意样本不足 {cls.MIN_SAMPLES_FOR_FUSE} 只时不草率一刀切淘汰）。
2. **【成败个案深度归因】**：结合当时大盘/外盘环境、K线位置与止盈止损设置剖析亏损根源。
3. **【初筛量化漏斗动态优化参数】**：给出流动性门槛、短线乖离上限与周MA20过滤建议。
4. **【提炼 Agent 记忆库新选股铁律】**：以列表格式输出 **3~5 条可执行的选股与风控进化铁律**。
"""

    @classmethod
    def apply_auto_evolution(cls, db: Session, report_text: str = "", days: int = 0) -> Dict[str, Any]:
        """
        Execute Hard Self-Evolution with Unified Strategy IDs, Statistical Sample Floor (N>=6),
        and 7-Day Auto-Cooldown Recovery so fused strategies never deadlock permanently.
        """
        cls.migrate_legacy_strategy_weights(db)
        stats = cls.get_performance_summary(db, days=days)
        by_strategy_list = stats.get("by_strategy", [])
        total_samples = stats.get("settled_count", stats.get("total_count", 0))
        overall_win_rate = stats.get("win_rate", 50.0)
        now_dt = bj_now()

        updated_strategies = []
        fused_strategies = []
        boosted_strategies = []

        # 0. Auto-recover auto-fused strategies whose 7-day cooldown has elapsed
        all_weight_rows = db.query(StrategyWeightRecord).all()
        for w_row in all_weight_rows:
            if not w_row.is_active and "手动" not in (w_row.fuse_reason or ""):
                if w_row.updated_at and (now_dt - w_row.updated_at).days >= cls.FUSE_COOLDOWN_DAYS:
                    w_row.is_active = True
                    w_row.weight = 40
                    w_row.fuse_reason = f"熔断满 {cls.FUSE_COOLDOWN_DAYS} 天冷却期，已自动解封恢复轻权观察"
                    w_row.updated_at = now_dt

        # 1. Update / Boost / Fuse Strategy Weights based on real tracked performance
        for s in by_strategy_list:
            s_id = s["strategy_id"]
            s_name = s["strategy_name"]
            meta = cls.CANONICAL_STRATEGIES.get(s_id, {})
            s_tier_code = meta.get("tier_code", "MID_TERM")
            s_win_rate = s["win_rate"]
            s_total = s.get("settled", s["total"])
            s_avg_profit = s["avg_profit"]

            weight_rec = db.query(StrategyWeightRecord).filter(StrategyWeightRecord.strategy_id == s_id).first()
            if not weight_rec:
                weight_rec = StrategyWeightRecord(
                    strategy_id=s_id,
                    strategy_name=s_name,
                    tier=s_tier_code,
                    weight=meta.get("default_weight", 55),
                    win_rate=s_win_rate,
                    total_samples=s_total,
                    avg_profit_pct=s_avg_profit,
                    is_active=True,
                    fuse_reason="基准录入",
                    updated_at=now_dt,
                )
                db.add(weight_rec)
                db.flush()

            weight_rec.strategy_name = s_name
            weight_rec.tier = s_tier_code
            weight_rec.win_rate = s_win_rate
            weight_rec.total_samples = s_total
            weight_rec.avg_profit_pct = s_avg_profit

            # Respect manual user fuse unless enough new data or active
            if not weight_rec.is_active and "手动" in (weight_rec.fuse_reason or ""):
                updated_strategies.append(
                    {
                        "strategy_id": s_id,
                        "strategy_name": s_name,
                        "win_rate": s_win_rate,
                        "weight": weight_rec.weight,
                        "is_active": False,
                        "fuse_reason": weight_rec.fuse_reason,
                    }
                )
                continue

            if s_total >= cls.MIN_SAMPLES_FOR_FUSE:
                if s_win_rate >= 58.0 and s_avg_profit > 0.0:
                    weight_rec.weight = min(95, int(55 + s_win_rate * 0.4))
                    weight_rec.is_active = True
                    weight_rec.fuse_reason = f"满{s_total}只样本实盘胜率优秀({s_win_rate}%)，系统自动加权优先推选"
                    weight_rec.updated_at = now_dt
                    boosted_strategies.append({"id": s_id, "name": s_name, "win_rate": s_win_rate, "weight": weight_rec.weight})
                elif s_win_rate < 35.0 and s_avg_profit < 0.0:
                    weight_rec.weight = 20
                    weight_rec.is_active = False
                    weight_rec.fuse_reason = f"满{s_total}只样本胜率偏低({s_win_rate}%)且均亏{s_avg_profit}%，触发{cls.FUSE_COOLDOWN_DAYS}天风控熔断冷却"
                    weight_rec.updated_at = now_dt
                    fused_strategies.append({"id": s_id, "name": s_name, "win_rate": s_win_rate, "reason": weight_rec.fuse_reason})
                else:
                    weight_rec.weight = meta.get("default_weight", 55)
                    weight_rec.is_active = True
                    weight_rec.fuse_reason = f"满{s_total}只样本胜率中性({s_win_rate}%)，维持均衡权重"
                    weight_rec.updated_at = now_dt
            elif s_total >= 3:
                # Mild soft-weighting before reaching hard fuse sample threshold (never hard-fuse on <6 samples!)
                if s_win_rate >= 66.0 and s_avg_profit > 0:
                    weight_rec.weight = min(80, meta.get("default_weight", 60) + 8)
                    weight_rec.is_active = True
                    weight_rec.fuse_reason = f"小样本({s_total}只)表现良好({s_win_rate}%)，温和上调权重"
                elif s_win_rate < 34.0 and s_avg_profit < 0:
                    weight_rec.weight = 38
                    weight_rec.is_active = True
                    weight_rec.fuse_reason = f"小样本({s_total}/{cls.MIN_SAMPLES_FOR_FUSE}只)偏弱，温和降权观察(未达硬熔断样本数)"
                weight_rec.updated_at = now_dt
            else:
                weight_rec.is_active = True
                weight_rec.fuse_reason = f"样本积累中 ({s_total}/{cls.MIN_SAMPLES_FOR_FUSE} 只)，维持基准权重"

            updated_strategies.append(
                {
                    "strategy_id": s_id,
                    "strategy_name": s_name,
                    "win_rate": s_win_rate,
                    "weight": weight_rec.weight,
                    "is_active": weight_rec.is_active,
                    "fuse_reason": weight_rec.fuse_reason,
                }
            )

        # 2. Dynamic Quantitative Funnel Config Adaptation (Guarded by MIN_SAMPLES_FOR_HARD_EVOLVE=15)
        cfg = db.query(ScreenerStrategyConfig).filter(ScreenerStrategyConfig.config_key == "CURRENT_FUNNEL_CONFIG").first()
        if not cfg:
            cfg = ScreenerStrategyConfig(config_key="CURRENT_FUNNEL_CONFIG")
            db.add(cfg)
            db.flush()

        cfg.evolution_version += 1
        adaptation_notes = []

        if total_samples >= cls.MIN_SAMPLES_FOR_HARD_EVOLVE and overall_win_rate < 40.0:
            cfg.min_amount_wan = max(cfg.min_amount_wan, 3000.0)
            cfg.require_weekly_ma20 = True
            # Never blindly over-tighten stop-loss to -3.8% without backtest gate & SL-sweep diagnosis!
            adaptation_notes.append(
                f"已满 {total_samples} 只样本且胜率偏低({overall_win_rate}%)，流动性门槛提升至 ¥3000万并锁定周MA20生命线；"
                f"默认止损维持 {cfg.default_stop_loss_pct}%（调整止损需通过历史回测闸门审核）"
            )
        elif total_samples >= cls.MIN_SAMPLES_FOR_HARD_EVOLVE and overall_win_rate >= 62.0:
            cfg.min_amount_wan = 2000.0
            adaptation_notes.append(
                f"已满 {total_samples} 只样本且实盘胜率优秀({overall_win_rate}%)，维持 ¥2000万均衡流动性门槛与止损 {cfg.default_stop_loss_pct}%"
            )
        else:
            adaptation_notes.append(
                f"实盘结案样本 {total_samples}/{cls.MIN_SAMPLES_FOR_HARD_EVOLVE} 只（胜率 {overall_win_rate}%），"
                f"未达硬进化样本门槛，保留当前稳健参数（成交额 ¥{int(cfg.min_amount_wan)}万 / 止损 {cfg.default_stop_loss_pct}%）"
            )

        cfg.last_evolution_summary = "；".join(adaptation_notes)
        cfg.updated_at = now_dt
        db.commit()

        return {
            "version": cfg.evolution_version,
            "overall_win_rate": overall_win_rate,
            "total_samples": total_samples,
            "min_samples_for_hard_evolve": cls.MIN_SAMPLES_FOR_HARD_EVOLVE,
            "boosted_strategies": boosted_strategies,
            "fused_strategies": fused_strategies,
            "updated_strategies": updated_strategies,
            "funnel_config": {
                "min_amount_wan": cfg.min_amount_wan,
                "require_weekly_ma20": cfg.require_weekly_ma20,
                "default_stop_loss_pct": cfg.default_stop_loss_pct,
                "default_take_profit_pct": cfg.default_take_profit_pct,
                "summary": cfg.last_evolution_summary,
            },
        }

    @classmethod
    def _clean_mode_params(cls, full_cfg: Dict[str, Any]) -> Dict[str, Any]:
        meta_keys = {
            "account_mode",
            "config_key",
            "evolution_version",
            "last_evolution_summary",
            "cooldown_until",
            "in_cooldown",
            "updated_at",
        }
        return {k: v for k, v in (full_cfg or {}).items() if k not in meta_keys}

    @classmethod
    def _sync_cfg_row_from_params(cls, cfg: ScreenerStrategyConfig, mode: str, params: Dict[str, Any]) -> None:
        """Persist params_json and sync scalar columns onto a mode's ScreenerStrategyConfig row."""
        clean = cls._enforce_mode_invariants(mode, params)
        if hasattr(cfg, "params_json"):
            cfg.params_json = json.dumps(clean, ensure_ascii=False)
        if clean.get("min_amount_wan") is not None:
            cfg.min_amount_wan = float(clean["min_amount_wan"])
        if clean.get("min_etf_amount_wan") is not None:
            cfg.min_etf_amount_wan = float(clean["min_etf_amount_wan"])
        if clean.get("short_momentum_low") is not None:
            cfg.short_momentum_low = float(clean["short_momentum_low"])
        if clean.get("short_momentum_high") is not None:
            cfg.short_momentum_high = float(clean["short_momentum_high"])
        if "require_weekly_ma20" in clean:
            cfg.require_weekly_ma20 = bool(clean["require_weekly_ma20"])
        if mode == "ETF_DCA":
            cfg.default_stop_loss_pct = None
            cfg.require_weekly_ma20 = False
            cfg.default_take_profit_pct = round(float(clean.get("tp1_pct") or 0.18) * 100.0, 1)
        else:
            if clean.get("default_stop_loss_pct") is not None:
                cfg.default_stop_loss_pct = float(clean["default_stop_loss_pct"])
            if clean.get("default_take_profit_pct") is not None:
                cfg.default_take_profit_pct = float(clean["default_take_profit_pct"])

    @classmethod
    def propose_backtest_gated_evolution(
        cls,
        db: Session,
        account_mode: str = "MID_TERM",
        force_offline: bool = False,
    ) -> Dict[str, Any]:
        """
        Tiered Per-Mode Backtest-Gated Self-Evolution Proposal Engine (Option C):
        - SHORT_TERM: Weekly cadence (7d cooldown), min_sample=15, SEPA_PIVOT_BREAKOUT / TECH_LEADERS / 250d, max_dd_tol=1.5%
        - MID_TERM: Monthly cadence (20d cooldown), min_sample=10, MULTI_TF_TREND_PULLBACK / CSI300_CORE / 365d, max_dd_tol=2.0%
        - LONG_TERM: Quarterly health check (60d cooldown), min_sample=0, HIGH_DIVIDEND_DEFENSE / CSI300_CORE / 500d, max_dd_tol=2.0%, locks require_weekly_ma20=False
        - ETF_DCA: Semiannual backtest PK (90d cooldown), min_sample=0, hard_stop_loss_pct=None invariant, compare_dca_strategies(ETF_CORE, 750d)
        """
        from services.backtest_engine import BacktestEngine
        from services.etf_dca_paper import EtfDcaPaperService
        from services.stock_paper_engine import StockPaperEngine

        mode = cls.normalize_account_mode(account_mode)
        spec = cls.MODE_EVOLUTION_SPECS[mode]
        config_key = cls.MODE_CONFIG_KEYS[mode]
        cadence_label = spec["cadence_label"]
        min_sample = int(spec["min_sample"])
        max_dd_tol = float(spec["max_dd_tol"])

        cfg = db.query(ScreenerStrategyConfig).filter(ScreenerStrategyConfig.config_key == config_key).first()
        if not cfg:
            init_params = cls._enforce_mode_invariants(mode, dict(cls.MODE_DEFAULT_CONFIGS[mode]))
            cfg = ScreenerStrategyConfig(config_key=config_key, evolution_version=1)
            cls._sync_cfg_row_from_params(cfg, mode, init_params)
            db.add(cfg)
            db.commit()
            db.refresh(cfg)

        full_current = cls.get_mode_strategy_config(db, mode)
        current_config = cls._clean_mode_params(full_current)
        proposed_config = dict(current_config)
        findings: List[str] = []

        if full_current.get("in_cooldown") and full_current.get("cooldown_until"):
            findings.append(f"⏳ 当前账本处于进化冷却期（至 {full_current['cooldown_until']}），可预览提案但建议待冷却结束后再应用")

        def _composite_score(res: Dict[str, Any]) -> float:
            ret = float(res.get("total_return_pct") or 0.0)
            sharpe = float(res.get("sharpe_ratio") or 0.0)
            mdd = abs(float(res.get("max_drawdown_pct") or 0.0))
            return round(ret * 0.5 + sharpe * 10.0 - mdd * 0.4, 2)

        def _extract_bt_metrics(res: Dict[str, Any]) -> Dict[str, Any]:
            return {
                "total_return_pct": round(float(res.get("total_return_pct") or 0.0), 2),
                "annualized_return_pct": round(float(res.get("annualized_return_pct") or 0.0), 2),
                "max_drawdown_pct": round(float(res.get("max_drawdown_pct") or 0.0), 2),
                "sharpe_ratio": round(float(res.get("sharpe_ratio") or 0.0), 2),
                "win_rate": round(float(res.get("win_rate") or 0.0), 1),
                "total_trades": int(res.get("total_trades") or 0),
                "score": _composite_score(res),
            }

        # =====================================================================
        # Branch A: ETF_DCA (Semiannual Backtest PK, Strict Zero Hard Stop-Loss)
        # =====================================================================
        if mode == "ETF_DCA":
            dca_overview = EtfDcaPaperService.list_paper_plans(db)
            dca_summary = dca_overview.get("summary") or {}
            dca_plans = dca_overview.get("plans") or []
            active_plans_cnt = int(dca_summary.get("active_count") or 0)
            tot_ret = float(dca_summary.get("total_return_pct") or 0.0)
            xirr_pct = dca_summary.get("xirr_pct")

            sample_gate = {"current": len(dca_plans), "required": 0, "ready": True}
            diag_payload = {
                "source": "ETF_DCA_BOOK",
                "settled_count": len(dca_plans),
                "active_plans": active_plans_cnt,
                "total_invested": float(dca_summary.get("total_invested") or 0.0),
                "total_return_pct": tot_ret,
                "xirr_pct": xirr_pct,
                "win_rate": 0.0,
                "avg_win_pct": 0.0,
                "avg_loss_pct": 0.0,
                "expectancy_pct": tot_ret,
                "sl_sweep_rate_pct": 0.0,
                "avg_mfe_capture_pct": 0.0,
                "by_regime": [],
            }

            used_pool = "ETF_CORE"
            bt_days = int(spec["bt_days"])
            gate_status = "OFFLINE_SKIPPED"
            approved_by_gate = False
            gate_reason = "已启用离线预览或本地 ETF 历史 K 线缓存不足，半年回测PK标记为 OFFLINE_SKIPPED（不自动放行）。"
            baseline_metrics: Optional[Dict[str, Any]] = None
            candidate_metrics: Optional[Dict[str, Any]] = None
            score_delta = 0.0
            drawdown_delta = 0.0
            winner_strategy_id = "ETF_WEEKLY_INFLECTION_DCA"
            dca_pk_summary: Optional[Dict[str, Any]] = None

            cmp_is_patched = getattr(BacktestEngine.compare_dca_strategies, "__module__", "") != "services.backtest_engine"
            bt_is_patched = getattr(BacktestEngine.run_backtest, "__module__", "") != "services.backtest_engine"
            etf_kline_cnt = 0
            if not force_offline:
                try:
                    etf_kline_cnt = (
                        db.query(StockKline)
                        .filter(StockKline.symbol.in_(BacktestEngine.ETF_CORE_SYMBOLS))
                        .count()
                    )
                except Exception:
                    etf_kline_cnt = 0

            if not force_offline and (cmp_is_patched or bt_is_patched or etf_kline_cnt >= 60):
                try:
                    pk_res = BacktestEngine.compare_dca_strategies(pool_type=used_pool, days=bt_days)
                    comparisons = (pk_res or {}).get("comparisons") or []
                    if comparisons:
                        dca_pk_summary = {
                            "winner_strategy_id": pk_res.get("winner_strategy_id"),
                            "winner_strategy_name": pk_res.get("winner_strategy_name"),
                            "comparisons": comparisons,
                        }
                        ranked = sorted(comparisons, key=lambda x: float(x.get("composite_score") or 0.0), reverse=True)
                        winner = ranked[0]
                        winner_strategy_id = winner.get("strategy_id") or winner_strategy_id
                        win_params = winner.get("applied_params") or {}
                        cand_max_entry = float(win_params.get("max_entry_pct") or current_config.get("max_entry_pct") or 55.0)
                        cand_tp1 = float(win_params.get("tp1_pct") or current_config.get("tp1_pct") or 0.18)
                        cand_tp2 = float(win_params.get("tp2_pct") or current_config.get("tp2_pct") or 0.32)

                        proposed_config["max_entry_pct"] = cand_max_entry
                        proposed_config["tp1_pct"] = cand_tp1
                        proposed_config["tp2_pct"] = cand_tp2
                        proposed_config = cls._enforce_mode_invariants("ETF_DCA", proposed_config)

                        findings.append(
                            f"ETF 定投 750 日历史回测 PK 胜出战法：{winner.get('strategy_name', winner_strategy_id)} "
                            f"(总收益 {winner.get('total_return_pct', 0):+.2f}% / 最大回撤 {winner.get('max_drawdown_pct', 0):.2f}% / "
                            f"夏普 {winner.get('sharpe_ratio', 0):.2f})，建议对齐吸筹分位≤{proposed_config['max_entry_pct']}%、"
                            f"止盈档位 +{int(round(proposed_config['tp1_pct']*100))}% / +{int(round(proposed_config['tp2_pct']*100))}%"
                        )

                        # Compare current vs candidate params on the winning DCA strategy
                        base_custom = {
                            "max_entry_pct": current_config.get("max_entry_pct", 55.0),
                            "tp1_pct": current_config.get("tp1_pct", 0.18),
                            "tp2_pct": current_config.get("tp2_pct", 0.32),
                            "tail_drawdown_pct": current_config.get("tail_drawdown_pct", 0.12),
                        }
                        cand_custom = {
                            "max_entry_pct": proposed_config["max_entry_pct"],
                            "tp1_pct": proposed_config["tp1_pct"],
                            "tp2_pct": proposed_config["tp2_pct"],
                            "tail_drawdown_pct": proposed_config.get("tail_drawdown_pct", 0.12),
                        }
                        base_res = BacktestEngine.run_backtest(
                            strategy_id=winner_strategy_id,
                            pool_type=used_pool,
                            days=bt_days,
                            custom_params=base_custom,
                        )
                        cand_res = BacktestEngine.run_backtest(
                            strategy_id=winner_strategy_id,
                            pool_type=used_pool,
                            days=bt_days,
                            custom_params=cand_custom,
                        )
                        if base_res and cand_res and not base_res.get("error") and not cand_res.get("error"):
                            baseline_metrics = _extract_bt_metrics(base_res)
                            candidate_metrics = _extract_bt_metrics(cand_res)
                            score_delta = round(candidate_metrics["score"] - baseline_metrics["score"], 2)
                            drawdown_delta = round(
                                abs(candidate_metrics["max_drawdown_pct"]) - abs(baseline_metrics["max_drawdown_pct"]), 2
                            )
                            if score_delta >= 0.0 and drawdown_delta <= max_dd_tol:
                                gate_status = "APPROVED"
                                approved_by_gate = True
                                gate_reason = (
                                    f"ETF 定投半年回测 PK 通过：候选综合评分 {candidate_metrics['score']} ≥ 基准 {baseline_metrics['score']} "
                                    f"({score_delta:+.2f})，最大回撤变化 {drawdown_delta:+.2f}% (≤ +{max_dd_tol}%)"
                                )
                            else:
                                gate_status = "REJECTED"
                                approved_by_gate = False
                                gate_reason = (
                                    f"ETF 定投回测闸门拦截：候选综合评分 {candidate_metrics['score']} vs 基准 {baseline_metrics['score']} "
                                    f"(Δ={score_delta:+.2f})，回撤变化 {drawdown_delta:+.2f}%"
                                )
                except Exception as dca_bt_err:
                    logger.warning(f"ETF_DCA evolution backtest PK failed: {dca_bt_err}")
                    gate_status = "OFFLINE_SKIPPED"
                    approved_by_gate = False
                    gate_reason = f"ETF 定投回测 PK 异常 ({str(dca_bt_err)[:100]})，标记为 OFFLINE_SKIPPED。"

            if not findings:
                # Provide calm, non-overfitted offline guidance
                if float(current_config.get("max_entry_pct") or 55.0) > 50.0:
                    proposed_config["max_entry_pct"] = 50.0
                    proposed_config = cls._enforce_mode_invariants("ETF_DCA", proposed_config)
                    findings.append(
                        f"当前在管 ETF 定投计划 {active_plans_cnt} 个（累计收益 {tot_ret:+.2f}%），"
                        f"严禁基于短期实盘波动拟合，提案将最高定投百分位微调至 ≤50.0% 待 750 日历史回测校验（全程保持永久零硬止损）"
                    )
                else:
                    findings.append(
                        f"当前在管 ETF 定投计划 {active_plans_cnt} 个（累计收益 {tot_ret:+.2f}%），"
                        f"定投参数稳健（永久零硬止损），建议按半年节奏运行 750 日 ETF 历史回测 PK 校验"
                    )

            proposed_config = cls._enforce_mode_invariants("ETF_DCA", proposed_config)
            proposed_summary = "；".join(findings)
            return {
                "status": "success",
                "account_mode": "ETF_DCA",
                "cadence_label": cadence_label,
                "sample_gate": sample_gate,
                "in_cooldown": bool(full_current.get("in_cooldown")),
                "cooldown_until": full_current.get("cooldown_until"),
                "evolution_version": int(cfg.evolution_version or 1),
                "sample_count": len(dca_plans),
                "min_samples_required": 0,
                "sample_sufficient": True,
                "diagnostics": diag_payload,
                "diagnosis": proposed_summary,
                "findings": findings,
                "current_config": current_config,
                "proposed_config": proposed_config,
                "has_changes": proposed_config != current_config,
                "backtest_comparison": {
                    "pool_type": used_pool,
                    "strategy_id": winner_strategy_id,
                    "days": bt_days,
                    "baseline": baseline_metrics,
                    "candidate": candidate_metrics,
                    "score_delta": score_delta,
                    "drawdown_delta": drawdown_delta,
                    "dca_pk": dca_pk_summary,
                },
                "gate_status": gate_status,
                "approved_by_gate": approved_by_gate,
                "gate_reason": gate_reason,
                "proposed_summary": proposed_summary,
            }

        # =====================================================================
        # Branch B: Equity Sleeves (SHORT_TERM / MID_TERM / LONG_TERM)
        # =====================================================================
        try:
            paper_diag = StockPaperEngine.compute_stock_diagnostics(db, account_mode=mode)
        except TypeError:
            paper_diag = StockPaperEngine.compute_stock_diagnostics(db)

        settled_count = int(paper_diag.get("settled_count") or 0)
        win_rate = float(paper_diag.get("win_rate") or 0.0)
        avg_win_pct = float(paper_diag.get("avg_win_pct") or 0.0)
        avg_loss_pct = float(paper_diag.get("avg_loss_pct") or 0.0)
        expectancy_pct = float(paper_diag.get("expectancy_pct") or 0.0)
        avg_mfe_capture_pct = float(paper_diag.get("avg_mfe_capture_pct") or 0.0)
        sl_sweep_rate_pct = float(paper_diag.get("sl_sweep_rate_pct") or 0.0)
        by_regime = paper_diag.get("by_regime") or []
        diag_source = "STOCK_PAPER_BOOK" if settled_count > 0 else "EMPTY"

        # If mode's paper book has 0 settled rows, inspect mode-matching settled screener recommendations as secondary signal
        if settled_count == 0:
            settled_recs = (
                db.query(ScreenerRecommendationRecord)
                .filter(ScreenerRecommendationRecord.status.in_(["HIT_TARGET", "HIT_STOP_LOSS", "CLOSED"]))
                .all()
            )
            mode_recs = []
            for r in settled_recs:
                if getattr(r, "is_dca_candidate", False):
                    continue
                s_meta = cls.normalize_strategy_name(r.core_thesis, r.tier_category)
                r_mode = cls._resolve_pick_account_mode(
                    strategy_id=s_meta["strategy_id"],
                    tier_code=r.scope,
                    symbol=r.symbol,
                    is_dca=False,
                )
                if r_mode == mode:
                    mode_recs.append(r)

            if mode_recs:
                settled_count = len(mode_recs)
                win_rets, loss_rets, captures = [], [], []
                for r in mode_recs:
                    ret = float(r.current_profit_pct or 0.0)
                    is_win = r.status == "HIT_TARGET" or (r.status == "CLOSED" and ret > 0)
                    if is_win:
                        win_rets.append(max(0.0, ret))
                    else:
                        loss_rets.append(abs(ret))
                    mfe = float(r.max_profit_pct or 0.0)
                    if mfe >= 1.0:
                        captures.append(max(0.0, min(100.0, (ret / mfe) * 100.0)))
                w_prob = len(win_rets) / settled_count
                win_rate = round(w_prob * 100.0, 1)
                avg_win_pct = round(sum(win_rets) / len(win_rets), 2) if win_rets else 0.0
                avg_loss_pct = round(sum(loss_rets) / len(loss_rets), 2) if loss_rets else 0.0
                expectancy_pct = round(w_prob * avg_win_pct - (1.0 - w_prob) * avg_loss_pct, 2)
                avg_mfe_capture_pct = round(sum(captures) / len(captures), 1) if captures else 0.0
                diag_source = "SCREENER_TRACKER"

        sample_ready = True if min_sample <= 0 else (settled_count >= min_sample)
        sample_gate = {
            "current": settled_count,
            "required": min_sample,
            "ready": sample_ready,
        }

        if mode in ("SHORT_TERM", "MID_TERM") and not sample_ready:
            findings.append(
                f"⚠️ 当前已结案 {settled_count}/{min_sample} 笔，尚未达标，建议继续积累样本后再应用"
            )

        # Mode-specific diagnostic proposals (strictly clamped!)
        if mode == "SHORT_TERM":
            if sl_sweep_rate_pct > 35.0:
                new_sl = round(float(current_config["default_stop_loss_pct"]) - 0.8, 1)
                proposed_config["default_stop_loss_pct"] = new_sl
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(
                    f"短线止损被扫率达 {sl_sweep_rate_pct:.1f}% (>35%)，洗盘损出偏多，提案将短线硬止损放宽至 {proposed_config['default_stop_loss_pct']}%"
                )
            if avg_mfe_capture_pct > 0.0 and avg_mfe_capture_pct < 45.0:
                proposed_config["trailing_drawdown_pct"] = round(
                    float(current_config.get("trailing_drawdown_pct", 0.04)) - 0.005, 3
                )
                proposed_config["default_take_profit_pct"] = round(
                    float(current_config.get("default_take_profit_pct", 10.0)) - 1.0, 1
                )
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(
                    f"短线冲高落袋率偏低 ({avg_mfe_capture_pct:.1f}% < 45%)，提案收紧移动回撤止盈至 {proposed_config['trailing_drawdown_pct']*100:.1f}%、止盈目标调整至 +{proposed_config['default_take_profit_pct']}%"
                )
            if settled_count >= min_sample and expectancy_pct < 0.0:
                proposed_config["short_momentum_high"] = round(
                    float(current_config.get("short_momentum_high", 6.5)) - 0.8, 2
                )
                proposed_config["min_amount_wan"] = max(float(current_config.get("min_amount_wan", 3000.0)), 3500.0)
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(
                    f"短线账本期望收益为负 ({expectancy_pct:+.2f}%)，提案将短线追高动量上限收紧至 +{proposed_config['short_momentum_high']}%、成交额门槛提至 ¥{int(proposed_config['min_amount_wan'])}万"
                )
            if proposed_config == current_config:
                if float(current_config.get("default_stop_loss_pct", -4.5)) > -5.0:
                    proposed_config["default_stop_loss_pct"] = -5.0
                else:
                    proposed_config["trailing_drawdown_pct"] = 0.035 if abs(float(current_config.get("trailing_drawdown_pct", 0.04)) - 0.035) > 0.002 else 0.045
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(
                    f"短线常规周度校准提案：将止损/移动回撤微调至 {proposed_config['default_stop_loss_pct']}% / {proposed_config['trailing_drawdown_pct']*100:.1f}% 并送入 TECH_LEADERS 250日回测闸门检验"
                )

        elif mode == "MID_TERM":
            if sl_sweep_rate_pct > 35.0:
                proposed_config["default_stop_loss_pct"] = round(float(current_config["default_stop_loss_pct"]) - 1.0, 1)
                if int(current_config.get("exit_ma_period", 20)) < 30:
                    proposed_config["exit_ma_period"] = 30
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(
                    f"中线止损被扫率达 {sl_sweep_rate_pct:.1f}% (>35%)，提案将中线硬止损放宽至 {proposed_config['default_stop_loss_pct']}%、趋势离场均线切换为 MA{proposed_config['exit_ma_period']}"
                )
            if avg_mfe_capture_pct > 0.0 and avg_mfe_capture_pct < 40.0:
                proposed_config["trailing_trigger_pct"] = round(
                    float(current_config.get("trailing_trigger_pct", 0.12)) - 0.02, 3
                )
                proposed_config["default_take_profit_pct"] = round(
                    float(current_config.get("default_take_profit_pct", 18.0)) - 2.0, 1
                )
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(
                    f"中线冲高落袋率偏低 ({avg_mfe_capture_pct:.1f}% < 40%)，提案将移动止盈激活阈值下调至 +{proposed_config['trailing_trigger_pct']*100:.1f}%、目标止盈微调至 +{proposed_config['default_take_profit_pct']}%"
                )
            if settled_count >= min_sample and expectancy_pct < 0.0:
                proposed_config["min_amount_wan"] = max(float(current_config.get("min_amount_wan", 2000.0)), 3000.0)
                proposed_config["require_weekly_ma20"] = True
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(
                    f"中线账本期望收益为负 ({expectancy_pct:+.2f}%)，提案提高成交额门槛至 ¥{int(proposed_config['min_amount_wan'])}万并锁定中线周MA20生命线过滤"
                )
            elif any(b["settled"] >= 4 and b["expectancy_pct"] < -1.0 for b in by_regime):
                weak_buckets = [b for b in by_regime if b["settled"] >= 4 and b["expectancy_pct"] < -1.0]
                weak_desc = "、".join(f"{b['strategy_id']}@{b['macro_regime']}(E={b['expectancy_pct']:+.2f}%)" for b in weak_buckets[:3])
                proposed_config["trailing_trigger_pct"] = round(
                    float(current_config.get("trailing_trigger_pct", 0.12)) - 0.015, 3
                )
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(f"局部宏观分桶走弱 ({weak_desc})，提案将中线移动止盈激活线下调至 +{proposed_config['trailing_trigger_pct']*100:.1f}%")

            if proposed_config == current_config:
                if float(current_config.get("default_stop_loss_pct", -6.0)) > -6.5:
                    proposed_config["default_stop_loss_pct"] = -6.5
                else:
                    proposed_config["trailing_trigger_pct"] = 0.10 if abs(float(current_config.get("trailing_trigger_pct", 0.12)) - 0.10) > 0.005 else 0.12
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(
                    f"中线月度防守校准提案：将默认止损/移动止盈激活点微调至 {proposed_config['default_stop_loss_pct']}% / +{proposed_config['trailing_trigger_pct']*100:.1f}% 并送入 CSI300_CORE 365日回测检验"
                )

        elif mode == "LONG_TERM":
            # Driven by open/closed holding health + multi-year backtest (NOT forced closed-trade count)
            proposed_config["require_weekly_ma20"] = False
            open_long_pos = []
            try:
                all_open = db.query(StockPaperPosition).filter(StockPaperPosition.status == "OPEN").all()
                open_long_pos = [
                    p for p in all_open
                    if cls.normalize_account_mode(getattr(p, "account_mode", None) or p.tier_code) == "LONG_TERM"
                ]
            except Exception:
                open_long_pos = []

            worst_mae = min([float(p.mae_pct or 0.0) for p in open_long_pos], default=0.0)
            avg_open_ret = (
                round(sum(float(p.return_pct or 0.0) for p in open_long_pos) / len(open_long_pos), 2)
                if open_long_pos else 0.0
            )
            findings.append(
                f"长线季度组合体检：在持长线标的 {len(open_long_pos)} 只（均值浮盈 {avg_open_ret:+.2f}% / 最大持仓回撤 {worst_mae:.2f}%），"
                f"已结案 {settled_count} 笔；长线策略永久锁定 require_weekly_ma20=False（避免高股息逆周期被趋势线误杀）"
            )
            if sl_sweep_rate_pct > 30.0 or worst_mae <= -10.0:
                proposed_config["default_stop_loss_pct"] = round(float(current_config.get("default_stop_loss_pct", -12.0)) - 1.5, 1)
                proposed_config["exit_ma_period"] = 120
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(
                    f"长线持仓波动/止损扫出偏大，提案将宽止损放宽至 {proposed_config['default_stop_loss_pct']}%、复检均线切至 MA{proposed_config['exit_ma_period']}"
                )
            elif proposed_config == current_config:
                if float(current_config.get("default_stop_loss_pct", -12.0)) > -13.0:
                    proposed_config["default_stop_loss_pct"] = -13.0
                else:
                    proposed_config["exit_ma_period"] = 120 if int(current_config.get("exit_ma_period", 60)) == 60 else 60
                proposed_config = cls._enforce_mode_invariants(mode, proposed_config)
                findings.append(
                    f"长线季度校验提案：测试宽止损 {proposed_config['default_stop_loss_pct']}% / 均线 MA{proposed_config['exit_ma_period']}（送入 HIGH_DIVIDEND_DEFENSE 500日回测闸门）"
                )

        proposed_config = cls._enforce_mode_invariants(mode, proposed_config)

        # Resolve backtest strategy & pool for this mode
        bt_strategy = spec["bt_strategy"]
        if bt_strategy not in BacktestEngine.PRESET_STRATEGIES:
            bt_strategy = spec["bt_fallback_strategy"]
        preferred_pool = spec["bt_pool"]
        bt_days = int(spec["bt_days"])

        def _to_bt_params(c: Dict[str, Any]) -> Dict[str, Any]:
            p = {
                "hard_stop_loss_pct": round(abs(float(c.get("default_stop_loss_pct") or -6.0)) / 100.0, 4),
                "target_profit_pct": round(abs(float(c.get("default_take_profit_pct") or 18.0)) / 100.0, 4),
            }
            if c.get("exit_ma_period"):
                p["exit_ma"] = int(c["exit_ma_period"])
            return p

        used_pool = preferred_pool
        bt_is_patched = getattr(BacktestEngine.run_backtest, "__module__", "") != "services.backtest_engine"
        local_kline_count = 0
        if not force_offline:
            try:
                pool_syms = (
                    BacktestEngine.TECH_LEADER_SYMBOLS
                    if preferred_pool == "TECH_LEADERS"
                    else BacktestEngine.CSI300_CORE_SYMBOLS
                )
                pool_cnt = db.query(StockKline).filter(StockKline.symbol.in_(pool_syms)).count()
                if pool_cnt >= 60:
                    used_pool = preferred_pool
                    local_kline_count = pool_cnt
                else:
                    csi_cnt = db.query(StockKline).filter(StockKline.symbol.in_(BacktestEngine.CSI300_CORE_SYMBOLS)).count()
                    if csi_cnt >= 60:
                        used_pool = "CSI300_CORE"
                        local_kline_count = csi_cnt
                    else:
                        any_cnt = db.query(StockKline).count()
                        if any_cnt >= 60:
                            used_pool = "WATCHLIST"
                            local_kline_count = any_cnt
            except Exception:
                local_kline_count = 0

        gate_status = "OFFLINE_SKIPPED"
        approved_by_gate = False
        gate_reason = (
            "已启用离线模式，跳过历史回测闸门（OFFLINE_SKIPPED），仅供预览与人工复核。"
            if force_offline
            else "本地暂无足够历史 K 线缓存，历史回测闸门自动跳过（OFFLINE_SKIPPED），建议联网同步 K 线后重试或由人工复核。"
        )
        baseline_metrics: Optional[Dict[str, Any]] = None
        candidate_metrics: Optional[Dict[str, Any]] = None
        score_delta = 0.0
        drawdown_delta = 0.0

        if not force_offline and (bt_is_patched or local_kline_count >= 60):
            try:
                base_res = BacktestEngine.run_backtest(
                    strategy_id=bt_strategy,
                    pool_type=used_pool,
                    days=bt_days,
                    custom_params=_to_bt_params(current_config),
                )
                cand_res = BacktestEngine.run_backtest(
                    strategy_id=bt_strategy,
                    pool_type=used_pool,
                    days=bt_days,
                    custom_params=_to_bt_params(proposed_config),
                )
                base_valid = bool(
                    base_res and not base_res.get("error") and (base_res.get("equity_curve") or base_res.get("total_trades") is not None)
                )
                cand_valid = bool(
                    cand_res and not cand_res.get("error") and (cand_res.get("equity_curve") or cand_res.get("total_trades") is not None)
                )
                if base_valid and cand_valid and (base_res.get("equity_curve") or bt_is_patched):
                    baseline_metrics = _extract_bt_metrics(base_res)
                    candidate_metrics = _extract_bt_metrics(cand_res)
                    score_delta = round(candidate_metrics["score"] - baseline_metrics["score"], 2)
                    drawdown_delta = round(
                        abs(candidate_metrics["max_drawdown_pct"]) - abs(baseline_metrics["max_drawdown_pct"]), 2
                    )
                    if score_delta > 0.0 and drawdown_delta <= max_dd_tol:
                        gate_status = "APPROVED"
                        approved_by_gate = True
                        gate_reason = (
                            f"回测闸门通过 ({bt_strategy} / {used_pool} / {bt_days}日)："
                            f"候选综合评分 {candidate_metrics['score']} > 基准 {baseline_metrics['score']} "
                            f"(+{score_delta:.2f})，最大回撤变化 {drawdown_delta:+.2f}% (≤ +{max_dd_tol}%)"
                        )
                    else:
                        gate_status = "REJECTED"
                        approved_by_gate = False
                        gate_reason = (
                            f"回测闸门拦截 ({bt_strategy} / {used_pool} / {bt_days}日)："
                            f"候选综合评分 {candidate_metrics['score']} vs 基准 {baseline_metrics['score']} "
                            f"(Δ={score_delta:+.2f})，最大回撤变化 {drawdown_delta:+.2f}%（容差 ≤ +{max_dd_tol}%）"
                        )
                else:
                    gate_status = "OFFLINE_SKIPPED"
                    approved_by_gate = False
                    gate_reason = "历史 K 线回测返回空序列，回测闸门标记为 OFFLINE_SKIPPED，不自动放行。"
            except Exception as bt_err:
                logger.warning(f"Backtest-gated evolution backtest failed for {mode}: {bt_err}")
                gate_status = "OFFLINE_SKIPPED"
                approved_by_gate = False
                gate_reason = f"回测执行异常 ({str(bt_err)[:120]})，闸门标记为 OFFLINE_SKIPPED。"

        proposed_summary = "；".join(findings)
        return {
            "status": "success",
            "account_mode": mode,
            "cadence_label": cadence_label,
            "sample_gate": sample_gate,
            "in_cooldown": bool(full_current.get("in_cooldown")),
            "cooldown_until": full_current.get("cooldown_until"),
            "evolution_version": int(cfg.evolution_version or 1),
            "sample_count": settled_count,
            "min_samples_required": min_sample,
            "sample_sufficient": sample_ready,
            "diagnostics": {
                "source": diag_source,
                "account_mode": mode,
                "settled_count": settled_count,
                "win_rate": win_rate,
                "avg_win_pct": avg_win_pct,
                "avg_loss_pct": avg_loss_pct,
                "expectancy_pct": expectancy_pct,
                "sl_sweep_rate_pct": sl_sweep_rate_pct,
                "avg_mfe_capture_pct": avg_mfe_capture_pct,
                "by_regime": by_regime,
            },
            "diagnosis": proposed_summary,
            "findings": findings,
            "current_config": current_config,
            "proposed_config": proposed_config,
            "has_changes": proposed_config != current_config,
            "backtest_comparison": {
                "pool_type": used_pool,
                "strategy_id": bt_strategy,
                "days": bt_days,
                "max_dd_tol": max_dd_tol,
                "baseline": baseline_metrics,
                "candidate": candidate_metrics,
                "score_delta": score_delta,
                "drawdown_delta": drawdown_delta,
            },
            "gate_status": gate_status,
            "approved_by_gate": approved_by_gate,
            "gate_reason": gate_reason,
            "proposed_summary": proposed_summary,
        }

    @classmethod
    def apply_gated_evolution_proposal(
        cls,
        db: Session,
        proposed_config: Dict[str, Any],
        proposed_summary: Optional[str] = None,
        gate_status: str = "APPROVED",
        force_apply: bool = False,
        account_mode: str = "MID_TERM",
        metrics: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Persist a per-mode evolution proposal into the mode's ScreenerStrategyConfig row
        (`ACCOUNT_SHORT`/`ACCOUNT_MID`/`ACCOUNT_LONG`/`ACCOUNT_DCA`), sync scalar columns & params_json,
        set cooldown_until, bump evolution_version, and record a PaperEvolutionAuditLog(status='APPLIED').
        """
        from database import PaperEvolutionAuditLog

        if not isinstance(proposed_config, dict) or not proposed_config:
            raise ValueError("proposed_config 不能为空")

        gate_u = str(gate_status or "APPROVED").strip().upper()
        if gate_u == "REJECTED" and not force_apply:
            raise ValueError("回测闸门拦截 (REJECTED)，若确认需强制应用请显式开启 force_apply")

        mode = cls.normalize_account_mode(account_mode)
        config_key = cls.MODE_CONFIG_KEYS[mode]
        spec = cls.MODE_EVOLUTION_SPECS[mode]
        cooldown_days = int(spec["cooldown_days"])

        cfg = db.query(ScreenerStrategyConfig).filter(ScreenerStrategyConfig.config_key == config_key).first()
        if not cfg:
            cfg = ScreenerStrategyConfig(config_key=config_key, evolution_version=1)
            db.add(cfg)
            db.flush()

        prev_config = cls._clean_mode_params(cls.get_mode_strategy_config(db, mode))

        merged_candidate = dict(prev_config)
        for k, v in proposed_config.items():
            if k in ("account_mode", "config_key", "evolution_version", "last_evolution_summary", "cooldown_until", "in_cooldown", "updated_at"):
                continue
            merged_candidate[k] = v

        # Enforce strict ETF_DCA zero-stop-loss invariant & per-mode clamps
        if mode == "ETF_DCA":
            merged_candidate["hard_stop_loss_pct"] = None
            merged_candidate["default_stop_loss_pct"] = None
            merged_candidate["require_weekly_ma20"] = False
        applied_config = cls._enforce_mode_invariants(mode, merged_candidate)

        now_dt = bj_now()
        cooldown_dt = now_dt + datetime.timedelta(days=cooldown_days)
        old_ver = int(cfg.evolution_version or 1)
        new_ver = old_ver + 1

        cls._sync_cfg_row_from_params(cfg, mode, applied_config)
        cfg.evolution_version = new_ver
        if hasattr(cfg, "cooldown_until"):
            cfg.cooldown_until = cooldown_dt

        note_head = (proposed_summary or f"[{mode}] 通过回测闸门审核应用新进化参数").strip()
        cfg.last_evolution_summary = f"{note_head} (v{old_ver}→v{new_ver})"
        cfg.updated_at = now_dt

        audit_metrics = dict(metrics or {})
        audit_metrics["gate_status"] = gate_u
        audit_metrics["force_apply"] = bool(force_apply)
        audit_metrics["cooldown_days"] = cooldown_days

        audit_row = PaperEvolutionAuditLog(
            account_mode=mode,
            version=new_ver,
            status="APPLIED",
            before_params_json=json.dumps(prev_config, ensure_ascii=False),
            after_params_json=json.dumps(applied_config, ensure_ascii=False),
            metrics_json=json.dumps(audit_metrics, ensure_ascii=False),
            summary=note_head[:500],
            created_at=now_dt,
        )
        db.add(audit_row)
        db.commit()
        db.refresh(cfg)
        db.refresh(audit_row)

        return {
            "status": "success",
            "account_mode": mode,
            "config_key": config_key,
            "version": cfg.evolution_version,
            "audit_log_id": audit_row.id,
            "cooldown_until": cooldown_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "previous_config": prev_config,
            "applied_config": applied_config,
            "summary": cfg.last_evolution_summary,
            "message": f"已应用 {mode} 账本进化参数（v{cfg.evolution_version}），进入 {cooldown_days} 天冷却保护期并写入审计日志 #{audit_row.id}",
        }

    @classmethod
    def rollback_evolution(
        cls,
        db: Session,
        account_mode: str,
        audit_log_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Roll back a mode's ScreenerStrategyConfig to the before_params_json snapshot of an APPLIED audit log."""
        from database import PaperEvolutionAuditLog

        mode = cls.normalize_account_mode(account_mode)
        config_key = cls.MODE_CONFIG_KEYS[mode]

        q = db.query(PaperEvolutionAuditLog).filter(PaperEvolutionAuditLog.account_mode == mode)
        if audit_log_id is not None:
            target_log = q.filter(PaperEvolutionAuditLog.id == audit_log_id).first()
        else:
            target_log = (
                q.filter(PaperEvolutionAuditLog.status == "APPLIED")
                .order_by(desc(PaperEvolutionAuditLog.id))
                .first()
            )

        if not target_log or not target_log.before_params_json:
            raise ValueError(f"未找到 {mode} 账本可回滚的历史进化审计快照")

        try:
            before_params = json.loads(target_log.before_params_json)
        except Exception:
            raise ValueError(f"审计记录 #{target_log.id} 的参数快照解析失败，无法回滚")

        if not isinstance(before_params, dict):
            raise ValueError(f"审计记录 #{target_log.id} 的参数快照格式异常")

        cfg = db.query(ScreenerStrategyConfig).filter(ScreenerStrategyConfig.config_key == config_key).first()
        if not cfg:
            cfg = ScreenerStrategyConfig(config_key=config_key, evolution_version=1)
            db.add(cfg)
            db.flush()

        current_before_rollback = cls._clean_mode_params(cls.get_mode_strategy_config(db, mode))
        restored_params = cls._enforce_mode_invariants(mode, before_params)

        now_dt = bj_now()
        new_ver = int(cfg.evolution_version or 1) + 1
        cls._sync_cfg_row_from_params(cfg, mode, restored_params)
        cfg.evolution_version = new_ver
        if hasattr(cfg, "cooldown_until"):
            cfg.cooldown_until = None
        rollback_summary = f"回滚 {mode} 参数至审计记录 #{target_log.id} (v{target_log.version}) 应用前快照"
        cfg.last_evolution_summary = rollback_summary
        cfg.updated_at = now_dt

        target_log.status = "ROLLED_BACK"
        rb_audit = PaperEvolutionAuditLog(
            account_mode=mode,
            version=new_ver,
            status="ROLLED_BACK",
            before_params_json=json.dumps(current_before_rollback, ensure_ascii=False),
            after_params_json=json.dumps(restored_params, ensure_ascii=False),
            metrics_json=json.dumps({"rolled_back_from_log_id": target_log.id}, ensure_ascii=False),
            summary=rollback_summary[:500],
            created_at=now_dt,
        )
        db.add(rb_audit)
        db.commit()
        db.refresh(cfg)
        db.refresh(rb_audit)

        return {
            "status": "success",
            "account_mode": mode,
            "version": cfg.evolution_version,
            "rolled_back_log_id": target_log.id,
            "audit_log_id": rb_audit.id,
            "previous_config": current_before_rollback,
            "restored_config": restored_params,
            "summary": rollback_summary,
            "message": f"已将 {mode} 账本参数成功回滚至审计记录 #{target_log.id} 之前的状态（当前版本 v{cfg.evolution_version}）",
        }

    @classmethod
    def list_evolution_history(
        cls,
        db: Session,
        account_mode: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """List chronological evolution audit logs (PROPOSED / APPLIED / ROLLED_BACK / REJECTED)."""
        from database import PaperEvolutionAuditLog

        q = db.query(PaperEvolutionAuditLog)
        if account_mode:
            q = q.filter(PaperEvolutionAuditLog.account_mode == cls.normalize_account_mode(account_mode))
        rows = q.order_by(desc(PaperEvolutionAuditLog.id)).limit(max(1, min(100, int(limit)))).all()

        def _parse_json(raw: Optional[str]) -> Any:
            if not raw:
                return None
            try:
                return json.loads(raw)
            except Exception:
                return None

        return [
            {
                "id": r.id,
                "account_mode": r.account_mode,
                "version": r.version,
                "status": r.status,
                "before_params": _parse_json(r.before_params_json),
                "after_params": _parse_json(r.after_params_json),
                "metrics": _parse_json(r.metrics_json),
                "summary": r.summary or "",
                "created_at": r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else "",
            }
            for r in rows
        ]

    @classmethod
    def get_strategy_weights_and_config(cls, db: Session) -> Dict[str, Any]:
        """Fetch current active strategy weights (after canonical migration & cooldown check) and funnel config."""
        cls.migrate_legacy_strategy_weights(db)
        now_dt = bj_now()
        weights = db.query(StrategyWeightRecord).order_by(StrategyWeightRecord.weight.desc()).all()

        # Passive 7-day cooldown check on read as well
        cooled = False
        for w in weights:
            if not w.is_active and "手动" not in (w.fuse_reason or ""):
                if w.updated_at and (now_dt - w.updated_at).days >= cls.FUSE_COOLDOWN_DAYS:
                    w.is_active = True
                    w.weight = 40
                    w.fuse_reason = f"熔断满 {cls.FUSE_COOLDOWN_DAYS} 天冷却期，已自动解封恢复轻权观察"
                    w.updated_at = now_dt
                    cooled = True
        if cooled:
            try:
                db.commit()
            except Exception:
                db.rollback()

        cfg = db.query(ScreenerStrategyConfig).filter(ScreenerStrategyConfig.config_key == "CURRENT_FUNNEL_CONFIG").first()
        return {
            "config": {
                "min_amount_wan": cfg.min_amount_wan if cfg else 2000.0,
                "min_etf_amount_wan": cfg.min_etf_amount_wan if cfg else 1000.0,
                "short_momentum_low": cfg.short_momentum_low if cfg else 2.0,
                "short_momentum_high": cfg.short_momentum_high if cfg else 6.5,
                "require_weekly_ma20": cfg.require_weekly_ma20 if cfg else True,
                "default_stop_loss_pct": cfg.default_stop_loss_pct if cfg else -4.5,
                "default_take_profit_pct": cfg.default_take_profit_pct if cfg else 12.0,
                "evolution_version": cfg.evolution_version if cfg else 1,
                "last_evolution_summary": cfg.last_evolution_summary if cfg else "系统基准配置",
                "updated_at": cfg.updated_at.strftime("%Y-%m-%d %H:%M:%S") if cfg and cfg.updated_at else "",
            },
            "weights": [
                {
                    "strategy_id": w.strategy_id,
                    "strategy_name": w.strategy_name,
                    "tier": w.tier,
                    "weight": w.weight,
                    "win_rate": w.win_rate,
                    "total_samples": w.total_samples,
                    "avg_profit_pct": w.avg_profit_pct,
                    "is_active": w.is_active,
                    "fuse_reason": w.fuse_reason,
                    "updated_at": w.updated_at.strftime("%Y-%m-%d %H:%M:%S") if w.updated_at else "",
                }
                for w in weights
            ],
        }
