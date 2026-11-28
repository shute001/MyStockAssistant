import logging
import datetime
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import urllib.request
import urllib.parse
import codecs
import pandas as pd
import numpy as np
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session
from sqlalchemy import text

from database import StockKline, Watchlist, Position, Stock, SessionLocal, bj_now

logger = logging.getLogger(__name__)

# Attempt to import akshare and pandas_ta
try:
    import akshare as ak
    HAS_AKSHARE = True
except ImportError:
    HAS_AKSHARE = False
    logger.warning("AkShare not installed. Running in fallback mode.")

try:
    import pandas_ta as ta
    HAS_PANDAS_TA = True
except ImportError:
    HAS_PANDAS_TA = False

class MarketDataService:
    """A-Share Market Data & Quantitative Indicators Service with 1-Year Local Storage Engine"""

    _quote_health: Dict[str, Any] = {
        "status": "unknown",
        "source": "Tencent Finance",
        "updated_at": None,
        "message": "尚未请求行情"
    }
    _kline_health: Dict[str, Any] = {
        "status": "unknown",
        "source": None,
        "updated_at": None,
        "message": "尚未请求 K 线"
    }

    _eastmoney_fail_count: int = 0
    _eastmoney_disabled_until: float = 0.0
    _global_macro_cache: Dict[str, Any] = {"data": None, "cached_at": 0.0}
    _GLOBAL_MACRO_CACHE_TTL: float = 180.0  # 3 minutes cache for global markets
    _trading_calendar_cache: Dict[str, Any] = {
        "dates_set": set(),
        "sorted_dates": [],
        "synced_at": 0.0,
    }
    _TRADING_CALENDAR_TTL: float = 86400.0 * 7  # Refresh trading calendar every 7 days
    _market_leaders_cache: Dict[str, Any] = {"items": [], "cached_at": 0.0, "source": ""}
    _MARKET_LEADERS_TTL: float = 300.0  # 5 minutes cache for dynamic market leaders
    _fundamentals_cache: Dict[str, tuple[Dict[str, Any], float]] = {}
    _FUNDAMENTALS_TTL: float = 600.0  # 10 minutes cache for ROE / main flow / industry
    _index_kline_cache: Dict[str, tuple[pd.DataFrame, float]] = {}
    _INDEX_KLINE_TTL: float = 900.0  # 15 minutes cache for benchmark index K-lines

    _STOCK_NAME_CACHE: Dict[str, str] = {
        "600519": "贵州茅台",
        "000001": "平安银行",
        "300750": "宁德时代",
        "688001": "华兴源创",
        "000002": "万科A",
        "600036": "招商银行",
        "601318": "中国平安",
        "002475": "立讯精密",
        "688981": "中芯国际",
        "159883": "医疗器械ETF",
        "512480": "半导体ETF",
        "512690": "酒ETF",
        "515030": "新能源车ETF",
        "601127": "赛力斯",
        "300059": "东方财富",
        "300308": "中际旭创"
    }

    @staticmethod
    def format_symbol(symbol: str) -> str:
        """Format 6-digit stock code"""
        symbol = str(symbol).strip()
        if len(symbol) < 6:
            symbol = symbol.zfill(6)
        return symbol

    @staticmethod
    def _now_text() -> str:
        return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")

    @classmethod
    def _ensure_trading_calendar(cls) -> tuple[set, List[str]]:
        """
        Load authentic China A-Share trading calendar with 3-tier resilience:
        1. In-memory O(1) set & sorted list
        2. Local disk cache (backend/trading_calendar_cache.json, 7-day TTL)
        3. AkShare tool_trade_date_hist_sina() with 2.5s timeout -> persisted to disk
        4. Statutory holiday + Mon-Fri deterministic fallback if completely offline
        """
        import bisect
        import os

        now_ts = time.time()
        cache = cls._trading_calendar_cache
        if cache["dates_set"] and (now_ts - cache["synced_at"] < cls._TRADING_CALENDAR_TTL):
            return cache["dates_set"], cache["sorted_dates"]

        cache_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "trading_calendar_cache.json")

        # Try local disk cache first
        if os.path.exists(cache_file):
            try:
                mtime = os.path.getmtime(cache_file)
                with open(cache_file, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                dates_list = saved.get("dates") or []
                if len(dates_list) > 200:
                    sorted_d = sorted(set(str(d)[:10] for d in dates_list))
                    cache["dates_set"] = set(sorted_d)
                    cache["sorted_dates"] = sorted_d
                    cache["synced_at"] = mtime
                    if now_ts - mtime < cls._TRADING_CALENDAR_TTL:
                        return cache["dates_set"], cache["sorted_dates"]
            except Exception as e:
                logger.debug(f"Failed reading trading calendar cache file: {e}")

        # Try refreshing from AkShare with strict timeout so offline/sandbox never blocks
        if HAS_AKSHARE:
            try:
                def _fetch_ak_cal() -> List[str]:
                    df_cal = ak.tool_trade_date_hist_sina()
                    if df_cal is not None and not df_cal.empty:
                        col = df_cal.columns[0]
                        return [str(v)[:10] for v in df_cal[col].tolist() if str(v)[:4] >= "2020"]
                    return []

                with ThreadPoolExecutor(max_workers=1) as ex:
                    fetched_dates = ex.submit(_fetch_ak_cal).result(timeout=2.5)
                if len(fetched_dates) > 200:
                    sorted_d = sorted(set(fetched_dates))
                    cache["dates_set"] = set(sorted_d)
                    cache["sorted_dates"] = sorted_d
                    cache["synced_at"] = now_ts
                    try:
                        with open(cache_file, "w", encoding="utf-8") as f:
                            json.dump({"updated_at": cls._now_text(), "dates": sorted_d}, f)
                    except Exception:
                        pass
                    return cache["dates_set"], cache["sorted_dates"]
            except Exception as e:
                logger.debug(f"Trading calendar remote sync skipped/fallback: {e}")

        if cache["dates_set"]:
            cache["synced_at"] = now_ts
            return cache["dates_set"], cache["sorted_dates"]

        # Deterministic fallback: Mon-Fri minus fixed China statutory holidays (Jan 1, May 1-5, Oct 1-7)
        fallback_dates: List[str] = []
        cur = datetime.date(2022, 1, 1)
        end = datetime.date(bj_now().year + 1, 12, 31)
        while cur <= end:
            if cur.weekday() < 5:
                is_fixed_holiday = (
                    (cur.month == 1 and cur.day == 1)
                    or (cur.month == 5 and 1 <= cur.day <= 3)
                    or (cur.month == 10 and 1 <= cur.day <= 7)
                )
                if not is_fixed_holiday:
                    fallback_dates.append(cur.strftime("%Y-%m-%d"))
            cur += datetime.timedelta(days=1)

        cache["dates_set"] = set(fallback_dates)
        cache["sorted_dates"] = fallback_dates
        cache["synced_at"] = now_ts
        return cache["dates_set"], cache["sorted_dates"]

    @classmethod
    def is_trading_day(cls, dt: Optional[datetime.date] = None) -> bool:
        """Check whether a given date (defaults to today Beijing time) is an open A-Share trading day."""
        target = dt or bj_now().date()
        d_str = target.strftime("%Y-%m-%d")
        dates_set, sorted_dates = cls._ensure_trading_calendar()
        if sorted_dates and sorted_dates[0] <= d_str <= sorted_dates[-1]:
            return d_str in dates_set
        return target.weekday() < 5

    @classmethod
    def get_previous_trading_date(cls, ref_date: Optional[datetime.date] = None) -> str:
        """Return the latest completed trading date strictly BEFORE ref_date (YYYY-MM-DD)."""
        import bisect
        target = ref_date or bj_now().date()
        d_str = target.strftime("%Y-%m-%d")
        _, sorted_dates = cls._ensure_trading_calendar()
        if sorted_dates:
            idx = bisect.bisect_left(sorted_dates, d_str)
            if idx > 0:
                return sorted_dates[idx - 1]
        prev_dt = target - datetime.timedelta(days=1)
        while prev_dt.weekday() >= 5:
            prev_dt -= datetime.timedelta(days=1)
        return prev_dt.strftime("%Y-%m-%d")

    @classmethod
    def get_latest_trading_date(cls) -> str:
        """
        Calculate the expected latest completed or ongoing trading day string (YYYY-MM-DD)
        using the authentic China A-Share trading calendar (handles statutory holidays & weekends).
        - Non-trading day (weekend / statutory holiday): rolls back to last open trading day.
        - Trading day before 09:15: rolls back to previous open trading day.
        - Trading day at/after 09:15: current day.
        """
        import bisect
        now = bj_now()
        dt = now.date()
        d_str = dt.strftime("%Y-%m-%d")
        dates_set, sorted_dates = cls._ensure_trading_calendar()

        if cls.is_trading_day(dt):
            if now.hour < 9 or (now.hour == 9 and now.minute < 15):
                return cls.get_previous_trading_date(dt)
            return d_str

        if sorted_dates:
            idx = bisect.bisect_right(sorted_dates, d_str) - 1
            if idx >= 0:
                return sorted_dates[idx]

        return cls.get_previous_trading_date(dt)

    @classmethod
    def is_trading_time(cls) -> bool:
        """
        Check if China A-Share market is currently in active trading session.
        Respects both weekends AND statutory holidays via trading calendar:
        - Morning session: 09:15 - 11:35 (including call auction and buffer)
        - Afternoon session: 12:55 - 15:05 (including closing call auction and buffer)
        """
        now = bj_now()
        if not cls.is_trading_day(now.date()):
            return False
        # Morning: 09:15 to 11:35
        if (now.hour == 9 and now.minute >= 15) or (now.hour == 10) or (now.hour == 11 and now.minute <= 35):
            return True
        # Afternoon: 12:55 to 15:05
        if (now.hour == 12 and now.minute >= 55) or (now.hour in (13, 14)) or (now.hour == 15 and now.minute <= 5):
            return True
        return False

    @classmethod
    def get_data_health(cls) -> Dict[str, Dict[str, Any]]:
        """Return non-price metadata so clients can distinguish live, delayed and mock data."""
        return {
            "quote": dict(cls._quote_health),
            "kline": dict(cls._kline_health)
        }

    @staticmethod
    def get_symbol_prefix_and_market(symbol: str) -> tuple[str, str]:
        """
        Returns (prefix, market) for Stocks & ETF Funds.
        Prefixes: 'sh', 'sz', 'bj'
        Market: '1' (Shanghai), '0' (Shenzhen/Beijing)
        """
        s = str(symbol).strip().zfill(6)
        if s.startswith("5") or s.startswith("6") or s.startswith("9"):
            return "sh", "1"
        elif s.startswith("1") or s.startswith("0") or s.startswith("3") or s.startswith("2"):
            return "sz", "0"
        else:
            return "bj", "0"

    @classmethod
    def get_stock_name(cls, symbol: str) -> str:
        """Resolve A-share stock & ETF symbol to real Chinese name with multi-tier cache & DB lookup"""
        symbol = cls.format_symbol(symbol)
        if symbol in cls._STOCK_NAME_CACHE:
            return cls._STOCK_NAME_CACHE[symbol]

        # Tier 1: Check local database tables (Stock, ScreenerRecommendationRecord, Position)
        try:
            from database import SessionLocal, Stock, ScreenerRecommendationRecord, Position
            with SessionLocal() as db:
                stk = db.query(Stock).filter(Stock.symbol == symbol).first()
                if stk and stk.name and not stk.name.isdigit():
                    cls._STOCK_NAME_CACHE[symbol] = stk.name
                    return stk.name

                rec = db.query(ScreenerRecommendationRecord).filter(ScreenerRecommendationRecord.symbol == symbol).order_by(ScreenerRecommendationRecord.id.desc()).first()
                if rec and rec.name and not rec.name.isdigit():
                    cls._STOCK_NAME_CACHE[symbol] = rec.name
                    return rec.name

                pos = db.query(Position).filter(Position.symbol == symbol).first()
                if pos and pos.name and not pos.name.isdigit():
                    cls._STOCK_NAME_CACHE[symbol] = pos.name
                    return pos.name
        except Exception:
            pass

        # Tier 2: Real-time Tencent Finance quote lookup
        prefix, _ = cls.get_symbol_prefix_and_market(symbol)
        url = f"http://qt.gtimg.cn/q=s_{prefix}{symbol}"

        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            res = urllib.request.urlopen(req, timeout=3).read().decode('gbk', errors='ignore')
            parts = res.split('~')
            if len(parts) > 2 and parts[1].strip():
                name = parts[1].strip()
                if name and not name.isdigit():
                    cls._STOCK_NAME_CACHE[symbol] = name
                    return name
        except Exception as e:
            logger.warning(f"Failed to fetch stock/ETF name for {symbol}: {e}")

        return f"股票{symbol}"

    @classmethod
    def search_stock_by_query(cls, query: str) -> List[Dict[str, str]]:
        """
        Smart stock & ETF fuzzy search engine using Tencent Smartbox API.
        Resolves arbitrary stock names (e.g., '茅台', '立讯精密', '医疗器械ETF') or codes (e.g., '688981')
        into canonical 6-digit symbols and human-friendly names in milliseconds.
        """
        query = str(query).strip()
        if not query:
            return []

        # 1. Direct match if 6-digit code
        if query.isdigit() and len(query) == 6:
            name = cls.get_stock_name(query)
            return [{"symbol": query, "name": name, "type": "GP-A"}]

        # 2. Check in-memory cache
        for sym, n in cls._STOCK_NAME_CACHE.items():
            if query == n or (len(query) >= 2 and query in n):
                return [{"symbol": sym, "name": n, "type": "GP-A"}]

        # 3. Call Tencent Smartbox API
        try:
            encoded_q = urllib.parse.quote(query)
            url = f"http://smartbox.gtimg.cn/s3/?t=all&q={encoded_q}"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            res = urllib.request.urlopen(req, timeout=3).read().decode('gbk', errors='ignore')
            
            raw = res.split('"')[1] if '"' in res else ""
            results = []
            for part in raw.split('^'):
                fields = part.split('~')
                if len(fields) >= 5:
                    prefix, code, name, pinyin, stype = fields[0], fields[1], fields[2], fields[3], fields[4]
                    try:
                        name = codecs.decode(name, 'unicode_escape')
                    except Exception:
                        pass
                    # Filter for A-shares, ETFs, LOFs, indices
                    if any(k in stype for k in ['GP', 'ETF', 'LOF', 'KJ']):
                        code = cls.format_symbol(code)
                        cls._STOCK_NAME_CACHE[code] = name
                        results.append({"symbol": code, "name": name, "type": stype})
            return results[:6]
        except Exception as e:
            logger.warning(f"Error searching stock by query '{query}': {e}")
            return []

    @classmethod
    def enrich_stock_names(cls, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Batch enrich stock/ETF names in import list if missing or default"""
        for item in items:
            symbol = item.get("symbol", "")
            current_name = item.get("name", "")
            if not current_name or current_name.startswith("股票") or current_name.startswith("代码") or current_name == symbol:
                item["name"] = cls.get_stock_name(symbol)
        return items

    @classmethod
    def get_batch_realtime_quotes(cls, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
        """
        Fetch batch full real-time quotes for Stocks & ETFs via Tencent Finance full quote API.
        Includes OHLC, prev_close, turnover_rate, PE(dynamic/TTM), PB, amplitude,
        float/total market cap, and limit-up/down prices.
        """
        if not symbols:
            return {}

        formatted_symbols = list(dict.fromkeys(cls.format_symbol(s) for s in symbols if s))
        items = []
        for s in formatted_symbols:
            prefix, _ = cls.get_symbol_prefix_and_market(s)
            items.append(f"{prefix}{s}")

        results: Dict[str, Dict[str, Any]] = {}
        # Full quote payload is ~350 bytes/symbol; chunk size 80 keeps URL short and latency ~60ms
        chunk_size = 80
        any_success = False

        for i in range(0, len(items), chunk_size):
            chunk = items[i:i + chunk_size]
            url = f"http://qt.gtimg.cn/q={','.join(chunk)}"
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
                res = urllib.request.urlopen(req, timeout=4).read().decode('gbk', errors='ignore')
                lines = res.strip().split(';')
                for line in lines:
                    line = line.strip()
                    if not line:
                        continue
                    parts = line.split('~')
                    if len(parts) > 35 and parts[2]:
                        name = parts[1].strip()
                        code = parts[2].strip().zfill(6)
                        price = cls._safe_float(parts[3], 0.0) or 0.0
                        prev_close = cls._safe_float(parts[4], 0.0) or 0.0
                        open_p = cls._safe_float(parts[5], 0.0) or 0.0
                        vol = cls._safe_float(parts[6], 0.0) or 0.0
                        chg = cls._safe_float(parts[31], 0.0) or 0.0
                        pct = cls._safe_float(parts[32], 0.0) or 0.0
                        high_p = cls._safe_float(parts[33], 0.0) or 0.0
                        low_p = cls._safe_float(parts[34], 0.0) or 0.0
                        amt_wan = cls._safe_float(parts[37], 0.0) or 0.0
                        turnover_rate = cls._safe_float(parts[38], 0.0) or 0.0
                        pe_dynamic = cls._safe_float(parts[39], None) if len(parts) > 39 else None
                        amplitude = cls._safe_float(parts[43], 0.0) or 0.0 if len(parts) > 43 else 0.0
                        float_mcap_yi = cls._safe_float(parts[44], 0.0) or 0.0 if len(parts) > 44 else 0.0
                        mcap_yi = cls._safe_float(parts[45], 0.0) or 0.0 if len(parts) > 45 else 0.0
                        pb_val = cls._safe_float(parts[46], None) if len(parts) > 46 else None
                        limit_up = cls._safe_float(parts[47], None) if len(parts) > 47 else None
                        limit_down = cls._safe_float(parts[48], None) if len(parts) > 48 else None
                        pe_ttm = cls._safe_float(parts[52], None) if len(parts) > 52 else None
                        pe_static = cls._safe_float(parts[53], None) if len(parts) > 53 else None
                        stype = parts[61].strip() if len(parts) > 61 else ""
                        raw_div = cls._safe_float(parts[64], None) if len(parts) > 64 else None
                        dividend_yield_ttm = round(raw_div, 2) if (raw_div is not None and 0.0 < raw_div <= 25.0) else None

                        is_etf_code = code.startswith(("51", "159", "56", "58", "15", "16", "501"))
                        if is_etf_code and pb_val == 0.0:
                            pb_val = None
                        if prev_close <= 0 and price > 0:
                            prev_close = round(price - chg, 3)

                        if name:
                            cls._STOCK_NAME_CACHE[code] = name
                        results[code] = {
                            "symbol": code,
                            "name": name,
                            "current_price": price,
                            "prev_close": prev_close,
                            "open_price": open_p,
                            "high_price": high_p,
                            "low_price": low_p,
                            "change": chg,
                            "pct_chg": f"{pct:+.2f}%",
                            "pct_chg_num": pct,
                            "volume": vol,
                            "amount_wan": amt_wan,
                            "amount_yi": round(amt_wan / 10000.0, 2),
                            "turnover_rate": turnover_rate,
                            "amplitude": amplitude,
                            "pe_dynamic": pe_dynamic,
                            "pe_ttm": pe_ttm if pe_ttm is not None else pe_dynamic,
                            "pe_static": pe_static,
                            "pb": pb_val,
                            "dividend_yield_ttm": dividend_yield_ttm,
                            "float_market_cap_yi": float_mcap_yi,
                            "market_cap_yi": mcap_yi,
                            "limit_up_price": limit_up if (limit_up and limit_up > 0) else None,
                            "limit_down_price": limit_down if (limit_down and limit_down > 0) else None,
                            "stype": stype,
                        }
                    elif len(parts) > 5 and parts[2]:
                        # Fallback compatibility if brief quote format returned
                        name = parts[1].strip()
                        code = parts[2].strip().zfill(6)
                        price = cls._safe_float(parts[3], 0.0) or 0.0
                        chg = cls._safe_float(parts[4], 0.0) or 0.0
                        prev_close = round(price - chg, 3) if price > 0 else 0.0
                        pct = cls._safe_float(parts[5], 0.0) or 0.0
                        vol = cls._safe_float(parts[6], 0.0) or 0.0 if len(parts) > 6 else 0.0
                        amt_wan = cls._safe_float(parts[7], 0.0) or 0.0 if len(parts) > 7 else 0.0
                        mcap_yi = cls._safe_float(parts[9], 0.0) or 0.0 if len(parts) > 9 else 0.0
                        if name:
                            cls._STOCK_NAME_CACHE[code] = name
                        results[code] = {
                            "symbol": code,
                            "name": name,
                            "current_price": price,
                            "prev_close": prev_close,
                            "open_price": prev_close,
                            "high_price": price,
                            "low_price": price,
                            "change": chg,
                            "pct_chg": f"{pct:+.2f}%",
                            "pct_chg_num": pct,
                            "volume": vol,
                            "amount_wan": amt_wan,
                            "amount_yi": round(amt_wan / 10000.0, 2),
                            "turnover_rate": 0.0,
                            "amplitude": 0.0,
                            "pe_dynamic": None,
                            "pe_ttm": None,
                            "pe_static": None,
                            "pb": None,
                            "float_market_cap_yi": 0.0,
                            "market_cap_yi": mcap_yi,
                            "limit_up_price": None,
                            "limit_down_price": None,
                            "stype": parts[10].strip() if len(parts) > 10 else "",
                        }
                any_success = True
            except Exception as e:
                logger.warning(f"Error fetching batch quotes chunk {i//chunk_size + 1}: {e}")

        if any_success:
            cls._quote_health = {
                "status": "live" if results else "unavailable",
                "source": "Tencent Finance (Full Quote)",
                "updated_at": cls._now_text(),
                "message": "" if results else "行情源未返回有效报价"
            }
        else:
            cls._quote_health = {
                "status": "unavailable",
                "source": "Tencent Finance",
                "updated_at": cls._now_text(),
                "message": "实时行情暂不可用，界面价格可能使用成本价或空值"
            }

        return results

    @classmethod
    def get_batch_fundamental_enrichment(cls, symbols: List[str]) -> Dict[str, Dict[str, Any]]:
        """
        Batch fetch ROE, Main Net Inflow (主力净流入万元), Industry, and PE/PB from EastMoney ulist API
        with 10-minute in-memory TTL cache and graceful fallback when offline/rate-limited.
        """
        if not symbols:
            return {}

        now_ts = time.time()
        out: Dict[str, Dict[str, Any]] = {}
        missing_syms: List[str] = []

        for raw_s in symbols:
            s = cls.format_symbol(raw_s)
            cached = cls._fundamentals_cache.get(s)
            if cached and (now_ts - cached[1] < cls._FUNDAMENTALS_TTL):
                out[s] = cached[0]
            elif not s.startswith(("51", "159", "56", "58", "15", "16", "501")):
                missing_syms.append(s)

        missing_syms = list(dict.fromkeys(missing_syms))
        if missing_syms and now_ts >= cls._eastmoney_disabled_until:
            chunk_size = 60
            for i in range(0, len(missing_syms), chunk_size):
                chunk = missing_syms[i:i + chunk_size]
                secids = []
                for s in chunk:
                    _, mkt = cls.get_symbol_prefix_and_market(s)
                    secids.append(f"{mkt}.{s}")
                url = (
                    "http://push2.eastmoney.com/api/qt/ulist.np/get?"
                    f"fltt=2&invt=2&fields=f12,f14,f9,f23,f37,f62,f100,f115&secids={','.join(secids)}"
                )
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    res = json.loads(urllib.request.urlopen(req, timeout=2.5).read().decode("utf-8"))
                    diff = (res.get("data") or {}).get("diff") or []
                    for item in diff:
                        code = str(item.get("f12") or "").strip().zfill(6)
                        if not code:
                            continue
                        f62_raw = cls._safe_float(item.get("f62"), None)
                        info = {
                            "symbol": code,
                            "roe": cls._safe_float(item.get("f37"), None),
                            "pe_ttm_em": cls._safe_float(item.get("f115"), None) or cls._safe_float(item.get("f9"), None),
                            "pb_em": cls._safe_float(item.get("f23"), None),
                            "main_net_inflow_wan": round(f62_raw / 10000.0, 2) if f62_raw is not None else None,
                            "industry": str(item.get("f100") or "").strip() or None,
                        }
                        cls._fundamentals_cache[code] = (info, now_ts)
                        out[code] = info
                except Exception as e:
                    logger.debug(f"EastMoney fundamental batch enrichment fallback: {e}")
                    break

        return out

    @classmethod
    def get_market_active_leaders(cls, limit: int = 24) -> List[Dict[str, Any]]:
        """
        Dynamically discover active A-share sector/market leaders outside the user's static watchlist.
        Dual-source resilience:
          1. EastMoney A-share main net inflow + liquidity leaders (with real industry & ROE)
          2. Sina Finance A-share active turnover leaders fallback
        Applies strict risk & liquidity hygiene: non-ST, non-delisting, market cap >= 50亿,
        amount >= 2亿, non-limit-locked (-3.5% <= pct_chg <= 9.2%), max 3 per industry.
        """
        now_ts = time.time()
        if (
            cls._market_leaders_cache["items"]
            and (now_ts - cls._market_leaders_cache["cached_at"] < cls._MARKET_LEADERS_TTL)
        ):
            return cls._market_leaders_cache["items"][:limit]

        raw_candidates: List[Dict[str, Any]] = []
        source_used = ""

        # 1. Primary: EastMoney Main Net Inflow Leaders
        try:
            url_em = (
                "http://push2.eastmoney.com/api/qt/clist/get?"
                "pn=1&pz=65&po=1&np=1&fltt=2&invt=2"
                "&fields=f12,f14,f2,f3,f6,f8,f9,f20,f21,f23,f37,f62,f100,f115"
                "&fid=f62&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23"
            )
            req = urllib.request.Request(url_em, headers={"User-Agent": "Mozilla/5.0"})
            res = json.loads(urllib.request.urlopen(req, timeout=3.0).read().decode("utf-8"))
            diff = (res.get("data") or {}).get("diff") or []
            for row in diff:
                code = str(row.get("f12") or "").strip().zfill(6)
                name = str(row.get("f14") or "").strip()
                if not code or not name:
                    continue
                price = cls._safe_float(row.get("f2"), 0.0) or 0.0
                pct = cls._safe_float(row.get("f3"), 0.0) or 0.0
                amt_yuan = cls._safe_float(row.get("f6"), 0.0) or 0.0
                turnover = cls._safe_float(row.get("f8"), 0.0) or 0.0
                pe_ttm = cls._safe_float(row.get("f115"), None) or cls._safe_float(row.get("f9"), None)
                pb = cls._safe_float(row.get("f23"), None)
                roe = cls._safe_float(row.get("f37"), None)
                mcap_yuan = cls._safe_float(row.get("f20"), 0.0) or 0.0
                inflow_yuan = cls._safe_float(row.get("f62"), None)
                industry = str(row.get("f100") or "").strip() or "全市场主线"

                info_fund = {
                    "symbol": code,
                    "roe": roe,
                    "pe_ttm_em": pe_ttm,
                    "pb_em": pb,
                    "main_net_inflow_wan": round(inflow_yuan / 10000.0, 2) if inflow_yuan is not None else None,
                    "industry": industry,
                }
                cls._fundamentals_cache[code] = (info_fund, now_ts)
                raw_candidates.append({
                    "symbol": code,
                    "name": name,
                    "price": price,
                    "pct_chg": pct,
                    "amount_yi": round(amt_yuan / 1e8, 2),
                    "turnover_rate": turnover,
                    "pe_ttm": pe_ttm,
                    "pb": pb,
                    "roe": roe,
                    "market_cap_yi": round(mcap_yuan / 1e8, 2),
                    "main_net_inflow_yi": round(inflow_yuan / 1e8, 2) if inflow_yuan is not None else None,
                    "industry": industry,
                })
            if raw_candidates:
                source_used = "EastMoney"
        except Exception as e:
            logger.debug(f"EastMoney market leaders discovery fallback to Sina: {e}")

        # 2. Secondary Fallback: Sina Finance Active A-share Leaders (by turnover amount)
        if not raw_candidates:
            try:
                url_sina = (
                    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                    "Market_Center.getHQNodeData?page=1&num=60&sort=amount&asc=0&node=hs_a&symbol=&_s_r_a=init"
                )
                req = urllib.request.Request(
                    url_sina,
                    headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"},
                )
                res = json.loads(urllib.request.urlopen(req, timeout=3.5).read().decode("utf-8"))
                if isinstance(res, list):
                    for row in res:
                        code = str(row.get("code") or "").strip().zfill(6)
                        name = str(row.get("name") or "").strip()
                        if not code or not name:
                            continue
                        price = cls._safe_float(row.get("trade"), 0.0) or 0.0
                        pct = cls._safe_float(row.get("changepercent"), 0.0) or 0.0
                        amt_yuan = cls._safe_float(row.get("amount"), 0.0) or 0.0
                        turnover = cls._safe_float(row.get("turnoverratio"), 0.0) or 0.0
                        pe_val = cls._safe_float(row.get("per"), None)
                        pb_val = cls._safe_float(row.get("pb"), None)
                        mcap_wan = cls._safe_float(row.get("mktcap"), 0.0) or 0.0
                        raw_candidates.append({
                            "symbol": code,
                            "name": name,
                            "price": price,
                            "pct_chg": pct,
                            "amount_yi": round(amt_yuan / 1e8, 2),
                            "turnover_rate": turnover,
                            "pe_ttm": pe_val,
                            "pb": pb_val,
                            "roe": None,
                            "market_cap_yi": round(mcap_wan / 10000.0, 2),
                            "main_net_inflow_yi": None,
                            "industry": "活跃成交龙头",
                        })
                    if raw_candidates:
                        source_used = "Sina Finance"
            except Exception as e:
                logger.warning(f"Sina market leaders discovery failed: {e}")

        # 3. Quality, Valuation Hygiene & Sector Diversification Filter
        selected: List[Dict[str, Any]] = []
        ind_counter: Dict[str, int] = {}
        for item in raw_candidates:
            sym = item["symbol"]
            name = item["name"]
            if "ST" in name.upper() or "退" in name or sym.startswith(("8", "4", "92")):
                continue
            if item["price"] <= 2.5 or item["amount_yi"] < 2.0 or item["market_cap_yi"] < 50.0:
                continue
            # Exclude locked limit-up (>9.2% on main board / >18.5% on 20cm) and sharp breakdowns
            max_buyable_pct = 18.2 if sym.startswith(("300", "301", "688")) else 9.2
            if item["pct_chg"] > max_buyable_pct or item["pct_chg"] < -3.5:
                continue
            # Fundamental hygiene: exclude severely loss-making companies (PE < 0 and ROE < 0)
            pe_v = item.get("pe_ttm")
            roe_v = item.get("roe")
            if pe_v is not None and pe_v < 0 and (roe_v is None or roe_v < 0):
                continue

            ind = item.get("industry") or "活跃主线"
            max_per_ind = 3 if ind not in ("活跃成交龙头", "全市场主线") else limit
            if ind_counter.get(ind, 0) >= max_per_ind:
                continue

            ind_counter[ind] = ind_counter.get(ind, 0) + 1
            cls._STOCK_NAME_CACHE[sym] = name
            item["source"] = source_used
            selected.append(item)
            if len(selected) >= limit:
                break

        if selected:
            cls._market_leaders_cache = {
                "items": selected,
                "cached_at": now_ts,
                "source": source_used,
            }
        return selected

    @classmethod
    def get_index_kline(cls, index_symbol: str = "sh000300", days: int = 500) -> pd.DataFrame:
        """
        Fetch authentic daily K-lines for major A-share benchmark indices (e.g. CSI 300 'sh000300',
        Shanghai Composite 'sh000001', ChiNext 'sz399006').
        Avoids get_symbol_prefix_and_market collision ('000300' stock vs 'sh000300' index).
        """
        norm = index_symbol.lower().strip()
        index_map = {
            "sh000300": ("1.000300", "sh000300"),
            "000300": ("1.000300", "sh000300"),
            "hs300": ("1.000300", "sh000300"),
            "sh000001": ("1.000001", "sh000001"),
            "sz399006": ("0.399006", "sz399006"),
            "sh000905": ("1.000905", "sh000905"),
        }
        secid, qq_code = index_map.get(norm, ("1.000300", "sh000300"))
        cache_key = f"{qq_code}_{days}"
        now_ts = time.time()
        cached = cls._index_kline_cache.get(cache_key)
        if cached and (now_ts - cached[1] < cls._INDEX_KLINE_TTL) and not cached[0].empty:
            return cached[0].copy()

        df = pd.DataFrame()
        # 1. Primary: EastMoney Index K-line
        if now_ts >= cls._eastmoney_disabled_until:
            try:
                url_em = (
                    f"http://push2his.eastmoney.com/api/qt/stock/kline/get?secid={secid}"
                    f"&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
                    f"&klt=101&fqt=1&end=20500101&lmt={days}"
                )
                req = urllib.request.Request(url_em, headers={"User-Agent": "Mozilla/5.0"})
                res = json.loads(urllib.request.urlopen(req, timeout=3.0).read().decode("utf-8"))
                klines = ((res.get("data") or {}).get("klines")) or []
                records = []
                for line in klines:
                    parts = line.split(",")
                    records.append({
                        "date": parts[0],
                        "symbol": qq_code,
                        "open": float(parts[1]),
                        "close": float(parts[2]),
                        "high": float(parts[3]),
                        "low": float(parts[4]),
                        "volume": int(float(parts[5])),
                        "pct_chg": float(parts[8]),
                    })
                if records:
                    df = pd.DataFrame(records)
            except Exception as e:
                logger.debug(f"EastMoney index kline fallback to Tencent for {qq_code}: {e}")

        # 2. Secondary Fallback: Tencent Index K-line (always fast & reliable)
        if df.empty:
            try:
                url_qq = f"http://proxy.finance.qq.com/ifzq/appstock/app/fqkline/get?param={qq_code},day,,,{days},"
                req = urllib.request.Request(
                    url_qq,
                    headers={"User-Agent": "Mozilla/5.0", "Referer": "http://finance.qq.com/"},
                )
                res = json.loads(urllib.request.urlopen(req, timeout=4.0).read().decode("utf-8"))
                klines = ((res.get("data") or {}).get(qq_code) or {}).get("day") or []
                records = []
                prev_c = None
                for bar in klines:
                    o_p, c_p, h_p, l_p = float(bar[1]), float(bar[2]), float(bar[3]), float(bar[4])
                    vol = int(float(bar[5])) if len(bar) > 5 else 0
                    pct = round((c_p - prev_c) / prev_c * 100.0, 2) if (prev_c and prev_c > 0) else 0.0
                    prev_c = c_p
                    records.append({
                        "date": str(bar[0]),
                        "symbol": qq_code,
                        "open": o_p,
                        "close": c_p,
                        "high": h_p,
                        "low": l_p,
                        "volume": vol,
                        "pct_chg": pct,
                    })
                if records:
                    df = pd.DataFrame(records)
            except Exception as e:
                logger.warning(f"Tencent index kline failed for {qq_code}: {e}")

        if not df.empty:
            df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
            df = df.sort_values("date").reset_index(drop=True)
            cls._index_kline_cache[cache_key] = (df, now_ts)
        return df

    @classmethod
    def get_realtime_quote(cls, symbol: str) -> Dict[str, Any]:
        """Fetch accurate real-time stock/ETF price and percentage change"""
        symbol = cls.format_symbol(symbol)
        quotes = cls.get_batch_realtime_quotes([symbol])
        if symbol in quotes:
            return quotes[symbol]
        return {
            "symbol": symbol,
            "name": cls.get_stock_name(symbol),
            "current_price": 0.0,
            "pct_chg": "0.00%",
            "pct_chg_num": 0.0
        }

    @classmethod
    def _fetch_remote_kline(cls, symbol: str, days: int = 365, allow_mock: bool = False) -> pd.DataFrame:
        """Fetch forward-split-adjusted (qfq) daily K-lines with accurate turnover & percentage change"""
        symbol = cls.format_symbol(symbol)
        df = pd.DataFrame()

        # 1. Primary Source: EastMoney REST API (with dynamic circuit breaker)
        now_ts = time.time()
        should_try_eastmoney = (now_ts >= cls._eastmoney_disabled_until)

        if should_try_eastmoney:
            try:
                _, market = cls.get_symbol_prefix_and_market(symbol)
                secid = f"{market}.{symbol}"
                url_em = f"http://push2his.eastmoney.com/api/qt/stock/kline/get?secid={secid}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61&klt=101&fqt=1&end=20500101&lmt={days}"
                req = urllib.request.Request(url_em, headers={'User-Agent': 'Mozilla/5.0'})
                res = json.loads(urllib.request.urlopen(req, timeout=3).read().decode('utf-8'))
                data = res.get("data") if res and isinstance(res, dict) else None
                klines = data.get("klines", []) if data and isinstance(data, dict) else []
                records = []
                for line in klines:
                    parts = line.split(',')
                    # parts: 0=date, 1=open, 2=close, 3=high, 4=low, 5=vol, 6=amount, 7=amp, 8=pct_chg, 9=chg, 10=turnover
                    records.append({
                        "date": parts[0],
                        "symbol": symbol,
                        "open": float(parts[1]),
                        "close": float(parts[2]),
                        "high": float(parts[3]),
                        "low": float(parts[4]),
                        "volume": int(parts[5]),
                        "amount": float(parts[6]),
                        "pct_chg": float(parts[8]),
                        "turnover": float(parts[10]) if len(parts) > 10 and parts[10] != "" else 0.0
                    })
                if records:
                    df = pd.DataFrame(records)
                    cls._eastmoney_fail_count = 0
                    cls._kline_health = {
                        "status": "live",
                        "source": "EastMoney",
                        "updated_at": cls._now_text(),
                        "message": "成功拉取完整K线及换手率数据"
                    }
            except Exception as e:
                cls._eastmoney_fail_count += 1
                if cls._eastmoney_fail_count >= 3:
                    cls._eastmoney_disabled_until = time.time() + 600
                    logger.warning(f"EastMoney K-line unreachable ({e}). Circuit breaker activated: routing directly to Tencent Finance for the next 10 minutes.")
                else:
                    logger.warning(f"EastMoney K-line failed for {symbol}, trying Tencent: {e}")

        # 2. Secondary Fallback: Tencent Finance qfq API
        if df.empty:
            prefix, _ = cls.get_symbol_prefix_and_market(symbol)
            url_qq = f"http://proxy.finance.qq.com/ifzq/appstock/app/fqkline/get?param={prefix}{symbol},day,,,{days},qfq"
            try:
                headers = {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                    'Referer': 'http://finance.qq.com/'
                }
                req = urllib.request.Request(url_qq, headers=headers)
                res = json.loads(urllib.request.urlopen(req, timeout=5).read().decode('utf-8'))
                data = res.get("data", {}).get(f"{prefix}{symbol}", {})
                klines = data.get("qfqday") or data.get("day", [])
                records = []
                prev_close = None
                for bar in klines:
                    open_p = float(bar[1])
                    close_p = float(bar[2])
                    high_p = float(bar[3])
                    low_p = float(bar[4])
                    vol = int(float(bar[5])) if len(bar) > 5 else 0
                    if prev_close is not None and prev_close > 0:
                        chg_pct = round((close_p - prev_close) / prev_close * 100, 2)
                    else:
                        chg_pct = round((close_p - open_p) / open_p * 100, 2) if open_p > 0 else 0.0
                    prev_close = close_p

                    records.append({
                        "date": bar[0],
                        "symbol": symbol,
                        "open": open_p,
                        "close": close_p,
                        "high": high_p,
                        "low": low_p,
                        "volume": vol,
                        "amount": round(close_p * vol, 2),
                        "pct_chg": chg_pct,
                        "turnover": 0.0
                    })
                if records:
                    df = pd.DataFrame(records)
                    cls._kline_health = {
                        "status": "live",
                        "source": "Tencent Finance",
                        "updated_at": cls._now_text(),
                        "message": "使用腾讯财经前复权K线"
                    }
            except Exception as e:
                logger.error(f"Error fetching Tencent K-line for {symbol}: {e}")

        # 3. Tertiary Fallback: strictly refuse synthetic mock K-lines unless explicitly allowed
        if df.empty:
            if not allow_mock:
                cls._kline_health = {
                    "status": "unavailable",
                    "source": "None",
                    "updated_at": cls._now_text(),
                    "message": f"无法获取 {symbol} 真实K线，已拦截模拟数据"
                }
                return pd.DataFrame()
            df = cls._generate_mock_kline(symbol, days)
            df.attrs["is_mock"] = True
            cls._kline_health = {
                "status": "mock",
                "source": "Mock Generator",
                "updated_at": cls._now_text(),
                "message": "离线状态使用模拟K线"
            }

        if "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")

        df = df.sort_values("date").reset_index(drop=True)

        # Update latest bar with real-time quote if market is currently open
        now = bj_now()
        is_trading_time = (now.weekday() < 5) and (
            (now.hour == 9 and now.minute >= 30) or (10 <= now.hour <= 14) or (now.hour == 15 and now.minute <= 5)
        )
        quote = cls.get_realtime_quote(symbol)
        if len(df) > 0 and quote.get("current_price", 0) > 0:
            if is_trading_time:
                # Intraday: dynamically reflect current fluctuating price on the latest bar
                df.at[df.index[-1], "close"] = quote["current_price"]
                df.at[df.index[-1], "pct_chg"] = quote["pct_chg_num"]
            else:
                # Post-market / Weekend: if latest bar date is the expected last trading day, ensure exact alignment
                expected_last_date = cls.get_latest_trading_date()
                if df.iloc[-1]["date"] == expected_last_date:
                    df.at[df.index[-1], "close"] = quote["current_price"]
                    df.at[df.index[-1], "pct_chg"] = quote["pct_chg_num"]

        # Calculate comprehensive technical metrics (MA5~250, MACD, KDJ, RSI, BOLL, Volume MA)
        df = cls._calculate_indicators(df)
        return df

    @classmethod
    def _calculate_indicators(cls, df: pd.DataFrame) -> pd.DataFrame:
        """Calculate comprehensive MA, MACD, KDJ, RSI, BOLL, and Volume Ratio metrics"""
        if df.empty:
            return df

        df["close"] = df["close"].astype(float)
        df["high"] = df["high"].astype(float)
        df["low"] = df["low"].astype(float)
        df["open"] = df["open"].astype(float)
        df["volume"] = df["volume"].astype(float)

        # 1. Moving Averages: Short (5, 10, 20), Mid (60, 120), Long/Annual (250)
        df["ma5"] = df["close"].rolling(window=5).mean().round(2)
        df["ma10"] = df["close"].rolling(window=10).mean().round(2)
        df["ma20"] = df["close"].rolling(window=20).mean().round(2)
        df["ma60"] = df["close"].rolling(window=60).mean().round(2)
        df["ma120"] = df["close"].rolling(window=120).mean().round(2)
        df["ma250"] = df["close"].rolling(window=250).mean().round(2)

        # 2. MACD (EMA12, EMA26, Signal 9)
        ema12 = df["close"].ewm(span=12, adjust=False).mean()
        ema26 = df["close"].ewm(span=26, adjust=False).mean()
        df["macd_dif"] = (ema12 - ema26).round(3)
        df["macd_dea"] = df["macd_dif"].ewm(span=9, adjust=False).mean().round(3)
        df["macd_hist"] = ((df["macd_dif"] - df["macd_dea"]) * 2).round(3)

        # 3. KDJ (9, 3, 3)
        low_min = df["low"].rolling(9).min()
        high_max = df["high"].rolling(9).max()
        rsv = (df["close"] - low_min) / (high_max - low_min + 1e-8) * 100
        
        k = [50.0]
        d = [50.0]
        for val in rsv.iloc[1:]:
            if np.isnan(val):
                val = 50.0
            k_val = (2/3) * k[-1] + (1/3) * val
            d_val = (2/3) * d[-1] + (1/3) * k_val
            k.append(k_val)
            d.append(d_val)
            
        df["kdj_k"] = [round(x, 2) for x in k]
        df["kdj_d"] = [round(x, 2) for x in d]
        df["kdj_j"] = [round(3 * kv - 2 * dv, 2) for kv, dv in zip(k, d)]

        # 3.1 Mid-Term Swing KDJ (21, 3, 3) - Robust monthly/mid-term wave filter
        low_min_21 = df["low"].rolling(21).min()
        high_max_21 = df["high"].rolling(21).max()
        rsv_21 = (df["close"] - low_min_21) / (high_max_21 - low_min_21 + 1e-8) * 100
        k21 = [50.0]
        d21 = [50.0]
        for val in rsv_21.iloc[1:]:
            if np.isnan(val):
                val = 50.0
            k_val = (2/3) * k21[-1] + (1/3) * val
            d_val = (2/3) * d21[-1] + (1/3) * k_val
            k21.append(k_val)
            d21.append(d_val)
        df["kdj21_k"] = [round(x, 2) for x in k21]
        df["kdj21_d"] = [round(x, 2) for x in d21]
        df["kdj21_j"] = [round(3 * kv - 2 * dv, 2) for kv, dv in zip(k21, d21)]

        # 4. RSI (6, 12, 24) - Wilder's Smoothing (Standard in TongDaXin / TongHuaShun / TradingView)
        delta = df["close"].diff()
        gain = delta.where(delta > 0, 0.0)
        loss = -delta.where(delta < 0, 0.0)
        for period in [6, 12, 24]:
            avg_gain = gain.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
            avg_loss = loss.ewm(alpha=1/period, min_periods=period, adjust=False).mean()
            rs = avg_gain / (avg_loss + 1e-8)
            df[f"rsi{period}"] = (100 - (100 / (1 + rs))).round(2)

        # 5. BOLL (20, 2)
        boll_mid = df["close"].rolling(window=20).mean()
        boll_std = df["close"].rolling(window=20).std()
        df["boll_mid"] = boll_mid.round(2)
        df["boll_up"] = (boll_mid + 2 * boll_std).round(2)
        df["boll_down"] = (boll_mid - 2 * boll_std).round(2)

        # 6. Volume MA & Volume Ratio (vol_ratio = Vol / Vol_MA5)
        df["vol_ma5"] = df["volume"].rolling(window=5).mean().round(0)
        df["vol_ma10"] = df["volume"].rolling(window=10).mean().round(0)
        df["vol_ma20"] = df["volume"].rolling(window=20).mean().round(0)
        df["vol_ratio"] = (df["volume"] / (df["vol_ma5"] + 1e-8)).round(2)

        # 7. True Range & ATR(14) + Momentum Returns (for RPS & Volatility-Adjusted Stops)
        prev_c = df["close"].shift(1)
        tr = pd.concat([
            (df["high"] - df["low"]).abs(),
            (df["high"] - prev_c).abs(),
            (df["low"] - prev_c).abs(),
        ], axis=1).max(axis=1)
        df["atr14"] = tr.rolling(window=14, min_periods=5).mean().round(3)
        df["atr_pct"] = (df["atr14"] / (df["close"] + 1e-8) * 100.0).round(2)
        df["ret_20"] = (df["close"].pct_change(20) * 100.0).round(2)
        df["ret_60"] = (df["close"].pct_change(60) * 100.0).round(2)
        df["ret_120"] = (df["close"].pct_change(120) * 100.0).round(2)
        return df

    @classmethod
    def compute_advanced_quant_metrics(cls, df: pd.DataFrame) -> Dict[str, Any]:
        """
        Compute deterministic quantitative factors from a daily OHLCV DataFrame:
        - atr14, atr_pct: 14-day Average True Range & % of close
        - ret_20, ret_60, ret_120: N-day cumulative returns (%)
        - trend_r2_60, ma20_slope_10: 60-day log-price linear regression R^2 & MA20 slope (%)
        - vcp_ratio, vol_contraction: Volatility & volume contraction ratios (10d/40d amp, 5d/20d vol)
        - vol_60_ann, max_dd_20: 60-day annualized volatility (%) & 20-day max drawdown (%)
        - dist_to_high_1y_pct: Distance below 1-year high (%)
        """
        if df is None or df.empty or len(df) < 10:
            return {}

        closes = df["close"].astype(float).values
        highs = df["high"].astype(float).values
        lows = df["low"].astype(float).values
        vols = df["volume"].astype(float).values
        n = len(closes)
        last_c = float(closes[-1]) if closes[-1] > 0 else 1.0

        # ATR14
        if "atr14" in df.columns and pd.notna(df["atr14"].iloc[-1]):
            atr14 = round(float(df["atr14"].iloc[-1]), 3)
        else:
            prev_c = np.roll(closes, 1)
            prev_c[0] = closes[0]
            tr_arr = np.maximum.reduce([
                np.abs(highs - lows),
                np.abs(highs - prev_c),
                np.abs(lows - prev_c),
            ])
            atr14 = round(float(np.mean(tr_arr[-14:])), 3)
        atr_pct = round((atr14 / last_c) * 100.0, 2) if last_c > 0 else 0.0

        # N-day returns
        def _ret(lookback: int) -> Optional[float]:
            if n > lookback and closes[-1 - lookback] > 0:
                return round(((last_c - float(closes[-1 - lookback])) / float(closes[-1 - lookback])) * 100.0, 2)
            return None

        ret_20 = _ret(20)
        ret_60 = _ret(60)
        ret_120 = _ret(120)

        # 60-day log-price linear regression R^2 & direction
        trend_r2_60 = 0.0
        trend_slope_60_ann = 0.0
        w_len = min(60, n)
        if w_len >= 20:
            y_win = np.log(np.maximum(closes[-w_len:], 1e-6))
            x_win = np.arange(w_len, dtype=float)
            x_mean = x_win.mean()
            y_mean = y_win.mean()
            denom = float(np.sum((x_win - x_mean) ** 2))
            if denom > 1e-12:
                slope = float(np.sum((x_win - x_mean) * (y_win - y_mean)) / denom)
                y_pred = y_mean + slope * (x_win - x_mean)
                ss_tot = float(np.sum((y_win - y_mean) ** 2))
                ss_res = float(np.sum((y_win - y_pred) ** 2))
                r2_raw = max(0.0, 1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else 0.0
                trend_r2_60 = round(r2_raw if slope > 0 else -r2_raw, 3)
                trend_slope_60_ann = round((np.exp(slope * 244) - 1.0) * 100.0, 2)

        # MA20 10-day slope (%)
        ma20_slope_10 = 0.0
        if "ma20" in df.columns and n >= 30:
            m_now = df["ma20"].iloc[-1]
            m_prev = df["ma20"].iloc[-11]
            if pd.notna(m_now) and pd.notna(m_prev) and float(m_prev) > 0:
                ma20_slope_10 = round(((float(m_now) - float(m_prev)) / float(m_prev)) * 100.0, 2)

        # VCP Contraction Ratio: prior 10-day avg amplitude / prior 40-day avg amplitude (excluding today's breakout bar)
        amp_arr = (highs - lows) / np.maximum(closes, 1e-6)
        vcp_ratio = 1.0
        if n >= 42:
            amp_short = float(np.mean(amp_arr[-11:-1]))
            amp_long = float(np.mean(amp_arr[-41:-1]))
            if amp_long > 1e-6:
                vcp_ratio = round(amp_short / amp_long, 3)
        elif n >= 20:
            amp_short = float(np.mean(amp_arr[-6:-1]))
            amp_long = float(np.mean(amp_arr[-20:-1]))
            if amp_long > 1e-6:
                vcp_ratio = round(amp_short / amp_long, 3)

        # Volume contraction before breakout (prior 5d avg vol / prior 20d avg vol)
        vol_contraction = 1.0
        if n >= 22:
            v_short = float(np.mean(vols[-6:-1]))
            v_long = float(np.mean(vols[-21:-1]))
            if v_long > 1e-6:
                vol_contraction = round(v_short / v_long, 3)

        # 60-day annualized volatility (%)
        vol_60_ann = 0.0
        if n >= 20:
            w_ret = np.diff(closes[-min(61, n):]) / np.maximum(closes[-min(61, n):-1], 1e-6)
            if len(w_ret) >= 10:
                vol_60_ann = round(float(np.std(w_ret, ddof=1) * np.sqrt(244) * 100.0), 2)

        # 20-day max drawdown (%)
        max_dd_20 = 0.0
        w20 = closes[-min(20, n):]
        if len(w20) >= 5:
            running_max = np.maximum.accumulate(w20)
            dd_arr = (w20 - running_max) / np.maximum(running_max, 1e-6)
            max_dd_20 = round(abs(float(np.min(dd_arr))) * 100.0, 2)

        # Distance below 1-year high (%)
        high_1y = float(np.max(highs[-min(250, n):]))
        dist_to_high_1y_pct = round(max(0.0, (high_1y - last_c) / high_1y * 100.0), 2) if high_1y > 0 else 0.0

        return {
            "atr14": atr14,
            "atr_pct": atr_pct,
            "ret_20": ret_20,
            "ret_60": ret_60,
            "ret_120": ret_120,
            "trend_r2_60": trend_r2_60,
            "trend_slope_60_ann": trend_slope_60_ann,
            "ma20_slope_10": ma20_slope_10,
            "vcp_ratio": vcp_ratio,
            "vol_contraction": vol_contraction,
            "vol_60_ann": vol_60_ann,
            "max_dd_20": max_dd_20,
            "dist_to_high_1y_pct": dist_to_high_1y_pct,
        }

        return df

    @classmethod
    def _prepare_stock_kline_records(cls, symbol: str, days: int = 365) -> Dict[str, Any]:
        """Fetch remote K-line data, compute indicators, and prepare StockKline ORM instances without DB session."""
        symbol = cls.format_symbol(symbol)
        stk_name = cls.get_stock_name(symbol)
        try:
            df = cls._fetch_remote_kline(symbol, days=days)
            if df.empty or getattr(df, "attrs", {}).get("is_mock", False):
                return {
                    "symbol": symbol,
                    "name": stk_name,
                    "synced_count": 0,
                    "status": "mock_skipped" if not df.empty else "error",
                    "message": "离线模拟K线跳过落库" if not df.empty else "无法获取远程K线数据",
                    "records": []
                }

            records_to_insert = []
            for _, row in df.iterrows():
                kline_obj = StockKline(
                    symbol=symbol,
                    date=str(row["date"]),
                    open=float(row.get("open", 0.0)),
                    close=float(row.get("close", 0.0)),
                    high=float(row.get("high", 0.0)),
                    low=float(row.get("low", 0.0)),
                    volume=int(row.get("volume", 0)),
                    amount=float(row.get("amount", 0.0)),
                    pct_chg=float(row.get("pct_chg", 0.0)),
                    turnover=float(row.get("turnover", 0.0)),
                    ma5=float(row["ma5"]) if pd.notna(row.get("ma5")) else None,
                    ma10=float(row["ma10"]) if pd.notna(row.get("ma10")) else None,
                    ma20=float(row["ma20"]) if pd.notna(row.get("ma20")) else None,
                    ma60=float(row["ma60"]) if pd.notna(row.get("ma60")) else None,
                    ma120=float(row["ma120"]) if pd.notna(row.get("ma120")) else None,
                    ma250=float(row["ma250"]) if pd.notna(row.get("ma250")) else None,
                    macd_dif=float(row["macd_dif"]) if pd.notna(row.get("macd_dif")) else None,
                    macd_dea=float(row["macd_dea"]) if pd.notna(row.get("macd_dea")) else None,
                    macd_hist=float(row["macd_hist"]) if pd.notna(row.get("macd_hist")) else None,
                    kdj_k=float(row["kdj_k"]) if pd.notna(row.get("kdj_k")) else None,
                    kdj_d=float(row["kdj_d"]) if pd.notna(row.get("kdj_d")) else None,
                    kdj_j=float(row["kdj_j"]) if pd.notna(row.get("kdj_j")) else None,
                    rsi6=float(row["rsi6"]) if pd.notna(row.get("rsi6")) else None,
                    rsi12=float(row["rsi12"]) if pd.notna(row.get("rsi12")) else None,
                    rsi24=float(row["rsi24"]) if pd.notna(row.get("rsi24")) else None,
                    boll_up=float(row["boll_up"]) if pd.notna(row.get("boll_up")) else None,
                    boll_mid=float(row["boll_mid"]) if pd.notna(row.get("boll_mid")) else None,
                    boll_down=float(row["boll_down"]) if pd.notna(row.get("boll_down")) else None,
                    vol_ratio=float(row["vol_ratio"]) if pd.notna(row.get("vol_ratio")) else None,
                    created_at=bj_now()
                )
                records_to_insert.append(kline_obj)

            return {
                "symbol": symbol,
                "name": stk_name,
                "synced_count": len(records_to_insert),
                "date_range": f"{df.iloc[0]['date']} ~ {df.iloc[-1]['date']}",
                "status": "success",
                "records": records_to_insert
            }
        except Exception as e:
            logger.error(f"Error preparing klines for {symbol}: {e}")
            return {
                "symbol": symbol,
                "name": stk_name,
                "synced_count": 0,
                "status": "error",
                "message": str(e),
                "records": []
            }

    @classmethod
    def sync_stock_klines_to_db(cls, db: Session, symbol: str, days: int = 365) -> Dict[str, Any]:
        """
        Pull 1-year forward-split K-lines and technical indicators into SQLite 'stock_klines' table.
        Performs upsert to guarantee persistence and eliminate redundant API calls.
        """
        prep = cls._prepare_stock_kline_records(symbol, days=days)
        if prep["status"] != "success":
            prep.pop("records", None)
            return prep

        records = prep.pop("records", [])
        symbol = prep["symbol"]
        try:
            db.query(StockKline).filter(StockKline.symbol == symbol).delete()
            db.bulk_save_objects(records)
            db.commit()
            return prep
        except Exception as e:
            db.rollback()
            logger.error(f"Error saving klines for {symbol}: {e}")
            return {
                "symbol": symbol,
                "name": prep.get("name"),
                "synced_count": 0,
                "status": "error",
                "message": str(e)
            }

    @classmethod
    def sync_all_watchlists_klines(cls, db: Session, days: int = 365, max_workers: int = 6) -> Dict[str, Any]:
        """Batch sync 1-year historical K-lines for all watchlists & positions into SQLite database concurrently"""
        t0 = time.time()
        watchlists = db.query(Watchlist).all()
        positions = db.query(Position).filter(Position.current_volume > 0).all()
        
        all_symbols = sorted(list(set([w.symbol for w in watchlists] + [p.symbol for p in positions])))
        if not all_symbols:
            return {"total": 0, "synced": 0, "elapsed_seconds": 0.0, "details": []}

        actual_workers = min(max_workers, max(1, len(all_symbols)))
        logger.info(f"Starting concurrent K-line sync for {len(all_symbols)} symbols with {actual_workers} workers...")

        # 1. Concurrent fetching and indicator calculation (no SQLite operations inside threads)
        fetched_results = []
        with ThreadPoolExecutor(max_workers=actual_workers) as executor:
            future_to_sym = {executor.submit(cls._prepare_stock_kline_records, sym, days): sym for sym in all_symbols}
            for future in as_completed(future_to_sym):
                try:
                    res = future.result()
                    fetched_results.append(res)
                except Exception as exc:
                    sym = future_to_sym[future]
                    logger.error(f"Worker generated an exception for {sym}: {exc}")
                    fetched_results.append({
                        "symbol": sym,
                        "name": cls.get_stock_name(sym),
                        "synced_count": 0,
                        "status": "error",
                        "message": str(exc),
                        "records": []
                    })

        # 2. Sequential atomic database persistence in main thread (prevents SQLite locking conflicts)
        success_symbols = []
        all_records_to_insert = []
        details = []

        for item in fetched_results:
            records = item.pop("records", [])
            if item.get("status") == "success" and records:
                success_symbols.append(item["symbol"])
                all_records_to_insert.extend(records)
            details.append(item)

        if success_symbols and all_records_to_insert:
            try:
                # Safe batch deletion in chunks to avoid SQLite variable limits
                for i in range(0, len(success_symbols), 500):
                    chunk = success_symbols[i:i + 500]
                    db.query(StockKline).filter(StockKline.symbol.in_(chunk)).delete(synchronize_session=False)
                
                db.bulk_save_objects(all_records_to_insert)
                db.commit()
                logger.info(f"Successfully saved {len(all_records_to_insert)} klines for {len(success_symbols)} symbols.")
            except Exception as e:
                db.rollback()
                logger.error(f"Error bulk saving klines to SQLite: {e}")
                for d in details:
                    if d.get("symbol") in success_symbols:
                        d["status"] = "error"
                        d["message"] = f"DB write error: {e}"
                        d["synced_count"] = 0

        successful_count = sum(1 for d in details if d.get("status") == "success")
        elapsed = round(time.time() - t0, 2)
        logger.info(f"Concurrent K-line sync finished: {successful_count}/{len(all_symbols)} succeeded in {elapsed}s.")

        return {
            "total": len(all_symbols),
            "synced": successful_count,
            "elapsed_seconds": elapsed,
            "details": details
        }

    @classmethod
    def resample_klines_to_period(cls, df: pd.DataFrame, period: str = "week") -> pd.DataFrame:
        """
        Resample daily K-line DataFrame into Weekly ('week' / 'W') or Monthly ('month' / 'M') DataFrame.
        Re-computes MA5, MA10, MA20, MACD, and KDJ on the resampled timeframe.
        """
        if df.empty or len(df) < 2:
            return df

        try:
            df_copy = df.copy()
            df_copy["date_dt"] = pd.to_datetime(df_copy["date"])
            df_copy = df_copy.sort_values("date_dt").set_index("date_dt")

            norm_period = period.lower().strip()
            if norm_period in ["week", "w", "weekly"]:
                freq_rule = "W-FRI"
            elif norm_period in ["month", "m", "monthly"]:
                try:
                    pd.Series(index=pd.date_range("2024-01-01", periods=2)).resample("ME").mean()
                    freq_rule = "ME"
                except Exception:
                    freq_rule = "M"
            else:
                return df

            resampled = df_copy.resample(freq_rule).agg({
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
                "amount": "sum"
            }).dropna(subset=["close"]).reset_index()

            if resampled.empty:
                return pd.DataFrame()

            max_daily_date = str(df["date"].max()) if "date" in df.columns else ""
            resampled["date"] = resampled["date_dt"].dt.strftime("%Y-%m-%d")
            # Ensure resampled weekly/monthly dates never exceed the actual latest daily trade date
            if max_daily_date:
                resampled.loc[resampled["date"] > max_daily_date, "date"] = max_daily_date
            resampled.drop(columns=["date_dt"], inplace=True)

            symbol = df["symbol"].iloc[0] if "symbol" in df.columns else ""
            resampled["symbol"] = symbol

            resampled["pct_chg"] = resampled["close"].pct_change().fillna(0.0).mul(100).round(2)
            resampled["turnover"] = 0.0

            # Calculate full technical indicators on this resampled timeframe
            resampled = cls._calculate_indicators(resampled)
            return resampled
        except Exception as e:
            logger.error(f"Error resampling kline to {period}: {e}")
            return df

    @classmethod
    def get_stock_kline(
        cls,
        symbol: str,
        days: int = 60,
        db: Optional[Session] = None,
        period: str = "day",
        preloaded_quote: Optional[Dict[str, Any]] = None,
        allow_mock: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch stock/ETF K-line with multi-timeframe support ('day', 'week', 'month').
        Local Database First: checks SQLite 'stock_klines' table; if missing or stale,
        fetches remote data, writes to database, and returns calculated indicators.
        """
        symbol = cls.format_symbol(symbol)
        period_norm = (period or "day").lower().strip()
        
        # 1. Try local database if Session provided, or auto-create short-lived SessionLocal
        df_daily = pd.DataFrame()
        expected_trade_date = cls.get_latest_trading_date()
        if db is not None:
            try:
                db_records = db.query(StockKline).filter(
                    StockKline.symbol == symbol
                ).order_by(StockKline.date.asc()).all()

                if len(db_records) >= 20:
                    now = bj_now()
                    today_str = now.strftime("%Y-%m-%d")
                    is_today_open = cls.is_trading_day(now.date())
                    # Before 15:10 on an open trading day, yesterday's settled bar + in-memory live overlay is completely fresh!
                    in_intraday_window = is_today_open and (now.hour < 15 or (now.hour == 15 and now.minute < 10))
                    prev_trade_date = cls.get_previous_trading_date(now.date())
                    min_required_date = prev_trade_date if in_intraday_window else expected_trade_date

                    latest_record_date = db_records[-1].date
                    is_etf_sym = symbol.startswith(("51", "159", "56", "58", "15", "16"))
                    has_real_turnover = is_etf_sym or any((r.turnover or 0.0) > 0.0 for r in db_records[-5:])

                    # Split/ex-dividend check: ONLY compare prices representing the SAME settled session!
                    # Never invalidate DB klines just because today's intraday price moved >3% from yesterday's close!
                    quote = preloaded_quote if preloaded_quote is not None else cls.get_realtime_quote(symbol)
                    q_price = float(quote.get("current_price") or 0.0)
                    q_prev_close = float(quote.get("prev_close") or 0.0)
                    db_last_close = float(db_records[-1].close or 0.0)
                    price_divergent = False

                    if not in_intraday_window and latest_record_date == expected_trade_date:
                        if q_price > 0 and db_last_close > 0 and abs(db_last_close - q_price) / q_price > 0.025:
                            price_divergent = True
                    elif in_intraday_window and q_prev_close > 0:
                        if latest_record_date == prev_trade_date and db_last_close > 0:
                            if abs(db_last_close - q_prev_close) / q_prev_close > 0.025:
                                price_divergent = True
                        elif latest_record_date == today_str and len(db_records) >= 2:
                            db_prev_close = float(db_records[-2].close or 0.0)
                            if db_prev_close > 0 and abs(db_prev_close - q_prev_close) / q_prev_close > 0.025:
                                price_divergent = True

                    if price_divergent:
                        logger.warning(
                            f"Forward-split/dividend adjustment detected for {symbol} "
                            f"(DB latest={latest_record_date}:{db_last_close}, quote={q_price}, prev_close={q_prev_close}). Refreshing K-lines."
                        )

                    has_enough_history = (days <= 380) or (len(db_records) >= min(days - 40, 720))
                    if latest_record_date >= min_required_date and has_real_turnover and not price_divergent and has_enough_history:
                        records = []
                        for r in db_records:
                            records.append({
                                "date": r.date, "symbol": r.symbol, "open": r.open, "close": r.close,
                                "high": r.high, "low": r.low, "volume": r.volume, "amount": r.amount,
                                "pct_chg": r.pct_chg, "turnover": r.turnover, "ma5": r.ma5, "ma10": r.ma10,
                                "ma20": r.ma20, "ma60": r.ma60, "ma120": r.ma120, "ma250": r.ma250,
                                "macd_dif": r.macd_dif, "macd_dea": r.macd_dea, "macd_hist": r.macd_hist,
                                "kdj_k": r.kdj_k, "kdj_d": r.kdj_d, "kdj_j": r.kdj_j,
                                "rsi6": r.rsi6, "rsi12": r.rsi12, "rsi24": r.rsi24,
                                "boll_up": r.boll_up, "boll_mid": r.boll_mid, "boll_down": r.boll_down,
                                "vol_ratio": r.vol_ratio
                            })

                        # Dynamic in-memory live bar synthesis/update during trading day (0 DB writes, 0 remote K-line fetches!)
                        if q_price > 0 and is_today_open and (now.hour > 9 or (now.hour == 9 and now.minute >= 25)):
                            q_pct = float(quote.get("pct_chg_num") or 0.0)
                            q_vol = int(quote.get("volume") or 0)
                            q_amt = float(quote.get("amount_wan") or 0.0) * 10000.0
                            q_open = float(quote.get("open_price") or 0.0)
                            q_high = float(quote.get("high_price") or 0.0)
                            q_low = float(quote.get("low_price") or 0.0)
                            q_turn = float(quote.get("turnover_rate") or 0.0)
                            ref_open = q_open if q_open > 0 else (q_prev_close if q_prev_close > 0 else q_price)
                            ref_high = max(ref_open, q_price, q_high) if q_high > 0 else max(ref_open, q_price)
                            ref_low = min(ref_open, q_price, q_low) if q_low > 0 else min(ref_open, q_price)
                            if records[-1]["date"] < today_str:
                                records.append({
                                    "date": today_str,
                                    "symbol": symbol,
                                    "open": ref_open,
                                    "close": q_price,
                                    "high": ref_high,
                                    "low": ref_low,
                                    "volume": q_vol,
                                    "amount": q_amt,
                                    "pct_chg": q_pct,
                                    "turnover": q_turn,
                                })
                            elif records[-1]["date"] == today_str:
                                if q_open > 0:
                                    records[-1]["open"] = q_open
                                records[-1]["close"] = q_price
                                records[-1]["high"] = max(float(records[-1]["high"] or q_price), ref_high)
                                records[-1]["low"] = min(float(records[-1]["low"] or q_price), ref_low)
                                records[-1]["pct_chg"] = q_pct
                                if q_turn > 0:
                                    records[-1]["turnover"] = q_turn
                                if q_vol > 0:
                                    records[-1]["volume"] = max(int(records[-1]["volume"] or 0), q_vol)
                                if q_amt > 0:
                                    records[-1]["amount"] = max(float(records[-1]["amount"] or 0.0), q_amt)

                        df_daily = pd.DataFrame(records)
                        df_daily = cls._calculate_indicators(df_daily)
                    else:
                        logger.info(
                            f"Local K-lines for {symbol} need sync "
                            f"(latest: {latest_record_date}, required: {min_required_date}, divergent: {price_divergent}). Fetching remote..."
                        )
            except Exception as e:
                logger.warning(f"Failed to read kline from DB for {symbol}: {e}")
        else:
            try:
                with SessionLocal() as session:
                    return cls.get_stock_kline(
                        symbol,
                        days=days,
                        db=session,
                        period=period,
                        preloaded_quote=preloaded_quote,
                        allow_mock=allow_mock,
                    )
            except Exception:
                pass

        # 2. Fetch remote and sync to DB if local DB is empty or stale
        if df_daily.empty:
            df_remote = cls._fetch_remote_kline(symbol, days=max(days, 365), allow_mock=allow_mock)
            is_mock_remote = getattr(df_remote, "attrs", {}).get("is_mock", False)

            # CRITICAL: If remote fetch failed or returned synthetic mock data, BUT local DB has real records,
            # NEVER discard real DB records in favor of synthetic mock numbers!
            if (df_remote.empty or is_mock_remote) and 'db_records' in locals() and len(db_records) >= 20:
                logger.info(f"Remote fetch unavailable or mock for {symbol}; preserving {len(db_records)} authentic DB records.")
                records = []
                for r in db_records:
                    records.append({
                        "date": r.date, "symbol": r.symbol, "open": r.open, "close": r.close,
                        "high": r.high, "low": r.low, "volume": r.volume, "amount": r.amount,
                        "pct_chg": r.pct_chg, "turnover": r.turnover, "ma5": r.ma5, "ma10": r.ma10,
                        "ma20": r.ma20, "ma60": r.ma60, "ma120": r.ma120, "ma250": r.ma250,
                        "macd_dif": r.macd_dif, "macd_dea": r.macd_dea, "macd_hist": r.macd_hist,
                        "kdj_k": r.kdj_k, "kdj_d": r.kdj_d, "kdj_j": r.kdj_j,
                        "rsi6": r.rsi6, "rsi12": r.rsi12, "rsi24": r.rsi24,
                        "boll_up": r.boll_up, "boll_mid": r.boll_mid, "boll_down": r.boll_down,
                        "vol_ratio": r.vol_ratio
                    })
                df_daily = pd.DataFrame(records)
                df_daily = cls._calculate_indicators(df_daily)
            else:
                df_daily = df_remote
                if db is not None and not df_daily.empty and not is_mock_remote:
                    cls.sync_stock_klines_to_db(db, symbol, days=365)

        if df_daily.empty:
            return pd.DataFrame()

        # Multi-timeframe dispatch
        if period_norm in ["week", "w", "weekly"]:
            resampled = cls.resample_klines_to_period(df_daily, period="week")
            return resampled.tail(min(len(resampled), days)).reset_index(drop=True).replace({np.nan: None})
        elif period_norm in ["month", "m", "monthly"]:
            resampled = cls.resample_klines_to_period(df_daily, period="month")
            return resampled.tail(min(len(resampled), days)).reset_index(drop=True).replace({np.nan: None})

        return df_daily.tail(days).reset_index(drop=True).replace({np.nan: None})

    @classmethod
    def get_stock_indicators_summary(
        cls,
        symbol: str,
        name: str = "",
        db: Optional[Session] = None,
        preloaded_quote: Optional[Dict[str, Any]] = None,
        preloaded_fund: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Generate deep quantitative & fundamental indicator summary for LLM analysis.
        Includes:
        1. Real-time full quote (OHLC, turnover_rate, PE_TTM/PE_dynamic, PB, market cap, limit prices)
        2. Fundamental & flow enrichment (ROE, main net inflow, industry, valuation risk tag)
        3. Annual macro context (1-year price percentile, MA120/MA250 annual line status, 1-year high/low)
        4. Oscillators & Momentum (MACD, KDJ, RSI6/12/24, BOLL upper/mid/lower)
        5. Volume MA & Volume Ratio (vol_ratio)
        6. Recent 10-day K-line sequence & quantitative morphology pattern synthesis
        """
        symbol = cls.format_symbol(symbol)
        quote = preloaded_quote if preloaded_quote is not None else cls.get_realtime_quote(symbol)
        # Fetch 365 days to ensure annual MA250 and 1-year high/low percentiles are exact (strictly real data)
        df = cls.get_stock_kline(symbol, days=365, db=db, preloaded_quote=quote, allow_mock=False)
        
        if df.empty or getattr(df, "attrs", {}).get("is_mock", False):
            return {
                "symbol": symbol,
                "name": name or cls.get_stock_name(symbol),
                "error": "No authentic market data available",
                "data_unavailable": True,
            }

        latest = df.iloc[-1]
        prev = df.iloc[-2] if len(df) > 1 else latest

        now = bj_now()
        is_trading_time = (now.weekday() < 5) and (
            (now.hour == 9 and now.minute >= 30) or (10 <= now.hour <= 14) or (now.hour == 15 and now.minute <= 5)
        )
        if not is_trading_time and len(df) > 0:
            # Post-market or Weekend: latest bar close & pct_chg are the definitive final trading figures
            real_price = round(float(latest["close"]), 2)
            pct_num = float(latest.get("pct_chg", 0.0))
            real_pct_chg = f"{pct_num:+.2f}%"
        else:
            real_price = quote["current_price"] if quote["current_price"] > 0 else round(float(latest["close"]), 2)
            real_pct_chg = quote["pct_chg"] if quote["current_price"] > 0 else f"{round(float(latest.get('pct_chg', 0)), 2)}%"
        real_name = quote["name"] if (quote.get("name") and not quote["name"].startswith("股票")) else (name or cls.get_stock_name(symbol))

        # 1-Year Range & Price Percentile
        high_1y = round(float(df["high"].max()), 2)
        low_1y = round(float(df["low"].min()), 2)
        price_range = high_1y - low_1y
        price_percentile_1y = round(((real_price - low_1y) / (price_range + 1e-8)) * 100, 1) if price_range > 0 else 50.0

        # Moving Averages (Short, Mid, Annual)
        ma5 = round(float(latest.get("ma5") or real_price), 2)
        ma10 = round(float(latest.get("ma10") or real_price), 2)
        ma20 = round(float(latest.get("ma20") or real_price), 2)
        ma60 = round(float(latest.get("ma60") or real_price), 2)
        ma120 = round(float(latest.get("ma120") or real_price), 2) if latest.get("ma120") else None
        ma250 = round(float(latest.get("ma250") or real_price), 2) if latest.get("ma250") else None

        # MA trend judgment
        if ma5 > ma10 > ma20:
            if real_price < ma5:
                ma_trend = "多头排列良性回踩 (上升趋势中短期分歧)"
            else:
                ma_trend = "多头排列 (强势拉升)"
        elif real_price >= ma20:
            if ma5 >= ma10:
                ma_trend = "突破站稳20日生命线 (多头修复转强)"
            else:
                ma_trend = "站上20日生命线企稳震荡"
        elif ma5 < ma10 < ma20 and real_price < ma20:
            ma_trend = "空头排列 (处于20日线下弱势寻底)"
        else:
            ma_trend = "均线交织震荡整理"
        annual_line_status = "位于年线(MA250)上方，牛市多头格局" if (ma250 and real_price >= ma250) else ("跌破年线(MA250)，防范大级别熊市下行" if ma250 else "上市不足一年")

        # MACD Status
        macd_hist = round(float(latest.get("macd_hist") or 0.0), 3)
        prev_macd_hist = round(float(prev.get("macd_hist") or 0.0), 3)
        macd_dif = round(float(latest.get("macd_dif") or 0.0), 3)
        macd_dea = round(float(latest.get("macd_dea") or 0.0), 3)
        above_zero = (macd_dif > 0 and macd_dea > 0)
        below_zero = (macd_dif < 0 and macd_dea < 0)

        if macd_hist > 0 and prev_macd_hist <= 0:
            if above_zero:
                macd_status = f"MACD零轴上方强势二次金叉 (DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，多头加速启动"
            elif below_zero:
                macd_status = f"MACD处于零轴下方弱势金叉 (DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，超跌反弹修复(未站上零轴)"
            else:
                macd_status = f"MACD零轴附近金叉 (DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，尝试突破多空分水岭"
        elif macd_hist < 0 and prev_macd_hist >= 0:
            if above_zero:
                macd_status = f"MACD零轴上方死叉成型 (DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，阶段性冲高受阻"
            else:
                macd_status = f"MACD零轴下方死叉成型 (DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，空头二次破位"
        elif macd_hist > 0 and macd_hist > prev_macd_hist:
            if above_zero:
                macd_status = f"MACD双线稳居零轴上方(DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，红柱持续放大，多头加速"
            elif below_zero:
                macd_status = f"MACD双线仍在零轴下方(DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，红柱持续放大，低位超跌反弹"
            else:
                macd_status = f"MACD正穿越零轴(DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，红柱放大转强"
        elif macd_hist > 0 and macd_hist <= prev_macd_hist:
            if above_zero:
                macd_status = f"MACD处于零轴上方多头区(DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，但红柱收敛，短线动能分歧"
            else:
                macd_status = f"MACD处于零轴下方(DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，反弹红柱动能收敛"
        elif macd_hist < 0 and macd_hist < prev_macd_hist:
            if below_zero:
                macd_status = f"MACD零轴下方双线空头(DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，绿柱扩散下行"
            else:
                macd_status = f"MACD零轴上方回踩洗盘(DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，绿柱扩张"
        else:
            if below_zero:
                macd_status = f"MACD零轴下方绿柱收缩(DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，低位筑底企稳迹象"
            else:
                macd_status = f"MACD零轴上方绿柱收缩(DIF:{macd_dif:+.2f}, DEA:{macd_dea:+.2f})，强势回调洗盘接近尾声"

        # KDJ Status
        kdj_k = round(float(latest.get("kdj_k") or 50.0), 2)
        kdj_d = round(float(latest.get("kdj_d") or 50.0), 2)
        kdj_j = round(float(latest.get("kdj_j") or 50.0), 2)
        if kdj_j < 15:
            kdj_status = "KDJ极度超跌超卖区 (随时引发探底反弹)"
        elif kdj_j > 85:
            kdj_status = "KDJ严重超买钝化区 (严禁追高，警惕冲高回落)"
        elif kdj_k > kdj_d and float(prev.get("kdj_k", 50)) <= float(prev.get("kdj_d", 50)):
            kdj_status = "KDJ低位金叉成型"
        else:
            kdj_status = "KDJ中位常态运行"

        # Mid-Term Swing KDJ (21, 3, 3) Status & User Setup
        kdj21_k = round(float(latest.get("kdj21_k") or 50.0), 2)
        kdj21_d = round(float(latest.get("kdj21_d") or 50.0), 2)
        kdj21_j = round(float(latest.get("kdj21_j") or 50.0), 2)
        prev_kdj21_k = float(prev.get("kdj21_k", 50.0))
        prev_kdj21_d = float(prev.get("kdj21_d", 50.0))

        # Check KDJ(21) Golden Cross in low region (<50 or <=52)
        kdj21_cross_below_50 = bool(
            (kdj21_k >= kdj21_d) and 
            (kdj21_k <= 55.0 or kdj21_d <= 50.0) and
            (prev_kdj21_k <= prev_kdj21_d or (kdj21_k - kdj21_d <= 8.0))
        )

        # RSI Status
        rsi6 = round(float(latest.get("rsi6") or 50.0), 2)
        rsi12 = round(float(latest.get("rsi12") or 50.0), 2)
        rsi24 = round(float(latest.get("rsi24") or 50.0), 2)
        if rsi6 > 80:
            rsi_status = "RSI超买区 (逼近短期天花板)"
        elif rsi6 < 20:
            rsi_status = "RSI超跌区 (极具博反弹赔率)"
        elif rsi6 > 55:
            rsi_status = "RSI位于强势多头区间 (买盘活跃)"
        else:
            rsi_status = "RSI弱势整理中"

        # BOLL Status
        boll_up = round(float(latest.get("boll_up") or real_price * 1.1), 2)
        boll_mid = round(float(latest.get("boll_mid") or real_price), 2)
        boll_down = round(float(latest.get("boll_down") or real_price * 0.9), 2)
        if real_price >= boll_up:
            boll_status = "强势触碰/突破布林带上轨 (超强攻或加速赶顶)"
        elif real_price <= boll_down:
            boll_status = "跌破布林带下轨 (严重超跌，关注中轨回抽)"
        elif real_price > boll_mid:
            boll_status = "运行于布林带中轨上方 (多头防守中轨)"
        else:
            boll_status = "运行于布林带中轨下方 (受中轨反压)"

        # Volume & Volume Ratio
        vol_ratio = round(float(latest.get("vol_ratio") or 1.0), 2)
        if vol_ratio >= 1.8:
            vol_status = f"显著放量突破 (量比 {vol_ratio}x 5日均量，主力介入)"
        elif vol_ratio >= 1.2:
            vol_status = f"温和放量 (量比 {vol_ratio}x)"
        elif vol_ratio <= 0.65:
            vol_status = f"缩量洗盘/回踩 (量比仅 {vol_ratio}x，抛压衰竭)"
        else:
            vol_status = f"平量运行 (量比 {vol_ratio}x)"

        # Extract Recent 10-Day K-Line Detailed Sequence
        recent_10_df = df.tail(10)
        recent_klines = []
        for _, row in recent_10_df.iterrows():
            c_p = float(row["close"])
            o_p = float(row["open"])
            h_p = float(row["high"])
            l_p = float(row["low"])
            p_chg = float(row.get("pct_chg", 0.0))
            v_rat = float(row.get("vol_ratio", 1.0))
            
            # Entity morphology description
            entity_pct = abs(c_p - o_p) / (o_p + 1e-8) * 100
            if p_chg > 4.5:
                candle_type = "大阳线突破"
            elif p_chg > 1.5:
                candle_type = "中阳线上攻"
            elif p_chg < -4.5:
                candle_type = "大阴线杀跌"
            elif p_chg < -1.5:
                candle_type = "中阴线回调"
            elif (h_p - max(o_p, c_p)) > 2 * (abs(c_p - o_p) + 1e-4):
                candle_type = "冲高长上影线 (压力显现)"
            elif (min(o_p, c_p) - l_p) > 2 * (abs(c_p - o_p) + 1e-4):
                candle_type = "探底长下影线 (支撑强劲)"
            else:
                candle_type = "窄幅小阳小阴/十字星"

            recent_klines.append({
                "date": str(row["date"]),
                "open": round(o_p, 2),
                "close": round(c_p, 2),
                "high": round(h_p, 2),
                "low": round(l_p, 2),
                "pct_chg": f"{p_chg:+.2f}%",
                "vol_ratio": f"{v_rat:.2f}x",
                "candle_pattern": candle_type
            })

        # Pattern Synthesis
        up_count = sum(1 for k in recent_klines[-3:] if "+" in k["pct_chg"])
        pattern_synthesis = []
        if up_count == 3:
            pattern_synthesis.append("近3日连续收阳 (多头接力形态)")
        elif up_count == 0:
            pattern_synthesis.append("近3日连续收阴 (空头下挫形态)")
        
        if real_price > ma20 and prev.get("close", 0) <= prev.get("ma20", 0):
            pattern_synthesis.append("放量突破20日生命线")
        elif real_price >= ma5 and abs(real_price - ma5) / (ma5 + 1e-8) < 0.01:
            pattern_synthesis.append("回踩5日均线企稳支撑")

        kline_pattern_summary = "；".join(pattern_synthesis) if pattern_synthesis else "沿短期均线波段运行"

        # Asset Type & Strategy Tier Suitability Assessment
        is_etf = (
            symbol.startswith(("51", "159", "56", "58", "15", "16"))
            or any(kw in real_name.upper() for kw in ["ETF", "基金", "LOF", "指数", "联接"])
        )
        asset_type = "ETF/指数基金" if is_etf else "A股股票"

        strategy_suitabilities = []
        if is_etf:
            if any(kw in real_name for kw in ["300", "500", "A500", "50", "红利", "低波", "价值", "标普", "纳指"]) or price_percentile_1y <= 40.0:
                strategy_suitabilities.append("长线价值与ETF动态网格定投")
            if "多头排列" in ma_trend or vol_ratio >= 1.15:
                strategy_suitabilities.append("中线景气行业ETF趋势轮动")
            if not strategy_suitabilities:
                strategy_suitabilities.append("长线/中线ETF配置")
        else:
            if vol_ratio >= 1.3 or any(abs(float(k["pct_chg"].replace("%", ""))) >= 3.8 for k in recent_klines[-3:]):
                strategy_suitabilities.append("短线交易 (主力主线博弈/分歧低吸/放量突破)")
            if "多头排列" in ma_trend or (real_price >= ma20 and (not ma120 or real_price >= ma120 * 0.95)):
                strategy_suitabilities.append("中线波段 (顺势趋势推进/回踩MA20支撑)")
            if price_percentile_1y <= 35.0 or (ma250 and real_price <= ma250 * 0.9):
                strategy_suitabilities.append("长线价值 (历史低估安全边际/左侧分批建仓)")
            if not strategy_suitabilities:
                strategy_suitabilities.append("中短线灵活跟踪")

        # Multi-timeframe Weekly & Monthly Resample Context
        df_weekly = cls.resample_klines_to_period(df, period="week")
        df_monthly = cls.resample_klines_to_period(df, period="month")

        weekly_context = {}
        if not df_weekly.empty:
            w_latest = df_weekly.iloc[-1]
            w_close = round(float(w_latest["close"]), 2)
            w_ma5 = round(float(w_latest.get("ma5") or w_close), 2)
            w_ma10 = round(float(w_latest.get("ma10") or w_close), 2)
            w_ma20 = round(float(w_latest.get("ma20") or w_close), 2)  # Weekly MA20 Mid-term Life Line!
            w_above_ma20 = bool(w_close >= w_ma20)
            latest_daily_date = str(latest["date"])
            if w_ma5 > w_ma10 > w_ma20:
                w_trend = "周线多头排列 (中线生命线健康上行)"
            elif w_close >= w_ma20:
                if w_ma5 >= w_ma10:
                    w_trend = "周线突破站稳MA20生命线 (中线趋势修复转强)"
                else:
                    w_trend = "周线反弹站上MA20生命线 (均线逐步筑底企稳)"
            elif w_ma5 < w_ma10 < w_ma20 and w_close < w_ma20:
                w_trend = "周线空头向下 (处于周MA20生命线下方弱势寻底)"
            else:
                w_trend = "周线震荡蓄势整理"
            w_macd_dif = round(float(w_latest.get("macd_dif") or 0.0), 3)
            w_macd_dea = round(float(w_latest.get("macd_dea") or 0.0), 3)
            w_macd_hist = round(float(w_latest.get("macd_hist") or 0.0), 3)
            w_above_zero_axis = bool(w_macd_dif > 0 and w_macd_dea > 0)
            w_below_zero_axis = bool(w_macd_dif < 0 and w_macd_dea < 0)

            if w_above_zero_axis:
                if w_macd_hist > 0:
                    w_macd_status = f"周线MACD双线稳居零轴上方(DIF:{w_macd_dif:+.2f}, DEA:{w_macd_dea:+.2f})，多头红柱持续扩张"
                else:
                    w_macd_status = f"周线MACD位于零轴上方多头强势区(DIF:{w_macd_dif:+.2f}, DEA:{w_macd_dea:+.2f})，多头绿柱回调洗盘"
            elif w_below_zero_axis:
                if w_macd_hist > 0:
                    w_macd_status = f"周线MACD处于零轴下方超跌修复区(DIF:{w_macd_dif:+.2f}, DEA:{w_macd_dea:+.2f})，低位金叉反弹红柱(双线均在零轴下方，尚未有效站上零轴)"
                else:
                    w_macd_status = f"周线MACD双线运行于零轴下方空头弱势区(DIF:{w_macd_dif:+.2f}, DEA:{w_macd_dea:+.2f})，空头绿柱寻底"
            else:
                if w_macd_hist > 0:
                    w_macd_status = f"周线MACD正尝试上穿零轴突破转强(DIF:{w_macd_dif:+.2f}, DEA:{w_macd_dea:+.2f})，红柱向上发力"
                else:
                    w_macd_status = f"周线MACD在零轴分水岭附近震荡反复(DIF:{w_macd_dif:+.2f}, DEA:{w_macd_dea:+.2f})"

            recent_4_weeks = []
            tail_weeks = df_weekly.tail(4).reset_index(drop=True)
            for idx, r in tail_weeks.iterrows():
                is_last = (idx == len(tail_weeks) - 1)
                r_date = str(r["date"])
                if is_last and r_date >= latest_daily_date:
                    date_label = f"{latest_daily_date}(本周动态)"
                else:
                    date_label = r_date
                recent_4_weeks.append({
                    "week_end": date_label,
                    "close": round(float(r["close"]), 2),
                    "pct_chg": f"{float(r.get('pct_chg', 0.0)):+.2f}%"
                })

            # Calculate consecutive weeks closing above weekly MA5
            weeks_above_ma5_count = 0
            for r in reversed(df_weekly.to_dict('records')):
                c_val = float(r.get("close") or 0.0)
                ma5_val = float(r.get("ma5") or 0.0)
                if ma5_val > 0 and c_val >= ma5_val:
                    weeks_above_ma5_count += 1
                else:
                    break

            # Calculate Weekly Volume Breakout & Pullback to MA10/MA20 Setup
            is_weekly_breakout_pullback = False
            weekly_pullback_note = ""
            if len(df_weekly) >= 12:
                w_records = df_weekly.to_dict('records')
                # Calculate rolling 5-week volume MA
                for i in range(5, len(w_records)):
                    w_records[i]['vol_ma5'] = sum(float(r.get('volume', 0)) for r in w_records[i-5:i]) / 5.0
                
                check_window = w_records[-12:-1] if len(w_records) >= 13 else w_records[:-1]
                breakout_weeks = []
                for wr in check_window:
                    v_ma = wr.get('vol_ma5', 0)
                    if v_ma > 0 and float(wr.get('volume', 0)) >= 1.75 * v_ma and wr.get('close', 0) > wr.get('open', 0) and float(wr.get('pct_chg', 0)) >= 3.8:
                        breakout_weeks.append(wr)
                
                if breakout_weeks:
                    max_b_vol = max(float(b.get('volume', 0)) for b in breakout_weeks)
                    curr_w = w_records[-1]
                    curr_low = float(curr_w.get('low', 0))
                    curr_close = float(curr_w.get('close', 0))
                    curr_vol = float(curr_w.get('volume', 0))
                    # Check if pullback in MA10 ~ MA20 support zone and volume contraction
                    if (curr_low <= w_ma10 * 1.03) and (curr_close >= w_ma20 * 0.97) and (curr_vol <= 0.65 * max_b_vol):
                        is_weekly_breakout_pullback = True
                        weekly_pullback_note = f"周线倍量回踩均线主升形态成型: 近12周曾现大单倍量大阳突破，现极度缩量回踩10周线(¥{w_ma10:.2f})/20周线(¥{w_ma20:.2f})生命支撑带企稳！"

            weekly_context = {
                "weekly_close": w_close,
                "weekly_ma5": w_ma5,
                "weekly_ma10": w_ma10,
                "weekly_ma20_lifeline": w_ma20,
                "above_weekly_ma20": w_above_ma20,
                "consecutive_weeks_above_ma5": weeks_above_ma5_count,
                "defense_weekly_ma5": w_ma5,
                "defense_weekly_ma10": w_ma10,
                "weekly_trend": w_trend,
                "weekly_macd_dif": w_macd_dif,
                "weekly_macd_dea": w_macd_dea,
                "weekly_macd_hist": w_macd_hist,
                "above_weekly_zero_axis": w_above_zero_axis,
                "weekly_macd_status": w_macd_status,
                "is_weekly_breakout_pullback": is_weekly_breakout_pullback,
                "weekly_breakout_pullback_note": weekly_pullback_note,
                "recent_4_weeks": recent_4_weeks
            }

        monthly_context = {}
        if not df_monthly.empty:
            m_latest = df_monthly.iloc[-1]
            m_close = round(float(m_latest["close"]), 2)
            m_ma5 = round(float(m_latest.get("ma5") or m_close), 2)
            m_ma10 = round(float(m_latest.get("ma10") or m_close), 2)
            m_trend = "月线大级别顺势多头" if m_ma5 >= m_ma10 else "月线大级别低位整理/筑底"
            monthly_context = {
                "monthly_close": m_close,
                "monthly_ma5": m_ma5,
                "monthly_ma10": m_ma10,
                "monthly_trend": m_trend,
                "historical_1y_percentile": f"{price_percentile_1y}%"
            }

        if weekly_context.get("is_weekly_breakout_pullback"):
            strategy_suitabilities.insert(0, "周线倍量回测10/20周线战法 (主升浪起航/缩量回踩生命支撑带)")

        # Valuation & Fundamental Enrichment (PE / PB / ROE / Turnover / Market Cap / Main Net Inflow)
        fund_info = preloaded_fund
        if fund_info is None and not is_etf:
            fund_info = cls.get_batch_fundamental_enrichment([symbol]).get(symbol, {})
        fund_info = fund_info or {}

        pe_ttm_val = quote.get("pe_ttm") if quote.get("pe_ttm") is not None else fund_info.get("pe_ttm_em")
        pe_dyn_val = quote.get("pe_dynamic")
        pb_val = quote.get("pb") if quote.get("pb") is not None else fund_info.get("pb_em")
        roe_val = fund_info.get("roe")
        main_inflow_wan = fund_info.get("main_net_inflow_wan")
        live_turnover = float(quote.get("turnover_rate") or 0.0)
        eff_turnover = live_turnover if live_turnover > 0 else round(float(latest.get("turnover") or 0.0), 2)
        mcap_yi = float(quote.get("market_cap_yi") or 0.0)
        float_mcap_yi = float(quote.get("float_market_cap_yi") or 0.0)

        if is_etf:
            val_tag = f"ETF指数基金 (1年价格分位 {price_percentile_1y}%)"
        elif pe_ttm_val is not None and pe_ttm_val < 0:
            val_tag = f"⚠️ 亏损状态 (PE_TTM={pe_ttm_val:.1f}，警惕业绩暴雷与基本面风险)"
        elif pe_ttm_val is not None and pe_ttm_val <= 18 and (pb_val is None or pb_val <= 2.5):
            val_tag = f"低估值安全垫 (PE_TTM={pe_ttm_val:.1f}, PB={pb_val or '-'})"
        elif pe_ttm_val is not None and pe_ttm_val >= 65:
            val_tag = f"高估值高弹性区 (PE_TTM={pe_ttm_val:.1f}，须严守短中线量价止损)"
        elif pe_ttm_val is not None:
            val_tag = f"估值适中 (PE_TTM={pe_ttm_val:.1f}, PB={pb_val or '-'})"
        else:
            val_tag = "暂无PE口径"

        valuation_and_fundamentals = {
            "pe_ttm": pe_ttm_val,
            "pe_dynamic": pe_dyn_val,
            "pb": pb_val,
            "roe_pct": roe_val,
            "dividend_yield_ttm": quote.get("dividend_yield_ttm"),
            "turnover_rate_pct": eff_turnover,
            "market_cap_yi": round(mcap_yi, 2) if mcap_yi > 0 else None,
            "float_market_cap_yi": round(float_mcap_yi, 2) if float_mcap_yi > 0 else None,
            "main_net_inflow_wan": main_inflow_wan,
            "limit_up_price": quote.get("limit_up_price"),
            "limit_down_price": quote.get("limit_down_price"),
            "industry": fund_info.get("industry"),
            "valuation_status": val_tag,
        }
        quant_metrics = cls.compute_advanced_quant_metrics(df)

        return {
            "symbol": symbol,
            "name": real_name,
            "asset_type": asset_type,
            "is_etf": is_etf,
            "strategy_suitability": strategy_suitabilities,
            "valuation_and_fundamentals": valuation_and_fundamentals,
            "quant_metrics": quant_metrics,
            "atr14": quant_metrics.get("atr14", 0.0),
            "atr_pct": quant_metrics.get("atr_pct", 0.0),
            # Multi-timeframe context
            "weekly_context": weekly_context,
            "monthly_context": monthly_context,
            "date": str(latest["date"]),
            "current_price": real_price,
            "pct_chg": real_pct_chg,
            "open": round(float(quote.get("open_price") or latest["open"]), 2),
            "high": round(float(quote.get("high_price") or latest["high"]), 2),
            "low": round(float(quote.get("low_price") or latest["low"]), 2),
            "volume": int(latest["volume"]),
            "turnover": f"{eff_turnover:.2f}%",
            "vol_ratio": vol_ratio,
            "vol_status": vol_status,
            # Annual Context
            "high_1y": high_1y,
            "low_1y": low_1y,
            "price_percentile_1y": f"{price_percentile_1y}%",
            "annual_line_status": annual_line_status,
            # Moving Averages
            "ma5": ma5,
            "ma10": ma10,
            "ma20": ma20,
            "ma60": ma60,
            "ma120": ma120,
            "ma250": ma250,
            "ma_trend": ma_trend,
            # Prior settled bar references for strict cross-over/cross-below detection
            "prev_close": round(float(prev.get("close") or real_price), 3),
            "prev_ma5": round(float(prev.get("ma5") or ma5), 3) if prev.get("ma5") else None,
            "prev_ma10": round(float(prev.get("ma10") or ma10), 3) if prev.get("ma10") else None,
            "prev_ma20": round(float(prev.get("ma20") or ma20), 3) if prev.get("ma20") else None,
            "prev_ma60": round(float(prev.get("ma60") or ma60), 3) if prev.get("ma60") else None,
            "prev_ma120": round(float(prev.get("ma120") or ma120), 3) if (prev.get("ma120") and ma120) else None,
            "prev_ma250": round(float(prev.get("ma250") or ma250), 3) if (prev.get("ma250") and ma250) else None,
            "prev_macd_dif": round(float(prev.get("macd_dif")), 3) if prev.get("macd_dif") is not None else None,
            "prev_macd_dea": round(float(prev.get("macd_dea")), 3) if prev.get("macd_dea") is not None else None,
            # Oscillators
            "macd_dif": macd_dif,
            "macd_dea": macd_dea,
            "macd_hist": macd_hist,
            "macd_status": macd_status,
            "kdj_k": kdj_k,
            "kdj_d": kdj_d,
            "kdj_j": kdj_j,
            "kdj_status": kdj_status,
            # Mid-Term KDJ(21, 3, 3) & Weekly MA5 Setup
            "kdj21_k": kdj21_k,
            "kdj21_d": kdj21_d,
            "kdj21_j": kdj21_j,
            "kdj21_weekly_swing_setup": {
                "is_matched": bool(kdj21_cross_below_50 and weekly_context.get("consecutive_weeks_above_ma5", 0) >= 2),
                "kdj21_cross_below_50": kdj21_cross_below_50,
                "weeks_above_weekly_ma5": weekly_context.get("consecutive_weeks_above_ma5", 0),
                "defense_weekly_ma5": weekly_context.get("weekly_ma5", 0.0),
                "defense_weekly_ma10": weekly_context.get("weekly_ma10", 0.0),
                "summary": (
                    f"🎯 触发【周线MA5+KDJ(21)低位金叉波段战法】(KDJ21金叉于{kdj21_k}<=50，连续{weekly_context.get('consecutive_weeks_above_ma5', 0)}周收于5周线¥{weekly_context.get('weekly_ma5', 0.0)}上方，破5周/10周均线波段止盈止损)"
                    if (kdj21_cross_below_50 and weekly_context.get("consecutive_weeks_above_ma5", 0) >= 2)
                    else f"KDJ(21)K:{kdj21_k}/D:{kdj21_d}，连站5周线{weekly_context.get('consecutive_weeks_above_ma5', 0)}周"
                )
            },
            "rsi6": rsi6,
            "rsi12": rsi12,
            "rsi24": rsi24,
            "rsi_status": rsi_status,
            "boll_up": boll_up,
            "boll_mid": boll_mid,
            "boll_down": boll_down,
            "boll_status": boll_status,
            "support_price": round(float(df.tail(30)["low"].min()), 2),
            "resistance_price": round(float(df.tail(30)["high"].max()), 2),
            # Detailed sequences
            "recent_10_klines": recent_klines,
            "kline_pattern_summary": kline_pattern_summary
        }

    @classmethod
    def _generate_mock_kline(cls, symbol: str, days: int = 60) -> pd.DataFrame:
        """Generate realistic mock stock price data skipping weekends if network/API is offline"""
        quote = cls.get_realtime_quote(symbol)
        np.random.seed(int(symbol) if symbol.isdigit() else 600519)
        
        base_price = quote["current_price"] if quote["current_price"] > 0 else (100.0 + (int(symbol) % 200) if symbol.isdigit() else 1600.0)
        
        # Collect valid trading days only (Monday to Friday), ending at latest trading date
        latest_trade_str = cls.get_latest_trading_date()
        latest_dt = datetime.datetime.strptime(latest_trade_str, "%Y-%m-%d").date()
        valid_dates = []
        cur = latest_dt
        while len(valid_dates) < days:
            if cur.weekday() < 5:
                valid_dates.append(cur.strftime("%Y-%m-%d"))
            cur -= datetime.timedelta(days=1)
        valid_dates.reverse()

        prices = [base_price]
        for _ in range(len(valid_dates) - 1):
            change = np.random.normal(0.001, 0.02)
            prices.append(prices[-1] / (1 + change))
        prices.reverse()
            
        records = []
        for i, date in enumerate(valid_dates):
            close = prices[i]
            open_p = close * (1 + np.random.uniform(-0.01, 0.01))
            high = max(open_p, close) * (1 + np.random.uniform(0, 0.015))
            low = min(open_p, close) * (1 - np.random.uniform(0, 0.015))
            volume = int(np.random.uniform(50000, 500000))
            pct_chg = round((close - (prices[i-1] if i > 0 else close)) / (prices[i-1] if i > 0 else close) * 100, 2)
            
            records.append({
                "date": date, "symbol": symbol, "open": open_p, 
                "close": close, "high": high, "low": low, 
                "volume": volume, "amount": volume * close, 
                "pct_chg": pct_chg, "turnover": round(np.random.uniform(0.5, 4.0), 2)
            })
            
        res_df = pd.DataFrame(records)
        res_df.attrs["is_mock"] = True
        return res_df

    @classmethod
    def _safe_float(cls, val: Any, default: Optional[float] = None) -> Optional[float]:
        try:
            if val is None or val == "" or val == "-":
                return default
            return float(val)
        except Exception:
            return default

    @classmethod
    def _compute_global_sentiment(
        cls,
        us_indices: List[Dict[str, Any]],
        china_proxy: List[Dict[str, Any]],
        fx_rates: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Compute quantitative global risk-on/risk-off sentiment score & Chinese summary."""
        by_key: Dict[str, Dict[str, Any]] = {}
        for item in us_indices + china_proxy + fx_rates:
            by_key[item["key"]] = item

        if not by_key:
            return {
                "regime": "UNKNOWN",
                "label": "外盘数据暂不可用",
                "score": 50,
                "summary": "暂未获取到隔夜外盘、汇率及美债实时数据，当前分析以 A 股盘面与个股技术面为主。"
            }

        score = 50.0
        # Weight China proxies highest for A-share spillover
        for key, weight in [
            ("HXC", 6.0),
            ("A50", 6.0),
            ("HSTECH", 4.5),
            ("HSI", 3.5),
            ("IXIC", 4.0),
            ("SPX", 3.5),
            ("SOX", 2.5),
            ("DJI", 1.5),
        ]:
            item = by_key.get(key)
            if item is not None:
                pct = max(-4.0, min(4.0, float(item.get("pct_num", 0.0))))
                score += pct * weight

        # FX & US10Y headwind/tailwind adjustments (USDCNH down = RMB stronger = bullish A-shares)
        cnh = by_key.get("USDCNH")
        if cnh is not None:
            cnh_pct = max(-1.5, min(1.5, float(cnh.get("pct_num", 0.0))))
            score -= cnh_pct * 8.0

        us10y = by_key.get("US10Y")
        if us10y is not None:
            y_pct = max(-4.0, min(4.0, float(us10y.get("pct_num", 0.0))))
            score -= y_pct * 2.0

        final_score = int(round(max(0.0, min(100.0, score))))

        if final_score >= 62:
            regime = "RISK_ON"
            label = "外盘偏暖 · 风险偏好积极"
        elif final_score <= 38:
            regime = "RISK_OFF"
            label = "外盘承压 · 防御避险为主"
        else:
            regime = "NEUTRAL"
            label = "外盘震荡分化 · 结构博弈"

        parts = []
        spx = by_key.get("SPX")
        ixic = by_key.get("IXIC")
        sox = by_key.get("SOX")
        if spx or ixic:
            us_bits = []
            if spx:
                us_bits.append(f"标普500({spx['pct_chg']})")
            if ixic:
                us_bits.append(f"纳指({ixic['pct_chg']})")
            if sox:
                us_bits.append(f"费城半导体({sox['pct_chg']})")
            parts.append("美股" + "、".join(us_bits))

        hxc = by_key.get("HXC")
        a50 = by_key.get("A50")
        hstech = by_key.get("HSTECH")
        china_bits = []
        if hxc:
            china_bits.append(f"中概金龙({hxc['pct_chg']})")
        if a50:
            china_bits.append(f"富时A50({a50['pct_chg']})")
        if hstech:
            china_bits.append(f"恒生科技({hstech['pct_chg']})")
        if china_bits:
            parts.append("中国资产风向" + "、".join(china_bits))

        macro_bits = []
        if cnh:
            cnh_dir = "偏强(升值)" if cnh["pct_num"] < -0.05 else ("承压(贬值)" if cnh["pct_num"] > 0.05 else "平稳")
            macro_bits.append(f"离岸人民币{cnh['price']:.4f}{cnh_dir}")
        if us10y:
            macro_bits.append(f"10年美债收益率{us10y['price']:.3f}%({us10y['pct_chg']})")
        gold = by_key.get("GOLD")
        if gold:
            macro_bits.append(f"黄金({gold['pct_chg']})")
        if macro_bits:
            parts.append("宏观指标" + "、".join(macro_bits))

        summary = "；".join(parts) + f"。综合外盘情绪评分 {final_score}/100（{label}）。"
        return {
            "regime": regime,
            "label": label,
            "score": final_score,
            "summary": summary
        }

    @classmethod
    def get_global_macro_context(cls, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Fetch real-time global cross-market context with dual-source resilience (EastMoney + Sina Finance):
        - US Indices & Tech: SPX, IXIC, DJI, SOX (Philadelphia Semiconductor)
        - China Asset Proxies: HXC (Golden Dragon), FTSE A50 Futures, HSI, HSTECH
        - FX, Rates & Commodities: USD/CNH, DXY, US10Y Yield, COMEX Gold, Crude Oil
        """
        now_ts = time.time()
        cached = cls._global_macro_cache.get("data")
        if not force_refresh and cached and (now_ts - cls._global_macro_cache.get("cached_at", 0.0) < cls._GLOBAL_MACRO_CACHE_TTL):
            return cached

        raw_quotes: Dict[str, Dict[str, Any]] = {}
        sources_used: List[str] = []

        def fetch_eastmoney() -> Dict[str, Dict[str, Any]]:
            parsed: Dict[str, Dict[str, Any]] = {}
            secids = [
                "100.SPX", "100.NDX", "100.DJIA",
                "100.HSI", "124.HSTECH", "104.CN00Y",
                "133.USDCNH", "100.UDI", "171.US10Y",
                "101.GC00Y", "102.CL00Y"
            ]
            em_key_map = {
                "SPX": "SPX",
                "NDX": "IXIC",      # EastMoney 100.NDX tracks Nasdaq Composite
                "DJIA": "DJI",
                "HSI": "HSI",
                "HSTECH": "HSTECH",
                "CN00Y": "A50",
                "USDCNH": "USDCNH",
                "UDI": "DXY",
                "US10Y": "US10Y",
                "GC00Y": "GOLD",
                "CL00Y": "OIL",
            }
            url = (
                "https://push2.eastmoney.com/api/qt/ulist.np/get"
                "?fltt=2&fields=f12,f13,f14,f2,f3,f4,f18&secids=" + ",".join(secids)
            )
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            data = json.loads(urllib.request.urlopen(req, timeout=3.5).read().decode("utf-8", errors="ignore"))
            diff = (data.get("data") or {}).get("diff") or []
            for d in diff:
                code = str(d.get("f12", ""))
                k = em_key_map.get(code)
                if not k:
                    continue
                price = cls._safe_float(d.get("f2"))
                pct = cls._safe_float(d.get("f3"))
                chg = cls._safe_float(d.get("f4"), 0.0)
                if price is None or price <= 0:
                    continue
                if pct is None:
                    prev_close = cls._safe_float(d.get("f18"))
                    pct = ((price - prev_close) / prev_close * 100.0) if (prev_close and prev_close > 0) else 0.0
                parsed[k] = {
                    "price": price,
                    "pct_num": round(pct, 2),
                    "change": round(chg or 0.0, 4),
                    "source": "EastMoney"
                }
            return parsed

        def fetch_sina() -> Dict[str, Dict[str, Any]]:
            parsed: Dict[str, Dict[str, Any]] = {}
            sina_codes = [
                "gb_$inx", "gb_ixic", "gb_dji", "gb_sox", "gb_$hxc",
                "rt_hkHSI", "rt_hkHSTECH",
                "fx_susdcnh", "DINIW",
                "hf_CHA50CFD", "hf_GC", "hf_CL"
            ]
            url = "https://hq.sinajs.cn/list=" + ",".join(sina_codes)
            headers = {
                "User-Agent": "Mozilla/5.0",
                "Referer": "https://finance.sina.com.cn/"
            }
            text_body = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=3.5).read().decode("gbk", errors="ignore")
            for line in text_body.strip().split("\n"):
                if '="' not in line:
                    continue
                left, rest = line.split('="', 1)
                var_name = left.replace("var hq_str_", "").strip()
                payload = rest.rsplit('"', 1)[0]
                if not payload:
                    continue
                parts = payload.split(",")

                # US indices (gb_*)
                if var_name in ("gb_$inx", "gb_ixic", "gb_dji", "gb_sox", "gb_$hxc") and len(parts) > 4:
                    k_map = {"gb_$inx": "SPX", "gb_ixic": "IXIC", "gb_dji": "DJI", "gb_sox": "SOX", "gb_$hxc": "HXC"}
                    price = cls._safe_float(parts[1])
                    pct = cls._safe_float(parts[2])
                    chg = cls._safe_float(parts[4], 0.0)
                    if price and price > 0 and pct is not None:
                        parsed[k_map[var_name]] = {"price": price, "pct_num": round(pct, 2), "change": round(chg or 0.0, 4), "source": "Sina Finance"}
                # HK indices (rt_hk*)
                elif var_name in ("rt_hkHSI", "rt_hkHSTECH") and len(parts) > 8:
                    k_map = {"rt_hkHSI": "HSI", "rt_hkHSTECH": "HSTECH"}
                    price = cls._safe_float(parts[6])
                    pct = cls._safe_float(parts[8])
                    chg = cls._safe_float(parts[7], 0.0)
                    if price and price > 0 and pct is not None:
                        parsed[k_map[var_name]] = {"price": price, "pct_num": round(pct, 2), "change": round(chg or 0.0, 4), "source": "Sina Finance"}
                # FX & Dollar Index
                elif var_name in ("fx_susdcnh", "DINIW") and len(parts) > 3:
                    k = "USDCNH" if var_name == "fx_susdcnh" else "DXY"
                    price = cls._safe_float(parts[1])
                    prev_close = cls._safe_float(parts[3])
                    if price and price > 0 and prev_close and prev_close > 0:
                        pct = (price - prev_close) / prev_close * 100.0
                        parsed[k] = {"price": price, "pct_num": round(pct, 2), "change": round(price - prev_close, 4), "source": "Sina Finance"}
                # Overseas futures (hf_*)
                elif var_name in ("hf_CHA50CFD", "hf_GC", "hf_CL") and len(parts) > 7:
                    k_map = {"hf_CHA50CFD": "A50", "hf_GC": "GOLD", "hf_CL": "OIL"}
                    price = cls._safe_float(parts[0])
                    prev_close = cls._safe_float(parts[7])
                    if price and price > 0 and prev_close and prev_close > 0:
                        pct = (price - prev_close) / prev_close * 100.0
                        parsed[k_map[var_name]] = {"price": price, "pct_num": round(pct, 2), "change": round(price - prev_close, 4), "source": "Sina Finance"}
            return parsed

        em_data: Dict[str, Dict[str, Any]] = {}
        sina_data: Dict[str, Dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=2) as executor:
            f_em = executor.submit(fetch_eastmoney)
            f_sina = executor.submit(fetch_sina)
            try:
                em_data = f_em.result(timeout=4.5)
                if em_data:
                    sources_used.append("EastMoney")
            except Exception as e:
                logger.warning(f"Global macro EastMoney fetch failed: {e}")
            try:
                sina_data = f_sina.result(timeout=4.5)
                if sina_data:
                    sources_used.append("Sina Finance")
            except Exception as e:
                logger.warning(f"Global macro Sina fetch failed: {e}")

        # Merge: EastMoney primary where available, Sina supplements SOX/HXC and provides full fallback
        raw_quotes.update(sina_data)
        raw_quotes.update(em_data)

        schema = {
            "us_indices": [
                ("SPX", "标普500", "", 2, "全球风险资产核心风向标"),
                ("IXIC", "纳斯达克", "", 2, "映射A股科技与成长板块情绪"),
                ("DJI", "道琼斯", "", 2, "反映美股传统蓝筹与顺周期风格"),
                ("SOX", "费城半导体", "", 2, "直接映射A股芯片、半导体与AI算力"),
            ],
            "china_proxy": [
                ("HXC", "中概金龙", "", 2, "外资对中国资产的核心隔夜情绪锚"),
                ("A50", "富时A50期指", "", 1, "最直接预告A股次日开盘跳空方向"),
                ("HSI", "恒生指数", "", 2, "港股大盘与南向/外资共振风向"),
                ("HSTECH", "恒生科技", "", 2, "直接联动A股互联网与科技成长股"),
            ],
            "fx_rates_commodities": [
                ("USDCNH", "离岸人民币", "", 4, "数值走低=人民币升值，通常利好外资回流A股"),
                ("DXY", "美元指数", "", 2, "美元走强压制新兴市场，走弱利好A股与商品"),
                ("US10Y", "10年美债收益率", "%", 3, "全球估值锚：上行压制成长股估值，下行利好科技与降息交易"),
                ("GOLD", "COMEX黄金", "", 1, "反映避险情绪与美联储降息预期，映射A股黄金板块"),
                ("OIL", "国际原油", "", 2, "通胀预期风向标，影响油气、化工与航空板块"),
            ],
        }

        grouped: Dict[str, List[Dict[str, Any]]] = {
            "us_indices": [],
            "china_proxy": [],
            "fx_rates_commodities": [],
        }

        total_expected = sum(len(v) for v in schema.values())
        total_fetched = 0

        for group_name, defs in schema.items():
            for key, label, unit, decimals, hint in defs:
                q = raw_quotes.get(key)
                if not q:
                    continue
                total_fetched += 1
                price_val = round(float(q["price"]), decimals)
                pct_val = float(q["pct_num"])
                item: Dict[str, Any] = {
                    "key": key,
                    "name": label,
                    "price": price_val,
                    "price_text": f"{price_val:.{decimals}f}{unit}",
                    "pct_chg": f"{pct_val:+.2f}%",
                    "pct_num": pct_val,
                    "unit": unit,
                    "impact_hint": hint,
                    "source": q.get("source", "Live"),
                }
                if key == "US10Y":
                    bp_val = round(float(q.get("change", 0.0)) * 100.0, 1)
                    item["change_bp"] = bp_val
                    item["change_bp_text"] = f"{bp_val:+.1f}bp"
                grouped[group_name].append(item)

        if total_fetched == 0:
            status = "unavailable"
        elif total_fetched < total_expected - 3:
            status = "partial"
        else:
            status = "live"

        sentiment = cls._compute_global_sentiment(
            grouped["us_indices"],
            grouped["china_proxy"],
            grouped["fx_rates_commodities"],
        )

        result = {
            **grouped,
            "sentiment": sentiment,
            "updated_at": cls._now_text(),
            "status": status,
            "sources": sources_used,
        }

        if total_fetched > 0:
            cls._global_macro_cache = {"data": result, "cached_at": now_ts}
        elif cached:
            # Return last known good snapshot marked as stale if completely offline now
            stale = dict(cached)
            stale["status"] = "stale"
            return stale

        return result

    @classmethod
    def get_market_macro_context(cls, force_refresh: bool = False) -> Dict[str, Any]:
        """
        Fetch real-time A-Share & Global Market Macro Overview concurrently:
        1. Major A-Share Indices (上证指数, 深证成指, 创业板指, 科创50)
        2. Top Gaining Sectors (热门领涨板块排行)
        3. Real-time Financial & Market News Headlines (财联社 7x24H 电报)
        4. Global Cross-Market Context (美股、中概/A50/港股、汇率/美债/黄金原油)
        """
        context: Dict[str, Any] = {
            "indices": [],
            "hot_sectors": [],
            "latest_news": [],
            "latest_news_detail": [],
            "global_markets": {
                "us_indices": [],
                "china_proxy": [],
                "fx_rates_commodities": [],
                "sentiment": {
                    "regime": "UNKNOWN",
                    "label": "外盘数据暂不可用",
                    "score": 50,
                    "summary": ""
                },
                "updated_at": cls._now_text(),
                "status": "unavailable",
                "sources": []
            },
            "policy_events": [],
            "economic_calendar": [],
            "upcoming_alerts": [],
            "macro_regime": {
                "regime": "NEUTRAL",
                "label": "宏观震荡分化 · 结构轮动",
                "score": 50,
                "global_score": 50,
                "policy_bias": "中性",
                "policy_counts": {"bullish": 0, "bearish": 0, "total": 0},
                "event_window_warning": None,
                "upcoming_alert_count": 0,
                "position_guidance": "外盘与政策信号交织分化，建议总仓位控制在 45%~60%，去弱留强、低吸不追高。"
            },
            "meta": {
                "updated_at": cls._now_text(),
                "status": "live",
                "fallback_sections": []
            }
        }

        def fetch_a_indices() -> List[Dict[str, Any]]:
            items: List[Dict[str, Any]] = []
            url_indices = "http://qt.gtimg.cn/q=s_sh000001,s_sz399001,s_sz399006,s_sh000688"
            req = urllib.request.Request(url_indices, headers={'User-Agent': 'Mozilla/5.0'})
            res = urllib.request.urlopen(req, timeout=3).read().decode('gbk', errors='ignore')

            name_map = {
                "s_sh000001": "上证指数",
                "s_sz399001": "深证成指",
                "s_sz399006": "创业板指",
                "s_sh000688": "科创50"
            }

            for line in res.strip().split(';'):
                if '~' in line:
                    parts = line.split('~')
                    if len(parts) > 5:
                        raw_code = parts[0].split('=')[0].replace('v_', '').strip()
                        name = name_map.get(raw_code, parts[1].strip())
                        price = float(parts[3])
                        pct = float(parts[5])
                        items.append({
                            "name": name,
                            "symbol": raw_code.replace('s_', ''),
                            "price": price,
                            "pct_chg": f"{pct:+.2f}%",
                            "pct_num": pct
                        })
            return items

        def fetch_hot_sectors() -> List[Dict[str, Any]]:
            items: List[Dict[str, Any]] = []
            url_sec = "http://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=6&po=1&np=1&fields=f12,f14,f3,f62&fid=f3&fs=m:90+t:2+f:!50"
            req = urllib.request.Request(url_sec, headers={'User-Agent': 'Mozilla/5.0'})
            res_raw = urllib.request.urlopen(req, timeout=3).read().decode('utf-8', errors='ignore')
            data = json.loads(res_raw)
            diff = data.get("data", {}).get("diff", [])
            for d in diff:
                sec_name = d.get("f14")
                pct_val = d.get("f3", 0) / 100.0 if isinstance(d.get("f3"), (int, float)) else 0.0
                if sec_name and pct_val > -100:
                    items.append({
                        "name": sec_name,
                        "pct_chg": f"{pct_val:+.2f}%",
                        "pct_num": pct_val
                    })
            return items

        def fetch_cls_news() -> List[Dict[str, Any]]:
            from services.news_service import NewsService
            return NewsService.get_cls_telegraph_news(limit=15, force_refresh=force_refresh)

        def fetch_macro_intel() -> Dict[str, Any]:
            from services.macro_intelligence import MacroIntelligenceService
            return MacroIntelligenceService.get_macro_intelligence_snapshot(
                global_sentiment=None,
                force_refresh=force_refresh
            )

        # Fetch all 5 macro pillars concurrently to minimize end-to-end latency
        intel_snapshot: Dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=5) as executor:
            f_indices = executor.submit(fetch_a_indices)
            f_sectors = executor.submit(fetch_hot_sectors)
            f_news = executor.submit(fetch_cls_news)
            f_global = executor.submit(cls.get_global_macro_context, force_refresh)
            f_intel = executor.submit(fetch_macro_intel)

            try:
                context["indices"] = f_indices.result(timeout=4)
            except Exception as e:
                logger.warning(f"Error fetching major indices: {e}")

            try:
                context["hot_sectors"] = f_sectors.result(timeout=4)
            except Exception as e:
                logger.warning(f"Error fetching hot sectors: {e}")

            try:
                cls_news = f_news.result(timeout=5)
                for item in cls_news:
                    context["latest_news_detail"].append(item)
                    imp_badge = " [🔥重点]" if item.get("is_important") else ""
                    formatted_str = f"[{item.get('time', '')} 财联社{imp_badge}] {item.get('title', '')}"
                    context["latest_news"].append(formatted_str)
            except Exception as e:
                logger.warning(f"Error fetching telegraph news from NewsService: {e}")

            try:
                context["global_markets"] = f_global.result(timeout=5.5)
            except Exception as e:
                logger.warning(f"Error fetching global macro context: {e}")

            try:
                intel_snapshot = f_intel.result(timeout=6.0)
            except Exception as e:
                logger.warning(f"Error fetching macro intelligence snapshot: {e}")

        # Merge Phase 2 persistent policy memory, economic calendar & unified composite macro regime
        try:
            from services.macro_intelligence import MacroIntelligenceService
            policies = intel_snapshot.get("policy_events") or []
            cal_items = intel_snapshot.get("economic_calendar") or []
            alerts_48h = intel_snapshot.get("upcoming_alerts") or []
            context["policy_events"] = policies
            context["economic_calendar"] = cal_items
            context["upcoming_alerts"] = alerts_48h
            context["macro_regime"] = MacroIntelligenceService.compute_composite_macro_regime(
                context["global_markets"].get("sentiment"),
                policies,
                alerts_48h,
            )
        except Exception as e:
            logger.warning(f"Error computing composite macro regime: {e}")

        if not context["indices"]:
            context["meta"]["fallback_sections"].append("指数")
            context["indices"] = [
                {"name": "上证指数", "symbol": "sh000001", "price": 3050.0, "pct_chg": "+0.15%", "pct_num": 0.15},
                {"name": "深证成指", "symbol": "sz399001", "price": 9500.0, "pct_chg": "+0.32%", "pct_num": 0.32},
                {"name": "创业板指", "symbol": "sz399006", "price": 1850.0, "pct_chg": "+0.45%", "pct_num": 0.45},
                {"name": "科创50", "symbol": "sh000688", "price": 820.0, "pct_chg": "-0.10%", "pct_num": -0.10}
            ]

        if not context["hot_sectors"]:
            context["meta"]["fallback_sections"].append("板块")
            context["hot_sectors"] = [
                {"name": "半导体/芯片", "pct_chg": "+2.50%", "pct_num": 2.50},
                {"name": "高股息/红利", "pct_chg": "+1.80%", "pct_num": 1.80},
                {"name": "新能源汽车", "pct_chg": "+1.20%", "pct_num": 1.20}
            ]

        if not context["latest_news"]:
            context["meta"]["fallback_sections"].append("快讯")
            context["latest_news"] = [
                "[财联社] 央行维持流动性合理充裕，多重政策利好提振市场信心",
                "[财联社] 科技与高股息板块获主力资金持续净流入",
                "[财联社] 主力资金聚焦核心龙头，多只热门 ETF 获买盘加仓"
            ]

        if context["meta"]["fallback_sections"]:
            context["meta"]["status"] = "partial_fallback"
        return context

    @classmethod
    def format_macro_prompt_block(cls, context: Dict[str, Any]) -> str:
        """Format A-share & global cross-market macro overview into Markdown block for LLM Prompts"""
        indices_list = context.get("indices", [])
        sectors_list = context.get("hot_sectors", [])
        news_list = context.get("latest_news", [])
        news_detail = context.get("latest_news_detail", [])
        global_markets = context.get("global_markets") or {}
        policy_events = context.get("policy_events") or []
        calendar_events = context.get("economic_calendar") or []
        macro_regime = context.get("macro_regime") or {}

        indices_str = " | ".join([f"**{i.get('name', '')}**: {i.get('price', '-')} ({i.get('pct_chg', '0.00%')})" for i in indices_list])
        sectors_str = "、".join([f"**{s.get('name', '')}** ({s.get('pct_chg', '0.00%')})" for s in sectors_list[:6]])

        # Format Composite Macro Regime banner
        regime_block = ""
        if macro_regime:
            r_label = macro_regime.get("label", "宏观中性")
            r_score = macro_regime.get("score", 50)
            p_bias = macro_regime.get("policy_bias", "中性")
            pos_guide = macro_regime.get("position_guidance", "")
            ev_warn = macro_regime.get("event_window_warning")
            warn_line = f"\n- ⚠️ **重磅日程窗口预警**: {ev_warn}" if ev_warn else ""
            regime_block = f"""### 🧭 0. 综合宏观风偏状态机（外盘 + 7日中美政策 + 财经日历）：
- **当前宏观状态**: 【**{r_label}** | 综合评分 **{r_score}/100** | 政策面偏向：{p_bias}】
- **仓位纪律参考**: {pos_guide}{warn_line}"""

        # Format 7-Day Persisted China/US Policy Memory Bank
        if policy_events:
            pol_lines = []
            for p in policy_events[:8]:
                pin_tag = " [📌置顶]" if p.get("is_pinned") else ""
                sectors_tag = f" | 影响板块：{'、'.join(p['affected_sectors'])}" if p.get("affected_sectors") else ""
                pol_lines.append(
                    f"- **[{p.get('published_date', '')} {p.get('region', '中国')}·{p.get('policy_category', '')}·{p.get('sentiment', '中性')}{pin_tag}]** {p.get('title', '')}{sectors_tag}"
                )
            policy_section = "### 🏛️ 3. 近 7 日中美重大宏观政策记忆库（持久化留存，防快讯刷屏遗忘）：\n" + "\n".join(pol_lines)
        else:
            policy_section = "### 🏛️ 3. 近 7 日中美重大宏观政策记忆库：\n- 近期暂未沉淀新的重大货币/财政/产业政策事件。"

        # Format Upcoming & Recent China/US Economic Calendar
        if calendar_events:
            cal_lines = []
            for c in calendar_events[:10]:
                star_str = "★" * min(5, max(1, int(c.get("importance", 3))))
                imminent_tag = " [⏰48h重磅预警]" if c.get("is_imminent") else ""
                vals = []
                if c.get("previous_val"):
                    vals.append(f"前值:{c['previous_val']}")
                if c.get("consensus_val"):
                    vals.append(f"预期:{c['consensus_val']}")
                if c.get("actual_val"):
                    vals.append(f"公布:{c['actual_val']}({c.get('surprise_tag', '')})")
                val_str = f" （{' | '.join(vals)}）" if vals else ""
                cal_lines.append(
                    f"- **[{c.get('day_badge', '')} {c.get('event_date', '')} {c.get('event_time', '')} {c.get('country', '')} {star_str}{imminent_tag}]** {c.get('title', '')}{val_str}"
                )
            calendar_section = "### 📅 4. 中美核心宏观财经日历与预期差（近期及未来 7 日）：\n" + "\n".join(cal_lines)
        else:
            calendar_section = "### 📅 4. 中美核心宏观财经日历（近期及未来 7 日）：\n- 未来 7 日暂无额外高星级中美宏观数据日程。"

        # Format Global Cross-Market & Macro Anchors block
        us_list = global_markets.get("us_indices") or []
        china_proxy_list = global_markets.get("china_proxy") or []
        fx_list = global_markets.get("fx_rates_commodities") or []
        g_sentiment = global_markets.get("sentiment") or {}

        if us_list or china_proxy_list or fx_list:
            us_str = " | ".join([f"**{x['name']}**: {x.get('price_text', x['price'])} ({x['pct_chg']})" for x in us_list]) or "暂无"
            china_str = " | ".join([f"**{x['name']}**: {x.get('price_text', x['price'])} ({x['pct_chg']})" for x in china_proxy_list]) or "暂无"
            fx_parts = []
            for x in fx_list:
                extra = f" / {x['change_bp_text']}" if x.get("change_bp_text") else ""
                fx_parts.append(f"**{x['name']}**: {x.get('price_text', x['price'])} ({x['pct_chg']}{extra})")
            fx_str = " | ".join(fx_parts) or "暂无"

            g_regime_label = g_sentiment.get("label", "外盘中性")
            g_score = g_sentiment.get("score", 50)
            g_summary = g_sentiment.get("summary", "")

            global_section = f"""### 🌍 2. 全球外盘、中国资产先行风向标与汇率美债锚：
- **外盘风偏评估**: 【**{g_regime_label}** | 综合评分 {g_score}/100】{g_summary}
- **隔夜美股与科技映射**: {us_str}
- **中概与港股/A50先行指标**: {china_str}
- **汇率、利率与大宗商品**: {fx_str}
- *跨市场传导参考*：纳指/费城半导体联动A股芯片与AI算力；中概金龙与富时A50预告A股开盘情绪；离岸人民币升值（数值走低）利好外资回流权重；10年美债收益率走高承压高估值成长股、利好高股息红利；黄金原油反映通胀与避险预期。"""
        else:
            global_section = """### 🌍 2. 全球外盘、中国资产先行风向标与汇率美债锚：
- 暂未获取到实时外盘、汇率及美债数据（网络受限或接口临时不可用），当前研判以 A 股盘面、板块资金与个股技术面为主。"""

        # Build richer news lines for LLM if detail available
        if news_detail:
            news_lines = []
            for n in news_detail[:10]:
                imp = " [重磅关注]" if n.get("is_important") else ""
                t = n.get("title", "")
                c = n.get("content", "")
                line = f"- **[{n.get('time', '')} {n.get('source', '财联社')}{imp}]**: {t}"
                if c and c != t and len(c) > len(t):
                    line += f" （提要：{c[:80]}...）"
                news_lines.append(line)
            news_str = "\n".join(news_lines)
        else:
            news_str = "\n".join([f"- {n}" for n in news_list[:8]])

        meta = context.get("meta", {})
        fallback_sections = meta.get("fallback_sections", [])

        now = bj_now()
        is_weekend = now.weekday() >= 5
        last_trade_date = cls.get_latest_trading_date()
        if is_weekend:
            market_session_note = f"> 📅 **市场时点说明**：当前为周末休市状态。A股主要指数与个股技术指标均为最近一个有效交易日（**{last_trade_date}**）终盘收盘对账快照，外盘与宏观财经快讯为最新动态快照，属于正常口径一致数据。\n"
        else:
            market_session_note = f"> 📅 **市场时点说明**：基准交易日为 **{last_trade_date}**，数据时间：{meta.get('updated_at', cls._now_text())}。\n"

        data_quality_note = (
            f"\n> ⚠️ 数据质量提示：{'、'.join(fallback_sections)}暂不可用，相关内容为演示回退数据；不得据此给出买卖、仓位或价格建议。\n"
            if fallback_sections else ""
        )

        block = f"""## 🌐 【全市场大盘情绪、全球外盘联动、7日中美政策记忆、财经日历与热点消息面】
{market_session_note}
{regime_block}

### 📊 1. A股大盘主要指数表现 (基准交易日: {last_trade_date})：
{indices_str}

{global_section}

{policy_section}

{calendar_section}

### 🔥 5. 当前主力资金领涨与最热板块：
{sectors_str}

### 📰 6. 权威财经一手快讯与政策动向（财联社实时电报）：
{news_str}
{data_quality_note}
"""
        return block
