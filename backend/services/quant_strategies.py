"""
Unified Deterministic Quantitative Strategy Engine (Phase 2)
Single Source of Truth shared by:
  1. Stock & ETF Screener Engine (real-time / 14:40 / post-market deterministic scoring & signal matching)
  2. Strategy Backtesting Engine (zero-lookahead Bar t Close -> Bar t+1 Open execution)
  3. Screener Performance Tracker (canonical strategy registry & legacy alias mapping)

4 Core Complementary Strategies (calibrated for low-screen-time, 14:40 late-session / swing / ETF investors):
  1. SEPA_PIVOT_BREAKOUT      - RPS Relative Strength + VCP Volatility Contraction Pivot Breakout
  2. MULTI_TF_TREND_PULLBACK  - Multi-Timeframe Weekly MA20 + Daily/Weekly Pullback + Trend R^2
  3. ETF_MOMENTUM_GRID        - Core Broad/Industry ETF Momentum Rotation & ATR Dynamic Grid
  4. HIGH_DIVIDEND_DEFENSE    - High-Dividend Low-Volatility PB-ROE Defense (auto-boosted in RISK_OFF)
"""
from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd


UNIFIED_STRATEGIES: Dict[str, Dict[str, Any]] = {
    "SEPA_PIVOT_BREAKOUT": {
        "strategy_id": "SEPA_PIVOT_BREAKOUT",
        "strategy_name": "RPS相对强度+VCP波动收敛突破战法",
        "tier": "⚡ 中短趋势突破",
        "tier_code": "SHORT_TERM",
        "default_weight": 65,
        "description": "RPS60/120强势领涨 + 前期VCP波动收敛后放量突破20日箱体上沿(剔除亏损股)，ATR动态止损，跌破MA10/MA20离场。",
        "default_params": {
            "breakout_period": 20,
            "min_vol_ratio": 1.35,
            "max_vcp_ratio": 0.88,
            "atr_stop_mult": 2.0,
            "hard_stop_loss_pct": 0.06,
            "target_profit_pct": 0.16,
            "exit_ma": 10,
        },
    },
    "MULTI_TF_TREND_PULLBACK": {
        "strategy_id": "MULTI_TF_TREND_PULLBACK",
        "strategy_name": "多周期顺势回踩波段战法",
        "tier": "📈 中线波段",
        "tier_code": "MID_TERM",
        "default_weight": 72,
        "description": "周线站稳MA20生命线 + 60日趋势R²稳健向上 + 回踩MA10/MA20(或5/10周线)缩量企稳/KDJ21金叉，尾盘跌破MA20/10周线离场。",
        "default_params": {
            "min_trend_r2": 0.45,
            "max_ma20_bias": 0.035,
            "atr_stop_mult": 2.0,
            "hard_stop_loss_pct": 0.07,
            "target_profit_pct": 0.22,
            "exit_ma": 20,
        },
    },
    "ETF_MOMENTUM_GRID": {
        "strategy_id": "ETF_MOMENTUM_GRID",
        "strategy_name": "核心ETF动量轮动与ATR网格战法",
        "tier": "🛡️ 长线/ETF配置",
        "tier_code": "LONG_TERM_ETF",
        "default_weight": 80,
        "description": "宽基与行业核心ETF双轨策略：站稳MA20按20/60日动量扣回撤轮动领涨ETF；1年分位≤35%低估宽基/红利ETF按±1.5×ATR网格定投。",
        "default_params": {
            "min_ret20": 0.5,
            "atr_grid_mult": 1.5,
            "hard_stop_loss_pct": 0.07,
            "target_profit_pct": 0.18,
            "exit_ma": 20,
        },
    },
    "HIGH_DIVIDEND_DEFENSE": {
        "strategy_id": "HIGH_DIVIDEND_DEFENSE",
        "strategy_name": "红利低波PB-ROE高股息防御战法",
        "tier": "🛡️ 长线价值防御",
        "tier_code": "LONG_TERM_ETF",
        "default_weight": 75,
        "description": "高股息率TTM(≥3.5%) + 高ROE(≥9%) + 低PE/低60日波动率 + 站稳MA60/回踩年线企稳；宏观防御期自动提权主推。",
        "default_params": {
            "min_dividend_yield": 3.5,
            "min_roe": 9.0,
            "max_pe_ttm": 22.0,
            "max_vol_60_ann": 30.0,
            "atr_stop_mult": 2.2,
            "hard_stop_loss_pct": 0.08,
            "target_profit_pct": 0.20,
            "exit_ma": 60,
        },
    },
}


class QuantStrategyEngine:
    """Deterministic strategy signal evaluation for both Screener candidates and Historical Backtesting."""

    @staticmethod
    def _parse_pct(raw: Any) -> float:
        if raw is None:
            return 0.0
        if isinstance(raw, (int, float)):
            return float(raw)
        try:
            return float(str(raw).replace("%", "").replace("+", "").strip())
        except Exception:
            return 0.0

    @classmethod
    def evaluate_screener_candidate(
        cls,
        ind: Dict[str, Any],
        macro_regime: str = "NEUTRAL",
        strategy_weights_map: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Evaluate a candidate's full indicator dict against the 4 unified deterministic strategies.
        Returns the best matched strategy signal dict with score (0~100+), or None if no strategy matches.
        """
        if not ind or ind.get("error") or ind.get("data_unavailable"):
            return None

        price = float(ind.get("current_price") or 0.0)
        if price <= 0:
            return None

        is_etf = bool(ind.get("is_etf"))
        qm = ind.get("quant_metrics") or {}
        vf = ind.get("valuation_and_fundamentals") or {}
        wk = ind.get("weekly_context") or {}
        kdj21_setup = ind.get("kdj21_weekly_swing_setup") or {}

        atr14 = float(qm.get("atr14") or ind.get("atr14") or (price * 0.025))
        rps_60 = qm.get("rps_60")
        rps_120 = qm.get("rps_120")
        trend_r2 = float(qm.get("trend_r2_60") or 0.0)
        ma20_slope = float(qm.get("ma20_slope_10") or 0.0)
        vcp_ratio = float(qm.get("vcp_ratio") or 1.0)
        vol_60_ann = float(qm.get("vol_60_ann") or 35.0)
        vol_60_pct = float(qm.get("vol_60_pct") if qm.get("vol_60_pct") is not None else 50.0)
        max_dd_20 = float(qm.get("max_dd_20") or 0.0)
        dist_high_1y = float(qm.get("dist_to_high_1y_pct") if qm.get("dist_to_high_1y_pct") is not None else 25.0)
        ret_20 = qm.get("ret_20")
        ret_60 = qm.get("ret_60")

        ma5 = float(ind.get("ma5") or 0.0)
        ma10 = float(ind.get("ma10") or 0.0)
        ma20 = float(ind.get("ma20") or 0.0)
        ma60 = float(ind.get("ma60") or 0.0)
        vol_ratio = float(ind.get("vol_ratio") or 1.0)
        pct_today = cls._parse_pct(ind.get("pct_chg"))
        price_pct_1y = cls._parse_pct(ind.get("price_percentile_1y"))
        support_p = float(ind.get("support_price") or 0.0)
        resist_p = float(ind.get("resistance_price") or 0.0)

        pe_ttm = vf.get("pe_ttm")
        pb_val = vf.get("pb")
        roe_pct = vf.get("roe_pct")
        div_yield = vf.get("dividend_yield_ttm")
        ind_pe_pct = qm.get("ind_pe_pct")
        above_w_ma20 = bool(wk.get("above_weekly_ma20", False))
        w_ma5 = float(wk.get("weekly_ma5") or 0.0)
        w_ma10 = float(wk.get("weekly_ma10") or 0.0)

        def _is_fused(sid: str) -> bool:
            if not strategy_weights_map or sid not in strategy_weights_map:
                return False
            return not bool(strategy_weights_map[sid].get("is_active", True))

        def _weight_boost(sid: str) -> float:
            if not strategy_weights_map or sid not in strategy_weights_map:
                return 0.0
            w = float(strategy_weights_map[sid].get("weight", 65))
            return round((w - 65.0) * 0.25, 2)

        matches: List[Dict[str, Any]] = []

        # === Strategy 3: ETF_MOMENTUM_GRID & Long-Term Weekly Inflection Pyramid DCA (for ETFs only) ===
        if is_etf:
            if not _is_fused("ETF_MOMENTUM_GRID"):
                r20 = float(ret_20) if ret_20 is not None else 0.0
                r60 = float(ret_60) if ret_60 is not None else 0.0
                mom_raw = 0.5 * r20 + 0.5 * r60 - 0.5 * max_dd_20
                w_ma5_v = float(wk.get("weekly_ma5") or 0.0)
                w_ma10_v = float(wk.get("weekly_ma10") or 0.0)
                w_ma20_v = float(wk.get("weekly_ma20_lifeline") or 0.0)
                w_inflection = bool(
                    (above_w_ma20 and w_ma20_v > 0)
                    or (w_ma5_v > 0 and w_ma10_v > 0 and price > w_ma5_v and w_ma5_v >= w_ma10_v * 0.995)
                )
                is_dca_low_zone = (price_pct_1y <= 50.0 and w_inflection)
                is_deep_value_dca = (price_pct_1y <= 30.0)
                is_momentum_hit = (ma20 > 0 and price >= ma20 and mom_raw > 1.0 and price_pct_1y <= 78.0)

                if is_dca_low_zone or is_deep_value_dca or is_momentum_hit:
                    if price_pct_1y <= 15.0:
                        dca_mult = "2.0x 黄金坑重仓定投"
                    elif price_pct_1y <= 30.0:
                        dca_mult = "1.5x 低位加倍定投"
                    elif price_pct_1y <= 50.0:
                        dca_mult = "1.0x 标准定投"
                    else:
                        dca_mult = "趋势持有/准备分批止盈"

                    if is_dca_low_zone or is_deep_value_dca:
                        mode_name = f"周线拐头金字塔定投·{dca_mult}" if is_dca_low_zone else f"低位微笑曲线定投·{dca_mult}"
                        base_score = 68.0 + max(0.0, (55.0 - price_pct_1y) * 0.55) + (6.0 if w_inflection else 0.0)
                        # Long-term ETF DCA does not use tight stop-loss; give wide reference + 3-stage take-profit targets
                        sl_p = None
                        tp_p = round(price * 1.18, 3)
                        reason_txt = (
                            f"[{mode_name}] 历史分位仅 {price_pct_1y:.1f}%（防高位假反转），"
                            f"长线持有不设硬止损，进入上升通道后按 +18%(卖30%) / +32%(卖50%) / 破10周线 分批止盈"
                        )
                    else:
                        mode_name = "动量轮动轨"
                        base_score = 62.0 + min(26.0, max(0.0, mom_raw * 1.4))
                        sl_p = round(max(price - 2.0 * atr14, price * 0.92), 3)
                        tp_p = round(price + 3.5 * atr14, 3)
                        reason_txt = (
                            f"[{mode_name}] 20日/60日涨幅 {r20:+.1f}%/{r60:+.1f}%，20日最大回撤 {max_dd_20:.1f}%，"
                            f"历史分位 {price_pct_1y:.1f}%"
                        )
                    if macro_regime == "RISK_OFF":
                        base_score += 8.0
                    matches.append({
                        "strategy_id": "ETF_MOMENTUM_GRID",
                        "strategy_name": UNIFIED_STRATEGIES["ETF_MOMENTUM_GRID"]["strategy_name"],
                        "tier": UNIFIED_STRATEGIES["ETF_MOMENTUM_GRID"]["tier"],
                        "tier_code": "LONG_TERM_ETF",
                        "score": round(base_score + _weight_boost("ETF_MOMENTUM_GRID"), 2),
                        "stop_loss_price": sl_p,
                        "target_price": tp_p,
                        "buy_range": f"¥{round(price - 0.5 * atr14, 3)} ~ ¥{round(price + 0.3 * atr14, 3)}",
                        "reason": reason_txt,
                    })
        else:
            # Exclude loss-making companies from all 3 stock strategies
            is_profitable = (pe_ttm is None or float(pe_ttm) > 0) and (roe_pct is None or float(roe_pct) >= 0)

            # === Strategy 1: SEPA_PIVOT_BREAKOUT (RPS + VCP Contraction Breakout) ===
            if is_profitable and not _is_fused("SEPA_PIVOT_BREAKOUT"):
                eff_rps = max(float(rps_60 or 0.0), float(rps_120 or 0.0))
                has_strong_rps = (eff_rps >= 72.0) or (ret_60 is not None and float(ret_60) >= 12.0)
                trend_ok = (ma20 > 0 and ma60 > 0 and price >= ma20 and ma20 >= ma60 * 0.98 and dist_high_1y <= 18.0)
                vcp_or_breakout = (
                    (vcp_ratio <= 0.88 and vol_ratio >= 1.25 and 0.8 <= pct_today <= 7.5)
                    or (resist_p > 0 and price >= resist_p * 0.985 and vol_ratio >= 1.35 and 1.2 <= pct_today <= 7.5)
                )
                if has_strong_rps and trend_ok and vcp_or_breakout and above_w_ma20:
                    sc = 60.0 + min(22.0, (eff_rps - 60.0) * 0.55) + min(12.0, max(0.0, (1.0 - vcp_ratio) * 35.0))
                    if trend_r2 >= 0.55:
                        sc += 6.0
                    if macro_regime == "RISK_OFF":
                        sc -= 14.0
                    elif macro_regime == "RISK_ON":
                        sc += 6.0
                    sl_p = round(max(price - 2.0 * atr14, price * 0.935), 2)
                    tp_p = round(price + 3.8 * atr14, 2)
                    matches.append({
                        "strategy_id": "SEPA_PIVOT_BREAKOUT",
                        "strategy_name": UNIFIED_STRATEGIES["SEPA_PIVOT_BREAKOUT"]["strategy_name"],
                        "tier": UNIFIED_STRATEGIES["SEPA_PIVOT_BREAKOUT"]["tier"],
                        "tier_code": "SHORT_TERM",
                        "score": round(sc + _weight_boost("SEPA_PIVOT_BREAKOUT"), 2),
                        "stop_loss_price": sl_p,
                        "target_price": tp_p,
                        "buy_range": f"¥{round(price * 0.99, 2)} ~ ¥{round(price * 1.01, 2)}",
                        "reason": (
                            f"RPS60={rps_60 if rps_60 is not None else '-'} / RPS120={rps_120 if rps_120 is not None else '-'}，"
                            f"VCP收敛比 {vcp_ratio:.2f}，量比 {vol_ratio:.2f}x，距1年高点 {dist_high_1y:.1f}%"
                        ),
                    })

            # === Strategy 2: MULTI_TF_TREND_PULLBACK (Weekly MA20 + Daily/Weekly Pullback + R^2) ===
            if is_profitable and not _is_fused("MULTI_TF_TREND_PULLBACK"):
                bias_ma20 = abs(price - ma20) / ma20 if ma20 > 0 else 1.0
                bias_ma10 = abs(price - ma10) / ma10 if ma10 > 0 else 1.0
                in_pullback_zone = (bias_ma20 <= 0.04 or bias_ma10 <= 0.025)
                steady_uptrend = (above_w_ma20 and ma20 > 0 and ma60 > 0 and price >= ma20 * 0.985 and ma20 >= ma60 * 0.98)
                setup_confirmed = (
                    (trend_r2 >= 0.45 and in_pullback_zone and (vol_ratio <= 1.15 or -2.5 <= pct_today <= 3.5))
                    or bool(kdj21_setup.get("is_matched"))
                    or bool(wk.get("is_weekly_breakout_pullback"))
                )
                if steady_uptrend and setup_confirmed:
                    sc = 62.0 + min(18.0, max(0.0, trend_r2 * 22.0))
                    if ma20_slope > 0:
                        sc += min(8.0, ma20_slope * 1.5)
                    if kdj21_setup.get("is_matched"):
                        sc += 8.0
                    if wk.get("is_weekly_breakout_pullback"):
                        sc += 8.0
                    if rps_60 is not None and float(rps_60) >= 60.0:
                        sc += 5.0
                    base_sl = min(ma20 * 0.975, price - 2.0 * atr14) if ma20 > 0 else (price - 2.0 * atr14)
                    sl_p = round(max(base_sl, price * 0.92), 2)
                    tp_p = round(price + 4.2 * atr14, 2)
                    matches.append({
                        "strategy_id": "MULTI_TF_TREND_PULLBACK",
                        "strategy_name": UNIFIED_STRATEGIES["MULTI_TF_TREND_PULLBACK"]["strategy_name"],
                        "tier": UNIFIED_STRATEGIES["MULTI_TF_TREND_PULLBACK"]["tier"],
                        "tier_code": "MID_TERM",
                        "score": round(sc + _weight_boost("MULTI_TF_TREND_PULLBACK"), 2),
                        "stop_loss_price": sl_p,
                        "target_price": tp_p,
                        "buy_range": f"¥{round(min(price, ma10 or price) * 0.995, 2)} ~ ¥{round(price * 1.008, 2)}",
                        "reason": (
                            f"周线站稳MA20(¥{wk.get('weekly_ma20_lifeline', '-')})，60日趋势R²={trend_r2:.2f}，"
                            f"MA20斜率 {ma20_slope:+.1f}%，回踩均线支撑(量比{vol_ratio:.2f}x)"
                        ),
                    })

            # === Strategy 4: HIGH_DIVIDEND_DEFENSE (High Dividend + Low Vol + PB-ROE) ===
            if is_profitable and not _is_fused("HIGH_DIVIDEND_DEFENSE"):
                has_real_div = (div_yield is not None and float(div_yield) >= 3.2)
                # Fallback value proxy when quote lacks dividend_yield_ttm: high ROE + low PE + low PB
                has_value_proxy = (
                    div_yield is None
                    and roe_pct is not None and float(roe_pct) >= 11.0
                    and pe_ttm is not None and 0 < float(pe_ttm) <= 15.0
                    and (pb_val is None or float(pb_val) <= 2.0)
                )
                val_ok = (pe_ttm is not None and 0 < float(pe_ttm) <= 24.0) and (roe_pct is None or float(roe_pct) >= 8.5)
                low_vol_ok = (vol_60_ann <= 32.0 or vol_60_pct <= 40.0)
                tech_ok = (ma60 > 0 and price >= ma60 * 0.96) or (price_pct_1y <= 40.0)

                if (has_real_div or has_value_proxy) and val_ok and low_vol_ok and tech_ok:
                    sc = 60.0
                    if has_real_div:
                        sc += min(18.0, (float(div_yield) - 2.5) * 4.0)
                    if roe_pct is not None:
                        sc += min(10.0, max(0.0, (float(roe_pct) - 8.0) * 1.0))
                    if ind_pe_pct is not None and float(ind_pe_pct) <= 35.0:
                        sc += 6.0
                    if vol_60_ann <= 24.0:
                        sc += 6.0
                    if macro_regime == "RISK_OFF":
                        sc += 14.0  # Auto-promote defensive high-dividend picks in Risk-Off macro!
                    sl_p = round(max(price - 2.2 * atr14, price * 0.91), 2)
                    tp_p = round(price + 3.5 * atr14, 2)
                    div_text = f"股息率TTM {div_yield:.2f}%" if div_yield is not None else "高ROE低PE价值防御"
                    matches.append({
                        "strategy_id": "HIGH_DIVIDEND_DEFENSE",
                        "strategy_name": UNIFIED_STRATEGIES["HIGH_DIVIDEND_DEFENSE"]["strategy_name"],
                        "tier": UNIFIED_STRATEGIES["HIGH_DIVIDEND_DEFENSE"]["tier"],
                        "tier_code": "LONG_TERM_ETF",
                        "score": round(sc + _weight_boost("HIGH_DIVIDEND_DEFENSE"), 2),
                        "stop_loss_price": sl_p,
                        "target_price": tp_p,
                        "buy_range": f"¥{round(price * 0.985, 2)} ~ ¥{round(price * 1.005, 2)}",
                        "reason": (
                            f"{div_text}，ROE={roe_pct if roe_pct is not None else '-'}%，PE_TTM={pe_ttm:.1f}，"
                            f"60日年化波动 {vol_60_ann:.1f}%(低波防守)"
                        ),
                    })

        if not matches:
            return None
        matches.sort(key=lambda x: x["score"], reverse=True)
        best = matches[0]
        best["all_matched_strategies"] = [m["strategy_id"] for m in matches]
        return best

    # ==================== Shared Backtest Signal Evaluators (Zero Lookahead) ====================

    @classmethod
    def evaluate_backtest_entry(
        cls,
        strategy_id: str,
        params: Dict[str, Any],
        sym_obj: Dict[str, Any],
        current_date: str,
    ) -> Dict[str, Any]:
        """Unified zero-lookahead entry evaluation at Bar t Close (strictly data <= current_date)."""
        df_d = sym_obj["daily"]
        if current_date not in df_d.index:
            return {"buy": False}

        idx_pos = df_d.index.get_loc(current_date)
        if isinstance(idx_pos, (slice, np.ndarray)) or idx_pos < 60:
            return {"buy": False}

        bar = df_d.iloc[idx_pos]
        prev_bar = df_d.iloc[idx_pos - 1]
        close_p = float(bar["close"])
        pct_chg = float(bar.get("pct_chg") or 0.0)
        vol_ratio = float(bar.get("vol_ratio") or 1.0)
        ma10 = float(bar.get("ma10") or 0.0)
        ma20 = float(bar.get("ma20") or 0.0)
        ma60 = float(bar.get("ma60") or 0.0)
        atr14 = float(bar.get("atr14") or (close_p * 0.025))
        if np.isnan(atr14) or atr14 <= 0:
            atr14 = close_p * 0.025

        # 1. SEPA_PIVOT_BREAKOUT (RPS/Momentum + VCP Contraction + 20-day Pivot Breakout)
        if strategy_id == "SEPA_PIVOT_BREAKOUT":
            bp = int(params.get("breakout_period", 20))
            lookback = df_d.iloc[idx_pos - bp: idx_pos]
            pivot_high = float(lookback["high"].max())
            # VCP contraction over prior 10d vs 40d
            amp_series = (df_d["high"].iloc[idx_pos - 40: idx_pos] - df_d["low"].iloc[idx_pos - 40: idx_pos]) / df_d["close"].iloc[idx_pos - 40: idx_pos].clip(lower=1e-6)
            vcp_r = float(amp_series.tail(10).mean() / max(float(amp_series.mean()), 1e-6))
            ret_60 = float(bar.get("ret_60") or 0.0) if pd.notna(bar.get("ret_60")) else 0.0
            high_1y = float(df_d["high"].iloc[max(0, idx_pos - 250): idx_pos + 1].max())
            dist_high = (high_1y - close_p) / max(high_1y, 1e-6) * 100.0

            min_vr = float(params.get("min_vol_ratio", 1.35))
            max_vcp = float(params.get("max_vcp_ratio", 0.92))
            atr_mult = float(params.get("atr_stop_mult", 2.0))

            if (
                close_p > pivot_high
                and ma20 > 0 and ma60 > 0 and close_p > ma20 >= ma60 * 0.98
                and dist_high <= 18.0
                and vcp_r <= max_vcp
                and 1.5 <= pct_chg <= 7.0
                and vol_ratio >= min_vr
            ):
                stop_p = round(max(pivot_high * 0.965, close_p - atr_mult * atr14), 2)
                score = 60.0 + min(25.0, max(0.0, ret_60 * 0.6)) + min(15.0, max(0.0, (1.0 - vcp_r) * 30.0))
                return {
                    "buy": True,
                    "score": round(score, 2),
                    "reason": f"VCP收敛({vcp_r:.2f})+放量突破20日枢轴(量比{vol_ratio:.1f}x, 60日+{ret_60:.1f}%)",
                    "stop_price": stop_p,
                    "target_price": round(close_p + 3.8 * atr14, 2),
                }
            return {"buy": False}

        # 2. MULTI_TF_TREND_PULLBACK (Weekly MA20 + Trend R^2 + Pullback / KDJ21)
        elif strategy_id == "MULTI_TF_TREND_PULLBACK":
            df_w = sym_obj["weekly"]
            w_ok = True
            if not df_w.empty:
                w_prior = df_w[df_w["date"] <= current_date]
                if len(w_prior) >= 2:
                    w_last = w_prior.iloc[-1]
                    w_ma20 = float(w_last.get("ma20") or 0.0)
                    if w_ma20 > 0 and float(w_last["close"]) < w_ma20:
                        w_ok = False
            if not w_ok or ma20 <= 0 or ma60 <= 0 or ma20 < ma60 * 0.99:
                return {"buy": False}

            # 60-day log-price R^2
            c_win = df_d["close"].iloc[idx_pos - 59: idx_pos + 1].astype(float).values
            y_win = np.log(np.maximum(c_win, 1e-6))
            x_win = np.arange(len(y_win), dtype=float)
            xm, ym = x_win.mean(), y_win.mean()
            slope = float(np.sum((x_win - xm) * (y_win - ym)) / max(float(np.sum((x_win - xm) ** 2)), 1e-12))
            if slope <= 0:
                return {"buy": False}
            y_pred = ym + slope * (x_win - xm)
            ss_tot = float(np.sum((y_win - ym) ** 2))
            r2 = max(0.0, 1.0 - float(np.sum((y_win - y_pred) ** 2)) / max(ss_tot, 1e-12)) if ss_tot > 1e-12 else 0.0

            min_r2 = float(params.get("min_trend_r2", 0.45))
            max_bias = float(params.get("max_ma20_bias", 0.035))
            bias_ma20 = abs(close_p - ma20) / ma20
            kdj_k = float(bar.get("kdj21_k") or 50.0)
            kdj_d = float(bar.get("kdj21_d") or 50.0)
            prev_k = float(prev_bar.get("kdj21_k") or 50.0)
            prev_d = float(prev_bar.get("kdj21_d") or 50.0)
            kdj_cross = (kdj_k >= kdj_d and prev_k <= prev_d and kdj_k <= 55.0)

            if r2 >= min_r2 and ((bias_ma20 <= max_bias and close_p >= ma20 * 0.99 and vol_ratio <= 1.15) or kdj_cross):
                atr_mult = float(params.get("atr_stop_mult", 2.0))
                stop_p = round(max(min(ma20 * 0.975, close_p - atr_mult * atr14), close_p * 0.92), 2)
                score = 60.0 + r2 * 30.0 + (10.0 if kdj_cross else 0.0)
                return {
                    "buy": True,
                    "score": round(score, 2),
                    "reason": f"周MA20多头+趋势R²={r2:.2f}+回踩企稳(乖离{bias_ma20*100:.1f}%)",
                    "stop_price": stop_p,
                    "target_price": round(close_p + 4.2 * atr14, 2),
                }
            return {"buy": False}

        # 3. ETF_MOMENTUM_GRID (Momentum above MA20 or Oversold 1Y Percentile <= 35%)
        elif strategy_id == "ETF_MOMENTUM_GRID":
            ret_20 = float(bar.get("ret_20") or 0.0) if pd.notna(bar.get("ret_20")) else 0.0
            ret_60 = float(bar.get("ret_60") or 0.0) if pd.notna(bar.get("ret_60")) else 0.0
            c20 = df_d["close"].iloc[idx_pos - 19: idx_pos + 1].astype(float).values
            dd20 = abs(float(np.min((c20 - np.maximum.accumulate(c20)) / np.maximum(np.maximum.accumulate(c20), 1e-6)))) * 100.0
            mom_score = 0.5 * ret_20 + 0.5 * ret_60 - 0.5 * dd20

            high_1y = float(df_d["high"].iloc[max(0, idx_pos - 250): idx_pos + 1].max())
            low_1y = float(df_d["low"].iloc[max(0, idx_pos - 250): idx_pos + 1].min())
            pct_1y = ((close_p - low_1y) / max(high_1y - low_1y, 1e-6)) * 100.0

            if ma20 > 0 and close_p > ma20 and mom_score >= 2.0 and pct_chg <= 4.0:
                return {
                    "buy": True,
                    "score": round(60.0 + min(35.0, mom_score * 1.5), 2),
                    "reason": f"ETF动量轮动强势(20日{ret_20:+.1f}%/60日{ret_60:+.1f}%, 站稳MA20)",
                    "stop_price": round(max(ma20 * 0.97, close_p - 2.0 * atr14), 3),
                    "target_price": round(close_p + 3.5 * atr14, 3),
                }
            if pct_1y <= 30.0 and close_p > float(prev_bar["close"]) and ma20 > 0:
                return {
                    "buy": True,
                    "score": round(65.0 + (30.0 - pct_1y) * 0.5, 2),
                    "reason": f"ETF低估网格吸筹(1年分位{pct_1y:.1f}%企稳)",
                    "stop_price": round(close_p - 2.2 * atr14, 3),
                    "target_price": round(close_p + 2.5 * atr14, 3),
                }
            return {"buy": False}

        # 4. HIGH_DIVIDEND_DEFENSE (Low-Vol Steady Trend above MA60 / Pullback)
        elif strategy_id == "HIGH_DIVIDEND_DEFENSE":
            c60 = df_d["close"].iloc[idx_pos - 59: idx_pos + 1].astype(float).values
            rets = np.diff(c60) / np.maximum(c60[:-1], 1e-6)
            vol_ann = float(np.std(rets, ddof=1) * np.sqrt(244) * 100.0) if len(rets) >= 10 else 99.0
            max_vol = float(params.get("max_vol_60_ann", 30.0))
            if vol_ann <= max_vol and ma60 > 0 and close_p >= ma60 and ma20 >= ma60 * 0.98 and abs(close_p - ma20) / max(ma20, 1e-6) <= 0.03:
                atr_mult = float(params.get("atr_stop_mult", 2.2))
                return {
                    "buy": True,
                    "score": round(70.0 + max(0.0, (max_vol - vol_ann) * 1.2), 2),
                    "reason": f"低波防御稳健建仓(60日年化波动{vol_ann:.1f}%, 站稳MA60)",
                    "stop_price": round(max(ma60 * 0.96, close_p - atr_mult * atr14), 2),
                    "target_price": round(close_p + 3.5 * atr14, 2),
                }
            return {"buy": False}

        return {"buy": False}

    @classmethod
    def evaluate_backtest_exit(
        cls,
        strategy_id: str,
        params: Dict[str, Any],
        sym_obj: Dict[str, Any],
        current_date: str,
        pos: Dict[str, Any],
        bar: pd.Series,
    ) -> Optional[Dict[str, Any]]:
        """Unified close-based exit evaluator for the 4 canonical strategies. Returns None if strategy_id is legacy."""
        if strategy_id not in UNIFIED_STRATEGIES:
            return None

        close_p = float(bar["close"])
        cost_p = float(pos["buy_price"])
        profit_ratio = (close_p - cost_p) / max(cost_p, 1e-6)
        peak_profit = (float(pos["trailing_high"]) - cost_p) / max(cost_p, 1e-6)
        ma10 = float(bar.get("ma10") or 0.0)
        ma20 = float(bar.get("ma20") or 0.0)
        ma60 = float(bar.get("ma60") or 0.0)

        if strategy_id == "SEPA_PIVOT_BREAKOUT":
            if peak_profit >= 0.08 and ma10 > 0 and close_p < ma10 * 0.995:
                return {"exit": True, "reason": f"波段浮盈后跌破MA10移动止盈({profit_ratio*100:+.1f}%)"}
            if ma20 > 0 and close_p < ma20 * 0.995:
                return {"exit": True, "reason": f"收盘有效跌破MA20生命线¥{ma20:.2f}"}
            return {"exit": False, "reason": ""}

        if strategy_id == "MULTI_TF_TREND_PULLBACK":
            if peak_profit >= 0.10 and close_p <= float(pos["trailing_high"]) * 0.95:
                return {"exit": True, "reason": f"自波段高点回撤5%锁定利润({profit_ratio*100:+.1f}%)"}
            if ma20 > 0 and close_p < ma20 * 0.99:
                return {"exit": True, "reason": f"收盘有效跌破MA20生命线¥{ma20:.2f}"}
            return {"exit": False, "reason": ""}

        if strategy_id == "ETF_MOMENTUM_GRID":
            if ma20 > 0 and close_p < ma20 * 0.985 and pos.get("bars_held", 0) >= 5:
                return {"exit": True, "reason": f"ETF跌破MA20动量转弱轮出({profit_ratio*100:+.1f}%)"}
            return {"exit": False, "reason": ""}

        if strategy_id == "HIGH_DIVIDEND_DEFENSE":
            if ma60 > 0 and close_p < ma60 * 0.97:
                return {"exit": True, "reason": f"防御标的跌破MA60超3%破位止损({profit_ratio*100:+.1f}%)"}
            return {"exit": False, "reason": ""}

        return {"exit": False, "reason": ""}
