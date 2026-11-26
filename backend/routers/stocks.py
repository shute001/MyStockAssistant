from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session
from typing import List, Optional
from pydantic import BaseModel
from database import get_db, Stock, Position, Watchlist, PositionCondition, AlertNotification, MacroPolicyEvent, bj_now
from services.market_data import MarketDataService
from services.condition_engine import ConditionEngine

router = APIRouter(prefix="/stocks", tags=["Stocks & Portfolio"])

def resolve_stock_name(symbol: str, raw_name: Optional[str] = None) -> str:
    clean_sym = MarketDataService.format_symbol(symbol)
    if not raw_name or raw_name.strip().isdigit() or raw_name.strip() == clean_sym or "代码" in raw_name or "股票" in raw_name or "K线" in raw_name:
        real_name = MarketDataService.get_stock_name(clean_sym)
        if real_name and not real_name.isdigit():
            return real_name
    return raw_name or MarketDataService.get_stock_name(clean_sym)


# Pydantic Schemas
class PositionCreate(BaseModel):
    symbol: str
    name: Optional[str] = None
    cost_price: float
    current_volume: int
    strategy_tag: Optional[str] = "长线定投"

class PositionStrategyTagUpdate(BaseModel):
    strategy_tag: str

class WatchlistCreate(BaseModel):
    symbol: str
    name: Optional[str] = None
    category: Optional[str] = "观察池"
    target_buy_price: Optional[float] = None
    stop_loss_price: Optional[float] = None
    remark: Optional[str] = None

@router.get("/portfolio/risk-analysis")
def get_portfolio_risk_analysis(db: Session = Depends(get_db)):
    """Compute portfolio sector concentration, 60-day return correlation matrix, CSI300 Beta, 95% VaR, and stop-loss coverage."""
    from services.portfolio_risk import PortfolioRiskService
    return PortfolioRiskService.analyze_portfolio_risk(db)


@router.get("/positions")
def get_positions(
    status: Optional[str] = Query("ACTIVE"),
    include_zero: bool = Query(False),
    db: Session = Depends(get_db)
):
    """Fetch all holding positions with real-time indicators in ultra-fast batch mode"""
    if status == "CLEARED":
        pos_cleared = db.query(Position).filter(
            (Position.current_volume <= 0) | (Position.strategy_tag == "历史清仓")
        ).all()

        watch_cleared = db.query(Watchlist).filter(
            Watchlist.category.like("%清仓%") | Watchlist.category.like("%历史持仓%")
        ).all()

        symbols_map = {}
        for p in pos_cleared:
            symbols_map[p.symbol] = {
                "id": p.id,
                "symbol": p.symbol,
                "cost_price": p.cost_price,
                "strategy_tag": "历史清仓"
            }
        for w in watch_cleared:
            if w.symbol not in symbols_map:
                symbols_map[w.symbol] = {
                    "id": w.id,
                    "symbol": w.symbol,
                    "cost_price": w.target_buy_price or 0.0,
                    "strategy_tag": "历史清仓"
                }

        if not symbols_map:
            return []

        symbols = list(symbols_map.keys())
        batch_quotes = MarketDataService.get_batch_realtime_quotes(symbols)
        result = []
        for sym, data in symbols_map.items():
            stock = db.query(Stock).filter(Stock.symbol == sym).first()
            quote = batch_quotes.get(sym, {})
            real_name = quote.get("name") or (stock.name if stock and not stock.name.startswith("股票") else MarketDataService.get_stock_name(sym))
            cp = quote.get("current_price") or data["cost_price"]

            result.append({
                "id": data["id"],
                "symbol": sym,
                "name": real_name,
                "current_volume": 0,
                "available_volume": 0,
                "cost_price": round(data["cost_price"], 3),
                "current_price": round(cp, 3),
                "profit_loss": 0.0,
                "profit_ratio": 0.0,
                "today_profit_loss": 0.0,
                "today_profit_loss_ratio": quote.get("pct_chg_num", 0.0),
                "market_value": 0.0,
                "position_weight": 0.0,
                "market_name": "上海A股" if sym.startswith(("6", "5", "688")) else "深圳A股",
                "strategy_tag": "历史清仓",
                "total_cost": 0.0,
                "current_value": 0.0,
                "pct_chg": quote.get("pct_chg", "0.00%"),
                "ma_trend": "已清仓归档",
                "macd_status": "观察"
            })
        return result

    query = db.query(Position)
    if status == "ACTIVE" and not include_zero:
        query = query.filter(Position.current_volume > 0)

    positions = query.all()
    if not positions:
        return []



    symbols = [pos.symbol for pos in positions]
    batch_quotes = MarketDataService.get_batch_realtime_quotes(symbols)
    stocks_by_symbol = {stock.symbol: stock for stock in db.query(Stock).filter(Stock.symbol.in_(symbols)).all()}
    stocks_changed = False
    quote_health = MarketDataService.get_data_health()["quote"]
    result = []


    # Calculate total portfolio market value for position weights
    total_portfolio_market_value = 0.0
    for pos in positions:
        quote = batch_quotes.get(pos.symbol, {})
        cp = quote.get("current_price") or pos.cost_price
        total_portfolio_market_value += cp * pos.current_volume

    active_conds = db.query(PositionCondition.symbol).filter(
        PositionCondition.is_active == True,
        PositionCondition.is_triggered == False
    ).all()
    cond_count_map = {}
    for (csym,) in active_conds:
        cond_count_map[csym] = cond_count_map.get(csym, 0) + 1

    for pos in positions:
        stock = stocks_by_symbol.get(pos.symbol)
        quote = batch_quotes.get(pos.symbol, {})
        real_name = quote.get("name") or (stock.name if stock and not stock.name.startswith("股票") else MarketDataService.get_stock_name(pos.symbol))

        if not stock:
            stock = Stock(symbol=pos.symbol, name=real_name)
            db.add(stock)
            stocks_by_symbol[pos.symbol] = stock
            stocks_changed = True
        elif stock.name.startswith("股票") or stock.name != real_name:
            stock.name = real_name
            stocks_changed = True

        current_price = quote.get("current_price") or pos.cost_price
        pct_chg = quote.get("pct_chg", "0.00%")
        pct_num = quote.get("pct_chg_num", 0.0)

        total_cost = pos.cost_price * pos.current_volume
        current_value = current_price * pos.current_volume
        profit_loss = current_value - total_cost
        profit_ratio = (profit_loss / total_cost * 100.0) if total_cost > 0 else 0.0

        today_pl = (pct_num / 100.0) * current_value
        weight = (current_value / total_portfolio_market_value * 100.0) if total_portfolio_market_value > 0 else 0.0

        # Market Name Identification
        if pos.symbol.startswith(("6", "5", "688")):
            market_name = "上海A股"
        elif pos.symbol.startswith(("0", "3", "1", "15")):
            market_name = "深圳A股"
        else:
            market_name = "北京A股"

        result.append({
            "id": pos.id,
            "symbol": pos.symbol,
            "name": real_name,
            "current_volume": pos.current_volume,
            "available_volume": pos.current_volume,
            "cost_price": round(pos.cost_price, 3),
            "current_price": round(current_price, 3),
            "profit_loss": round(profit_loss, 3),
            "profit_ratio": round(profit_ratio, 3),
            "today_profit_loss": round(today_pl, 3),
            "today_profit_loss_ratio": round(pct_num, 3),
            "market_value": round(current_value, 3),
            "position_weight": round(weight, 2),
            "market_name": market_name,
            "strategy_tag": pos.strategy_tag,
            "total_cost": round(total_cost, 2),
            "current_value": round(current_value, 2),
            "pct_chg": pct_chg,
            "ma_trend": "多头震荡",
            "macd_status": "看多" if pct_num >= 0 else "回调",
            "support_price": round(current_price * 0.95, 2),
            "resistance_price": round(current_price * 1.05, 2),
            "condition_count": cond_count_map.get(pos.symbol, 0),
            "quote_status": "live" if quote else "unavailable",
            "quote_updated_at": quote_health.get("updated_at")
        })
    if stocks_changed:
        db.commit()
    return result


@router.post("/positions")
def create_position(item: PositionCreate, db: Session = Depends(get_db)):
    """Add or update a stock position"""
    symbol = MarketDataService.format_symbol(item.symbol)
    stock_name = item.name if (item.name and not item.name.startswith("股票")) else MarketDataService.get_stock_name(symbol)
    
    stock = db.query(Stock).filter(Stock.symbol == symbol).first()
    if not stock:
        stock = Stock(symbol=symbol, name=stock_name)
        db.add(stock)
        db.commit()
    elif stock.name.startswith("股票"):
        stock.name = stock_name
        db.commit()

    pos = db.query(Position).filter(Position.symbol == symbol).first()
    if pos:
        pos.cost_price = item.cost_price
        pos.current_volume = item.current_volume
        if item.strategy_tag:
            pos.strategy_tag = item.strategy_tag
    else:
        pos = Position(
            symbol=symbol,
            cost_price=item.cost_price,
            current_volume=item.current_volume,
            strategy_tag=item.strategy_tag or "长线持有"
        )
        db.add(pos)

    db.commit()
    db.refresh(pos)
    return {"status": "success", "id": pos.id}

@router.delete("/positions/{pos_id}")
def delete_position(pos_id: int, db: Session = Depends(get_db)):
    """Delete a holding position and cascade clean its monitoring conditions"""
    pos = db.query(Position).filter(Position.id == pos_id).first()
    if not pos:
        raise HTTPException(status_code=404, detail="Position not found")
    
    # 级联删除该标的的预警监控规则
    deleted_conds = db.query(PositionCondition).filter(PositionCondition.symbol == pos.symbol).delete()
    db.delete(pos)
    db.commit()
    return {"status": "success", "deleted_conditions_count": deleted_conds}

@router.patch("/positions/{pos_id}/strategy-tag")
def update_position_strategy_tag(
    pos_id: int, 
    item: PositionStrategyTagUpdate, 
    db: Session = Depends(get_db)
):
    """Update position investment horizon or strategy tag (e.g., 短线博弈, 中线波段, 长线定投, 网格底仓)"""
    pos = db.query(Position).filter(Position.id == pos_id).first()
    if not pos:
        raise HTTPException(status_code=404, detail="Position not found")
    pos.strategy_tag = item.strategy_tag.strip()
    db.commit()
    db.refresh(pos)
    return {"status": "success", "id": pos.id, "strategy_tag": pos.strategy_tag}


@router.get("/watchlists")
def get_watchlists(db: Session = Depends(get_db)):
    """Fetch all watchlist items with real-time indicators in ultra-fast batch mode"""
    watchlists = db.query(Watchlist).all()
    if not watchlists:
        return []

    symbols = [w.symbol for w in watchlists]
    batch_quotes = MarketDataService.get_batch_realtime_quotes(symbols)
    stocks_by_symbol = {stock.symbol: stock for stock in db.query(Stock).filter(Stock.symbol.in_(symbols)).all()}
    stocks_changed = False
    quote_health = MarketDataService.get_data_health()["quote"]
    result = []

    for w in watchlists:
        stock = stocks_by_symbol.get(w.symbol)
        quote = batch_quotes.get(w.symbol, {})
        real_name = quote.get("name") or (stock.name if stock and not stock.name.startswith("股票") else MarketDataService.get_stock_name(w.symbol))

        if not stock:
            stock = Stock(symbol=w.symbol, name=real_name)
            db.add(stock)
            stocks_by_symbol[w.symbol] = stock
            stocks_changed = True
        elif stock.name.startswith("股票") or stock.name != real_name:
            stock.name = real_name
            stocks_changed = True

        current_price = quote.get("current_price") or 0.0
        pct_chg = quote.get("pct_chg", "0.00%")

        result.append({
            "id": w.id,
            "symbol": w.symbol,
            "name": real_name,
            "category": w.category,
            "target_buy_price": w.target_buy_price,
            "stop_loss_price": w.stop_loss_price,
            "remark": w.remark,
            "current_price": current_price,
            "pct_chg": pct_chg,
            "ma_trend": "关注支撑",
            "macd_status": "看多" if quote.get("pct_chg_num", 0) >= 0 else "调整",
            "support_price": round(current_price * 0.95, 2) if current_price > 0 else None,
            "resistance_price": round(current_price * 1.05, 2) if current_price > 0 else None,
            "quote_status": "live" if quote else "unavailable",
            "quote_updated_at": quote_health.get("updated_at")
        })
    if stocks_changed:
        db.commit()
    return result

def normalize_categories(cat_str: Optional[str]) -> List[str]:
    if not cat_str:
        return ["默认自选"]
    cleaned = cat_str.replace("，", ",").replace("、", ",").replace("/", ",").replace("|", ",").replace(";", ",")
    cats = [c.strip() for c in cleaned.split(",") if c.strip()]
    return cats if cats else ["默认自选"]

def join_categories(cats: List[str]) -> str:
    unique = []
    for c in cats:
        c_clean = c.strip()
        if c_clean and c_clean not in unique:
            unique.append(c_clean)
    return ",".join(unique) if unique else "默认自选"

@router.post("/watchlists")
def create_watchlist(item: WatchlistCreate, db: Session = Depends(get_db)):
    """Add a stock to watchlist, or append new categories if already exists"""
    symbol = MarketDataService.format_symbol(item.symbol)
    stock_name = item.name if (item.name and not item.name.startswith("股票")) else MarketDataService.get_stock_name(symbol)
    
    stock = db.query(Stock).filter(Stock.symbol == symbol).first()
    if not stock:
        stock = Stock(symbol=symbol, name=stock_name)
        db.add(stock)
        db.commit()
    elif stock.name.startswith("股票"):
        stock.name = stock_name
        db.commit()

    w = db.query(Watchlist).filter(Watchlist.symbol == symbol).first()
    incoming_cats = normalize_categories(item.category)
    if not w:
        w = Watchlist(
            symbol=symbol,
            category=join_categories(incoming_cats),
            target_buy_price=item.target_buy_price,
            stop_loss_price=item.stop_loss_price,
            remark=item.remark
        )
        db.add(w)
        db.commit()
        db.refresh(w)
    else:
        # 已存在该自选股时，智能合并/追加新板块标签（实现单股同时属于多个板块）
        exist_cats = normalize_categories(w.category)
        for inc in incoming_cats:
            if inc and inc not in exist_cats:
                exist_cats.append(inc)
        w.category = join_categories(exist_cats)
        if item.target_buy_price is not None:
            w.target_buy_price = item.target_buy_price
        if item.stop_loss_price is not None:
            w.stop_loss_price = item.stop_loss_price
        if item.remark:
            w.remark = item.remark
        db.commit()
        db.refresh(w)

    # Background async sync 1-year K-line into SQLite for AI instant access
    import threading
    from database import SessionLocal
    def _bg_sync(sym):
        bg_db = SessionLocal()
        try:
            MarketDataService.sync_stock_klines_to_db(bg_db, sym, days=365)
        except Exception:
            pass
        finally:
            bg_db.close()
    threading.Thread(target=_bg_sync, args=(symbol,), daemon=True).start()

    return {"status": "success", "id": w.id, "category": w.category}

@router.get("/categories")
def get_categories(db: Session = Depends(get_db)):
    """Fetch distinct sector/category summary statistics for watchlist stocks"""
    watchlists = db.query(Watchlist).all()
    stats: Dict[str, int] = {}
    for w in watchlists:
        cats = normalize_categories(w.category)
        for cat in set(cats):
            stats[cat] = stats.get(cat, 0) + 1
    
    categories = [{"name": cat, "count": count} for cat, count in stats.items()]
    total_count = len(watchlists)
    return {
        "total_count": total_count,
        "categories": categories
    }

class CategoryUpdateItem(BaseModel):
    category: Optional[str] = None
    categories: Optional[List[str]] = None
    action: Optional[str] = "set"  # set, add, remove

class CategoryRenameItem(BaseModel):
    old_name: str
    new_name: str

@router.put("/watchlists/{w_id}/category")
def update_watchlist_category(w_id: int, item: CategoryUpdateItem, db: Session = Depends(get_db)):
    """Update or toggle categories for a watchlist stock"""
    w = db.query(Watchlist).filter(Watchlist.id == w_id).first()
    if not w:
        raise HTTPException(status_code=404, detail="Watchlist item not found")
    
    current_cats = normalize_categories(w.category)
    if item.categories is not None:
        w.category = join_categories(item.categories)
    elif item.action == "add" and item.category:
        add_cats = normalize_categories(item.category)
        for c in add_cats:
            if c not in current_cats:
                current_cats.append(c)
        w.category = join_categories(current_cats)
    elif item.action == "remove" and item.category:
        rm_target = item.category.strip()
        current_cats = [c for c in current_cats if c != rm_target]
        w.category = join_categories(current_cats)
    elif item.category is not None:
        w.category = join_categories(normalize_categories(item.category))
    
    db.commit()
    return {"status": "success", "id": w_id, "new_category": w.category}

@router.put("/categories/rename")
def rename_category(item: CategoryRenameItem, db: Session = Depends(get_db)):
    """Rename a sector/category across all watchlist stocks"""
    if not item.old_name or not item.new_name:
        raise HTTPException(status_code=400, detail="Invalid category names")
    
    old_n = item.old_name.strip()
    new_n = item.new_name.strip()
    items = db.query(Watchlist).all()
    updated_count = 0
    for w in items:
        cats = normalize_categories(w.category)
        if old_n in cats:
            new_cats = [new_n if c == old_n else c for c in cats]
            w.category = join_categories(new_cats)
            updated_count += 1
    db.commit()
    return {"status": "success", "updated_count": updated_count}

class BatchDeletePayload(BaseModel):
    ids: List[int]

class BatchCategoryRelocatePayload(BaseModel):
    ids: List[int]
    category: str
    mode: Optional[str] = "append"  # "append" 同时加入板块, "replace" 替换为该板块

@router.post("/watchlists/batch-delete")
def batch_delete_watchlists(payload: BatchDeletePayload, db: Session = Depends(get_db)):
    """Batch delete watchlist items by IDs"""
    if not payload.ids:
        return {"status": "success", "deleted_count": 0}
    deleted = db.query(Watchlist).filter(Watchlist.id.in_(payload.ids)).delete(synchronize_session=False)
    db.commit()
    return {"status": "success", "deleted_count": deleted}

@router.post("/positions/batch-delete")
def batch_delete_positions(payload: BatchDeletePayload, db: Session = Depends(get_db)):
    """Batch delete position items by IDs"""
    if not payload.ids:
        return {"status": "success", "deleted_count": 0}
    deleted = db.query(Position).filter(Position.id.in_(payload.ids)).delete(synchronize_session=False)
    db.commit()
    return {"status": "success", "deleted_count": deleted}

@router.post("/positions/purge-zero-volume")
def purge_zero_volume_positions(db: Session = Depends(get_db)):
    """Clean up and purge all 0-volume cleared position entries from database"""
    deleted_count = db.query(Position).filter(Position.current_volume <= 0).delete(synchronize_session=False)
    db.commit()
    return {"status": "success", "purged_count": deleted_count}


@router.post("/watchlists/batch-relocate")
def batch_relocate_watchlists(payload: BatchCategoryRelocatePayload, db: Session = Depends(get_db)):
    """Batch add or relocate selected watchlist items to a target category"""
    if not payload.ids or not payload.category:
        return {"status": "success", "updated_count": 0}
    target_cat = payload.category.strip() or "默认自选"
    items = db.query(Watchlist).filter(Watchlist.id.in_(payload.ids)).all()
    for w in items:
        if payload.mode == "replace":
            w.category = target_cat
        else:
            cats = normalize_categories(w.category)
            if target_cat not in cats:
                cats.append(target_cat)
            w.category = join_categories(cats)
    db.commit()
    return {"status": "success", "updated_count": len(items)}

@router.delete("/categories/{category_name}/purge")
def purge_entire_category(category_name: str, db: Session = Depends(get_db)):
    """Purge category: if stock only belongs to this category, delete it; otherwise, detach category"""
    cat_n = category_name.strip()
    items = db.query(Watchlist).all()
    deleted_count = 0
    detached_count = 0
    for w in items:
        cats = normalize_categories(w.category)
        if cat_n in cats:
            cats = [c for c in cats if c != cat_n]
            if not cats:
                db.delete(w)
                deleted_count += 1
            else:
                w.category = join_categories(cats)
                detached_count += 1
    db.commit()
    return {"status": "success", "deleted_stocks_count": deleted_count, "detached_count": detached_count}

@router.delete("/categories/{category_name}")
def delete_category(category_name: str, db: Session = Depends(get_db)):
    """Delete a sector category without deleting stocks (reset to '默认自选' if solitary)"""
    cat_n = category_name.strip()
    items = db.query(Watchlist).all()
    affected_count = 0
    for w in items:
        cats = normalize_categories(w.category)
        if cat_n in cats:
            cats = [c for c in cats if c != cat_n]
            w.category = join_categories(cats) if cats else "默认自选"
            affected_count += 1
    db.commit()
    return {"status": "success", "reset_count": affected_count}


@router.delete("/watchlists/{w_id}")
def delete_watchlist(w_id: int, db: Session = Depends(get_db)):
    """Delete a watchlist item"""
    w = db.query(Watchlist).filter(Watchlist.id == w_id).first()
    if not w:
        raise HTTPException(status_code=404, detail="Watchlist item not found")
    db.delete(w)
    db.commit()
    return {"status": "success"}


@router.get("/{symbol}/info")
def get_stock_info(symbol: str):
    """Get basic metadata and human-friendly Chinese name for any A-share stock or ETF"""
    sym = MarketDataService.format_symbol(symbol)
    name = MarketDataService.get_stock_name(sym)
    quote = MarketDataService.get_realtime_quote(sym)
    return {
        "symbol": sym,
        "name": name,
        "current_price": quote.get("current_price", 0.0),
        "change_percent": quote.get("change_percent", 0.0),
        "open_price": quote.get("open_price", 0.0),
        "high_price": quote.get("high_price", 0.0),
        "low_price": quote.get("low_price", 0.0),
        "volume": quote.get("volume", 0)
    }

@router.get("/{symbol}/kline")
def get_kline(
    symbol: str, 
    response: Response, 
    days: int = Query(60, ge=10, le=1200),
    period: Optional[str] = Query("day", description="day | week | month")
):
    """Get K-line candlestick and technical indicator dataset for chart display with multi-timeframe support"""
    df = MarketDataService.get_stock_kline(symbol, days=days, period=period)
    health = MarketDataService.get_data_health()["kline"]
    response.headers["X-Market-Data-Status"] = health.get("status", "unknown")
    response.headers["X-Market-Data-Source"] = health.get("source") or "unknown"
    response.headers["X-Market-Data-Updated-At"] = health.get("updated_at") or ""
    return df.to_dict(orient="records")

@router.get("/market-health")
def get_market_health():
    """Expose price/K-line source metadata without exposing any credentials."""
    return MarketDataService.get_data_health()

@router.get("/market-macro")
def get_market_macro(force_refresh: bool = Query(False)):
    """Fetch real-time A-Share Major Indices, Global Cross-Market Context, 7-Day Policy Memory, Economic Calendar & News"""
    return MarketDataService.get_market_macro_context(force_refresh=force_refresh)


class ManualPolicyCreate(BaseModel):
    title: str
    summary: Optional[str] = None
    region: Optional[str] = "中国"
    policy_category: Optional[str] = "产业政策"
    sentiment: Optional[str] = "中性"
    affected_sectors: Optional[str] = None
    importance: Optional[int] = 5
    valid_days: Optional[int] = 14
    is_pinned: Optional[bool] = True


@router.get("/macro-intelligence")
def get_macro_intelligence(
    force_refresh: bool = Query(False),
    db: Session = Depends(get_db)
):
    """Fetch 7-day persistent China/US policy memory, upcoming 7-day economic calendar, and composite macro regime."""
    from services.macro_intelligence import MacroIntelligenceService
    global_ctx = MarketDataService.get_global_macro_context(force_refresh=force_refresh)
    return MacroIntelligenceService.get_macro_intelligence_snapshot(
        global_sentiment=global_ctx.get("sentiment"),
        force_refresh=force_refresh,
        db=db,
    )


@router.post("/macro-policies")
def create_manual_macro_policy(req: ManualPolicyCreate, db: Session = Depends(get_db)):
    """Manually add and pin a custom China/US macro policy or major news event into AI's persistent memory."""
    if not req.title or len(req.title.strip()) < 3:
        raise HTTPException(status_code=400, detail="政策标题不能少于3个字")
    from services.macro_intelligence import MacroIntelligenceService
    ev = MacroIntelligenceService.add_manual_policy_event(
        db=db,
        title=req.title,
        summary=req.summary,
        region=req.region or "中国",
        policy_category=req.policy_category or "产业政策",
        sentiment=req.sentiment or "中性",
        affected_sectors=req.affected_sectors,
        importance=req.importance or 5,
        valid_days=req.valid_days or 14,
        is_pinned=True if req.is_pinned is None else req.is_pinned,
    )
    return {
        "status": "success",
        "event": {
            "id": ev.id,
            "title": ev.title,
            "summary": ev.summary,
            "region": ev.region,
            "policy_category": ev.policy_category,
            "sentiment": ev.sentiment,
            "affected_sectors": [s.strip() for s in (ev.affected_sectors or "").split(",") if s.strip()],
            "importance": ev.importance,
            "source": ev.source,
            "published_at": ev.published_at.strftime("%Y-%m-%d %H:%M") if ev.published_at else "",
            "published_date": ev.published_at.strftime("%m-%d") if ev.published_at else "",
            "is_pinned": bool(ev.is_pinned),
            "is_manual": bool(ev.is_manual),
        }
    }


@router.patch("/macro-policies/{event_id}/pin")
def toggle_pin_macro_policy(event_id: int, db: Session = Depends(get_db)):
    """Toggle pinned status for a persisted macro policy event."""
    ev = db.query(MacroPolicyEvent).filter(MacroPolicyEvent.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="政策事件不存在")
    ev.is_pinned = not bool(ev.is_pinned)
    db.commit()
    return {"status": "success", "id": ev.id, "is_pinned": bool(ev.is_pinned)}


@router.delete("/macro-policies/{event_id}")
def delete_macro_policy(event_id: int, db: Session = Depends(get_db)):
    """Delete a macro policy event from the memory bank."""
    ev = db.query(MacroPolicyEvent).filter(MacroPolicyEvent.id == event_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="政策事件不存在")
    db.delete(ev)
    db.commit()
    return {"status": "success", "deleted_id": event_id}

class KlineSyncRequest(BaseModel):
    symbol: Optional[str] = None
    days: Optional[int] = 365

@router.post("/sync-klines")
def sync_stock_klines(req: Optional[KlineSyncRequest] = None, db: Session = Depends(get_db)):
    """Sync 1-year K-lines into database for a single stock or all watchlist & position stocks"""
    symbol = req.symbol if req else None
    days = req.days if req and req.days else 365
    if symbol:
        res = MarketDataService.sync_stock_klines_to_db(db, symbol, days=days)
        res["name"] = MarketDataService.get_stock_name(symbol)
        return res
    else:
        return MarketDataService.sync_all_watchlists_klines(db, days=days)

@router.get("/search")
def search_stocks(q: str = Query(..., min_length=1)):
    """Fuzzy search A-shares & ETFs by name, pinyin, or code using Tencent Smartbox"""
    return MarketDataService.search_stock_by_query(q)


# ==========================================
# 止损止盈条件监控 (Stop-Loss & Take-Profit)
# ==========================================

class ConditionCreate(BaseModel):
    symbol: Optional[str] = None
    name: Optional[str] = None
    condition_type: str  # TARGET_PROFIT, STOP_LOSS, BUY_PRICE_REACHED, MA_CROSS_BELOW, MA_CROSS_ABOVE, MACD_DEATH_CROSS, MACD_GOLDEN_CROSS, TRAILING_STOP
    condition_label: Optional[str] = None
    target_value: Optional[float] = None
    ma_period: Optional[int] = None
    trail_percent: Optional[float] = None
    notify_wechat: bool = True
    notify_popup: bool = True
    strategy_note: Optional[str] = None
    trigger_mode: Optional[str] = None  # INTRADAY | LATE_SESSION
    require_ai_recheck: bool = False

class BatchConditionCreate(BaseModel):
    symbol: str
    name: Optional[str] = None
    conditions: List[ConditionCreate]

class ConditionUpdate(BaseModel):
    is_active: Optional[bool] = None
    condition_type: Optional[str] = None
    condition_label: Optional[str] = None
    target_value: Optional[float] = None
    ma_period: Optional[int] = None
    trail_percent: Optional[float] = None
    notify_wechat: Optional[bool] = None
    notify_popup: Optional[bool] = None
    strategy_note: Optional[str] = None
    trigger_mode: Optional[str] = None
    require_ai_recheck: Optional[bool] = None

class ScreenerBuyAlertRequest(BaseModel):
    symbol: str
    name: Optional[str] = None
    target_buy_price: float
    strategy_note: Optional[str] = None
    require_ai_recheck: bool = True
    notify_wechat: bool = True
    stop_loss_price: Optional[float] = None

class MarkReadRequest(BaseModel):
    alert_ids: Optional[List[int]] = None

@router.get("/conditions")
def get_conditions(symbol: Optional[str] = None, db: Session = Depends(get_db)):
    """Fetch conditions, optionally filtered by stock symbol"""
    query = db.query(PositionCondition)
    if symbol:
        sym_fmt = MarketDataService.format_symbol(symbol)
        query = query.filter(PositionCondition.symbol == sym_fmt)
    conditions = query.order_by(PositionCondition.created_at.desc()).all()

    symbols = list({c.symbol for c in conditions})
    quotes = MarketDataService.get_batch_realtime_quotes(symbols) if symbols else {}

    # Active held positions (current_volume > 0)
    held_symbols = {
        p.symbol for p in db.query(Position.symbol).filter(Position.current_volume > 0).all()
    }

    result = []
    for c in conditions:
        q = quotes.get(c.symbol, {})
        curr_p = q.get("current_price", 0.0)
        result.append({
            "id": c.id,
            "symbol": c.symbol,
            "name": resolve_stock_name(c.symbol, c.name),
            "condition_type": c.condition_type,
            "condition_label": c.condition_label,
            "target_value": c.target_value,
            "ma_period": c.ma_period,
            "trail_percent": c.trail_percent,
            "highest_price": c.highest_price,
            "notify_wechat": c.notify_wechat,
            "notify_popup": c.notify_popup,
            "is_active": c.is_active,
            "is_triggered": c.is_triggered,
            "triggered_at": c.triggered_at.strftime("%Y-%m-%d %H:%M:%S") if c.triggered_at else None,
            "trigger_reason": c.trigger_reason,
            "strategy_note": c.strategy_note,
            "trigger_mode": getattr(c, "trigger_mode", None) or "INTRADAY",
            "require_ai_recheck": getattr(c, "require_ai_recheck", False),
            "ai_recheck_result": getattr(c, "ai_recheck_result", None),
            "ai_recheck_reason": getattr(c, "ai_recheck_reason", None),
            "created_at": c.created_at.strftime("%Y-%m-%d %H:%M:%S") if c.created_at else None,
            "current_price": curr_p,
            "is_held": c.symbol in held_symbols
        })
    return result

@router.post("/conditions")
def create_condition(item: ConditionCreate, db: Session = Depends(get_db)):
    """Create a single stop-loss or take-profit condition"""
    if not item.symbol:
        raise HTTPException(status_code=400, detail="必须提供股票代码 symbol")
    sym = MarketDataService.format_symbol(item.symbol)
    name = resolve_stock_name(sym, item.name)
    quote = MarketDataService.get_realtime_quote(sym)
    curr_p = quote.get("current_price", 0.0)

    c_type_up = item.condition_type.upper()
    default_t_mode = (
        "LATE_SESSION"
        if c_type_up in ("MA_CROSS_BELOW", "MA_CROSS_ABOVE", "MACD_DEATH_CROSS", "MACD_GOLDEN_CROSS")
        else "INTRADAY"
    )
    eff_t_mode = (item.trigger_mode or default_t_mode).upper()
    if eff_t_mode not in ("INTRADAY", "LATE_SESSION"):
        eff_t_mode = default_t_mode

    cond = PositionCondition(
        symbol=sym,
        name=name,
        condition_type=c_type_up,
        condition_label=item.condition_label,
        target_value=item.target_value,
        ma_period=item.ma_period,
        trail_percent=item.trail_percent,
        highest_price=curr_p if curr_p > 0 else None,
        notify_wechat=item.notify_wechat,
        notify_popup=item.notify_popup,
        strategy_note=item.strategy_note,
        trigger_mode=eff_t_mode,
        require_ai_recheck=getattr(item, 'require_ai_recheck', False),
        is_active=True,
        is_triggered=False
    )
    db.add(cond)
    db.commit()
    db.refresh(cond)
    return {"status": "success", "id": cond.id, "message": "条件规则创建成功"}

@router.post("/conditions/batch")
def batch_create_conditions(req: BatchConditionCreate, db: Session = Depends(get_db)):
    """Batch create conditions (e.g. from AI 1-click apply or modal template)"""
    sym = MarketDataService.format_symbol(req.symbol)
    name = resolve_stock_name(sym, req.name)
    quote = MarketDataService.get_realtime_quote(sym)
    curr_p = quote.get("current_price", 0.0)

    created_ids = []
    for item in req.conditions:
        item_sym = MarketDataService.format_symbol(item.symbol) if item.symbol else sym
        item_name = item.name or name
        c_type_up = item.condition_type.upper()
        default_t_mode = (
            "LATE_SESSION"
            if c_type_up in ("MA_CROSS_BELOW", "MA_CROSS_ABOVE", "MACD_DEATH_CROSS", "MACD_GOLDEN_CROSS")
            else "INTRADAY"
        )
        eff_t_mode = (item.trigger_mode or default_t_mode).upper()
        if eff_t_mode not in ("INTRADAY", "LATE_SESSION"):
            eff_t_mode = default_t_mode
        cond = PositionCondition(
            symbol=item_sym,
            name=item_name,
            condition_type=c_type_up,
            condition_label=item.condition_label,
            target_value=item.target_value,
            ma_period=item.ma_period,
            trail_percent=item.trail_percent,
            highest_price=curr_p if curr_p > 0 else None,
            notify_wechat=item.notify_wechat,
            notify_popup=item.notify_popup,
            strategy_note=item.strategy_note,
            trigger_mode=eff_t_mode,
            is_active=True,
            is_triggered=False
        )
        db.add(cond)
        db.flush()
        created_ids.append(cond.id)

    db.commit()
    return {
        "status": "success",
        "count": len(created_ids),
        "ids": created_ids,
        "message": f"成功为【{name} ({sym})】批量设定 {len(created_ids)} 条监控规则"
    }

@router.put("/conditions/{condition_id}")
def update_condition(condition_id: int, req: ConditionUpdate, db: Session = Depends(get_db)):
    """Update condition status or parameters"""
    cond = db.query(PositionCondition).filter(PositionCondition.id == condition_id).first()
    if not cond:
        raise HTTPException(status_code=404, detail="未找到该监控条件")

    if req.is_active is not None:
        cond.is_active = req.is_active
        if req.is_active and cond.is_triggered:
            cond.is_triggered = False
            cond.triggered_at = None
            cond.trigger_reason = None
    if req.condition_type is not None:
        cond.condition_type = req.condition_type.upper()
    if req.condition_label is not None:
        cond.condition_label = req.condition_label
    if req.target_value is not None:
        cond.target_value = req.target_value
    if req.ma_period is not None:
        cond.ma_period = req.ma_period
    if req.trail_percent is not None:
        cond.trail_percent = req.trail_percent
    if req.notify_wechat is not None:
        cond.notify_wechat = req.notify_wechat
    if req.notify_popup is not None:
        cond.notify_popup = req.notify_popup
    if req.strategy_note is not None:
        cond.strategy_note = req.strategy_note
    if req.trigger_mode is not None and req.trigger_mode.upper() in ("INTRADAY", "LATE_SESSION"):
        cond.trigger_mode = req.trigger_mode.upper()

    db.commit()
    return {"status": "success", "message": "条件已更新"}

class BatchConditionsDelete(BaseModel):
    ids: List[int]

@router.post("/conditions/batch-delete")
def batch_delete_conditions(req: BatchConditionsDelete, db: Session = Depends(get_db)):
    """Batch delete conditions by list of IDs"""
    if not req.ids:
        return {"status": "success", "deleted_count": 0, "message": "未提供要删除的条件ID"}
    
    deleted_count = db.query(PositionCondition).filter(PositionCondition.id.in_(req.ids)).delete(synchronize_session=False)
    db.commit()
    return {
        "status": "success",
        "deleted_count": deleted_count,
        "message": f"成功批量删除 {deleted_count} 条监控规则"
    }

@router.delete("/conditions/cleanup-orphan")
def cleanup_orphan_conditions(db: Session = Depends(get_db)):
    """Clean up conditions whose symbols are no longer in active holding positions"""
    active_positions = db.query(Position.symbol).filter(Position.current_volume > 0).all()
    active_symbols = {p[0] for p in active_positions}
    
    orphan_conditions = db.query(PositionCondition).filter(~PositionCondition.symbol.in_(active_symbols)).all()
    count = len(orphan_conditions)
    for cond in orphan_conditions:
        db.delete(cond)
    db.commit()
    return {
        "status": "success",
        "cleaned_count": count,
        "message": f"成功清理 {count} 条无持仓关联的预警监控规则"
    }

@router.delete("/conditions/{condition_id}")
def delete_condition(condition_id: int, db: Session = Depends(get_db)):
    """Delete a condition"""
    cond = db.query(PositionCondition).filter(PositionCondition.id == condition_id).first()
    if not cond:
        raise HTTPException(status_code=404, detail="未找到该监控条件")
    db.delete(cond)
    db.commit()
    return {"status": "success", "message": "条件已删除"}


@router.post("/conditions/add-screener-buy-alert")
def add_screener_buy_alert(req: ScreenerBuyAlertRequest, db: Session = Depends(get_db)):
    """
    One-click add AI Screener recommendation into condition alert.
    Supports two-stage intelligent AI recheck on trigger before sending SMS/WeChat alert.
    """
    sym = MarketDataService.format_symbol(req.symbol)
    name = resolve_stock_name(sym, req.name)
    quote = MarketDataService.get_realtime_quote(sym)
    curr_p = quote.get("current_price", 0.0)

    # 1. Primary buy condition with optional AI recheck
    label = f"🎯 AI复核买入线: ¥{req.target_buy_price:.2f}" if req.require_ai_recheck else f"🔔 买入触发线: ¥{req.target_buy_price:.2f}"
    buy_cond = PositionCondition(
        symbol=sym,
        name=name,
        condition_type="BUY_PRICE_REACHED",
        condition_label=label,
        target_value=round(req.target_buy_price, 2),
        highest_price=curr_p if curr_p > 0 else None,
        notify_wechat=req.notify_wechat,
        notify_popup=True,
        strategy_note=req.strategy_note or "来自智能选股Agent推荐策略",
        require_ai_recheck=req.require_ai_recheck,
        is_active=True,
        is_triggered=False
    )
    db.add(buy_cond)

    # 2. Optional stop loss condition if provided
    created_ids = []
    if req.stop_loss_price and req.stop_loss_price > 0:
        sl_cond = PositionCondition(
            symbol=sym,
            name=name,
            condition_type="STOP_LOSS",
            condition_label=f"🛡️ 推荐防守止损线: ¥{req.stop_loss_price:.2f}",
            target_value=round(req.stop_loss_price, 2),
            highest_price=curr_p if curr_p > 0 else None,
            notify_wechat=req.notify_wechat,
            notify_popup=True,
            strategy_note=f"选股策略配套止损线 (¥{req.stop_loss_price:.2f})",
            is_active=True,
            is_triggered=False
        )
        db.add(sl_cond)

    db.commit()
    db.refresh(buy_cond)
    return {
        "status": "success",
        "buy_condition_id": buy_cond.id,
        "message": f"成功添加 {name}({sym}) 买入监控！{'触发时将由AI二次复核形态安全后再通知' if req.require_ai_recheck else '到达设定价格时将即时通知'}。"
    }

@router.get("/conditions/ai-suggest")
def get_ai_suggested_conditions(symbol: str = Query(...), db: Session = Depends(get_db)):
    """Get smart AI/Quant suggested stop-loss, take-profit, MA and MACD rules for a stock"""
    sym = MarketDataService.format_symbol(symbol)
    pos = db.query(Position).filter(Position.symbol == sym).first()
    cost_p = pos.cost_price if pos else None
    return ConditionEngine.suggest_conditions_for_stock(sym, cost_price=cost_p, db=db)

@router.post("/conditions/check-now")
async def check_conditions_now(db: Session = Depends(get_db)):
    """Manually evaluate all conditions immediately and return triggered alerts"""
    alerts = await ConditionEngine.evaluate_all_conditions(db)
    return {
        "status": "success",
        "triggered_count": len(alerts),
        "alerts": [
            {
                "id": a.id,
                "symbol": a.symbol,
                "name": a.name,
                "title": a.title,
                "message": a.message,
                "trigger_price": a.trigger_price,
                "wechat_status": a.wechat_status
            }
            for a in alerts
        ]
    }

@router.get("/alerts")
def get_alerts(unread_only: bool = Query(False), limit: int = Query(50), db: Session = Depends(get_db)):
    """Get alert notifications history"""
    query = db.query(AlertNotification)
    if unread_only:
        query = query.filter(AlertNotification.is_read == False)
    alerts = query.order_by(AlertNotification.created_at.desc()).limit(limit).all()
    return [
        {
            "id": a.id,
            "condition_id": a.condition_id,
            "symbol": a.symbol,
            "name": a.name,
            "alert_type": a.alert_type,
            "title": a.title,
            "message": a.message,
            "trigger_price": a.trigger_price,
            "cost_price": a.cost_price,
            "profit_ratio": a.profit_ratio,
            "is_read": a.is_read,
            "wechat_status": a.wechat_status,
            "created_at": a.created_at.strftime("%Y-%m-%d %H:%M:%S") if a.created_at else None
        }
        for a in alerts
    ]

@router.get("/alerts/unread")
def get_unread_alerts(db: Session = Depends(get_db)):
    """Fetch unread alerts for global popup warning"""
    alerts = (
        db.query(AlertNotification)
        .filter(AlertNotification.is_read == False)
        .order_by(AlertNotification.created_at.desc())
        .limit(10)
        .all()
    )
    return [
        {
            "id": a.id,
            "condition_id": a.condition_id,
            "symbol": a.symbol,
            "name": a.name,
            "alert_type": a.alert_type,
            "title": a.title,
            "message": a.message,
            "trigger_price": a.trigger_price,
            "cost_price": a.cost_price,
            "profit_ratio": a.profit_ratio,
            "created_at": a.created_at.strftime("%Y-%m-%d %H:%M:%S") if a.created_at else None
        }
        for a in alerts
    ]

@router.post("/alerts/mark-read")
def mark_alerts_read(req: Optional[MarkReadRequest] = None, db: Session = Depends(get_db)):
    """Mark alerts as read"""
    if req and req.alert_ids:
        db.query(AlertNotification).filter(AlertNotification.id.in_(req.alert_ids)).update(
            {"is_read": True}, synchronize_session=False
        )
    else:
        db.query(AlertNotification).filter(AlertNotification.is_read == False).update(
            {"is_read": True}, synchronize_session=False
        )
    db.commit()
    return {"status": "success", "message": "已标记为已读"}

@router.delete("/alerts/{alert_id}")
def delete_single_alert(alert_id: int, db: Session = Depends(get_db)):
    """Delete a single alert record"""
    alert = db.query(AlertNotification).filter(AlertNotification.id == alert_id).first()
    if alert:
        db.delete(alert)
        db.commit()
    return {"status": "success", "message": "预警记录已删除"}

@router.delete("/alerts")
def clear_alerts(only_read: bool = Query(False), db: Session = Depends(get_db)):
    """Clear alerts history (optionally only read ones)"""
    query = db.query(AlertNotification)
    if only_read:
        query = query.filter(AlertNotification.is_read == True)
    deleted_count = query.delete(synchronize_session=False)
    db.commit()
    return {"status": "success", "deleted_count": deleted_count, "message": f"已清空 {deleted_count} 条预警历史"}

class BatchAlertsDelete(BaseModel):
    ids: List[int]

@router.post("/alerts/batch-delete")
def batch_delete_alerts(req: BatchAlertsDelete, db: Session = Depends(get_db)):
    """Batch delete alert notifications by IDs"""
    if not req.ids:
        return {"status": "success", "deleted_count": 0}
    deleted_count = db.query(AlertNotification).filter(AlertNotification.id.in_(req.ids)).delete(synchronize_session=False)
    db.commit()
    return {"status": "success", "deleted_count": deleted_count, "message": f"已批量删除 {deleted_count} 条预警记录"}

@router.get("/news/macro")
def get_macro_telegraph(limit: int = Query(20, ge=5, le=50), force_refresh: bool = Query(False)):
    """Fetch real-time 7x24 telegraph headlines from professional source (财联社优先)"""
    from services.news_service import NewsService
    items = NewsService.get_cls_telegraph_news(limit=limit, force_refresh=force_refresh)
    return {
        "status": "success",
        "source": "财联社 (Cailianpress 7x24H)",
        "count": len(items),
        "items": items
    }

@router.get("/{symbol}/news")
def get_stock_news_endpoint(
    symbol: str, 
    limit: int = Query(8, ge=1, le=20),
    force_refresh: bool = Query(False),
    db: Session = Depends(get_db)
):
    """Fetch official news and announcements for an individual stock (EastMoney & Securities Press & CLS)"""
    from services.news_service import NewsService
    sym = MarketDataService.format_symbol(symbol)
    stock = db.query(Stock).filter(Stock.symbol == sym).first()
    name = stock.name if stock else MarketDataService.get_stock_name(sym)
    items = NewsService.get_stock_news(sym, name=name, limit=limit, force_refresh=force_refresh)
    return {
        "status": "success",
        "symbol": sym,
        "name": name,
        "count": len(items),
        "items": items
    }
