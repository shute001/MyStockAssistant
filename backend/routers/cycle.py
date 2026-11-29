"""
REST API Router for A-Share Historical Cycle Atlas & 6-Phase Gearing Engine.
Mounted under settings.API_V1_STR (/api/v1/cycle/...).
"""

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import HistoricalCycleCase, get_db
from services.cycle_playbook import CyclePlaybookEngine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/cycle", tags=["A-Share Cycle Atlas & Playbook"])


class ClassifyPolicyRequest(BaseModel):
    title: str = Field(..., description="政策或新闻标题")
    content: Optional[str] = Field(default="", description="可选正文或摘要")


@router.get("/snapshot")
def get_cycle_snapshot(
    force_refresh: bool = Query(default=False, description="是否忽略10分钟缓存强制刷新三大板指状态"),
    db: Session = Depends(get_db),
):
    """Get unified 3-board cycle state, divergence, overall phase, top analogs, policy reactions & gearing overlay."""
    return CyclePlaybookEngine.get_cycle_snapshot(db, force_refresh=force_refresh)


@router.get("/cases")
def list_cycle_cases(
    board: Optional[str] = Query(default=None, description="SH_MAIN | CHINEXT | STAR50 | ALL"),
    inflection_type: Optional[str] = Query(default=None, description="拐点类型过滤"),
    keyword: Optional[str] = Query(default=None, description="关键词搜索"),
    db: Session = Depends(get_db),
):
    """List historical bull/bear inflection cases sorted by board and node_date."""
    return CyclePlaybookEngine.list_cases(
        db,
        board=board,
        inflection_type=inflection_type,
        keyword=keyword,
    )


@router.post("/cases")
def create_cycle_case(
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
):
    """Create or upsert a user-curated historical inflection case."""
    try:
        return CyclePlaybookEngine.upsert_user_case(db, payload)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"create_cycle_case failed: {e}")
        raise HTTPException(status_code=500, detail=f"创建历史拐点失败: {e}")


@router.put("/cases/{case_id}")
def update_cycle_case(
    case_id: int,
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
):
    """Update an existing historical inflection case by id."""
    try:
        return CyclePlaybookEngine.upsert_user_case(db, payload, case_id=case_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"update_cycle_case failed: {e}")
        raise HTTPException(status_code=500, detail=f"更新历史拐点失败: {e}")


@router.delete("/cases/{case_id}")
def delete_cycle_case(
    case_id: int,
    db: Session = Depends(get_db),
):
    """Delete a user-created or auto-archived case. Built-in curated cases cannot be deleted."""
    row = db.query(HistoricalCycleCase).filter(HistoricalCycleCase.id == case_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="未找到对应的历史拐点记录")
    if row.is_builtin:
        raise HTTPException(status_code=400, detail="内置历史拐点不可删除")
    ok = CyclePlaybookEngine.delete_case(db, case_id)
    return {"deleted": ok, "id": case_id}


@router.post("/cases/verify")
def verify_cycle_cases(
    board: Optional[str] = Query(default=None, description="可选：仅核验指定板指 SH_MAIN | CHINEXT | STAR50"),
    db: Session = Depends(get_db),
):
    """Verify nominal case point levels against real index K-line windows (3% tolerance)."""
    return CyclePlaybookEngine.verify_cases_with_kline(db, board=board)


@router.post("/cases/seed")
def seed_cycle_cases(db: Session = Depends(get_db)):
    """Upsert built-in curated historical cases without overwriting user-edited rows."""
    count = CyclePlaybookEngine.seed_builtin_cases(db)
    return {"seeded": count}


@router.get("/analogs")
def get_cycle_analogs(
    board: str = Query(default="ALL", description="ALL | SH_MAIN | CHINEXT | STAR50"),
    top_k: int = Query(default=3, ge=1, le=10, description="每个板指返回的相似历史拐点数量"),
    db: Session = Depends(get_db),
):
    """Match current board state and recent policy context to the most similar historical analogs."""
    return CyclePlaybookEngine.match_historical_analogs(db, board=board, top_k=top_k)


@router.get("/policy-reactions")
def list_policy_reactions(
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """List tracked post-policy T+1/T+5/T+20 market reaction records."""
    return CyclePlaybookEngine.list_policy_reactions(db, limit=limit)


@router.post("/policy-reactions/track")
def track_policy_reactions(
    lookback_days: int = Query(default=30, ge=1, le=180),
    db: Session = Depends(get_db),
):
    """Trigger immediate backfill of T+1/T+5/T+20 market reactions for recent major policies."""
    tracked = CyclePlaybookEngine.track_policy_reactions(db, lookback_days=lookback_days)
    return {"tracked": tracked, "lookback_days": lookback_days}


@router.post("/auto-archive")
def trigger_auto_archive(db: Session = Depends(get_db)):
    """Scan recent 120 bars per board and auto-archive confirmed >=10% swing extremes."""
    archived = CyclePlaybookEngine.auto_archive_new_inflections(db)
    return {"archived": archived}


@router.post("/classify-policy")
def classify_policy(req: ClassifyPolicyRequest):
    """Classify a policy headline/content into S/A/B grade and EASING/TIGHTENING/NEUTRAL direction."""
    return CyclePlaybookEngine.classify_policy_grade(req.title, req.content or "")
