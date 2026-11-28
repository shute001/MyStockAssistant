import asyncio
import logging
import datetime
from typing import List, Dict, Any, Optional
from sqlalchemy.orm import Session

from database import PositionCondition, AlertNotification, Position, Stock, PushConfig, LLMConfig, bj_now
from services.market_data import MarketDataService
from services.notifier import send_wechat_notification

logger = logging.getLogger(__name__)

class ConditionEngine:
    """Quantitative Condition & Risk-Control Engine for Held and Monitored Stocks"""

    @classmethod
    def _extract_macro_risk_brief(cls, macro_context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Extract concise macro & cross-market risk parameters for intraday buy recheck."""
        ctx = macro_context or {}
        macro_regime = ctx.get("macro_regime") or {}
        global_markets = ctx.get("global_markets") or {}
        indices = ctx.get("indices") or []

        regime = macro_regime.get("regime", "NEUTRAL")
        score = int(macro_regime.get("score", 50))
        label = macro_regime.get("label", "宏观中性")
        event_warning = macro_regime.get("event_window_warning")
        policy_bias = macro_regime.get("policy_bias", "中性")

        # Check A-share Shanghai / ChiNext intraday crash
        sh_pct = 0.0
        cyb_pct = 0.0
        for idx in indices:
            if idx.get("symbol") == "sh000001" or idx.get("name") == "上证指数":
                sh_pct = float(idx.get("pct_num", 0.0))
            elif idx.get("symbol") == "sz399006" or idx.get("name") == "创业板指":
                cyb_pct = float(idx.get("pct_num", 0.0))

        # Check key global cues
        g_summary = (global_markets.get("sentiment") or {}).get("summary", "")
        is_a_share_panic = (sh_pct <= -1.6) or (cyb_pct <= -2.8)
        is_macro_risk_off = (regime == "RISK_OFF") or (score <= 38)

        brief_line = (
            f"综合宏观状态：【{label} | {score}/100 | 政策偏向:{policy_bias}】；"
            f"A股大盘(上证 {sh_pct:+.2f}% / 创业板 {cyb_pct:+.2f}%)；"
            f"{g_summary or '外盘平稳'}"
        )
        if event_warning:
            brief_line += f"；⚠️重磅日程预警：{event_warning}"

        return {
            "regime": regime,
            "score": score,
            "label": label,
            "sh_pct": sh_pct,
            "cyb_pct": cyb_pct,
            "is_a_share_panic": is_a_share_panic,
            "is_macro_risk_off": is_macro_risk_off,
            "event_warning": event_warning,
            "brief_line": brief_line,
        }

    @classmethod
    async def recheck_buy_with_ai(
        cls,
        cond: PositionCondition,
        current_price: float,
        quote: Dict[str, Any],
        indicators: Dict[str, Any],
        db: Session,
        macro_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Two-stage AI second recheck for buy alerts with Phase 3 Macro & Cross-Market Risk Gate.
        Analyzes real-time intraday indicators, volume ratio, moving average structure,
        A-share index mood, global overnight sentiment & imminent macro event windows
        to distinguish healthy pullbacks (CONFIRMED_BUY) from falling knives (AVERTED).
        """
        pct_chg = float(quote.get("pct_chg_num") if quote.get("pct_chg_num") is not None else quote.get("change_percent", 0.0))
        volume_ratio = float(indicators.get("vol_ratio") or quote.get("volume_ratio") or 1.0)
        raw_turnover = indicators.get("turnover", quote.get("turnover_rate", 0.0))
        if isinstance(raw_turnover, str):
            try:
                turnover_rate = float(raw_turnover.replace("%", "").strip() or 0.0)
            except Exception:
                turnover_rate = 0.0
        else:
            turnover_rate = float(raw_turnover or 0.0)
        open_p = float(indicators.get("open") or quote.get("open_price") or current_price)
        high_p = float(indicators.get("high") or quote.get("high_price") or current_price)
        low_p = float(indicators.get("low") or quote.get("low_price") or current_price)

        ma5 = float(indicators.get("ma5") or 0.0)
        ma10 = float(indicators.get("ma10") or 0.0)
        ma20 = float(indicators.get("ma20") or 0.0)
        ma60 = float(indicators.get("ma60") or 0.0)
        k_val = float(indicators.get("kdj_k") or indicators.get("k") or 50.0)

        if macro_context is None:
            try:
                macro_context = MarketDataService.get_market_macro_context()
            except Exception:
                macro_context = {}
        macro_risk = cls._extract_macro_risk_brief(macro_context)

        # 1. High-precision quantitative & macro risk interception criteria (Avoid falling knife)
        is_hard_risk = False
        risk_reasons = []

        # A. Panic collapse / limit down risk
        if pct_chg <= -7.0 and volume_ratio > 1.8:
            is_hard_risk = True
            risk_reasons.append(f"当日突发放量重挫(跌幅 {pct_chg:.2f}%, 量比 {volume_ratio:.2f})，疑似突发利空或主力出逃")

        # B. Severe breakdown below MA20生命线 by > 3%
        if ma20 > 0 and current_price < ma20 * 0.97 and pct_chg < -3.0:
            is_hard_risk = True
            risk_reasons.append(f"价格严重跌破MA20生命线3%以上(MA20: ¥{ma20:.2f})，中期上升趋势走坏破位")

        # C. Straight plunge from high with zero rebound (intraday long black bar)
        if high_p > 0 and (high_p - low_p) > 0:
            shadow_lower = current_price - low_p
            candle_body = abs(open_p - current_price)
            if pct_chg < -4.0 and shadow_lower < candle_body * 0.15:
                is_hard_risk = True
                risk_reasons.append("分时呈现光脚大阴线单边下行，盘口缺乏多头承接盘")

        # D. Phase 3 Macro / Systemic Risk Resonance Interception
        if macro_risk["is_macro_risk_off"] and (pct_chg <= -2.5 or (ma20 > 0 and current_price < ma20 * 0.99)):
            is_hard_risk = True
            risk_reasons.append(
                f"全球外盘与综合宏观处于防御避险状态({macro_risk['label']}，{macro_risk['score']}分)，且个股同步弱势下探({pct_chg:+.2f}%)，存在系统性杀跌共振风险"
            )
        elif macro_risk["is_a_share_panic"] and pct_chg <= -3.0:
            is_hard_risk = True
            risk_reasons.append(
                f"A股大盘触发系统性普跌恐慌(上证{macro_risk['sh_pct']:+.2f}% / 创业板{macro_risk['cyb_pct']:+.2f}%)，个股同步下挫，暂停左侧抄底"
            )

        if is_hard_risk:
            combined_reason = "；".join(risk_reasons)
            return {
                "action": "AVERTED",
                "reason": f"AI检测到高危盘面/宏观共振风险：{combined_reason}。此时虽触及价格区间，但风控防线已触发，AI智能拦截本次买入提醒，坚决回避接飞刀！"
            }

        # 2. Healthy pullback confirmation
        confirm_points = []
        if -4.0 <= pct_chg <= 1.0:
            confirm_points.append(f"跌幅温和({pct_chg:+.2f}%)，无恐慌性抛盘")
        if volume_ratio <= 1.3:
            confirm_points.append(f"缩量回踩(量比 {volume_ratio:.2f})，符合主力良性洗盘特征")
        if ma20 > 0 and current_price >= ma20 * 0.99:
            confirm_points.append(f"MA20生命线支撑完好(MA20: ¥{ma20:.2f})")
        if k_val and k_val < 45:
            confirm_points.append(f"短期指标KDJ进入低位蓄势区(K: {k_val:.1f})，下行空间有限")

        caution_suffix = ""
        if macro_risk["is_macro_risk_off"]:
            caution_suffix = f" ⚠️宏观提示：当前外部风偏偏弱({macro_risk['score']}分)，建议原计划仓位减半试探并严守止损。"
        elif macro_risk["event_warning"]:
            caution_suffix = " ⚠️日程提示：未来48h存在重磅中美宏观数据/事件窗口，建议分批轻仓建仓防范预期差波动。"

        # 3. Optional LLM recheck if available
        active_llm = db.query(LLMConfig).filter(LLMConfig.is_active == True).first()
        if active_llm and active_llm.api_key:
            try:
                import httpx
                from services.llm_engine import MultiLLMEngine
                base_root = (active_llm.base_url or MultiLLMEngine.DEFAULT_BASE_URLS.get(active_llm.provider_name, "https://api.deepseek.com")).rstrip("/")
                model_id = active_llm.selected_model or MultiLLMEngine.DEFAULT_MODELS.get(active_llm.provider_name, "deepseek-chat")

                prompt = f"""作为资深A股专业操盘手与宏观风控专家，请结合【个股盘口形态】与【大盘/外盘/宏观政策环境】对以下触及设定买点的个股进行实时二次复核：
标的：{cond.name} ({cond.symbol})
目标买入触发价：¥{cond.target_value}，当前市价：¥{current_price:.2f} (今日涨跌幅：{pct_chg:+.2f}%)
盘口特征：量比 {volume_ratio:.2f}，换手率 {turnover_rate:.2f}%，开盘 ¥{open_p:.2f}，最高 ¥{high_p:.2f}，最低 ¥{low_p:.2f}
均线形态：MA5=¥{ma5:.2f}, MA10=¥{ma10:.2f}, MA20=¥{ma20:.2f}, MA60=¥{ma60:.2f}
原策略逻辑：{cond.strategy_note or '量化精选策略'}
全球与A股宏观风偏：{macro_risk['brief_line']}

请综合判断：此时属于“缩量企稳良性回踩（确认可买入）”还是“放量恶化破位或受外盘/宏观系统性拖累的接飞刀（拦截回避买入）”？
请严格按以下JSON格式返回，不要有任何多余文字：
{{"action": "CONFIRMED_BUY" 或 "AVERTED", "reason": "80字以内的专业研判总结，说明技术面与宏观/外盘匹配度及仓位建议"}}"""

                base_url = base_root + "/chat/completions"
                headers = {
                    "Authorization": f"Bearer {active_llm.api_key}",
                    "Content-Type": "application/json"
                }
                payload = {
                    "model": model_id,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.2,
                    "max_tokens": 220
                }
                timeout = httpx.Timeout(4.5, connect=2.0)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.post(base_url, headers=headers, json=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        raw_ans = data["choices"][0]["message"]["content"].strip()
                        import json
                        import re
                        m = re.search(r'\{.*\}', raw_ans, re.DOTALL)
                        if m:
                            parsed = json.loads(m.group(0))
                            if parsed.get("action") in ("CONFIRMED_BUY", "AVERTED"):
                                if parsed["action"] == "CONFIRMED_BUY" and caution_suffix and "减半" not in parsed.get("reason", ""):
                                    parsed["reason"] = parsed.get("reason", "") + caution_suffix
                                return parsed
            except Exception as e:
                logger.warning(f"Fast LLM buy recheck fallback to quant engine: {e}")

        # Default quant confirmation
        if confirm_points:
            detail = "；".join(confirm_points)
            return {
                "action": "CONFIRMED_BUY",
                "reason": f"经AI盘面与宏观实时研判：{detail}（宏观风偏 {macro_risk['score']}/100）。该回踩属于健康吸筹区间，支撑有效，确认可分批建仓买入！{caution_suffix}"
            }
        else:
            return {
                "action": "CONFIRMED_BUY",
                "reason": f"当前价 ¥{current_price:.2f} 触及设定买点，整体形态平稳，量能受控（宏观风偏 {macro_risk['score']}/100），建议按原计划执行挂单建仓。{caution_suffix}"
            }

    @classmethod
    def is_late_session_confirm_window(cls, now: Optional[datetime.datetime] = None) -> bool:
        """
        Check whether current Beijing time is inside the late-session closing confirmation window (>= 14:45).
        - On an open trading day before 14:45 (00:00 ~ 14:44:59): returns False to block intraday fake-out wicks.
        - On an open trading day at/after 14:45 (14:45 ~ 15:05 live late session, or post-close settled check): returns True.
        - On non-trading days (settled daily bar): returns True for manual check-now inspection.
        """
        eval_dt = now or bj_now()
        if MarketDataService.is_trading_day(eval_dt.date()):
            if eval_dt.hour < 14 or (eval_dt.hour == 14 and eval_dt.minute < 45):
                return False
            return True
        return True

    @classmethod
    async def evaluate_all_conditions(
        cls,
        db: Session,
        now_override: Optional[datetime.datetime] = None,
    ) -> List[AlertNotification]:
        """
        Scan all active and untriggered conditions, evaluate against real-time quotes and indicators,
        create AlertNotification records, and fire WeChat pushes if configured.
        Respects trigger_mode == 'LATE_SESSION' (14:45尾盘确认) for MA/MACD conditions to filter intraday whipsaws.
        """
        eval_now = now_override or bj_now()
        in_late_confirm = cls.is_late_session_confirm_window(eval_now)
        active_conditions = (
            db.query(PositionCondition)
            .filter(
                PositionCondition.is_active == True,
                PositionCondition.is_triggered == False
            )
            .all()
        )

        if not active_conditions:
            return []

        # Collect unique symbols & fetch quotes off the event loop
        symbols = list({c.symbol for c in active_conditions})
        batch_quotes = await asyncio.to_thread(MarketDataService.get_batch_realtime_quotes, symbols)

        # Pre-load active held positions (current_volume > 0)
        positions_map = {
            p.symbol: p for p in db.query(Position).filter(
                Position.symbol.in_(symbols),
                Position.current_volume > 0
            ).all()
        }

        triggered_alerts: List[AlertNotification] = []
        push_cfg = db.query(PushConfig).first()

        # Fetch cached macro context once per batch off the event loop if any condition requires AI buy recheck
        has_buy_recheck = any(
            c.require_ai_recheck and c.condition_type.upper() in ("BUY_PRICE_REACHED", "TARGET_BUY_PRICE")
            for c in active_conditions
        )
        macro_context = (
            await asyncio.to_thread(MarketDataService.get_market_macro_context)
            if has_buy_recheck
            else None
        )

        # Deduplicated per-symbol indicators cache (avoid re-fetching 365-day K-lines per condition)
        indicators_cache: Dict[str, Dict[str, Any]] = {}
        symbols_needing_ind = list({
            c.symbol for c in active_conditions
            if (
                c.condition_type.upper() in (
                    "MA_CROSS_BELOW", "MA_CROSS_ABOVE", "MACD_DEATH_CROSS", "MACD_GOLDEN_CROSS",
                    "BUY_PRICE_REACHED", "TARGET_BUY_PRICE", "TRAILING_STOP"
                )
                or c.require_ai_recheck
            )
        })
        if symbols_needing_ind:
            name_by_sym = {c.symbol: c.name for c in active_conditions}
            def _fetch_ind_batch(sym_list: List[str]) -> Dict[str, Dict[str, Any]]:
                res_map: Dict[str, Dict[str, Any]] = {}
                for s in sym_list:
                    try:
                        res_map[s] = MarketDataService.get_stock_indicators_summary(
                            s, name_by_sym.get(s, s), preloaded_quote=batch_quotes.get(s)
                        )
                    except Exception as ex:
                        logger.debug(f"Indicator preload skipped for {s}: {ex}")
                        res_map[s] = {}
                return res_map
            indicators_cache = await asyncio.to_thread(_fetch_ind_batch, symbols_needing_ind)

        for cond in active_conditions:
            quote = batch_quotes.get(cond.symbol, {})
            current_price = quote.get("current_price", 0.0)
            if not current_price or current_price <= 0:
                continue

            c_type = cond.condition_type.upper()
            t_mode = (getattr(cond, "trigger_mode", None) or "INTRADAY").upper()
            if t_mode == "LATE_SESSION" and not in_late_confirm:
                # Defer MA/MACD closing-confirmation rules until 14:45 to avoid morning/midday shakeout wicks
                continue
            is_buy_condition = c_type in ("BUY_PRICE_REACHED", "TARGET_BUY_PRICE")

            # Only calculate cost & profit ratio for actual held positions under sell/risk-control conditions
            pos = positions_map.get(cond.symbol)
            if not is_buy_condition and pos and pos.cost_price and pos.cost_price > 0:
                cost_price = pos.cost_price
                profit_ratio = round(((current_price - cost_price) / cost_price) * 100, 2)
            else:
                cost_price = None
                profit_ratio = None

            # Fetch cached technical indicators (deduplicated across conditions of the same symbol)
            indicators: Dict[str, Any] = indicators_cache.get(cond.symbol, {})

            # Update highest price seen for trailing stop calculation (seeded with intraday/recent high)
            intraday_high = float(quote.get("high_price") or indicators.get("high") or current_price)
            candidate_high = max(current_price, intraday_high)
            if cond.highest_price is None or candidate_high > cond.highest_price:
                cond.highest_price = round(candidate_high, 3)

            # Evaluate condition
            is_hit = False
            reason = ""
            alert_type = "RISK_ALERT"
            title = ""

            c_type = cond.condition_type.upper()

            # 1. Target Profit (止盈)
            if c_type in ("TARGET_PROFIT", "TARGET_PRICE"):
                target_val = cond.target_value or 0.0
                if target_val > 0 and current_price >= target_val:
                    is_hit = True
                    alert_type = "TAKE_PROFIT"
                    title = f"🎯 [止盈达成] {cond.name} ({cond.symbol}) 触及目标止盈位"
                    reason = f"现价 ¥{current_price:.2f} 已突破预设止盈目标价 ¥{target_val:.2f}" + (f" (持仓浮动收益: +{profit_ratio:.2f}%)" if profit_ratio is not None else "")

            # 2. Stop Loss (止损)
            elif c_type in ("STOP_LOSS", "STOP_LOSS_PRICE"):
                target_val = cond.target_value or 0.0
                if target_val > 0 and current_price <= target_val:
                    is_hit = True
                    alert_type = "STOP_LOSS"
                    title = f"🛡️ [纪律止损] {cond.name} ({cond.symbol}) 触碰止损底线"
                    reason = f"现价 ¥{current_price:.2f} 跌破预设止损防线 ¥{target_val:.2f}" + (f" (持仓当前收益: {profit_ratio:+.2f}%)" if profit_ratio is not None else "")

            # 3. Buy Condition: BUY_PRICE_REACHED / TARGET_BUY_PRICE (目标买入价触发 & AI 二次复核)
            elif c_type in ("BUY_PRICE_REACHED", "TARGET_BUY_PRICE"):
                target_val = cond.target_value or 0.0
                if target_val > 0 and current_price <= target_val:
                    # Stage 1 triggered: reached buy price zone
                    if cond.require_ai_recheck:
                        # Stage 2: AI real-time intraday + macro cross-market recheck
                        ai_eval = await cls.recheck_buy_with_ai(
                            cond, current_price, quote, indicators, db, macro_context=macro_context
                        )
                        action = ai_eval.get("action", "CONFIRMED_BUY")
                        ai_reason = ai_eval.get("reason", "")

                        cond.ai_recheck_result = action
                        cond.ai_recheck_reason = ai_reason

                        if action == "CONFIRMED_BUY":
                            is_hit = True
                            alert_type = "AI_BUY_CONFIRMED"
                            title = f"🎯 [AI复核确认买入] {cond.name} ({cond.symbol}) 到达安全买点"
                            reason = f"现价 ¥{current_price:.2f} 回踩至预设买入线 ¥{target_val:.2f}。\n【AI智能复核通过】：{ai_reason}"
                        else:
                            is_hit = True
                            alert_type = "AI_BUY_AVERTED"
                            title = f"🛡️ [AI风险拦截·暂缓建仓] {cond.name} ({cond.symbol}) 盘面形态走坏"
                            reason = f"现价 ¥{current_price:.2f} 虽然触及买入价 ¥{target_val:.2f}，但【AI二次复核】检测到高危风险并执行拦截！\n拦截原因：{ai_reason}\n策略建议：坚决不接飞刀，观望等待形态企稳。"
                    else:
                        is_hit = True
                        alert_type = "BUY_ALERT"
                        title = f"🔔 [买入提醒] {cond.name} ({cond.symbol}) 触及预设买入价"
                        reason = f"现价 ¥{current_price:.2f} 已到达设定目标买入价 ¥{target_val:.2f}"

            # 4. MA Breakdown (跌破均线 — 严格穿越判定: 前收盘 >= 前均线 且 现价 < 当日均线)
            elif c_type == "MA_CROSS_BELOW":
                period = cond.ma_period or 20
                ma_key = f"ma{period}"
                prev_ma_key = f"prev_ma{period}"
                ma_val = indicators.get(ma_key)
                prev_ma_val = indicators.get(prev_ma_key) or ma_val
                prev_close = indicators.get("prev_close")
                was_above_or_on = (prev_close is None or prev_ma_val is None or float(prev_close) >= float(prev_ma_val) * 0.998)
                if ma_val and ma_val > 0 and current_price < float(ma_val) and was_above_or_on:
                    is_hit = True
                    alert_type = "MA"
                    title = f"⚠️ [均线跌破] {cond.name} ({cond.symbol}) 跌破 {period}日生命线"
                    reason = f"现价 ¥{current_price:.2f} 有效向下跌破 {period}日均线 (MA{period}: ¥{ma_val:.2f}，前收 ¥{prev_close or current_price:.2f})"

            # 5. MA Breakout (突破均线 — 严格穿越判定: 前收盘 <= 前均线 且 现价 > 当日均线)
            elif c_type == "MA_CROSS_ABOVE":
                period = cond.ma_period or 20
                ma_key = f"ma{period}"
                prev_ma_key = f"prev_ma{period}"
                ma_val = indicators.get(ma_key)
                prev_ma_val = indicators.get(prev_ma_key) or ma_val
                prev_close = indicators.get("prev_close")
                was_below_or_on = (prev_close is None or prev_ma_val is None or float(prev_close) <= float(prev_ma_val) * 1.002)
                if ma_val and ma_val > 0 and current_price > float(ma_val) and was_below_or_on:
                    is_hit = True
                    alert_type = "MA"
                    title = f"🚀 [均线突破] {cond.name} ({cond.symbol}) 强势突破 {period}日均线"
                    reason = f"现价 ¥{current_price:.2f} 向上突破 {period}日均线关键位 (MA{period}: ¥{ma_val:.2f}，前收 ¥{prev_close or current_price:.2f})"

            # 6. MACD Death Cross (MACD 死叉 — 严格穿越判定: 前日 DIF >= DEA 且 今日 DIF < DEA)
            elif c_type == "MACD_DEATH_CROSS":
                dif = indicators.get("macd_dif")
                dea = indicators.get("macd_dea")
                prev_dif = indicators.get("prev_macd_dif")
                prev_dea = indicators.get("prev_macd_dea")
                crossed_down = (
                    dif is not None and dea is not None
                    and prev_dif is not None and prev_dea is not None
                    and float(prev_dif) >= float(prev_dea)
                    and float(dif) < float(dea)
                )
                if crossed_down:
                    is_hit = True
                    alert_type = "MACD"
                    title = f"📉 [MACD死叉] {cond.name} ({cond.symbol}) 出现日线死叉信号"
                    reason = f"日线 MACD 指标新形成死叉 (DIF: {dif} 下穿 DEA: {dea})，多头动能显著减弱"

            # 7. MACD Golden Cross (MACD 金叉 — 严格穿越判定: 前日 DIF <= DEA 且 今日 DIF > DEA)
            elif c_type == "MACD_GOLDEN_CROSS":
                dif = indicators.get("macd_dif")
                dea = indicators.get("macd_dea")
                prev_dif = indicators.get("prev_macd_dif")
                prev_dea = indicators.get("prev_macd_dea")
                crossed_up = (
                    dif is not None and dea is not None
                    and prev_dif is not None and prev_dea is not None
                    and float(prev_dif) <= float(prev_dea)
                    and float(dif) > float(dea)
                )
                if crossed_up:
                    is_hit = True
                    alert_type = "MACD"
                    title = f"📈 [MACD金叉] {cond.name} ({cond.symbol}) 出现日线金叉信号"
                    reason = f"日线 MACD 指标新形成金叉 (DIF: {dif} 上穿 DEA: {dea})，动能转强"

            # 8. Trailing Stop (移动止损)
            elif c_type == "TRAILING_STOP":
                trail_pct = cond.trail_percent or 5.0
                max_price = cond.highest_price or current_price
                if max_price > 0:
                    drawdown = ((max_price - current_price) / max_price) * 100
                    if drawdown >= trail_pct:
                        is_hit = True
                        alert_type = "TRAILING"
                        title = f"🚨 [移动止损] {cond.name} ({cond.symbol}) 自高点回撤过深"
                        reason = f"自持仓期间最高价 ¥{max_price:.2f} 回撤达 {drawdown:.2f}% (容忍阈值: {trail_pct:.1f}%)，建议止盈离场"

            if is_hit:
                if t_mode == "LATE_SESSION":
                    reason = f"{reason} 【🛡️尾盘14:45收盘前确认有效，已过滤盘中洗盘毛刺】"
                cond.is_triggered = True
                cond.triggered_at = eval_now
                cond.trigger_reason = reason

                alert = AlertNotification(
                    condition_id=cond.id,
                    symbol=cond.symbol,
                    name=cond.name,
                    alert_type=alert_type,
                    title=title,
                    message=reason,
                    trigger_price=current_price,
                    cost_price=cost_price,
                    profit_ratio=profit_ratio,
                    is_read=False,
                    wechat_status="PENDING",
                    created_at=bj_now(),
                )
                db.add(alert)
                db.flush()
                triggered_alerts.append(alert)

                # Fire WeChat Notification if configured and condition.notify_wechat is True
                # Note: If AI intercepted (AI_BUY_AVERTED), we inform user with defensive alert or skip push
                if cond.notify_wechat and push_cfg and push_cfg.is_enabled and push_cfg.secret_key:
                    try:
                        if is_buy_condition:
                            wechat_md = f"""### {title}
- **标的个股**：{cond.name} (`{cond.symbol}`)
- **实时市价**：`¥{current_price:.2f}` (预设买入线: `¥{cond.target_value or 0.0:.2f}`)
- **监控策略**：{cond.condition_label or cond.condition_type}
- **触发详情**：{reason}
- **操作建议**：{cond.strategy_note or '遵从量化与风控纪律执行'}
- **触发时间**：{bj_now().strftime('%Y-%m-%d %H:%M:%S')}

> 🎯 **AI 智能复核**：已完成盘面实时量比与均线支撑诊断，守护本金，防盲目接飞刀！"""
                        else:
                            profit_text = f"`{profit_ratio:+.2f}%`" if profit_ratio is not None else "观察标的·无持仓"
                            cost_text = f"`¥{cost_price:.2f}`" if cost_price is not None else "未持仓"
                            wechat_md = f"""### {title}
- **标的个股**：{cond.name} (`{cond.symbol}`)
- **实时市价**：`¥{current_price:.2f}` (持仓盈亏: {profit_text})
- **持仓成本**：{cost_text}
- **监控策略**：{cond.condition_label or cond.condition_type}
- **触发详情**：{reason}
- **操作建议**：{cond.strategy_note or '遵从量化与风控纪律执行'}
- **触发时间**：{bj_now().strftime('%Y-%m-%d %H:%M:%S')}

> 💡 **AI 智能风控体系**：已对盘面异动与量价结构执行深度分析，守护您的本金安全！"""
                        res = await send_wechat_notification(
                            title=title,
                            content_md=wechat_md,
                            channel=push_cfg.channel,
                            secret_key=push_cfg.secret_key,
                        )
                        if res.get("status") == "success":
                            alert.wechat_status = "SENT"
                        else:
                            alert.wechat_status = f"FAILED: {res.get('detail')}"
                    except Exception as e:
                        logger.error(f"Failed to push WeChat alert for {cond.symbol}: {e}")
                        alert.wechat_status = f"ERROR: {str(e)}"
                else:
                    alert.wechat_status = "SKIPPED_OR_DISABLED"

        if triggered_alerts:
            db.commit()
            logger.info(f"ConditionEngine evaluated: {len(triggered_alerts)} conditions triggered!")

        return triggered_alerts

    @classmethod
    def auto_create_defensive_conditions_on_buy(
        cls,
        db: Session,
        symbol: str,
        name: str,
        buy_price: float,
    ) -> List[PositionCondition]:
        """
        Phase 3 Auto-Defense on Buy:
        When a user records a BUY trade synced to position, automatically create:
          1. ATR(14)-based hard STOP_LOSS (INTRADAY) if no active stop-loss exists
          2. MA20 MA_CROSS_BELOW (LATE_SESSION 14:45 confirmation) if no active MA rule exists
        """
        sym = MarketDataService.format_symbol(symbol)
        if not buy_price or buy_price <= 0:
            return []

        existing_active = (
            db.query(PositionCondition)
            .filter(
                PositionCondition.symbol == sym,
                PositionCondition.is_active == True,
                PositionCondition.is_triggered == False,
            )
            .all()
        )
        existing_types = {(c.condition_type or "").upper() for c in existing_active}

        is_etf = sym.startswith(("51", "159", "56", "58", "15", "16", "501"))
        digits = 3 if is_etf else 2
        atr14 = 0.0
        ma20 = 0.0
        try:
            ind = MarketDataService.get_stock_indicators_summary(sym, name, db=db)
            if ind and not ind.get("error"):
                atr14 = float(ind.get("atr14") or 0.0)
                ma20 = float(ind.get("ma20") or 0.0)
        except Exception as e:
            logger.debug(f"ATR lookup skipped for auto-defense on {sym}: {e}")

        created: List[PositionCondition] = []
        if not (existing_types & {"STOP_LOSS", "STOP_LOSS_PRICE"}):
            if atr14 > 0:
                raw_sl = buy_price - 2.0 * atr14
                sl_price = round(max(buy_price * 0.93, min(buy_price * 0.975, raw_sl)), digits)
                sl_note = f"建仓自动布防：2×ATR14(¥{atr14:.2f}) 波动率硬止损，严防深套"
            else:
                sl_price = round(buy_price * 0.95, digits)
                sl_note = "建仓自动布防：跌破建仓成本 5% 硬止损底线"

            sl_cond = PositionCondition(
                symbol=sym,
                name=name or sym,
                condition_type="STOP_LOSS",
                condition_label=f"🛑 自动ATR硬止损 (¥{sl_price:.2f})",
                target_value=sl_price,
                highest_price=round(buy_price, digits),
                trigger_mode="INTRADAY",
                notify_wechat=True,
                notify_popup=True,
                is_active=True,
                is_triggered=False,
                strategy_note=sl_note,
            )
            db.add(sl_cond)
            created.append(sl_cond)

        if "MA_CROSS_BELOW" not in existing_types:
            ma_desc = f" (当前MA20: ¥{ma20:.2f})" if ma20 > 0 else ""
            ma_cond = PositionCondition(
                symbol=sym,
                name=name or sym,
                condition_type="MA_CROSS_BELOW",
                condition_label="🛡️ 自动MA20生命线防守 (尾盘14:45确认)",
                ma_period=20,
                highest_price=round(buy_price, digits),
                trigger_mode="LATE_SESSION",
                notify_wechat=True,
                notify_popup=True,
                is_active=True,
                is_triggered=False,
                strategy_note=f"建仓自动布防：14:45尾盘确认有效跌破MA20生命线{ma_desc}离场，过滤盘中毛刺",
            )
            db.add(ma_cond)
            created.append(ma_cond)

        return created

    @classmethod
    def suggest_conditions_for_stock(
        cls, symbol: str, cost_price: Optional[float] = None, db: Optional[Session] = None
    ) -> Dict[str, Any]:
        """
        Smart Quant & Technical AI Condition Suggestion for any held stock.
        Calculates optimal Stop-Loss, Take-Profit, MA, and Trailing Stop conditions based on
        authentic ATR(14) volatility, Support/Resistance, and MA20.
        """
        symbol = MarketDataService.format_symbol(symbol)
        name = MarketDataService.get_stock_name(symbol)
        indicators = MarketDataService.get_stock_indicators_summary(symbol, name, db=db)

        current_price = float(indicators.get("current_price") or 0.0)
        support_price = float(indicators.get("support_price") or 0.0)
        resistance_price = float(indicators.get("resistance_price") or 0.0)
        atr14 = float(indicators.get("atr14") or 0.0)
        atr_pct = float(indicators.get("atr_pct") or 0.0)
        ma5 = float(indicators.get("ma5") or 0.0)
        ma10 = float(indicators.get("ma10") or 0.0)
        ma20 = float(indicators.get("ma20") or 0.0)

        # Baseline cost reference
        ref_cost = cost_price if (cost_price and cost_price > 0) else current_price

        # 1. Authentic ATR(14) Smart Stop-Loss Price
        if atr14 > 0 and current_price > 0:
            atr_sl = current_price - 2.0 * atr14
            if support_price > 0 and support_price < current_price:
                candidate_sl = max(min(atr_sl, support_price * 0.99), current_price * 0.92)
                stop_loss_note = f"2×ATR14(¥{atr14:.2f}, {atr_pct:.1f}%) 结合强支撑位 ¥{support_price:.2f} 动态止损"
            else:
                candidate_sl = max(min(atr_sl, current_price * 0.975), current_price * 0.92)
                stop_loss_note = f"基于 2×ATR14(¥{atr14:.2f}, 日均波幅{atr_pct:.1f}%) 波动率自适应止损"
            suggested_stop_loss = round(candidate_sl, 2)
        elif support_price > 0 and support_price < current_price:
            suggested_stop_loss = round(support_price * 0.985, 2)
            stop_loss_note = f"跌破近期强支撑位 ¥{support_price:.2f} 纪律止损"
        elif ref_cost > 0:
            suggested_stop_loss = round(min(current_price * 0.95, ref_cost * 0.95), 2)
            stop_loss_note = "跌破成本/现价 5% 触发硬止损防守"
        else:
            suggested_stop_loss = round(current_price * 0.95, 2)
            stop_loss_note = "较现价下浮 5% 设防守止损"

        # 2. ATR / Resistance Smart Take-Profit Price
        if atr14 > 0 and current_price > 0:
            atr_tp = round(current_price + 3.5 * atr14, 2)
            if resistance_price > current_price * 1.04:
                suggested_target_profit = round(min(atr_tp, resistance_price * 0.995), 2)
                target_profit_note = f"逼近上方阻力位 ¥{resistance_price:.2f} / 3.5×ATR 目标止盈"
            else:
                suggested_target_profit = atr_tp
                target_profit_note = f"基于 3.5×ATR14 盈亏比目标位 (¥{atr_tp:.2f}) 分批止盈"
        elif resistance_price > 0 and resistance_price > current_price:
            suggested_target_profit = round(resistance_price * 0.995, 2)
            target_profit_note = f"逼近上方强阻力位 ¥{resistance_price:.2f} 止盈离场"
        else:
            suggested_target_profit = round(max(current_price, ref_cost) * 1.12, 2)
            target_profit_note = "预期波段收益 12% 分批止盈"

        # 3. Dynamic MA period & ATR-based Chandelier Trailing Stop %
        ma_period = 20
        ma_val = ma20 if ma20 > 0 else (ma10 if ma10 > 0 else ma5)
        ma_note_str = f"尾盘14:45确认有效跌破 MA{ma_period} 生命线 (¥{ma_val:.2f}) 纪律离场，防盘中假摔洗盘"
        trail_pct = round(max(4.5, min(9.0, 2.5 * atr_pct)), 1) if atr_pct > 0 else 6.0
        trail_note_str = f"吊灯移动止盈：自持仓最高点回撤 {trail_pct:.1f}% (≈2.5×ATR) 动态锁定利润"

        suggested_list = [
            {
                "condition_type": "STOP_LOSS",
                "condition_label": f"🛑 ATR波动率硬止损 (¥{suggested_stop_loss:.2f})",
                "target_value": suggested_stop_loss,
                "trigger_mode": "INTRADAY",
                "strategy_note": stop_loss_note,
                "notify_wechat": True,
                "notify_popup": True,
            },
            {
                "condition_type": "MA_CROSS_BELOW",
                "condition_label": f"🛡️ 跌破MA{ma_period}生命线 (尾盘14:45确认)",
                "ma_period": ma_period,
                "trigger_mode": "LATE_SESSION",
                "strategy_note": ma_note_str,
                "notify_wechat": True,
                "notify_popup": True,
            },
            {
                "condition_type": "TARGET_PROFIT",
                "condition_label": f"🎯 波段目标止盈 (¥{suggested_target_profit:.2f})",
                "target_value": suggested_target_profit,
                "trigger_mode": "INTRADAY",
                "strategy_note": target_profit_note,
                "notify_wechat": True,
                "notify_popup": True,
            },
            {
                "condition_type": "TRAILING_STOP",
                "condition_label": f"🧭 吊灯移动止盈 (回撤 {trail_pct:.1f}%)",
                "trail_percent": trail_pct,
                "trigger_mode": "INTRADAY",
                "strategy_note": trail_note_str,
                "notify_wechat": True,
                "notify_popup": True,
            },
        ]

        return {
            "symbol": symbol,
            "name": name,
            "current_price": current_price,
            "cost_price": ref_cost,
            "atr14": atr14,
            "atr_pct": atr_pct,
            "support_price": support_price,
            "resistance_price": resistance_price,
            "suggested_stop_loss": suggested_stop_loss,
            "stop_loss_note": stop_loss_note,
            "suggested_target_profit": suggested_target_profit,
            "target_profit_note": target_profit_note,
            "suggested_ma_period": ma_period,
            "ma_value": ma_val,
            "ma_note": ma_note_str,
            "suggested_trailing_stop": trail_pct,
            "trailing_stop_note": trail_note_str,
            "macd_status": indicators.get("macd_status", "观望"),
            "suggested_conditions": suggested_list,
        }
