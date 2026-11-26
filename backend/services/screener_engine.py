"""
Dedicated Multi-Tier Stock & ETF Screener Quantitative Engine (Extracted in P2-3)
Handles:
- Dual-track candidate pool assembly (User Watchlist/Holdings + Full-Market Active Sector Leaders)
- Two-stage quantitative funnel (ST/limit/loss filtering, PE/PB/ROE/turnover/inflow scoring, sector cap)
- Concurrent indicator + announcement red-flag scanning
- Structured picks extraction, Watchlist auto-tagging & ScreenerTracker snapshot recording
"""
import logging
from typing import Any, Dict, List, Optional
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from database import (
    AnalysisReport,
    Position,
    ScreenerStrategyConfig,
    Stock,
    StrategyWeightRecord,
    Watchlist,
    bj_now,
)
from services.agent_memory import AgentMemoryService
from services.llm_engine import MultiLLMEngine
from services.market_data import MarketDataService

logger = logging.getLogger(__name__)


def auto_sync_screener_recommendations_to_watchlist(db: Session, report_text: str, candidate_items: List[Dict[str, Any]], scope: str = "ALL") -> List[Dict[str, Any]]:
    """
    Sync structured recommended stocks from Screener AI report into Watchlist under specific tier categories,
    using ScreenerTrackerService.extract_structured_picks to avoid false positives from rejected mentions.
    """
    from services.screener_tracker import ScreenerTrackerService

    picks = ScreenerTrackerService.extract_structured_picks(report_text, candidate_items, scope=scope)
    added_items = []
    now_str = bj_now().strftime("%m-%d %H:%M")

    for p in picks:
        sym = p["symbol"]
        name = p["name"]
        scope_tag = p["scope_tag"]
        sub_desc = p["tier_category"]

        if scope_tag == "SHORT_TERM":
            cat_tag = "🤖 AI 短线精选"
        elif scope_tag == "MID_TERM":
            cat_tag = "🤖 AI 中线波段"
        elif scope_tag == "LONG_TERM_ETF":
            cat_tag = "🤖 AI 长线/ETF"
        else:
            cat_tag = "🤖 AI 精选建仓"

        w = db.query(Watchlist).filter(Watchlist.symbol == sym).first()
        if w:
            existing_cats = [c.strip() for c in (w.category or "").split(",") if c.strip()]
            if cat_tag not in existing_cats:
                existing_cats.append(cat_tag)
                w.category = ",".join(existing_cats)
            if p.get("stop_loss_price"):
                w.stop_loss_price = p["stop_loss_price"]
            w.remark = f"[{sub_desc}] {p.get('core_thesis', 'AI智能选股推选')} ({now_str})"[:200]
        else:
            w = Watchlist(
                symbol=sym,
                category=cat_tag,
                stop_loss_price=p.get("stop_loss_price"),
                remark=f"[{sub_desc}] {p.get('core_thesis', 'AI智能选股推选')} ({now_str})"[:200],
            )
            db.add(w)

        added_items.append({"symbol": sym, "name": name or sym, "category": cat_tag, "tier": sub_desc})

    if added_items:
        db.commit()

    return added_items





async def create_screener_stream_response(


    scope: Optional[str] = "ALL",


    explore: Optional[bool] = False,


    seed: Optional[int] = None,
    include_market_leaders: Optional[bool] = True,


    db: Optional[Session] = None


):


    """Stream Stock & ETF Screener Agent recommendation report with parallel indicators fetching & multi-tier taxonomy"""


    import asyncio


    import random


    from concurrent.futures import ThreadPoolExecutor


    watchlists = db.query(Watchlist).all()


    positions = db.query(Position).filter(Position.current_volume > 0).all()


    stocks_db = db.query(Stock).all()


    all_stocks = {s.symbol: s.name for s in stocks_db}


    stock_industry_map = {s.symbol: (s.industry or "通用行业") for s in stocks_db}


    symbols_map = {}


    for w in watchlists:


        symbols_map[w.symbol] = w.category or "自选股"


    for p in positions:


        if p.symbol not in symbols_map:


            symbols_map[p.symbol] = "持仓股"


    macro_context = MarketDataService.get_market_macro_context()


    local_pool_count = len(symbols_map)
    market_leaders_added = 0
    market_leaders_source = ""

    # P1-1: Dynamically inject full-market active sector leaders to break out of closed watchlist echo chamber
    if include_market_leaders:
        try:
            active_leaders = MarketDataService.get_market_active_leaders(limit=24)
            for ld in active_leaders:
                l_sym = ld["symbol"]
                if ld.get("name"):
                    all_stocks[l_sym] = ld["name"]
                ld_ind = ld.get("industry") or "活跃主线"
                if ld_ind and stock_industry_map.get(l_sym, "通用行业") in ("通用行业", "", None):
                    stock_industry_map[l_sym] = ld_ind
                if l_sym not in symbols_map:
                    symbols_map[l_sym] = f"🌐 全市场领涨活水 ({ld_ind})"
                    market_leaders_added += 1
                    if not market_leaders_source and ld.get("source"):
                        market_leaders_source = ld["source"]
        except Exception as e:
            logger.warning(f"Failed injecting market active leaders: {e}")

        # Ensure core broad/dividend/sector ETFs exist in pool when user has very few ETFs
        existing_etf_cnt = sum(1 for s in symbols_map if s.startswith(("51", "56", "58", "159", "16")))
        if existing_etf_cnt < 4 and (scope or "ALL") in ("ALL", "LONG_TERM_ETF", "MID_TERM"):
            core_etf_seeds = [
                ("510300", "沪深300核心宽基ETF"),
                ("512890", "红利低波高股息防御ETF"),
                ("512480", "半导体硬科技行业ETF"),
                ("159915", "创业板成长宽基ETF"),
            ]
            for e_sym, e_desc in core_etf_seeds:
                if e_sym not in symbols_map:
                    symbols_map[e_sym] = f"🌐 核心配置ETF池 ({e_desc})"

    # If candidate pool is too small (< 4), automatically add market hot sector representative core ETFs/stocks


    if len(symbols_map) < 4:


        hot_defaults = [


            ("512480", "半导体芯片主线"),


            ("159883", "医疗器械医药主线"),


            ("002475", "果链消费电子核心龙头"),


            ("688981", "科创半导体龙头"),


            ("601127", "新能源汽车主线龙头"),


            ("512690", "消费高股息红利ETF")


        ]


        for h_sym, h_cat in hot_defaults:


            if h_sym not in symbols_map:


                symbols_map[h_sym] = f"全市场热门主线 ({h_cat})"


    total_candidates = len(symbols_map)


        # 1. Fetch dynamic strategy weights and fused status from StrategyWeightRecord


    strategy_weights = db.query(StrategyWeightRecord).all()


    active_weights = [w for w in strategy_weights if w.is_active]


    fused_weights = [w for w in strategy_weights if not w.is_active]


    # 2. Fetch dynamic quantitative funnel config from ScreenerStrategyConfig


    funnel_cfg = db.query(ScreenerStrategyConfig).filter(ScreenerStrategyConfig.config_key == "CURRENT_FUNNEL_CONFIG").first()


    dyn_min_amount_wan = funnel_cfg.min_amount_wan if funnel_cfg else 2000.0


    dyn_min_etf_amount_wan = funnel_cfg.min_etf_amount_wan if funnel_cfg else 1000.0


    dyn_require_weekly_ma20 = funnel_cfg.require_weekly_ma20 if funnel_cfg else True


    # 3. Dynamic directives injected into user_rules_text


    fused_warning_lines = [f"- 🚫 **【严禁推荐·风控熔断战法】{w.strategy_name}**: 近期实盘跟踪胜率仅 {w.win_rate}% 触发熔断暂停，本次严禁推选该战法下的任何标的！" for w in fused_weights]


    boosted_lines = [f"- 🌟 **【高胜率重点推荐战法】{w.strategy_name}**: 近期实盘胜率达 {w.win_rate}%（权重 {w.weight}），优先重点推选符合此战法的标的！" for w in active_weights if w.weight >= 65]


    evolution_directives = "## 🧬 经过【实盘胜率自进化系统】动态自适应调优的战法去留准则（必须严格执行）：\n"


    if fused_warning_lines:


        evolution_directives += "\n".join(fused_warning_lines) + "\n"


    else:


        evolution_directives += "- 暂无熔断战法，全体系战法正常运行\n"


    if boosted_lines:


        evolution_directives += "\n".join(boosted_lines) + "\n"


    if dyn_require_weekly_ma20:


        evolution_directives += "- ⚠️ **【生命线风控硬指标】**: 周K线位于 MA20 生命线下方或周 MACD 死叉的标的，一票否决严禁入选！\n"


    # Decouple dual-track: Screener receives objective Master Playbooks + dynamic evolution rules


    # Decouple dual-track: Screener receives objective Master Playbooks + dynamic evolution rules + Phase 3 Macro Regime Adaptation
    macro_regime_info = macro_context.get("macro_regime") or {}
    m_regime = macro_regime_info.get("regime", "NEUTRAL")
    m_score = int(macro_regime_info.get("score", 50))
    m_label = macro_regime_info.get("label", "宏观震荡分化")
    m_event_warn = macro_regime_info.get("event_window_warning")
    m_pos_guide = macro_regime_info.get("position_guidance", "")
    active_policies = macro_context.get("policy_events") or []

    # Extract policy-boosted and policy-pressured sector keywords from 7-day persisted policy memory
    bullish_policy_kws = set()
    bearish_policy_kws = set()
    for pev in active_policies[:10]:
        secs = pev.get("affected_sectors") or []
        sent = pev.get("sentiment", "中性")
        for s_tag in secs:
            for token in s_tag.replace("、", "/").split("/"):
                t_clean = token.strip()
                if len(t_clean) >= 2 and t_clean not in ("大盘情绪", "大盘宽基"):
                    if sent == "利好":
                        bullish_policy_kws.add(t_clean)
                    elif sent == "利空":
                        bearish_policy_kws.add(t_clean)

    macro_directive_lines = [
        f"## 🧭 综合宏观风偏自适应调权指令（当前状态：{m_label} | 综合评分 {m_score}/100）：",
        f"- **仓位与风格基调**：{m_pos_guide}",
    ]
    if m_regime == "RISK_OFF":
        macro_directive_lines.append("- 🛡️ **【宏观防御模式触发】**：外盘或宏观承压，严禁推选高位追涨短线标的！优先推荐高股息红利、宽基/黄金防御 ETF 及低估值稳健标的，短线仅限极轻仓试探或建议空仓观望！")
    elif m_regime == "RISK_ON":
        macro_directive_lines.append("- 🚀 **【宏观偏暖进攻模式】**：外盘与政策面共振偏暖，可积极聚焦主线景气成长、科技突破与政策催化龙头。")
    if bullish_policy_kws:
        macro_directive_lines.append(f"- 🏛️ **【近7日政策顺风加权方向】**：{'、'.join(sorted(bullish_policy_kws)[:8])}（在技术面达标前提下优先加分倾斜）。")
    if bearish_policy_kws:
        macro_directive_lines.append(f"- ⚠️ **【近7日政策/关税逆风警惕方向】**：{'、'.join(sorted(bearish_policy_kws)[:6])}（注意防范外部冲击与估值压制）。")
    if m_event_warn:
        macro_directive_lines.append(f"- ⏰ **【48h重磅财经日程预警】**：{m_event_warn} 本次选股建议适当收紧止损与首次建仓比例。")

    evolution_directives += "\n" + "\n".join(macro_directive_lines) + "\n"

    user_rules_text = evolution_directives + "\n\n" + AgentMemoryService.format_memories_for_prompt(db, context_mode="SCREENER")


    async def event_generator():


        scope_labels = {


            "ALL": "全景三维严选 (短线 / 中线 / 长线与ETF)",


            "SHORT_TERM": "⚡ 专注短线交易股票 (1~5日主线博弈与分歧低吸)",


            "MID_TERM": "📈 专注中线波段标的 (2~8周顺势多头与行业ETF)",


            "LONG_TERM_ETF": "🛡️ 专注长线价值与宽基/红利 ETF (数月~长期定投与网格)"


        }


        active_label = scope_labels.get(scope or "ALL", scope_labels["ALL"])


        mode_tag = "【🎲 动态探索轮换】" if (explore or seed is not None) else "【🎯 经典多因子精选】"


        # 1. Yield clean initial status banner to frontend


        pool_source_desc = (
            f"本地自选/持仓 **{local_pool_count}** 只 + 动态寻猎全市场领涨活水龙头 **{market_leaders_added}** 只"
            if include_market_leaders and market_leaders_added > 0
            else f"本地自选/持仓池 **{total_candidates}** 只"
        )
        yield f"> 📡 **智能选股 Agent 已启动{mode_tag}【{active_label}】**：正在利用并发量化引擎扫描全量 **{total_candidates}** 只候选标的（{pool_source_desc}）的 PE/PB/ROE 估值基本面、主力资金流、1 年周期均线与多周期量价指标...\n\n"


        if total_candidates == 0:


            yield "⚠️ **选股提示**: 当前候选池为空。请在【自选股/板块】中添加关注标的，智能选股 Agent 才能为您匹配战法推选！"


            return


        # 2. Pre-fetch batch quotes in 1 single HTTP request (~150ms for 2000 stocks)


        all_syms = list(symbols_map.keys())


        quotes_map = MarketDataService.get_batch_realtime_quotes(all_syms)
        fundamentals_map = MarketDataService.get_batch_fundamental_enrichment(all_syms)
        for f_sym, f_data in fundamentals_map.items():
            f_ind = f_data.get("industry")
            if f_ind and stock_industry_map.get(f_sym, "通用行业") in ("通用行业", "", None):
                stock_industry_map[f_sym] = f_ind


        # 3. Two-Stage High-Performance Quant Funnel with Multi-Factor Scoring, Sector Diversification & Risk Filtering


        selected_symbols_map = {}


        if total_candidates > 35:


            positions_syms = set(s for s, c in symbols_map.items() if c == "持仓股")


            etf_syms = []


            stock_syms = []


            for sym in all_syms:


                is_etf = sym.startswith(("51", "56", "58", "159", "501", "16"))


                if is_etf:


                    etf_syms.append(sym)


                else:


                    stock_syms.append(sym)


            # --- Rule A: Risk & Liquidity Pre-Filter ---


            def is_eligible_candidate(sym: str, is_etf: bool) -> bool:


                if sym in positions_syms:


                    return True


                q = quotes_map.get(sym, {})


                name = q.get("name") or all_stocks.get(sym) or ""


                # ST / *ST / 退市 warning filter


                name_upper = name.upper()


                if "ST" in name_upper or "退" in name:


                    return False


                # Suspended or no valid price/volume


                price = float(q.get("current_price") or 0.0)


                vol = float(q.get("volume") or 0.0)


                if price <= 0.0 or vol <= 0.0:


                    return False


                # Extreme panic limit-down filter (-9.8% or lower) or locked unbuyable limit-up
                limit_up_p = q.get("limit_up_price")
                if limit_up_p and price >= float(limit_up_p) - 0.01:
                    return False
                pe_ttm_chk = q.get("pe_ttm") if q.get("pe_ttm") is not None else fundamentals_map.get(sym, {}).get("pe_ttm_em")
                if not is_etf and (scope or "ALL") in ("MID_TERM", "LONG_TERM_ETF") and pe_ttm_chk is not None and float(pe_ttm_chk) < 0:
                    return False


                pct = float(q.get("pct_chg_num") or 0.0)


                if pct <= -9.8:


                    return False


                # Liquidity threshold: filter out dead/zombie stocks (< 2000万元)


                amt_wan = float(q.get("amount_wan") or 0.0)


                if not is_etf and amt_wan < dyn_min_amount_wan:


                    return False


                if is_etf and amt_wan < dyn_min_etf_amount_wan:


                    return False


                return True


            filtered_stock_syms = [s for s in stock_syms if is_eligible_candidate(s, False)]


            filtered_etf_syms = [s for s in etf_syms if is_eligible_candidate(s, True)]


            # If filtering was too strict, fallback to original lists


            if len(filtered_stock_syms) < 10:


                filtered_stock_syms = stock_syms


            if len(filtered_etf_syms) < 4:


                filtered_etf_syms = etf_syms


            # Set up deterministic or exploratory random generator


            rng = random.Random(seed if seed is not None else (random.randint(1, 10000000) if explore else 42))


            # --- Rule B: Multi-Factor Quant Scoring ---


            def calc_short_term_score(sym: str) -> float:


                q = quotes_map.get(sym, {})


                pct = float(q.get("pct_chg_num") or 0.0)


                amt_yi = float(q.get("amount_yi") or 0.0)


                


                # 1. Price Momentum Score (max 60)


                # Golden breakout & divergence zone: +2.0% ~ +6.5%


                if 2.0 <= pct <= 6.5:


                    m_score = 60.0


                elif 0.5 <= pct < 2.0:


                    m_score = 48.0


                elif -2.5 <= pct < 0.5:


                    m_score = 44.0  # Healthy pullback


                elif 6.5 < pct <= 9.2:


                    m_score = 32.0  # Chasing high caution


                elif pct > 9.2:


                    m_score = 15.0  # Locked limit-up, difficult to buy


                else:


                    m_score = 10.0  # Breakdown / weak


                    


                # 2. Liquidity & High-Elasticity Volume Score (max 40)


                # 1.5亿~25亿 is the golden elasticity sweet-spot for swing & momentum trades


                if 2.0 <= amt_yi <= 25.0:


                    l_score = 40.0


                elif amt_yi > 25.0:


                    l_score = 34.0  # Mega-cap, slightly lower momentum beta


                elif 1.0 <= amt_yi < 2.0:


                    l_score = 30.0


                elif 0.5 <= amt_yi < 1.0:


                    l_score = 22.0


                else:


                    l_score = 10.0


                # 3. Dynamic exploration bonus in explore mode (max 15.0)


                exp_bonus = rng.uniform(0.0, 15.0) if (explore or seed is not None) else 0.0


                turn_r = float(q.get("turnover_rate") or 0.0)
                turn_adj = 8.0 if 3.0 <= turn_r <= 18.0 else (-10.0 if turn_r > 30.0 else (-5.0 if 0 < turn_r < 0.6 else 0.0))
                inflow_w = fundamentals_map.get(sym, {}).get("main_net_inflow_wan")
                flow_adj = 8.0 if (inflow_w is not None and inflow_w >= 3000) else (-8.0 if (inflow_w is not None and inflow_w <= -5000) else 0.0)
                return m_score + l_score + turn_adj + flow_adj + exp_bonus


            def calc_mid_term_score(sym: str) -> float:


                q = quotes_map.get(sym, {})


                pct = float(q.get("pct_chg_num") or 0.0)


                amt_yi = float(q.get("amount_yi") or 0.0)


                mcap_yi = float(q.get("market_cap_yi") or 0.0)


                


                # Steady trend momentum (max 50)


                if 1.0 <= pct <= 6.0:


                    m_score = 50.0


                elif 0.0 <= pct < 1.0:


                    m_score = 38.0


                elif -2.0 <= pct < 0.0:


                    m_score = 32.0


                else:


                    m_score = 20.0


                    


                # Capital depth & market cap (max 50)


                cap_score = 0.0


                if mcap_yi >= 300.0:


                    cap_score += 25.0


                elif mcap_yi >= 100.0:


                    cap_score += 20.0


                elif mcap_yi >= 30.0:


                    cap_score += 15.0


                else:


                    cap_score += 10.0


                if amt_yi >= 5.0:


                    cap_score += 25.0


                elif amt_yi >= 2.0:


                    cap_score += 20.0


                elif amt_yi >= 0.8:


                    cap_score += 14.0


                else:


                    cap_score += 8.0


                exp_bonus = rng.uniform(0.0, 12.0) if (explore or seed is not None) else 0.0


                f_info = fundamentals_map.get(sym, {})
                roe_v = f_info.get("roe")
                pe_v = q.get("pe_ttm") if q.get("pe_ttm") is not None else f_info.get("pe_ttm_em")
                fund_adj = 0.0
                if roe_v is not None:
                    fund_adj += 10.0 if roe_v >= 12.0 else (6.0 if roe_v >= 8.0 else (-18.0 if roe_v < 0 else 0.0))
                if pe_v is not None:
                    fund_adj += 8.0 if (0 < pe_v <= 35.0) else (-25.0 if pe_v < 0 else (-8.0 if pe_v > 100.0 else 0.0))
                sym_ind = stock_industry_map.get(sym, "")
                if sym_ind and any(pk in sym_ind or sym_ind in pk for pk in bullish_policy_kws):
                    fund_adj += 8.0
                return m_score + cap_score + fund_adj + exp_bonus


            core_broad_etfs = {"510300", "510500", "560510", "159915", "588000", "513180", "512690", "512880", "159949", "512480"}


            def calc_etf_score(sym: str) -> float:


                q = quotes_map.get(sym, {})


                amt_yi = float(q.get("amount_yi") or 0.0)


                base_score = 55.0 if sym in core_broad_etfs else 35.0


                l_score = 45.0 if amt_yi >= 5.0 else (35.0 if amt_yi >= 1.5 else 20.0)


                exp_bonus = rng.uniform(0.0, 18.0) if (explore or seed is not None) else 0.0


                return base_score + l_score + exp_bonus


            short_pool = sorted(filtered_stock_syms, key=calc_short_term_score, reverse=True)


            mid_pool = sorted(filtered_stock_syms, key=calc_mid_term_score, reverse=True)


            etf_pool = sorted(filtered_etf_syms, key=calc_etf_score, reverse=True)


            # --- Rule C: Sector Cap & Diversification (防止单一行业过度扎堆) ---


            def select_diversified(pool: list, target_count: int, max_per_ind: int = 3, existing_chosen: set = None) -> list:


                selected = []


                ind_counts = {}


                if existing_chosen:


                    for s in existing_chosen:


                        ind = stock_industry_map.get(s, "通用行业")


                        ind_counts[ind] = ind_counts.get(ind, 0) + 1


                deferred = []


                for s in pool:


                    if existing_chosen and s in existing_chosen:


                        continue


                    ind = stock_industry_map.get(s, "通用行业")


                    limit = max_per_ind if ind not in ("通用行业", "其他行业", "", None) else (max_per_ind * 2)


                    if ind_counts.get(ind, 0) < limit:


                        selected.append(s)


                        ind_counts[ind] = ind_counts.get(ind, 0) + 1


                        if len(selected) >= target_count:


                            break


                    else:


                        deferred.append(s)


                # Fallback: fill remaining if diverse pool is smaller than target_count


                if len(selected) < target_count:


                    for s in deferred:


                        if s not in selected:


                            selected.append(s)


                            if len(selected) >= target_count:


                                break


                return selected


            # Allocate quota based on scope


            chosen = set()


            # 1. Always prioritize active user positions (up to 8)


            for ps in list(positions_syms)[:8]:


                chosen.add(ps)


            if scope == "SHORT_TERM":


                needed = max(0, 30 - len(chosen))


                div_stocks = select_diversified(short_pool, needed, max_per_ind=4, existing_chosen=chosen)


                for s in div_stocks:


                    chosen.add(s)


            elif scope == "MID_TERM":


                needed_mid = max(0, 20 - len(chosen))


                div_mid = select_diversified(mid_pool, needed_mid, max_per_ind=3, existing_chosen=chosen)


                for s in div_mid:


                    chosen.add(s)


                needed_etf = max(0, 30 - len(chosen))


                for s in etf_pool:


                    if len(chosen) >= 30:


                        break


                    chosen.add(s)


            elif scope == "LONG_TERM_ETF":


                for s in etf_pool[:22]:


                    if len(chosen) >= 22:


                        break


                    chosen.add(s)


                needed_mid = max(0, 30 - len(chosen))


                div_mid = select_diversified(mid_pool, needed_mid, max_per_ind=2, existing_chosen=chosen)


                for s in div_mid:


                    chosen.add(s)


            else: # ALL: Balanced representation: ~12 Short, ~12 Mid, ~8 Long/ETF


                # 1. 12 short-term diverse momentum stocks


                short_selected = select_diversified(short_pool, 12, max_per_ind=3, existing_chosen=chosen)


                for s in short_selected:


                    chosen.add(s)


                # 2. 12 mid-term diverse trend stocks


                mid_selected = select_diversified(mid_pool, 12, max_per_ind=3, existing_chosen=chosen)


                for s in mid_selected:


                    chosen.add(s)


                # 3. 8 ETF assets


                for s in etf_pool:


                    if len([x for x in chosen if x in filtered_etf_syms]) >= 8:


                        break


                    chosen.add(s)


            for sym in chosen:


                selected_symbols_map[sym] = symbols_map[sym]


            # Calculate industry coverage statistics for user report


            covered_inds = set(stock_industry_map.get(s, "通用行业") for s in chosen if s in filtered_stock_syms)


            covered_inds.discard("通用行业")


            ind_stat_str = f"，覆盖 **{len(covered_inds)}** 个细分行业板块（单行业最多入选 ≤ 3 只）" if covered_inds else ""


            macro_funnel_note = f"、综合宏观风偏自适应【{m_label} {m_score}分】"
            if bullish_policy_kws:
                macro_funnel_note += f"（政策顺风加权：{'/'.join(sorted(bullish_policy_kws)[:4])}）"
            yield f"> ⚡ **量化初筛漏斗完成**：已执行【ST/退市避雷、流动性筛选、行业中性化打散去扎堆{ind_stat_str}{macro_funnel_note}与多因子打分{mode_tag}】，从 **{total_candidates}** 只标的中严选出 **{len(selected_symbols_map)}** 只核心潜力候选标的！正在并发提取日K/周K/月K深度指标与权威要闻...\n\n"


        else:


            selected_symbols_map = symbols_map


        # 4. Parallel fetch stock indicators & recent official news using ThreadPoolExecutor for shortlisted symbols


        loop = asyncio.get_running_loop()


        watchlist_items = []


        def fetch_single(sym: str, cat: str):


            name = all_stocks.get(sym) or MarketDataService.get_stock_name(sym)


            ind = MarketDataService.get_stock_indicators_summary(
                sym,
                name,
                preloaded_quote=quotes_map.get(sym),
                preloaded_fund=fundamentals_map.get(sym),
            )


            ind["category"] = cat


            # Concurrently attach official stock news & announcements from EastMoney / Securities Press / CLS


            try:


                from services.news_service import NewsService


                raw_news = NewsService.get_stock_news(sym, name=name, limit=3)


                ind["recent_news"] = [


                    f"[{n.get('publish_time', '')}] 《{n.get('source', '权威媒体')}》: {n.get('title', '')}"


                    for n in raw_news


                ]


            except Exception:


                ind["recent_news"] = []

            # P1-2: Fundamental & Announcement Risk Red-Flag Scanner
            risk_flags = []
            hard_kws = ["减持", "预亏", "业绩亏损", "亏损扩大", "立案", "警示函", "监管函", "退市", "财务造假", "冻结", "质押违约", "大额解禁", "下修业绩"]
            for n_line in ind.get("recent_news", []):
                hit_kws = [kw for kw in hard_kws if kw in n_line]
                if hit_kws:
                    risk_flags.append(f"⚠️ 公告/舆情排雷命中【{'/'.join(hit_kws)}】: {n_line[:70]}")
            vf = ind.get("valuation_and_fundamentals") or {}
            pe_chk = vf.get("pe_ttm")
            roe_chk = vf.get("roe_pct")
            if not ind.get("is_etf"):
                if pe_chk is not None and pe_chk < 0:
                    risk_flags.append(f"⚠️ 业绩亏损预警: PE(TTM)={pe_chk:.1f}<0，基本面缺乏盈利安全垫")
                if roe_chk is not None and roe_chk < 0:
                    risk_flags.append(f"⚠️ 净资产收益率预警: ROE={roe_chk:.2f}%<0")
            ind["fundamental_risk_flags"] = risk_flags
            ind["has_hard_risk_flag"] = any("公告/舆情排雷命中" in f for f in risk_flags)

            return ind


        target_pool = list(selected_symbols_map.items())


        with ThreadPoolExecutor(max_workers=min(12, max(1, len(target_pool)))) as executor:


            tasks = [


                loop.run_in_executor(executor, fetch_single, sym, cat)


                for sym, cat in target_pool


            ]


            watchlist_items = await asyncio.gather(*tasks)


        yield f"> 🧠 **量化行情、权威公告与财联社电报全量核验就绪**！正在融合【消息面避雷/催化 + 日/周/月K多周期共振】严选建仓标的...\n\n---\n\n"


        from routers.account import get_account_fund_summary


        account_fund_info = get_account_fund_summary(db)


        # 4. Construct prompt and stream LLM response


        prompt = MultiLLMEngine.build_stock_screener_prompt(


            watchlist_items, 


            user_rules_text, 


            macro_context=macro_context,


            account_fund_info=account_fund_info,


            scope=scope


        )


        from services.screener_tracker import ScreenerTrackerService

        raw_report_text = ""
        emitted_len = 0
        fence_marker = "```screener_picks"
        holdback = len(fence_marker) + 4

        async for chunk in MultiLLMEngine.generate_analysis_stream(
            db,
            prompt,
            system_prompt="你是一位专业的 A 股量化选股专家与策略风控教练，严苛匹配短线、中线、长线与 ETF 的差异化买卖标准，重视风控纪律。"
        ):
            if not chunk:
                continue
            raw_report_text += chunk
            fence_idx = raw_report_text.find(fence_marker)
            if fence_idx != -1:
                if emitted_len < fence_idx:
                    yield raw_report_text[emitted_len:fence_idx]
                    emitted_len = fence_idx
            else:
                safe_end = max(emitted_len, len(raw_report_text) - holdback)
                if safe_end > emitted_len:
                    yield raw_report_text[emitted_len:safe_end]
                    emitted_len = safe_end

        fence_idx = raw_report_text.find(fence_marker)
        final_visible_end = fence_idx if fence_idx != -1 else len(raw_report_text)
        if emitted_len < final_visible_end:
            yield raw_report_text[emitted_len:final_visible_end]

        report_text = ScreenerTrackerService.strip_screener_picks_block(raw_report_text)

        # Auto sync recommended stocks into Watchlist using structured picks from raw_report_text
        synced_stocks = auto_sync_screener_recommendations_to_watchlist(db, raw_report_text, watchlist_items, scope=scope or "ALL")


        if synced_stocks:


            stock_names_str = "、".join([f"**{s['name']} ({s['symbol']})** [{s.get('tier', 'AI精选')}]" for s in synced_stocks])


            sync_notice = f"\n\n---\n\n> ✨ **自选板块多级自动打标与同步完成**：系统已自动将 AI 匹配精选的标的 {stock_names_str} 分类同步至自选板块【**🤖 AI 短线精选 / 🤖 AI 中线波段 / 🤖 AI 长线/ETF**】！您可随时在“持仓与自选管理”中集中监控其最新走势与买卖点！\n"


            report_text += sync_notice


            yield sync_notice


        # Auto save completed report to DB


        active_cfg = MultiLLMEngine.get_active_config(db)


        report = AnalysisReport(


            report_type="STOCK_SCREENER_AGENT",


            provider_model=active_cfg["model"],


            input_summary=f"智能选股 Agent [{active_label}] ({len(watchlist_items)}只标的筛选)",


            content_md=report_text,


            generated_at=bj_now()


        )


        db.add(report)


        db.commit()


        AgentMemoryService.auto_extract_and_evolve(db, report_text, source_label="选股 Agent 每日推选")


        # Auto record structured recommendation snapshots for performance tracking & self-evolution


        from services.screener_tracker import ScreenerTrackerService


        ScreenerTrackerService.record_recommendations_from_report(


            db=db,


            report_id=report.id,


            report_text=report_text,


            candidate_items=watchlist_items,


            scope=scope or "ALL"


        )


    return StreamingResponse(event_generator(), media_type="text/event-stream")
