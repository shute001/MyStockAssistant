"""
ETF Long-Term DCA Candidate Scanner & Live Paper-Trading Simulator Service.
Strictly applies DCA ONLY to ETFs (broad index, dividend, commodity, core sector ETFs):
1. scan_dca_etf_candidates(): Scans 30 Core ETFs + user ETF watchlist for 3-year historical percentile,
   weekly MA20 inflection status, MA250 discount, and pyramid DCA multiplier (2.0x / 1.5x / 1.0x).
2. Paper-Trading Engine: Persists active ETF DCA plans in SQLite (EtfDcaPaperPlan + EtfDcaPaperLog),
   steps them automatically at 14:40 daily (or on manual click), executes simulated pyramid buys &
   3-stage partial take-profits with realistic ETF fees (0.025% comm min 5 RMB, zero stamp duty),
   and pushes actionable WeChat alerts when a real-money mirror trade is triggered.
"""
import datetime
import logging
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from sqlalchemy import desc
from sqlalchemy.orm import Session

from database import EtfDcaPaperLog, EtfDcaPaperPlan, Position, Watchlist, bj_now
from services.backtest_engine import BacktestEngine
from services.core_universe import CoreUniverseService
from services.market_data import MarketDataService

logger = logging.getLogger(__name__)

COMMISSION_RATE = 0.00025
MIN_COMMISSION = 5.0


class EtfDcaPaperService:
    """ETF-only DCA Candidate Scanner + Live Paper-Trading Simulator."""

    @staticmethod
    def _is_etf_symbol(symbol: str) -> bool:
        return str(symbol or "").startswith(("51", "159", "56", "58", "15", "16", "501"))

    @staticmethod
    def _calc_pyramid_multiplier(hist_pct: float) -> float:
        if hist_pct <= 15.0:
            return 2.0
        if hist_pct <= 30.0:
            return 1.5
        return 1.0

    @staticmethod
    def _calc_xirr(cashflows: List[Tuple[datetime.date, float]]) -> Optional[float]:
        """
        Compute annualized XIRR (returned as percentage, e.g. 12.34 for +12.34% p.a.)
        using pure-Python Newton-Raphson with bisection fallback.
        Guards against degenerate same-day / <7-day spans, single-sign flows, or non-convergence -> returns None.
        """
        if not cashflows or len(cashflows) < 2:
            return None

        parsed: List[Tuple[datetime.date, float]] = []
        for dt_raw, amt_raw in cashflows:
            try:
                amt = float(amt_raw)
                if not math.isfinite(amt) or abs(amt) < 1e-9:
                    continue
                if isinstance(dt_raw, datetime.datetime):
                    dt = dt_raw.date()
                elif isinstance(dt_raw, datetime.date):
                    dt = dt_raw
                else:
                    dt = datetime.datetime.strptime(str(dt_raw)[:10], "%Y-%m-%d").date()
                parsed.append((dt, amt))
            except Exception:
                continue

        if len(parsed) < 2:
            return None

        has_pos = any(a > 0 for _, a in parsed)
        has_neg = any(a < 0 for _, a in parsed)
        if not (has_pos and has_neg):
            return None

        parsed.sort(key=lambda x: x[0])
        d0 = parsed[0][0]
        d_end = parsed[-1][0]
        if (d_end - d0).days < 7:
            return None

        # Precompute (years_from_d0, amount)
        flows = [((d - d0).days / 365.0, a) for d, a in parsed]

        def _npv(rate: float) -> float:
            base = 1.0 + rate
            if base <= 1e-9:
                return float("inf")
            total = 0.0
            for t, a in flows:
                try:
                    total += a / (base ** t)
                except OverflowError:
                    return float("inf") if a > 0 else float("-inf")
            return total

        def _dnpv(rate: float) -> float:
            base = 1.0 + rate
            if base <= 1e-9:
                return 0.0
            total = 0.0
            for t, a in flows:
                if t == 0.0:
                    continue
                try:
                    total -= t * a / (base ** (t + 1.0))
                except OverflowError:
                    return 0.0
            return total

        # 1. Damped Newton-Raphson from r = 0.10
        r = 0.10
        for _ in range(60):
            f_val = _npv(r)
            if not math.isfinite(f_val):
                break
            if abs(f_val) < 1e-6:
                if -0.99 < r < 50.0:
                    return round(r * 100.0, 2)
                break
            df_val = _dnpv(r)
            if not math.isfinite(df_val) or abs(df_val) < 1e-12:
                break
            step = f_val / df_val
            next_r = r - step
            if next_r <= -0.99:
                next_r = (r - 0.99) * 0.5
            elif next_r > 50.0:
                next_r = 50.0
            if abs(next_r - r) < 1e-7 and abs(_npv(next_r)) < 1e-3:
                if -0.99 < next_r < 50.0:
                    return round(next_r * 100.0, 2)
                break
            r = next_r

        # 2. Bisection fallback across broad grid
        grid = [-0.95, -0.85, -0.70, -0.50, -0.30, -0.15, -0.05, 0.0, 0.05, 0.15, 0.30, 0.60, 1.0, 2.0, 5.0, 10.0, 25.0]
        bracket: Optional[Tuple[float, float]] = None
        prev_x = grid[0]
        prev_y = _npv(prev_x)
        for x in grid[1:]:
            y = _npv(x)
            if math.isfinite(y) and abs(y) < 1e-6:
                return round(x * 100.0, 2)
            if math.isfinite(prev_y) and math.isfinite(y) and (prev_y * y < 0):
                bracket = (prev_x, x)
                break
            prev_x, prev_y = x, y

        if bracket is None:
            return None

        lo, hi = bracket
        f_lo = _npv(lo)
        for _ in range(90):
            mid = 0.5 * (lo + hi)
            f_mid = _npv(mid)
            if not math.isfinite(f_mid):
                return None
            if abs(f_mid) < 1e-6 or (hi - lo) < 1e-7:
                return round(mid * 100.0, 2)
            if f_lo * f_mid <= 0:
                hi = mid
            else:
                lo = mid
                f_lo = f_mid

        mid = 0.5 * (lo + hi)
        return round(mid * 100.0, 2) if abs(_npv(mid)) < 1e-2 else None

    @staticmethod
    def _count_trading_days_between(df_d: pd.DataFrame, prev_date: Optional[str], curr_date: str) -> int:
        if not prev_date:
            return 999
        if df_d is not None and not df_d.empty and "date" in df_d.columns:
            dates = df_d["date"].astype(str).tolist()
            between = [d for d in dates if prev_date < d <= curr_date]
            return len(between)
        try:
            d0 = datetime.datetime.strptime(prev_date, "%Y-%m-%d").date()
            d1 = datetime.datetime.strptime(curr_date, "%Y-%m-%d").date()
            return max(0, int((d1 - d0).days * 5 / 7))
        except Exception:
            return 0

    @classmethod
    def scan_dca_etf_candidates(cls, db: Session, limit: int = 15) -> Dict[str, Any]:
        """
        Scan 30 Core ETFs + User ETF Watchlist/Positions for the best ETFs to start or add DCA right now.
        Computes authentic 3-year historical percentile, weekly MA20 inflection status, MA250 discount,
        and recommended pyramid multiplier (2.0x / 1.5x / 1.0x).
        """
        etf_map: Dict[str, Dict[str, str]] = {}
        for item in CoreUniverseService.get_core_etfs():
            etf_map[item["symbol"]] = {
                "symbol": item["symbol"],
                "name": item["name"],
                "sector": item["industry"],
                "source": "核心ETF池",
            }
        # Include user's watchlist/position ETFs
        for w in db.query(Watchlist).all():
            if cls._is_etf_symbol(w.symbol) and w.symbol not in etf_map:
                etf_map[w.symbol] = {
                    "symbol": w.symbol,
                    "name": MarketDataService.get_stock_name(w.symbol),
                    "sector": w.category or "自选ETF",
                    "source": "用户自选",
                }
        for p in db.query(Position).filter(Position.current_volume > 0).all():
            if cls._is_etf_symbol(p.symbol) and p.symbol not in etf_map:
                etf_map[p.symbol] = {
                    "symbol": p.symbol,
                    "name": MarketDataService.get_stock_name(p.symbol),
                    "sector": "持仓ETF",
                    "source": "当前持仓",
                }

        active_plan_syms = {
            r.symbol for r in db.query(EtfDcaPaperPlan).filter(EtfDcaPaperPlan.status == "ACTIVE").all()
        }

        all_syms = list(etf_map.keys())
        quotes_map = MarketDataService.get_batch_realtime_quotes(all_syms)

        def _eval_one(sym: str) -> Optional[Dict[str, Any]]:
            meta = etf_map[sym]
            q = quotes_map.get(sym, {})
            df = MarketDataService.get_stock_kline(sym, days=750, preloaded_quote=q, allow_mock=False)
            if df is None or df.empty or len(df) < 60:
                return None
            df = df.drop_duplicates(subset=["date"], keep="last").sort_values("date").reset_index(drop=True)
            df_w = MarketDataService.resample_klines_to_period(df, period="week")
            last_bar = df.iloc[-1]
            curr_date = str(last_bar["date"])
            curr_p = float(q.get("current_price") or last_bar["close"] or 0.0)
            if curr_p <= 0:
                return None

            hist_pct = BacktestEngine._calc_rolling_hist_percentile(df, len(df) - 1, window=750)
            inf_ok, inf_note = BacktestEngine._is_weekly_inflection_up(df_w, curr_date)
            in_up_channel, w_ma10 = BacktestEngine._is_weekly_uptrend_channel(df_w, curr_date)
            ma250 = float(last_bar.get("ma250") or 0.0)
            ma250_diff_pct = round(((curr_p - ma250) / ma250) * 100.0, 2) if ma250 > 0 else 0.0
            mult = cls._calc_pyramid_multiplier(hist_pct) if hist_pct <= 55.0 else 0.0

            # Classify DCA suitability
            if hist_pct <= 55.0 and inf_ok:
                rec_strategy = "ETF_WEEKLY_INFLECTION_DCA"
                stage_tag = "🟢 黄金定投启动区 (低位周线拐头)"
                score = 80.0 + (55.0 - hist_pct) * 0.45 + (8.0 if ma250 > 0 and curr_p <= ma250 else 0.0)
            elif hist_pct <= 35.0:
                rec_strategy = "ETF_VALUE_PYRAMID_DCA"
                stage_tag = "🟡 深低位微笑曲线定投区"
                score = 70.0 + (45.0 - hist_pct) * 0.55
            elif ma250 > 0 and curr_p <= ma250 * 1.02 and hist_pct <= 50.0:
                rec_strategy = "ETF_MA250_VALUE_DCA"
                stage_tag = "🔵 年线下方价值吸筹区"
                score = 66.0 + (50.0 - hist_pct) * 0.4 + min(10.0, abs(min(0.0, ma250_diff_pct)) * 0.5)
            elif hist_pct >= 75.0:
                rec_strategy = "HOLD_OR_TP"
                stage_tag = "🔴 历史高位区 (停止定投/分批止盈)"
                score = 20.0
            else:
                rec_strategy = "WAIT"
                stage_tag = "⚪ 中性观察区 (等待回落或拐头)"
                score = 45.0 + max(0.0, (60.0 - hist_pct) * 0.3)

            return {
                "symbol": sym,
                "name": q.get("name") or meta["name"],
                "sector": meta["sector"],
                "source": meta["source"],
                "current_price": round(curr_p, 3),
                "pct_chg": q.get("pct_chg") or f"{float(last_bar.get('pct_chg') or 0.0):+.2f}%",
                "hist_pct_3y": hist_pct,
                "weekly_inflection_up": inf_ok,
                "weekly_inflection_note": inf_note or ("周线上升通道中" if in_up_channel else "周线尚在整固"),
                "ma250": round(ma250, 3) if ma250 > 0 else None,
                "ma250_diff_pct": ma250_diff_pct,
                "pyramid_multiplier": mult,
                "recommended_strategy_id": rec_strategy,
                "stage_tag": stage_tag,
                "dca_score": round(score, 1),
                "is_in_paper_plan": sym in active_plan_syms,
                "suitable_now": bool(hist_pct <= 55.0 and (inf_ok or hist_pct <= 35.0 or (ma250 > 0 and curr_p <= ma250 * 1.02))),
            }

        results: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(_eval_one, s) for s in all_syms]
            for fut in as_completed(futs):
                try:
                    r = fut.result()
                    if r:
                        results.append(r)
                except Exception as e:
                    logger.debug(f"ETF DCA candidate eval skipped: {e}")

        results.sort(key=lambda x: (1 if x["suitable_now"] else 0, x["dca_score"]), reverse=True)
        suitable_cnt = sum(1 for r in results if r["suitable_now"])
        return {
            "status": "success",
            "scanned_count": len(results),
            "suitable_count": suitable_cnt,
            "candidates": results[:limit],
            "all_etfs": results,
            "updated_at": bj_now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    @classmethod
    def _record_buy(
        cls,
        db: Session,
        plan: EtfDcaPaperPlan,
        price: float,
        budget_rmb: float,
        trade_date: str,
        hist_pct: float,
        multiplier: float,
        reason: str,
    ) -> Optional[EtfDcaPaperLog]:
        if price <= 0 or budget_rmb <= 0:
            return None
        shares = int(budget_rmb / price // 100) * 100
        if shares < 100:
            return None
        gross = round(shares * price, 2)
        fee = max(round(gross * COMMISSION_RATE, 2), MIN_COMMISSION)
        cost_add = round(gross + fee, 2)

        plan.current_shares = int(plan.current_shares or 0) + shares
        plan.cost_basis = round(float(plan.cost_basis or 0.0) + cost_add, 2)
        plan.total_invested = round(float(plan.total_invested or 0.0) + cost_add, 2)
        plan.total_fees = round(float(plan.total_fees or 0.0) + fee, 2)
        plan.avg_cost = round(plan.cost_basis / max(plan.current_shares, 1), 3)
        plan.tranches_bought = int(plan.tranches_bought or 0) + 1
        plan.peak_price = max(float(plan.peak_price or 0.0), price)
        plan.last_buy_date = trade_date
        plan.last_evaluated_at = bj_now()

        log = EtfDcaPaperLog(
            plan_id=plan.id,
            symbol=plan.symbol,
            name=plan.name,
            action="BUY",
            trade_date=trade_date,
            price=round(price, 3),
            shares=shares,
            amount=gross,
            fee=fee,
            tranche_no=plan.tranches_bought,
            avg_cost_after=plan.avg_cost,
            hist_pct=hist_pct,
            multiplier=multiplier,
            return_pct=None,
            net_profit=None,
            reason=reason,
            created_at=bj_now(),
        )
        db.add(log)
        return log

    @classmethod
    def _record_sell(
        cls,
        db: Session,
        plan: EtfDcaPaperPlan,
        price: float,
        ratio: float,
        trade_date: str,
        hist_pct: float,
        new_tp_stage: int,
        reason: str,
    ) -> Optional[EtfDcaPaperLog]:
        tot_sh = int(plan.current_shares or 0)
        if tot_sh <= 0 or price <= 0:
            return None
        if ratio >= 0.99:
            sell_sh = tot_sh
        else:
            sell_sh = int((tot_sh * ratio) // 100) * 100
            if sell_sh < 100:
                sell_sh = tot_sh if tot_sh <= 200 else 100
            sell_sh = min(sell_sh, tot_sh)
        if sell_sh <= 0:
            return None

        gross = round(sell_sh * price, 2)
        fee = max(round(gross * COMMISSION_RATE, 2), MIN_COMMISSION)  # ETF exempt from stamp duty
        net_proceeds = round(gross - fee, 2)

        frac = sell_sh / max(tot_sh, 1)
        slice_cost = round(float(plan.cost_basis or 0.0) * frac, 2)
        avg_buy = round(float(plan.cost_basis or 0.0) / max(tot_sh, 1), 3)
        net_pnl = round(net_proceeds - slice_cost, 2)
        ret_p = round((net_pnl / max(slice_cost, 1e-6)) * 100.0, 2)

        plan.current_shares = tot_sh - sell_sh
        plan.cost_basis = round(max(0.0, float(plan.cost_basis or 0.0) - slice_cost), 2)
        plan.realized_pnl = round(float(plan.realized_pnl or 0.0) + net_pnl, 2)
        plan.total_fees = round(float(plan.total_fees or 0.0) + fee, 2)
        plan.tp_stage = new_tp_stage
        plan.last_evaluated_at = bj_now()
        if plan.current_shares <= 0:
            plan.avg_cost = 0.0
            plan.status = "COMPLETED"

        log = EtfDcaPaperLog(
            plan_id=plan.id,
            symbol=plan.symbol,
            name=plan.name,
            action="SELL",
            trade_date=trade_date,
            price=round(price, 3),
            shares=sell_sh,
            amount=gross,
            fee=fee,
            tranche_no=new_tp_stage,
            avg_cost_after=avg_buy,
            hist_pct=hist_pct,
            multiplier=ratio,
            return_pct=ret_p,
            net_profit=net_pnl,
            reason=reason,
            created_at=bj_now(),
        )
        db.add(log)
        return log

    @classmethod
    def create_paper_plan(
        cls,
        db: Session,
        symbol: str,
        name: Optional[str] = None,
        strategy_id: str = "ETF_WEEKLY_INFLECTION_DCA",
        total_budget: float = 30000.0,
        base_tranches: int = 20,
        per_installment_amount: Optional[float] = None,
        dca_interval_days: int = 10,
        dca_weekday: int = -1,
        max_entry_pct: float = 55.0,
        tp1_pct: float = 0.18,
        tp2_pct: float = 0.32,
        tail_drawdown_pct: float = 0.12,
        buy_initial_now: bool = True,
    ) -> Dict[str, Any]:
        sym = MarketDataService.format_symbol(symbol)
        if not cls._is_etf_symbol(sym):
            raise ValueError("定投模拟盘仅支持 ETF 标的（如 51/56/58/159 开头），个股请使用波段/趋势策略")

        q = MarketDataService.get_realtime_quote(sym)
        resolved_name = name or q.get("name") or MarketDataService.get_stock_name(sym)

        eff_tranches = max(2, min(200, int(base_tranches)))
        if per_installment_amount is not None and float(per_installment_amount) > 0:
            eff_per_amt = round(float(per_installment_amount), 2)
            eff_budget = round(max(1000.0, float(total_budget), eff_per_amt * eff_tranches), 2)
        else:
            eff_budget = round(max(1000.0, float(total_budget)), 2)
            eff_per_amt = round(eff_budget / eff_tranches, 2)

        plan = EtfDcaPaperPlan(
            symbol=sym,
            name=resolved_name,
            strategy_id=strategy_id,
            total_budget=eff_budget,
            base_tranches=eff_tranches,
            per_installment_amount=eff_per_amt,
            dca_interval_days=max(1, int(dca_interval_days)),
            dca_weekday=int(dca_weekday),
            max_entry_pct=float(max_entry_pct),
            tp1_pct=float(tp1_pct),
            tp2_pct=float(tp2_pct),
            tail_drawdown_pct=float(tail_drawdown_pct),
            status="ACTIVE",
            tp_stage=0,
            created_at=bj_now(),
            last_evaluated_at=bj_now(),
        )
        db.add(plan)
        db.flush()

        initial_log = None
        if buy_initial_now:
            df = MarketDataService.get_stock_kline(sym, days=750, preloaded_quote=q, allow_mock=False)
            curr_p = float(q.get("current_price") or (df.iloc[-1]["close"] if (df is not None and not df.empty) else 0.0))
            hist_pct = BacktestEngine._calc_rolling_hist_percentile(df, len(df) - 1, window=750) if (df is not None and not df.empty) else 40.0
            mult = cls._calc_pyramid_multiplier(hist_pct) if hist_pct <= max_entry_pct else 1.0
            base_rmb = eff_per_amt
            trade_dt = MarketDataService.get_latest_trading_date()
            if curr_p > 0:
                initial_log = cls._record_buy(
                    db=db,
                    plan=plan,
                    price=curr_p,
                    budget_rmb=base_rmb * mult,
                    trade_date=trade_dt,
                    hist_pct=hist_pct,
                    multiplier=mult,
                    reason=f"模拟盘启动首笔底仓(基准¥{base_rmb:.0f}×{mult:.1f}x, 3年历史分位{hist_pct:.1f}%)",
                )

        db.commit()
        db.refresh(plan)
        return {
            "status": "success",
            "plan_id": plan.id,
            "symbol": plan.symbol,
            "name": plan.name,
            "total_budget": plan.total_budget,
            "base_tranches": plan.base_tranches,
            "per_installment_amount": plan.per_installment_amount,
            "initial_bought": bool(initial_log),
            "initial_shares": initial_log.shares if initial_log else 0,
            "message": f"已开启 {plan.name}({plan.symbol}) ETF 定投模拟盘（每次基准 ¥{eff_per_amt:.0f} × {eff_tranches} 份）" + (f"，并模拟建底仓 {initial_log.shares} 股" if initial_log else ""),
        }

    @classmethod
    async def evaluate_and_step_all_plans(cls, db: Session, push_wechat: bool = False) -> Dict[str, Any]:
        """
        Live Paper-Trading Stepper (run daily at 14:40 or manually):
        Checks every ACTIVE ETF DCA plan for:
          - Pyramid DCA add-on triggers (interval elapsed + hist_pct <= max_entry_pct + budget remaining)
          - 3-stage partial take-profit triggers (+18% / +32% / Weekly MA10 or 12% tail drawdown)
        Logs simulated executions to SQLite and optionally pushes WeChat alerts for mirror trading.
        """
        active_plans = db.query(EtfDcaPaperPlan).filter(EtfDcaPaperPlan.status == "ACTIVE").all()
        if not active_plans:
            return {"status": "success", "evaluated": 0, "triggered_actions": []}

        syms = list({p.symbol for p in active_plans})
        quotes_map = MarketDataService.get_batch_realtime_quotes(syms)
        today_str = MarketDataService.get_latest_trading_date()
        weekday_today = datetime.datetime.strptime(today_str, "%Y-%m-%d").weekday()
        triggered_actions: List[Dict[str, Any]] = []

        for plan in active_plans:
            q = quotes_map.get(plan.symbol, {})
            df = MarketDataService.get_stock_kline(plan.symbol, days=750, preloaded_quote=q, allow_mock=False)
            if df is None or df.empty:
                continue
            df = df.drop_duplicates(subset=["date"], keep="last").sort_values("date").reset_index(drop=True)
            df_w = MarketDataService.resample_klines_to_period(df, period="week")
            curr_p = float(q.get("current_price") or df.iloc[-1]["close"] or 0.0)
            if curr_p <= 0:
                continue

            hist_pct = BacktestEngine._calc_rolling_hist_percentile(df, len(df) - 1, window=750)
            _, w_ma10 = BacktestEngine._is_weekly_uptrend_channel(df_w, today_str)
            inf_ok, inf_note = BacktestEngine._is_weekly_inflection_up(df_w, today_str)
            ma250 = float(df.iloc[-1].get("ma250") or 0.0)

            plan.peak_price = max(float(plan.peak_price or 0.0), curr_p)
            plan.last_evaluated_at = bj_now()

            # 1. Check 3-stage partial take-profit (Zero hard stop-loss!)
            acted = False
            if (plan.current_shares or 0) > 0 and plan.last_buy_date != today_str:
                avg_c = float(plan.avg_cost or 0.0)
                profit_ratio = (curr_p - avg_c) / max(avg_c, 1e-6) if avg_c > 0 else 0.0
                peak_dd = (plan.peak_price - curr_p) / max(plan.peak_price, 1e-6) if plan.peak_price > 0 else 0.0

                if plan.tp_stage == 0 and (profit_ratio >= plan.tp1_pct or (hist_pct >= 78.0 and profit_ratio >= 0.10)):
                    log = cls._record_sell(
                        db, plan, curr_p, 0.30, today_str, hist_pct, 1,
                        f"上升通道一档止盈30% (浮盈{profit_ratio*100:+.1f}%, 3年分位{hist_pct:.0f}%)",
                    )
                    if log:
                        triggered_actions.append({"action": "SELL", "symbol": plan.symbol, "name": plan.name, "price": log.price, "shares": log.shares, "reason": log.reason})
                        acted = True
                elif plan.tp_stage == 1 and (profit_ratio >= plan.tp2_pct or (hist_pct >= 88.0 and profit_ratio >= 0.18)):
                    log = cls._record_sell(
                        db, plan, curr_p, 0.50, today_str, hist_pct, 2,
                        f"上升通道二档止盈50%余仓 (浮盈{profit_ratio*100:+.1f}%, 3年分位{hist_pct:.0f}%)",
                    )
                    if log:
                        triggered_actions.append({"action": "SELL", "symbol": plan.symbol, "name": plan.name, "price": log.price, "shares": log.shares, "reason": log.reason})
                        acted = True
                elif plan.tp_stage >= 1 and profit_ratio > 0.03 and ((w_ma10 > 0 and curr_p < w_ma10 * 0.99) or peak_dd >= plan.tail_drawdown_pct):
                    log = cls._record_sell(
                        db, plan, curr_p, 1.0, today_str, hist_pct, 3,
                        f"尾仓趋势止盈清仓 (破10周线/回撤{peak_dd*100:.1f}%, 锁盈{profit_ratio*100:+.1f}%)",
                    )
                    if log:
                        triggered_actions.append({"action": "SELL", "symbol": plan.symbol, "name": plan.name, "price": log.price, "shares": log.shares, "reason": log.reason})
                        acted = True

            # 2. Check DCA Buy / Pyramid Add-on
            if not acted and plan.tp_stage == 0 and plan.last_buy_date != today_str:
                rem_budget = max(0.0, float(plan.total_budget or 30000.0) * 1.15 - float(plan.total_invested or 0.0))
                bars_elapsed = cls._count_trading_days_between(df, plan.last_buy_date, today_str)
                weekday_ok = (plan.dca_weekday < 0 or plan.dca_weekday > 4) or (weekday_today == plan.dca_weekday)

                if rem_budget >= curr_p * 100 and hist_pct <= plan.max_entry_pct:
                    mult = cls._calc_pyramid_multiplier(hist_pct)
                    base_rmb = (
                        float(plan.per_installment_amount)
                        if (plan.per_installment_amount and float(plan.per_installment_amount) > 0)
                        else (float(plan.total_budget) / max(plan.base_tranches, 1))
                    )
                    should_buy = False
                    buy_reason = ""

                    if (plan.tranches_bought or 0) == 0:
                        if plan.strategy_id == "ETF_WEEKLY_INFLECTION_DCA":
                            if inf_ok:
                                should_buy = True
                                buy_reason = f"{inf_note} + 3年分位{hist_pct:.0f}%({mult:.1f}x首笔建仓)"
                        elif plan.strategy_id == "ETF_MA250_VALUE_DCA":
                            if weekday_ok and (ma250 <= 0 or curr_p <= ma250 * 1.02):
                                should_buy = True
                                buy_reason = f"年线下方价值首笔定投(3年分位{hist_pct:.0f}%, {mult:.1f}x)"
                        else:
                            if weekday_ok:
                                should_buy = True
                                buy_reason = f"历史低位金字塔首笔定投(3年分位{hist_pct:.0f}%, {mult:.1f}x)"
                    elif bars_elapsed >= plan.dca_interval_days and weekday_ok:
                        if plan.strategy_id != "ETF_MA250_VALUE_DCA" or ma250 <= 0 or curr_p <= ma250 * 1.03:
                            should_buy = True
                            buy_reason = f"低位金字塔定投加仓({mult:.1f}x, 3年分位{hist_pct:.0f}%, 间隔{bars_elapsed}交易日)"

                    if should_buy:
                        log = cls._record_buy(
                            db, plan, curr_p, min(base_rmb * mult, rem_budget),
                            today_str, hist_pct, mult, buy_reason,
                        )
                        if log:
                            triggered_actions.append({"action": "BUY", "symbol": plan.symbol, "name": plan.name, "price": log.price, "shares": log.shares, "reason": log.reason})

        db.commit()

        if push_wechat and triggered_actions:
            try:
                from database import PushConfig
                from services.notifier import send_wechat_notification
                push_cfg = db.query(PushConfig).first()
                if push_cfg and push_cfg.is_enabled and push_cfg.secret_key:
                    lines = [f"### 🛡️ ETF 定投模拟盘今日触发 {len(triggered_actions)} 笔操作（可同步实盘）"]
                    for act in triggered_actions:
                        badge = "🟢 买入定投" if act["action"] == "BUY" else "🔴 分批止盈"
                        lines.append(f"- **{badge} {act['name']} (`{act['symbol']}`)**: ¥{act['price']:.3f} × **{act['shares']}股** — {act['reason']}")
                    await send_wechat_notification(
                        title=f"🛡️ ETF定投模拟盘触发 {len(triggered_actions)} 笔调仓提醒",
                        content_md="\n".join(lines),
                        channel=push_cfg.channel,
                        secret_key=push_cfg.secret_key,
                    )
            except Exception as pe:
                logger.warning(f"Failed pushing ETF DCA paper alert: {pe}")

        return {"status": "success", "evaluated": len(active_plans), "triggered_actions": triggered_actions}

    @classmethod
    def list_paper_plans(cls, db: Session) -> Dict[str, Any]:
        """List all ETF DCA paper plans with live mark-to-market PnL, XIRR, progress, next-step hints, and logs."""
        plans = db.query(EtfDcaPaperPlan).order_by(desc(EtfDcaPaperPlan.id)).all()
        if not plans:
            return {
                "status": "success",
                "summary": {
                    "active_count": 0,
                    "total_plans": 0,
                    "total_invested": 0.0,
                    "total_market_value": 0.0,
                    "total_pnl": 0.0,
                    "total_return_pct": 0.0,
                    "xirr_pct": None,
                },
                "plans": [],
            }

        syms = list({p.symbol for p in plans})
        quotes_map = MarketDataService.get_batch_realtime_quotes(syms)
        plan_ids = [p.id for p in plans]
        all_logs = db.query(EtfDcaPaperLog).filter(EtfDcaPaperLog.plan_id.in_(plan_ids)).order_by(desc(EtfDcaPaperLog.id)).all()
        logs_by_plan: Dict[int, List[Dict[str, Any]]] = {}
        raw_logs_by_plan: Dict[int, List[EtfDcaPaperLog]] = {}
        for lg in all_logs:
            raw_logs_by_plan.setdefault(lg.plan_id, []).append(lg)
            logs_by_plan.setdefault(lg.plan_id, []).append({
                "id": lg.id,
                "action": lg.action,
                "trade_date": lg.trade_date,
                "price": lg.price,
                "shares": lg.shares,
                "amount": lg.amount,
                "fee": lg.fee,
                "tranche_no": lg.tranche_no,
                "avg_cost_after": lg.avg_cost_after,
                "hist_pct": lg.hist_pct,
                "multiplier": lg.multiplier,
                "return_pct": lg.return_pct,
                "net_profit": lg.net_profit,
                "reason": lg.reason,
            })

        out_plans = []
        agg_invested = 0.0
        agg_mkt = 0.0
        agg_pnl = 0.0
        active_cnt = 0
        agg_cashflows: List[Tuple[datetime.date, float]] = []
        today_dt = bj_now().date()

        for p in plans:
            q = quotes_map.get(p.symbol, {})
            curr_p = float(q.get("current_price") or p.avg_cost or 0.0)
            mkt_val = round(curr_p * int(p.current_shares or 0), 2)
            unrealized = round(mkt_val - float(p.cost_basis or 0.0), 2) if (p.current_shares or 0) > 0 else 0.0
            total_pnl = round(float(p.realized_pnl or 0.0) + unrealized, 2)
            tot_inv = float(p.total_invested or 0.0)
            tot_ret_pct = round((total_pnl / tot_inv) * 100.0, 2) if tot_inv > 0 else 0.0
            holding_ret_pct = round(((curr_p - p.avg_cost) / p.avg_cost) * 100.0, 2) if (p.avg_cost and p.avg_cost > 0 and p.current_shares > 0) else 0.0

            if p.status == "ACTIVE":
                active_cnt += 1
            agg_invested += tot_inv
            agg_mkt += mkt_val
            agg_pnl += total_pnl

            # Build cashflows for per-plan and aggregate XIRR
            plan_cfs: List[Tuple[datetime.date, float]] = []
            max_log_dt: Optional[datetime.date] = None
            for lg in reversed(raw_logs_by_plan.get(p.id, [])):
                try:
                    lg_dt = datetime.datetime.strptime(str(lg.trade_date)[:10], "%Y-%m-%d").date()
                except Exception:
                    continue
                if max_log_dt is None or lg_dt > max_log_dt:
                    max_log_dt = lg_dt
                amt = float(lg.amount or 0.0)
                fee = float(lg.fee or 0.0)
                if str(lg.action or "").upper() == "BUY":
                    cf = -(amt + fee)
                else:
                    cf = amt - fee
                plan_cfs.append((lg_dt, cf))
                agg_cashflows.append((lg_dt, cf))

            if (p.current_shares or 0) > 0 and mkt_val > 0:
                term_dt = max(today_dt, max_log_dt) if max_log_dt else today_dt
                plan_cfs.append((term_dt, mkt_val))

            plan_xirr_pct = cls._calc_xirr(plan_cfs)

            tp1_target = round(p.avg_cost * (1.0 + p.tp1_pct), 3) if p.avg_cost > 0 else None
            tp2_target = round(p.avg_cost * (1.0 + p.tp2_pct), 3) if p.avg_cost > 0 else None
            stage_label = {0: "定投吸筹期", 1: "已一档止盈(30%)", 2: "已二档止盈(65%)", 3: "已清仓结案"}.get(p.tp_stage, "定投吸筹期")

            out_plans.append({
                "id": p.id,
                "symbol": p.symbol,
                "name": q.get("name") or p.name,
                "strategy_id": p.strategy_id,
                "status": p.status,
                "tp_stage": p.tp_stage,
                "stage_label": stage_label,
                "total_budget": p.total_budget,
                "base_tranches": p.base_tranches,
                "per_installment_amount": (
                    round(float(p.per_installment_amount), 2)
                    if (p.per_installment_amount and float(p.per_installment_amount) > 0)
                    else round(float(p.total_budget or 0.0) / max(p.base_tranches or 1, 1), 2)
                ),
                "dca_interval_days": p.dca_interval_days,
                "dca_weekday": p.dca_weekday,
                "max_entry_pct": p.max_entry_pct,
                "tp1_pct": p.tp1_pct,
                "tp2_pct": p.tp2_pct,
                "tail_drawdown_pct": p.tail_drawdown_pct,
                "current_price": round(curr_p, 3),
                "pct_chg": q.get("pct_chg") or "0.00%",
                "current_shares": p.current_shares,
                "avg_cost": p.avg_cost,
                "cost_basis": p.cost_basis,
                "market_value": mkt_val,
                "total_invested": tot_inv,
                "unrealized_pnl": unrealized,
                "realized_pnl": p.realized_pnl,
                "total_pnl": total_pnl,
                "holding_return_pct": holding_ret_pct,
                "total_return_pct": tot_ret_pct,
                "xirr_pct": plan_xirr_pct,
                "tranches_bought": p.tranches_bought,
                "last_buy_date": p.last_buy_date,
                "tp1_target_price": tp1_target,
                "tp2_target_price": tp2_target,
                "created_at": p.created_at.strftime("%Y-%m-%d %H:%M") if p.created_at else "",
                "logs": logs_by_plan.get(p.id, []),
            })

        if agg_mkt > 0:
            max_agg_dt = max((d for d, _ in agg_cashflows), default=today_dt)
            agg_cashflows.append((max(today_dt, max_agg_dt), round(agg_mkt, 2)))
        agg_xirr_pct = cls._calc_xirr(agg_cashflows)

        return {
            "status": "success",
            "summary": {
                "active_count": active_cnt,
                "total_plans": len(out_plans),
                "total_invested": round(agg_invested, 2),
                "total_market_value": round(agg_mkt, 2),
                "total_pnl": round(agg_pnl, 2),
                "total_return_pct": round((agg_pnl / agg_invested) * 100.0, 2) if agg_invested > 0 else 0.0,
                "xirr_pct": agg_xirr_pct,
            },
            "plans": out_plans,
        }
