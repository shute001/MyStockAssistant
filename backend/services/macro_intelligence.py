import datetime
import hashlib
import json
import logging
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from sqlalchemy import desc
from sqlalchemy.orm import Session

from database import EconomicCalendarEvent, MacroPolicyEvent, SessionLocal, bj_now

logger = logging.getLogger("stock_assistant.macro_intelligence")


class MacroIntelligenceService:
    """
    Phase 2 Macro Intelligence Engine:
    1. 7-Day Persistent China/US Major Policy Memory Bank (prevents breaking policy news
       from being washed away by intraday retail telegraph noise).
    2. Upcoming 7-Day & Recent China/US Economic Calendar with Consensus/Actual surprise tracking
       and 48h major-event risk window alerts.
    3. Composite Macro Risk-Regime Engine combining Global Markets + Policy Memory + Calendar Risk.
    """

    _last_policy_sync_ts: float = 0.0
    _last_calendar_sync_ts: float = 0.0
    POLICY_SYNC_TTL: float = 600.0      # 10 minutes
    CALENDAR_SYNC_TTL: float = 1800.0   # 30 minutes

    # Noise patterns in CLS telegraph that should NOT be saved as persistent macro policies
    NOISE_PATTERNS = [
        "竞价看龙头", "开盘半小时", "两市成交额", "主力资金净流入", "午间公告",
        "晚间公告", "龙虎榜", "涨停复盘", "连板", "封板", "大宗交易", "新股申购",
        "中签号", "解禁", "财联社早报", "财联社晚报", "盘前纪要", "涨超", "跌超",
        "成交额达", "异动拉升", "闪崩", "触及涨停", "触及跌停", "早盘", "午盘",
        "新闻精选", "早间新闻", "晚间新闻", "投资日历", "早参", "晚参", "热点前瞻",
        "避雷指南", "盘面复盘", "资金流向"
    ]

    FOREIGN_CENTRAL_BANKS = [
        "韩国央行", "日本央行", "欧洲央行", "欧央行", "英国央行", "澳洲联储",
        "加拿大央行", "瑞士央行", "新西兰联储", "印度央行", "巴西央行", "俄罗斯央行"
    ]

    # High-signal China / US / Global policy & macro keywords
    US_KEYWORDS = [
        "美联储", "鲍威尔", "FOMC", "美债", "美国CPI", "美国PCE", "非农", "初请失业金",
        "点阵图", "美国财政部", "耶伦", "贝森特", "白宫", "特朗普", "美国商务部",
        "美股", "纳斯达克", "标普", "美国关税", "对华关税", "芯片禁令", "实体清单",
        "美国GDP", "美国通胀", "美联储官员", "联邦基金利率"
    ]
    CHINA_POLICY_KEYWORDS = [
        "央行", "人民银行", "降准", "降息", "LPR", "MLF", "逆回购", "买断式逆回购",
        "政治局", "国常会", "国务院", "财政部", "发改委", "工信部", "商务部",
        "证监会", "金融监管总局", "外汇局", "国资委", "八部门", "多部门", "部委",
        "特别国债", "超长期特别国债", "地方债", "化债", "财政赤字", "增量政策",
        "以旧换新", "消费补贴", "扩大内需", "新质生产力", "国九条", "平准基金",
        "社融", "M2", "中国CPI", "中国PPI", "制造业PMI", "统计局", "进出口",
        "印花税", "稳股市", "稳楼市", "降首付", "房贷利率", "存量房贷", "人民币汇率"
    ]
    GLOBAL_MACRO_KEYWORDS = [
        "欧央行", "欧洲央行", "日本央行", "英国央行", "OPEC", "欧佩克", "原油减产",
        "关税", "贸易战", "贸易协议", "地缘冲突", "中东局势", "停火", "制裁", "IMF", "世界银行"
    ]

    CATEGORY_RULES: List[Tuple[str, List[str]]] = [
        ("货币政策", ["降息", "加息", "降准", "LPR", "MLF", "美联储", "FOMC", "鲍威尔", "央行", "人民银行", "欧央行", "日本央行", "缩表", "点阵图", "利率决议", "流动性", "逆回购", "准备金"]),
        ("财政政策", ["财政部", "特别国债", "国债", "赤字", "化债", "减税", "退税", "消费补贴", "以旧换新", "专项债", "预算", "转移支付", "财政刺激"]),
        ("关税地缘", ["关税", "制裁", "实体清单", "出口管制", "贸易战", "贸易协议", "停火", "冲突", "地缘", "禁令", "反倾销", "反制"]),
        ("市场监管", ["证监会", "国九条", "IPO", "退市", "印花税", "平准基金", "回购", "分红", "融券", "量化监管", "险资入市", "中长期资金", "并购重组"]),
        ("宏观数据", ["CPI", "PCE", "PPI", "GDP", "PMI", "非农", "失业率", "社融", "M2", "进出口", "零售销售", "工业增加值", "通胀"]),
        ("产业政策", ["人工智能", "大模型", "算力", "半导体", "芯片", "低空经济", "商业航天", "机器人", "新能源", "光伏", "储能", "医药", "创新药", "消费", "房地产", "出海", "自主可控", "八部门", "多部门", "工信部", "发改委"]),
    ]

    SECTOR_MAP: List[Tuple[str, List[str]]] = [
        ("半导体/芯片", ["半导体", "芯片", "光刻机", "实体清单", "芯片禁令", "集成电路", "费城半导体"]),
        ("AI算力/科技", ["人工智能", "大模型", "算力", "云计算", "机器人", "数字经济", "鸿蒙", "量子"]),
        ("大金融/券商", ["证监会", "降准", "降息", "国九条", "印花税", "平准基金", "险资", "并购重组", "LPR"]),
        ("大消费/内需", ["消费", "以旧换新", "扩大内需", "文旅", "零售", "补贴", "生育", "餐饮"]),
        ("地产/基建", ["房地产", "楼市", "房贷", "化债", "专项债", "基建", "城市更新", "特别国债"]),
        ("新能源/锂电", ["新能源", "光伏", "风电", "储能", "锂电", "碳酸锂", "氢氧化锂", "电动车", "汽车"]),
        ("黄金/资源", ["黄金", "原油", "OPEC", "欧佩克", "有色", "稀土", "铜", "通胀", "地缘"]),
        ("出口链/出海", ["关税", "出海", "进出口", "外贸", "航运", "汇率", "人民币"]),
        ("医药/医疗", ["医药", "创新药", "医保", "集采", "医疗器械"]),
        ("高股息/红利", ["分红", "红利", "国企改革", "央企", "美债收益率", "防御"]),
    ]

    BULLISH_KWS = [
        "降息", "降准", "鸽派", "宽松", "支持", "鼓励", "加快", "推动", "补贴", "以旧换新",
        "特别国债", "扩大内需", "增持", "回购", "中长期资金", "稳股市", "稳楼市", "利好",
        "下调利率", "下调LPR", "停火", "达成协议", "取消关税", "低于预期"  # context checked below
    ]
    BEARISH_KWS = [
        "加息", "鹰派", "收紧", "加征关税", "关税壁垒", "制裁", "实体清单", "出口管制",
        "禁令", "冲突升级", "恶化", "违约", "收缩", "通胀反弹", "超预期通胀", "推迟降息", "暂停降息"
    ]

    # Key calendar titles that are always high priority even if star rating is lower
    CALENDAR_HIGH_PRIORITY_KWS = [
        "利率决议", "美联储", "FOMC", "鲍威尔", "CPI", "PCE", "非农", "失业率", "GDP",
        "PMI", "LPR", "MLF", "社融", "M2", "政治局", "国常会", "国新办", "陆家嘴",
        "休市", "关税", "OPEC", "欧洲央行", "日本央行", "初请失业金", "零售销售"
    ]

    CALENDAR_IMPACT_HINTS: List[Tuple[List[str], str]] = [
        (["利率决议", "FOMC", "美联储", "鲍威尔"], "全球流动性总闸门，直接影响美债收益率、汇率与A股成长股估值"),
        (["CPI", "PCE", "通胀"], "核心通胀指标，决定美联储/央行降息空间与节奏"),
        (["非农", "失业率", "初请失业金"], "美国就业韧性风向标，影响降息预期与美股风险偏好"),
        (["LPR", "MLF", "社融", "M2", "央行"], "中国货币信用周期核心观测点，直接影响A股权重、金融与顺周期"),
        (["PMI", "GDP", "工业增加值", "零售"], "宏观经济景气度锚，影响顺周期与核心资产盈利预期"),
        (["休市"], "外盘/港股休市窗口，北向/港股通或跨市场联动节奏变化"),
        (["发布会", "论坛", "会议", "峰会"], "政策与产业催化窗口，关注相关主题板块预期兑现"),
    ]

    @classmethod
    def _fetch_json(cls, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 4.5) -> Any:
        h = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        if headers:
            h.update(headers)
        req = urllib.request.Request(url, headers=h)
        raw = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", errors="ignore")
        return json.loads(raw)

    @classmethod
    def _fetch_cls_telegraphs(cls, category: str = "red", rn: int = 40) -> List[Dict[str, Any]]:
        params = {
            "app": "CailianpressWeb",
            "category": category,
            "last_time": int(time.time()),
            "os": "web",
            "refresh_type": "1",
            "rn": str(rn),
            "sv": "8.4.6"
        }
        sign_str = urlencode(params)
        params["sign"] = hashlib.md5(hashlib.sha1(sign_str.encode("utf-8")).hexdigest().encode("utf-8")).hexdigest()
        url = f"https://www.cls.cn/v1/roll/get_roll_list?{urlencode(params)}"
        data = cls._fetch_json(url, headers={"Referer": "https://www.cls.cn/telegraph"}, timeout=4.5)
        return (data.get("data") or {}).get("roll_data") or []

    @classmethod
    def classify_policy_item(cls, title: str, content: str, level: str = "C") -> Optional[Dict[str, Any]]:
        """
        Determine whether a news item is a persistent macro/policy catalyst worth keeping
        for 3-7 days, and classify its region, category, sentiment, affected sectors & TTL.
        Returns None if it's intraday noise or minor single-stock chatter.
        """
        full_text = f"{title} {content}".strip()
        if len(full_text) < 12:
            return None

        # Reject obvious intraday tape/chatter/digest noise
        if any(noise in title for noise in cls.NOISE_PATTERNS):
            return None

        has_foreign_cb = any(cb in full_text for cb in cls.FOREIGN_CENTRAL_BANKS)
        cn_check_text = full_text
        for cb in cls.FOREIGN_CENTRAL_BANKS:
            cn_check_text = cn_check_text.replace(cb, "")

        has_us = any(k in full_text for k in cls.US_KEYWORDS)
        has_cn = any(k in cn_check_text for k in cls.CHINA_POLICY_KEYWORDS)
        has_global = has_foreign_cb or any(k in full_text for k in cls.GLOBAL_MACRO_KEYWORDS)

        if not (has_us or has_cn or has_global):
            return None

        # Determine region (title takes precedence when clear)
        if has_foreign_cb and not any(k in title for k in ["中国", "央行", "发改委", "财政部", "八部门", "美联储"]):
            region = "全球"
        elif any(k in title for k in cls.US_KEYWORDS) and not any(k in title for k in ["中国", "商务部", "外交部", "中美"]):
            region = "美国"
        elif any(k in title for k in ["中国", "八部门", "多部门", "国务院", "政治局", "国常会", "财政部", "发改委", "工信部", "证监会", "人民银行"]):
            region = "中国"
        elif has_us and has_cn:
            region = "全球" if any(k in full_text for k in ["关税", "贸易", "谈判", "中美"]) else "中国"
        elif has_us:
            region = "美国"
        elif has_cn:
            region = "中国"
        else:
            region = "全球"

        # Determine category (check title first for higher precision, then full_text)
        category = "产业政策"
        matched_cat = False
        for cat_name, kws in cls.CATEGORY_RULES:
            if any(k in title for k in kws):
                category = cat_name
                matched_cat = True
                break
        if not matched_cat:
            for cat_name, kws in cls.CATEGORY_RULES:
                if any(k in full_text for k in kws):
                    category = cat_name
                    break

        # Determine sentiment (domain-aware)
        bull_hits = sum(1 for k in cls.BULLISH_KWS if k in full_text)
        bear_hits = sum(1 for k in cls.BEARISH_KWS if k in full_text)
        # Disambiguate "低于预期" for inflation vs growth
        if "低于预期" in full_text and any(k in full_text for k in ["CPI", "PCE", "通胀"]):
            bull_hits += 1
        elif "高于预期" in full_text and any(k in full_text for k in ["CPI", "PCE", "通胀"]):
            bear_hits += 2
        elif "低于预期" in full_text and any(k in full_text for k in ["GDP", "PMI", "社融", "零售"]):
            bear_hits += 1
            bull_hits = max(0, bull_hits - 1)

        if bull_hits > bear_hits:
            sentiment = "利好"
        elif bear_hits > bull_hits:
            sentiment = "利空"
        else:
            sentiment = "中性"

        # Map affected A-share sectors
        sectors: List[str] = []
        for sec_name, kws in cls.SECTOR_MAP:
            if any(k in full_text for k in kws):
                sectors.append(sec_name)
                if len(sectors) >= 3:
                    break
        if not sectors:
            if category in ("货币政策", "财政政策"):
                sectors = ["大盘宽基", "大金融/顺周期"]
            elif category == "关税地缘":
                sectors = ["出口链/自主可控", "黄金/防御"]
            else:
                sectors = ["大盘情绪"]

        # Importance & retention days
        importance = 4 if level in ("A", "B") else 3
        if any(k in full_text for k in ["政治局", "国常会", "美联储", "FOMC", "降息", "加息", "降准", "特别国债", "关税", "国九条", "LPR", "非农", "CPI", "PCE"]):
            importance = 5

        ttl_days = 7 if importance >= 5 else (5 if importance == 4 else 3)

        return {
            "region": region,
            "policy_category": category,
            "sentiment": sentiment,
            "affected_sectors": ",".join(sectors),
            "importance": importance,
            "ttl_days": ttl_days,
        }

    @classmethod
    def sync_policy_events(cls, db: Session, force_refresh: bool = False) -> int:
        """
        Fetch latest Cailianpress red + regular telegraphs, classify major China/US macro & policy
        events, and persist them into SQLite (7-day rolling memory).
        """
        now_ts = time.time()
        if not force_refresh and (now_ts - cls._last_policy_sync_ts < cls.POLICY_SYNC_TTL):
            return 0

        raw_items: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=2) as executor:
            f_red = executor.submit(cls._fetch_cls_telegraphs, "red", 40)
            f_all = executor.submit(cls._fetch_cls_telegraphs, "", 30)
            for fut in (f_red, f_all):
                try:
                    raw_items.extend(fut.result(timeout=5.0))
                except Exception as e:
                    logger.warning(f"CLS policy telegraph fetch partial error: {e}")

        if not raw_items:
            return 0

        cls._last_policy_sync_ts = now_ts
        now_dt = bj_now()
        inserted = 0

        # Pre-load existing recent keys & title prefixes to avoid duplicates
        existing_rows = db.query(MacroPolicyEvent.event_key, MacroPolicyEvent.title).filter(
            MacroPolicyEvent.expires_at >= now_dt - datetime.timedelta(days=1)
        ).all()
        existing_keys = {r[0] for r in existing_rows}
        existing_prefixes = {re.sub(r"\s+", "", r[1])[:22] for r in existing_rows if r[1]}

        seen_batch_ids = set()
        for item in raw_items:
            item_id = item.get("id")
            if item_id in seen_batch_ids:
                continue
            seen_batch_ids.add(item_id)

            raw_content = (item.get("content") or "").strip()
            raw_content = re.sub(r"^【[^】]+】", lambda m: m.group(0), raw_content)
            title = (item.get("title") or "").strip()
            if not title:
                # Extract bracketed headline if present
                m = re.match(r"【([^】]{4,80})】", raw_content)
                title = m.group(1).strip() if m else (raw_content[:60] + ("..." if len(raw_content) > 60 else ""))

            level = str(item.get("level") or "C").upper()
            meta = cls.classify_policy_item(title, raw_content, level=level)
            if not meta:
                continue

            event_key = f"cls_{item_id}" if item_id else f"cls_{hashlib.md5(title.encode('utf-8')).hexdigest()[:16]}"
            norm_prefix = re.sub(r"\s+", "", title)[:22]
            if event_key in existing_keys or norm_prefix in existing_prefixes:
                continue

            ctime = item.get("ctime")
            if ctime:
                pub_dt = datetime.datetime.fromtimestamp(
                    int(ctime), datetime.timezone(datetime.timedelta(hours=8))
                ).replace(tzinfo=None)
            else:
                pub_dt = now_dt

            exp_dt = pub_dt + datetime.timedelta(days=meta["ttl_days"])
            if exp_dt < now_dt:
                continue

            summary = raw_content[:260] + ("..." if len(raw_content) > 260 else "")
            ev = MacroPolicyEvent(
                event_key=event_key,
                title=title[:280],
                summary=summary,
                region=meta["region"],
                policy_category=meta["policy_category"],
                sentiment=meta["sentiment"],
                affected_sectors=meta["affected_sectors"],
                importance=meta["importance"],
                source="财联社重磅" if level in ("A", "B") else "财联社电报",
                url=f"https://www.cls.cn/detail/{item_id}" if item_id else "https://www.cls.cn/telegraph",
                published_at=pub_dt,
                expires_at=exp_dt,
                is_pinned=False,
                is_manual=False,
                created_at=now_dt,
            )
            db.add(ev)
            existing_keys.add(event_key)
            existing_prefixes.add(norm_prefix)
            inserted += 1

        if inserted > 0:
            try:
                db.commit()
                logger.info(f"Persisted {inserted} new macro policy events into memory bank.")
            except Exception as e:
                db.rollback()
                logger.warning(f"Failed committing macro policy events: {e}")
                inserted = 0

        return inserted

    @classmethod
    def _compute_surprise_tag(cls, actual: Optional[str], consensus: Optional[str], event_type: str) -> str:
        if event_type != "DATA":
            return "日程事件"
        if not actual or actual in ("--", "-", "待公布", "None", "nan"):
            return "待公布"
        if not consensus or consensus in ("--", "-", "None", "nan"):
            return "已公布"
        try:
            a_num = float(re.sub(r"[^0-9.\-+]", "", str(actual)))
            c_num = float(re.sub(r"[^0-9.\-+]", "", str(consensus)))
            if abs(a_num - c_num) < 1e-6:
                return "符合预期"
            return "高于预期" if a_num > c_num else "低于预期"
        except Exception:
            return "已公布"

    @classmethod
    def _infer_calendar_impact_note(cls, title: str, country: str) -> str:
        for kws, note in cls.CALENDAR_IMPACT_HINTS:
            if any(k in title for k in kws):
                return note
        if country == "美国":
            return "美国宏观经济数据，关注对美联储政策预期与美债收益率的影响"
        if country == "中国":
            return "中国宏观/政策事件，关注对A股大盘情绪与对应行业板块催化"
        return "主要经济体宏观事件，关注跨市场溢出影响"

    @classmethod
    def _is_relevant_calendar_event(cls, country: str, title: str, star: int, event_type: str) -> bool:
        focus_countries = {"中国", "美国", "中国香港", "香港", "欧元区", "日本", "全球", "英国"}
        if country not in focus_countries:
            return False
        if event_type == "HOLIDAY":
            return country in ("中国", "美国", "中国香港", "香港")
        if any(k in title for k in cls.CALENDAR_HIGH_PRIORITY_KWS):
            return True
        if country in ("中国", "美国") and star >= 3:
            return True
        if star >= 4:
            return True
        return False

    @classmethod
    def _fetch_cls_calendar(cls) -> List[Dict[str, Any]]:
        url = "https://www.cls.cn/api/calendar/web/list?app=CailianpressWeb&flag=0&os=web&sv=7.7.5&token=&type=0"
        res = cls._fetch_json(url, headers={"Referer": "https://www.cls.cn/"}, timeout=5.0)
        days = res.get("data") or []
        parsed: List[Dict[str, Any]] = []
        for day_obj in days:
            day_str = str(day_obj.get("calendar_day") or "")[:10]
            for item in (day_obj.get("items") or []):
                cal_time = str(item.get("calendar_time") or "")
                hhmm = cal_time[11:16] if len(cal_time) >= 16 else "00:00"
                itype = item.get("type")
                if itype == 1 and isinstance(item.get("economic"), dict):
                    eco = item["economic"]
                    title = str(eco.get("title") or item.get("title") or "").strip()
                    country = str(eco.get("country") or "全球").strip()
                    star = int(eco.get("star") or 3)
                    prev_v = str(eco.get("previous") or "").strip() or None
                    cons_v = str(eco.get("consensus") or "").strip() or None
                    act_v = str(eco.get("actual") or "").strip() or None
                    ev_type = "DATA"
                elif itype == 2 and isinstance(item.get("event"), dict):
                    ev = item["event"]
                    title = str(ev.get("title") or item.get("title") or "").strip()
                    country = str(ev.get("country") or "中国").strip()
                    star = int(ev.get("star") or 4)
                    prev_v = cons_v = act_v = None
                    ev_type = "EVENT"
                elif itype == 3 and isinstance(item.get("holiday"), dict):
                    hol = item["holiday"]
                    title = str(hol.get("title") or item.get("title") or "").strip()
                    country = str(hol.get("country") or "全球").strip()
                    star = 4
                    prev_v = cons_v = act_v = None
                    ev_type = "HOLIDAY"
                else:
                    continue

                if not title or not day_str:
                    continue
                if not cls._is_relevant_calendar_event(country, title, star, ev_type):
                    continue
                parsed.append({
                    "event_date": day_str,
                    "event_time": hhmm,
                    "country": country,
                    "event_type": ev_type,
                    "title": title[:280],
                    "importance": max(1, min(5, star)),
                    "previous_val": prev_v,
                    "consensus_val": cons_v,
                    "actual_val": act_v,
                    "source": "财联社日历",
                })
        return parsed

    @classmethod
    def _fetch_baidu_calendar(cls) -> List[Dict[str, Any]]:
        today = bj_now().date()
        start_str = (today - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        end_str = (today + datetime.timedelta(days=6)).strftime("%Y-%m-%d")
        url = (
            f"https://finance.pae.baidu.com/api/financecalendar"
            f"?start_date={start_str}&end_date={end_str}&market=&cate=economic_data&rn=150&pn=0&finClientType=pc"
        )
        res = cls._fetch_json(url, timeout=5.0)
        days = res.get("Result") or []
        parsed: List[Dict[str, Any]] = []
        if not isinstance(days, list):
            return parsed

        for day_obj in days:
            for item in (day_obj.get("list") or []):
                day_str = str(item.get("date") or day_obj.get("date") or "")[:10]
                hhmm = str(item.get("time") or "00:00")[:5]
                country = str(item.get("region") or "全球").strip()
                title = str(item.get("title") or "").strip()
                try:
                    star = int(item.get("star") or 1)
                except Exception:
                    star = 1
                if not title or not day_str:
                    continue
                if not cls._is_relevant_calendar_event(country, title, star, "DATA"):
                    continue
                prev_v = str(item.get("formerVal") or "").strip() or None
                cons_v = str(item.get("indicateVal") or "").strip() or None
                act_v = str(item.get("pubVal") or "").strip() or None
                parsed.append({
                    "event_date": day_str,
                    "event_time": hhmm,
                    "country": country,
                    "event_type": "DATA",
                    "title": title[:280],
                    "importance": max(1, min(5, star)),
                    "previous_val": prev_v,
                    "consensus_val": cons_v,
                    "actual_val": act_v,
                    "source": "百度股市通",
                })
        return parsed

    @classmethod
    def sync_economic_calendar(cls, db: Session, force_refresh: bool = False) -> int:
        """
        Concurrently fetch China/US/Global economic calendar from CLS Calendar + Baidu Gushitong
        and upsert into SQLite for fast retrieval & 48h window alerts.
        """
        now_ts = time.time()
        if not force_refresh and (now_ts - cls._last_calendar_sync_ts < cls.CALENDAR_SYNC_TTL):
            return 0

        cls_items: List[Dict[str, Any]] = []
        baidu_items: List[Dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=2) as executor:
            f_cls = executor.submit(cls._fetch_cls_calendar)
            f_bd = executor.submit(cls._fetch_baidu_calendar)
            try:
                cls_items = f_cls.result(timeout=5.5)
            except Exception as e:
                logger.warning(f"CLS calendar fetch error: {e}")
            try:
                baidu_items = f_bd.result(timeout=5.5)
            except Exception as e:
                logger.warning(f"Baidu calendar fetch error: {e}")

        merged = cls_items + baidu_items
        if not merged:
            return 0

        cls._last_calendar_sync_ts = now_ts
        now_dt = bj_now()
        upserted = 0

        # Deduplicate by (date, country, normalized title)
        deduped: Dict[str, Dict[str, Any]] = {}
        for item in merged:
            norm_title = re.sub(r"[\s\(\)（）%]+", "", item["title"])[:32]
            key = f"{item['event_date']}|{item['country']}|{norm_title}"
            if key not in deduped:
                deduped[key] = item
            else:
                # Merge actual/consensus if missing in existing
                cur = deduped[key]
                if not cur.get("actual_val") and item.get("actual_val"):
                    cur["actual_val"] = item["actual_val"]
                if not cur.get("consensus_val") and item.get("consensus_val"):
                    cur["consensus_val"] = item["consensus_val"]
                if not cur.get("previous_val") and item.get("previous_val"):
                    cur["previous_val"] = item["previous_val"]
                cur["importance"] = max(cur["importance"], item["importance"])

        existing_map = {
            row.event_key: row
            for row in db.query(EconomicCalendarEvent).filter(
                EconomicCalendarEvent.event_date >= (now_dt.date() - datetime.timedelta(days=2)).strftime("%Y-%m-%d")
            ).all()
        }

        for key, item in deduped.items():
            surprise = cls._compute_surprise_tag(item.get("actual_val"), item.get("consensus_val"), item["event_type"])
            impact_note = cls._infer_calendar_impact_note(item["title"], item["country"])
            if key in existing_map:
                row = existing_map[key]
                row.event_time = item["event_time"] or row.event_time
                row.importance = max(row.importance or 1, item["importance"])
                if item.get("previous_val"):
                    row.previous_val = item["previous_val"]
                if item.get("consensus_val"):
                    row.consensus_val = item["consensus_val"]
                if item.get("actual_val"):
                    row.actual_val = item["actual_val"]
                row.surprise_tag = surprise
                row.impact_note = impact_note
                row.updated_at = now_dt
            else:
                row = EconomicCalendarEvent(
                    event_key=key[:155],
                    event_date=item["event_date"],
                    event_time=item["event_time"],
                    country=item["country"],
                    event_type=item["event_type"],
                    title=item["title"],
                    importance=item["importance"],
                    previous_val=item.get("previous_val"),
                    consensus_val=item.get("consensus_val"),
                    actual_val=item.get("actual_val"),
                    surprise_tag=surprise,
                    impact_note=impact_note,
                    source=item["source"],
                    updated_at=now_dt,
                )
                db.add(row)
                upserted += 1

        try:
            # Prune old calendar rows (>14 days ago)
            cutoff = (now_dt.date() - datetime.timedelta(days=14)).strftime("%Y-%m-%d")
            db.query(EconomicCalendarEvent).filter(EconomicCalendarEvent.event_date < cutoff).delete(synchronize_session=False)
            db.commit()
        except Exception as e:
            db.rollback()
            logger.warning(f"Failed saving economic calendar events: {e}")

        return upserted

    @classmethod
    def get_active_policy_events(cls, db: Session, limit: int = 15, days: int = 7) -> List[Dict[str, Any]]:
        now_dt = bj_now()
        since_dt = now_dt - datetime.timedelta(days=days)
        rows = (
            db.query(MacroPolicyEvent)
            .filter(
                (MacroPolicyEvent.is_pinned == True)
                | ((MacroPolicyEvent.expires_at >= now_dt) & (MacroPolicyEvent.published_at >= since_dt))
            )
            .order_by(
                desc(MacroPolicyEvent.is_pinned),
                desc(MacroPolicyEvent.importance),
                desc(MacroPolicyEvent.published_at),
            )
            .limit(limit)
            .all()
        )
        return [
            {
                "id": r.id,
                "title": r.title,
                "summary": r.summary or r.title,
                "region": r.region,
                "policy_category": r.policy_category,
                "sentiment": r.sentiment,
                "affected_sectors": [s.strip() for s in (r.affected_sectors or "").split(",") if s.strip()],
                "importance": r.importance,
                "source": r.source,
                "url": r.url,
                "published_at": r.published_at.strftime("%Y-%m-%d %H:%M") if r.published_at else "",
                "published_date": r.published_at.strftime("%m-%d") if r.published_at else "",
                "is_pinned": bool(r.is_pinned),
                "is_manual": bool(r.is_manual),
            }
            for r in rows
        ]

    @classmethod
    def get_upcoming_calendar_events(cls, db: Session, limit: int = 20) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Return (all_calendar_items, next_48h_high_impact_alerts)."""
        now_dt = bj_now()
        today = now_dt.date()
        start_str = (today - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        end_str = (today + datetime.timedelta(days=6)).strftime("%Y-%m-%d")
        next_48h_end = (today + datetime.timedelta(days=2)).strftime("%Y-%m-%d")
        today_str = today.strftime("%Y-%m-%d")

        rows = (
            db.query(EconomicCalendarEvent)
            .filter(
                EconomicCalendarEvent.event_date >= start_str,
                EconomicCalendarEvent.event_date <= end_str,
            )
            .order_by(
                EconomicCalendarEvent.event_date.asc(),
                desc(EconomicCalendarEvent.importance),
                EconomicCalendarEvent.event_time.asc(),
            )
            .limit(limit * 2)
            .all()
        )

        # Keep highest-signal items first while preserving chronological readability
        items: List[Dict[str, Any]] = []
        alerts_48h: List[Dict[str, Any]] = []

        for r in rows:
            ev_date_obj = datetime.datetime.strptime(r.event_date, "%Y-%m-%d").date()
            delta_days = (ev_date_obj - today).days
            if delta_days < 0:
                day_badge = "昨日"
            elif delta_days == 0:
                day_badge = "今日"
            elif delta_days == 1:
                day_badge = "明日"
            else:
                day_badge = f"{delta_days}天后"

            is_imminent = (today_str <= r.event_date <= next_48h_end) and (r.importance >= 4) and (r.country in ("中国", "美国", "全球", "中国香港", "香港"))
            if is_imminent and r.surprise_tag in ("待公布", "日程事件"):
                is_imminent_alert = True
            else:
                is_imminent_alert = False

            obj = {
                "id": r.id,
                "event_date": r.event_date,
                "event_time": r.event_time,
                "day_badge": day_badge,
                "country": r.country,
                "event_type": r.event_type,
                "title": r.title,
                "importance": r.importance,
                "previous_val": r.previous_val,
                "consensus_val": r.consensus_val,
                "actual_val": r.actual_val,
                "surprise_tag": r.surprise_tag,
                "impact_note": r.impact_note,
                "source": r.source,
                "is_imminent": is_imminent_alert,
            }
            items.append(obj)
            if is_imminent_alert:
                alerts_48h.append(obj)

        # Sort so today/future come before yesterday, capped at limit
        today_future = [x for x in items if x["event_date"] >= today_str]
        yesterday = [x for x in items if x["event_date"] < today_str]
        ordered = (today_future[:limit] + yesterday[:4])[:limit]
        return ordered, alerts_48h[:5]

    @classmethod
    def compute_composite_macro_regime(
        cls,
        global_sentiment: Optional[Dict[str, Any]],
        policy_events: List[Dict[str, Any]],
        alerts_48h: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Unified Macro Risk-Regime State Machine combining:
        1. Global Cross-Market & FX/US10Y Score (Phase 1)
        2. 7-Day China/US Policy Memory Bias (Phase 2)
        3. Upcoming 48h High-Impact Economic Calendar Risk Window (Phase 2)
        """
        base_global_score = float((global_sentiment or {}).get("score", 50))
        has_global = (global_sentiment or {}).get("regime", "UNKNOWN") != "UNKNOWN"

        # Calculate policy score (-15 to +15 adjustment)
        policy_delta = 0.0
        bull_count = 0
        bear_count = 0
        for ev in policy_events[:10]:
            weight = 2.8 if ev.get("is_pinned") else (2.2 if ev.get("importance", 3) >= 5 else 1.4)
            sent = ev.get("sentiment", "中性")
            if sent == "利好":
                policy_delta += weight
                bull_count += 1
            elif sent == "利空":
                policy_delta -= weight * 1.15
                bear_count += 1

        policy_delta = max(-15.0, min(15.0, policy_delta))
        if policy_delta >= 3.0:
            policy_bias = "偏暖"
        elif policy_delta <= -3.0:
            policy_bias = "偏空"
        else:
            policy_bias = "中性"

        # Upcoming 48h macro event risk caution
        high_data_alerts = [a for a in alerts_48h if a.get("event_type") == "DATA" or any(k in a.get("title", "") for k in ["利率决议", "美联储", "FOMC", "CPI", "PCE", "非农", "LPR", "休市"])]
        event_caution_penalty = min(8.0, len(high_data_alerts) * 3.0)

        composite_score = int(round(max(0.0, min(100.0, (base_global_score if has_global else 50.0) + policy_delta - event_caution_penalty))))

        if composite_score >= 62:
            regime = "RISK_ON"
            label = "综合宏观偏暖 · 顺势进攻"
            position_guidance = "宏观外盘与政策面整体偏暖，建议总仓位维持 55%~75%，围绕政策催化与景气主线顺势操作。"
        elif composite_score <= 38:
            regime = "RISK_OFF"
            label = "综合宏观承压 · 防御控仓"
            position_guidance = "外盘或政策存在明显压制，建议总仓位收紧至 25%~45%，严禁追高，优先配置高股息红利/宽基ETF或现金防守。"
        else:
            regime = "NEUTRAL"
            label = "宏观震荡分化 · 结构轮动"
            position_guidance = "外盘与政策信号交织分化，建议总仓位控制在 45%~60%，去弱留强、低吸不追高。"

        event_window_warning = None
        if high_data_alerts:
            top_names = "、".join([f"{a['day_badge']} {a['country']}{a['title'][:18]}" for a in high_data_alerts[:2]])
            event_window_warning = f"未来48小时存在重磅宏观日程（{top_names}），警惕预期差引发的短线剧烈波动，临近公布前适度控制短线高弹性仓位。"

        return {
            "regime": regime,
            "label": label,
            "score": composite_score,
            "global_score": int(round(base_global_score)),
            "policy_bias": policy_bias,
            "policy_counts": {"bullish": bull_count, "bearish": bear_count, "total": len(policy_events)},
            "event_window_warning": event_window_warning,
            "upcoming_alert_count": len(high_data_alerts),
            "position_guidance": position_guidance,
        }

    @classmethod
    def get_macro_intelligence_snapshot(
        cls,
        global_sentiment: Optional[Dict[str, Any]] = None,
        force_refresh: bool = False,
        db: Optional[Session] = None,
    ) -> Dict[str, Any]:
        """Main entrypoint used by MarketDataService & API routes."""
        owns_session = db is None
        session = db or SessionLocal()
        try:
            cls.sync_policy_events(session, force_refresh=force_refresh)
            cls.sync_economic_calendar(session, force_refresh=force_refresh)

            policies = cls.get_active_policy_events(session, limit=15, days=7)
            calendar_items, alerts_48h = cls.get_upcoming_calendar_events(session, limit=18)
            macro_regime = cls.compute_composite_macro_regime(global_sentiment, policies, alerts_48h)

            return {
                "policy_events": policies,
                "economic_calendar": calendar_items,
                "upcoming_alerts": alerts_48h,
                "macro_regime": macro_regime,
            }
        except Exception as e:
            logger.error(f"Error building macro intelligence snapshot: {e}")
            return {
                "policy_events": [],
                "economic_calendar": [],
                "upcoming_alerts": [],
                "macro_regime": cls.compute_composite_macro_regime(global_sentiment, [], []),
            }
        finally:
            if owns_session:
                session.close()

    @classmethod
    def add_manual_policy_event(
        cls,
        db: Session,
        title: str,
        summary: Optional[str] = None,
        region: str = "中国",
        policy_category: str = "产业政策",
        sentiment: str = "中性",
        affected_sectors: Optional[str] = None,
        importance: int = 5,
        valid_days: int = 14,
        is_pinned: bool = True,
    ) -> MacroPolicyEvent:
        now_dt = bj_now()
        clean_title = title.strip()[:280]
        event_key = f"manual_{hashlib.md5(f'{clean_title}_{time.time()}'.encode('utf-8')).hexdigest()[:16]}"
        ev = MacroPolicyEvent(
            event_key=event_key,
            title=clean_title,
            summary=(summary or clean_title).strip()[:500],
            region=region or "中国",
            policy_category=policy_category or "产业政策",
            sentiment=sentiment or "中性",
            affected_sectors=(affected_sectors or "大盘情绪").strip()[:240],
            importance=max(1, min(5, int(importance or 5))),
            source="用户手动录入",
            url=None,
            published_at=now_dt,
            expires_at=now_dt + datetime.timedelta(days=max(1, min(60, int(valid_days or 14)))),
            is_pinned=bool(is_pinned),
            is_manual=True,
            created_at=now_dt,
        )
        db.add(ev)
        db.commit()
        db.refresh(ev)
        return ev
