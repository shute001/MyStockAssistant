from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from typing import Optional
from sqlalchemy.orm import Session

from database import get_db, EtfDcaPaperPlan, EtfDcaPaperLog
from services.etf_dca_paper import EtfDcaPaperService

router = APIRouter(prefix="/etf-dca", tags=["ETF DCA Paper Trading & Selection"])


class CreatePaperPlanRequest(BaseModel):
    symbol: str = Field(description="6位ETF代码，如 510300 / 512480")
    name: Optional[str] = None
    strategy_id: str = Field(default="ETF_WEEKLY_INFLECTION_DCA")
    total_budget: float = Field(default=30000.0, ge=1000.0)
    base_tranches: int = Field(default=20, ge=2, le=200)
    per_installment_amount: Optional[float] = Field(default=None, ge=100.0, description="每次基础定投金额(元)，未填则按总预算÷份数均分")
    dca_interval_days: int = Field(default=10, ge=1, le=30)
    dca_weekday: int = Field(default=-1, ge=-1, le=4)
    max_entry_pct: float = Field(default=55.0, ge=20.0, le=75.0)
    tp1_pct: float = Field(default=0.18, ge=0.08, le=0.40)
    tp2_pct: float = Field(default=0.32, ge=0.15, le=0.60)
    tail_drawdown_pct: float = Field(default=0.12, ge=0.05, le=0.25)
    buy_initial_now: bool = Field(default=True, description="是否立即按现价模拟建首笔底仓")


class UpdatePaperPlanRequest(BaseModel):
    status: Optional[str] = None
    total_budget: Optional[float] = Field(default=None, ge=1000.0)
    base_tranches: Optional[int] = Field(default=None, ge=2, le=200)
    per_installment_amount: Optional[float] = Field(default=None, ge=100.0)
    dca_interval_days: Optional[int] = Field(default=None, ge=1, le=30)
    max_entry_pct: Optional[float] = Field(default=None, ge=20.0, le=75.0)


@router.get("/candidates")
def scan_dca_etf_candidates(limit: int = Query(15, ge=5, le=40), db: Session = Depends(get_db)):
    """扫描核心30只ETF+自选ETF，按3年历史百分位与周线拐头排序推荐当下最适合定投建仓的ETF"""
    return EtfDcaPaperService.scan_dca_etf_candidates(db, limit=limit)


@router.get("/plans")
def list_paper_plans(db: Session = Depends(get_db)):
    """获取所有 ETF 定投模拟盘计划、实时盈亏与逐笔流水"""
    return EtfDcaPaperService.list_paper_plans(db)


@router.post("/plans")
def create_paper_plan(req: CreatePaperPlanRequest, db: Session = Depends(get_db)):
    """新建一只 ETF 的定投模拟盘计划（可选立即模拟建首笔底仓）"""
    try:
        return EtfDcaPaperService.create_paper_plan(
            db=db,
            symbol=req.symbol,
            name=req.name,
            strategy_id=req.strategy_id,
            total_budget=req.total_budget,
            base_tranches=req.base_tranches,
            per_installment_amount=req.per_installment_amount,
            dca_interval_days=req.dca_interval_days,
            dca_weekday=req.dca_weekday,
            max_entry_pct=req.max_entry_pct,
            tp1_pct=req.tp1_pct,
            tp2_pct=req.tp2_pct,
            tail_drawdown_pct=req.tail_drawdown_pct,
            buy_initial_now=req.buy_initial_now,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"创建模拟盘计划失败: {str(e)}")


@router.post("/plans/step-all")
async def step_all_paper_plans(push_wechat: bool = Query(False), db: Session = Depends(get_db)):
    """立即按实时行情推进所有运行中的 ETF 定投模拟盘（检查定投加仓与三档分批止盈）"""
    return await EtfDcaPaperService.evaluate_and_step_all_plans(db, push_wechat=push_wechat)


@router.put("/plans/{plan_id}")
def update_paper_plan(plan_id: int, req: UpdatePaperPlanRequest, db: Session = Depends(get_db)):
    plan = db.query(EtfDcaPaperPlan).filter(EtfDcaPaperPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="未找到该模拟盘计划")
    if req.status in ("ACTIVE", "PAUSED", "COMPLETED"):
        plan.status = req.status
    if req.base_tranches is not None and 2 <= req.base_tranches <= 200:
        plan.base_tranches = req.base_tranches
    if req.per_installment_amount is not None and req.per_installment_amount >= 100:
        plan.per_installment_amount = round(float(req.per_installment_amount), 2)
    if req.total_budget is not None and req.total_budget >= 1000:
        plan.total_budget = round(float(req.total_budget), 2)
        if req.per_installment_amount is None:
            plan.per_installment_amount = round(plan.total_budget / max(plan.base_tranches or 1, 1), 2)
    elif req.per_installment_amount is not None or req.base_tranches is not None:
        eff_per = float(plan.per_installment_amount or 0.0)
        if eff_per > 0:
            plan.total_budget = round(max(1000.0, eff_per * max(plan.base_tranches or 1, 1)), 2)
    if req.dca_interval_days is not None and req.dca_interval_days >= 1:
        plan.dca_interval_days = req.dca_interval_days
    if req.max_entry_pct is not None and 20 <= req.max_entry_pct <= 75:
        plan.max_entry_pct = req.max_entry_pct
    db.commit()
    return {
        "status": "success",
        "message": "模拟盘计划已更新",
        "total_budget": plan.total_budget,
        "base_tranches": plan.base_tranches,
        "per_installment_amount": plan.per_installment_amount,
    }


@router.delete("/plans/{plan_id}")
def delete_paper_plan(plan_id: int, db: Session = Depends(get_db)):
    plan = db.query(EtfDcaPaperPlan).filter(EtfDcaPaperPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status_code=404, detail="未找到该模拟盘计划")
    db.query(EtfDcaPaperLog).filter(EtfDcaPaperLog.plan_id == plan_id).delete()
    db.delete(plan)
    db.commit()
    return {"status": "success", "message": "已删除该模拟盘计划及流水"}
