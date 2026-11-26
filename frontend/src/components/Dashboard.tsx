import React, { useEffect, useState, useMemo } from 'react';
import ReactECharts from 'echarts-for-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { 
  DollarSign, TrendingUp, TrendingDown, PieChart, ShieldAlert, Cpu, 
  Award, Globe, Flame, Newspaper, RefreshCw, AlertTriangle, ArrowUpRight, 
  ArrowDownRight, Target, Compass, Sparkles, ExternalLink, X,
  Calendar, Landmark, Pin, Trash2, Plus, Sunrise, Send
} from 'lucide-react';
import { PositionItem, WatchlistItem } from '../types';
import axios from 'axios';

interface DashboardProps {
  positions: PositionItem[];
  watchlists: WatchlistItem[];
  onTriggerAI: () => void;
  onSelectStock: (symbol: string) => void;
}

interface GlobalMarketItem {
  key: string;
  name: string;
  price: number;
  price_text?: string;
  pct_chg: string;
  pct_num: number;
  unit?: string;
  impact_hint?: string;
  change_bp?: number;
  change_bp_text?: string;
  source?: string;
}

interface GlobalMarketsData {
  us_indices: GlobalMarketItem[];
  china_proxy: GlobalMarketItem[];
  fx_rates_commodities: GlobalMarketItem[];
  sentiment?: {
    regime: 'RISK_ON' | 'NEUTRAL' | 'RISK_OFF' | 'UNKNOWN';
    label: string;
    score: number;
    summary: string;
  };
  updated_at?: string;
  status?: 'live' | 'partial' | 'stale' | 'unavailable';
  sources?: string[];
}

interface PolicyEventItem {
  id: number;
  title: string;
  summary: string;
  region: string;
  policy_category: string;
  sentiment: string;
  affected_sectors: string[];
  importance: number;
  source: string;
  url?: string;
  published_at: string;
  published_date: string;
  is_pinned: boolean;
  is_manual: boolean;
}

interface EconomicCalendarItem {
  id: number;
  event_date: string;
  event_time: string;
  day_badge: string;
  country: string;
  event_type: string;
  title: string;
  importance: number;
  previous_val?: string;
  consensus_val?: string;
  actual_val?: string;
  surprise_tag: string;
  impact_note?: string;
  source: string;
  is_imminent: boolean;
}

interface MacroRegimeData {
  regime: 'RISK_ON' | 'NEUTRAL' | 'RISK_OFF';
  label: string;
  score: number;
  global_score: number;
  policy_bias: string;
  policy_counts?: { bullish: number; bearish: number; total: number };
  event_window_warning?: string | null;
  upcoming_alert_count?: number;
  position_guidance: string;
}

export const Dashboard: React.FC<DashboardProps> = ({
  positions,
  watchlists,
  onTriggerAI,
  onSelectStock
}) => {
  const [macroData, setMacroData] = useState<{
    indices: { name: string; symbol: string; price: number; pct_chg: string; pct_num: number }[];
    hot_sectors: { name: string; pct_chg: string; pct_num: number }[];
    latest_news: string[];
    latest_news_detail?: {
      id: string | number;
      title: string;
      content: string;
      time: string;
      date: string;
      level: string;
      is_important: boolean;
      source: string;
      url: string;
    }[];
    global_markets?: GlobalMarketsData;
    policy_events?: PolicyEventItem[];
    economic_calendar?: EconomicCalendarItem[];
    upcoming_alerts?: EconomicCalendarItem[];
    macro_regime?: MacroRegimeData;
    meta?: { updated_at: string; status: 'live' | 'partial_fallback'; fallback_sections: string[] };
  } | null>(null);
  const [macroError, setMacroError] = useState(false);
  const [isTelegraphModalOpen, setIsTelegraphModalOpen] = useState(false);
  const [isRefreshingNews, setIsRefreshingNews] = useState(false);
  const [telegraphFilter, setTelegraphFilter] = useState<'all' | 'important'>('all');
  const [intelTab, setIntelTab] = useState<'telegraph' | 'policy' | 'calendar'>('telegraph');
  const [isPolicyModalOpen, setIsPolicyModalOpen] = useState(false);
  const [isSubmittingPolicy, setIsSubmittingPolicy] = useState(false);
  const [isBriefingModalOpen, setIsBriefingModalOpen] = useState(false);
  const [briefingContent, setBriefingContent] = useState('');
  const [briefingMeta, setBriefingMeta] = useState<{ generated_at?: string; provider_model?: string; input_summary?: string } | null>(null);
  const [isGeneratingBriefing, setIsGeneratingBriefing] = useState(false);
  const [isPushingBriefing, setIsPushingBriefing] = useState(false);
  const [pushBriefingMsg, setPushBriefingMsg] = useState<string | null>(null);
  const [newPolicy, setNewPolicy] = useState({
    title: '',
    summary: '',
    region: '中国',
    policy_category: '货币政策',
    sentiment: '利好',
    affected_sectors: '',
    valid_days: 14,
  });

  useEffect(() => {
    fetchMacro();
  }, []);

  const fetchMacro = async (force: any = false) => {
    const isForce = force === true;
    try {
      if (isForce) setIsRefreshingNews(true);
      const url = isForce ? '/api/v1/stocks/market-macro?force_refresh=true' : '/api/v1/stocks/market-macro';
      const res = await axios.get(url);
      setMacroData(res.data);
      setMacroError(false);
    } catch (err) {
      console.error('Failed to fetch market macro data:', err);
      setMacroError(true);
    } finally {
      if (isForce) setIsRefreshingNews(false);
    }
  };

  const handleCreatePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newPolicy.title.trim()) return;
    try {
      setIsSubmittingPolicy(true);
      await axios.post('/api/v1/stocks/macro-policies', {
        ...newPolicy,
        importance: 5,
        is_pinned: true,
      });
      setIsPolicyModalOpen(false);
      setNewPolicy({
        title: '',
        summary: '',
        region: '中国',
        policy_category: '货币政策',
        sentiment: '利好',
        affected_sectors: '',
        valid_days: 14,
      });
      setIntelTab('policy');
      await fetchMacro(false);
    } catch (err) {
      console.error('Failed to create manual policy event:', err);
    } finally {
      setIsSubmittingPolicy(false);
    }
  };

  const handleTogglePinPolicy = async (eventId: number) => {
    try {
      await axios.patch(`/api/v1/stocks/macro-policies/${eventId}/pin`);
      await fetchMacro(false);
    } catch (err) {
      console.error('Failed to toggle pin:', err);
    }
  };

  const handleDeletePolicy = async (eventId: number) => {
    try {
      await axios.delete(`/api/v1/stocks/macro-policies/${eventId}`);
      await fetchMacro(false);
    } catch (err) {
      console.error('Failed to delete policy event:', err);
    }
  };

  const openBriefingModal = async () => {
    setIsBriefingModalOpen(true);
    setPushBriefingMsg(null);
    if (!briefingContent) {
      try {
        const res = await axios.get('/api/v1/ai/reports/latest?report_type=PREMARKET_BRIEFING');
        if (res.data?.report?.content_md) {
          setBriefingContent(res.data.report.content_md);
          setBriefingMeta({
            generated_at: res.data.report.generated_at,
            provider_model: res.data.report.provider_model,
            input_summary: res.data.report.input_summary,
          });
        }
      } catch (err) {
        console.error('Failed to fetch latest premarket briefing:', err);
      }
    }
  };

  const handleGenerateBriefing = async () => {
    try {
      setIsGeneratingBriefing(true);
      setPushBriefingMsg(null);
      setBriefingContent('');
      setBriefingMeta({ generated_at: '实时生成中...' });

      const resp = await fetch('/api/v1/ai/premarket-briefing/stream', { method: 'POST' });
      if (!resp.ok || !resp.body) {
        setBriefingContent('生成盘前早报失败，请检查后端服务状态。');
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let acc = '';
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        acc += decoder.decode(value, { stream: true });
        setBriefingContent(acc);
      }
      setBriefingMeta({
        generated_at: new Date().toLocaleString('zh-CN', { hour12: false }),
        input_summary: '实时生成（已保存至历史报告）',
      });
    } catch (err) {
      console.error('Failed to generate premarket briefing:', err);
      setBriefingContent('生成盘前早报时发生网络异常，请稍后重试。');
    } finally {
      setIsGeneratingBriefing(false);
    }
  };

  const handlePushBriefingToWechat = async () => {
    if (!briefingContent.trim()) return;
    try {
      setIsPushingBriefing(true);
      setPushBriefingMsg(null);
      const res = await axios.post('/api/v1/ai/push-review', {
        title: `🌅 A股盘前外盘与政策早报 (${new Date().toLocaleDateString('zh-CN')})`,
        content_md: briefingContent,
      });
      if (res.data?.status === 'success') {
        setPushBriefingMsg('✅ 已推送至微信，请在手机查收');
      } else {
        setPushBriefingMsg(`⚠️ 推送结果：${res.data?.detail || '请检查微信推送配置'}`);
      }
    } catch (err: any) {
      setPushBriefingMsg(`⚠️ ${err?.response?.data?.detail || '推送失败，请先在设置中开启微信推送'}`);
    } finally {
      setIsPushingBriefing(false);
    }
  };

  // Financial calculations
  const totalCost = useMemo(() => positions.reduce((acc, item) => acc + item.total_cost, 0), [positions]);
  const totalValue = useMemo(() => positions.reduce((acc, item) => acc + item.current_value, 0), [positions]);
  const totalProfit = totalValue - totalCost;
  const totalProfitRatio = totalCost > 0 ? (totalProfit / totalCost) * 100 : 0;

  const winnerPositions = useMemo(() => positions.filter((p) => p.profit_loss > 0), [positions]);
  const loserPositions = useMemo(() => positions.filter((p) => p.profit_loss < 0), [positions]);

  // Daily profit calculations
  const totalTodayProfit = useMemo(() => {
    return positions.reduce((acc, item) => {
      if (item.today_profit_loss !== undefined) return acc + item.today_profit_loss;
      // Fallback: estimate from pct_chg
      const pct = parseFloat((item.pct_chg || '0').replace('%', '').replace('+', '')) || 0;
      return acc + (item.current_value * (pct / 100));
    }, 0);
  }, [positions]);

  const totalTodayProfitPct = totalValue > 0 ? (totalTodayProfit / totalValue) * 100 : 0;

  // Sorted positions by today's performance
  const topMovers = useMemo(() => {
    const list = [...positions].filter(p => p.current_volume > 0);
    list.sort((a, b) => {
      const pctA = parseFloat((a.pct_chg || '0').replace('%', '').replace('+', '')) || 0;
      const pctB = parseFloat((b.pct_chg || '0').replace('%', '').replace('+', '')) || 0;
      return pctB - pctA;
    });
    return list;
  }, [positions]);

  // Strategy distribution
  const strategyStats = useMemo(() => {
    const map: Record<string, number> = {};
    positions.forEach((p) => {
      const tag = p.strategy_tag || '长线持有';
      map[tag] = (map[tag] || 0) + p.current_value;
    });
    return Object.entries(map).map(([name, value]) => ({ name, value: Math.round(value) }));
  }, [positions]);

  // Watchlist stocks near target buy price
  const actionableWatchlist = useMemo(() => {
    return watchlists
      .filter((w) => w.target_buy_price && w.current_price)
      .map((w) => {
        const diff = ((w.current_price! - w.target_buy_price!) / w.target_buy_price!) * 100;
        return { ...w, distancePct: diff };
      })
      .sort((a, b) => a.distancePct - b.distancePct)
      .slice(0, 6);
  }, [watchlists]);

  // ECharts Pie 1: Stock Market Value Allocation
  const stockPieOption = {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'item',
      backgroundColor: '#0F172A',
      borderColor: '#334155',
      textStyle: { color: '#F8FAFC', fontSize: 12 },
      formatter: '{b}: ¥{c} ({d}%)'
    },
    color: ['#6366F1', '#8B5CF6', '#EC4899', '#38BDF8', '#10B981', '#F59E0B', '#F43F5E', '#A855F7'],
    series: [
      {
        name: '持仓市值占比',
        type: 'pie',
        radius: ['45%', '72%'],
        avoidLabelOverlap: true,
        itemStyle: {
          borderRadius: 8,
          borderColor: '#0F172A',
          borderWidth: 2
        },
        label: {
          show: true,
          color: '#94A3B8',
          fontSize: 11,
          formatter: '{b}\n{d}%'
        },
        data: positions.map((p) => ({
          name: p.name,
          value: Math.round(p.current_value)
        }))
      }
    ]
  };

  // ECharts Pie 2: Strategy Tag Allocation
  const strategyPieOption = {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'item',
      backgroundColor: '#0F172A',
      borderColor: '#334155',
      textStyle: { color: '#F8FAFC', fontSize: 12 },
      formatter: '{b}: ¥{c} ({d}%)'
    },
    color: ['#38BDF8', '#818CF8', '#34D399', '#FBBF24', '#F87171'],
    series: [
      {
        name: '投资策略分布',
        type: 'pie',
        radius: ['45%', '72%'],
        avoidLabelOverlap: true,
        itemStyle: {
          borderRadius: 8,
          borderColor: '#0F172A',
          borderWidth: 2
        },
        label: {
          show: true,
          color: '#94A3B8',
          fontSize: 11,
          formatter: '{b}\n{d}%'
        },
        data: strategyStats
      }
    ]
  };

  return (
    <div className="space-y-6">
      {/* 1. Market Macro & News Bar */}
      <div className="surface-card rounded-2xl p-4 sm:p-5 space-y-4">
        <div className="flex flex-col md:flex-row items-start md:items-center justify-between gap-3 border-b border-slate-800/80 pb-3">
          <div className="flex items-center space-x-2">
            <div className="p-1.5 bg-indigo-950/80 border border-indigo-700/50 rounded-lg text-indigo-400">
              <Globe className="w-4 h-4" />
            </div>
            <h2 className="text-sm font-bold text-slate-100">大盘全景、全球外盘与中美宏观政策</h2>
            <span className={`px-2 py-0.5 text-[10px] border rounded-full font-mono ${
              macroData?.meta?.status === 'partial_fallback' 
                ? 'bg-amber-950/60 text-amber-300 border-amber-800/60' 
                : 'bg-emerald-950/60 text-emerald-300 border-emerald-800/60'
            }`}>
              {macroData?.meta?.status === 'partial_fallback' ? '部分演示数据' : '实时行情'}
            </span>
            {macroData?.macro_regime && (
              <span
                title={macroData.macro_regime.position_guidance}
                className={`px-2 py-0.5 text-[10px] border rounded-full font-semibold cursor-help ${
                  macroData.macro_regime.regime === 'RISK_ON'
                    ? 'bg-rose-950/60 text-rose-300 border-rose-700/60'
                    : macroData.macro_regime.regime === 'RISK_OFF'
                    ? 'bg-emerald-950/60 text-emerald-300 border-emerald-700/60'
                    : 'bg-indigo-950/60 text-indigo-300 border-indigo-700/60'
                }`}
              >
                🧭 {macroData.macro_regime.label} · {macroData.macro_regime.score}分 (政策:{macroData.macro_regime.policy_bias})
              </span>
            )}
          </div>
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <button
              onClick={openBriefingModal}
              className="px-2.5 py-1 rounded-lg bg-amber-950/60 hover:bg-amber-900/70 text-amber-200 border border-amber-700/50 flex items-center gap-1 font-semibold transition-colors"
              title="查看或生成今日盘前外盘、中美政策与持仓应对早报（交易日08:35自动生成推送）"
            >
              <Sunrise className="w-3.5 h-3.5 text-amber-400" />
              <span>盘前早报</span>
            </button>
            {macroData?.meta?.updated_at && <span className="hidden sm:inline">更新于 {macroData.meta.updated_at}</span>}
            <button onClick={() => fetchMacro(true)} className="p-1 text-slate-400 hover:text-indigo-300 rounded" title="强制刷新全市场与外盘数据">
              <RefreshCw className={`w-3.5 h-3.5 ${isRefreshingNews ? 'animate-spin text-indigo-400' : ''}`} />
            </button>
          </div>
        </div>

        {macroData?.macro_regime?.event_window_warning && (
          <div className="flex items-center justify-between gap-2 rounded-xl border border-amber-700/50 bg-amber-950/35 px-3 py-2 text-xs text-amber-200">
            <div className="flex items-center gap-2">
              <Calendar className="w-4 h-4 shrink-0 text-amber-400" />
              <span>{macroData.macro_regime.event_window_warning}</span>
            </div>
            <button
              onClick={() => setIntelTab('calendar')}
              className="text-[11px] font-semibold text-amber-300 hover:text-amber-100 whitespace-nowrap underline"
            >
              查看日历
            </button>
          </div>
        )}

        {macroData?.meta?.status === 'partial_fallback' && (
          <div className="flex items-center gap-2 rounded-xl border border-amber-800/50 bg-amber-950/35 px-3 py-2 text-xs text-amber-200">
            <AlertTriangle className="w-4 h-4 shrink-0 text-amber-400" />
            <span>“{macroData.meta.fallback_sections.join('、')}”暂不可用，已显示演示内容；请勿将该部分作为交易依据。</span>
          </div>
        )}

        {macroError && (
          <div className="flex items-center justify-between rounded-xl border border-red-900/60 bg-red-950/30 px-3 py-2 text-xs text-red-200">
            <span>市场数据加载失败，请检查网络连接。</span>
            <button onClick={fetchMacro} className="font-semibold text-red-100 hover:text-white">重试</button>
          </div>
        )}

        {/* Indices Tickers */}
        {macroData && (
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            {macroData.indices.map((idx) => {
              const isUp = idx.pct_num >= 0;
              return (
                <div key={idx.name} className="bg-slate-950/80 border border-slate-800/90 rounded-xl p-3 flex flex-col justify-between hover:border-slate-700 transition-colors">
                  <span className="text-[11px] font-semibold text-slate-400">{idx.name}</span>
                  <div className="flex items-baseline justify-between mt-1">
                    <span className="text-sm sm:text-base font-bold font-mono text-slate-100">{idx.price.toFixed(2)}</span>
                    <span className={`text-xs font-mono font-bold flex items-center ${isUp ? 'text-rose-400' : 'text-emerald-400'}`}>
                      {idx.pct_chg}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* Global Cross-Market, China Proxies & FX/Rates Strip */}
        {macroData?.global_markets && (
          (macroData.global_markets.us_indices?.length > 0 ||
            macroData.global_markets.china_proxy?.length > 0 ||
            macroData.global_markets.fx_rates_commodities?.length > 0) && (
            <div className="bg-slate-950/65 border border-slate-800/90 rounded-xl p-3 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-xs font-bold text-slate-200 flex items-center gap-1.5">
                    <Compass className="w-3.5 h-3.5 text-sky-400" />
                    全球外盘、中国资产先行风向标与汇率美债
                  </span>
                  {macroData.global_markets.sentiment && macroData.global_markets.sentiment.regime !== 'UNKNOWN' && (
                    <span
                      className={`px-2 py-0.5 text-[10px] font-semibold rounded-full border ${
                        macroData.global_markets.sentiment.regime === 'RISK_ON'
                          ? 'bg-rose-950/60 text-rose-300 border-rose-700/50'
                          : macroData.global_markets.sentiment.regime === 'RISK_OFF'
                          ? 'bg-emerald-950/60 text-emerald-300 border-emerald-700/50'
                          : 'bg-amber-950/50 text-amber-300 border-amber-700/50'
                      }`}
                    >
                      {macroData.global_markets.sentiment.label} · {macroData.global_markets.sentiment.score}分
                    </span>
                  )}
                </div>
                <span className="text-[10px] text-slate-500">
                  悬停指标可查看对 A 股传导说明 · 已同步注入 AI 诊断与选股
                </span>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-3 gap-2.5">
                {[
                  { title: '美股与科技映射', badge: 'text-sky-400', items: macroData.global_markets.us_indices || [] },
                  { title: '中概 / A50 / 港股先行', badge: 'text-indigo-400', items: macroData.global_markets.china_proxy || [] },
                  { title: '汇率 · 美债 · 大宗商品', badge: 'text-amber-400', items: macroData.global_markets.fx_rates_commodities || [] },
                ].map((group) => (
                  group.items.length > 0 && (
                    <div key={group.title} className="bg-slate-900/55 border border-slate-800/70 rounded-lg p-2 space-y-1.5">
                      <div className={`text-[10px] font-bold tracking-wide ${group.badge}`}>{group.title}</div>
                      <div className="grid grid-cols-2 gap-1.5">
                        {group.items.map((item) => {
                          const isUp = item.pct_num >= 0;
                          // For USDCNH and US10Y, rising usually means headwind for A-share growth, keep neutral-to-standard red/green for price move and show hint on hover
                          return (
                            <div
                              key={item.key}
                              title={item.impact_hint || item.name}
                              className="bg-slate-950/75 border border-slate-800/80 hover:border-slate-700 rounded-md px-2 py-1.5 flex flex-col justify-between transition-colors cursor-help"
                            >
                              <div className="flex items-center justify-between gap-1">
                                <span className="text-[10px] text-slate-400 truncate">{item.name}</span>
                                <span className={`text-[10px] font-mono font-bold flex-shrink-0 ${isUp ? 'text-rose-400' : 'text-emerald-400'}`}>
                                  {item.change_bp_text && item.key === 'US10Y' ? item.change_bp_text : item.pct_chg}
                                </span>
                              </div>
                              <div className="text-xs font-mono font-semibold text-slate-100 mt-0.5">
                                {item.price_text || `${item.price}${item.unit || ''}`}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )
                ))}
              </div>

              {macroData.global_markets.sentiment?.summary && (
                <div className="text-[11px] text-slate-400 bg-slate-900/40 border border-slate-800/60 rounded-lg px-2.5 py-1.5 leading-relaxed">
                  <span className="text-sky-400 font-semibold mr-1">跨市场简评：</span>
                  {macroData.global_markets.sentiment.summary}
                </div>
              )}
            </div>
          )
        )}

        {/* Hot Sectors & Headlines Dual Panel */}
        {macroData && (
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-3.5 pt-1">
            {/* Hot Sectors */}
            <div className="bg-slate-950/60 border border-slate-800/80 rounded-xl p-3 space-y-2">
              <span className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
                <Flame className="w-3.5 h-3.5 text-orange-400" />
                主力领涨 / 热门板块 Top 6
              </span>
              <div className="flex flex-wrap gap-1.5 pt-0.5">
                {macroData.hot_sectors.map((s) => (
                  <span
                    key={s.name}
                    className="px-2.5 py-1 text-xs font-semibold rounded-lg bg-slate-900 border border-slate-800 text-slate-200 flex items-center space-x-1"
                  >
                    <span>{s.name}</span>
                    <span className="text-rose-400 font-mono text-[11px]">{s.pct_chg}</span>
                  </span>
                ))}
              </div>
            </div>

            {/* 3-Tab Intelligence Panel: Telegraph / 7-Day Policy Memory / Economic Calendar */}
            <div className="lg:col-span-2 bg-slate-950/70 border border-slate-800/90 rounded-xl p-3 space-y-2.5 flex flex-col justify-between">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1 bg-slate-900/90 p-0.5 rounded-lg border border-slate-800/90">
                  <button
                    onClick={() => setIntelTab('telegraph')}
                    className={`px-2 py-1 rounded-md text-[11px] font-semibold flex items-center gap-1 transition-colors ${
                      intelTab === 'telegraph'
                        ? 'bg-rose-950/80 text-rose-300 border border-rose-700/50'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    <span className="w-1.5 h-1.5 rounded-full bg-rose-500 animate-pulse" />
                    <span>财联社电报</span>
                  </button>
                  <button
                    onClick={() => setIntelTab('policy')}
                    className={`px-2 py-1 rounded-md text-[11px] font-semibold flex items-center gap-1 transition-colors ${
                      intelTab === 'policy'
                        ? 'bg-indigo-950/80 text-indigo-300 border border-indigo-700/50'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    <Landmark className="w-3 h-3" />
                    <span>7日政策记忆</span>
                    {(macroData.policy_events?.length || 0) > 0 && (
                      <span className="px-1 rounded bg-indigo-900/70 text-[9px] font-mono">
                        {macroData.policy_events?.length}
                      </span>
                    )}
                  </button>
                  <button
                    onClick={() => setIntelTab('calendar')}
                    className={`px-2 py-1 rounded-md text-[11px] font-semibold flex items-center gap-1 transition-colors ${
                      intelTab === 'calendar'
                        ? 'bg-amber-950/80 text-amber-300 border border-amber-700/50'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    <Calendar className="w-3 h-3" />
                    <span>中美财经日历</span>
                    {(macroData.upcoming_alerts?.length || 0) > 0 && (
                      <span className="px-1 rounded bg-amber-900/80 text-amber-200 text-[9px] font-mono">
                        {macroData.upcoming_alerts?.length}预警
                      </span>
                    )}
                  </button>
                </div>

                <div className="flex items-center space-x-1.5">
                  {intelTab === 'policy' && (
                    <button
                      onClick={() => setIsPolicyModalOpen(true)}
                      className="text-[11px] bg-indigo-600/80 hover:bg-indigo-500 text-white px-2 py-0.5 rounded-md flex items-center gap-0.5 font-medium transition-colors"
                      title="手动录入重磅政策并置顶注入 AI 记忆"
                    >
                      <Plus className="w-3 h-3" />
                      <span>录入政策</span>
                    </button>
                  )}
                  <button
                    onClick={() => fetchMacro(true)}
                    disabled={isRefreshingNews}
                    className="p-1 hover:bg-slate-800/60 rounded text-slate-400 hover:text-slate-200 transition-colors"
                    title="强制刷新电报、政策与财经日历"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${isRefreshingNews ? 'animate-spin text-indigo-400' : ''}`} />
                  </button>
                  {intelTab === 'telegraph' && (
                    <button
                      onClick={() => setIsTelegraphModalOpen(true)}
                      className="text-[11px] text-indigo-400 hover:text-indigo-300 hover:underline flex items-center gap-0.5 px-1 py-0.5"
                    >
                      <span>全部电报</span>
                      <ExternalLink className="w-3 h-3" />
                    </button>
                  )}
                </div>
              </div>

              {/* Tab 1: Cailianpress Live Telegraph */}
              {intelTab === 'telegraph' && (
                <div className="space-y-1.5 max-h-[115px] overflow-y-auto pr-1">
                  {macroData.latest_news_detail && macroData.latest_news_detail.length > 0 ? (
                    macroData.latest_news_detail.slice(0, 6).map((item, i) => (
                      <div 
                        key={item.id || i} 
                        className="text-xs text-slate-300 flex items-center justify-between gap-2 py-0.5 group hover:bg-slate-900/60 rounded px-1 transition-colors"
                      >
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="text-[10px] font-mono text-slate-400 flex-shrink-0">
                            {item.time?.slice(0, 5) || ''}
                          </span>
                          {item.is_important && (
                            <span className="px-1 py-0.2 rounded text-[9px] bg-rose-950/80 text-rose-300 border border-rose-700/50 flex-shrink-0 font-medium">
                              重磅
                            </span>
                          )}
                          <a
                            href={item.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            title={item.content || item.title}
                            className="truncate hover:text-rose-300 transition-colors"
                          >
                            {item.title}
                          </a>
                        </div>
                        <a
                          href={item.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="opacity-0 group-hover:opacity-100 text-slate-400 hover:text-rose-400 flex-shrink-0"
                          title="查看财联社原文"
                        >
                          <ExternalLink className="w-3 h-3" />
                        </a>
                      </div>
                    ))
                  ) : (
                    macroData.latest_news.map((news, i) => (
                      <div key={i} className="text-xs text-slate-300 truncate flex items-center space-x-2 py-0.5">
                        <span className="w-1.5 h-1.5 rounded-full bg-rose-400 flex-shrink-0" />
                        <span className="truncate">{news}</span>
                      </div>
                    ))
                  )}
                </div>
              )}

              {/* Tab 2: 7-Day Persisted China/US Policy Memory Bank */}
              {intelTab === 'policy' && (
                <div className="space-y-1.5 max-h-[115px] overflow-y-auto pr-1">
                  {macroData.policy_events && macroData.policy_events.length > 0 ? (
                    macroData.policy_events.map((ev) => (
                      <div
                        key={ev.id}
                        title={ev.summary}
                        className="text-xs text-slate-200 flex items-center justify-between gap-2 py-1 px-1.5 rounded bg-slate-900/50 border border-slate-800/70 hover:border-indigo-700/50 transition-colors group"
                      >
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="text-[10px] font-mono text-slate-400 flex-shrink-0">{ev.published_date}</span>
                          <span className={`px-1 py-0.2 rounded text-[9px] font-semibold flex-shrink-0 border ${
                            ev.region === '美国'
                              ? 'bg-sky-950/70 text-sky-300 border-sky-800/50'
                              : ev.region === '全球'
                              ? 'bg-purple-950/70 text-purple-300 border-purple-800/50'
                              : 'bg-rose-950/60 text-rose-300 border-rose-800/50'
                          }`}>
                            {ev.region}
                          </span>
                          <span className="px-1 py-0.2 rounded text-[9px] bg-slate-800 text-slate-300 flex-shrink-0">
                            {ev.policy_category}
                          </span>
                          <span className={`px-1 py-0.2 rounded text-[9px] font-semibold flex-shrink-0 ${
                            ev.sentiment === '利好'
                              ? 'bg-rose-950/80 text-rose-300'
                              : ev.sentiment === '利空'
                              ? 'bg-emerald-950/80 text-emerald-300'
                              : 'bg-slate-800 text-slate-400'
                          }`}>
                            {ev.sentiment}
                          </span>
                          <span className="truncate">{ev.title}</span>
                          {ev.affected_sectors?.length > 0 && (
                            <span className="hidden xl:inline-block text-[10px] text-indigo-300/80 flex-shrink-0">
                              [{ev.affected_sectors.slice(0, 2).join('/')}]
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-1 flex-shrink-0">
                          <button
                            onClick={() => handleTogglePinPolicy(ev.id)}
                            className={`p-0.5 rounded transition-colors ${
                              ev.is_pinned ? 'text-amber-400' : 'opacity-0 group-hover:opacity-100 text-slate-500 hover:text-amber-300'
                            }`}
                            title={ev.is_pinned ? '已置顶(长期注入AI)，点击取消' : '置顶该政策，长期注入AI记忆'}
                          >
                            <Pin className="w-3 h-3" />
                          </button>
                          <button
                            onClick={() => handleDeletePolicy(ev.id)}
                            className="opacity-0 group-hover:opacity-100 p-0.5 rounded text-slate-500 hover:text-rose-400 transition-colors"
                            title="移除该政策记忆"
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
                        </div>
                      </div>
                    ))
                  ) : (
                    <div className="text-xs text-slate-400 py-4 text-center">
                      暂未沉淀重磅中美政策记忆，可点击右上角「录入政策」手动置顶重要政策。
                    </div>
                  )}
                </div>
              )}

              {/* Tab 3: China/US Economic Calendar */}
              {intelTab === 'calendar' && (
                <div className="space-y-1.5 max-h-[115px] overflow-y-auto pr-1">
                  {macroData.economic_calendar && macroData.economic_calendar.length > 0 ? (
                    macroData.economic_calendar.map((cal) => (
                      <div
                        key={cal.id}
                        title={cal.impact_note || cal.title}
                        className={`text-xs flex items-center justify-between gap-2 py-1 px-1.5 rounded border transition-colors ${
                          cal.is_imminent
                            ? 'bg-amber-950/30 border-amber-700/50 text-amber-100'
                            : 'bg-slate-900/50 border-slate-800/70 text-slate-200'
                        }`}
                      >
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className={`px-1 py-0.2 rounded text-[9px] font-mono font-bold flex-shrink-0 ${
                            cal.day_badge === '今日'
                              ? 'bg-rose-950/80 text-rose-300 border border-rose-700/50'
                              : cal.day_badge === '明日'
                              ? 'bg-amber-950/80 text-amber-300 border border-amber-700/50'
                              : 'bg-slate-800 text-slate-400'
                          }`}>
                            {cal.day_badge} {cal.event_time}
                          </span>
                          <span className="px-1 py-0.2 rounded text-[9px] bg-slate-800 text-sky-300 flex-shrink-0">
                            {cal.country}
                          </span>
                          <span className="text-[10px] text-amber-400 flex-shrink-0">
                            {'★'.repeat(Math.min(5, Math.max(1, cal.importance)))}
                          </span>
                          <span className="truncate">{cal.title}</span>
                        </div>
                        <div className="flex items-center gap-1.5 flex-shrink-0 text-[10px] font-mono text-slate-400">
                          {cal.previous_val && <span>前:{cal.previous_val}</span>}
                          {cal.consensus_val && <span className="text-sky-300">预:{cal.consensus_val}</span>}
                          {cal.actual_val ? (
                            <span className="text-rose-300 font-bold">公:{cal.actual_val}</span>
                          ) : (
                            <span className="text-slate-500">{cal.surprise_tag}</span>
                          )}
                        </div>
                      </div>
                    ))
                  ) : (
                    <div className="text-xs text-slate-400 py-4 text-center">
                      近期暂无高星级中美宏观财经日程。
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* 2. Top Portfolio Metrics 4-Grid Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Card 1: Total Value */}
        <div className="surface-card rounded-2xl p-4 sm:p-5 relative overflow-hidden group hover:border-indigo-500/50 transition-all">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400">持仓总市值</span>
            <div className="p-2 bg-indigo-950/70 border border-indigo-700/40 rounded-xl text-indigo-400">
              <DollarSign className="w-4 h-4" />
            </div>
          </div>
          <div className="mt-3">
            <div className="text-2xl font-bold font-mono text-slate-100">
              ¥{totalValue.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </div>
            <div className="text-xs text-slate-400 mt-1 flex items-center justify-between">
              <span>持仓成本: ¥{totalCost.toLocaleString('zh-CN', { minimumFractionDigits: 2 })}</span>
            </div>
          </div>
        </div>

        {/* Card 2: Cumulative Profit/Loss */}
        <div className="surface-card rounded-2xl p-4 sm:p-5 relative overflow-hidden group hover:border-slate-700 transition-all">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400">累计总盈亏</span>
            <div className={`p-2 rounded-xl border ${totalProfit >= 0 ? 'bg-rose-950/70 border-rose-700/40 text-rose-400' : 'bg-emerald-950/70 border-emerald-700/40 text-emerald-400'}`}>
              {totalProfit >= 0 ? <TrendingUp className="w-4 h-4" /> : <TrendingDown className="w-4 h-4" />}
            </div>
          </div>
          <div className="mt-3">
            <div className={`text-2xl font-bold font-mono ${totalProfit >= 0 ? 'text-rose-400' : 'text-emerald-400'}`}>
              {totalProfit >= 0 ? '+' : ''}¥{totalProfit.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </div>
            <div className="text-xs mt-1 flex items-center justify-between">
              <span className="text-slate-400">收益率:</span>
              <span className={`font-mono font-bold ${totalProfitRatio >= 0 ? 'text-rose-400' : 'text-emerald-400'}`}>
                {totalProfitRatio >= 0 ? '+' : ''}{totalProfitRatio.toFixed(2)}%
              </span>
            </div>
          </div>
        </div>

        {/* Card 3: Today's Estimated PnL */}
        <div className="surface-card rounded-2xl p-4 sm:p-5 relative overflow-hidden group hover:border-slate-700 transition-all">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-slate-400">当日持仓盈亏</span>
            <div className={`p-2 rounded-xl border ${totalTodayProfit >= 0 ? 'bg-rose-950/70 border-rose-700/40 text-rose-400' : 'bg-emerald-950/70 border-emerald-700/40 text-emerald-400'}`}>
              {totalTodayProfit >= 0 ? <ArrowUpRight className="w-4 h-4" /> : <ArrowDownRight className="w-4 h-4" />}
            </div>
          </div>
          <div className="mt-3">
            <div className={`text-2xl font-bold font-mono ${totalTodayProfit >= 0 ? 'text-rose-400' : 'text-emerald-400'}`}>
              {totalTodayProfit >= 0 ? '+' : ''}¥{totalTodayProfit.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </div>
            <div className="text-xs mt-1 flex items-center justify-between">
              <span className="text-slate-400">今日涨跌幅:</span>
              <span className={`font-mono font-bold ${totalTodayProfitPct >= 0 ? 'text-rose-400' : 'text-emerald-400'}`}>
                {totalTodayProfitPct >= 0 ? '+' : ''}{totalTodayProfitPct.toFixed(2)}%
              </span>
            </div>
          </div>
        </div>

        {/* Card 4: Quick AI Trigger & Concentration */}
        <div className="surface-card bg-gradient-to-br from-indigo-950/50 via-slate-900 to-purple-950/40 border border-indigo-700/40 rounded-2xl p-4 sm:p-5 flex flex-col justify-between">
          <div>
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold text-indigo-300 flex items-center gap-1.5">
                <Sparkles className="w-3.5 h-3.5 text-indigo-400" />
                持仓集中度
              </span>
              <span className="text-xs font-mono font-bold text-slate-200">{positions.length} 只股票</span>
            </div>
            <p className="text-[11px] text-slate-400 mt-1">
              盈利 <span className="text-rose-400 font-semibold">{winnerPositions.length}</span> 只 / 亏损 <span className="text-emerald-400 font-semibold">{loserPositions.length}</span> 只
            </p>
          </div>
          <button
            onClick={onTriggerAI}
            className="mt-3 w-full py-2 bg-indigo-600 hover:bg-indigo-500 text-white font-medium text-xs rounded-xl shadow-md shadow-indigo-600/30 transition-all flex items-center justify-center space-x-1.5"
          >
            <Cpu className="w-3.5 h-3.5" />
            <span>生成每日持仓诊断</span>
          </button>
        </div>
      </div>

      {/* 3. Asset Allocation Double Donut View */}
      {positions.length > 0 && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Donut 1: Stock Market Value Weights */}
          <div className="surface-card rounded-2xl p-4 sm:p-5 space-y-2">
            <div className="flex items-center justify-between border-b border-slate-800/80 pb-2.5">
              <h3 className="text-sm font-bold text-slate-100 flex items-center gap-2">
                <PieChart className="w-4 h-4 text-indigo-400" />
                <span>持仓个股资产分布</span>
              </h3>
              <span className="text-xs text-slate-400 font-mono">共 {positions.length} 个标的</span>
            </div>
            <div className="h-[230px] w-full">
              <ReactECharts option={stockPieOption} style={{ height: '100%', width: '100%' }} />
            </div>
          </div>

          {/* Donut 2: Strategy Tag Distribution */}
          <div className="surface-card rounded-2xl p-4 sm:p-5 space-y-2">
            <div className="flex items-center justify-between border-b border-slate-800/80 pb-2.5">
              <h3 className="text-sm font-bold text-slate-100 flex items-center gap-2">
                <Compass className="w-4 h-4 text-emerald-400" />
                <span>操盘策略风格暴露</span>
              </h3>
              <span className="text-xs text-slate-400 font-mono">{strategyStats.length} 类策略</span>
            </div>
            <div className="h-[230px] w-full">
              <ReactECharts option={strategyPieOption} style={{ height: '100%', width: '100%' }} />
            </div>
          </div>
        </div>
      )}

      {/* 4. Realtime Movers & Radar Alerts Dual Panel */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Left: Today's Holdings Performance Movers */}
        <div className="surface-card rounded-2xl p-4 sm:p-5 space-y-3">
          <div className="flex items-center justify-between border-b border-slate-800/80 pb-2.5">
            <div className="flex items-center space-x-2">
              <Award className="w-4 h-4 text-amber-400" />
              <h3 className="text-sm font-bold text-slate-100">今日持仓异动先锋</h3>
            </div>
            <span className="text-xs text-slate-400">点击查看实时 K 线</span>
          </div>

          <div className="space-y-2 max-h-[320px] overflow-y-auto pr-1">
            {topMovers.length === 0 ? (
              <div className="py-8 text-center text-slate-500 text-xs">
                暂无持仓股票，请前往“持仓与自选”录入或导入
              </div>
            ) : (
              topMovers.map((pos) => {
                const pct = parseFloat((pos.pct_chg || '0').replace('%', '').replace('+', '')) || 0;
                const isPositive = pct >= 0;
                return (
                  <div
                    key={pos.id}
                    onClick={() => onSelectStock(pos.symbol)}
                    className="p-3 bg-slate-950/70 hover:bg-slate-800/70 border border-slate-800/80 rounded-xl flex items-center justify-between cursor-pointer transition-all group"
                  >
                    <div>
                      <div className="flex items-center space-x-2">
                        <span className="font-bold text-xs sm:text-sm text-slate-100 group-hover:text-indigo-300 transition-colors">
                          {pos.name}
                        </span>
                        <span className="text-xs font-mono text-slate-400">({pos.symbol})</span>
                        <span className="px-1.5 py-0.5 text-[10px] rounded bg-slate-900 border border-slate-800 text-slate-300">
                          {pos.strategy_tag}
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-400 mt-1 font-mono">
                        最新: ¥{pos.current_price?.toFixed(2)} | 成本: ¥{pos.cost_price?.toFixed(2)}
                      </p>
                    </div>

                    <div className="text-right">
                      <div className={`font-mono font-bold text-sm ${isPositive ? 'text-rose-400' : 'text-emerald-400'}`}>
                        {isPositive ? '+' : ''}{pos.pct_chg}
                      </div>
                      <div className={`text-[11px] font-mono mt-0.5 ${pos.profit_loss >= 0 ? 'text-rose-400' : 'text-emerald-400'}`}>
                        累计: {pos.profit_loss >= 0 ? '+' : ''}¥{pos.profit_loss?.toFixed(2)}
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>

        {/* Right: Watchlist Key Price Alerts Radar */}
        <div className="surface-card rounded-2xl p-4 sm:p-5 space-y-3">
          <div className="flex items-center justify-between border-b border-slate-800/80 pb-2.5">
            <div className="flex items-center space-x-2">
              <Target className="w-4 h-4 text-indigo-400" />
              <h3 className="text-sm font-bold text-slate-100">自选池买点接近度雷达</h3>
            </div>
            <span className="text-xs text-slate-400">接近或已触碰目标买价</span>
          </div>

          <div className="space-y-2 max-h-[320px] overflow-y-auto pr-1">
            {actionableWatchlist.length === 0 ? (
              <div className="py-8 text-center text-slate-500 text-xs">
                自选池暂无设定目标买价的股票
              </div>
            ) : (
              actionableWatchlist.map((w) => {
                const isTriggered = w.distancePct <= 0;
                return (
                  <div
                    key={w.id}
                    onClick={() => onSelectStock(w.symbol)}
                    className={`p-3 rounded-xl border flex items-center justify-between cursor-pointer transition-all group ${
                      isTriggered 
                        ? 'bg-rose-950/30 border-rose-800/50 hover:bg-rose-950/50' 
                        : 'bg-slate-950/70 border-slate-800/80 hover:bg-slate-800/70'
                    }`}
                  >
                    <div>
                      <div className="flex items-center space-x-2">
                        <span className="font-bold text-xs sm:text-sm text-slate-100 group-hover:text-indigo-300 transition-colors">
                          {w.name}
                        </span>
                        <span className="text-xs font-mono text-slate-400">({w.symbol})</span>
                        <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-900 border border-slate-800 text-indigo-300 font-mono">
                          {w.category}
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-400 mt-1 font-mono">
                        目标买价: <span className="text-amber-300 font-bold">¥{w.target_buy_price}</span> | 现价: ¥{w.current_price?.toFixed(2)}
                      </p>
                    </div>

                    <div className="text-right">
                      {isTriggered ? (
                        <span className="px-2 py-1 rounded-full text-[10px] font-bold bg-rose-500 text-white animate-pulse">
                          已跌入买点 ({w.distancePct.toFixed(1)}%)
                        </span>
                      ) : (
                        <span className="text-xs font-mono font-semibold text-slate-300">
                          距买点仅剩 <span className="text-amber-400 font-bold">{w.distancePct.toFixed(1)}%</span>
                        </span>
                      )}
                      <p className="text-[11px] text-slate-400 font-mono mt-0.5">{w.pct_chg}</p>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>

      {/* Cailianpress 7x24H Full Telegraph Modal */}
      {isTelegraphModalOpen && (
        <div className="fixed inset-0 z-50 bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-3 sm:p-6 animate-fadeIn">
          <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-3xl max-h-[85vh] flex flex-col shadow-2xl overflow-hidden">
            {/* Modal Header */}
            <div className="p-4 border-b border-slate-800 flex items-center justify-between bg-slate-950/60">
              <div className="flex items-center space-x-3">
                <div className="p-2 bg-rose-950/60 border border-rose-800/40 rounded-xl">
                  <Flame className="w-5 h-5 text-rose-400" />
                </div>
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="font-bold text-slate-100 text-sm sm:text-base">财联社 7×24H 实时财经电报</h3>
                    <span className="px-1.5 py-0.5 rounded text-[10px] bg-rose-950 text-rose-300 border border-rose-700/50">
                      官方一手源
                    </span>
                  </div>
                  <p className="text-xs text-slate-400">紧跟政策异动、行业热点与龙头个股第一线资讯流动</p>
                </div>
              </div>

              <div className="flex items-center space-x-2">
                {/* Filter toggle */}
                <div className="flex bg-slate-800/80 p-0.5 rounded-lg text-xs border border-slate-700/60">
                  <button
                    onClick={() => setTelegraphFilter('all')}
                    className={`px-2.5 py-1 rounded-md transition-all ${
                      telegraphFilter === 'all' 
                        ? 'bg-indigo-600 text-white font-medium shadow' 
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    全部资讯
                  </button>
                  <button
                    onClick={() => setTelegraphFilter('important')}
                    className={`px-2.5 py-1 rounded-md transition-all flex items-center gap-1 ${
                      telegraphFilter === 'important' 
                        ? 'bg-rose-600 text-white font-medium shadow' 
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    <span>🔥 仅看重磅</span>
                  </button>
                </div>

                <button
                  onClick={() => fetchMacro(true)}
                  disabled={isRefreshingNews}
                  className="p-2 hover:bg-slate-800 rounded-xl text-slate-400 hover:text-slate-200 transition-colors"
                  title="刷新最新电报"
                >
                  <RefreshCw className={`w-4 h-4 ${isRefreshingNews ? 'animate-spin text-indigo-400' : ''}`} />
                </button>

                <button
                  onClick={() => setIsTelegraphModalOpen(false)}
                  className="p-2 hover:bg-slate-800 rounded-xl text-slate-400 hover:text-slate-200 transition-colors"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>
            </div>

            {/* Modal Body - Telegraph Stream */}
            <div className="p-4 overflow-y-auto space-y-3 flex-1 custom-scrollbar">
              {(() => {
                const rawItems = macroData?.latest_news_detail || [];
                const filtered = telegraphFilter === 'important' 
                  ? rawItems.filter(item => item.is_important) 
                  : rawItems;

                if (filtered.length === 0) {
                  return (
                    <div className="py-12 text-center text-slate-400 text-xs">
                      {telegraphFilter === 'important' ? '近期暂无特级重磅电报，可切换至【全部资讯】浏览。' : '暂无电报数据，请点击右上角刷新。'}
                    </div>
                  );
                }

                return filtered.map((item, idx) => (
                  <div 
                    key={item.id || idx}
                    className="p-3.5 rounded-xl bg-slate-950/60 border border-slate-800/80 hover:border-slate-700 transition-all space-y-1.5"
                  >
                    <div className="flex items-center justify-between text-xs">
                      <div className="flex items-center space-x-2">
                        <span className="font-mono text-indigo-400 font-semibold bg-indigo-950/60 px-2 py-0.5 rounded border border-indigo-800/40">
                          {item.time || ''}
                        </span>
                        <span className="text-[11px] text-slate-400">{item.date || ''}</span>
                        {item.is_important && (
                          <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-rose-950 text-rose-300 border border-rose-700/60">
                            🔥 重磅电报
                          </span>
                        )}
                        <span className="text-[11px] text-slate-400">来源: {item.source}</span>
                      </div>

                      <a
                        href={item.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-xs text-indigo-400 hover:text-indigo-300 hover:underline flex items-center space-x-1"
                      >
                        <span>财联社原文</span>
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    </div>

                    <h4 className="text-sm font-bold text-slate-100 leading-snug">
                      {item.title}
                    </h4>

                    {item.content && item.content !== item.title && (
                      <p className="text-xs text-slate-300 leading-relaxed bg-slate-900/60 p-2.5 rounded-lg border border-slate-800/50">
                        {item.content}
                      </p>
                    )}
                  </div>
                ));
              })()}
            </div>

            {/* Modal Footer */}
            <div className="p-3 border-t border-slate-800/80 bg-slate-950/40 text-center text-xs text-slate-400 flex items-center justify-between px-4">
              <span>数据直连：财联社 (Cailianpress Web API) 7×24H 实时电报流</span>
              <button
                onClick={() => setIsTelegraphModalOpen(false)}
                className="px-3 py-1 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs rounded-lg transition-colors"
              >
                关闭
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Manual Policy Memory Input Modal */}
      {isPolicyModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
          <div className="bg-slate-900 border border-slate-700/80 rounded-2xl w-full max-w-lg shadow-2xl overflow-hidden">
            <div className="flex items-center justify-between px-4 py-3 border-b border-slate-800 bg-slate-950/60">
              <div className="flex items-center gap-2">
                <Landmark className="w-4 h-4 text-indigo-400" />
                <h3 className="text-sm font-bold text-slate-100">录入重大宏观/政策事件（置顶注入 AI 记忆）</h3>
              </div>
              <button
                onClick={() => setIsPolicyModalOpen(false)}
                className="p-1 text-slate-400 hover:text-slate-200 rounded"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <form onSubmit={handleCreatePolicy} className="p-4 space-y-3 text-xs">
              <div>
                <label className="block text-slate-400 mb-1">政策/事件标题 *</label>
                <input
                  type="text"
                  required
                  value={newPolicy.title}
                  onChange={(e) => setNewPolicy({ ...newPolicy, title: e.target.value })}
                  placeholder="例如：美联储宣布降息25bp并释放鸽派点阵图 / 政治局会议强调财政加力"
                  className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-700 text-slate-100 focus:outline-none focus:border-indigo-500"
                />
              </div>
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="block text-slate-400 mb-1">地区</label>
                  <select
                    value={newPolicy.region}
                    onChange={(e) => setNewPolicy({ ...newPolicy, region: e.target.value })}
                    className="w-full px-2.5 py-2 rounded-lg bg-slate-950 border border-slate-700 text-slate-100"
                  >
                    <option value="中国">中国</option>
                    <option value="美国">美国</option>
                    <option value="全球">全球</option>
                  </select>
                </div>
                <div>
                  <label className="block text-slate-400 mb-1">政策类别</label>
                  <select
                    value={newPolicy.policy_category}
                    onChange={(e) => setNewPolicy({ ...newPolicy, policy_category: e.target.value })}
                    className="w-full px-2.5 py-2 rounded-lg bg-slate-950 border border-slate-700 text-slate-100"
                  >
                    <option value="货币政策">货币政策</option>
                    <option value="财政政策">财政政策</option>
                    <option value="产业政策">产业政策</option>
                    <option value="关税地缘">关税地缘</option>
                    <option value="市场监管">市场监管</option>
                    <option value="宏观数据">宏观数据</option>
                  </select>
                </div>
                <div>
                  <label className="block text-slate-400 mb-1">情绪方向</label>
                  <select
                    value={newPolicy.sentiment}
                    onChange={(e) => setNewPolicy({ ...newPolicy, sentiment: e.target.value })}
                    className="w-full px-2.5 py-2 rounded-lg bg-slate-950 border border-slate-700 text-slate-100"
                  >
                    <option value="利好">利好</option>
                    <option value="利空">利空</option>
                    <option value="中性">中性</option>
                  </select>
                </div>
              </div>
              <div className="grid grid-cols-3 gap-2">
                <div className="col-span-2">
                  <label className="block text-slate-400 mb-1">受影响板块（逗号分隔）</label>
                  <input
                    type="text"
                    value={newPolicy.affected_sectors}
                    onChange={(e) => setNewPolicy({ ...newPolicy, affected_sectors: e.target.value })}
                    placeholder="例如：半导体/芯片,AI算力,高股息"
                    className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-700 text-slate-100 focus:outline-none focus:border-indigo-500"
                  />
                </div>
                <div>
                  <label className="block text-slate-400 mb-1">保留天数</label>
                  <input
                    type="number"
                    min={1}
                    max={60}
                    value={newPolicy.valid_days}
                    onChange={(e) => setNewPolicy({ ...newPolicy, valid_days: Number(e.target.value) || 14 })}
                    className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-700 text-slate-100"
                  />
                </div>
              </div>
              <div>
                <label className="block text-slate-400 mb-1">核心要点/解读（可选）</label>
                <textarea
                  rows={3}
                  value={newPolicy.summary}
                  onChange={(e) => setNewPolicy({ ...newPolicy, summary: e.target.value })}
                  placeholder="补充政策细节或市场预期差，AI 在单股诊断、持仓复盘与选股时会直接引用..."
                  className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-700 text-slate-100 focus:outline-none focus:border-indigo-500"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setIsPolicyModalOpen(false)}
                  className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300"
                >
                  取消
                </button>
                <button
                  type="submit"
                  disabled={isSubmittingPolicy}
                  className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-semibold disabled:opacity-50"
                >
                  {isSubmittingPolicy ? '保存中...' : '置顶并注入 AI 记忆'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Pre-Market Global & Policy Briefing Modal */}
      {isBriefingModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4">
          <div className="bg-slate-900 border border-slate-700/80 rounded-2xl w-full max-w-3xl max-h-[85vh] shadow-2xl flex flex-col overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3.5 border-b border-slate-800 bg-slate-950/70">
              <div className="flex items-center gap-2">
                <div className="p-1.5 rounded-lg bg-amber-950/80 border border-amber-700/50 text-amber-400">
                  <Sunrise className="w-4 h-4" />
                </div>
                <div>
                  <h3 className="text-sm font-bold text-slate-100">盘前外盘、中美政策与持仓应对早报</h3>
                  <p className="text-[11px] text-slate-400">
                    交易日 08:35 自动拉取隔夜外盘并推送微信 · 也可随时一键实时生成
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  onClick={handleGenerateBriefing}
                  disabled={isGeneratingBriefing}
                  className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold flex items-center gap-1.5 disabled:opacity-50 transition-colors"
                >
                  <Sparkles className={`w-3.5 h-3.5 ${isGeneratingBriefing ? 'animate-spin' : ''}`} />
                  <span>{isGeneratingBriefing ? '正在生成...' : '生成最新早报'}</span>
                </button>
                <button
                  onClick={handlePushBriefingToWechat}
                  disabled={isPushingBriefing || !briefingContent || isGeneratingBriefing}
                  className="px-3 py-1.5 rounded-lg bg-emerald-700/80 hover:bg-emerald-600 text-white text-xs font-semibold flex items-center gap-1.5 disabled:opacity-40 transition-colors"
                >
                  <Send className="w-3.5 h-3.5" />
                  <span>{isPushingBriefing ? '推送中...' : '推到微信'}</span>
                </button>
                <button
                  onClick={() => setIsBriefingModalOpen(false)}
                  className="p-1.5 text-slate-400 hover:text-slate-200 rounded-lg hover:bg-slate-800"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            {(briefingMeta?.generated_at || pushBriefingMsg) && (
              <div className="px-5 py-2 bg-slate-950/40 border-b border-slate-800/80 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                <span>
                  {briefingMeta?.generated_at ? `生成时间：${briefingMeta.generated_at}` : ''}
                  {briefingMeta?.input_summary ? ` · ${briefingMeta.input_summary}` : ''}
                </span>
                {pushBriefingMsg && <span className="text-amber-300 font-medium">{pushBriefingMsg}</span>}
              </div>
            )}

            <div className="flex-1 overflow-y-auto p-5">
              {briefingContent ? (
                <div className="prose prose-invert prose-sm max-w-none prose-headings:text-slate-100 prose-p:text-slate-300 prose-li:text-slate-300 prose-strong:text-amber-200">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>{briefingContent}</ReactMarkdown>
                </div>
              ) : (
                <div className="py-14 text-center space-y-3">
                  <Sunrise className="w-10 h-10 text-amber-400/70 mx-auto" />
                  <p className="text-sm text-slate-300 font-medium">暂无已保存的盘前早报</p>
                  <p className="text-xs text-slate-400 max-w-md mx-auto">
                    系统将在每个交易日 08:35 自动汇总隔夜美股、中概 A50、离岸人民币、10 年美债、近 7 日中美政策与您的持仓生成早报并推送微信；您也可以点击上方「生成最新早报」立即体验。
                  </p>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
