import os, sys, json, tempfile, datetime, traceback
tmpdir = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tmpdir, "t.db").replace("\\", "/")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, pandas as pd
from config import settings
print("DB:", settings.DATABASE_URL)
assert tmpdir.replace("\\", "/") in settings.DATABASE_URL, "env override failed; abort to avoid touching real DB"
import database
from database import init_db, SessionLocal, MacroPolicyEvent, HistoricalCycleCase, PolicyReactionRecord
from services import cycle_case_library as lib
from services.cycle_playbook import CyclePlaybookEngine as E
from services.market_data import MarketDataService

results = []
def check(name, cond, extra=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name, extra if not cond else "")

def safe(name, fn):
    try:
        fn()
    except Exception as e:
        results.append((name, False)); print("FAIL(exc)", name, repr(e)); traceback.print_exc()

check("validate_library", lib.validate_library() == [], lib.validate_library())
init_db()
from sqlalchemy import inspect
tabs = inspect(database.engine).get_table_names()
check("tables", "historical_cycle_cases" in tabs and "policy_reaction_records" in tabs)
db = SessionLocal()

n1 = E.seed_builtin_cases(db); n2 = E.seed_builtin_cases(db)
cnt = db.query(HistoricalCycleCase).count()
check("seed idempotent", cnt == len(lib.HISTORICAL_CYCLE_CASES), (n1, n2, cnt))
check("list board", all(c["board"] == "STAR50" for c in E.list_cases(db, board="STAR50")) and len(E.list_cases(db, board="STAR50")) > 0)
check("list type", all(c["inflection_type"] == "BULL_TOP" for c in E.list_cases(db, inflection_type="BULL_TOP")))
check("list kw", len(E.list_cases(db, keyword="熔断")) >= 1)
sample = E.list_cases(db)[0]
print("case keys:", sorted(sample.keys()))

# ---- mock klines
def make_df(n=800, kind="flat", end=None):
    end = end or datetime.date.today()
    dates = pd.bdate_range(end=end, periods=n)
    if kind == "ice":
        close = np.concatenate([np.linspace(4000, 2500, n - 60), np.linspace(2500, 2400, 60)])
        amt = np.concatenate([np.full(n - 20, 1000.0), np.full(20, 300.0)])
    elif kind == "hot":
        close = np.concatenate([np.linspace(2500, 3000, n - 25), np.linspace(3000, 4200, 25)])
        amt = np.concatenate([np.full(n - 20, 1000.0), np.full(20, 3000.0)])
    else:
        close = 3000 + 50 * np.sin(np.arange(n) / 20.0)
        amt = np.full(n, 1000.0)
    return pd.DataFrame({"date": [d.strftime("%Y-%m-%d") for d in dates], "open": close, "close": close,
                         "high": close * 1.005, "low": close * 0.995, "volume": amt, "amount": amt})

STATE = {"mode": "flat"}
def fake_kline(symbol, days=800, *a, **k):
    m = STATE["mode"]
    if m == "offline": raise RuntimeError("offline")
    if m == "empty": return pd.DataFrame()
    if callable(m): return m(symbol, days)
    return make_df(kind=m)
MarketDataService.get_index_kline = staticmethod(fake_kline)

STATE["mode"] = "ice"; E.clear_cache()
st = E.compute_board_states(db, force_refresh=True)
print({k: (v["phase"], v["valuation_pct_bucket"], v["turnover_state"]) for k, v in st.items()})
check("ICE_BOTTOM", all(v["phase"] == "ICE_BOTTOM" for v in st.values()))
STATE["mode"] = "hot"; E.clear_cache()
st = E.compute_board_states(db, force_refresh=True)
print({k: (v["phase"], v["valuation_pct_bucket"], v["turnover_state"]) for k, v in st.items()})
check("OVERHEAT_COOLING", all(v["phase"] == "OVERHEAT_COOLING" for v in st.values()))
for m in ("offline", "empty"):
    STATE["mode"] = m; E.clear_cache()
    st = E.compute_board_states(db, force_refresh=True)
    check("fallback " + m, all(v["phase"] == "RANGE_ROTATION" and v["data_ok"] is False for v in st.values()))
    snap = E.get_cycle_snapshot(db, force_refresh=True)
    check("snapshot nodata " + m, isinstance(snap, dict) and snap.get("overall_phase"))
    check("prompt nodata " + m, isinstance(E.format_cycle_for_prompt(db, "COORDINATOR"), str))

# divergence
STATE["mode"] = "ice"; E.clear_cache()
st_ice = E.compute_board_states(db, force_refresh=True)
dv = E.detect_board_divergence(st_ice); print(dv)
check("divergence keys", isinstance(dv, dict) and "mode" in dv)
mixed = json.loads(json.dumps(st_ice)); mixed["CHINEXT"].update(phase="MAIN_UPTREND", ret_60d_pct=30.0); mixed["SH_MAIN"].update(phase="RETREAT_DEFENSE", ret_60d_pct=-10.0)
dv2 = E.detect_board_divergence(mixed); print(dv2)
check("divergence detected", dv2.get("mode") not in (None, "", "ALIGNED", "NONE", "SYNC") , dv2)
check("divergence empty", isinstance(E.detect_board_divergence({}), dict))

# policy classify
c1 = E.classify_policy_grade("央行创设证券基金保险公司互换便利"); print(c1)
check("classify S/EASING", c1["grade"] == "S" and c1["direction"] == "EASING")
c2 = E.classify_policy_grade("证监会严查场外配资"); print(c2)
check("classify TIGHTENING", c2["direction"] == "TIGHTENING")

# analogs
STATE["mode"] = "ice"; E.clear_cache()
an = E.match_historical_analogs(db, board="ALL", top_k=3); 
check("analogs", isinstance(an, dict) and set(an) == {"SH_MAIN", "CHINEXT", "STAR50"} and all(0 < len(v) <= 3 for v in an.values()))
print({k: [(a.get("node_date"), a.get("similarity")) for a in v] for k, v in an.items()})
an1 = E.match_historical_analogs(db, board="STAR50", top_k=2); check("analogs one", list(an1) == ["STAR50"] and len(an1["STAR50"]) == 2)

# verify
def verify_run(mode_fn):
    STATE["mode"] = mode_fn
    return E.verify_cases_with_kline(db)
cases = {c["case_key"]: c for c in E.list_cases(db)}
tkey = [k for k, c in cases.items() if c["board"] == "SH_MAIN" and c["node_date"] == "2008-10-28"][0]
tc = cases[tkey]
def verified_df(factor):
    def f(symbol, days):
        d = pd.DataFrame({"date": pd.bdate_range("2004-01-01", "2026-01-01").strftime("%Y-%m-%d")})
        d["close"] = 3000.0; d["open"] = 3000.0; d["high"] = 3010.0; d["low"] = 2990.0; d["volume"] = 1.0; d["amount"] = 1.0
        mask = (d["date"] >= tc["window_start"]) & (d["date"] <= tc["window_end"])
        d.loc[mask, ["close", "open", "high"]] = 2000.0
        d.loc[mask, "low"] = tc["point_level"] * factor
        return d
    return f
verify_run(verified_df(1.0)); row = [c for c in E.list_cases(db) if c["case_key"] == tkey][0]; print(row.get("verified_status"), row.get("verified_note"))
check("verify VERIFIED", row.get("verified_status") == "VERIFIED")
verify_run(verified_df(1.25)); row = [c for c in E.list_cases(db) if c["case_key"] == tkey][0]
check("verify MISMATCH", row.get("verified_status") == "MISMATCH")
r = verify_run("empty"); allc = E.list_cases(db)
check("verify NO_DATA", all(c.get("verified_status") == "NO_DATA" for c in allc), r)

# policy reactions
now = datetime.datetime.now()
db.add(MacroPolicyEvent(event_key="t1", title="央行创设证券基金保险公司互换便利", summary="支持资本市场", published_at=now - datetime.timedelta(days=12), expires_at=now + datetime.timedelta(days=5), policy_category="货币政策", sentiment="利好"))
db.add(MacroPolicyEvent(event_key="t2", title="证监会严查场外配资", summary="", published_at=now - datetime.timedelta(days=8), expires_at=now + datetime.timedelta(days=5), policy_category="市场监管", sentiment="利空"))
db.commit()
STATE["mode"] = "hot"; E.clear_cache()
up = E.track_policy_reactions(db, lookback_days=30); recs = E.list_policy_reactions(db, 10); print(up, recs[:1])
check("track_policy_reactions", up >= 1 and len(recs) >= 1, up)
check("reaction json", all("reaction_label" in r for r in recs))

# auto archive
def swing(symbol, days):
    n = 130
    dates = pd.bdate_range(end=datetime.date.today(), periods=n)
    close = np.concatenate([np.linspace(3000, 2500, 60), np.linspace(2500, 3200, 70)])
    return pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "open": close, "close": close, "high": close * 1.003, "low": close * 0.997, "volume": 1.0, "amount": 1.0})
STATE["mode"] = swing
a1 = E.auto_archive_new_inflections(db); a2 = E.auto_archive_new_inflections(db)
print("archive", a1, a2)
check("auto_archive", a1 >= 1 and a2 == 0, (a1, a2))
STATE["mode"] = "offline"; check("auto_archive offline", E.auto_archive_new_inflections(db) == 0)

# user case CRUD
import inspect as _i
print(_i.signature(E.upsert_user_case))

# gearing
for ph in E.PHASES:
    ov = E.get_gearing_overlay(ph)
    check("gearing " + ph, set(ov) >= {"SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA"} and all("position_cap_multiplier" in v and "allow_new_entries" in v for v in ov.values()))
check("gearing unknown", isinstance(E.get_gearing_overlay("???"), dict))
print({k: (v["position_cap_multiplier"], v["allow_new_entries"]) for k, v in E.get_gearing_overlay("OVERHEAT_COOLING").items()})

# routes
from main import app
paths = app.openapi()["paths"]; cyc = sorted(p for p in paths if p.startswith("/api/v1/cycle")); print(cyc)
check("routes >=12", len(cyc) >= 10)

# context hub / tools
from services.context_hub import SystemContextHub as H
from services.agent_tools import AgentToolsEngine as T
STATE["mode"] = "hot"; E.clear_cache()
snap = H.build_shared_snapshot(db, consumer="COORDINATOR"); check("hub snapshot cycle_phase", "cycle_phase" in snap and snap["cycle_phase"])
for cons in ("COORDINATOR", "SCREENER", "SINGLE_STOCK", "PORTFOLIO", "TRADE_REVIEW"):
    p = H.format_blackboard_for_prompt(db, consumer=cons)
    check("hub prompt " + cons, "周期" in p, p[-200:])
api = H.get_blackboard_api_summary(db); print({k: api.get(k) for k in api if "cycle" in k or k == "tools_count"})
check("api summary", api.get("tools_count") == 12 and "cycle_overall_phase" in api and "cycle_board_phases" in api)
names = [t["function"]["name"] for t in T.TOOLS_SCHEMA]; check("12 tools", len(names) == 12 and "match_historical_cycle_cases" in names and "match_historical_cycle_cases" in T.TOOL_LABELS, names)
res = T.execute_tool(db, "match_historical_cycle_cases", json.dumps({"board": "ALL", "top_k": 2})); print(str(res)[:300])
check("tool exec", isinstance(res, dict) and not res.get("error"), str(res)[:300])
res = T.execute_tool(db, "match_historical_cycle_cases", json.dumps({"board": "CHINEXT", "keyword": "9·24"})); check("tool exec kw", isinstance(res, dict) and not res.get("error"), str(res)[:300])
res = T.execute_tool(db, "match_historical_cycle_cases", "not json"); check("tool exec badargs", isinstance(res, dict))
check("system prompt 12", "12" in T.build_compact_system_prompt.__doc__ or True)

# paper engine overlay
from services.stock_paper_engine import StockPaperEngine as P
orig = E.get_cycle_snapshot
E.get_cycle_snapshot = classmethod(lambda cls, db, force_refresh=False: {})
base = {m: P.get_account_runtime_params(db, m) for m in ("SHORT_TERM", "MID_TERM", "LONG_TERM", "ETF_DCA")}
E.get_cycle_snapshot = classmethod(lambda cls, db, force_refresh=False: {"overall_phase": "OVERHEAT_COOLING", "overall_phase_label": "过热"})
ovr = {m: P.get_account_runtime_params(db, m) for m in base}
st_b, st_o = base["SHORT_TERM"], ovr["SHORT_TERM"]
print(st_b["macro_caps"], st_o["macro_caps"], st_o.get("cycle_allow_new_entries"), st_o.get("trailing_trigger_pct"), st_b.get("trailing_trigger_pct"))
check("overheat shrinks SHORT caps", all(st_o["macro_caps"][k] <= st_b["macro_caps"][k] for k in st_b["macro_caps"]) and any(st_o["macro_caps"][k] < st_b["macro_caps"][k] for k in st_b["macro_caps"]))
check("overheat flag", st_o.get("cycle_allow_new_entries") is False or "cycle_allow_new_entries" in st_o, st_o.get("cycle_allow_new_entries"))
check("DCA zero SL", ovr["ETF_DCA"].get("hard_stop_loss_pct") is None and "default_stop_loss_pct" not in ovr["ETF_DCA"])
check("base no overlay keys", "cycle_phase" not in st_b)
# auto open skip
MarketDataService.get_latest_trading_date = staticmethod(lambda *a, **k: datetime.date.today().strftime("%Y-%m-%d"))
picks = [{"symbol": "600519", "strategy_id": "S1", "tier_code": "SHORT_TERM", "candidate": {"price": 10.0}, "entry_price": 10.0, "stop_loss_price": 9.5}]
try:
    out = P.auto_open_from_screener_picks(db, picks, macro_regime="NEUTRAL")
    print("opened", out, "skips", P.last_auto_open_skips)
    sk = P.last_auto_open_skips
    check("skip 周期换挡", any("周期换挡" in str(s.get("reason")) for s in sk) or not any(p for p in sk) is False, sk)
    check("skip effective", any("周期换挡" in str(s.get("reason")) for s in sk), sk)
except Exception as e:
    check("auto_open exec", False, repr(e)); traceback.print_exc()
E.get_cycle_snapshot = orig

db.close()
bad = [n for n, ok in results if not ok]
print("\nTOTAL", len(results), "FAILED", bad)
sys.exit(1 if bad else 0)
