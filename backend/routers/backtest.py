import json
from fastapi import APIRouter, Depends, Query, HTTPException
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import desc

from database import get_db, BacktestRunRecord, bj_now
from services.backtest_engine import BacktestEngine
from services.market_data import MarketDataService

router = APIRouter(prefix="/backtest", tags=["Strategy Backtesting"])


class BacktestRunRequest(BaseModel):
    strategy_id: str = Field(default="WEEKLY_MA5_KDJ21", description="策略唯一标识符")
    target_type: str = Field(default="POOL", description="回测目标类型: SINGLE (单股) 或 POOL (股票池)")
    symbol: Optional[str] = Field(default=None, description="当 target_type=SINGLE 时指定的6位股票代码")
    pool_type: Optional[str] = Field(default="WATCHLIST", description="当 target_type=POOL 时指定的股票池: WATCHLIST | POSITIONS | CSI300_CORE | TECH_LEADERS | ETF_CORE")
    days: int = Field(default=500, description="回测历史时间跨度(交易日): 250(1年), 500(2年), 750(3年)")
    start_date: Optional[str] = Field(default=None, description="自定义回测起始日期 (YYYY-MM-DD)")
    end_date: Optional[str] = Field(default=None, description="自定义回测截止日期 (YYYY-MM-DD)")
    initial_capital: float = Field(default=100000.0, description="初始本金 (元)")
    slippage_rate: float = Field(default=0.0010, description="单边滑点率 (默认 0.10%)")
    commission_rate: float = Field(default=0.00025, description="双边佣金率 (默认 万2.5，最低5元)")
    stamp_duty_rate: float = Field(default=0.0005, description="卖出印花税率 (默认 0.05%)")
    custom_params: Optional[Dict[str, Any]] = Field(default=None, description="自定义策略参数")


@router.get("/strategies")
def get_strategies():
    """获取所有支持的历史回测策略列表及默认参数"""
    strategies = []
    for s_id, s_info in BacktestEngine.PRESET_STRATEGIES.items():
        strategies.append({
            "id": s_id,
            "name": s_info["name"],
            "tier": s_info["tier"],
            "description": s_info["description"],
            "default_params": s_info["default_params"]
        })
    return {"status": "success", "strategies": strategies}


@router.get("/pools")
def get_preset_pools():
    """获取所有可用的预设回测标的池"""
    pools = []
    for p_id, p_name in BacktestEngine.PRESET_POOLS.items():
        pools.append({
            "id": p_id,
            "name": p_name
        })
    return {"status": "success", "pools": pools}


@router.post("/run")
def run_strategy_backtest(req: BacktestRunRequest):
    """
    启动严防未来函数、计入真实交易摩擦 (T+1、印花税、佣金、滑点、涨跌停) 的策略回测
    """
    try:
        results = BacktestEngine.run_backtest(
            strategy_id=req.strategy_id,
            symbol=req.symbol if req.target_type == "SINGLE" else None,
            pool_type=req.pool_type if req.target_type == "POOL" else None,
            days=req.days,
            start_date=req.start_date,
            end_date=req.end_date,
            initial_capital=req.initial_capital,
            slippage_rate=req.slippage_rate,
            commission_rate=req.commission_rate,
            stamp_duty_rate=req.stamp_duty_rate,
            custom_params=req.custom_params
        )
        return results
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"回测执行异常: {str(e)}")



class BacktestAIOptimizeRequest(BaseModel):
    strategy_id: str = Field(description="策略唯一ID")
    strategy_name: str = Field(description="策略名称")
    test_days: int = Field(default=500)
    total_return_pct: float = Field(default=0.0)
    cagr: float = Field(default=0.0)
    benchmark_return_pct: float = Field(default=0.0)
    excess_return_pct: float = Field(default=0.0)
    win_rate: float = Field(default=0.0)
    profit_loss_ratio: float = Field(default=0.0)
    profit_factor: float = Field(default=0.0)
    max_drawdown: float = Field(default=0.0)
    sharpe_ratio: float = Field(default=0.0)
    sortino_ratio: float = Field(default=0.0)
    total_trades: int = Field(default=0)
    current_params: Dict[str, Any] = Field(default_factory=dict)
    trades: Optional[List[Dict[str, Any]]] = Field(default=None)
    dca_stats: Optional[Dict[str, Any]] = Field(default=None)
    comparison_results: Optional[List[Dict[str, Any]]] = Field(default=None)
    target_type: Optional[str] = Field(default=None, description="回测目标类型: SINGLE 或 POOL")
    symbol: Optional[str] = Field(default=None, description="单股代码")
    pool_type: Optional[str] = Field(default=None, description="股票池类型")
    start_date: Optional[str] = Field(default=None, description="回测起始日期")
    end_date: Optional[str] = Field(default=None, description="回测截止日期")
    initial_capital: Optional[float] = Field(default=100000.0, description="初始本金")
    slippage_rate: Optional[float] = Field(default=0.0010, description="单边滑点率")
    commission_rate: Optional[float] = Field(default=0.00025, description="双边佣金率")
    stamp_duty_rate: Optional[float] = Field(default=0.0005, description="卖出印花税率")
    per_strategy_params: Optional[Dict[str, Dict[str, Any]]] = Field(default=None, description="各策略独立参数映射")


class BacktestCompareDCARequest(BaseModel):
    target_type: str = Field(default="POOL")
    symbol: Optional[str] = Field(default=None)
    pool_type: Optional[str] = Field(default="ETF_CORE")
    days: int = Field(default=750)
    start_date: Optional[str] = Field(default=None)
    end_date: Optional[str] = Field(default=None)
    initial_capital: float = Field(default=100000.0)
    slippage_rate: float = Field(default=0.0010)
    commission_rate: float = Field(default=0.00025)
    stamp_duty_rate: float = Field(default=0.0005)
    custom_params: Optional[Dict[str, Any]] = Field(default=None)
    per_strategy_params: Optional[Dict[str, Dict[str, Any]]] = Field(default=None, description="各策略独立参数覆盖映射")


class BacktestSaveRecordRequest(BaseModel):
    strategy_id: str
    strategy_name: str
    is_dca: bool = False
    target_type: str = "POOL"
    symbol: Optional[str] = None
    pool_type: Optional[str] = None
    target_desc: Optional[str] = None
    test_days: int = 500
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    initial_capital: float = 100000.0
    params: Dict[str, Any] = Field(default_factory=dict)
    total_return_pct: float = 0.0
    annualized_return_pct: float = 0.0
    benchmark_return_pct: float = 0.0
    alpha_pct: float = 0.0
    max_drawdown_pct: float = 0.0
    sharpe_ratio: float = 0.0
    win_rate: float = 0.0
    profit_loss_ratio: float = 0.0
    total_trades: int = 0
    total_dca_buys: int = 0
    partial_tp_count: int = 0
    note: Optional[str] = None


@router.post("/compare-dca")
def compare_dca_strategies(req: BacktestCompareDCARequest):
    """一键横向 PK 三种长线 ETF 定投方案（低位周线拐头 / 历史百分位金字塔 / 年线下方吸筹）"""
    try:
        return BacktestEngine.compare_dca_strategies(
            symbol=req.symbol if req.target_type == "SINGLE" else None,
            pool_type=req.pool_type if req.target_type == "POOL" else None,
            days=req.days,
            start_date=req.start_date,
            end_date=req.end_date,
            initial_capital=req.initial_capital,
            slippage_rate=req.slippage_rate,
            commission_rate=req.commission_rate,
            stamp_duty_rate=req.stamp_duty_rate,
            custom_params=req.custom_params,
            per_strategy_params=req.per_strategy_params,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"三方案定投比对异常: {str(e)}")


@router.post("/records")
def save_backtest_record(req: BacktestSaveRecordRequest, db: Session = Depends(get_db)):
    """保存本次回测结果及参数快照到数据库，便于后续对比与复用"""
    rec = BacktestRunRecord(
        strategy_id=req.strategy_id,
        strategy_name=req.strategy_name,
        is_dca=req.is_dca,
        target_type=req.target_type,
        symbol=req.symbol,
        pool_type=req.pool_type,
        target_desc=req.target_desc,
        test_days=req.test_days,
        start_date=req.start_date,
        end_date=req.end_date,
        initial_capital=req.initial_capital,
        params_json=json.dumps(req.params or {}, ensure_ascii=False),
        total_return_pct=req.total_return_pct,
        annualized_return_pct=req.annualized_return_pct,
        benchmark_return_pct=req.benchmark_return_pct,
        alpha_pct=req.alpha_pct,
        max_drawdown_pct=req.max_drawdown_pct,
        sharpe_ratio=req.sharpe_ratio,
        win_rate=req.win_rate,
        profit_loss_ratio=req.profit_loss_ratio,
        total_trades=req.total_trades,
        total_dca_buys=req.total_dca_buys,
        partial_tp_count=req.partial_tp_count,
        note=req.note,
        created_at=bj_now(),
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return {"status": "success", "id": rec.id, "message": "回测结果与参数已保存"}


@router.get("/records")
def list_backtest_records(limit: int = Query(30, ge=1, le=100), db: Session = Depends(get_db)):
    """查询历史保存的回测记录列表"""
    rows = db.query(BacktestRunRecord).order_by(desc(BacktestRunRecord.id)).limit(limit).all()
    items = []
    for r in rows:
        try:
            p_obj = json.loads(r.params_json) if r.params_json else {}
        except Exception:
            p_obj = {}
        items.append({
            "id": r.id,
            "strategy_id": r.strategy_id,
            "strategy_name": r.strategy_name,
            "is_dca": r.is_dca,
            "target_type": r.target_type,
            "symbol": r.symbol,
            "pool_type": r.pool_type,
            "target_desc": r.target_desc,
            "test_days": r.test_days,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "initial_capital": r.initial_capital,
            "params": p_obj,
            "total_return_pct": r.total_return_pct,
            "annualized_return_pct": r.annualized_return_pct,
            "benchmark_return_pct": r.benchmark_return_pct,
            "alpha_pct": r.alpha_pct,
            "max_drawdown_pct": r.max_drawdown_pct,
            "sharpe_ratio": r.sharpe_ratio,
            "win_rate": r.win_rate,
            "profit_loss_ratio": r.profit_loss_ratio,
            "total_trades": r.total_trades,
            "total_dca_buys": r.total_dca_buys,
            "partial_tp_count": r.partial_tp_count,
            "note": r.note,
            "created_at": r.created_at.strftime("%Y-%m-%d %H:%M") if r.created_at else "",
        })
    return {"status": "success", "records": items}


@router.delete("/records/{record_id}")
def delete_backtest_record(record_id: int, db: Session = Depends(get_db)):
    """删除一条保存的回测记录"""
    rec = db.query(BacktestRunRecord).filter(BacktestRunRecord.id == record_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="未找到该回测记录")
    db.delete(rec)
    db.commit()
    return {"status": "success", "message": "已删除回测记录"}


@router.post("/ai-optimize")
async def ai_optimize_backtest(req: BacktestAIOptimizeRequest, db: Session = Depends(get_db)):
    """
    AI 量化架构师：全维归因分析回测表现，诊断胜率/盈亏比/回撤瓶颈，并生成推荐优化参数
    """
    try:
        from services.llm_engine import MultiLLMEngine
        result = await MultiLLMEngine.optimize_backtest_strategy(db, req.dict())
        return result
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"AI参数调优异常: {str(e)}")
