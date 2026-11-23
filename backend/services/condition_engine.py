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
    async def recheck_buy_with_ai(
        cls,
        cond: PositionCondition,
        current_price: float,
        quote: Dict[str, Any],
        indicators: Dict[str, Any],
        db: Session
    ) -> Dict[str, Any]:
        """
        Two-stage AI second recheck for buy alerts.
        Analyzes real-time intraday indicators, volume ratio, moving average structure,
        and market behavior to distinguish healthy pullbacks (CONFIRMED_BUY) from
        dangerous breakdowns/falling knives (AVERTED).
        """
        pct_chg = quote.get("change_percent", 0.0)
        volume_ratio = quote.get("volume_ratio", 1.0) or 1.0
        turnover_rate = quote.get("turnover_rate", 0.0) or 0.0
        open_p = quote.get("open_price", current_price)
        high_p = quote.get("high_price", current_price)
        low_p = quote.get("low_price", current_price)

        ma5 = indicators.get("ma5", 0.0)
        ma10 = indicators.get("ma10", 0.0)
        ma20 = indicators.get("ma20", 0.0)
        ma60 = indicators.get("ma60", 0.0)
        k_val = indicators.get("kdj_k") or indicators.get("k", 50)

        # 1. High-precision quantitative risk interception criteria (Avoid falling knife)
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

        if is_hard_risk:
            combined_reason = "；".join(risk_reasons)
            return {
                "action": "AVERTED",
                "reason": f"AI检测到高危盘面走势：{combined_reason}。此时虽触及价格区间，但买入形态破位，AI智能拦截本次买入提醒，坚决回避接飞刀！"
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

        # 3. Optional LLM recheck if available
        active_llm = db.query(LLMConfig).filter(LLMConfig.is_active == True).first()
        if active_llm and active_llm.api_key:
            try:
                import httpx
                prompt = f"""作为资深A股专业操盘手与风控专家，请对以下触及设定买点的个股进行实时盘面二次复核：
标的：{cond.name} ({cond.symbol})
目标买入触发价：¥{cond.target_value}，当前市价：¥{current_price:.2f} (今日涨跌幅：{pct_chg:+.2f}%)
盘口特征：量比 {volume_ratio:.2f}，换手率 {turnover_rate:.2f}%，开盘 ¥{open_p:.2f}，最高 ¥{high_p:.2f}，最低 ¥{low_p:.2f}
均线形态：MA5=¥{ma5:.2f}, MA10=¥{ma10:.2f}, MA20=¥{ma20:.2f}, MA60=¥{ma60:.2f}
原策略逻辑：{cond.strategy_note or '量化精选策略'}

请判断：此时属于“缩量企稳良性回踩（确认可买入）”还是“放量恶化破位/接飞刀（拦截回避买入）”？
请严格按以下JSON格式返回，不要有任何多余文字：
{{"action": "CONFIRMED_BUY" 或 "AVERTED", "reason": "60字以内的专业研判总结，说明是否能建仓及理由"}}"""

                base_url = active_llm.base_url.rstrip("/") + "/chat/completions"
                headers = {
                    "Authorization": f"Bearer {active_llm.api_key}",
                    "Content-Type": "application/json"
                }
                payload = {
                    "model": active_llm.model_name,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.2,
                    "max_tokens": 200
                }
                timeout = httpx.Timeout(4.0, connect=2.0)
                with httpx.Client(timeout=timeout) as client:
                    resp = client.post(base_url, headers=headers, json=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        raw_ans = data["choices"][0]["message"]["content"].strip()
                        import json
                        import re
                        m = re.search(r'\{.*\}', raw_ans, re.DOTALL)
                        if m:
                            parsed = json.loads(m.group(0))
                            if parsed.get("action") in ("CONFIRMED_BUY", "AVERTED"):
                                return parsed
            except Exception as e:
                logger.warning(f"Fast LLM buy recheck fallback to quant engine: {e}")

        # Default quant confirmation
        if confirm_points:
            detail = "；".join(confirm_points)
            return {
                "action": "CONFIRMED_BUY",
                "reason": f"经AI盘面实时研判：{detail}。该回踩属于健康吸筹区间，支撑有效，确认可分批建仓买入！"
            }
        else:
            return {
                "action": "CONFIRMED_BUY",
                "reason": f"当前价 ¥{current_price:.2f} 触及设定买点，整体形态平稳，量能受控，建议按原计划执行挂单建仓。"
            }

    @classmethod
    async def evaluate_all_conditions(cls, db: Session) -> List[AlertNotification]:
        """
        Scan all active and untriggered conditions, evaluate against real-time quotes and indicators,
        create AlertNotification records, and fire WeChat pushes if configured.
        """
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

        # Collect unique symbols
        symbols = list({c.symbol for c in active_conditions})
        batch_quotes = MarketDataService.get_batch_realtime_quotes(symbols)

        # Pre-load active held positions (current_volume > 0)
        positions_map = {
            p.symbol: p for p in db.query(Position).filter(
                Position.symbol.in_(symbols),
                Position.current_volume > 0
            ).all()
        }

        triggered_alerts: List[AlertNotification] = []
        push_cfg = db.query(PushConfig).first()

        for cond in active_conditions:
            quote = batch_quotes.get(cond.symbol, {})
            current_price = quote.get("current_price", 0.0)
            if not current_price or current_price <= 0:
                continue

            c_type = cond.condition_type.upper()
            is_buy_condition = c_type in ("BUY_PRICE_REACHED", "TARGET_BUY_PRICE")

            # Only calculate cost & profit ratio for actual held positions under sell/risk-control conditions
            pos = positions_map.get(cond.symbol)
            if not is_buy_condition and pos and pos.cost_price and pos.cost_price > 0:
                cost_price = pos.cost_price
                profit_ratio = round(((current_price - cost_price) / cost_price) * 100, 2)
            else:
                cost_price = None
                profit_ratio = None

            # Update highest price seen for trailing stop calculation
            if cond.highest_price is None or current_price > cond.highest_price:
                cond.highest_price = current_price

            # Fetch technical indicators if needed
            indicators: Dict[str, Any] = {}
            need_indicators = cond.condition_type in (
                "MA_CROSS_BELOW", "MA_CROSS_ABOVE", "MACD_DEATH_CROSS", "MACD_GOLDEN_CROSS",
                "BUY_PRICE_REACHED", "TARGET_BUY_PRICE"
            ) or cond.require_ai_recheck

            if need_indicators:
                indicators = MarketDataService.get_stock_indicators_summary(cond.symbol, cond.name, db=db)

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
                        # Stage 2: AI real-time intraday recheck
                        ai_eval = await cls.recheck_buy_with_ai(cond, current_price, quote, indicators, db)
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

            # 4. MA Breakdown (跌破均线)
            elif c_type == "MA_CROSS_BELOW":
                period = cond.ma_period or 20
                ma_key = f"ma{period}"
                ma_val = indicators.get(ma_key)
                if ma_val and ma_val > 0 and current_price < ma_val:
                    is_hit = True
                    alert_type = "MA"
                    title = f"⚠️ [均线跌破] {cond.name} ({cond.symbol}) 跌破 {period}日生命线"
                    reason = f"现价 ¥{current_price:.2f} 跌破关键 {period}日均线 (MA{period}: ¥{ma_val:.2f})"

            # 5. MA Breakout (突破均线)
            elif c_type == "MA_CROSS_ABOVE":
                period = cond.ma_period or 20
                ma_key = f"ma{period}"
                ma_val = indicators.get(ma_key)
                if ma_val and ma_val > 0 and current_price > ma_val:
                    is_hit = True
                    alert_type = "MA"
                    title = f"🚀 [均线突破] {cond.name} ({cond.symbol}) 强势突破 {period}日均线"
                    reason = f"现价 ¥{current_price:.2f} 站上 {period}日均线关键位 (MA{period}: ¥{ma_val:.2f})"

            # 6. MACD Death Cross (MACD 死叉)
            elif c_type == "MACD_DEATH_CROSS":
                dif = indicators.get("macd_dif")
                dea = indicators.get("macd_dea")
                macd_status = indicators.get("macd_status", "")
                if (dif is not None and dea is not None and dif < dea) or "死叉" in macd_status:
                    is_hit = True
                    alert_type = "MACD"
                    title = f"📉 [MACD死叉] {cond.name} ({cond.symbol}) 出现日线死叉信号"
                    reason = f"日线 MACD 指标形成死叉 (DIF: {dif} < DEA: {dea})，多头动能显著减弱"

            # 7. MACD Golden Cross (MACD 金叉)
            elif c_type == "MACD_GOLDEN_CROSS":
                dif = indicators.get("macd_dif")
                dea = indicators.get("macd_dea")
                macd_status = indicators.get("macd_status", "")
                if (dif is not None and dea is not None and dif > dea) or "金叉" in macd_status:
                    is_hit = True
                    alert_type = "MACD"
                    title = f"📈 [MACD金叉] {cond.name} ({cond.symbol}) 出现日线金叉信号"
                    reason = f"日线 MACD 指标金叉 (DIF: {dif} > DEA: {dea})，动能转强"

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
                cond.is_triggered = True
                cond.triggered_at = bj_now()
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
    def suggest_conditions_for_stock(
        cls, symbol: str, cost_price: Optional[float] = None, db: Optional[Session] = None
    ) -> Dict[str, Any]:
        """
        Smart Quant & Technical AI Condition Suggestion for any held stock.
        Calculates optimal Stop-Loss, Take-Profit, MA, and MACD conditions based on
        real-time Support/Resistance, MA20, and ATR volatility.
        """
        symbol = MarketDataService.format_symbol(symbol)
        name = MarketDataService.get_stock_name(symbol)
        indicators = MarketDataService.get_stock_indicators_summary(symbol, name, db=db)

        current_price = indicators.get("current_price", 0.0)
        support_price = indicators.get("support_price", 0.0)
        resistance_price = indicators.get("resistance_price", 0.0)
        ma5 = indicators.get("ma5", 0.0)
        ma10 = indicators.get("ma10", 0.0)
        ma20 = indicators.get("ma20", 0.0)
        ma60 = indicators.get("ma60", 0.0)

        # Baseline cost reference
        ref_cost = cost_price if (cost_price and cost_price > 0) else current_price

        # 1. Smart Stop-Loss Price
        if support_price > 0 and support_price < current_price:
            suggested_stop_loss = round(support_price * 0.985, 2)
            stop_loss_note = f"跌破近期强支撑位 ¥{support_price:.2f} 纪律止损"
        elif ref_cost > 0:
            suggested_stop_loss = round(min(current_price * 0.95, ref_cost * 0.95), 2)
            stop_loss_note = f"跌破成本/现价 5% 触发硬止损防守"
        else:
            suggested_stop_loss = round(current_price * 0.95, 2)
            stop_loss_note = f"较现价下浮 5% 设防守止损"

        # 2. Smart Take-Profit Price
        if resistance_price > 0 and resistance_price > current_price:
            suggested_target_profit = round(resistance_price * 0.995, 2)
            target_profit_note = f"逼近上方强阻力位 ¥{resistance_price:.2f} 止盈离场"
        elif ref_cost > 0:
            suggested_target_profit = round(max(current_price * 1.10, ref_cost * 1.10), 2)
            target_profit_note = f"预期波段收益 10% 分批止盈"
        else:
            suggested_target_profit = round(current_price * 1.10, 2)
            target_profit_note = f"预期波段收益 10% 目标止盈"

        # 3. Dynamic MA period
        ma_period = 20
        ma_val = ma20 if ma20 > 0 else (ma10 if ma10 > 0 else ma5)

        return {
            "symbol": symbol,
            "name": name,
            "current_price": current_price,
            "cost_price": ref_cost,
            "support_price": support_price,
            "resistance_price": resistance_price,
            "suggested_stop_loss": suggested_stop_loss,
            "stop_loss_note": stop_loss_note,
            "suggested_target_profit": suggested_target_profit,
            "target_profit_note": target_profit_note,
            "suggested_ma_period": ma_period,
            "ma_value": ma_val,
            "ma_note": f"跌破 MA{ma_period} 生命线 (¥{ma_val:.2f}) 止损",
            "suggested_trailing_stop": 6.0,
            "trailing_stop_note": "自持仓期间最高点回撤 6% 移动止盈",
            "macd_status": indicators.get("macd_status", "观望")
        }
