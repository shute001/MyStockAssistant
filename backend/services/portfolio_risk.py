"""
Portfolio Risk, Correlation Matrix & Sector Concentration Analytics Service (P2-2)
Computes:
1. Single-stock & single-industry exposure concentration (with EastMoney industry enrichment & HHI index)
2. 60-trading-day pairwise return Pearson correlation matrix (detecting 'false diversification')
3. Portfolio weighted Beta vs CSI 300 (sh000300), annualized volatility & 95% 1-day VaR (RMB & %)
4. Active stop-loss condition coverage audit across held positions
"""
import logging
import math
from typing import Any, Dict, List
import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from database import Position, PositionCondition, Stock
from services.market_data import MarketDataService

logger = logging.getLogger(__name__)


class PortfolioRiskService:
    """Quantitative Portfolio Risk & Correlation Diagnostics Engine"""

    DEFENSIVE_CONDITION_TYPES = {
        "STOP_LOSS",
        "STOP_LOSS_PRICE",
        "MA_CROSS_BELOW",
        "TRAILING_STOP",
        "MACD_DEATH_CROSS",
    }

    @staticmethod
    def _classify_asset_sector(symbol: str, name: str, raw_industry: str = "") -> str:
        is_etf = symbol.startswith(("51", "159", "56", "58", "15", "16", "501")) or "ETF" in (name or "").upper()
        if is_etf:
            n = name or ""
            if any(k in n for k in ("红利", "高股息", "低波", "央企")):
                return "红利防御ETF"
            if any(k in n for k in ("300", "500", "1000", "A500", "上证50", "创业板", "科创50", "恒生", "纳指", "标普")):
                return "宽基指数ETF"
            if any(k in n for k in ("黄金", "豆粕", "能源", "有色")):
                return "商品资源ETF"
            base_theme = n.upper().split("ETF")[0].strip() or n[:4]
            return f"行业ETF({base_theme[:6]})" if base_theme else "行业主题ETF"
        ind = (raw_industry or "").strip()
        if ind and ind not in ("通用行业", "A股", "未知", "-"):
            return ind
        return "未分类个股"

    @classmethod
    def analyze_portfolio_risk(cls, db: Session) -> Dict[str, Any]:
        """Run full quantitative risk & correlation diagnostics on current active positions."""
        from routers.account import get_account_fund_summary

        fund_info = get_account_fund_summary(db)
        total_assets = max(float(fund_info.get("total_assets") or 0.0), 1.0)
        available_cash = float(fund_info.get("available_cash") or 0.0)

        positions = db.query(Position).filter(Position.current_volume > 0).all()
        if not positions:
            return {
                "status": "empty",
                "holding_count": 0,
                "total_assets": round(total_assets, 2),
                "total_market_value": 0.0,
                "position_ratio_pct": 0.0,
                "portfolio_beta": 0.0,
                "annual_volatility_pct": 0.0,
                "var_95_1d_pct": 0.0,
                "var_95_1d_amount": 0.0,
                "hhi_index": 0,
                "risk_level": "LOW",
                "risk_label": "空仓观望 · 零风险敞口",
                "stop_loss_coverage": {
                    "protected_count": 0,
                    "total_count": 0,
                    "coverage_pct": 100.0,
                    "unprotected_positions": [],
                },
                "sector_exposures": [],
                "position_exposures": [],
                "correlation_matrix": {"symbols": [], "names": [], "matrix": []},
                "high_corr_pairs": [],
                "warnings": [],
            }

        symbols = [p.symbol for p in positions]
        quotes_map = MarketDataService.get_batch_realtime_quotes(symbols)
        fund_map = MarketDataService.get_batch_fundamental_enrichment(symbols)
        stocks_db = {s.symbol: s for s in db.query(Stock).filter(Stock.symbol.in_(symbols)).all()}

        # Persist newly discovered EastMoney industries back to Stock table
        db_dirty = False
        for sym, f_item in fund_map.items():
            em_ind = f_item.get("industry")
            stk = stocks_db.get(sym)
            if em_ind and stk and (not stk.industry or stk.industry in ("通用行业", "A股")):
                stk.industry = em_ind
                db_dirty = True
        if db_dirty:
            try:
                db.commit()
            except Exception:
                db.rollback()

        # Check active defensive stop-loss conditions
        active_conds = (
            db.query(PositionCondition)
            .filter(
                PositionCondition.symbol.in_(symbols),
                PositionCondition.is_active == True,
                PositionCondition.is_triggered == False,
            )
            .all()
        )
        protected_syms = {
            c.symbol for c in active_conds if (c.condition_type or "").upper() in cls.DEFENSIVE_CONDITION_TYPES
        }

        pos_items: List[Dict[str, Any]] = []
        total_mkt_val = 0.0
        for p in positions:
            q = quotes_map.get(p.symbol, {})
            stk = stocks_db.get(p.symbol)
            curr_p = float(q.get("current_price") or p.cost_price or 0.0)
            mv = curr_p * p.current_volume
            total_mkt_val += mv
            s_name = q.get("name") or (stk.name if stk else p.symbol)
            raw_ind = (fund_map.get(p.symbol) or {}).get("industry") or (stk.industry if stk else "") or ""
            sector = cls._classify_asset_sector(p.symbol, s_name, raw_ind)
            pos_items.append({
                "symbol": p.symbol,
                "name": s_name,
                "sector": sector,
                "market_value": round(mv, 2),
                "current_price": round(curr_p, 3),
                "cost_price": round(p.cost_price, 3),
                "has_stop_loss": p.symbol in protected_syms,
                "strategy_tag": p.strategy_tag or "持仓",
            })

        eff_total_assets = max(total_assets, total_mkt_val + max(0.0, available_cash), 1.0)
        pos_ratio_pct = round(total_mkt_val / eff_total_assets * 100.0, 2)

        # Enrich weights & aggregate sector exposures
        sector_agg: Dict[str, Dict[str, Any]] = {}
        for item in pos_items:
            mv = item["market_value"]
            item["weight_in_holdings_pct"] = round(mv / total_mkt_val * 100.0, 2) if total_mkt_val > 0 else 0.0
            item["weight_in_assets_pct"] = round(mv / eff_total_assets * 100.0, 2)
            sec = item["sector"]
            if sec not in sector_agg:
                sector_agg[sec] = {"sector": sec, "market_value": 0.0, "count": 0, "stocks": []}
            sector_agg[sec]["market_value"] += mv
            sector_agg[sec]["count"] += 1
            sector_agg[sec]["stocks"].append(f"{item['name']}({item['symbol']})")

        pos_items.sort(key=lambda x: x["market_value"], reverse=True)

        sector_exposures: List[Dict[str, Any]] = []
        hhi_sum = 0.0
        for sec, s_data in sector_agg.items():
            w_hold = (s_data["market_value"] / total_mkt_val * 100.0) if total_mkt_val > 0 else 0.0
            w_asset = s_data["market_value"] / eff_total_assets * 100.0
            hhi_sum += w_hold ** 2
            sector_exposures.append({
                "sector": sec,
                "count": s_data["count"],
                "market_value": round(s_data["market_value"], 2),
                "weight_in_holdings_pct": round(w_hold, 2),
                "weight_in_assets_pct": round(w_asset, 2),
                "stocks": s_data["stocks"],
                "is_overweight": bool(sec != "宽基指数ETF" and (w_asset >= 35.0 or (len(pos_items) >= 2 and w_hold >= 55.0))),
            })
        sector_exposures.sort(key=lambda x: x["market_value"], reverse=True)
        hhi_index = int(round(hhi_sum))

        # 60-Day Return Correlation Matrix + Portfolio Beta / Volatility / 95% VaR
        ret_series_map: Dict[str, pd.Series] = {}
        for item in pos_items:
            sym = item["symbol"]
            df_k = MarketDataService.get_stock_kline(
                sym, days=75, db=db, preloaded_quote=quotes_map.get(sym)
            )
            if not df_k.empty and len(df_k) >= 15:
                df_c = df_k.drop_duplicates(subset=["date"], keep="last").sort_values("date")
                s_ret = df_c.set_index("date")["close"].astype(float).pct_change().dropna()
                ret_series_map[sym] = s_ret.tail(60)

        corr_symbols: List[str] = []
        corr_names: List[str] = []
        corr_matrix_out: List[List[float]] = []
        high_corr_pairs: List[Dict[str, Any]] = []

        portfolio_beta = 0.0
        annual_vol_pct = 0.0
        var_95_pct = 0.0
        var_95_amt = 0.0

        if ret_series_map:
            df_rets = pd.DataFrame(ret_series_map).dropna(how="all").fillna(0.0)
            ordered_syms = [it["symbol"] for it in pos_items if it["symbol"] in df_rets.columns]
            name_lookup = {it["symbol"]: it["name"] for it in pos_items}
            df_rets = df_rets[ordered_syms]

            if len(ordered_syms) >= 1 and len(df_rets) >= 10:
                corr_df = df_rets.corr().fillna(0.0)
                corr_symbols = ordered_syms
                corr_names = [name_lookup[s] for s in ordered_syms]
                corr_matrix_out = [
                    [round(float(corr_df.loc[r_s, c_s]), 2) for c_s in ordered_syms]
                    for r_s in ordered_syms
                ]
                for i in range(len(ordered_syms)):
                    for j in range(i + 1, len(ordered_syms)):
                        c_val = round(float(corr_df.iloc[i, j]), 2)
                        if c_val >= 0.70:
                            s1, s2 = ordered_syms[i], ordered_syms[j]
                            high_corr_pairs.append({
                                "pair": f"{name_lookup[s1]} × {name_lookup[s2]}",
                                "symbols": [s1, s2],
                                "correlation": c_val,
                            })
                high_corr_pairs.sort(key=lambda x: x["correlation"], reverse=True)

                # Weighted daily return of total account (including cash buffer!)
                asset_weights = np.array([
                    next(it["weight_in_assets_pct"] for it in pos_items if it["symbol"] == s) / 100.0
                    for s in ordered_syms
                ])
                port_daily_rets = df_rets.values @ asset_weights
                port_std = float(np.std(port_daily_rets, ddof=1)) if len(port_daily_rets) > 2 else 0.0
                annual_vol_pct = round(port_std * math.sqrt(244) * 100.0, 2)

                # 95% 1-Day VaR (conservative max of parametric 1.645*sigma and empirical 5th percentile loss)
                param_var = 1.645 * port_std
                emp_var = abs(min(0.0, float(np.percentile(port_daily_rets, 5)))) if len(port_daily_rets) >= 15 else param_var
                eff_var_ratio = max(param_var, emp_var)
                var_95_pct = round(eff_var_ratio * 100.0, 2)
                var_95_amt = round(eff_total_assets * eff_var_ratio, 2)

                # Portfolio Beta vs CSI 300 (sh000300)
                df_csi = MarketDataService.get_index_kline("sh000300", days=90)
                if not df_csi.empty and len(df_csi) >= 15:
                    csi_ret = df_csi.drop_duplicates(subset=["date"], keep="last").set_index("date")["close"].astype(float).pct_change().dropna()
                    aligned = pd.DataFrame({"port": pd.Series(port_daily_rets, index=df_rets.index), "csi": csi_ret}).dropna()
                    if len(aligned) >= 10 and float(aligned["csi"].var()) > 1e-8:
                        cov_val = float(np.cov(aligned["port"], aligned["csi"])[0][1])
                        var_csi = float(np.var(aligned["csi"], ddof=1))
                        portfolio_beta = round(cov_val / var_csi, 2)

        # Stop-loss coverage
        unprotected = [
            {"symbol": it["symbol"], "name": it["name"], "weight_in_assets_pct": it["weight_in_assets_pct"]}
            for it in pos_items if not it["has_stop_loss"]
        ]
        coverage_pct = round((len(pos_items) - len(unprotected)) / len(pos_items) * 100.0, 1)

        # Actionable Risk Warnings & Level
        warnings: List[str] = []
        for it in pos_items:
            if it["sector"] != "宽基指数ETF" and it["weight_in_assets_pct"] >= 30.0:
                warnings.append(
                    f"单票重仓暴露：【{it['name']}({it['symbol']})】占总资产达 {it['weight_in_assets_pct']}%（建议非宽基单票 ≤ 25%~30%）"
                )
        for sec_item in sector_exposures:
            if sec_item["is_overweight"]:
                warnings.append(
                    f"单行业集中度过高：【{sec_item['sector']}】占总资产 {sec_item['weight_in_assets_pct']}% / 占持仓 {sec_item['weight_in_holdings_pct']}%，警惕板块系统性回调共振"
                )
        for pair in high_corr_pairs[:3]:
            warnings.append(
                f"高相关性共振预警：【{pair['pair']}】近60日涨跌相关系数高达 {pair['correlation']:.2f}，属于“假分散、真同向波动”"
            )
        if unprotected:
            names_str = "、".join(u["name"] for u in unprotected[:3])
            suffix = f"等 {len(unprotected)} 只" if len(unprotected) > 3 else f"{len(unprotected)} 只"
            warnings.append(
                f"风控裸奔提醒：{names_str}（{suffix}在手持仓）尚未设置有效止损或均线防守条件单"
            )

        if pos_ratio_pct >= 85.0 and (len(high_corr_pairs) > 0 or any(s["is_overweight"] for s in sector_exposures)):
            risk_level, risk_label = "HIGH", "高集中度进攻敞口 · 注意防回撤"
        elif warnings:
            risk_level, risk_label = "MEDIUM", "结构性局部集中 · 建议优化风控覆盖"
        else:
            risk_level, risk_label = "LOW", "行业分散均衡 · 风控防线完备"

        return {
            "status": "success",
            "holding_count": len(pos_items),
            "total_assets": round(eff_total_assets, 2),
            "total_market_value": round(total_mkt_val, 2),
            "position_ratio_pct": pos_ratio_pct,
            "portfolio_beta": portfolio_beta,
            "annual_volatility_pct": annual_vol_pct,
            "var_95_1d_pct": var_95_pct,
            "var_95_1d_amount": var_95_amt,
            "hhi_index": hhi_index,
            "risk_level": risk_level,
            "risk_label": risk_label,
            "stop_loss_coverage": {
                "protected_count": len(pos_items) - len(unprotected),
                "total_count": len(pos_items),
                "coverage_pct": coverage_pct,
                "unprotected_positions": unprotected,
            },
            "sector_exposures": sector_exposures,
            "position_exposures": pos_items,
            "correlation_matrix": {
                "symbols": corr_symbols,
                "names": corr_names,
                "matrix": corr_matrix_out,
            },
            "high_corr_pairs": high_corr_pairs,
            "warnings": warnings,
        }
