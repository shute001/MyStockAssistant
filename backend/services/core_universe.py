"""
Hybrid Core Stock & ETF Universe Service (Phase 1)
Combines:
1. Local Core Pool: CSI 300 + CSI 500 constituents (cached 7 days with curated offline fallback) + 30 Core ETFs
2. User Positions & Watchlist
3. Daily Full-Market Active Leaders (Top 80 via EastMoney / Sina dual-source snapshot)
Also provides cross-sectional percentile computations (RPS60/120, within-industry PE percentile, volatility percentile)
and incremental post-market SQLite K-line synchronization.
"""
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from database import Position, SessionLocal, Stock, StockKline, Watchlist, bj_now
from services.market_data import MarketDataService

logger = logging.getLogger(__name__)

CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
UNIVERSE_CACHE_FILE = os.path.join(CACHE_DIR, "core_universe_cache.json")
UNIVERSE_TTL_SECONDS = 86400 * 7  # Refresh CSI300 + CSI500 constituent list weekly

# 30 Core Broad-Index, Dividend/Defense, Commodity & Sector ETFs for Momentum Rotation & Grid
CORE_ETF_UNIVERSE: List[Tuple[str, str, str]] = [
    # Broad Market Core
    ("510300", "沪深300ETF", "宽基指数"),
    ("510500", "中证500ETF", "宽基指数"),
    ("512100", "中证1000ETF", "宽基指数"),
    ("510050", "上证50ETF", "宽基指数"),
    ("159915", "创业板ETF", "宽基指数"),
    ("588000", "科创50ETF", "宽基指数"),
    ("560510", "中证A500ETF", "宽基指数"),
    ("513180", "恒生科技指数ETF", "跨境宽基"),
    ("513100", "纳指ETF", "跨境宽基"),
    ("513500", "标普500ETF", "跨境宽基"),
    # Dividend / Defense / Commodity
    ("512890", "红利低波ETF", "红利防御"),
    ("510880", "红利ETF", "红利防御"),
    ("515180", "100红利ETF", "红利防御"),
    ("518880", "黄金ETF", "商品避险"),
    ("511010", "国债ETF", "债券避险"),
    # Core Industry & Theme Leaders
    ("512480", "半导体ETF", "科技半导体"),
    ("588200", "科创芯片ETF", "科技半导体"),
    ("159819", "人工智能ETF", "AI算力"),
    ("515070", "AI智能ETF", "AI算力"),
    ("515880", "通信ETF", "通信光模块"),
    ("515030", "新能源车ETF", "新能源"),
    ("515790", "光伏ETF", "新能源"),
    ("512660", "军工ETF", "国防军工"),
    ("512010", "医药ETF", "医药医疗"),
    ("159883", "医疗器械ETF", "医药医疗"),
    ("159928", "消费ETF", "消费"),
    ("512690", "酒ETF", "消费"),
    ("512880", "证券ETF", "非银金融"),
    ("512800", "银行ETF", "银行红利"),
    ("512400", "有色金属ETF", "资源周期"),
]

# Curated fallback core A-share leaders (used only if AkShare CSI300/CSI500 constituent fetch is unreachable)
FALLBACK_CORE_STOCKS: List[Tuple[str, str, str]] = [
    # High-Dividend / Value / Financial / Utility Defense
    ("600900", "长江电力", "电力"), ("601088", "中国神华", "煤炭"), ("600036", "招商银行", "银行"),
    ("601398", "工商银行", "银行"), ("601988", "中国银行", "银行"), ("601288", "农业银行", "银行"),
    ("601166", "兴业银行", "银行"), ("601318", "中国平安", "保险"), ("601601", "中国太保", "保险"),
    ("600941", "中国移动", "通信服务"), ("601728", "中国电信", "通信服务"), ("600028", "中国石化", "石油石化"),
    ("601857", "中国石油", "石油石化"), ("600886", "国投电力", "电力"), ("601985", "中国核电", "电力"),
    ("600019", "宝钢股份", "钢铁"), ("601006", "大秦铁路", "铁路公路"), ("600377", "宁沪高速", "铁路公路"),
    ("000333", "美的集团", "家电"), ("000651", "格力电器", "家电"), ("600690", "海尔智家", "家电"),
    # Consumer / Healthcare Blue Chips
    ("600519", "贵州茅台", "白酒"), ("000858", "五粮液", "白酒"), ("000568", "泸州老窖", "白酒"),
    ("600809", "山西汾酒", "白酒"), ("600887", "伊利股份", "食品饮料"), ("603288", "海天味业", "食品饮料"),
    ("600276", "恒瑞医药", "化学制药"), ("300760", "迈瑞医疗", "医疗器械"), ("603259", "药明康德", "医疗服务"),
    ("000538", "云南白药", "中药"), ("600436", "片仔癀", "中药"), ("300015", "爱尔眼科", "医疗服务"),
    # Tech / AI / Semiconductor / Electronics
    ("688981", "中芯国际", "半导体"), ("002371", "北方华创", "半导体"), ("688012", "中微公司", "半导体"),
    ("688041", "海光信息", "半导体"), ("688008", "澜起科技", "半导体"), ("603501", "韦尔股份", "半导体"),
    ("603986", "兆易创新", "半导体"), ("002049", "紫光国微", "半导体"), ("688256", "寒武纪", "半导体"),
    ("300308", "中际旭创", "通信设备"), ("300502", "新易盛", "通信设备"), ("300394", "天孚通信", "通信设备"),
    ("000977", "浪潮信息", "计算机设备"), ("601138", "工业富联", "消费电子"), ("002475", "立讯精密", "消费电子"),
    ("002415", "海康威视", "计算机设备"), ("002230", "科大讯飞", "软件开发"), ("688111", "金山办公", "软件开发"),
    ("300033", "同花顺", "软件开发"), ("300059", "东方财富", "证券"), ("600030", "中信证券", "证券"),
    # New Energy / Auto / Industrial / Resources / Defense
    ("300750", "宁德时代", "电池"), ("002594", "比亚迪", "乘用车"), ("601127", "赛力斯", "乘用车"),
    ("600660", "福耀玻璃", "汽车零部件"), ("300124", "汇川技术", "自动化设备"), ("600031", "三一重工", "工程机械"),
    ("000425", "徐工机械", "工程机械"), ("601766", "中国中车", "轨交设备"), ("600406", "国电南瑞", "电网设备"),
    ("002028", "思源电气", "电网设备"), ("300274", "阳光电源", "光伏设备"), ("601012", "隆基绿能", "光伏设备"),
    ("601899", "紫金矿业", "贵金属"), ("600547", "山东黄金", "贵金属"), ("603993", "洛阳钼业", "小金属"),
    ("601600", "中国铝业", "工业金属"), ("600309", "万华化学", "化学制品"), ("600760", "中航沈飞", "航空装备"),
    ("600893", "航发动力", "航空装备"), ("002179", "中航光电", "军工电子"), ("601919", "中远海控", "航运港口"),
]


class CoreUniverseService:
    """Manages the Hybrid Core Universe (CSI300 + CSI500 + 30 Core ETFs + User Pool + Top 80 Active Leaders)."""

    _memory_cache: Dict[str, Any] = {"items": [], "cached_at": 0.0, "source": ""}

    @classmethod
    def get_core_etfs(cls) -> List[Dict[str, str]]:
        return [{"symbol": s, "name": n, "industry": ind, "source_tag": "核心ETF池"} for s, n, ind in CORE_ETF_UNIVERSE]

    @classmethod
    def _load_disk_cache(cls) -> Optional[Dict[str, Any]]:
        if not os.path.exists(UNIVERSE_CACHE_FILE):
            return None
        try:
            with open(UNIVERSE_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("items") and (time.time() - float(data.get("cached_at", 0)) < UNIVERSE_TTL_SECONDS):
                return data
        except Exception as e:
            logger.debug(f"Failed reading core universe disk cache: {e}")
        return None

    @classmethod
    def _save_disk_cache(cls, items: List[Dict[str, str]], source: str) -> None:
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            payload = {"items": items, "cached_at": time.time(), "source": source}
            with open(UNIVERSE_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
        except Exception as e:
            logger.debug(f"Failed saving core universe disk cache: {e}")

    @classmethod
    def get_csi300_csi500_constituents(cls, force_refresh: bool = False) -> Tuple[List[Dict[str, str]], str]:
        """Return CSI 300 + CSI 500 constituent stocks (weekly cached, graceful offline fallback)."""
        now_ts = time.time()
        if not force_refresh and cls._memory_cache["items"] and (now_ts - cls._memory_cache["cached_at"] < UNIVERSE_TTL_SECONDS):
            return cls._memory_cache["items"], cls._memory_cache["source"]

        if not force_refresh:
            disk = cls._load_disk_cache()
            if disk:
                cls._memory_cache = disk
                return disk["items"], disk.get("source", "cache")

        fetched: Dict[str, Dict[str, str]] = {}
        source_used = "AkShare CSI300+CSI500"
        try:
            import akshare as ak
            for idx_code, idx_label in (("000300", "沪深300"), ("000905", "中证500")):
                df = ak.index_stock_cons_csindex(symbol=idx_code)
                if df is None or df.empty:
                    continue
                code_col = next((c for c in df.columns if "成分券代码" in str(c) or "代码" in str(c)), None)
                name_col = next((c for c in df.columns if "成分券名称" in str(c) or "名称" in str(c)), None)
                if not code_col:
                    continue
                for _, row in df.iterrows():
                    sym = MarketDataService.format_symbol(str(row[code_col]).strip())
                    if len(sym) != 6 or not sym.isdigit():
                        continue
                    nm = str(row[name_col]).strip() if name_col else sym
                    if sym not in fetched:
                        fetched[sym] = {
                            "symbol": sym,
                            "name": nm,
                            "industry": "",
                            "source_tag": f"核心池({idx_label})",
                        }
        except Exception as e:
            logger.info(f"AkShare CSI300/500 constituent fetch unavailable, using curated fallback core pool: {e}")

        if len(fetched) >= 100:
            items = list(fetched.values())
            cls._memory_cache = {"items": items, "cached_at": now_ts, "source": source_used}
            cls._save_disk_cache(items, source_used)
            return items, source_used

        # Curated fallback core stocks
        fallback_items = [
            {"symbol": s, "name": n, "industry": ind, "source_tag": "核心白马基准池"}
            for s, n, ind in FALLBACK_CORE_STOCKS
        ]
        cls._memory_cache = {"items": fallback_items, "cached_at": now_ts, "source": "Curated Fallback"}
        return fallback_items, "Curated Fallback"

    @classmethod
    def get_hybrid_candidate_universe(
        cls,
        db: Session,
        include_market_leaders: bool = True,
        active_limit: int = 80,
    ) -> Dict[str, Any]:
        """
        Assemble the Hybrid Core Universe:
        1. User Positions & Watchlist
        2. Core Index Pool (CSI300 + CSI500 constituents) + 30 Core ETFs
        3. Daily Full-Market Active Leaders (Top 80 via EastMoney / Sina)
        """
        watchlists = db.query(Watchlist).all()
        positions = db.query(Position).filter(Position.current_volume > 0).all()
        stocks_db = db.query(Stock).all()

        name_map: Dict[str, str] = {s.symbol: s.name for s in stocks_db if s.name}
        industry_map: Dict[str, str] = {s.symbol: (s.industry or "通用行业") for s in stocks_db}
        symbols_map: Dict[str, str] = {}
        position_syms = set()

        for p in positions:
            symbols_map[p.symbol] = "持仓股"
            position_syms.add(p.symbol)

        for w in watchlists:
            if w.symbol not in symbols_map:
                symbols_map[w.symbol] = w.category or "自选股"

        local_pool_count = len(symbols_map)

        # 2. Core ETFs (30) + CSI300/CSI500 Core Pool
        core_added = 0
        for etf in cls.get_core_etfs():
            s = etf["symbol"]
            name_map.setdefault(s, etf["name"])
            if industry_map.get(s, "通用行业") in ("通用行业", "", None):
                industry_map[s] = etf["industry"]
            if s not in symbols_map:
                symbols_map[s] = f"🏛️ 核心配置ETF ({etf['industry']})"
                core_added += 1

        core_stocks, core_source = cls.get_csi300_csi500_constituents()
        for st in core_stocks:
            s = st["symbol"]
            if st.get("name"):
                name_map.setdefault(s, st["name"])
            if st.get("industry") and industry_map.get(s, "通用行业") in ("通用行业", "", None):
                industry_map[s] = st["industry"]
            if s not in symbols_map:
                symbols_map[s] = f"🏛️ {st.get('source_tag', '核心池')}"
                core_added += 1

        # 3. Daily Full-Market Active Leaders (Top 80)
        leaders_added = 0
        leaders_source = ""
        if include_market_leaders:
            try:
                active_leaders = MarketDataService.get_market_active_leaders(limit=active_limit)
                for ld in active_leaders:
                    l_sym = ld["symbol"]
                    if ld.get("name"):
                        name_map[l_sym] = ld["name"]
                    ld_ind = ld.get("industry") or "活跃主线"
                    if ld_ind and industry_map.get(l_sym, "通用行业") in ("通用行业", "", None):
                        industry_map[l_sym] = ld_ind
                    if l_sym not in symbols_map:
                        symbols_map[l_sym] = f"🌐 全市场活跃活水 ({ld_ind})"
                        leaders_added += 1
                    if not leaders_source and ld.get("source"):
                        leaders_source = ld["source"]
            except Exception as e:
                logger.warning(f"Active market leaders fetch skipped: {e}")

        return {
            "symbols_map": symbols_map,
            "name_map": name_map,
            "industry_map": industry_map,
            "position_syms": position_syms,
            "stats": {
                "total": len(symbols_map),
                "local_pool_count": local_pool_count,
                "core_pool_added": core_added,
                "core_source": core_source,
                "market_leaders_added": leaders_added,
                "market_leaders_source": leaders_source,
            },
        }

    @classmethod
    def compute_cross_sectional_ranks(cls, candidate_items: List[Dict[str, Any]]) -> None:
        """
        In-place cross-sectional percentile calculation across all evaluated candidates:
        - rps_20, rps_60, rps_120 (0~100, higher = stronger relative strength)
        - vol_60_pct (0~100, lower = lower volatility / steadier defense)
        - ind_pe_pct (0~100 within same industry for positive PE_TTM, lower = cheaper)
        """
        if not candidate_items:
            return

        def _assign_percentiles(items: List[Dict[str, Any]], val_getter, out_key: str) -> None:
            valid = [(idx, val_getter(it)) for idx, it in enumerate(items)]
            valid = [(idx, float(v)) for idx, v in valid if v is not None]
            if not valid:
                return
            valid.sort(key=lambda x: x[1])
            n = len(valid)
            for rank_i, (orig_idx, _) in enumerate(valid):
                pct = round((rank_i / max(1, n - 1)) * 100.0, 1) if n > 1 else 50.0
                qm = items[orig_idx].setdefault("quant_metrics", {})
                qm[out_key] = pct

        _assign_percentiles(candidate_items, lambda it: (it.get("quant_metrics") or {}).get("ret_20"), "rps_20")
        _assign_percentiles(candidate_items, lambda it: (it.get("quant_metrics") or {}).get("ret_60"), "rps_60")
        _assign_percentiles(candidate_items, lambda it: (it.get("quant_metrics") or {}).get("ret_120"), "rps_120")
        _assign_percentiles(candidate_items, lambda it: (it.get("quant_metrics") or {}).get("vol_60_ann"), "vol_60_pct")

        # Within-industry PE_TTM percentile (only positive PE non-ETF stocks)
        by_ind: Dict[str, List[Tuple[int, float]]] = {}
        for idx, it in enumerate(candidate_items):
            if it.get("is_etf"):
                continue
            vf = it.get("valuation_and_fundamentals") or {}
            pe = vf.get("pe_ttm")
            ind = vf.get("industry") or "通用行业"
            if pe is not None and float(pe) > 0:
                by_ind.setdefault(ind, []).append((idx, float(pe)))

        for ind, pairs in by_ind.items():
            pairs.sort(key=lambda x: x[1])
            n = len(pairs)
            for rank_i, (orig_idx, _) in enumerate(pairs):
                pct = round((rank_i / max(1, n - 1)) * 100.0, 1) if n > 1 else 50.0
                qm = candidate_items[orig_idx].setdefault("quant_metrics", {})
                qm["ind_pe_pct"] = pct

    @classmethod
    def sync_core_universe_klines(cls, db: Optional[Session] = None, max_symbols: int = 200, max_workers: int = 6) -> Dict[str, Any]:
        """
        Incremental post-market K-line sync for local core pool (Positions + Watchlist + Core ETFs + Core Stocks)
        into SQLite stock_klines. Skips symbols already synced through latest trading date.
        """
        own_session = db is None
        session = db or SessionLocal()
        try:
            expected_date = MarketDataService.get_latest_trading_date()
            uni = cls.get_hybrid_candidate_universe(session, include_market_leaders=False)
            all_syms = list(uni["symbols_map"].keys())

            # Find symbols already up-to-date in SQLite
            from sqlalchemy import func
            latest_rows = (
                session.query(StockKline.symbol, func.max(StockKline.date))
                .filter(StockKline.symbol.in_(all_syms))
                .group_by(StockKline.symbol)
                .all()
            )
            latest_map = {r[0]: r[1] for r in latest_rows}
            stale_syms = [s for s in all_syms if (latest_map.get(s) or "") < expected_date][:max_symbols]

            if not stale_syms:
                return {"status": "up_to_date", "synced": 0, "skipped": len(all_syms), "expected_date": expected_date}

            synced_ok = 0
            failed = 0

            def _sync_one(sym: str) -> bool:
                with SessionLocal() as worker_db:
                    res = MarketDataService.sync_stock_klines_to_db(worker_db, sym, days=365)
                    return res.get("status") == "success"

            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = {pool.submit(_sync_one, s): s for s in stale_syms}
                for fut in as_completed(futs):
                    try:
                        if fut.result():
                            synced_ok += 1
                        else:
                            failed += 1
                    except Exception:
                        failed += 1

            return {
                "status": "completed",
                "synced": synced_ok,
                "failed": failed,
                "skipped_fresh": len(all_syms) - len(stale_syms),
                "expected_date": expected_date,
            }
        finally:
            if own_session:
                session.close()
