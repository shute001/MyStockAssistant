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
            "strategy_name": "VCP/欧奈尔枢轴突破战法",
            "tier": "⚡ 短线交易",
            "tier_code": "SHORT_TERM",
            "default_weight": 60,
            "description": "波动收缩后放量突破关键阻力位，启动即买点，严设止损防假突破",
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
    FUSE_COOLDOWN_DAYS: int = 7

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
    ) -> List[Dict[str, Any]]:
        """
        Extract recommended stocks with 2-tier precision:
        1. Primary: Parse structured ```screener_picks [ ... ] ``` JSON block emitted by LLM.
        2. Fallback: Strictly match ONLY explicit recommendation header lines (🎯 / 精选标的 / 推荐标的),
           NEVER matching arbitrary negative/comparison mentions in prose!
        """
        if not report_text or not candidate_items:
            return []

        cand_by_sym = {MarketDataService.format_symbol(c.get("symbol", "")): c for c in candidate_items if c.get("symbol")}
        cand_by_name = {str(c.get("name", "")).strip(): c for c in candidate_items if c.get("name")}
        picks: List[Dict[str, Any]] = []
        seen_syms = set()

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
                                return round(f, 2) if f > 0 else None
                            except Exception:
                                return None

                        sl_p = _safe_p(entry.get("stop_loss_price"))
                        tp_p = _safe_p(entry.get("target_price"))
                        if not sl_p or sl_p >= rec_price:
                            sl_ratio = 0.04 if scope_tag == "SHORT_TERM" else (0.06 if scope_tag == "MID_TERM" else 0.08)
                            sl_p = round(rec_price * (1.0 - sl_ratio), 2)
                        if not tp_p or tp_p <= rec_price:
                            tp_ratio = 0.08 if scope_tag == "SHORT_TERM" else (0.18 if scope_tag == "MID_TERM" else 0.25)
                            tp_p = round(rec_price * (1.0 + tp_ratio), 2)

                        buy_range = str(entry.get("buy_range") or "").strip() or (
                            f"¥{round(rec_price * 0.99, 2)} ~ ¥{round(rec_price * 1.01, 2)}"
                        )
                        seen_syms.add(sym)
                        picks.append({
                            "symbol": sym,
                            "name": cand.get("name") or entry.get("name") or sym,
                            "tier_category": tier_cat,
                            "scope_tag": scope_tag,
                            "strategy_id": s_norm["strategy_id"],
                            "core_thesis": f"[{s_norm['strategy_id']}] {raw_thesis or s_norm['strategy_name']}",
                            "recommend_price": rec_price,
                            "buy_range": buy_range[:50],
                            "stop_loss_price": sl_p,
                            "target_price": tp_p,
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
            sl_p = None
            sl_match = re.search(r"(?:止损|硬止损|防守)[位价\s：:]*¥?\s*([0-9]+\.?[0-9]*)", snippet)
            if sl_match:
                try:
                    val = float(sl_match.group(1))
                    if 0 < val < rec_price:
                        sl_p = round(val, 2)
                except Exception:
                    pass
            if not sl_p:
                sl_ratio = 0.04 if scope_tag == "SHORT_TERM" else (0.06 if scope_tag == "MID_TERM" else 0.08)
                sl_p = round(rec_price * (1.0 - sl_ratio), 2)

            tp_p = None
            tp_match = re.search(r"(?:止盈|目标|预期)[位价\s：:]*¥?\s*([0-9]+\.?[0-9]*)", snippet)
            if tp_match:
                try:
                    val = float(tp_match.group(1))
                    if val > rec_price:
                        tp_p = round(val, 2)
                except Exception:
                    pass
            if not tp_p:
                tp_ratio = 0.08 if scope_tag == "SHORT_TERM" else (0.18 if scope_tag == "MID_TERM" else 0.25)
                tp_p = round(rec_price * (1.0 + tp_ratio), 2)

            th_match = re.search(r"战法[：:\s]*【?([^】\n\r]+)】?", snippet)
            raw_thesis = th_match.group(1).strip() if th_match else f"{tier_cat}精选建仓标的"
            s_norm = cls.normalize_strategy_name(raw_thesis, tier_cat)

            seen_syms.add(sym)
            picks.append({
                "symbol": sym,
                "name": matched_cand.get("name") or sym,
                "tier_category": tier_cat,
                "scope_tag": scope_tag,
                "strategy_id": s_norm["strategy_id"],
                "core_thesis": f"[{s_norm['strategy_id']}] {raw_thesis}",
                "recommend_price": rec_price,
                "buy_range": f"¥{round(rec_price * 0.99, 2)} ~ ¥{round(rec_price * 1.01, 2)}",
                "stop_loss_price": sl_p,
                "target_price": tp_p,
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
    ) -> List[Dict[str, Any]]:
        """Persist structured recommendations into ScreenerRecommendationRecord."""
        picks = cls.extract_structured_picks(report_text, candidate_items, scope=scope)
        if not picks:
            return []

        today_str = MarketDataService.get_latest_trading_date()
        created_records = []

        for p in picks:
            sym = p["symbol"]
            name = p["name"]
            rec_price = p["recommend_price"]
            stop_loss = p["stop_loss_price"]
            target_p = p["target_price"]
            tier_cat = p["tier_category"]
            scope_tag = p["scope_tag"]
            thesis = p["core_thesis"]
            cand = p["candidate"]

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
                existing.target_profit_pct = round(((target_p - rec_price) / rec_price) * 100, 1)
                existing.core_thesis = thesis
                existing.tier_category = tier_cat
                existing.scope = scope_tag
                existing.indicators_snapshot = ind_json
                existing.report_id = report_id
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
                    target_profit_pct=round(((target_p - rec_price) / rec_price) * 100, 1),
                    core_thesis=thesis,
                    indicators_snapshot=ind_json,
                    status="TRACKING",
                    latest_price=rec_price,
                    current_profit_pct=0.0,
                    max_profit_pct=0.0,
                    max_loss_pct=0.0,
                    last_evaluated_at=bj_now(),
                )
                db.add(rec_obj)

            created_records.append(
                {
                    "symbol": sym,
                    "name": name,
                    "tier": tier_cat,
                    "strategy_id": p["strategy_id"],
                    "recommend_price": rec_price,
                    "stop_loss_price": stop_loss,
                    "target_price": target_p,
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

        if any(k in t for k in ["网格", "etf", "宽基", "定投"]):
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

        # Only active TRACKING records need live quote & K-line replay
        tracking_recs = [r for r in records if r.status == "TRACKING" or r.status is None]
        if not tracking_recs:
            return records

        tracking_syms = list({r.symbol for r in tracking_recs})
        quotes_map = MarketDataService.get_batch_realtime_quotes(tracking_syms)
        kline_cache: Dict[str, Any] = {}

        for rec in tracking_recs:
            rec_p = float(rec.recommend_price or 0.0)
            if rec_p <= 0:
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
                # T+1 rule: shares bought on recommend_date can only exit from the next trading bar onward
                post_df = df[df["date"] > str(rec.recommend_date)].sort_values("date").reset_index(drop=True)
                replay_bars = post_df.iloc[:max_bars]

                for _, bar in replay_bars.iterrows():
                    b_open = float(bar.get("open") or bar["close"])
                    b_high = float(bar.get("high") or bar["close"])
                    b_low = float(bar.get("low") or bar["close"])
                    b_close = float(bar["close"])

                    bar_gain = round(((b_high - rec_p) / rec_p) * 100.0, 2)
                    bar_loss = round(((b_low - rec_p) / rec_p) * 100.0, 2)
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
                        rec.current_profit_pct = round(((exit_p - rec_p) / rec_p) * 100.0, 2)
                        settled = True
                        break
                    elif hit_sl and sl_p is not None:
                        exit_p = min(b_open, sl_p) if b_open > 0 else sl_p
                        rec.status = "HIT_STOP_LOSS"
                        rec.latest_price = round(exit_p, 2)
                        rec.current_profit_pct = round(((exit_p - rec_p) / rec_p) * 100.0, 2)
                        settled = True
                        break
                    elif hit_tp and tp_p is not None:
                        exit_p = max(b_open, tp_p) if b_open > 0 else tp_p
                        rec.status = "HIT_TARGET"
                        rec.latest_price = round(exit_p, 2)
                        rec.current_profit_pct = round(((exit_p - rec_p) / rec_p) * 100.0, 2)
                        settled = True
                        break

                # Horizon expiry check: if max holding bars elapsed without hitting SL/TP, settle & close
                if not settled and len(post_df) >= max_bars and not replay_bars.empty:
                    last_bar_close = float(replay_bars.iloc[-1]["close"])
                    rec.status = "CLOSED"
                    rec.latest_price = round(last_bar_close, 2)
                    rec.current_profit_pct = round(((last_bar_close - rec_p) / rec_p) * 100.0, 2)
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
        win_records = [
            r for r in filtered_records if (r.status == "HIT_TARGET" or (r.status != "HIT_STOP_LOSS" and r.current_profit_pct > 0))
        ]
        loss_records = [
            r for r in filtered_records if (r.status == "HIT_STOP_LOSS" or (r.status != "HIT_TARGET" and r.current_profit_pct < 0))
        ]
        hit_target = [r for r in filtered_records if r.status == "HIT_TARGET"]
        hit_sl = [r for r in filtered_records if r.status == "HIT_STOP_LOSS"]
        closed_recs = [r for r in filtered_records if r.status == "CLOSED"]
        tracking = [r for r in filtered_records if r.status == "TRACKING"]

        win_rate = round((len(win_records) / total) * 100, 1) if total > 0 else 0.0
        avg_profit = round(sum(r.current_profit_pct for r in filtered_records) / total, 2) if total > 0 else 0.0
        avg_max_gain = round(sum(r.max_profit_pct for r in filtered_records) / total, 2) if total > 0 else 0.0
        avg_max_loss = round(sum(r.max_loss_pct for r in filtered_records) / total, 2) if total > 0 else 0.0

        by_tier: Dict[str, Dict[str, Any]] = {}
        for r in filtered_records:
            cat = r.tier_category or "其他"
            if cat not in by_tier:
                by_tier[cat] = {"total": 0, "win": 0, "loss": 0, "avg_profit": 0.0, "profits": []}
            by_tier[cat]["total"] += 1
            if r.status == "HIT_TARGET" or (r.status != "HIT_STOP_LOSS" and r.current_profit_pct > 0):
                by_tier[cat]["win"] += 1
            else:
                by_tier[cat]["loss"] += 1
            by_tier[cat]["profits"].append(r.current_profit_pct)

        for cat, d in by_tier.items():
            t_count = d["total"]
            d["win_rate"] = round((d["win"] / t_count) * 100, 1) if t_count > 0 else 0.0
            d["avg_profit"] = round(sum(d["profits"]) / t_count, 2) if t_count > 0 else 0.0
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
            is_win = r.status == "HIT_TARGET" or (r.status != "HIT_STOP_LOSS" and r.current_profit_pct > 0)
            if is_win:
                item["win"] += 1
                item["win_profits"].append(max(0.01, r.current_profit_pct))
            else:
                item["loss"] += 1
                item["loss_profits"].append(abs(r.current_profit_pct))
            if r.status == "HIT_TARGET":
                item["hit_target_count"] += 1
            elif r.status == "HIT_STOP_LOSS":
                item["hit_stop_loss_count"] += 1
            item["profits"].append(r.current_profit_pct)
            item["max_gains"].append(r.max_profit_pct)
            item["max_losses"].append(r.max_loss_pct)

        by_strategy = []
        for s_id, d in strat_map.items():
            s_total = d["total"]
            s_win = d["win"]
            s_win_rate = round((s_win / s_total) * 100, 1) if s_total > 0 else 0.0
            s_avg_profit = round(sum(d["profits"]) / s_total, 2) if s_total > 0 else 0.0
            s_avg_gain = round(sum(d["max_gains"]) / s_total, 2) if s_total > 0 else 0.0
            s_avg_loss = round(sum(d["max_losses"]) / s_total, 2) if s_total > 0 else 0.0

            avg_win_val = (sum(d["win_profits"]) / len(d["win_profits"])) if d["win_profits"] else 0.0
            avg_loss_val = (sum(d["loss_profits"]) / len(d["loss_profits"])) if d["loss_profits"] else 0.0
            p_l_ratio = round(avg_win_val / avg_loss_val, 2) if avg_loss_val > 0.01 else (2.0 if avg_win_val > 0 else 0.0)

            if s_total < cls.MIN_SAMPLES_FOR_FUSE:
                advice_tag = "WATCH"
                advice_label = f"🟡 样本积累中 ({s_total}/{cls.MIN_SAMPLES_FOR_FUSE})"
                advice_reason = f"当前样本 {s_total} 只（未满 {cls.MIN_SAMPLES_FOR_FUSE} 只统计门槛），暂不触发硬熔断，保持观察。"
            elif s_win_rate >= 50.0 and s_avg_profit >= 0.0:
                advice_tag = "KEEP"
                advice_label = "🟢 建议保留与加权"
                advice_reason = f"实盘胜率 {s_win_rate}% 且期望收益为正，建议持续优先采纳。"
            elif s_win_rate >= 35.0 or s_avg_gain >= 2.5:
                advice_tag = "WATCH"
                advice_label = "🟡 观察调优/防守"
                advice_reason = f"平均冲高 +{s_avg_gain}%，建议收紧移动止盈并严格防守。"
            else:
                advice_tag = "PRUNE"
                advice_label = "🔴 建议降权熔断"
                advice_reason = f"满 {s_total} 只样本下胜率偏低({s_win_rate}%)且均收益 {s_avg_profit}%，触发7天冷却熔断。"

            by_strategy.append(
                {
                    "strategy_id": s_id,
                    "strategy_name": d["strategy_name"],
                    "tier": d["tier"],
                    "description": d["description"],
                    "total": s_total,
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
                    "core_thesis": r.core_thesis,
                }
            )

        return {
            "total_count": total,
            "win_count": len(win_records),
            "loss_count": len(loss_records),
            "win_rate": win_rate,
            "avg_profit_pct": avg_profit,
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
        total_samples = stats.get("total_count", 0)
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
            s_total = s["total"]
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

        # 2. Dynamic Quantitative Funnel Config Adaptation
        cfg = db.query(ScreenerStrategyConfig).filter(ScreenerStrategyConfig.config_key == "CURRENT_FUNNEL_CONFIG").first()
        if not cfg:
            cfg = ScreenerStrategyConfig(config_key="CURRENT_FUNNEL_CONFIG")
            db.add(cfg)
            db.flush()

        cfg.evolution_version += 1
        adaptation_notes = []

        if total_samples >= cls.MIN_SAMPLES_FOR_FUSE and overall_win_rate < 40.0:
            cfg.min_amount_wan = max(cfg.min_amount_wan, 3000.0)
            cfg.require_weekly_ma20 = True
            cfg.default_stop_loss_pct = -3.8
            adaptation_notes.append("实盘胜率偏低，成交额初筛门槛提升至 ¥3000万，严格锁定周MA20生命线，硬止损收紧至 -3.8%")
        elif total_samples >= cls.MIN_SAMPLES_FOR_FUSE and overall_win_rate >= 62.0:
            cfg.min_amount_wan = 2000.0
            cfg.default_stop_loss_pct = -4.5
            adaptation_notes.append("实盘胜率优秀，维持 ¥2000万 均衡流动性门槛与稳健止损")
        else:
            adaptation_notes.append(f"实盘跟踪胜率 {overall_win_rate}%（样本 {total_samples} 只），保持稳健初筛门槛 (成交额 ¥{int(cfg.min_amount_wan)}万)")

        cfg.last_evolution_summary = "；".join(adaptation_notes)
        cfg.updated_at = now_dt
        db.commit()

        return {
            "version": cfg.evolution_version,
            "overall_win_rate": overall_win_rate,
            "total_samples": total_samples,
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
