import asyncio
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from database import TradeRecord, bj_now, get_db
from services.etf_dca_paper import EtfDcaPaperService
from services.market_data import MarketDataService
from services.screener_tracker import ScreenerTrackerService
from services.stock_paper_engine import StockPaperEngine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/paper-center", tags=["Unified Multi-Sleeve Paper Center"])


class ApplyEvolutionRequest(BaseModel):
    proposed_config: Dict[str, Any] = Field(description="经回测闸门验证后的候选策略与风控参数")
    summary: Optional[str] = Field(default=None, description="进化提案摘要说明")
    proposed_summary: Optional[str] = Field(default=None, description="进化提案摘要说明（兼容字段）")
    account_mode: str = Field(default="MID_TERM", description="目标账本：SHORT_TERM | MID_TERM | LONG_TERM | ETF_DCA")
    gate_status: str = Field(default="APPROVED", description="回测闸门状态")
    force_apply: bool = Field(default=False, description="是否强制应用（即使回测闸门未通过）")
    metrics: Optional[Dict[str, Any]] = Field(default=None, description="可选回测与诊断指标快照")


# Backward-compatible alias
ApplyEvolutionProposalRequest = ApplyEvolutionRequest


class RollbackEvolutionRequest(BaseModel):
    account_mode: str = Field(..., description="目标账本：SHORT_TERM | MID_TERM | LONG_TERM | ETF_DCA")
    audit_log_id: Optional[int] = Field(default=None, description="可选：指定回滚的审计日志ID；留空则回滚最近一次已应用记录")


class ManualOpenRequest(BaseModel):
    symbol: str = Field(..., description="标的代码，如 600519 或 510300")
    name: Optional[str] = Field(default=None, description="标的名称（留空自动补全）")
    account_mode: str = Field(default="MID_TERM", description="目标账本：SHORT_TERM | MID_TERM | LONG_TERM | ETF_DCA")
    strategy_id: Optional[str] = Field(default=None, description="可选战法ID")
    stop_loss_price: Optional[float] = Field(default=None, description="可选硬止损价（ETF_DCA将忽略）")
    target_price: Optional[float] = Field(default=None, description="可选目标止盈价")
    total_budget: Optional[float] = Field(default=30000.0, description="仅ETF_DCA有效：计划总预算")
    base_tranches: Optional[int] = Field(default=20, description="仅ETF_DCA有效：基础定投份数")


class MirrorToRealRequest(BaseModel):
    symbol: str = Field(..., description="标的代码")
    name: Optional[str] = Field(default=None, description="标的名称")
    action: str = Field(..., description="交易方向：BUY | SELL")
    price: float = Field(..., gt=0, description="成交参考价")
    shares: int = Field(..., gt=0, description="成交股数")
    account_mode: Optional[str] = Field(default="MID_TERM", description="来源模拟账本模式")
    reason: Optional[str] = Field(default=None, description="模拟触发原因/交易理由")


@router.get("/overview")
def get_paper_center_overview(db: Session = Depends(get_db)):
    """获取统一多账本虚拟模拟盘总览（合并资产摘要 + 4账本独立明细 + 跨账本风控 + 实盘镜像信号）"""
    try:
        return StockPaperEngine.get_unified_paper_dashboard(db)
    except Exception as e:
        logger.error(f"Failed to load unified paper center overview: {e}")
        raise HTTPException(status_code=500, detail=f"获取模拟盘总览失败: {str(e)}")


@router.post("/step-all")
async def step_all_paper_tracks(
    push_wechat: bool = Query(False, description="是否向微信推送 ETF 定投调仓提醒"),
    db: Session = Depends(get_db),
):
    """立即按实时行情联合推进全部分账本（短线/中线/长线个股账本 + ETF定投账本）"""
    try:
        stock_step = StockPaperEngine.step_all_stock_positions(db)
        etf_step = await EtfDcaPaperService.evaluate_and_step_all_plans(db, push_wechat=push_wechat)
        stock_triggered = len((stock_step or {}).get("triggered_actions") or [])
        etf_triggered = len((etf_step or {}).get("triggered_actions") or [])
        return {
            "status": "success",
            "stock_step": stock_step,
            "etf_step": etf_step,
            "total_triggered": stock_triggered + etf_triggered,
        }
    except Exception as e:
        logger.error(f"Failed to step multi-sleeve paper books: {e}")
        raise HTTPException(status_code=500, detail=f"推进模拟盘失败: {str(e)}")


@router.post("/stock-track/close/{pos_id}")
def manual_close_stock_position(pos_id: int, db: Session = Depends(get_db)):
    """手动按现价模拟平仓指定个股虚拟持仓"""
    try:
        result = StockPaperEngine.manual_close_position(db, pos_id)
        if isinstance(result, dict) and result.get("status") == "error":
            raise HTTPException(status_code=400, detail=result.get("message") or result.get("detail") or "平仓失败")
        return result
    except HTTPException:
        raise
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Failed to manual close stock paper position {pos_id}: {e}")
        raise HTTPException(status_code=500, detail=f"模拟平仓失败: {str(e)}")


@router.post("/stock-track/reset")
def reset_stock_paper_book(
    account_mode: Optional[str] = Query(
        None,
        description="可选：仅重置指定子账本 (SHORT_TERM / MID_TERM / LONG_TERM)；留空则重置全部个股子账本",
    ),
    db: Session = Depends(get_db),
):
    """重置指定或全部个股虚拟模拟账本（清空持仓与成交流水，恢复初始虚拟本金）"""
    try:
        return StockPaperEngine.reset_stock_book(db, account_mode=account_mode)
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Failed to reset stock paper book (account_mode={account_mode}): {e}")
        raise HTTPException(status_code=500, detail=f"重置个股模拟账本失败: {str(e)}")


@router.post("/manual-open")
def manual_open_paper_position(req: ManualOpenRequest, db: Session = Depends(get_db)):
    """手动将标的建仓入账到指定模拟子账本（SHORT_TERM / MID_TERM / LONG_TERM / ETF_DCA）"""
    try:
        mode = ScreenerTrackerService.normalize_account_mode(req.account_mode)
        if mode == "ETF_DCA":
            dca_cfg = ScreenerTrackerService.get_mode_strategy_config(db, "ETF_DCA")
            return EtfDcaPaperService.create_paper_plan(
                db=db,
                symbol=req.symbol,
                name=req.name,
                strategy_id=req.strategy_id or "ETF_WEEKLY_INFLECTION_DCA",
                total_budget=float(req.total_budget or 30000.0),
                base_tranches=int(req.base_tranches or 20),
                max_entry_pct=float(dca_cfg.get("max_entry_pct") or 55.0),
                tp1_pct=float(dca_cfg.get("tp1_pct") or 0.18),
                tp2_pct=float(dca_cfg.get("tp2_pct") or 0.32),
                tail_drawdown_pct=float(dca_cfg.get("tail_drawdown_pct") or 0.12),
                buy_initial_now=True,
            )
        return StockPaperEngine.manual_open_position(
            db=db,
            symbol=req.symbol,
            name=req.name,
            account_mode=mode,
            strategy_id=req.strategy_id,
            stop_loss_price=req.stop_loss_price,
            target_price=req.target_price,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Failed to manual open paper position {req.symbol} into {req.account_mode}: {e}")
        raise HTTPException(status_code=500, detail=f"手动入账模拟盘失败: {str(e)}")


@router.post("/mirror-to-real")
def mirror_paper_signal_to_real(req: MirrorToRealRequest, db: Session = Depends(get_db)):
    """一键将模拟盘触发的调仓信号镜像登记到实盘交易流水（is_planned=True）"""
    try:
        action_u = str(req.action or "").strip().upper()
        if action_u not in ("BUY", "SELL"):
            raise ValueError("action 必须为 BUY 或 SELL")

        sym = MarketDataService.format_symbol(req.symbol)
        if not sym:
            raise ValueError("标的代码无效")

        mode_u = ScreenerTrackerService.normalize_account_mode(req.account_mode)
        resolved_name = (req.name or "").strip() or MarketDataService.get_stock_name(sym) or sym
        is_etf = ScreenerTrackerService._is_etf_symbol(sym)
        precision = 3 if is_etf else 2
        px = round(float(req.price), precision)
        vol = int(req.shares)
        amount = round(px * vol, 2)
        comm = max(round(amount * 0.00025, 2), 5.0)
        stamp = round(amount * 0.0005, 2) if (action_u == "SELL" and not is_etf) else 0.0
        fee = round(comm + stamp, 2)

        tag = f"模拟盘镜像({mode_u})"
        reason_txt = (req.reason or "").strip() or f"来自 {mode_u} 模拟账本一键实盘镜像"

        record = TradeRecord(
            symbol=sym,
            name=resolved_name,
            trade_type=action_u,
            price=px,
            volume=vol,
            amount=amount,
            trade_date=bj_now(),
            fee=fee,
            strategy_reason=reason_txt,
            is_planned=True,
            trade_tag=tag,
            created_at=bj_now(),
        )
        db.add(record)
        db.commit()
        db.refresh(record)

        action_cn = "买入" if action_u == "BUY" else "卖出"
        return {
            "status": "success",
            "trade_id": record.id,
            "symbol": record.symbol,
            "name": record.name,
            "action": record.trade_type,
            "price": record.price,
            "shares": record.volume,
            "amount": record.amount,
            "fee": record.fee,
            "account_mode": mode_u,
            "is_planned": True,
            "trade_tag": record.trade_tag,
            "message": f"已一键镜像登记实盘{action_cn}：{record.name}({record.symbol}) ¥{record.price} × {record.volume}股 [{record.trade_tag}]",
        }
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        db.rollback()
        logger.error(f"Failed to mirror paper signal to real trade log: {e}")
        raise HTTPException(status_code=500, detail=f"实盘镜像登记失败: {str(e)}")


@router.post("/evolution/propose")
async def propose_gated_evolution(
    account_mode: str = Query("MID_TERM", description="目标进化子账本：SHORT_TERM | MID_TERM | LONG_TERM | ETF_DCA"),
    force_offline: bool = Query(False, description="是否跳过历史回测网络拉取（离线预览模式）"),
    db: Session = Depends(get_db),
):
    """按分层样本门槛与冷却节奏运行诊断归因与历史回测闸门，生成指定子账本的进化提案"""
    try:
        return await asyncio.to_thread(
            ScreenerTrackerService.propose_backtest_gated_evolution,
            db,
            account_mode,
            force_offline,
        )
    except Exception as e:
        logger.error(f"Failed to propose backtest-gated evolution (mode={account_mode}): {e}")
        raise HTTPException(status_code=500, detail=f"生成回测闸门进化提案失败: {str(e)}")


@router.post("/evolution/apply")
def apply_gated_evolution(req: ApplyEvolutionRequest, db: Session = Depends(get_db)):
    """应用指定子账本的进化提案，同步更新参数并写入审计日志与冷却期"""
    try:
        eff_summary = (req.proposed_summary or req.summary or "").strip()
        return ScreenerTrackerService.apply_gated_evolution_proposal(
            db=db,
            proposed_config=req.proposed_config,
            proposed_summary=eff_summary,
            gate_status=req.gate_status,
            force_apply=req.force_apply,
            account_mode=req.account_mode,
            metrics=req.metrics,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Failed to apply gated evolution proposal (mode={req.account_mode}): {e}")
        raise HTTPException(status_code=500, detail=f"应用进化提案失败: {str(e)}")


@router.post("/evolution/rollback")
def rollback_gated_evolution(req: RollbackEvolutionRequest, db: Session = Depends(get_db)):
    """将指定子账本参数回滚至进化前的审计快照"""
    try:
        return ScreenerTrackerService.rollback_evolution(
            db=db,
            account_mode=req.account_mode,
            audit_log_id=req.audit_log_id,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.error(f"Failed to rollback evolution (mode={req.account_mode}): {e}")
        raise HTTPException(status_code=500, detail=f"回滚进化参数失败: {str(e)}")


@router.get("/evolution/history")
def get_evolution_history(
    account_mode: Optional[str] = Query(None, description="可选：按子账本过滤 SHORT_TERM | MID_TERM | LONG_TERM | ETF_DCA"),
    limit: int = Query(20, ge=1, le=50, description="返回记录条数"),
    db: Session = Depends(get_db),
):
    """查询各子账本的进化提案、已应用与回滚审计历史"""
    try:
        history = ScreenerTrackerService.list_evolution_history(db=db, account_mode=account_mode, limit=limit)
        return {
            "status": "success",
            "account_mode": ScreenerTrackerService.normalize_account_mode(account_mode) if account_mode else None,
            "count": len(history),
            "history": history,
        }
    except Exception as e:
        logger.error(f"Failed to fetch evolution history: {e}")
        raise HTTPException(status_code=500, detail=f"获取进化审计历史失败: {str(e)}")
