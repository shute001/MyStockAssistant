"""
Quantitative Strategy Backtesting & Validation Engine for A-Shares
Rigorous, zero-lookahead (Bar t signal -> Bar t+1 Open execution), realistic friction
(T+1, stamp duty, commissions, slippage, 10%/20%/30%/ST price limits, 688 200-share lots,
and authentic CSI 300 sh000300 benchmark).
"""
import logging
import math
from typing import Dict, List, Any, Optional, Tuple
import pandas as pd
import numpy as np

from database import SessionLocal, Watchlist, Position, StockKline
from services.market_data import MarketDataService

logger = logging.getLogger(__name__)


class BacktestEngine:
    """
    Production-grade A-share strategy backtesting engine with realistic market constraints.
    Features:
    - Strict Zero Lookahead Bias:
        * Entry signals & close-based indicator exits on Bar t Close -> queued and executed at Bar t+1 Open with slippage.
        * Pre-set hard stop-loss / target-profit price levels execute intrabar (conservative stop-first if both hit on same bar).
    - Realistic A-Share Market Microstructure & Friction:
        * Stamp Duty: 0.05% on sell only
        * Commission: 0.025% bilateral (min 5 RMB per order)
        * Slippage: 0.10% ~ 0.15% per trade
        * T+1 constraint: Shares bought on day T cannot be sold until day T+1
        * Board Price Limits: ±10% Main/ETF, ±20% ChiNext(300)/STAR(688), ±30% BSE(8/4/92), ±5% ST
          (Limit-up at open rejects buy; limit-down lock defers sell to next tradable session)
        * STAR Market (688) 200-share minimum lot constraint
    - Authentic CSI 300 (sh000300) Index Benchmark (eliminating pool survivorship bias) + Equal-Weight Pool reference.
    """

    DEFAULT_COMMISSION_RATE = 0.00025  # 0.025% (万2.5)
    DEFAULT_MIN_COMMISSION = 5.0       # 最低 5 元
    DEFAULT_STAMP_DUTY_RATE = 0.0005   # 0.05% (印花税仅卖出收取)
    DEFAULT_SLIPPAGE_RATE = 0.0010     # 0.10% 滑点冲击成本

    PRESET_STRATEGIES = {
        "SEPA_PIVOT_BREAKOUT": {
            "name": "RPS相对强度+VCP波动收敛突破战法 (统一核心)",
            "tier": "⚡ 中短趋势突破",
            "description": "RPS/60日强势领涨 + 前期VCP波动收敛后放量突破20日箱体上沿，次日开盘买入；ATR动态硬止损，浮盈后破MA10或破MA20离场。",
            "default_params": {
                "breakout_period": 20,
                "min_vol_ratio": 1.35,
                "max_vcp_ratio": 0.92,
                "atr_stop_mult": 2.0,
                "hard_stop_loss_pct": 0.06,
                "target_profit_pct": 0.16,
                "exit_ma": 10,
            }
        },
        "MULTI_TF_TREND_PULLBACK": {
            "name": "多周期顺势回踩波段战法 (统一核心)",
            "tier": "📈 中线波段",
            "description": "周线站稳MA20生命线 + 60日趋势R²稳健向上 + 回踩MA10/MA20缩量企稳或KDJ21金叉，次日开盘建仓；破MA20或高点回撤5%止盈离场。",
            "default_params": {
                "min_trend_r2": 0.45,
                "max_ma20_bias": 0.035,
                "atr_stop_mult": 2.0,
                "hard_stop_loss_pct": 0.07,
                "target_profit_pct": 0.22,
                "exit_ma": 20,
            }
        },
        "ETF_WEEKLY_INFLECTION_DCA": {
            "name": "长线ETF·低位周线拐头+金字塔定投分批止盈 (定投专享)",
            "tier": "🛡️ 长线ETF定投",
            "is_dca": True,
            "description": "【专享定投引擎·全程不止损】结合3年历史百分位过滤高位假反转：仅在历史分位≤55%且周MA20走平拐头向上时启动建仓，越低定投倍数越高(≤15%买2x, ≤30%买1.5x, ≤50%买1x)；进入上升通道后三档分批止盈(+18%卖30%、+32%再卖50%、破10周线清尾仓)。",
            "default_params": {
                "base_tranches": 8,
                "dca_interval_days": 10,
                "max_entry_pct": 55.0,
                "tp1_pct": 0.18,
                "tp2_pct": 0.32,
                "tail_drawdown_pct": 0.12,
                "max_positions": 3,
            }
        },
        "ETF_VALUE_PYRAMID_DCA": {
            "name": "长线ETF·历史百分位金字塔定投+分批止盈 (定投专享)",
            "tier": "🛡️ 长线ETF定投",
            "is_dca": True,
            "description": "【专享定投引擎·全程不止损】不猜拐点，纯靠微笑曲线：双周检查3年历史分位，≤15%买2倍、15~30%买1.5倍、30~50%买1倍，>50%停止加仓；高位上升通道三档分批止盈(+20%卖30%、+35%再卖50%、破10周线清尾仓)。",
            "default_params": {
                "base_tranches": 8,
                "dca_interval_days": 10,
                "max_entry_pct": 50.0,
                "tp1_pct": 0.20,
                "tp2_pct": 0.35,
                "tail_drawdown_pct": 0.12,
                "max_positions": 3,
            }
        },
        "ETF_MA250_VALUE_DCA": {
            "name": "长线ETF·年线下方定投吸筹+上升通道止盈 (定投专享)",
            "tier": "🛡️ 长线ETF定投",
            "is_dca": True,
            "description": "【专享定投引擎·全程不止损】股价位于年线(MA250)下方且历史分位≤45%时双周越跌越买(低于年线10%/20%分别加码1.5x/2x)；站上年线走入上升通道后三档分批止盈。",
            "default_params": {
                "base_tranches": 8,
                "dca_interval_days": 10,
                "max_entry_pct": 45.0,
                "tp1_pct": 0.18,
                "tp2_pct": 0.32,
                "tail_drawdown_pct": 0.12,
                "max_positions": 3,
            }
        },
        "ETF_MOMENTUM_GRID": {
            "name": "核心ETF动量轮动与ATR网格战法 (统一核心)",
            "tier": "🛡️ 长线/ETF配置",
            "description": "站稳MA20按20/60日动量扣回撤轮动领涨ETF，或1年分位≤30%低估企稳吸筹；跌破MA20轮出或ATR止损。",
            "default_params": {
                "min_ret20": 0.5,
                "atr_grid_mult": 1.5,
                "hard_stop_loss_pct": 0.07,
                "target_profit_pct": 0.18,
                "exit_ma": 20,
            }
        },
        "HIGH_DIVIDEND_DEFENSE": {
            "name": "红利低波PB-ROE高股息防御战法 (统一核心)",
            "tier": "🛡️ 长线价值防御",
            "description": "60日年化低波动 + 站稳MA60稳健趋势低吸；ATR宽幅防守，跌破MA60超3%破位止损。",
            "default_params": {
                "max_vol_60_ann": 30.0,
                "atr_stop_mult": 2.2,
                "hard_stop_loss_pct": 0.08,
                "target_profit_pct": 0.20,
                "exit_ma": 60,
            }
        },
        "WEEKLY_MA5_KDJ21": {
            "name": "周线MA5+KDJ(21)低位金叉波段战法 (经典)",
            "tier": "📈 中线波段",
            "description": "KDJ(21,3,3)在50以下低位金叉，且连续2周站稳5周均线，次日开盘建仓；跌破5周均线(敏捷止盈)或10周生命线次日开盘离场。",
            "default_params": {
                "kdj_period": 21,
                "kdj_max_val": 52.0,
                "weeks_above_ma5": 2,
                "exit_mode": "BREAK_MA5_OR_MA10",
                "hard_stop_loss_pct": 0.07,
            }
        },
        "TREND_SURFING_MOMENTUM": {
            "name": "均线推土机顺势慢牛战法 (经典)",
            "tier": "📈 中线波段",
            "description": "MA5>MA10>MA20多头顺势爬坡，价格贴合短期均线(乖离率<3.0%)次日开盘右侧建仓；跌破MA10或跌幅达5%纪律止损离场。",
            "default_params": {
                "max_bias_ma5": 0.030,
                "min_daily_pct": 0.5,
                "max_daily_pct": 3.2,
                "stop_loss_pct": 0.05,
                "exit_ma": 10
            }
        },
        "MA520_GOLDEN_CROSS": {
            "name": "520 经典均线趋势战法 (经典)",
            "tier": "📈 中线波段",
            "description": "MA5上穿MA20金叉且MA20趋势向上，次日开盘进场；收盘有效击破MA20生命线次日开盘离场。",
            "default_params": {
                "stop_loss_pct": 0.06,
                "exit_ma": 20
            }
        }
    }

    PRESET_POOLS = {
        "WATCHLIST": "用户自选重点池 (精选前20只高优)",
        "POSITIONS": "用户现有实盘持仓池 (当前在持标的)",
        "CSI300_CORE": "沪深300核心权重白马池 (20只核心龙头)",
        "TECH_LEADERS": "自主可控成长龙头池 (15只核心标的)",
        "ETF_CORE": "核心宽基与行业ETF池 (10只核心ETF)"
    }

    CSI300_CORE_SYMBOLS = [
        "600519", "300750", "601318", "000858", "600036",
        "002594", "601899", "600900", "601166", "000333",
        "600276", "688981", "601088", "002415", "600030",
        "000001", "600887", "601988", "603259", "002475"
    ]

    TECH_LEADER_SYMBOLS = [
        "688981", "300750", "002475", "002230", "688012",
        "688008", "002371", "300033", "603501", "300124",
        "688041", "002049", "603986", "300661", "002415"
    ]

    ETF_CORE_SYMBOLS = [
        "510300", "159915", "588000", "512880", "512480",
        "512660", "515030", "159928", "512010", "159949"
    ]

    @staticmethod
    def _get_price_limit_pct(symbol: str, name: str = "") -> float:
        """Return statutory A-share daily price limit ratio by board & ST status."""
        if "ST" in (name or "").upper():
            return 0.05
        if symbol.startswith(("300", "301", "688", "689")):
            return 0.20
        if symbol.startswith(("8", "4", "92")):
            return 0.30
        return 0.10

    @staticmethod
    def _min_lot_shares(symbol: str) -> int:
        """STAR Market (688/689) requires minimum 200 shares per order; others 100 shares."""
        return 200 if symbol.startswith(("688", "689")) else 100

    @classmethod
    def _calc_board_shares(cls, symbol: str, budget: float, exec_price: float) -> int:
        if exec_price <= 0 or budget <= 0:
            return 0
        min_lot = cls._min_lot_shares(symbol)
        shares = int(budget / exec_price // 100) * 100
        return shares if shares >= min_lot else 0

    @staticmethod
    def _get_prev_close(df_d: pd.DataFrame, current_date: str) -> Optional[float]:
        if current_date not in df_d.index:
            return None
        loc = df_d.index.get_loc(current_date)
        if isinstance(loc, slice) or isinstance(loc, np.ndarray):
            return None
        if loc > 0:
            prev_c = float(df_d.iloc[loc - 1]["close"])
            return prev_c if prev_c > 0 else None
        return None

    @staticmethod
    def _is_limit_up_at_open(open_p: float, prev_close: Optional[float], limit_pct: float) -> bool:
        if not prev_close or prev_close <= 0:
            return False
        limit_up_p = round(prev_close * (1.0 + limit_pct), 2)
        return open_p >= (limit_up_p - 0.01)

    @staticmethod
    def _is_locked_limit_down(high_p: float, prev_close: Optional[float], limit_pct: float) -> bool:
        """True when the entire session is locked at limit-down (high <= limit_down), so sell orders cannot fill."""
        if not prev_close or prev_close <= 0:
            return False
        limit_down_p = round(prev_close * (1.0 - limit_pct), 2)
        return high_p <= (limit_down_p + 0.01)

    @classmethod
    def run_backtest(
        cls,
        strategy_id: str,
        symbol: Optional[str] = None,
        pool_type: Optional[str] = None,
        days: int = 500,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        initial_capital: float = 100000.0,
        slippage_rate: float = DEFAULT_SLIPPAGE_RATE,
        commission_rate: float = DEFAULT_COMMISSION_RATE,
        stamp_duty_rate: float = DEFAULT_STAMP_DUTY_RATE,
        custom_params: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Main entry point for running a backtest on a single symbol or a stock pool."""
        if strategy_id not in cls.PRESET_STRATEGIES:
            strategy_id = "WEEKLY_MA5_KDJ21"

        strategy_meta = cls.PRESET_STRATEGIES[strategy_id]
        params = {**strategy_meta["default_params"], **(custom_params or {})}

        symbols_to_test = []
        target_desc = ""

        if symbol and symbol.strip():
            clean_sym = MarketDataService.format_symbol(symbol.strip())
            symbols_to_test = [clean_sym]
            target_desc = f"{MarketDataService.get_stock_name(clean_sym)} ({clean_sym})"
        else:
            pool_key = pool_type or "WATCHLIST"
            symbols_to_test, target_desc = cls._resolve_pool_symbols(pool_key)

        if not symbols_to_test:
            symbols_to_test = ["600519", "300750", "688981"]
            target_desc = "默认精选池 (茅台、宁德、中芯国际)"

        logger.info(f"Running zero-lookahead backtest '{strategy_id}' on {len(symbols_to_test)} symbols over {days} days...")

        if strategy_meta.get("is_dca"):
            results = cls._simulate_dca_portfolio(
                symbols=symbols_to_test,
                strategy_id=strategy_id,
                params=params,
                days=days,
                start_date=start_date,
                end_date=end_date,
                initial_capital=initial_capital,
                slippage_rate=slippage_rate,
                commission_rate=commission_rate,
                stamp_duty_rate=stamp_duty_rate,
            )
        else:
            results = cls._simulate_portfolio(
                symbols=symbols_to_test,
                strategy_id=strategy_id,
                params=params,
                days=days,
                start_date=start_date,
                end_date=end_date,
                initial_capital=initial_capital,
                slippage_rate=slippage_rate,
                commission_rate=commission_rate,
                stamp_duty_rate=stamp_duty_rate
            )

        results["strategy_id"] = strategy_id
        results["strategy_name"] = strategy_meta["name"]
        results["strategy_tier"] = strategy_meta["tier"]
        results["strategy_description"] = strategy_meta["description"]
        results["target_desc"] = target_desc
        results["test_days"] = results.get("test_days", days)
        results["start_date"] = results.get("start_date", start_date or "")
        results["end_date"] = results.get("end_date", end_date or "")
        if results.get("start_date") and results.get("end_date"):
            results["date_range_desc"] = f"{results['start_date']} 至 {results['end_date']} (共 {results['test_days']} 个交易日)"
        else:
            results["date_range_desc"] = f"近 {results['test_days']} 个交易日"

        return results

    @classmethod
    def _fetch_single_stock_data(cls, sym: str, days: int, start_date: Optional[str] = None) -> Optional[Tuple[str, Dict[str, Any], List[str]]]:
        """Fetch and prepare daily & weekly K-line data for a single symbol (runs concurrently in thread pool)"""
        try:
            fetch_days = 1200 if start_date else max(days + 80, 250)
            df = MarketDataService.get_stock_kline(sym, days=fetch_days)
            if df.empty or len(df) < 10:
                return None
            df = df.drop_duplicates(subset=["date"], keep="last").sort_values("date").reset_index(drop=True)
            df_weekly = MarketDataService.resample_klines_to_period(df, period="week")
            s_dict = {
                "name": MarketDataService.get_stock_name(sym),
                "df_daily": df,
                "df_weekly": df_weekly.sort_values("date").reset_index(drop=True) if not df_weekly.empty else pd.DataFrame()
            }
            dates_list = [str(d) for d in df["date"].tolist()]
            return sym, s_dict, dates_list
        except Exception as e:
            logger.warning(f"Error preparing backtest data for {sym}: {e}")
            return None

    @classmethod
    def _resolve_pool_symbols(cls, pool_key: str, max_pool_size: int = 20) -> Tuple[List[str], str]:
        """Resolve predefined symbol pool into list of symbols with sensible caps for fast execution"""
        with SessionLocal() as db:
            if pool_key == "WATCHLIST":
                items = db.query(Watchlist).order_by(Watchlist.id.desc()).all()
                syms = []
                seen = set()
                for w in items:
                    if w.symbol not in seen:
                        seen.add(w.symbol)
                        syms.append(w.symbol)
                total_cnt = len(syms)
                capped = syms[:max_pool_size]
                return capped if capped else cls.CSI300_CORE_SYMBOLS[:10], f"自选股重点池 (精选前 {len(capped)} 只，总监控 {total_cnt} 只)"
            elif pool_key == "POSITIONS":
                items = db.query(Position).filter(Position.current_volume > 0).all()
                syms = sorted(list(set([p.symbol for p in items])))
                capped = syms[:max_pool_size]
                return capped if capped else cls.CSI300_CORE_SYMBOLS[:10], f"实盘在持标的池 (前 {len(capped)} 只)"
            elif pool_key == "CSI300_CORE":
                return cls.CSI300_CORE_SYMBOLS, f"沪深300核心白马池 ({len(cls.CSI300_CORE_SYMBOLS)} 只)"
            elif pool_key == "TECH_LEADERS":
                return cls.TECH_LEADER_SYMBOLS, f"科技成长龙头池 ({len(cls.TECH_LEADER_SYMBOLS)} 只)"
            elif pool_key == "ETF_CORE":
                return cls.ETF_CORE_SYMBOLS, f"核心宽基与行业ETF池 ({len(cls.ETF_CORE_SYMBOLS)} 只)"
            else:
                return cls.CSI300_CORE_SYMBOLS[:10], "精选默认池"

    @classmethod
    def _simulate_portfolio(
        cls,
        symbols: List[str],
        strategy_id: str,
        params: Dict[str, Any],
        days: int,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        initial_capital: float = 100000.0,
        slippage_rate: float = DEFAULT_SLIPPAGE_RATE,
        commission_rate: float = DEFAULT_COMMISSION_RATE,
        stamp_duty_rate: float = DEFAULT_STAMP_DUTY_RATE
    ) -> Dict[str, Any]:
        """
        Multi-asset event-driven portfolio simulator:
        - Signal generated at Bar t Close -> Queued -> Executed at Bar t+1 Open * (1 ± slippage)
        - A-share T+1 settlement, 10%/20%/30%/ST price limits, 688 200-share lots
        - Authentic CSI 300 (sh000300) index benchmark + pool equal-weight reference
        """
        import time
        import concurrent.futures

        t_start = time.time()
        stock_data = {}
        all_dates = set()

        max_workers = min(12, max(1, len(symbols)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_sym = {executor.submit(cls._fetch_single_stock_data, sym, days, start_date): sym for sym in symbols}
            for fut in concurrent.futures.as_completed(future_to_sym):
                res = fut.result()
                if res:
                    sym, s_dict, d_list = res
                    stock_data[sym] = s_dict
                    all_dates.update(d_list)

        elapsed = time.time() - t_start
        logger.info(f"[Backtest Concurrency] Parallel fetched K-line data for {len(stock_data)}/{len(symbols)} symbols in {elapsed:.2f}s ({max_workers} threads).")

        sorted_dates = sorted(list(all_dates))
        if start_date:
            sorted_dates = [d for d in sorted_dates if d >= start_date]
        if end_date:
            sorted_dates = [d for d in sorted_dates if d <= end_date]

        if not start_date and len(sorted_dates) > days:
            sorted_dates = sorted_dates[-days:]

        if not stock_data or len(sorted_dates) < 10:
            date_hint = f"所选区间【{start_date or '最早'} 至 {end_date or '最新'}】" if (start_date or end_date) else f"近 {days} 个交易日"
            available_min = min(all_dates) if all_dates else "无"
            available_max = max(all_dates) if all_dates else "无"
            return cls._empty_backtest_result(
                initial_capital,
                f"标的在{date_hint}内可交易历史数据不足 (仅匹配到 {len(sorted_dates)} 个交易日)。当前可用数据范围为 {available_min} 至 {available_max}，建议调整时间区间。"
            )

        # Position Sizing & Auto-scaling for high-priced single stock (e.g., 600519 or 688xxx 200-share lot)
        if len(symbols) == 1:
            max_positions = 1
            pos_allocation = 1.0
            sym0 = symbols[0]
            if sym0 in stock_data and not stock_data[sym0]["df_daily"].empty:
                first_close = float(stock_data[sym0]["df_daily"].iloc[0]["close"])
                min_lot0 = cls._min_lot_shares(sym0)
                min_lot_cost = first_close * min_lot0 * 1.05
                if initial_capital < min_lot_cost:
                    scaled_cap = float(math.ceil(min_lot_cost * 1.25 / 50000.0) * 50000.0)
                    logger.info(f"Auto-scaling initial_capital from {initial_capital} to {scaled_cap} for {sym0} (lot={min_lot0}, price={first_close})")
                    initial_capital = scaled_cap
        else:
            max_positions = int(params.get("max_positions") or min(max(3, len(symbols)), 5))
            pos_allocation = 1.0 / max_positions

        cash = initial_capital
        positions: Dict[str, Dict[str, Any]] = {}
        pending_entries: List[Tuple[str, Dict[str, Any], str]] = []  # (sym, sig_dict, signal_date)
        pending_exits: Dict[str, str] = {}  # {sym: exit_reason}
        completed_trades: List[Dict[str, Any]] = []
        equity_curve: List[Dict[str, Any]] = []
        rejected_limit_up_count = 0
        deferred_limit_down_count = 0

        total_fees = 0.0
        peak_equity = initial_capital

        stock_indexed = {}
        for sym, d_dict in stock_data.items():
            df_d = d_dict["df_daily"].copy()
            df_d.set_index("date", inplace=True)
            stock_indexed[sym] = {
                "name": d_dict["name"],
                "daily": df_d,
                "weekly": d_dict["df_weekly"],
                "limit_pct": cls._get_price_limit_pct(sym, d_dict["name"]),
            }

        # Secondary Reference: Equal-weighted Buy & Hold of tested symbols
        pool_benchmark_base = {}
        for sym, s_obj in stock_indexed.items():
            for d in sorted_dates:
                if d in s_obj["daily"].index:
                    pool_benchmark_base[sym] = float(s_obj["daily"].loc[d]["close"])
                    break

        # Primary Authentic Market Benchmark: CSI 300 Index (sh000300)
        bench_fetch_days = 1200 if start_date else max(len(sorted_dates) + 60, 260)
        df_csi300 = MarketDataService.get_index_kline("sh000300", days=bench_fetch_days)
        csi300_map: Dict[str, float] = {}
        csi300_base_val: Optional[float] = None
        if not df_csi300.empty:
            raw_idx_map = {str(r["date"]): float(r["close"]) for _, r in df_csi300.iterrows() if float(r["close"]) > 0}
            last_known_idx = None
            # Seed last_known_idx from latest bar <= sorted_dates[0]
            prior_idx_dates = [d for d in sorted(raw_idx_map.keys()) if d <= sorted_dates[0]]
            if prior_idx_dates:
                last_known_idx = raw_idx_map[prior_idx_dates[-1]]
            for d in sorted_dates:
                if d in raw_idx_map:
                    last_known_idx = raw_idx_map[d]
                if last_known_idx is not None:
                    csi300_map[d] = last_known_idx
            if sorted_dates[0] in csi300_map and csi300_map[sorted_dates[0]] > 0:
                csi300_base_val = csi300_map[sorted_dates[0]]

        benchmark_name = "沪深300指数 (sh000300)" if csi300_base_val else (
            "个股买入持有基准" if len(symbols) == 1 else "标的池等权基准 (离线回退)"
        )

        def _record_sell(sym_code: str, pos_obj: Dict[str, Any], sell_dt: str, exec_sell_p: float, reason_str: str):
            nonlocal cash, total_fees
            shares_cnt = pos_obj["shares"]
            gross_amt = round(shares_cnt * exec_sell_p, 2)
            stamp = round(gross_amt * stamp_duty_rate, 2)
            comm_fee = max(round(gross_amt * commission_rate, 2), cls.DEFAULT_MIN_COMMISSION)
            sell_fee_total = stamp + comm_fee
            net_amt = gross_amt - sell_fee_total
            total_fees += sell_fee_total
            cash += net_amt

            net_pnl = round(net_amt - pos_obj["cost_basis"], 2)
            ret_p = round(net_pnl / pos_obj["cost_basis"] * 100, 2)
            completed_trades.append({
                "trade_id": len(completed_trades) + 1,
                "symbol": sym_code,
                "name": pos_obj["name"],
                "signal_date": pos_obj.get("signal_date", pos_obj["buy_date"]),
                "buy_date": pos_obj["buy_date"],
                "buy_price": pos_obj["buy_price"],
                "entry_signal": pos_obj.get("entry_signal", "战法买点共振启动"),
                "sell_date": sell_dt,
                "sell_price": round(exec_sell_p, 2),
                "shares": shares_cnt,
                "holding_days": max(1, pos_obj["bars_held"]),
                "net_profit": net_pnl,
                "return_pct": ret_p,
                "exit_reason": reason_str,
                "total_fee": round(pos_obj["buy_fee"] + sell_fee_total, 2),
            })

        # 3. Step day by day through chronological timeline
        for idx, current_date in enumerate(sorted_dates):
            # A. Unlock T+1 for positions bought strictly before today
            for sym, pos in positions.items():
                if pos["buy_date"] < current_date:
                    pos["can_sell"] = True
                    if current_date in stock_indexed[sym]["daily"].index:
                        pos["bars_held"] += 1

            # B1. Morning 09:30 Open: Execute Pending Exits queued from prior close (or deferred limit-down)
            for sym in list(pending_exits.keys()):
                if sym not in positions:
                    pending_exits.pop(sym, None)
                    continue
                pos = positions[sym]
                if not pos["can_sell"]:
                    continue
                s_obj = stock_indexed[sym]
                if current_date not in s_obj["daily"].index:
                    continue
                bar = s_obj["daily"].loc[current_date]
                open_p = float(bar["open"])
                high_p = float(bar["high"])
                low_p = float(bar["low"])
                prev_c = cls._get_prev_close(s_obj["daily"], current_date)
                limit_pct = s_obj["limit_pct"]

                if cls._is_locked_limit_down(high_p, prev_c, limit_pct):
                    deferred_limit_down_count += 1
                    if "跌停封死顺延" not in pending_exits[sym]:
                        pending_exits[sym] = f"{pending_exits[sym]} [一字跌停封死顺延]"
                    continue

                reason_txt = pending_exits.pop(sym)
                positions.pop(sym)
                exec_exit_p = max(round(open_p * (1.0 - slippage_rate), 2), low_p, 0.01)
                _record_sell(sym, pos, current_date, exec_exit_p, reason_txt)

            # B2. Morning 09:30 Open: Execute Pending Entries queued from yesterday's Close signal
            todays_entry_orders = pending_entries
            pending_entries = []
            slots_available = max_positions - len(positions)

            if slots_available > 0 and todays_entry_orders:
                for sym, sig, sig_date in todays_entry_orders:
                    if slots_available <= 0:
                        break
                    if sym in positions or sym not in stock_indexed:
                        continue
                    s_obj = stock_indexed[sym]
                    if current_date not in s_obj["daily"].index:
                        continue

                    bar = s_obj["daily"].loc[current_date]
                    open_p = float(bar["open"])
                    high_p = float(bar["high"])
                    low_p = float(bar["low"])
                    prev_c = cls._get_prev_close(s_obj["daily"], current_date)
                    limit_pct = s_obj["limit_pct"]

                    # Reject unfilled order if stock opens at limit-up
                    if cls._is_limit_up_at_open(open_p, prev_c, limit_pct):
                        rejected_limit_up_count += 1
                        continue

                    exec_price = min(round(open_p * (1.0 + slippage_rate), 2), high_p)
                    if exec_price <= 0:
                        continue

                    min_lot = cls._min_lot_shares(sym)
                    target_alloc = initial_capital * pos_allocation
                    invest_budget = min(cash * 0.95, target_alloc)
                    if invest_budget < exec_price * min_lot and cash * 0.95 >= exec_price * min_lot:
                        invest_budget = cash * 0.95

                    shares = cls._calc_board_shares(sym, invest_budget, exec_price)
                    if shares < min_lot:
                        continue

                    buy_gross = round(shares * exec_price, 2)
                    buy_comm = max(round(buy_gross * commission_rate, 2), cls.DEFAULT_MIN_COMMISSION)
                    cost_basis = buy_gross + buy_comm

                    if cash < cost_basis:
                        continue

                    # Rebase hard stop & target profit relative to actual t+1 open fill price
                    hard_sl_pct = float(params.get("hard_stop_loss_pct") or params.get("stop_loss_pct") or 0.07)
                    custom_tp_pct = params.get("target_profit_pct")
                    hard_stop_p = round(exec_price * (1.0 - hard_sl_pct), 2)
                    raw_sig_stop = sig.get("stop_price")
                    if raw_sig_stop and float(raw_sig_stop) < exec_price:
                        eff_stop_p = max(round(float(raw_sig_stop), 2), hard_stop_p)
                    else:
                        eff_stop_p = hard_stop_p

                    if custom_tp_pct and float(custom_tp_pct) > 0:
                        eff_target_p = round(exec_price * (1.0 + float(custom_tp_pct)), 2)
                    else:
                        raw_tp = sig.get("target_price")
                        eff_target_p = round(float(raw_tp), 2) if (raw_tp and float(raw_tp) > exec_price) else None

                    cash -= cost_basis
                    total_fees += buy_comm
                    positions[sym] = {
                        "name": s_obj["name"],
                        "shares": shares,
                        "buy_price": exec_price,
                        "cost_basis": cost_basis,
                        "buy_fee": buy_comm,
                        "signal_date": sig_date,
                        "buy_date": current_date,
                        "entry_signal": f"{sig.get('reason', '战法共振启动')} (信号:{sig_date} -> 次日开盘成交)",
                        "trailing_high": high_p,
                        "bars_held": 0,
                        "can_sell": False,  # Strict A-Share T+1 lock on purchase day
                        "target_price": eff_target_p,
                        "stop_price": eff_stop_p,
                        "was_above_ma10": False,
                    }
                    slots_available -= 1

            # C. Intraday & 15:00 Close Evaluation for Active Holdings
            intrabar_closed: List[Tuple[str, float, str]] = []
            for sym, pos in positions.items():
                s_obj = stock_indexed.get(sym)
                if not s_obj or current_date not in s_obj["daily"].index:
                    continue
                bar = s_obj["daily"].loc[current_date]
                open_p = float(bar["open"])
                high_p = float(bar["high"])
                low_p = float(bar["low"])
                pos["trailing_high"] = max(pos["trailing_high"], high_p)

                if not pos["can_sell"] or sym in pending_exits:
                    continue  # T+1 lock on entry bar

                prev_c = cls._get_prev_close(s_obj["daily"], current_date)
                limit_pct = s_obj["limit_pct"]
                stop_p = pos.get("stop_price")
                target_p = pos.get("target_price")

                # C1. Pre-set Intrabar Hard Stop-Loss / Target-Profit Check (Stop-First if both touched on same bar)
                if stop_p and low_p <= float(stop_p):
                    if cls._is_locked_limit_down(high_p, prev_c, limit_pct):
                        deferred_limit_down_count += 1
                        pending_exits[sym] = f"触及硬止损位¥{stop_p:.2f}但一字跌停封死，顺延次日开盘离场"
                    else:
                        raw_fill = min(open_p, float(stop_p))
                        fill_p = max(round(raw_fill * (1.0 - slippage_rate), 2), low_p, 0.01)
                        intrabar_closed.append((sym, fill_p, f"盘中触及预设止损线¥{stop_p:.2f}纪律止损"))
                    continue

                if target_p and high_p >= float(target_p):
                    raw_fill = max(open_p, float(target_p))
                    fill_p = min(max(round(raw_fill * (1.0 - slippage_rate), 2), low_p, 0.01), high_p)
                    intrabar_closed.append((sym, fill_p, f"盘中触及目标止盈线¥{target_p:.2f}止盈兑现"))
                    continue

                # C2. 15:00 Close Indicator Exit Evaluation -> Queue for Bar t+1 Open Execution (Zero Lookahead)
                exit_res = cls._evaluate_exit_condition(
                    strategy_id=strategy_id,
                    params=params,
                    sym_obj=s_obj,
                    current_date=current_date,
                    pos=pos,
                    bar=bar,
                )
                if exit_res["exit"]:
                    pending_exits[sym] = f"{exit_res['reason']} (次日开盘执行)"

            for sym, fill_p, reason_txt in intrabar_closed:
                pos = positions.pop(sym)
                _record_sell(sym, pos, current_date, fill_p, reason_txt)

            # D. 15:00 Close Entry Signal Scan -> Queue into pending_entries for Bar t+1 Open Execution
            if idx < len(sorted_dates) - 1:
                projected_open_slots = max_positions - (len(positions) - len(pending_exits))
                if projected_open_slots > 0 and cash >= initial_capital * 0.08:
                    candidates = []
                    for sym, s_obj in stock_indexed.items():
                        if sym in positions and sym not in pending_exits:
                            continue
                        if current_date not in s_obj["daily"].index:
                            continue
                        signal = cls._evaluate_entry_signal(
                            strategy_id=strategy_id,
                            params=params,
                            sym_obj=s_obj,
                            current_date=current_date,
                        )
                        if signal["buy"]:
                            candidates.append((sym, signal, current_date))
                    # Rank multi-signal candidates by deterministic strategy score (no arbitrary dict order)
                    candidates.sort(key=lambda x: float(x[1].get("score", 0.0)), reverse=True)
                    pending_entries = candidates[:projected_open_slots]

            # E. Daily Mark-to-Market Portfolio Equity & Authentic CSI 300 Benchmark
            pos_market_val = 0.0
            for sym, pos in positions.items():
                if current_date in stock_indexed[sym]["daily"].index:
                    c_p = float(stock_indexed[sym]["daily"].loc[current_date]["close"])
                    pos["last_mark_price"] = c_p
                pos_market_val += pos["shares"] * float(pos.get("last_mark_price") or pos["buy_price"])

            total_equity = round(cash + pos_market_val, 2)
            peak_equity = max(peak_equity, total_equity)
            drawdown_pct = round((total_equity - peak_equity) / peak_equity * 100, 2)

            # Equal-weight pool reference
            pool_val = 0.0
            pool_cnt = 0
            for sym, base_p in pool_benchmark_base.items():
                if sym in stock_indexed and current_date in stock_indexed[sym]["daily"].index:
                    curr_p = float(stock_indexed[sym]["daily"].loc[current_date]["close"])
                    pool_val += (curr_p / base_p)
                    pool_cnt += 1
            avg_pool_ratio = (pool_val / pool_cnt) if pool_cnt > 0 else 1.0
            pool_bench_equity = round(initial_capital * avg_pool_ratio, 2)

            if csi300_base_val and current_date in csi300_map:
                benchmark_equity = round(initial_capital * (csi300_map[current_date] / csi300_base_val), 2)
            else:
                benchmark_equity = pool_bench_equity

            equity_curve.append({
                "date": current_date,
                "equity": total_equity,
                "cash": round(cash, 2),
                "position_count": len(positions),
                "benchmark": benchmark_equity,
                "pool_benchmark": pool_bench_equity,
                "drawdown_pct": drawdown_pct,
            })

        # Reconcile any open positions at the end of the backtest window
        if positions and len(sorted_dates) > 0:
            final_date = sorted_dates[-1]
            for sym in list(positions.keys()):
                pos = positions.pop(sym)
                if sym in stock_indexed and final_date in stock_indexed[sym]["daily"].index:
                    final_close = float(stock_indexed[sym]["daily"].loc[final_date]["close"])
                else:
                    final_close = float(pos.get("last_mark_price") or pos["buy_price"])
                exit_price = max(round(final_close * (1.0 - slippage_rate), 2), 0.01)
                _record_sell(sym, pos, final_date, exit_price, "回测期末按收盘价清算")
            if equity_curve:
                equity_curve[-1]["equity"] = round(cash, 2)
                equity_curve[-1]["cash"] = round(cash, 2)
                equity_curve[-1]["position_count"] = 0

        # 4. Synthesize Comprehensive Metrics
        final_equity = equity_curve[-1]["equity"] if equity_curve else initial_capital
        total_ret_pct = round((final_equity - initial_capital) / initial_capital * 100, 2)

        years = max(len(sorted_dates) / 244.0, 0.1)
        cagr = round(((final_equity / initial_capital) ** (1.0 / years) - 1.0) * 100, 2) if final_equity > 0 else -100.0

        bench_final = equity_curve[-1]["benchmark"] if equity_curve else initial_capital
        bench_ret_pct = round((bench_final - initial_capital) / initial_capital * 100, 2)
        pool_bench_final = equity_curve[-1].get("pool_benchmark", bench_final) if equity_curve else initial_capital
        pool_bench_ret_pct = round((pool_bench_final - initial_capital) / initial_capital * 100, 2)
        alpha_pct = round(total_ret_pct - bench_ret_pct, 2)

        min_dd = min([p["drawdown_pct"] for p in equity_curve]) if equity_curve else 0.0
        max_drawdown_pct = abs(min_dd)

        total_trades = len(completed_trades)
        wins = [t for t in completed_trades if t["net_profit"] > 0]
        losses = [t for t in completed_trades if t["net_profit"] <= 0]
        win_rate = round(len(wins) / total_trades * 100, 2) if total_trades > 0 else 0.0

        total_gain = sum(t["net_profit"] for t in wins)
        total_loss = abs(sum(t["net_profit"] for t in losses))
        profit_loss_ratio = round(total_gain / (total_loss + 1e-6), 2) if total_loss > 0 else (9.99 if total_gain > 0 else 1.0)

        avg_win_pct = round(float(np.mean([t["return_pct"] for t in wins])), 2) if wins else 0.0
        avg_loss_pct = round(float(np.mean([t["return_pct"] for t in losses])), 2) if losses else 0.0
        avg_holding_days = round(float(np.mean([t["holding_days"] for t in completed_trades])), 1) if completed_trades else 0.0

        sharpe = 0.0
        sortino = 0.0
        annual_vol = 0.0
        beta = 1.0

        if len(equity_curve) > 2:
            eq_series = pd.Series([p["equity"] for p in equity_curve])
            daily_returns = eq_series.pct_change().dropna()
            std = daily_returns.std()
            if std > 1e-6:
                sharpe = round((daily_returns.mean() - (0.02 / 244)) / std * math.sqrt(244), 2)
                annual_vol = round(std * math.sqrt(244) * 100, 2)

            downside = daily_returns[daily_returns < 0]
            if len(downside) > 1 and downside.std() > 1e-6:
                sortino = round((daily_returns.mean() - (0.02 / 244)) / (downside.std() * math.sqrt(244)), 2)
            else:
                sortino = sharpe

            bench_series = pd.Series([p["benchmark"] for p in equity_curve])
            bench_returns = bench_series.pct_change().dropna()
            if len(daily_returns) == len(bench_returns) and bench_returns.std() > 1e-6:
                cov = np.cov(daily_returns, bench_returns)[0][1]
                var_b = np.var(bench_returns)
                beta = round(float(cov / var_b), 2) if var_b > 1e-6 else 1.0

        max_consecutive_losses = 0
        cur_loss_streak = 0
        for t in completed_trades:
            if t["net_profit"] <= 0:
                cur_loss_streak += 1
                max_consecutive_losses = max(max_consecutive_losses, cur_loss_streak)
            else:
                cur_loss_streak = 0

        calmar_ratio = round(cagr / (max_drawdown_pct + 1e-4), 2)
        profit_factor = round(total_gain / (total_loss + 1e-6), 2) if total_loss > 0 else (9.99 if total_gain > 0 else 1.0)

        monthly_matrix = {}
        df_eq = pd.DataFrame(equity_curve)
        if not df_eq.empty:
            df_eq["dt"] = pd.to_datetime(df_eq["date"])
            df_eq["year"] = df_eq["dt"].dt.year
            df_eq["month"] = df_eq["dt"].dt.month
            for yr, yr_group in df_eq.groupby("year"):
                monthly_matrix[str(yr)] = {}
                yr_start_eq = float(yr_group.iloc[0]["equity"])
                yr_end_eq = float(yr_group.iloc[-1]["equity"])
                yr_total_ret = round((yr_end_eq - yr_start_eq) / yr_start_eq * 100, 2)
                for m, m_group in yr_group.groupby("month"):
                    m_start = float(m_group.iloc[0]["equity"])
                    m_end = float(m_group.iloc[-1]["equity"])
                    m_ret = round((m_end - m_start) / m_start * 100, 2)
                    monthly_matrix[str(yr)][str(m)] = m_ret
                monthly_matrix[str(yr)]["total"] = yr_total_ret

        pnl_bins = [
            {"label": "<-7%", "min": -999.0, "max": -7.0, "count": 0},
            {"label": "-7%~-4%", "min": -7.0, "max": -4.0, "count": 0},
            {"label": "-4%~-2%", "min": -4.0, "max": -2.0, "count": 0},
            {"label": "-2%~0%", "min": -2.0, "max": 0.0, "count": 0},
            {"label": "0%~+3%", "min": 0.0, "max": 3.0, "count": 0},
            {"label": "+3%~+6%", "min": 3.0, "max": 6.0, "count": 0},
            {"label": "+6%~+10%", "min": 6.0, "max": 10.0, "count": 0},
            {"label": "+10%~+18%", "min": 10.0, "max": 18.0, "count": 0},
            {"label": ">+18%", "min": 18.0, "max": 999.0, "count": 0},
        ]
        for t in completed_trades:
            ret = t["return_pct"]
            for b in pnl_bins:
                if (b["min"] <= ret < b["max"]) or (b["max"] == 999.0 and ret >= b["min"]):
                    b["count"] += 1
                    break

        step = max(1, len(equity_curve) // 100)
        sampled_curve = equity_curve[::step]
        if equity_curve and sampled_curve[-1]["date"] != equity_curve[-1]["date"]:
            sampled_curve.append(equity_curve[-1])

        assessment_text = cls._generate_backtest_summary(
            strategy_name=cls.PRESET_STRATEGIES[strategy_id]["name"],
            total_ret_pct=total_ret_pct,
            cagr=cagr,
            bench_ret_pct=bench_ret_pct,
            benchmark_name=benchmark_name,
            pool_bench_ret_pct=pool_bench_ret_pct,
            win_rate=win_rate,
            profit_loss_ratio=profit_loss_ratio,
            max_drawdown_pct=max_drawdown_pct,
            total_trades=total_trades,
            total_fees=total_fees,
            rejected_limit_up_count=rejected_limit_up_count,
            deferred_limit_down_count=deferred_limit_down_count,
        )

        sym_summary_map = {}
        for t in completed_trades:
            s = t["symbol"]
            if s not in sym_summary_map:
                sym_summary_map[s] = {
                    "symbol": s,
                    "name": t["name"],
                    "trades_count": 0,
                    "win_count": 0,
                    "total_profit": 0.0,
                }
            sym_summary_map[s]["trades_count"] += 1
            if t["net_profit"] > 0:
                sym_summary_map[s]["win_count"] += 1
            sym_summary_map[s]["total_profit"] = round(sym_summary_map[s]["total_profit"] + t["net_profit"], 2)

        symbols_with_trades = sorted(list(sym_summary_map.values()), key=lambda x: x["trades_count"], reverse=True)

        return {
            "status": "success",
            "execution_mode": "NEXT_BAR_OPEN_ZERO_LOOKAHEAD",
            "benchmark_name": benchmark_name,
            "pool_benchmark_return_pct": pool_bench_ret_pct,
            "rejected_limit_up_count": rejected_limit_up_count,
            "deferred_limit_down_count": deferred_limit_down_count,
            "test_days": len(sorted_dates),
            "start_date": sorted_dates[0] if sorted_dates else "",
            "end_date": sorted_dates[-1] if sorted_dates else "",
            "initial_capital": initial_capital,
            "final_equity": final_equity,
            "symbols_with_trades": symbols_with_trades,
            "total_return_pct": total_ret_pct,
            "annualized_return_pct": cagr,
            "benchmark_return_pct": bench_ret_pct,
            "alpha_pct": alpha_pct,
            "win_rate": win_rate,
            "profit_loss_ratio": profit_loss_ratio,
            "profit_factor": profit_factor,
            "avg_win_pct": avg_win_pct,
            "avg_loss_pct": avg_loss_pct,
            "max_drawdown_pct": max_drawdown_pct,
            "sharpe_ratio": sharpe,
            "sortino_ratio": sortino,
            "annual_volatility": annual_vol,
            "beta": beta,
            "calmar_ratio": calmar_ratio,
            "monthly_matrix": monthly_matrix,
            "pnl_distribution": pnl_bins,
            "total_trades": total_trades,
            "winning_trades_count": len(wins),
            "losing_trades_count": len(losses),
            "avg_holding_days": avg_holding_days,
            "max_consecutive_losses": max_consecutive_losses,
            "total_friction_fees": round(total_fees, 2),
            "assessment_summary": assessment_text,
            "equity_curve": sampled_curve,
            "trades": completed_trades,
        }

    # ==================== Strategy Evaluation Functions ====================

    @classmethod
    def _evaluate_entry_signal(
        cls,
        strategy_id: str,
        params: Dict[str, Any],
        sym_obj: Dict[str, Any],
        current_date: str
    ) -> Dict[str, Any]:
        """Evaluate entry condition at Bar t Close (strictly using data <= current_date)."""
        from services.quant_strategies import QuantStrategyEngine, UNIFIED_STRATEGIES
        if strategy_id in UNIFIED_STRATEGIES:
            return QuantStrategyEngine.evaluate_backtest_entry(strategy_id, params, sym_obj, current_date)

        df_d = sym_obj["daily"]
        if current_date not in df_d.index:
            return {"buy": False}

        idx_pos = df_d.index.get_loc(current_date)
        if isinstance(idx_pos, (slice, np.ndarray)) or idx_pos < 25:
            return {"buy": False}

        bar = df_d.iloc[idx_pos]
        prev_bar = df_d.iloc[idx_pos - 1]

        if strategy_id == "WEEKLY_MA5_KDJ21":
            df_w = sym_obj["weekly"]
            if df_w.empty or len(df_w) < 5:
                return {"buy": False}

            kdj_k = float(bar.get("kdj21_k") or bar.get("kdj_k") or 50.0)
            kdj_d = float(bar.get("kdj21_d") or bar.get("kdj_d") or 50.0)
            prev_k = float(prev_bar.get("kdj21_k") or prev_bar.get("kdj_k") or 50.0)
            prev_d = float(prev_bar.get("kdj21_d") or prev_bar.get("kdj_d") or 50.0)

            max_val = params.get("kdj_max_val", 52.0)
            is_golden_cross = (kdj_k >= kdj_d) and (kdj_k <= max_val or kdj_d <= max_val) and (prev_k <= prev_d or (kdj_k - kdj_d <= 6.0))
            if not is_golden_cross:
                return {"buy": False}

            # Strictly completed weekly bars <= current_date (no future Friday leakage!)
            w_prior = df_w[df_w["date"] <= current_date]
            if len(w_prior) < 2:
                return {"buy": False}

            tail2 = w_prior.tail(2)
            consecutive_above_ma5 = all(
                float(r["close"]) >= float(r.get("ma5") or r["close"])
                for _, r in tail2.iterrows()
            )

            if consecutive_above_ma5:
                c_p = float(bar["close"])
                return {
                    "buy": True,
                    "reason": f"KDJ(21)在{kdj_k:.1f}金叉<50 + 连站5周线2周",
                    "target_price": round(c_p * 1.18, 2),
                    "stop_price": round(c_p * 0.94, 2),
                }
            return {"buy": False}

        elif strategy_id == "SEPA_PIVOT_BREAKOUT":
            breakout_period = int(params.get("breakout_period", 20))
            lookback = df_d.iloc[idx_pos - breakout_period: idx_pos]
            pivot_high = float(lookback["high"].max())

            curr_close = float(bar["close"])
            curr_pct = float(bar.get("pct_chg") or 0.0)
            vol_ratio = float(bar.get("vol_ratio") or 1.0)
            min_vr = float(params.get("min_vol_ratio", 1.4))

            if curr_close > pivot_high and 1.8 <= curr_pct <= 5.2 and vol_ratio >= min_vr:
                return {
                    "buy": True,
                    "reason": f"放量突破20日枢轴高点(量比{vol_ratio:.1f}x, 涨+{curr_pct:.1f}%)",
                    "target_price": round(curr_close * 1.12, 2),
                    "stop_price": round(pivot_high * 0.965, 2),
                }
            return {"buy": False}

        elif strategy_id == "TREND_SURFING_MOMENTUM":
            ma5 = float(bar.get("ma5") or 0.0)
            ma10 = float(bar.get("ma10") or 0.0)
            ma20 = float(bar.get("ma20") or 0.0)
            close_p = float(bar["close"])
            pct_chg = float(bar.get("pct_chg") or 0.0)

            if ma5 > ma10 > ma20 and ma20 > 0:
                bias = abs(close_p - ma5) / ma5
                max_bias = float(params.get("max_bias_ma5", 0.030))
                if bias <= max_bias and 0.5 <= pct_chg <= 3.2:
                    return {
                        "buy": True,
                        "reason": f"MA5>10>20多头爬坡，贴合MA5(乖离率{bias*100:.1f}%)",
                        "target_price": round(close_p * 1.20, 2),
                        "stop_price": round(ma10 * 0.98, 2),
                    }
            return {"buy": False}

        elif strategy_id == "MA520_GOLDEN_CROSS":
            ma5 = float(bar.get("ma5") or 0.0)
            ma20 = float(bar.get("ma20") or 0.0)
            prev_ma5 = float(prev_bar.get("ma5") or 0.0)
            prev_ma20 = float(prev_bar.get("ma20") or 0.0)
            close_p = float(bar["close"])

            if ma5 > ma20 and prev_ma5 <= prev_ma20 and ma20 > 0:
                return {
                    "buy": True,
                    "reason": f"MA5({ma5:.2f})上穿MA20({ma20:.2f})均线金叉",
                    "target_price": round(close_p * 1.15, 2),
                    "stop_price": round(ma20 * 0.97, 2),
                }
            return {"buy": False}

        return {"buy": False}

    @classmethod
    def _evaluate_exit_condition(
        cls,
        strategy_id: str,
        params: Dict[str, Any],
        sym_obj: Dict[str, Any],
        current_date: str,
        pos: Dict[str, Any],
        bar: pd.Series
    ) -> Dict[str, Any]:
        """
        Evaluate 15:00 Close-based indicator / trailing exit condition on Bar t.
        Triggered exits are queued into pending_exits and filled at Bar t+1 Open.
        """
        close_p = float(bar["close"])
        cost_p = pos["buy_price"]
        profit_ratio = (close_p - cost_p) / cost_p

        hard_stop_pct = float(params.get("hard_stop_loss_pct", 0.07))
        if profit_ratio <= -hard_stop_pct:
            return {"exit": True, "reason": f"收盘触及硬止损阈值 ({profit_ratio*100:+.2f}%)"}

        from services.quant_strategies import QuantStrategyEngine, UNIFIED_STRATEGIES
        if strategy_id in UNIFIED_STRATEGIES:
            unified_res = QuantStrategyEngine.evaluate_backtest_exit(strategy_id, params, sym_obj, current_date, pos, bar)
            if unified_res is not None:
                return unified_res

        if strategy_id == "WEEKLY_MA5_KDJ21":
            df_w = sym_obj["weekly"]
            if not df_w.empty:
                w_prior = df_w[df_w["date"] <= current_date]
                if not w_prior.empty:
                    latest_w = w_prior.iloc[-1]
                    w_close = float(latest_w["close"])
                    w_ma5 = float(latest_w.get("ma5") or w_close)
                    w_ma10 = float(latest_w.get("ma10") or w_close)

                    if close_p >= w_ma10:
                        pos["was_above_ma10"] = True

                    if pos.get("was_above_ma10") and close_p < w_ma10 * 0.995:
                        return {"exit": True, "reason": f"跌破10周生命线¥{w_ma10:.2f}(波段生命线离场)"}

                    if pos["bars_held"] >= 2 and close_p < w_ma5 * 0.995:
                        if profit_ratio > 0.02:
                            return {"exit": True, "reason": f"跌破5周均线¥{w_ma5:.2f}(锁定波段浮盈{profit_ratio*100:+.2f}%)"}
                        elif profit_ratio <= -0.01:
                            return {"exit": True, "reason": f"跌破5周均线¥{w_ma5:.2f}(防守离场)"}

                    peak_profit = (pos["trailing_high"] - cost_p) / cost_p
                    if peak_profit >= 0.06 and close_p <= pos["trailing_high"] * 0.965:
                        return {"exit": True, "reason": f"波段最高点回撤锁定收益(浮盈{profit_ratio*100:+.2f}%)"}

        elif strategy_id == "SEPA_PIVOT_BREAKOUT":
            ma10 = float(bar.get("ma10") or 0.0)
            peak_profit = (pos["trailing_high"] - cost_p) / cost_p

            if peak_profit >= 0.045 and close_p <= cost_p * 1.002:
                return {"exit": True, "reason": f"保本止损(曾最高浮盈+{peak_profit*100:.1f}%)"}

            if peak_profit >= 0.08 and close_p <= pos["trailing_high"] * 0.96:
                return {"exit": True, "reason": f"波段高点回撤跟踪止盈(+{profit_ratio*100:.1f}%)"}

            if pos["bars_held"] >= 10 and ma10 > 0 and close_p < ma10 * 0.995 and profit_ratio > 0.03:
                return {"exit": True, "reason": "波段跌破MA10均线止盈"}

        elif strategy_id == "TREND_SURFING_MOMENTUM":
            ma10 = float(bar.get("ma10") or 0.0)
            peak_profit = (pos["trailing_high"] - cost_p) / cost_p
            if peak_profit >= 0.06 and close_p <= pos["trailing_high"] * 0.965:
                return {"exit": True, "reason": f"顺势高点回撤锁定收益(+{profit_ratio*100:.1f}%)"}
            if ma10 > 0 and close_p < ma10 * 0.992:
                return {"exit": True, "reason": f"有效跌破MA10推土机生命线¥{ma10:.2f}"}

        elif strategy_id == "MA520_GOLDEN_CROSS":
            ma20 = float(bar.get("ma20") or 0.0)
            if ma20 > 0 and close_p < ma20:
                return {"exit": True, "reason": f"收盘跌破MA20生命线¥{ma20:.2f}"}

        return {"exit": False, "reason": ""}

    @classmethod
    def _generate_backtest_summary(
        cls,
        strategy_name: str,
        total_ret_pct: float,
        cagr: float,
        bench_ret_pct: float,
        benchmark_name: str,
        pool_bench_ret_pct: float,
        win_rate: float,
        profit_loss_ratio: float,
        max_drawdown_pct: float,
        total_trades: int,
        total_fees: float,
        rejected_limit_up_count: int = 0,
        deferred_limit_down_count: int = 0,
    ) -> str:
        """Generate human-readable objective assessment report text"""
        lines = []
        lines.append(f"### 📊 【{strategy_name}】零未来函数(t+1开盘成交)实战回测报告")
        lines.append(
            f"- **收益与真实基准对比**: 策略累计收益率 **{total_ret_pct:+.2f}%** (年化 CAGR: **{cagr:+.2f}%**) | "
            f"同期【{benchmark_name}】 **{bench_ret_pct:+.2f}%**，真实超额 Alpha: **{total_ret_pct - bench_ret_pct:+.2f}%** "
            f"(样本池等权持有参考: {pool_bench_ret_pct:+.2f}%)。"
        )
        lines.append(
            f"- **胜率与盈亏比**: 严格按【信号日收盘确认 -> 次日开盘滑点成交 + T+1】执行 **{total_trades}** 笔完整交易，"
            f"真实胜率 **{win_rate:.1f}%**，盈亏比 **{profit_loss_ratio:.2f} : 1**。"
        )
        limit_note = ""
        if rejected_limit_up_count > 0 or deferred_limit_down_count > 0:
            limit_note = f"（其中涨停无法排板废单 {rejected_limit_up_count} 次，跌停封死顺延卖出 {deferred_limit_down_count} 次）"
        lines.append(
            f"- **风险与真实摩擦**: 最大回撤 **{max_drawdown_pct:.2f}%**，已扣除单边印花税/双边佣金(最低5元)/滑点合计 **¥{total_fees:,.2f}** 元{limit_note}。"
        )

        if profit_loss_ratio >= 2.0 and max_drawdown_pct <= 18.0 and total_ret_pct > bench_ret_pct:
            lines.append("> 🟢 **策略定级: 【卓越级可持续 Alpha】**。在剔除当日收盘偷价偏差并对标沪深300指数后仍具显著超额收益，高盈亏比充分覆盖摩擦成本！")
        elif profit_loss_ratio >= 1.5 and total_ret_pct > 0:
            lines.append("> 🟡 **策略定级: 【稳健级波段系统】**。次日开盘成交下盈亏比依然健康，震荡期建议结合宏观风偏控制仓位。")
        else:
            lines.append("> 🔴 **策略定级: 【需调优/摩擦侵蚀严重】**。在严格次日开盘成交与涨跌停约束下，超额收益不足以覆盖摩擦，建议优化止损止盈带宽。")

        return "\n".join(lines)

    @classmethod
    def _empty_backtest_result(cls, initial_capital: float, reason: str) -> Dict[str, Any]:
        return {
            "status": "warning",
            "message": reason,
            "benchmark_name": "沪深300指数 (sh000300)",
            "pool_benchmark_return_pct": 0.0,
            "initial_capital": initial_capital,
            "final_equity": initial_capital,
            "total_return_pct": 0.0,
            "annualized_return_pct": 0.0,
            "benchmark_return_pct": 0.0,
            "alpha_pct": 0.0,
            "win_rate": 0.0,
            "profit_loss_ratio": 1.0,
            "avg_win_pct": 0.0,
            "avg_loss_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "sharpe_ratio": 0.0,
            "calmar_ratio": 0.0,
            "total_trades": 0,
            "winning_trades_count": 0,
            "losing_trades_count": 0,
            "avg_holding_days": 0.0,
            "max_consecutive_losses": 0,
            "total_friction_fees": 0.0,
            "assessment_summary": f"回测无法执行: {reason}",
            "equity_curve": [],
            "trades": []
        }

    # ==================== Dedicated Long-Term ETF DCA & Scaling-Out Simulator ====================

    @staticmethod
    def _calc_rolling_hist_percentile(df_d: pd.DataFrame, idx_pos: int, window: int = 750) -> float:
        """Strictly backward-looking historical price percentile (0~100%, zero lookahead)."""
        start_i = max(0, idx_pos - window + 1)
        win_slice = df_d.iloc[start_i: idx_pos + 1]
        if win_slice.empty:
            return 50.0
        hi = float(win_slice["high"].max())
        lo = float(win_slice["low"].min())
        curr = float(df_d.iloc[idx_pos]["close"])
        if hi <= lo:
            return 50.0
        return round(max(0.0, min(100.0, ((curr - lo) / (hi - lo)) * 100.0)), 1)

    @staticmethod
    def _is_weekly_inflection_up(df_w: pd.DataFrame, current_date: str) -> Tuple[bool, str]:
        """
        Check completed weekly bars (<= current_date) for weekly MA20 flattening/turning up
        or weekly MA5/MA10 golden cross with improving MACD histogram (zero lookahead).
        """
        if df_w is None or df_w.empty:
            return False, ""
        w_prior = df_w[df_w["date"] <= current_date]
        if len(w_prior) < 5:
            return False, ""
        w0 = w_prior.iloc[-1]
        w1 = w_prior.iloc[-2]
        w3 = w_prior.iloc[-4]
        w_close = float(w0["close"])
        w_ma5 = float(w0.get("ma5") or 0.0)
        w_ma10 = float(w0.get("ma10") or 0.0)
        w_ma20 = float(w0.get("ma20") or 0.0)
        prev_w_ma20 = float(w1.get("ma20") or 0.0)
        w3_ma20 = float(w3.get("ma20") or 0.0)
        w_hist = float(w0.get("macd_hist") or 0.0)
        prev_w_hist = float(w1.get("macd_hist") or 0.0)

        # 1. Weekly MA20 flattening/turning up + close above weekly MA20
        ma20_flat_or_up = (
            w_ma20 > 0 and prev_w_ma20 > 0
            and w_ma20 >= prev_w_ma20 * 0.997
            and (w3_ma20 <= 0 or (w_ma20 - w3_ma20) / w3_ma20 >= -0.015)
            and w_close >= w_ma20 * 0.995
        )
        # 2. Early bottom turn: weekly close > MA5 & MA5 >= MA10*0.995 & MACD histogram improving
        early_turn = (
            w_ma5 > 0 and w_ma10 > 0
            and w_close > w_ma5
            and w_ma5 >= w_ma10 * 0.995
            and w_hist > prev_w_hist
        )
        if ma20_flat_or_up:
            return True, f"周MA20走平拐头向上(周收¥{w_close:.3f}≥周MA20 ¥{w_ma20:.3f})"
        if early_turn:
            return True, f"周线底部拐头转强(周MA5上靠MA10且周MACD动能改善)"
        return False, ""

    @staticmethod
    def _is_weekly_uptrend_channel(df_w: pd.DataFrame, current_date: str) -> Tuple[bool, float]:
        """Return (in_uptrend_channel, weekly_ma10) using strictly completed weekly bars <= current_date."""
        if df_w is None or df_w.empty:
            return False, 0.0
        w_prior = df_w[df_w["date"] <= current_date]
        if len(w_prior) < 3:
            return False, 0.0
        w0 = w_prior.iloc[-1]
        w_close = float(w0["close"])
        w_ma5 = float(w0.get("ma5") or 0.0)
        w_ma10 = float(w0.get("ma10") or 0.0)
        w_ma20 = float(w0.get("ma20") or 0.0)
        in_up = bool(w_ma5 > 0 and w_ma10 > 0 and w_ma20 > 0 and w_ma5 >= w_ma10 and w_ma10 >= w_ma20 * 0.99 and w_close > w_ma20)
        return in_up, w_ma10

    @classmethod
    def _simulate_dca_portfolio(
        cls,
        symbols: List[str],
        strategy_id: str,
        params: Dict[str, Any],
        days: int,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        initial_capital: float = 100000.0,
        slippage_rate: float = DEFAULT_SLIPPAGE_RATE,
        commission_rate: float = DEFAULT_COMMISSION_RATE,
        stamp_duty_rate: float = DEFAULT_STAMP_DUTY_RATE,
    ) -> Dict[str, Any]:
        """
        Dedicated Long-Term ETF DCA & Scaling-Out Simulator (Zero Lookahead, Zero Hard Stop-Loss):
        - Multi-tranche pyramid DCA: lower historical percentile -> larger installment multiplier (2.0x / 1.5x / 1.0x)
        - No forced stop-loss (holds through bottom oscillations)
        - 3-stage partial take-profit in rising channel: TP1 (30%) -> TP2 (50% of remaining) -> Tail exit on Weekly MA10 break / trailing pullback
        - Strictly Bar t Close signal -> Bar t+1 Open execution with realistic friction & T+1 lock.
        """
        import concurrent.futures

        # Fetch extra historical lookback (+300 bars) so rolling 3Y percentile is warm from Day 1
        fetch_span = max(days + 320, 800)
        stock_data = {}
        all_dates = set()
        max_workers = min(12, max(1, len(symbols)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            futs = {executor.submit(cls._fetch_single_stock_data, sym, fetch_span, start_date): sym for sym in symbols}
            for fut in concurrent.futures.as_completed(futs):
                res = fut.result()
                if res:
                    sym, s_dict, d_list = res
                    stock_data[sym] = s_dict
                    all_dates.update(d_list)

        sorted_dates = sorted(list(all_dates))
        if start_date:
            sorted_dates = [d for d in sorted_dates if d >= start_date]
        if end_date:
            sorted_dates = [d for d in sorted_dates if d <= end_date]
        if not start_date and len(sorted_dates) > days:
            sorted_dates = sorted_dates[-days:]

        if not stock_data or len(sorted_dates) < 20:
            return cls._empty_backtest_result(initial_capital, "历史K线数据不足，无法执行长线定投模拟回测。")

        max_positions = 1 if len(symbols) == 1 else int(params.get("max_positions") or min(len(symbols), 3))
        base_tranches = max(2, min(200, int(params.get("base_tranches") or 8)))
        per_installment_amount = max(0.0, float(params.get("per_installment_amount") or 0.0))
        dca_interval = max(1, int(params.get("dca_interval_days") or 10))
        dca_weekday = int(params.get("dca_weekday")) if params.get("dca_weekday") is not None else -1  # -1=any, 0=Mon..4=Fri
        max_entry_pct = float(params.get("max_entry_pct") or 55.0)
        tp1_pct = float(params.get("tp1_pct") or 0.18)
        tp2_pct = float(params.get("tp2_pct") or 0.32)
        tail_dd_pct = float(params.get("tail_drawdown_pct") or 0.12)

        if per_installment_amount > 0:
            base_tranche_rmb = per_installment_amount
            per_symbol_budget_cap = min(initial_capital, per_installment_amount * base_tranches)
        else:
            per_symbol_budget_cap = initial_capital / max_positions
            base_tranche_rmb = per_symbol_budget_cap / base_tranches

        stock_indexed = {}
        for sym, d_dict in stock_data.items():
            df_d = d_dict["df_daily"].copy()
            df_d.set_index("date", inplace=True)
            is_etf = sym.startswith(("51", "159", "56", "58", "15", "16", "501"))
            stock_indexed[sym] = {
                "name": d_dict["name"],
                "daily": df_d,
                "weekly": d_dict["df_weekly"],
                "limit_pct": cls._get_price_limit_pct(sym, d_dict["name"]),
                "is_etf": is_etf,
            }

        # Benchmarks
        pool_benchmark_base = {}
        for sym, s_obj in stock_indexed.items():
            for d in sorted_dates:
                if d in s_obj["daily"].index:
                    pool_benchmark_base[sym] = float(s_obj["daily"].loc[d]["close"])
                    break

        df_csi300 = MarketDataService.get_index_kline("sh000300", days=max(len(sorted_dates) + 60, 800))
        csi300_map: Dict[str, float] = {}
        csi300_base_val: Optional[float] = None
        if not df_csi300.empty:
            raw_idx_map = {str(r["date"]): float(r["close"]) for _, r in df_csi300.iterrows() if float(r["close"]) > 0}
            last_known = None
            prior_d = [d for d in sorted(raw_idx_map.keys()) if d <= sorted_dates[0]]
            if prior_d:
                last_known = raw_idx_map[prior_d[-1]]
            for d in sorted_dates:
                if d in raw_idx_map:
                    last_known = raw_idx_map[d]
                if last_known is not None:
                    csi300_map[d] = last_known
            if sorted_dates[0] in csi300_map and csi300_map[sorted_dates[0]] > 0:
                csi300_base_val = csi300_map[sorted_dates[0]]
        benchmark_name = "沪深300指数 (sh000300)" if csi300_base_val else "标的池等权持有基准"

        cash = initial_capital
        positions: Dict[str, Dict[str, Any]] = {}
        pending_buys: List[Tuple[str, float, str, str]] = []   # (sym, budget_rmb, reason, sig_date)
        pending_sells: List[Tuple[str, float, str, int]] = []  # (sym, sell_ratio, reason, new_tp_stage)
        completed_trades: List[Dict[str, Any]] = []
        dca_executions: List[Dict[str, Any]] = []              # Full chronological BUY & SELL execution log
        equity_curve: List[Dict[str, Any]] = []
        total_fees = 0.0
        peak_equity = initial_capital
        total_dca_buys = 0
        partial_tp_count = 0
        bars_since_last_dca_check = dca_interval
        has_weekday_filter = 0 <= dca_weekday <= 4
        # Allow a 1-bar tolerance when weekday filter is active so 4-day holiday weeks do not skip a full cycle
        eff_dca_interval = max(1, dca_interval - 1) if (has_weekday_filter and dca_interval >= 5) else dca_interval

        def _exec_partial_sell(sym_code: str, pos_obj: Dict[str, Any], sell_dt: str, exec_p: float, ratio: float, reason_str: str, new_stage: int):
            nonlocal cash, total_fees, partial_tp_count
            tot_sh = pos_obj["shares"]
            if ratio >= 0.99:
                sell_sh = tot_sh
            else:
                sell_sh = int((tot_sh * ratio) // 100) * 100
                if sell_sh < 100:
                    sell_sh = tot_sh if tot_sh <= 200 else 100
                sell_sh = min(sell_sh, tot_sh)
            if sell_sh <= 0:
                return

            gross = round(sell_sh * exec_p, 2)
            # ETFs are exempt from A-share stamp duty!
            eff_stamp = 0.0 if stock_indexed[sym_code]["is_etf"] else stamp_duty_rate
            stamp = round(gross * eff_stamp, 2)
            comm = max(round(gross * commission_rate, 2), cls.DEFAULT_MIN_COMMISSION)
            sell_fee = stamp + comm
            net_proceeds = gross - sell_fee
            total_fees += sell_fee
            cash += net_proceeds

            frac = sell_sh / max(tot_sh, 1)
            slice_cost = round(pos_obj["cost_basis"] * frac, 2)
            slice_buy_fee = round(pos_obj["buy_fee"] * frac, 2)
            avg_buy_p = round(pos_obj["cost_basis"] / max(tot_sh, 1), 3)
            net_pnl = round(net_proceeds - slice_cost, 2)
            ret_p = round((net_pnl / max(slice_cost, 1e-6)) * 100.0, 2)

            completed_trades.append({
                "trade_id": len(completed_trades) + 1,
                "symbol": sym_code,
                "name": pos_obj["name"],
                "signal_date": pos_obj.get("first_buy_date", sell_dt),
                "buy_date": pos_obj.get("first_buy_date", sell_dt),
                "buy_price": avg_buy_p,
                "entry_signal": f"累计定投{pos_obj['tranches_bought']}笔(摊薄均价¥{avg_buy_p:.3f})",
                "sell_date": sell_dt,
                "sell_price": round(exec_p, 3),
                "shares": sell_sh,
                "holding_days": max(1, pos_obj["bars_held"]),
                "net_profit": net_pnl,
                "return_pct": ret_p,
                "exit_reason": reason_str,
                "total_fee": round(slice_buy_fee + sell_fee, 2),
            })

            dca_executions.append({
                "event_id": len(dca_executions) + 1,
                "action": "SELL",
                "symbol": sym_code,
                "name": pos_obj["name"],
                "date": sell_dt,
                "price": round(exec_p, 3),
                "shares": sell_sh,
                "amount": gross,
                "tranche_no": new_stage,
                "avg_cost_after": avg_buy_p,
                "reason": reason_str,
                "return_pct": ret_p,
                "net_profit": net_pnl,
                "fee": round(sell_fee, 2),
            })

            rem_sh = tot_sh - sell_sh
            if rem_sh <= 0:
                positions.pop(sym_code, None)
            else:
                pos_obj["shares"] = rem_sh
                pos_obj["cost_basis"] = round(pos_obj["cost_basis"] - slice_cost, 2)
                pos_obj["buy_fee"] = round(pos_obj["buy_fee"] - slice_buy_fee, 2)
                pos_obj["tp_stage"] = new_stage
                partial_tp_count += 1

        for idx, current_date in enumerate(sorted_dates):
            # Unlock T+1
            for sym, pos in positions.items():
                if pos["last_buy_date"] < current_date:
                    pos["can_sell"] = True
                if current_date in stock_indexed[sym]["daily"].index:
                    pos["bars_held"] += 1
                    pos["bars_since_last_buy"] += 1

            # 1. Execute queued partial/full take-profit sells at Open
            todays_sells = pending_sells
            pending_sells = []
            for sym, ratio, reason_txt, new_stage in todays_sells:
                if sym not in positions or not positions[sym]["can_sell"]:
                    continue
                s_obj = stock_indexed[sym]
                if current_date not in s_obj["daily"].index:
                    continue
                bar = s_obj["daily"].loc[current_date]
                open_p = float(bar["open"])
                low_p = float(bar["low"])
                exec_p = max(round(open_p * (1.0 - slippage_rate), 3), low_p, 0.01)
                _exec_partial_sell(sym, positions[sym], current_date, exec_p, ratio, reason_txt, new_stage)

            # 2. Execute queued DCA buys / add-ons at Open
            todays_buys = pending_buys
            pending_buys = []
            for sym, budget_rmb, reason_txt, sig_date in todays_buys:
                if sym not in stock_indexed or current_date not in stock_indexed[sym]["daily"].index:
                    continue
                if sym not in positions and len(positions) >= max_positions:
                    continue
                s_obj = stock_indexed[sym]
                bar = s_obj["daily"].loc[current_date]
                open_p = float(bar["open"])
                high_p = float(bar["high"])
                exec_p = min(round(open_p * (1.0 + slippage_rate), 3), high_p)
                if exec_p <= 0:
                    continue

                # Respect per-symbol budget cap and available cash
                already_invested = positions[sym]["cost_basis"] if sym in positions else 0.0
                rem_sym_cap = max(0.0, per_symbol_budget_cap * 1.15 - already_invested)
                eff_budget = min(budget_rmb, rem_sym_cap, cash * 0.96)
                shares = cls._calc_board_shares(sym, eff_budget, exec_p)
                if shares <= 0:
                    continue

                gross = round(shares * exec_p, 2)
                comm = max(round(gross * commission_rate, 2), cls.DEFAULT_MIN_COMMISSION)
                cost_add = gross + comm
                if cash < cost_add:
                    continue

                cash -= cost_add
                total_fees += comm
                total_dca_buys += 1

                if sym in positions:
                    p = positions[sym]
                    p["shares"] += shares
                    p["cost_basis"] = round(p["cost_basis"] + cost_add, 2)
                    p["buy_fee"] = round(p["buy_fee"] + comm, 2)
                    p["buy_price"] = round(p["cost_basis"] / p["shares"], 3)
                    p["last_buy_date"] = current_date
                    p["bars_since_last_buy"] = 0
                    p["tranches_bought"] += 1
                    p["can_sell"] = False
                else:
                    positions[sym] = {
                        "name": s_obj["name"],
                        "shares": shares,
                        "cost_basis": cost_add,
                        "buy_fee": comm,
                        "buy_price": round(cost_add / shares, 3),
                        "first_buy_date": current_date,
                        "last_buy_date": current_date,
                        "bars_held": 0,
                        "bars_since_last_buy": 0,
                        "tranches_bought": 1,
                        "tp_stage": 0,
                        "trailing_high": high_p,
                        "can_sell": False,
                        "last_mark_price": exec_p,
                    }

                p_now = positions[sym]
                dca_executions.append({
                    "event_id": len(dca_executions) + 1,
                    "action": "BUY",
                    "symbol": sym,
                    "name": s_obj["name"],
                    "date": current_date,
                    "price": round(exec_p, 3),
                    "shares": shares,
                    "amount": gross,
                    "tranche_no": p_now["tranches_bought"],
                    "avg_cost_after": p_now["buy_price"],
                    "reason": reason_txt,
                    "return_pct": None,
                    "net_profit": None,
                    "fee": round(comm, 2),
                })

            # 3. Close Evaluation: Check 3-stage Take-Profit (NO HARD STOP-LOSS!) and DCA Entry/Add-on Signals
            if idx < len(sorted_dates) - 1:
                weekday_ok = (not has_weekday_filter) or (pd.Timestamp(current_date).weekday() == dca_weekday)
                dca_schedule_due = weekday_ok and (bars_since_last_dca_check >= eff_dca_interval)
                new_entry_candidates: List[Tuple[float, str, float, str, str]] = []

                for sym, s_obj in stock_indexed.items():
                    df_d = s_obj["daily"]
                    if current_date not in df_d.index:
                        continue
                    idx_pos = df_d.index.get_loc(current_date)
                    if isinstance(idx_pos, (slice, np.ndarray)) or idx_pos < 60:
                        continue
                    bar = df_d.iloc[idx_pos]
                    close_p = float(bar["close"])
                    high_p = float(bar["high"])
                    ma250 = float(bar.get("ma250") or 0.0)
                    hist_pct = cls._calc_rolling_hist_percentile(df_d, idx_pos, window=750)
                    in_up_channel, w_ma10 = cls._is_weekly_uptrend_channel(s_obj["weekly"], current_date)

                    # A. Held Position: Check 3-Stage Partial Take-Profit ONLY (Zero Stop-Loss!)
                    if sym in positions:
                        pos = positions[sym]
                        pos["trailing_high"] = max(pos["trailing_high"], high_p)
                        avg_cost = pos["cost_basis"] / max(pos["shares"], 1)
                        profit_ratio = (close_p - avg_cost) / max(avg_cost, 1e-6)
                        peak_dd = (pos["trailing_high"] - close_p) / max(pos["trailing_high"], 1e-6)
                        stage = pos["tp_stage"]

                        if pos["can_sell"]:
                            if stage == 0 and (profit_ratio >= tp1_pct or (hist_pct >= 78.0 and profit_ratio >= 0.10)):
                                pending_sells.append((sym, 0.30, f"上升通道一档止盈30%(浮盈{profit_ratio*100:+.1f}%, 历史分位{hist_pct:.0f}%)", 1))
                                continue
                            elif stage == 1 and (profit_ratio >= tp2_pct or (hist_pct >= 88.0 and profit_ratio >= 0.18)):
                                pending_sells.append((sym, 0.50, f"上升通道二档止盈50%余仓(浮盈{profit_ratio*100:+.1f}%, 历史分位{hist_pct:.0f}%)", 2))
                                continue
                            elif stage >= 1 and profit_ratio > 0.03 and (
                                (w_ma10 > 0 and close_p < w_ma10 * 0.99) or peak_dd >= tail_dd_pct
                            ):
                                reason_tail = f"尾仓趋势止盈清仓(跌破10周线/回撤{peak_dd*100:.1f}%, 锁盈{profit_ratio*100:+.1f}%)"
                                pending_sells.append((sym, 1.0, reason_tail, 3))
                                continue

                        # B. Held Position DCA Add-on (only if not yet in take-profit stage & enough interval elapsed)
                        if stage == 0 and pos["bars_since_last_buy"] >= eff_dca_interval and weekday_ok and hist_pct <= max_entry_pct:
                            mult = 2.0 if hist_pct <= 15.0 else (1.5 if hist_pct <= 30.0 else 1.0)
                            allow_add = True
                            if strategy_id == "ETF_MA250_VALUE_DCA" and ma250 > 0:
                                allow_add = (close_p <= ma250 * 1.03)
                                if close_p <= ma250 * 0.80:
                                    mult = 2.0
                                elif close_p <= ma250 * 0.90:
                                    mult = 1.5
                            if allow_add:
                                pending_buys.append((sym, base_tranche_rmb * mult, f"低位金字塔定投加仓({mult:.1f}x, 历史分位{hist_pct:.0f}%)", current_date))

                    # C. New Position Initial Entry (collect candidates & rank by strategy-specific score)
                    elif len(positions) < max_positions and hist_pct <= max_entry_pct:
                        mult = 2.0 if hist_pct <= 15.0 else (1.5 if hist_pct <= 30.0 else 1.0)
                        trigger_ok = False
                        trigger_reason = ""
                        cand_score = 0.0
                        if strategy_id == "ETF_WEEKLY_INFLECTION_DCA":
                            # Event-driven weekly inflection: exempt from dca_weekday gating!
                            inf_ok, inf_note = cls._is_weekly_inflection_up(s_obj["weekly"], current_date)
                            if inf_ok:
                                trigger_ok = True
                                trigger_reason = f"{inf_note} + 历史分位{hist_pct:.0f}%({mult:.1f}x建底仓)"
                                # Score by inflection strength + proximity to weekly MA20 + low percentile
                                df_w = s_obj["weekly"]
                                w_prior = df_w[df_w["date"] <= current_date] if (df_w is not None and not df_w.empty) else pd.DataFrame()
                                prox_bonus = 0.0
                                slope_bonus = 0.0
                                if len(w_prior) >= 2:
                                    w0 = w_prior.iloc[-1]
                                    w1 = w_prior.iloc[-2]
                                    w_ma20 = float(w0.get("ma20") or 0.0)
                                    prev_w_ma20 = float(w1.get("ma20") or 0.0)
                                    if w_ma20 > 0:
                                        prox_bonus = max(0.0, 20.0 - abs(close_p - w_ma20) / w_ma20 * 100.0)
                                    if w_ma20 > 0 and prev_w_ma20 > 0:
                                        slope_bonus = ((w_ma20 - prev_w_ma20) / prev_w_ma20) * 500.0
                                type_bonus = 10.0 if "周MA20" in inf_note else 4.0
                                cand_score = type_bonus + prox_bonus + slope_bonus + (100.0 - hist_pct) * 0.25
                        elif strategy_id == "ETF_VALUE_PYRAMID_DCA":
                            if dca_schedule_due:
                                trigger_ok = True
                                trigger_reason = f"纯历史分位金字塔首笔定投(分位{hist_pct:.0f}%, {mult:.1f}x)"
                                cand_score = 100.0 - hist_pct
                        elif strategy_id == "ETF_MA250_VALUE_DCA":
                            if ma250 > 0 and close_p <= ma250 * 1.02 and dca_schedule_due:
                                trigger_ok = True
                                trigger_reason = f"年线下方价值吸筹首笔定投(分位{hist_pct:.0f}%, {mult:.1f}x)"
                                cand_score = ((ma250 - close_p) / ma250) * 100.0 + (100.0 - hist_pct) * 0.1

                        if trigger_ok:
                            new_entry_candidates.append((cand_score, sym, base_tranche_rmb * mult, trigger_reason, current_date))

                if new_entry_candidates:
                    slots_open = max(0, max_positions - len(positions))
                    new_entry_candidates.sort(key=lambda x: x[0], reverse=True)
                    for _, sym, b_rmb, t_reason, s_dt in new_entry_candidates[:slots_open]:
                        pending_buys.append((sym, b_rmb, t_reason, s_dt))
                    if strategy_id in ("ETF_VALUE_PYRAMID_DCA", "ETF_MA250_VALUE_DCA"):
                        bars_since_last_dca_check = 0
                elif dca_schedule_due and strategy_id in ("ETF_VALUE_PYRAMID_DCA", "ETF_MA250_VALUE_DCA"):
                    bars_since_last_dca_check = 0
                else:
                    bars_since_last_dca_check += 1

            # 4. Daily Mark-to-Market Equity
            pos_val = 0.0
            for sym, pos in positions.items():
                if current_date in stock_indexed[sym]["daily"].index:
                    c_p = float(stock_indexed[sym]["daily"].loc[current_date]["close"])
                    pos["last_mark_price"] = c_p
                pos_val += pos["shares"] * float(pos.get("last_mark_price") or pos["buy_price"])

            total_equity = round(cash + pos_val, 2)
            peak_equity = max(peak_equity, total_equity)
            dd_pct = round((total_equity - peak_equity) / peak_equity * 100.0, 2)

            pool_val, pool_cnt = 0.0, 0
            for sym, base_p in pool_benchmark_base.items():
                if sym in stock_indexed and current_date in stock_indexed[sym]["daily"].index:
                    pool_val += float(stock_indexed[sym]["daily"].loc[current_date]["close"]) / base_p
                    pool_cnt += 1
            pool_bench_eq = round(initial_capital * (pool_val / pool_cnt if pool_cnt > 0 else 1.0), 2)
            bench_eq = round(initial_capital * (csi300_map[current_date] / csi300_base_val), 2) if (csi300_base_val and current_date in csi300_map) else pool_bench_eq

            equity_curve.append({
                "date": current_date,
                "equity": total_equity,
                "cash": round(cash, 2),
                "position_count": len(positions),
                "benchmark": bench_eq,
                "pool_benchmark": pool_bench_eq,
                "drawdown_pct": dd_pct,
            })

        # Settle remaining open positions at final close
        if positions and sorted_dates:
            final_dt = sorted_dates[-1]
            for sym in list(positions.keys()):
                p_obj = positions[sym]
                final_c = float(stock_indexed[sym]["daily"].loc[final_dt]["close"]) if final_dt in stock_indexed[sym]["daily"].index else float(p_obj["last_mark_price"])
                _exec_partial_sell(sym, p_obj, final_dt, max(round(final_c * (1.0 - slippage_rate), 3), 0.01), 1.0, "回测期末按收盘价清算余仓", 3)
            if equity_curve:
                equity_curve[-1]["equity"] = round(cash, 2)
                equity_curve[-1]["cash"] = round(cash, 2)
                equity_curve[-1]["position_count"] = 0

        # Synthesize standard BacktestResult metrics
        final_eq = equity_curve[-1]["equity"] if equity_curve else initial_capital
        total_ret_pct = round((final_eq - initial_capital) / initial_capital * 100.0, 2)
        years = max(len(sorted_dates) / 244.0, 0.1)
        cagr = round(((final_eq / initial_capital) ** (1.0 / years) - 1.0) * 100.0, 2) if final_eq > 0 else -100.0
        bench_ret_pct = round((equity_curve[-1]["benchmark"] - initial_capital) / initial_capital * 100.0, 2) if equity_curve else 0.0
        pool_bench_ret_pct = round((equity_curve[-1]["pool_benchmark"] - initial_capital) / initial_capital * 100.0, 2) if equity_curve else 0.0
        alpha_pct = round(total_ret_pct - bench_ret_pct, 2)
        max_dd_pct = abs(min([p["drawdown_pct"] for p in equity_curve])) if equity_curve else 0.0

        total_trades = len(completed_trades)
        wins = [t for t in completed_trades if t["net_profit"] > 0]
        losses = [t for t in completed_trades if t["net_profit"] <= 0]
        win_rate = round(len(wins) / total_trades * 100.0, 2) if total_trades > 0 else 0.0
        total_gain = sum(t["net_profit"] for t in wins)
        total_loss = abs(sum(t["net_profit"] for t in losses))
        p_l_ratio = round(total_gain / (total_loss + 1e-6), 2) if total_loss > 0 else (9.99 if total_gain > 0 else 1.0)
        avg_win_pct = round(float(np.mean([t["return_pct"] for t in wins])), 2) if wins else 0.0
        avg_loss_pct = round(float(np.mean([t["return_pct"] for t in losses])), 2) if losses else 0.0
        avg_hold = round(float(np.mean([t["holding_days"] for t in completed_trades])), 1) if completed_trades else 0.0

        sharpe, sortino, annual_vol, beta = 0.0, 0.0, 0.0, 1.0
        if len(equity_curve) > 2:
            eq_s = pd.Series([p["equity"] for p in equity_curve])
            d_rets = eq_s.pct_change().dropna()
            std = d_rets.std()
            if std > 1e-6:
                sharpe = round((d_rets.mean() - (0.02 / 244)) / std * math.sqrt(244), 2)
                annual_vol = round(std * math.sqrt(244) * 100.0, 2)
            ds = d_rets[d_rets < 0]
            sortino = round((d_rets.mean() - (0.02 / 244)) / (ds.std() * math.sqrt(244)), 2) if (len(ds) > 1 and ds.std() > 1e-6) else sharpe
            b_rets = pd.Series([p["benchmark"] for p in equity_curve]).pct_change().dropna()
            if len(d_rets) == len(b_rets) and b_rets.std() > 1e-6:
                var_b = float(np.var(b_rets))
                beta = round(float(np.cov(d_rets, b_rets)[0][1] / var_b), 2) if var_b > 1e-6 else 1.0

        calmar = round(cagr / (max_dd_pct + 1e-4), 2)
        max_consec_loss = 0
        cur_streak = 0
        for t in completed_trades:
            if t["net_profit"] <= 0:
                cur_streak += 1
                max_consec_loss = max(max_consec_loss, cur_streak)
            else:
                cur_streak = 0

        monthly_matrix = {}
        df_eq = pd.DataFrame(equity_curve)
        if not df_eq.empty:
            df_eq["dt"] = pd.to_datetime(df_eq["date"])
            df_eq["year"] = df_eq["dt"].dt.year
            df_eq["month"] = df_eq["dt"].dt.month
            for yr, yg in df_eq.groupby("year"):
                monthly_matrix[str(yr)] = {}
                for m, mg in yg.groupby("month"):
                    ms, me = float(mg.iloc[0]["equity"]), float(mg.iloc[-1]["equity"])
                    monthly_matrix[str(yr)][str(m)] = round((me - ms) / ms * 100.0, 2)
                monthly_matrix[str(yr)]["total"] = round((float(yg.iloc[-1]["equity"]) - float(yg.iloc[0]["equity"])) / float(yg.iloc[0]["equity"]) * 100.0, 2)

        pnl_bins = [
            {"label": "<-7%", "min": -999.0, "max": -7.0, "count": 0},
            {"label": "-7%~-4%", "min": -7.0, "max": -4.0, "count": 0},
            {"label": "-4%~-2%", "min": -4.0, "max": -2.0, "count": 0},
            {"label": "-2%~0%", "min": -2.0, "max": 0.0, "count": 0},
            {"label": "0%~+3%", "min": 0.0, "max": 3.0, "count": 0},
            {"label": "+3%~+6%", "min": 3.0, "max": 6.0, "count": 0},
            {"label": "+6%~+10%", "min": 6.0, "max": 10.0, "count": 0},
            {"label": "+10%~+18%", "min": 10.0, "max": 18.0, "count": 0},
            {"label": ">+18%", "min": 18.0, "max": 999.0, "count": 0},
        ]
        for t in completed_trades:
            r_v = t["return_pct"]
            for b in pnl_bins:
                if (b["min"] <= r_v < b["max"]) or (b["max"] == 999.0 and r_v >= b["min"]):
                    b["count"] += 1
                    break

        step = max(1, len(equity_curve) // 120)
        sampled_curve = equity_curve[::step]
        if equity_curve and sampled_curve[-1]["date"] != equity_curve[-1]["date"]:
            sampled_curve.append(equity_curve[-1])

        sym_summary_map = {}
        for t in completed_trades:
            s = t["symbol"]
            if s not in sym_summary_map:
                sym_summary_map[s] = {"symbol": s, "name": t["name"], "trades_count": 0, "win_count": 0, "total_profit": 0.0}
            sym_summary_map[s]["trades_count"] += 1
            if t["net_profit"] > 0:
                sym_summary_map[s]["win_count"] += 1
            sym_summary_map[s]["total_profit"] = round(sym_summary_map[s]["total_profit"] + t["net_profit"], 2)

        dca_summary = "\n".join([
            f"### 🛡️ 【{cls.PRESET_STRATEGIES[strategy_id]['name']}】专享长线定投分批止盈回测报告",
            f"- **收益与基准对比**：定投累计收益 **{total_ret_pct:+.2f}%** (年化 **{cagr:+.2f}%**) | 同期【{benchmark_name}】 **{bench_ret_pct:+.2f}%**，超额 Alpha **{alpha_pct:+.2f}%** (标的池等权死拿参考: {pool_bench_ret_pct:+.2f}%)。",
            f"- **金字塔定投与分批收割**：全程 **零硬止损**，累计执行低位金字塔定投 **{total_dca_buys}** 笔，触发上升通道分批止盈 **{partial_tp_count}** 次，结案卖出 **{total_trades}** 笔（胜率 **{win_rate:.1f}%**，盈亏比 **{p_l_ratio:.2f} : 1**）。",
            f"- **回撤与成本控制**：最大回撤 **{max_dd_pct:.2f}%**，夏普比率 **{sharpe:.2f}**，累计真实佣金滑点 **¥{total_fees:,.2f}** 元（ETF 卖出免征印花税）。",
        ])

        return {
            "status": "success",
            "execution_mode": "DCA_SCALING_ZERO_LOOKAHEAD",
            "benchmark_name": benchmark_name,
            "pool_benchmark_return_pct": pool_bench_ret_pct,
            "rejected_limit_up_count": 0,
            "deferred_limit_down_count": 0,
            "test_days": len(sorted_dates),
            "start_date": sorted_dates[0],
            "end_date": sorted_dates[-1],
            "initial_capital": initial_capital,
            "final_equity": final_eq,
            "symbols_with_trades": sorted(list(sym_summary_map.values()), key=lambda x: x["trades_count"], reverse=True),
            "total_return_pct": total_ret_pct,
            "annualized_return_pct": cagr,
            "benchmark_return_pct": bench_ret_pct,
            "alpha_pct": alpha_pct,
            "win_rate": win_rate,
            "profit_loss_ratio": p_l_ratio,
            "profit_factor": p_l_ratio,
            "avg_win_pct": avg_win_pct,
            "avg_loss_pct": avg_loss_pct,
            "max_drawdown_pct": max_dd_pct,
            "sharpe_ratio": sharpe,
            "sortino_ratio": sortino,
            "annual_volatility": annual_vol,
            "beta": beta,
            "calmar_ratio": calmar,
            "monthly_matrix": monthly_matrix,
            "pnl_distribution": pnl_bins,
            "total_trades": total_trades,
            "winning_trades_count": len(wins),
            "losing_trades_count": len(losses),
            "avg_holding_days": avg_hold,
            "max_consecutive_losses": max_consec_loss,
            "total_friction_fees": round(total_fees, 2),
            "dca_stats": {
                "total_dca_buys": total_dca_buys,
                "partial_tp_count": partial_tp_count,
                "disable_stop_loss": True,
            },
            "dca_executions": dca_executions,
            "assessment_summary": dca_summary,
            "equity_curve": sampled_curve,
            "trades": completed_trades,
        }

    @classmethod
    def compare_dca_strategies(
        cls,
        symbol: Optional[str] = None,
        pool_type: Optional[str] = "ETF_CORE",
        days: int = 750,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        initial_capital: float = 100000.0,
        slippage_rate: float = DEFAULT_SLIPPAGE_RATE,
        commission_rate: float = DEFAULT_COMMISSION_RATE,
        stamp_duty_rate: float = DEFAULT_STAMP_DUTY_RATE,
        custom_params: Optional[Dict[str, Any]] = None,
        per_strategy_params: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Run all 3 Long-Term ETF DCA strategies side-by-side on the exact same target & window with per-strategy parameter isolation."""
        dca_ids = [
            "ETF_WEEKLY_INFLECTION_DCA",
            "ETF_VALUE_PYRAMID_DCA",
            "ETF_MA250_VALUE_DCA",
        ]
        comparisons = []
        applied_params_by_strategy: Dict[str, Dict[str, Any]] = {}
        for sid in dca_ids:
            strat_defaults = cls.PRESET_STRATEGIES[sid]["default_params"]
            if per_strategy_params and isinstance(per_strategy_params.get(sid), dict):
                eff_custom = per_strategy_params[sid]
            else:
                eff_custom = custom_params
            resolved_params = {**strat_defaults, **(eff_custom or {})}
            applied_params_by_strategy[sid] = resolved_params

            res = cls.run_backtest(
                strategy_id=sid,
                symbol=symbol,
                pool_type=pool_type,
                days=days,
                start_date=start_date,
                end_date=end_date,
                initial_capital=initial_capital,
                slippage_rate=slippage_rate,
                commission_rate=commission_rate,
                stamp_duty_rate=stamp_duty_rate,
                custom_params=eff_custom,
            )
            dca_st = res.get("dca_stats") or {}
            # Composite score: rewards return & sharpe while penalizing max drawdown
            comp_score = round(
                float(res.get("total_return_pct") or 0.0)
                - 0.8 * float(res.get("max_drawdown_pct") or 0.0)
                + 8.0 * float(res.get("sharpe_ratio") or 0.0),
                2,
            )
            comparisons.append({
                "strategy_id": sid,
                "strategy_name": res.get("strategy_name", sid),
                "total_return_pct": res.get("total_return_pct", 0.0),
                "annualized_return_pct": res.get("annualized_return_pct", 0.0),
                "benchmark_return_pct": res.get("benchmark_return_pct", 0.0),
                "pool_benchmark_return_pct": res.get("pool_benchmark_return_pct", 0.0),
                "alpha_pct": res.get("alpha_pct", 0.0),
                "max_drawdown_pct": res.get("max_drawdown_pct", 0.0),
                "sharpe_ratio": res.get("sharpe_ratio", 0.0),
                "win_rate": res.get("win_rate", 0.0),
                "profit_loss_ratio": res.get("profit_loss_ratio", 0.0),
                "total_trades": res.get("total_trades", 0),
                "total_dca_buys": dca_st.get("total_dca_buys", 0),
                "partial_tp_count": dca_st.get("partial_tp_count", 0),
                "total_friction_fees": res.get("total_friction_fees", 0.0),
                "composite_score": comp_score,
                "target_desc": res.get("target_desc", ""),
                "date_range_desc": res.get("date_range_desc", ""),
                "applied_params": resolved_params,
            })

        ranked = sorted(comparisons, key=lambda x: x["composite_score"], reverse=True)
        winner = ranked[0] if ranked else None
        return {
            "status": "success",
            "target_desc": comparisons[0]["target_desc"] if comparisons else "",
            "date_range_desc": comparisons[0]["date_range_desc"] if comparisons else "",
            "winner_strategy_id": winner["strategy_id"] if winner else "",
            "winner_strategy_name": winner["strategy_name"] if winner else "",
            "comparisons": comparisons,
            "applied_params": custom_params or {},
            "applied_params_by_strategy": applied_params_by_strategy,
        }
