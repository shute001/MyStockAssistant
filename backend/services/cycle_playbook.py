"""
A-Share Historical Cycle Atlas & 6-Phase Gearing Engine (SH_MAIN / CHINEXT / STAR50).

Responsibilities:
- Seed & manage curated historical bull/bear inflection cases (2005–2025) + user/auto-archived cases.
- Verify nominal case points against real index K-line windows (3% tolerance).
- Compute real-time 3-board cycle states (percentile, MA250, momentum, volume state, 6-phase classification).
- Classify policy headlines via POLICY_GRADE_LEXICON and track post-policy T+1/T+5/T+20 market reactions.
- Match current board state + policy context to most similar historical analogs.
- Auto-archive confirmed new swing extremes (>=10% reversal, >=10 bars old, >=30d from existing cases).
- Produce conservative multi-sleeve gearing overlays & compact prompt blocks for AI consumers.
"""

import datetime
import json
import logging
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from sqlalchemy.orm import Session

from database import (
    HistoricalCycleCase,
    MacroPolicyEvent,
    PolicyReactionRecord,
    bj_now,
)
from services.market_data import MarketDataService

logger = logging.getLogger(__name__)

_DEFAULT_BOARD_META: Dict[str, Dict[str, str]] = {
    "SH_MAIN": {"index_symbol": "sh000001", "label": "上证综指"},
    "CHINEXT": {"index_symbol": "sz399006", "label": "创业板指"},
    "STAR50": {"index_symbol": "sh000688", "label": "科创50"},
}

_FALLBACK_POLICY_LEXICON: Dict[str, Dict[str, Any]] = {
    "互换便利": {"grade": "S", "direction": "EASING", "label": "央行互换便利(SFISF)"},
    "回购增持再贷款": {"grade": "S", "direction": "EASING", "label": "回购增持再贷款"},
    "四万亿": {"grade": "S", "direction": "EASING", "label": "四万亿财政刺激"},
    "下调印花税": {"grade": "S", "direction": "EASING", "label": "下调证券交易印花税"},
    "印花税减半": {"grade": "S", "direction": "EASING", "label": "证券交易印花税减半"},
    "上调印花税": {"grade": "S", "direction": "TIGHTENING", "label": "上调证券交易印花税"},
    "降准": {"grade": "S", "direction": "EASING", "label": "央行降准"},
    "降息": {"grade": "S", "direction": "EASING", "label": "央行降息"},
    "加息": {"grade": "S", "direction": "TIGHTENING", "label": "加息收紧"},
    "提准": {"grade": "S", "direction": "TIGHTENING", "label": "上调存款准备金率"},
    "查配资": {"grade": "S", "direction": "TIGHTENING", "label": "清理场外配资"},
    "清理场外配资": {"grade": "S", "direction": "TIGHTENING", "label": "清理场外配资"},
    "严查场外配资": {"grade": "S", "direction": "TIGHTENING", "label": "严查场外配资"},
    "熔断": {"grade": "S", "direction": "TIGHTENING", "label": "熔断机制冲击"},
    "汇金增持": {"grade": "S", "direction": "EASING", "label": "中央汇金增持稳市"},
    "中央汇金": {"grade": "S", "direction": "EASING", "label": "中央汇金入市"},
    "平准基金": {"grade": "S", "direction": "EASING", "label": "平准基金稳市预期"},
    "政治局会议": {"grade": "S", "direction": "EASING", "label": "政治局会议定调"},
    "新国九条": {"grade": "A", "direction": "EASING", "label": "资本市场新国九条"},
    "科八条": {"grade": "A", "direction": "EASING", "label": "科创板八条"},
    "并购六条": {"grade": "A", "direction": "EASING", "label": "并购重组六条"},
    "资管新规": {"grade": "A", "direction": "TIGHTENING", "label": "资管新规去杠杆"},
    "加征关税": {"grade": "A", "direction": "TIGHTENING", "label": "外部加征关税冲击"},
    "官媒降温": {"grade": "A", "direction": "TIGHTENING", "label": "官媒提示风险降温"},
    "大基金减持": {"grade": "B", "direction": "TIGHTENING", "label": "大基金减持"},
    "暂停转融通": {"grade": "A", "direction": "EASING", "label": "暂停转融通限制做空"},
    "险资入市": {"grade": "A", "direction": "EASING", "label": "中长期险资入市"},
}

_GRADE_RANK = {"S": 3, "A": 2, "B": 1}
_VAL_ORDER = {"LOW": 0, "MID": 1, "HIGH": 2, "EXTREME": 3}
_TURN_ORDER = {"ICE": 0, "NORMAL": 1, "HOT": 2, "EXTREME": 3}
_TREND_ORDER = {"DOWN": 0, "BASING": 1, "UP": 2, "PARABOLIC": 3}

_BOTTOM_INFLECTIONS = {
    "POLICY_BOTTOM",
    "MARKET_BOTTOM",
    "BEAR_CAPITULATION",
    "MID_CORRECTION",
}
_TOP_INFLECTIONS = {
    "BULL_TOP",
    "COOLING_SIGNAL",
}


def _load_case_library() -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, Dict[str, str]]]:
    """Lazily import cycle_case_library; gracefully degrade if not yet present."""
    try:
        from services import cycle_case_library as lib

        cases = getattr(lib, "HISTORICAL_CYCLE_CASES", []) or []
        lib_lex = getattr(lib, "POLICY_GRADE_LEXICON", None) or {}
        lexicon = dict(_FALLBACK_POLICY_LEXICON)
        lexicon.update(lib_lex)
        board_meta = getattr(lib, "BOARD_META", None) or _DEFAULT_BOARD_META
        return cases, lexicon, board_meta
    except Exception as e:
        logger.warning(f"cycle_case_library not available yet, using fallback metadata: {e}")
        return [], _FALLBACK_POLICY_LEXICON, _DEFAULT_BOARD_META


def _safe_json_loads(raw: Optional[str], default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _parse_date(date_str: Optional[str]) -> Optional[datetime.date]:
    if not date_str:
        return None
    try:
        return datetime.date.fromisoformat(str(date_str)[:10])
    except Exception:
        return None


def _normalize_kline_df(df: Optional[pd.DataFrame]) -> pd.DataFrame:
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if "date" not in out.columns:
        return pd.DataFrame()
    out["date"] = out["date"].astype(str).str.slice(0, 10)
    for col in ("open", "close", "high", "low", "volume", "amount"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    out = out.dropna(subset=["close"]).sort_values("date").reset_index(drop=True)
    return out


def _serialize_case_row(row: HistoricalCycleCase) -> Dict[str, Any]:
    payload = _safe_json_loads(row.payload_json, {})
    if not isinstance(payload, dict):
        payload = {}
    merged = dict(payload)
    merged.update(
        {
            "id": row.id,
            "case_key": row.case_key,
            "board": row.board,
            "index_symbol": row.index_symbol,
            "cycle_group": row.cycle_group or merged.get("cycle_group", ""),
            "inflection_type": row.inflection_type,
            "node_date": row.node_date,
            "window_start": row.window_start or merged.get("window_start") or row.node_date,
            "window_end": row.window_end or merged.get("window_end") or row.node_date,
            "point_level": row.point_level,
            "point_confidence": row.point_confidence or merged.get("point_confidence", "EXACT"),
            "title": row.title,
            "policy_grade": row.policy_grade or merged.get("policy_grade", "B"),
            "policy_direction": row.policy_direction or merged.get("policy_direction", "NEUTRAL"),
            "is_builtin": bool(row.is_builtin),
            "is_auto_archived": bool(row.is_auto_archived),
            "verified_status": row.verified_status or "UNVERIFIED",
            "verified_point": row.verified_point,
            "verified_note": row.verified_note or "",
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
    )
    # Ensure expected collection fields always exist for UI safety
    merged.setdefault("policy_events", [])
    merged.setdefault("catalysts", [])
    merged.setdefault("leading_sectors", [])
    merged.setdefault("lagging_sectors", [])
    merged.setdefault("market_state", {})
    merged.setdefault("board_divergence", "")
    merged.setdefault("subsequent_move", {})
    merged.setdefault("lessons", [])
    merged.setdefault("action_playbook", {})
    merged.setdefault("analog_features", {})
    merged.setdefault("source_note", "")
    return merged


def _serialize_reaction_row(row: PolicyReactionRecord) -> Dict[str, Any]:
    return {
        "id": row.id,
        "policy_event_id": row.policy_event_id,
        "title": row.title,
        "published_date": row.published_date,
        "policy_grade": row.policy_grade,
        "policy_direction": row.policy_direction,
        "board_reactions": _safe_json_loads(row.board_reactions_json, {}),
        "reaction_label": row.reaction_label or "待观察",
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


class CyclePlaybookEngine:
    """Core engine for A-share 3-board cycle positioning, historical analogs, policy reaction tracking & gearing."""

    PHASES: Dict[str, str] = {
        "ICE_BOTTOM": "❄️极度冰点磨底期",
        "POLICY_REVERSAL": "🔥政策底反转启动期",
        "MAIN_UPTREND": "📈趋势主升扩散期",
        "RANGE_ROTATION": "⚖️震荡结构轮动期",
        "OVERHEAT_COOLING": "⚠️高位过热/监管降温期",
        "RETREAT_DEFENSE": "🌧️退潮寻底防御期",
    }

    _CACHE_TTL_SECONDS: int = 600
    _board_states_cache: Optional[Dict[str, Dict[str, Any]]] = None
    _board_states_cache_ts: float = 0.0

    @classmethod
    def clear_cache(cls) -> None:
        cls._board_states_cache = None
        cls._board_states_cache_ts = 0.0

    # ------------------------------------------------------------------
    # 1. Case Library Seeding & CRUD
    # ------------------------------------------------------------------
    @classmethod
    def seed_builtin_cases(cls, db: Session) -> int:
        """Upsert built-in historical cases by case_key without overwriting user-edited non-builtin rows."""
        cases, _, board_meta = _load_case_library()
        if not cases:
            return 0

        existing_map = {
            row.case_key: row
            for row in db.query(HistoricalCycleCase).all()
        }
        affected = 0
        now = bj_now()

        for item in cases:
            case_key = str(item.get("case_key") or "").strip()
            if not case_key:
                continue
            board = str(item.get("board") or "SH_MAIN").strip().upper()
            index_symbol = str(
                item.get("index_symbol")
                or (board_meta.get(board) or {}).get("index_symbol")
                or "sh000001"
            )
            payload_str = json.dumps(item, ensure_ascii=False)
            point_val = item.get("point_level")
            try:
                point_float = float(point_val) if point_val is not None else None
            except (TypeError, ValueError):
                point_float = None

            existing = existing_map.get(case_key)
            if existing is not None:
                if not existing.is_builtin:
                    # Never overwrite user-edited / custom non-builtin rows
                    continue
                existing.board = board
                existing.index_symbol = index_symbol
                existing.cycle_group = str(item.get("cycle_group") or "")
                existing.inflection_type = str(item.get("inflection_type") or "MARKET_BOTTOM")
                existing.node_date = str(item.get("node_date") or "")
                existing.window_start = str(item.get("window_start") or existing.node_date)
                existing.window_end = str(item.get("window_end") or existing.node_date)
                existing.point_level = point_float
                existing.point_confidence = str(item.get("point_confidence") or "EXACT")
                existing.title = str(item.get("title") or case_key)
                existing.policy_grade = str(item.get("policy_grade") or "B")
                existing.policy_direction = str(item.get("policy_direction") or "NEUTRAL")
                existing.payload_json = payload_str
                existing.updated_at = now
                affected += 1
            else:
                row = HistoricalCycleCase(
                    case_key=case_key,
                    board=board,
                    index_symbol=index_symbol,
                    cycle_group=str(item.get("cycle_group") or ""),
                    inflection_type=str(item.get("inflection_type") or "MARKET_BOTTOM"),
                    node_date=str(item.get("node_date") or ""),
                    window_start=str(item.get("window_start") or item.get("node_date") or ""),
                    window_end=str(item.get("window_end") or item.get("node_date") or ""),
                    point_level=point_float,
                    point_confidence=str(item.get("point_confidence") or "EXACT"),
                    title=str(item.get("title") or case_key),
                    policy_grade=str(item.get("policy_grade") or "B"),
                    policy_direction=str(item.get("policy_direction") or "NEUTRAL"),
                    payload_json=payload_str,
                    is_builtin=True,
                    is_auto_archived=False,
                    verified_status="UNVERIFIED",
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
                existing_map[case_key] = row
                affected += 1

        db.commit()
        return affected

    @classmethod
    def _ensure_seeded(cls, db: Session) -> None:
        try:
            if db.query(HistoricalCycleCase).count() == 0:
                cls.seed_builtin_cases(db)
        except Exception as e:
            logger.warning(f"Auto-seed historical cycle cases skipped: {e}")

    @classmethod
    def list_cases(
        cls,
        db: Session,
        board: Optional[str] = None,
        inflection_type: Optional[str] = None,
        keyword: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        cls._ensure_seeded(db)
        q = db.query(HistoricalCycleCase)
        if board and board.upper() != "ALL":
            q = q.filter(HistoricalCycleCase.board == board.upper())
        if inflection_type and inflection_type.upper() != "ALL":
            q = q.filter(HistoricalCycleCase.inflection_type == inflection_type.upper())

        rows = q.order_by(HistoricalCycleCase.board.asc(), HistoricalCycleCase.node_date.asc()).all()
        kw = (keyword or "").strip().lower()
        results: List[Dict[str, Any]] = []
        for row in rows:
            if kw:
                haystack = " ".join(
                    [
                        row.case_key or "",
                        row.title or "",
                        row.cycle_group or "",
                        row.node_date or "",
                        row.payload_json or "",
                    ]
                ).lower()
                if kw not in haystack:
                    continue
            results.append(_serialize_case_row(row))
        return results

    @classmethod
    def upsert_user_case(
        cls,
        db: Session,
        payload: Dict[str, Any],
        case_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Create or update a user-curated historical case. User edits mark row non-builtin so seed won't overwrite."""
        _, _, board_meta = _load_case_library()
        data = dict(payload or {})
        now = bj_now()

        row: Optional[HistoricalCycleCase] = None
        if case_id is not None:
            row = db.query(HistoricalCycleCase).filter(HistoricalCycleCase.id == case_id).first()
            if row is None:
                raise ValueError(f"Case id={case_id} not found")
        elif data.get("case_key"):
            row = (
                db.query(HistoricalCycleCase)
                .filter(HistoricalCycleCase.case_key == str(data["case_key"]).strip())
                .first()
            )

        board = str(data.get("board") or (row.board if row else "SH_MAIN")).strip().upper()
        if board not in board_meta:
            board = "SH_MAIN"
        index_symbol = str(
            data.get("index_symbol")
            or (row.index_symbol if row else None)
            or board_meta[board]["index_symbol"]
        )
        node_date = str(data.get("node_date") or (row.node_date if row else bj_now().strftime("%Y-%m-%d"))).strip()[:10]
        title = str(data.get("title") or (row.title if row else "自定义历史拐点")).strip()
        inflection_type = str(data.get("inflection_type") or (row.inflection_type if row else "MARKET_BOTTOM")).strip().upper()
        policy_grade = str(data.get("policy_grade") or (row.policy_grade if row else "B")).strip().upper()
        policy_direction = str(data.get("policy_direction") or (row.policy_direction if row else "NEUTRAL")).strip().upper()
        cycle_group = str(data.get("cycle_group") or (row.cycle_group if row else f"{node_date[:4]} 自定义拐点")).strip()
        window_start = str(data.get("window_start") or (row.window_start if row else node_date)).strip()[:10]
        window_end = str(data.get("window_end") or (row.window_end if row else node_date)).strip()[:10]
        point_confidence = str(data.get("point_confidence") or (row.point_confidence if row else "APPROX")).strip().upper()

        point_raw = data.get("point_level", row.point_level if row else None)
        try:
            point_level = float(point_raw) if point_raw not in (None, "") else None
        except (TypeError, ValueError):
            point_level = None

        # Merge existing payload if updating
        existing_payload = _safe_json_loads(row.payload_json, {}) if row else {}
        merged_payload = dict(existing_payload)
        merged_payload.update(data)

        case_key = str(
            data.get("case_key")
            or (row.case_key if row else f"USER_{board}_{node_date.replace('-', '')}_{uuid.uuid4().hex[:6].upper()}")
        ).strip()

        # Normalize lessons if passed as string
        lessons = merged_payload.get("lessons", [])
        if isinstance(lessons, str):
            lessons = [line.strip() for line in lessons.splitlines() if line.strip()]
        merged_payload["lessons"] = lessons
        merged_payload.setdefault("policy_events", [])
        merged_payload.setdefault("catalysts", [])
        merged_payload.setdefault("leading_sectors", [])
        merged_payload.setdefault("lagging_sectors", [])
        merged_payload.setdefault(
            "market_state",
            {
                "valuation_pct_bucket": "MID",
                "turnover_state": "NORMAL",
                "trend_state": "BASING",
                "price_reaction": "",
            },
        )
        merged_payload.setdefault("board_divergence", "")
        merged_payload.setdefault(
            "subsequent_move",
            {"next_extreme_date": "", "next_extreme_point": None, "move_pct": None, "note": ""},
        )
        merged_payload.setdefault(
            "action_playbook",
            {"SHORT_TERM": "", "MID_TERM": "", "LONG_TERM": "", "ETF_DCA": ""},
        )
        ms = merged_payload.get("market_state") or {}
        merged_payload.setdefault(
            "analog_features",
            {
                "valuation_pct_bucket": ms.get("valuation_pct_bucket", "MID"),
                "turnover_state": ms.get("turnover_state", "NORMAL"),
                "trend_state": ms.get("trend_state", "BASING"),
                "policy_direction": policy_direction,
                "policy_grade": policy_grade,
            },
        )
        merged_payload.setdefault("source_note", "用户自定义补充")
        merged_payload.update(
            {
                "case_key": case_key,
                "board": board,
                "index_symbol": index_symbol,
                "cycle_group": cycle_group,
                "inflection_type": inflection_type,
                "node_date": node_date,
                "window_start": window_start,
                "window_end": window_end,
                "point_level": point_level,
                "point_confidence": point_confidence,
                "title": title,
                "policy_grade": policy_grade,
                "policy_direction": policy_direction,
            }
        )

        payload_str = json.dumps(merged_payload, ensure_ascii=False)

        if row is None:
            row = HistoricalCycleCase(
                case_key=case_key,
                board=board,
                index_symbol=index_symbol,
                cycle_group=cycle_group,
                inflection_type=inflection_type,
                node_date=node_date,
                window_start=window_start,
                window_end=window_end,
                point_level=point_level,
                point_confidence=point_confidence,
                title=title,
                policy_grade=policy_grade,
                policy_direction=policy_direction,
                payload_json=payload_str,
                is_builtin=False,
                is_auto_archived=False,
                verified_status="UNVERIFIED",
                created_at=now,
                updated_at=now,
            )
            db.add(row)
        else:
            row.case_key = case_key
            row.board = board
            row.index_symbol = index_symbol
            row.cycle_group = cycle_group
            row.inflection_type = inflection_type
            row.node_date = node_date
            row.window_start = window_start
            row.window_end = window_end
            row.point_level = point_level
            row.point_confidence = point_confidence
            row.title = title
            row.policy_grade = policy_grade
            row.policy_direction = policy_direction
            row.payload_json = payload_str
            row.is_builtin = False  # Protect user edits from future builtin re-seeding
            row.updated_at = now

        db.commit()
        db.refresh(row)
        return _serialize_case_row(row)

    @classmethod
    def delete_case(cls, db: Session, case_id: int) -> bool:
        """Delete a non-builtin case. Builtin rows cannot be deleted (returns False)."""
        row = db.query(HistoricalCycleCase).filter(HistoricalCycleCase.id == case_id).first()
        if row is None or row.is_builtin:
            return False
        db.delete(row)
        db.commit()
        return True

    # ------------------------------------------------------------------
    # 2. K-Line Verification (3% tolerance)
    # ------------------------------------------------------------------
    @classmethod
    def verify_cases_with_kline(cls, db: Session, board: Optional[str] = None) -> Dict[str, Any]:
        """Verify case point_level against index daily K-line extremes over window_start..window_end (3% tolerance)."""
        cls._ensure_seeded(db)
        q = db.query(HistoricalCycleCase)
        if board and board.upper() != "ALL":
            q = q.filter(HistoricalCycleCase.board == board.upper())
        rows = q.all()

        # Fetch K-lines once per unique index_symbol
        kline_cache: Dict[str, pd.DataFrame] = {}
        for sym in {r.index_symbol for r in rows if r.index_symbol}:
            try:
                raw_df = MarketDataService.get_index_kline(sym, days=6000)
                kline_cache[sym] = _normalize_kline_df(raw_df)
            except Exception as e:
                logger.warning(f"K-line fetch failed during verification for {sym}: {e}")
                kline_cache[sym] = pd.DataFrame()

        counts = {"total": len(rows), "verified": 0, "mismatch": 0, "no_data": 0}
        now = bj_now()

        for row in rows:
            df = kline_cache.get(row.index_symbol, pd.DataFrame())
            w_start = (row.window_start or row.node_date or "")[:10]
            w_end = (row.window_end or row.node_date or "")[:10]
            if df.empty or not w_start or not w_end:
                row.verified_status = "NO_DATA"
                row.verified_point = None
                row.verified_note = "离线或未获取到该指数历史K线数据"
                row.updated_at = now
                counts["no_data"] += 1
                continue

            sub = df[(df["date"] >= w_start) & (df["date"] <= w_end)]
            if sub.empty:
                row.verified_status = "NO_DATA"
                row.verified_point = None
                row.verified_note = f"K线未覆盖区间 {w_start}~{w_end}"
                row.updated_at = now
                counts["no_data"] += 1
                continue

            inf_type = (row.inflection_type or "").upper()
            if inf_type in _BOTTOM_INFLECTIONS:
                col = "low" if "low" in sub.columns and sub["low"].notna().any() else "close"
                idx = sub[col].idxmin()
                actual_val = float(sub.loc[idx, col])
                actual_date = str(sub.loc[idx, "date"])
                extreme_desc = "区间最低"
            elif inf_type in _TOP_INFLECTIONS:
                col = "high" if "high" in sub.columns and sub["high"].notna().any() else "close"
                idx = sub[col].idxmax()
                actual_val = float(sub.loc[idx, col])
                actual_date = str(sub.loc[idx, "date"])
                extreme_desc = "区间最高"
            else:
                # BULL_LAUNCH or other: match exact node_date close if present, else closest close to point_level
                exact_bar = sub[sub["date"] == row.node_date]
                if not exact_bar.empty:
                    actual_val = float(exact_bar.iloc[0]["close"])
                    actual_date = str(exact_bar.iloc[0]["date"])
                elif row.point_level and row.point_level > 0:
                    diffs = (sub["close"] - float(row.point_level)).abs()
                    idx = diffs.idxmin()
                    actual_val = float(sub.loc[idx, "close"])
                    actual_date = str(sub.loc[idx, "date"])
                else:
                    actual_val = float(sub.iloc[0]["close"])
                    actual_date = str(sub.iloc[0]["date"])
                extreme_desc = "节点收盘"

            row.verified_point = round(actual_val, 2)
            if row.point_level is None or row.point_level <= 0:
                row.verified_status = "VERIFIED"
                row.verified_note = f"{extreme_desc} {actual_val:.2f} ({actual_date})"
                counts["verified"] += 1
            else:
                diff_pct = abs(actual_val - float(row.point_level)) / float(row.point_level)
                if diff_pct <= 0.03:
                    row.verified_status = "VERIFIED"
                    row.verified_note = (
                        f"{extreme_desc} {actual_val:.2f} ({actual_date})，"
                        f"与标称 {row.point_level:.2f} 偏差 {diff_pct * 100:.2f}%"
                    )
                    counts["verified"] += 1
                else:
                    row.verified_status = "MISMATCH"
                    row.verified_note = (
                        f"{extreme_desc} {actual_val:.2f} ({actual_date})，"
                        f"与标称 {row.point_level:.2f} 偏差 {diff_pct * 100:.2f}% (>3%)"
                    )
                    counts["mismatch"] += 1
            row.updated_at = now

        db.commit()
        return counts

    # ------------------------------------------------------------------
    # 3. Policy Lexicon Classifier
    # ------------------------------------------------------------------
    @classmethod
    def classify_policy_grade(cls, title: str, content: str = "") -> Dict[str, Any]:
        """Classify policy headline/content using POLICY_GRADE_LEXICON -> {grade, direction, matched}."""
        _, lexicon, _ = _load_case_library()
        text = f"{title or ''} {content or ''}".strip()
        if not text:
            return {"grade": "B", "direction": "NEUTRAL", "matched": []}

        # Sort keys by length descending so specific phrases match cleanly alongside generic ones
        matched_entries: List[Dict[str, Any]] = []
        matched_labels: List[str] = []
        seen_labels = set()

        for kw in sorted(lexicon.keys(), key=len, reverse=True):
            if kw and kw in text:
                meta = lexicon[kw] or {}
                label = str(meta.get("label") or kw)
                if label not in seen_labels:
                    seen_labels.add(label)
                    matched_labels.append(label)
                matched_entries.append(
                    {
                        "grade": str(meta.get("grade") or "B").upper(),
                        "direction": str(meta.get("direction") or "NEUTRAL").upper(),
                        "label": label,
                    }
                )

        if not matched_entries:
            return {"grade": "B", "direction": "NEUTRAL", "matched": []}

        best_rank = max(_GRADE_RANK.get(e["grade"], 1) for e in matched_entries)
        best_grade = next((g for g, r in _GRADE_RANK.items() if r == best_rank), "B")
        top_entries = [e for e in matched_entries if _GRADE_RANK.get(e["grade"], 1) == best_rank]

        easing_cnt = sum(1 for e in top_entries if e["direction"] == "EASING")
        tight_cnt = sum(1 for e in top_entries if e["direction"] == "TIGHTENING")
        if tight_cnt > easing_cnt:
            direction = "TIGHTENING"
        elif easing_cnt > tight_cnt:
            direction = "EASING"
        elif tight_cnt > 0 and easing_cnt > 0:
            # Mixed S/A signals: check overall counts across all matched entries
            all_e = sum(1 for e in matched_entries if e["direction"] == "EASING")
            all_t = sum(1 for e in matched_entries if e["direction"] == "TIGHTENING")
            direction = "TIGHTENING" if all_t >= all_e else "EASING"
        else:
            direction = "NEUTRAL"

        return {
            "grade": best_grade,
            "direction": direction,
            "matched": matched_labels,
        }

    # ------------------------------------------------------------------
    # 4. Real-Time 3-Board Cycle States & Deterministic Phase Rules
    # ------------------------------------------------------------------
    @classmethod
    def _get_recent_policy_context(cls, db: Session, lookback_days: int = 14) -> Dict[str, Any]:
        """Aggregate recent 14-day S/A-grade policy direction & latest PolicyReactionRecord labels."""
        cutoff = bj_now() - datetime.timedelta(days=lookback_days)
        sa_easing = 0
        sa_tightening = 0
        has_s_grade = False

        try:
            events = (
                db.query(MacroPolicyEvent)
                .filter(MacroPolicyEvent.published_at >= cutoff)
                .order_by(MacroPolicyEvent.published_at.desc())
                .limit(60)
                .all()
            )
            for ev in events:
                cls_res = cls.classify_policy_grade(ev.title or "", ev.summary or "")
                if cls_res["grade"] in ("S", "A"):
                    if cls_res["grade"] == "S":
                        has_s_grade = True
                    if cls_res["direction"] == "EASING":
                        sa_easing += 1
                    elif cls_res["direction"] == "TIGHTENING":
                        sa_tightening += 1
        except Exception as e:
            logger.debug(f"Recent MacroPolicyEvent query skipped: {e}")

        recent_labels: List[str] = []
        try:
            recs = (
                db.query(PolicyReactionRecord)
                .order_by(PolicyReactionRecord.published_date.desc(), PolicyReactionRecord.id.desc())
                .limit(5)
                .all()
            )
            recent_labels = [r.reaction_label or "" for r in recs]
        except Exception as e:
            logger.debug(f"Recent PolicyReactionRecord query skipped: {e}")

        if sa_tightening > sa_easing:
            dominant_direction = "TIGHTENING"
        elif sa_easing > sa_tightening:
            dominant_direction = "EASING"
        else:
            dominant_direction = "NEUTRAL"

        dominant_grade = "S" if has_s_grade else ("A" if (sa_easing + sa_tightening) > 0 else "B")

        return {
            "sa_easing_count": sa_easing,
            "sa_tightening_count": sa_tightening,
            "dominant_direction": dominant_direction,
            "dominant_grade": dominant_grade,
            "recent_sa_easing": sa_easing > 0 and sa_easing >= sa_tightening,
            "recent_sa_tightening": sa_tightening > 0 and sa_tightening >= sa_easing,
            "has_stagnation_reaction": any("滞涨预警" in lbl or "利好高开低走" in lbl for lbl in recent_labels),
            "has_dull_bear_reaction": any("利空钝化" in lbl or "见底信号" in lbl for lbl in recent_labels),
            "has_bull_delivery_reaction": any("利好兑现上涨" in lbl for lbl in recent_labels),
        }

    @classmethod
    def _classify_board_phase(
        cls,
        valuation_bucket: str,
        turnover_state: str,
        ma250_diff_pct: float,
        ret_20d_pct: float,
        ret_60d_pct: float,
        vol_ratio_20: float,
        policy_ctx: Dict[str, Any],
    ) -> str:
        """
        Deterministic 6-phase classification rules:
        1. OVERHEAT_COOLING: High/Extreme 3Y valuation (or 20d surge > 18%) +
           (EXTREME volume OR recent S/A TIGHTENING policy OR '利好高开低走' stagnation reaction).
        2. ICE_BOTTOM: LOW 3Y valuation + ICE volume (<0.7x) + no recent S/A EASING policy.
        3. POLICY_REVERSAL: LOW/MID 3Y valuation + (recent S/A EASING or '利空钝化' bottoming reaction) +
           positive 20d reaction / volume expansion (>=1.1x) / '利好兑现上涨'.
        4. MAIN_UPTREND: Above MA250 + rising 20d/60d trend + HOT/EXTREME volume (or strong trend above MA250).
        5. RETREAT_DEFENSE: Below MA250 + falling momentum + tightening or lacking S/A policy support.
        6. RANGE_ROTATION: All other balanced / structural rotation regimes.
        """
        recent_easing = bool(policy_ctx.get("recent_sa_easing"))
        recent_tightening = bool(policy_ctx.get("recent_sa_tightening"))
        has_stagnation = bool(policy_ctx.get("has_stagnation_reaction"))
        has_dull_bear = bool(policy_ctx.get("has_dull_bear_reaction"))
        has_bull_delivery = bool(policy_ctx.get("has_bull_delivery_reaction"))

        # 1. Overheat / Cooling
        if (valuation_bucket in ("HIGH", "EXTREME") or ret_20d_pct > 18.0) and (
            turnover_state == "EXTREME" or recent_tightening or has_stagnation
        ):
            return "OVERHEAT_COOLING"

        # 2. Ice Bottom
        if valuation_bucket == "LOW" and turnover_state == "ICE" and not recent_easing:
            return "ICE_BOTTOM"

        # 3. Policy Reversal
        if (
            valuation_bucket in ("LOW", "MID")
            and (recent_easing or has_dull_bear)
            and (ret_20d_pct > 0.0 or vol_ratio_20 >= 1.1 or has_bull_delivery)
        ):
            return "POLICY_REVERSAL"

        # 4. Main Uptrend
        if (
            ma250_diff_pct > 0.0
            and ret_20d_pct > 2.0
            and ret_60d_pct > 5.0
            and (turnover_state in ("HOT", "EXTREME") or (ma250_diff_pct > 6.0 and ret_60d_pct > 12.0))
        ):
            return "MAIN_UPTREND"

        # 5. Retreat Defense
        if (
            ma250_diff_pct < -2.0
            and (ret_20d_pct < -2.0 or ret_60d_pct < -6.0)
            and (recent_tightening or not recent_easing)
        ):
            return "RETREAT_DEFENSE"

        # 6. Range Rotation
        return "RANGE_ROTATION"

    @classmethod
    def compute_board_states(
        cls,
        db: Session,
        force_refresh: bool = False,
    ) -> Dict[str, Dict[str, Any]]:
        """Compute current cycle state for SH_MAIN, CHINEXT, STAR50 (10-min in-class cache)."""
        now_ts = time.time()
        if (
            not force_refresh
            and cls._board_states_cache is not None
            and (now_ts - cls._board_states_cache_ts) < cls._CACHE_TTL_SECONDS
        ):
            return json.loads(json.dumps(cls._board_states_cache))

        _, _, board_meta = _load_case_library()
        policy_ctx = cls._get_recent_policy_context(db, lookback_days=14)
        states: Dict[str, Dict[str, Any]] = {}

        for board in ("SH_MAIN", "CHINEXT", "STAR50"):
            meta = board_meta.get(board) or _DEFAULT_BOARD_META[board]
            symbol = meta["index_symbol"]
            label = meta["label"]

            df = pd.DataFrame()
            try:
                raw_df = MarketDataService.get_index_kline(symbol, days=800)
                df = _normalize_kline_df(raw_df)
            except Exception as e:
                logger.warning(f"compute_board_states K-line fetch failed for {board} ({symbol}): {e}")

            if df.empty or len(df) < 20:
                states[board] = {
                    "board": board,
                    "label": label,
                    "index_symbol": symbol,
                    "last_close": None,
                    "hist_pct_3y": None,
                    "valuation_pct_bucket": "MID",
                    "ma250": None,
                    "ma250_diff_pct": None,
                    "ret_20d_pct": None,
                    "ret_60d_pct": None,
                    "vol_ratio_20": None,
                    "turnover_state": "NORMAL",
                    "trend_state": "BASING",
                    "phase": "RANGE_ROTATION",
                    "phase_label": cls.PHASES["RANGE_ROTATION"],
                    "data_ok": False,
                }
                continue

            closes = df["close"].astype(float)
            last_close = float(closes.iloc[-1])

            window_3y = closes.tail(750)
            hist_pct_3y = round(float((window_3y <= last_close).mean() * 100.0), 1)

            ma250 = float(closes.tail(min(250, len(closes))).mean())
            ma250_diff_pct = round(((last_close - ma250) / ma250 * 100.0) if ma250 > 0 else 0.0, 2)

            if len(closes) >= 21 and closes.iloc[-21] > 0:
                ret_20d_pct = round((last_close / float(closes.iloc[-21]) - 1.0) * 100.0, 2)
            else:
                ret_20d_pct = round((last_close / float(closes.iloc[0]) - 1.0) * 100.0, 2) if closes.iloc[0] > 0 else 0.0

            if len(closes) >= 61 and closes.iloc[-61] > 0:
                ret_60d_pct = round((last_close / float(closes.iloc[-61]) - 1.0) * 100.0, 2)
            else:
                ret_60d_pct = ret_20d_pct

            # Volume / amount ratio: 20d avg / 250d avg
            vol_col = "amount" if ("amount" in df.columns and df["amount"].fillna(0).sum() > 0) else "volume"
            if vol_col in df.columns:
                vols = df[vol_col].fillna(0).astype(float)
                avg_20 = float(vols.tail(20).mean())
                avg_250 = float(vols.tail(min(250, len(vols))).mean())
                vol_ratio_20 = round(avg_20 / avg_250, 2) if avg_250 > 0 else 1.0
            else:
                vol_ratio_20 = 1.0

            if vol_ratio_20 < 0.7:
                turnover_state = "ICE"
            elif vol_ratio_20 > 2.0:
                turnover_state = "EXTREME"
            elif vol_ratio_20 > 1.4:
                turnover_state = "HOT"
            else:
                turnover_state = "NORMAL"

            if hist_pct_3y < 25.0:
                valuation_bucket = "LOW"
            elif hist_pct_3y < 65.0:
                valuation_bucket = "MID"
            elif hist_pct_3y < 85.0:
                valuation_bucket = "HIGH"
            else:
                valuation_bucket = "EXTREME"

            if ret_20d_pct >= 18.0 or (ma250_diff_pct >= 25.0 and ret_60d_pct >= 25.0):
                trend_state = "PARABOLIC"
            elif ma250_diff_pct > 2.0 and ret_20d_pct > 0.0:
                trend_state = "UP"
            elif ma250_diff_pct < -3.0 and ret_20d_pct < -2.0:
                trend_state = "DOWN"
            else:
                trend_state = "BASING"

            phase = cls._classify_board_phase(
                valuation_bucket=valuation_bucket,
                turnover_state=turnover_state,
                ma250_diff_pct=ma250_diff_pct,
                ret_20d_pct=ret_20d_pct,
                ret_60d_pct=ret_60d_pct,
                vol_ratio_20=vol_ratio_20,
                policy_ctx=policy_ctx,
            )

            states[board] = {
                "board": board,
                "label": label,
                "index_symbol": symbol,
                "last_close": round(last_close, 2),
                "hist_pct_3y": hist_pct_3y,
                "valuation_pct_bucket": valuation_bucket,
                "ma250": round(ma250, 2),
                "ma250_diff_pct": ma250_diff_pct,
                "ret_20d_pct": ret_20d_pct,
                "ret_60d_pct": ret_60d_pct,
                "vol_ratio_20": vol_ratio_20,
                "turnover_state": turnover_state,
                "trend_state": trend_state,
                "phase": phase,
                "phase_label": cls.PHASES[phase],
                "data_ok": True,
            }

        cls._board_states_cache = json.loads(json.dumps(states))
        cls._board_states_cache_ts = now_ts
        return states

    # ------------------------------------------------------------------
    # 5. Board Divergence Detection
    # ------------------------------------------------------------------
    @classmethod
    def detect_board_divergence(cls, states: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        """Compare SH_MAIN vs CHINEXT/STAR50 momentum & phases -> {mode, note, leader_board}."""
        valid = {k: v for k, v in (states or {}).items() if v and v.get("data_ok")}
        if not valid:
            return {
                "mode": "MIXED",
                "note": "三大板指暂无实时行情数据，默认按震荡结构轮动看待。",
                "leader_board": None,
            }

        sh = valid.get("SH_MAIN")
        cyb = valid.get("CHINEXT")
        star = valid.get("STAR50")

        sh_60 = float(sh.get("ret_60d_pct") or 0.0) if sh else 0.0
        cyb_60 = float(cyb.get("ret_60d_pct") or 0.0) if cyb else 0.0
        star_60 = float(star.get("ret_60d_pct") or 0.0) if star else 0.0

        growth_boards = [b for b in ("CHINEXT", "STAR50") if b in valid]
        best_growth = max(growth_boards, key=lambda b: float(valid[b].get("ret_60d_pct") or -999.0)) if growth_boards else None
        best_growth_60 = float(valid[best_growth].get("ret_60d_pct") or 0.0) if best_growth else 0.0

        leader_board = max(valid.keys(), key=lambda b: float(valid[b].get("ret_60d_pct") or -999.0))
        phases = [v.get("phase") for v in valid.values()]
        rets_60 = [float(v.get("ret_60d_pct") or 0.0) for v in valid.values()]

        bull_phases = {"POLICY_REVERSAL", "MAIN_UPTREND"}
        bear_phases = {"RETREAT_DEFENSE", "ICE_BOTTOM"}

        if sh and best_growth and (best_growth_60 - sh_60) >= 8.0:
            leader_label = valid[best_growth].get("label", best_growth)
            return {
                "mode": "GROWTH_LEADS",
                "note": f"成长领涨分化：{leader_label}近60日({best_growth_60:+.1f}%)显著跑赢上证({sh_60:+.1f}%)，科技/弹性主线占优。",
                "leader_board": best_growth,
            }

        if sh and best_growth and (sh_60 - best_growth_60) >= 8.0:
            return {
                "mode": "VALUE_LEADS",
                "note": f"权重价值占优：上证综指近60日({sh_60:+.1f}%)显著跑赢创业板/科创({best_growth_60:+.1f}%)，高股息/蓝筹抗跌领涨。",
                "leader_board": "SH_MAIN",
            }

        if all(p in bull_phases for p in phases) or (all(r >= 5.0 for r in rets_60)):
            return {
                "mode": "SYNC_UP",
                "note": f"三大板指共振走强（上证{sh_60:+.1f}% / 创业板{cyb_60:+.1f}% / 科创50 {star_60:+.1f}%），全面做多窗口打开。",
                "leader_board": leader_board,
            }

        if all(p in bear_phases for p in phases) or (all(r <= -5.0 for r in rets_60)):
            return {
                "mode": "SYNC_DOWN",
                "note": f"三大板指共振走弱（上证{sh_60:+.1f}% / 创业板{cyb_60:+.1f}% / 科创50 {star_60:+.1f}%），以防守控仓为主。",
                "leader_board": leader_board,
            }

        return {
            "mode": "MIXED",
            "note": f"三大板指结构分化震荡（上证{sh_60:+.1f}% / 创业板{cyb_60:+.1f}% / 科创50 {star_60:+.1f}%），重个股轻指数。",
            "leader_board": leader_board,
        }

    # ------------------------------------------------------------------
    # 6. Historical Analog Matching
    # ------------------------------------------------------------------
    @classmethod
    def _score_case_similarity(
        cls,
        current_features: Dict[str, str],
        case_features: Dict[str, str],
        same_board: bool,
    ) -> float:
        score = 0.0

        # Valuation bucket (28 pts)
        c_val = _VAL_ORDER.get(str(current_features.get("valuation_pct_bucket", "MID")).upper(), 1)
        k_val = _VAL_ORDER.get(str(case_features.get("valuation_pct_bucket", "MID")).upper(), 1)
        val_diff = abs(c_val - k_val)
        if val_diff == 0:
            score += 28.0
        elif val_diff == 1:
            score += 14.0

        # Turnover state (22 pts)
        c_turn = _TURN_ORDER.get(str(current_features.get("turnover_state", "NORMAL")).upper(), 1)
        k_turn = _TURN_ORDER.get(str(case_features.get("turnover_state", "NORMAL")).upper(), 1)
        turn_diff = abs(c_turn - k_turn)
        if turn_diff == 0:
            score += 22.0
        elif turn_diff == 1:
            score += 10.0

        # Trend state (22 pts)
        c_tr = _TREND_ORDER.get(str(current_features.get("trend_state", "BASING")).upper(), 1)
        k_tr = _TREND_ORDER.get(str(case_features.get("trend_state", "BASING")).upper(), 1)
        tr_diff = abs(c_tr - k_tr)
        if tr_diff == 0:
            score += 22.0
        elif tr_diff == 1:
            score += 10.0

        # Policy direction (18 pts)
        c_dir = str(current_features.get("policy_direction", "NEUTRAL")).upper()
        k_dir = str(case_features.get("policy_direction", "NEUTRAL")).upper()
        if c_dir == k_dir:
            score += 18.0
        elif c_dir == "NEUTRAL" or k_dir == "NEUTRAL":
            score += 8.0

        # Policy grade (10 pts)
        c_gr = _GRADE_RANK.get(str(current_features.get("policy_grade", "B")).upper(), 1)
        k_gr = _GRADE_RANK.get(str(case_features.get("policy_grade", "B")).upper(), 1)
        gr_diff = abs(c_gr - k_gr)
        if gr_diff == 0:
            score += 10.0
        elif gr_diff == 1:
            score += 5.0

        if not same_board:
            score *= 0.72

        return round(min(100.0, max(0.0, score)), 1)

    @classmethod
    def match_historical_analogs(
        cls,
        db: Session,
        board: str = "ALL",
        top_k: int = 3,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Score historical cases against each requested board's current state and return top_k analogs."""
        cls._ensure_seeded(db)
        states = cls.compute_board_states(db)
        policy_ctx = cls._get_recent_policy_context(db, lookback_days=14)
        all_cases = cls.list_cases(db)

        req_board = (board or "ALL").upper()
        target_boards = ["SH_MAIN", "CHINEXT", "STAR50"] if req_board == "ALL" else [req_board]
        k = max(1, min(int(top_k or 3), 10))
        result: Dict[str, List[Dict[str, Any]]] = {}

        for b in target_boards:
            st = states.get(b) or {}
            curr_feat = {
                "valuation_pct_bucket": st.get("valuation_pct_bucket", "MID"),
                "turnover_state": st.get("turnover_state", "NORMAL"),
                "trend_state": st.get("trend_state", "BASING"),
                "policy_direction": policy_ctx.get("dominant_direction", "NEUTRAL"),
                "policy_grade": policy_ctx.get("dominant_grade", "B"),
            }
            scored: List[Dict[str, Any]] = []
            for c in all_cases:
                af = c.get("analog_features") or {}
                ms = c.get("market_state") or {}
                case_feat = {
                    "valuation_pct_bucket": af.get("valuation_pct_bucket") or ms.get("valuation_pct_bucket", "MID"),
                    "turnover_state": af.get("turnover_state") or ms.get("turnover_state", "NORMAL"),
                    "trend_state": af.get("trend_state") or ms.get("trend_state", "BASING"),
                    "policy_direction": af.get("policy_direction") or c.get("policy_direction", "NEUTRAL"),
                    "policy_grade": af.get("policy_grade") or c.get("policy_grade", "B"),
                }
                same_board = c.get("board") == b
                sim = cls._score_case_similarity(curr_feat, case_feat, same_board=same_board)
                scored.append(
                    {
                        "case_key": c.get("case_key"),
                        "board": c.get("board"),
                        "title": c.get("title"),
                        "node_date": c.get("node_date"),
                        "point_level": c.get("point_level"),
                        "point_confidence": c.get("point_confidence", "EXACT"),
                        "inflection_type": c.get("inflection_type"),
                        "policy_grade": c.get("policy_grade"),
                        "policy_direction": c.get("policy_direction"),
                        "similarity": sim,
                        "is_cross_board": not same_board,
                        "lessons": c.get("lessons") or [],
                        "action_playbook": c.get("action_playbook") or {},
                        "subsequent_move": c.get("subsequent_move") or {},
                        "board_divergence": c.get("board_divergence") or "",
                    }
                )

            scored.sort(key=lambda x: (-x["similarity"], x["is_cross_board"], -(int(str(x.get("node_date") or "0")[:4]) if str(x.get("node_date") or "")[:4].isdigit() else 0)))
            result[b] = scored[:k]

        return result

    # ------------------------------------------------------------------
    # 7. Policy Reaction Tracker (T+1 / T+5 / T+20)
    # ------------------------------------------------------------------
    @classmethod
    def track_policy_reactions(cls, db: Session, lookback_days: int = 30) -> int:
        """Compute T+1 / T+5 / T+20 board moves & reaction labels for recent major MacroPolicyEvents."""
        _, _, board_meta = _load_case_library()
        cutoff = bj_now() - datetime.timedelta(days=lookback_days)
        events = (
            db.query(MacroPolicyEvent)
            .filter(MacroPolicyEvent.published_at >= cutoff)
            .order_by(MacroPolicyEvent.published_at.desc())
            .all()
        )
        if not events:
            return 0

        # Pre-fetch recent K-lines for 3 boards
        board_dfs: Dict[str, pd.DataFrame] = {}
        for board in ("SH_MAIN", "CHINEXT", "STAR50"):
            sym = (board_meta.get(board) or _DEFAULT_BOARD_META[board])["index_symbol"]
            try:
                board_dfs[board] = _normalize_kline_df(MarketDataService.get_index_kline(sym, days=120))
            except Exception as e:
                logger.warning(f"track_policy_reactions K-line failed for {board}: {e}")
                board_dfs[board] = pd.DataFrame()

        upserted = 0
        now = bj_now()

        for ev in events:
            cls_res = cls.classify_policy_grade(ev.title or "", ev.summary or "")
            importance = int(ev.importance or 0)
            if importance < 4 and cls_res["grade"] not in ("S", "A"):
                continue

            pub_date = ev.published_at.strftime("%Y-%m-%d") if ev.published_at else bj_now().strftime("%Y-%m-%d")
            direction = cls_res["direction"]
            if direction == "NEUTRAL":
                if ev.sentiment == "利好":
                    direction = "EASING"
                elif ev.sentiment == "利空":
                    direction = "TIGHTENING"

            board_reactions: Dict[str, Dict[str, Optional[float]]] = {}
            t1_vals: List[float] = []
            t5_vals: List[float] = []
            vol_ratios: List[float] = []

            for board in ("SH_MAIN", "CHINEXT", "STAR50"):
                df = board_dfs.get(board, pd.DataFrame())
                if df.empty:
                    continue
                after_idx = df.index[df["date"] >= pub_date].tolist()
                if not after_idx:
                    continue
                i0 = after_idx[0]
                base_close = float(df.loc[i0 - 1, "close"]) if i0 > 0 else float(df.loc[i0, "open"] or df.loc[i0, "close"])
                if base_close <= 0:
                    continue

                t1_pct = round((float(df.loc[i0, "close"]) / base_close - 1.0) * 100.0, 2)
                t5_pct = (
                    round((float(df.loc[i0 + 4, "close"]) / base_close - 1.0) * 100.0, 2)
                    if (i0 + 4) < len(df)
                    else None
                )
                t20_pct = (
                    round((float(df.loc[i0 + 19, "close"]) / base_close - 1.0) * 100.0, 2)
                    if (i0 + 19) < len(df)
                    else None
                )

                vol_ratio = None
                if "volume" in df.columns and i0 >= 1:
                    prior_vol = float(df.loc[max(0, i0 - 20) : i0 - 1, "volume"].mean())
                    cur_vol = float(df.loc[i0, "volume"] or 0.0)
                    if prior_vol > 0:
                        vol_ratio = round(cur_vol / prior_vol, 2)
                        vol_ratios.append(vol_ratio)

                board_reactions[board] = {
                    "t1_pct": t1_pct,
                    "t5_pct": t5_pct,
                    "t20_pct": t20_pct,
                    "volume_ratio": vol_ratio,
                }
                t1_vals.append(t1_pct)
                if t5_pct is not None:
                    t5_vals.append(t5_pct)

            # Determine reaction_label
            if not t1_vals:
                reaction_label = "待观察"
            else:
                avg_t1 = sum(t1_vals) / len(t1_vals)
                avg_t5 = (sum(t5_vals) / len(t5_vals)) if t5_vals else None
                avg_vr = (sum(vol_ratios) / len(vol_ratios)) if vol_ratios else 1.0
                ref_ret = avg_t5 if avg_t5 is not None else avg_t1

                if direction == "EASING":
                    if (avg_t5 is not None and avg_t1 > 0.8 and avg_t5 < 0.0) or (avg_t1 < -0.5 and avg_vr >= 1.3):
                        reaction_label = "利好高开低走(滞涨预警)"
                    elif ref_ret > 0.5:
                        reaction_label = "利好兑现上涨"
                    elif avg_t1 < -0.5:
                        reaction_label = "利好高开低走(滞涨预警)"
                    else:
                        reaction_label = "待观察"
                elif direction == "TIGHTENING":
                    if ref_ret >= -0.3:
                        reaction_label = "利空钝化(见底信号)"
                    else:
                        reaction_label = "利空下跌"
                else:
                    if ref_ret > 1.0:
                        reaction_label = "利好兑现上涨"
                    elif ref_ret < -1.0:
                        reaction_label = "利空下跌"
                    else:
                        reaction_label = "待观察"

            existing = (
                db.query(PolicyReactionRecord)
                .filter(PolicyReactionRecord.policy_event_id == ev.id)
                .first()
            )
            reactions_json = json.dumps(board_reactions, ensure_ascii=False)
            if existing is not None:
                existing.title = ev.title
                existing.published_date = pub_date
                existing.policy_grade = cls_res["grade"]
                existing.policy_direction = direction
                existing.board_reactions_json = reactions_json
                existing.reaction_label = reaction_label
                existing.updated_at = now
            else:
                db.add(
                    PolicyReactionRecord(
                        policy_event_id=ev.id,
                        title=ev.title,
                        published_date=pub_date,
                        policy_grade=cls_res["grade"],
                        policy_direction=direction,
                        board_reactions_json=reactions_json,
                        reaction_label=reaction_label,
                        created_at=now,
                        updated_at=now,
                    )
                )
            upserted += 1

        db.commit()
        return upserted

    @classmethod
    def list_policy_reactions(cls, db: Session, limit: int = 20) -> List[Dict[str, Any]]:
        rows = (
            db.query(PolicyReactionRecord)
            .order_by(PolicyReactionRecord.published_date.desc(), PolicyReactionRecord.id.desc())
            .limit(max(1, min(int(limit or 20), 100)))
            .all()
        )
        return [_serialize_reaction_row(r) for r in rows]

    # ------------------------------------------------------------------
    # 8. Auto-Archive Confirmed New Swing Extremes
    # ------------------------------------------------------------------
    @classmethod
    def auto_archive_new_inflections(cls, db: Session) -> int:
        """Scan each board's last ~120 bars for confirmed swing extremes (>=10% reversal, >=10 bars old, >=30d apart)."""
        cls._ensure_seeded(db)
        _, _, board_meta = _load_case_library()
        archived = 0
        now = bj_now()

        for board in ("SH_MAIN", "CHINEXT", "STAR50"):
            meta = board_meta.get(board) or _DEFAULT_BOARD_META[board]
            symbol = meta["index_symbol"]
            label = meta["label"]
            try:
                df = _normalize_kline_df(MarketDataService.get_index_kline(symbol, days=130))
            except Exception as e:
                logger.warning(f"auto_archive K-line failed for {board}: {e}")
                continue

            if len(df) < 30:
                continue

            tail = df.tail(120).reset_index(drop=True)
            # Only consider extremes at least 10 bars old
            candidate_slice = tail.iloc[:-10]
            if candidate_slice.empty:
                continue

            existing_dates = [
                _parse_date(r.node_date)
                for r in db.query(HistoricalCycleCase)
                .filter(HistoricalCycleCase.board == board)
                .all()
            ]
            existing_dates = [d for d in existing_dates if d is not None]

            candidates: List[Tuple[str, int, float, float]] = []

            low_col = "low" if "low" in candidate_slice.columns and candidate_slice["low"].notna().any() else "close"
            min_pos = int(candidate_slice[low_col].idxmin())
            min_val = float(tail.loc[min_pos, low_col])
            sub_after_min = tail.iloc[min_pos + 1 :]
            if min_val > 0 and not sub_after_min.empty:
                high_col = "high" if "high" in sub_after_min.columns and sub_after_min["high"].notna().any() else "close"
                sub_max = float(sub_after_min[high_col].max())
                rebound_pct = (sub_max - min_val) / min_val
                if rebound_pct >= 0.10:
                    candidates.append(("MARKET_BOTTOM", min_pos, min_val, round(rebound_pct * 100.0, 1)))

            high_col = "high" if "high" in candidate_slice.columns and candidate_slice["high"].notna().any() else "close"
            max_pos = int(candidate_slice[high_col].idxmax())
            max_val = float(tail.loc[max_pos, high_col])
            sub_after_max = tail.iloc[max_pos + 1 :]
            if max_val > 0 and not sub_after_max.empty:
                low_c2 = "low" if "low" in sub_after_max.columns and sub_after_max["low"].notna().any() else "close"
                sub_min = float(sub_after_max[low_c2].min())
                drop_pct = (max_val - sub_min) / max_val
                if drop_pct >= 0.10:
                    candidates.append(("BULL_TOP", max_pos, max_val, round(-drop_pct * 100.0, 1)))

            for inf_type, pos, extreme_val, move_pct in candidates:
                node_date_str = str(tail.loc[pos, "date"])
                node_dt = _parse_date(node_date_str)
                if node_dt is None:
                    continue

                if any(abs((node_dt - ed).days) <= 30 for ed in existing_dates):
                    continue

                # Pull MacroPolicyEvent within +/-5 days
                dt_start = datetime.datetime.combine(node_dt - datetime.timedelta(days=5), datetime.time.min)
                dt_end = datetime.datetime.combine(node_dt + datetime.timedelta(days=5), datetime.time.max)
                nearby_events = (
                    db.query(MacroPolicyEvent)
                    .filter(MacroPolicyEvent.published_at >= dt_start, MacroPolicyEvent.published_at <= dt_end)
                    .order_by(MacroPolicyEvent.published_at.asc())
                    .limit(6)
                    .all()
                )
                policy_events = []
                best_grade = "B"
                best_dir = "NEUTRAL"
                for ev in nearby_events:
                    c_res = cls.classify_policy_grade(ev.title or "", ev.summary or "")
                    policy_events.append(
                        {
                            "date": ev.published_at.strftime("%Y-%m-%d") if ev.published_at else node_date_str,
                            "title": ev.title,
                            "grade": c_res["grade"],
                            "direction": c_res["direction"],
                        }
                    )
                    if _GRADE_RANK.get(c_res["grade"], 1) >= _GRADE_RANK.get(best_grade, 1):
                        best_grade = c_res["grade"]
                        if c_res["direction"] != "NEUTRAL":
                            best_dir = c_res["direction"]

                w_start = (node_dt - datetime.timedelta(days=3)).isoformat()
                w_end = (node_dt + datetime.timedelta(days=3)).isoformat()
                case_key = f"AUTO_{board}_{node_date_str.replace('-', '')}_{inf_type}"
                if db.query(HistoricalCycleCase).filter(HistoricalCycleCase.case_key == case_key).first():
                    continue

                headline = (
                    f"{label} {node_date_str} 阶段低点 {extreme_val:.0f} (后反弹{move_pct:+.1f}%)"
                    if inf_type == "MARKET_BOTTOM"
                    else f"{label} {node_date_str} 阶段高点 {extreme_val:.0f} (后回撤{move_pct:+.1f}%)"
                )
                val_bucket = "LOW" if inf_type == "MARKET_BOTTOM" else "HIGH"
                tr_state = "BASING" if inf_type == "MARKET_BOTTOM" else "PARABOLIC"

                payload = {
                    "case_key": case_key,
                    "board": board,
                    "index_symbol": symbol,
                    "cycle_group": f"{node_date_str[:4]} 自动归档阶段拐点",
                    "inflection_type": inf_type,
                    "node_date": node_date_str,
                    "window_start": w_start,
                    "window_end": w_end,
                    "point_level": round(extreme_val, 2),
                    "point_confidence": "EXACT",
                    "title": headline,
                    "policy_grade": best_grade,
                    "policy_direction": best_dir,
                    "policy_events": policy_events,
                    "catalysts": [e["title"] for e in policy_events[:3]],
                    "leading_sectors": [],
                    "lagging_sectors": [],
                    "market_state": {
                        "valuation_pct_bucket": val_bucket,
                        "turnover_state": "NORMAL",
                        "trend_state": tr_state,
                        "price_reaction": f"随后振幅 {move_pct:+.1f}%",
                    },
                    "board_divergence": "",
                    "subsequent_move": {
                        "next_extreme_date": str(tail.iloc[-1]["date"]),
                        "next_extreme_point": round(float(tail.iloc[-1]["close"]), 2),
                        "move_pct": move_pct,
                        "note": "系统根据近120日K线确认的>=10%反转拐点自动归档",
                    },
                    "lessons": ["自动归档，待人工复核补充经验"],
                    "action_playbook": {
                        "SHORT_TERM": "待人工复核补充短线应对手册",
                        "MID_TERM": "待人工复核补充中线应对手册",
                        "LONG_TERM": "待人工复核补充长线应对手册",
                        "ETF_DCA": "待人工复核补充定投应对手册",
                    },
                    "analog_features": {
                        "valuation_pct_bucket": val_bucket,
                        "turnover_state": "NORMAL",
                        "trend_state": tr_state,
                        "policy_direction": best_dir,
                        "policy_grade": best_grade,
                    },
                    "source_note": "系统周度自动归档（基于真实日K线极值确认）",
                }

                db.add(
                    HistoricalCycleCase(
                        case_key=case_key,
                        board=board,
                        index_symbol=symbol,
                        cycle_group=payload["cycle_group"],
                        inflection_type=inf_type,
                        node_date=node_date_str,
                        window_start=w_start,
                        window_end=w_end,
                        point_level=round(extreme_val, 2),
                        point_confidence="EXACT",
                        title=headline,
                        policy_grade=best_grade,
                        policy_direction=best_dir,
                        payload_json=json.dumps(payload, ensure_ascii=False),
                        is_builtin=False,
                        is_auto_archived=True,
                        verified_status="VERIFIED",
                        verified_point=round(extreme_val, 2),
                        verified_note=f"自动归档实测极值 {extreme_val:.2f} ({node_date_str})",
                        created_at=now,
                        updated_at=now,
                    )
                )
                existing_dates.append(node_dt)
                archived += 1

        if archived > 0:
            db.commit()
        return archived

    # ------------------------------------------------------------------
    # 9. Multi-Sleeve Gearing Overlay
    # ------------------------------------------------------------------
    @classmethod
    def get_gearing_overlay(cls, phase: str) -> Dict[str, Dict[str, Any]]:
        """Return per-sleeve gearing overlay for SHORT_TERM / MID_TERM / LONG_TERM / ETF_DCA."""
        overlays: Dict[str, Dict[str, Dict[str, Any]]] = {
            "ICE_BOTTOM": {
                "SHORT_TERM": {
                    "position_cap_multiplier": 0.3,
                    "allow_new_entries": False,
                    "trailing_trigger_adj": -0.02,
                    "note": "极度冰点缩量磨底，短线胜率低，暂停激进追涨，仅保留极低仓位观察。",
                    "screener_hint": "暂缓短线突破追涨，重点观察缩量企稳与率先抗跌标的。",
                },
                "MID_TERM": {
                    "position_cap_multiplier": 0.5,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": -0.01,
                    "note": "冰点期中线仅左侧试探半仓，等待放量阳线或政策催化确认后再加码。",
                    "screener_hint": "筛选超跌绩优、筹码出清且率先站稳短期均线的波段标的。",
                },
                "LONG_TERM": {
                    "position_cap_multiplier": 1.1,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.0,
                    "note": "底部估值安全边际高，长线可分批收集高股息与核心资产底仓。",
                    "screener_hint": "优先高股息红利、低PB-ROE核心资产逢低左侧布局。",
                },
                "ETF_DCA": {
                    "position_cap_multiplier": 1.5,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.0,
                    "note": "冰点期是ETF定投黄金击球区，保持高倍率金字塔加码吸筹。",
                    "screener_hint": "宽基及核心行业ETF低分位积极定投吸筹。",
                },
            },
            "POLICY_REVERSAL": {
                "SHORT_TERM": {
                    "position_cap_multiplier": 1.0,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.02,
                    "note": "政策底反转启动，短线聚焦券商/高弹性先锋，适当放宽止盈空间。",
                    "screener_hint": "优先放量反包、政策直接受益主线与20cm高弹性先锋。",
                },
                "MID_TERM": {
                    "position_cap_multiplier": 1.1,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.02,
                    "note": "底部反转初期可适度放宽周线MA20压制过滤，右侧放量回踩积极建仓。",
                    "screener_hint": "底部放量反转阶段放宽周线MA20一票否决，关注低位筹码突破。",
                },
                "LONG_TERM": {
                    "position_cap_multiplier": 1.1,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.02,
                    "note": "政策拐点确立，长线坚定持有并逢二次探底完成底仓配置。",
                    "screener_hint": "布局估值修复弹性大的核心白马与产业升级龙头。",
                },
                "ETF_DCA": {
                    "position_cap_multiplier": 1.3,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.0,
                    "note": "反转初期保持较高定投倍率，切忌在第一波脉冲后过早清仓。",
                    "screener_hint": "维持宽基/科技ETF较高倍率定投，把握政策底向市场底过渡窗口。",
                },
            },
            "MAIN_UPTREND": {
                "SHORT_TERM": {
                    "position_cap_multiplier": 1.2,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.03,
                    "note": "主升扩散期顺势做多，容忍适度波动让利润奔跑，回踩分歧低吸。",
                    "screener_hint": "聚焦主线龙头分歧低吸与VCP枢轴突破，紧跟量价共振。",
                },
                "MID_TERM": {
                    "position_cap_multiplier": 1.2,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.03,
                    "note": "多头趋势顺畅，中线满额运作并抬高移动止盈触发阈值，避免过早下车。",
                    "screener_hint": "顺势均线推土机与多周期回踩战法优先，重趋势延续。",
                },
                "LONG_TERM": {
                    "position_cap_multiplier": 1.0,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.02,
                    "note": "长线安心持股享受主升红利，仅在估值显著透支时分批兑现。",
                    "screener_hint": "持股待涨为主，新开仓严格要求业绩增速匹配估值。",
                },
                "ETF_DCA": {
                    "position_cap_multiplier": 0.8,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.0,
                    "note": "主升期分位抬升，定投按纪律降档缩额，逐步进入分批止盈观察区。",
                    "screener_hint": "高分位宽基逐步降低定投倍率，严守分批止盈计划。",
                },
            },
            "RANGE_ROTATION": {
                "SHORT_TERM": {
                    "position_cap_multiplier": 1.0,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.0,
                    "note": "震荡轮动期严禁一致性追高，坚持分歧低吸与快进快出。",
                    "screener_hint": "侧重结构性主线低吸，回避连续缩量加速后的接力。",
                },
                "MID_TERM": {
                    "position_cap_multiplier": 1.0,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.0,
                    "note": "中线按标准风控参数运行，高抛低吸把握景气轮动波段。",
                    "screener_hint": "精选独立景气度与均线多头回踩标的，控制单行业集中度。",
                },
                "LONG_TERM": {
                    "position_cap_multiplier": 1.0,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.0,
                    "note": "长线维持均衡底仓配置，利用震荡做结构优化。",
                    "screener_hint": "红利价值与优质成长均衡搭配。",
                },
                "ETF_DCA": {
                    "position_cap_multiplier": 1.0,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.0,
                    "note": "按标准估值分位曲线定投，震荡市最适合积累低成本筹码。",
                    "screener_hint": "严格按3年分位阈值执行宽基/行业ETF常规网格定投。",
                },
            },
            "OVERHEAT_COOLING": {
                "SHORT_TERM": {
                    "position_cap_multiplier": 0.4,
                    "allow_new_entries": False,
                    "trailing_trigger_adj": -0.03,
                    "note": "高位过热/监管降温预警：短线仓位上限压至0.4x，严禁追高突破，提前3%锁定浮盈。",
                    "screener_hint": "严禁追高突破与高位题材接力，优先兑现浮盈、防天量长阴回撤。",
                },
                "MID_TERM": {
                    "position_cap_multiplier": 0.6,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": -0.03,
                    "note": "中线仓位压降至0.6x，收紧移动止盈触发阈值，只做低位补涨或防御切换。",
                    "screener_hint": "回避高位放量滞涨股，仅关注低位滞涨防御与业绩确定性标的。",
                },
                "LONG_TERM": {
                    "position_cap_multiplier": 0.8,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": -0.02,
                    "note": "长线逢情绪高潮分批落袋部分超额收益，保留核心底仓。",
                    "screener_hint": "高位分批减兑估值泡沫标的，切向高股息防御。",
                },
                "ETF_DCA": {
                    "position_cap_multiplier": 0.5,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": -0.02,
                    "note": "过热期严控追高定投，优先执行分批止盈计划回收现金。",
                    "screener_hint": "暂停高分位ETF追买，按一/二档阈值积极落袋止盈。",
                },
            },
            "RETREAT_DEFENSE": {
                "SHORT_TERM": {
                    "position_cap_multiplier": 0.2,
                    "allow_new_entries": False,
                    "trailing_trigger_adj": -0.03,
                    "note": "退潮寻底防御期：暂停短线新开仓，防止飞刀与阴跌吞噬净值。",
                    "screener_hint": "全面防御空仓观望，避免弱势反弹接飞刀。",
                },
                "MID_TERM": {
                    "position_cap_multiplier": 0.4,
                    "allow_new_entries": False,
                    "trailing_trigger_adj": -0.02,
                    "note": "指数跌破年线走弱，中线暂停新开仓，持仓严格执行破位止损。",
                    "screener_hint": "暂缓进攻型选股，等待指数止跌缩量或强政策信号。",
                },
                "LONG_TERM": {
                    "position_cap_multiplier": 0.9,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.0,
                    "note": "长线向高股息红利与现金流防御资产倾斜，控制组合回撤。",
                    "screener_hint": "严格偏向高股息红利、公用事业与低波动防御资产。",
                },
                "ETF_DCA": {
                    "position_cap_multiplier": 1.2,
                    "allow_new_entries": True,
                    "trailing_trigger_adj": 0.0,
                    "note": "退潮下行期拉长定投间隔、严守纪律逢低分批吸筹，不加杠杆。",
                    "screener_hint": "宽基ETF按低分位纪律稳步定投，耐心等待冰点确认。",
                },
            },
        }
        return json.loads(json.dumps(overlays.get(phase, overlays["RANGE_ROTATION"])))

    # ------------------------------------------------------------------
    # 10. Unified Cycle Snapshot & Prompt Formatting
    # ------------------------------------------------------------------
    @classmethod
    def _pick_overall_phase(cls, board_states: Dict[str, Dict[str, Any]]) -> str:
        """Select overall market phase (risk-first / most-relevant across the 3 boards)."""
        valid = [v for v in (board_states or {}).values() if v and v.get("data_ok")]
        if not valid:
            return "RANGE_ROTATION"

        phases = [v["phase"] for v in valid]
        if "OVERHEAT_COOLING" in phases:
            return "OVERHEAT_COOLING"
        if phases.count("RETREAT_DEFENSE") >= 2:
            return "RETREAT_DEFENSE"
        if "POLICY_REVERSAL" in phases:
            return "POLICY_REVERSAL"
        if "MAIN_UPTREND" in phases:
            return "MAIN_UPTREND"
        if phases.count("ICE_BOTTOM") >= 2:
            return "ICE_BOTTOM"
        if "RETREAT_DEFENSE" in phases:
            return "RETREAT_DEFENSE"
        sh = (board_states or {}).get("SH_MAIN") or {}
        return sh.get("phase") or "RANGE_ROTATION"

    @classmethod
    def get_cycle_snapshot(cls, db: Session, force_refresh: bool = False) -> Dict[str, Any]:
        cls._ensure_seeded(db)
        board_states = cls.compute_board_states(db, force_refresh=force_refresh)
        divergence = cls.detect_board_divergence(board_states)
        overall_phase = cls._pick_overall_phase(board_states)
        analogs = cls.match_historical_analogs(db, board="ALL", top_k=2)
        recent_reactions = cls.list_policy_reactions(db, limit=5)
        gearing_overlay = cls.get_gearing_overlay(overall_phase)

        case_count = db.query(HistoricalCycleCase).count()
        verified_count = (
            db.query(HistoricalCycleCase)
            .filter(HistoricalCycleCase.verified_status == "VERIFIED")
            .count()
        )

        return {
            "updated_at": bj_now().strftime("%Y-%m-%d %H:%M:%S"),
            "board_states": board_states,
            "divergence": divergence,
            "overall_phase": overall_phase,
            "overall_phase_label": cls.PHASES.get(overall_phase, cls.PHASES["RANGE_ROTATION"]),
            "analogs": analogs,
            "recent_policy_reactions": recent_reactions,
            "gearing_overlay": gearing_overlay,
            "case_count": case_count,
            "verified_count": verified_count,
        }

    @classmethod
    def format_cycle_for_prompt(cls, db: Session, consumer: str = "COORDINATOR") -> str:
        """Compact ~250-400 token markdown summary for AI prompts. Objective-only for SCREENER."""
        snap = cls.get_cycle_snapshot(db, force_refresh=False)
        states = snap.get("board_states") or {}
        div = snap.get("divergence") or {}
        overall_label = snap.get("overall_phase_label", cls.PHASES["RANGE_ROTATION"])
        gearing = snap.get("gearing_overlay") or {}
        analogs = snap.get("analogs") or {}

        lines = [
            f"- **综合周期定位**: {overall_label} (`{snap.get('overall_phase')}`)",
            f"- **三板指分化**: `{div.get('mode', 'MIXED')}` — {div.get('note', '')}",
        ]

        for b in ("SH_MAIN", "CHINEXT", "STAR50"):
            st = states.get(b) or {}
            lbl = st.get("label", b)
            if st.get("data_ok"):
                lines.append(
                    f"  - **{lbl}**: {st.get('phase_label')} | 3Y分位 {st.get('hist_pct_3y')}% | "
                    f"年线偏离 {st.get('ma250_diff_pct'):+.1f}% | 20D/60D {st.get('ret_20d_pct'):+.1f}%/{st.get('ret_60d_pct'):+.1f}% | "
                    f"量能 `{st.get('turnover_state')}`({st.get('vol_ratio_20')}x)"
                )
            else:
                lines.append(f"  - **{lbl}**: {st.get('phase_label')} (行情暂缺，默认震荡)")

        cons = (consumer or "COORDINATOR").upper()
        if cons == "SCREENER":
            hints = []
            for mode, tag in (("SHORT_TERM", "短线"), ("MID_TERM", "中线"), ("LONG_TERM", "长线"), ("ETF_DCA", "ETF定投")):
                h = (gearing.get(mode) or {}).get("screener_hint", "")
                if h:
                    hints.append(f"{tag}:{h}")
            if hints:
                lines.append("- **客观选股周期提示**: " + " | ".join(hints))
            return "\n".join(lines)

        # Non-screener consumers get top historical analog per board + gearing hints
        analog_lines = []
        for b in ("SH_MAIN", "CHINEXT", "STAR50"):
            top_list = analogs.get(b) or []
            if top_list:
                top = top_list[0]
                lessons = (top.get("lessons") or [])[:2]
                lesson_str = "；".join(lessons) if lessons else "无"
                analog_lines.append(
                    f"  - {states.get(b, {}).get('label', b)} ≈ [{top.get('node_date')}] {top.get('title')} "
                    f"(相似度 {top.get('similarity')}%) → 经验: {lesson_str}"
                )
        if analog_lines:
            lines.append("- **历史最相似拐点(仅供参考，须说明差异点)**:")
            lines.extend(analog_lines)

        gear_parts = []
        for mode, tag in (("SHORT_TERM", "短线"), ("MID_TERM", "中线"), ("LONG_TERM", "长线"), ("ETF_DCA", "定投")):
            g = gearing.get(mode) or {}
            allow_txt = "允许新开" if g.get("allow_new_entries", True) else "暂停新开"
            gear_parts.append(f"{tag}×{g.get('position_cap_multiplier', 1.0)}({allow_txt})")
        lines.append("- **周期换挡建议**: " + " | ".join(gear_parts))

        return "\n".join(lines)
