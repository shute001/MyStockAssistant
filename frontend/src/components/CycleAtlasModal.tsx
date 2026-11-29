import React, { useState, useEffect, useCallback, useMemo } from 'react';
import axios from 'axios';
import {
  X,
  RefreshCw,
  Compass,
  ScrollText,
  Zap,
  Search,
  Plus,
  Trash2,
  CheckCircle2,
  AlertTriangle,
  Clock,
  WifiOff,
  ChevronDown,
  ChevronUp,
  Sparkles,
  Activity,
  GitBranch,
} from 'lucide-react';

export interface CycleAtlasModalProps {
  isOpen: boolean;
  onClose: () => void;
}

type BoardKey = 'SH_MAIN' | 'CHINEXT' | 'STAR50';
type AccountModeKey = 'SHORT_TERM' | 'MID_TERM' | 'LONG_TERM' | 'ETF_DCA';
type ActiveTab = 'current' | 'atlas' | 'reactions';

interface BoardState {
  last_close?: number | null;
  hist_pct_3y?: number | null;
  ma250?: number | null;
  ma250_diff_pct?: number | null;
  ret_20d_pct?: number | null;
  ret_60d_pct?: number | null;
  vol_ratio_20?: number | null;
  turnover_state?: string;
  trend_state?: string;
  phase?: string;
  phase_label?: string;
  data_ok?: boolean;
}

interface BoardDivergence {
  mode?: string;
  note?: string;
  leader_board?: string | null;
}

interface SubsequentMove {
  next_extreme_date?: string;
  next_extreme_point?: number | null;
  move_pct?: number | null;
  note?: string;
}

interface ActionPlaybook {
  SHORT_TERM?: string;
  MID_TERM?: string;
  LONG_TERM?: string;
  ETF_DCA?: string;
  [key: string]: string | undefined;
}

interface PolicyEventItem {
  date?: string;
  title?: string;
  grade?: string;
  direction?: string;
}

interface AnalogItem {
  case_key?: string;
  board?: string;
  title?: string;
  similarity?: number;
  node_date?: string;
  point_level?: number | null;
  inflection_type?: string;
  lessons?: string[];
  action_playbook?: ActionPlaybook;
  subsequent_move?: SubsequentMove;
}

interface GearingOverlayItem {
  position_cap_multiplier?: number;
  allow_new_entries?: boolean;
  trailing_trigger_adj?: number;
  note?: string;
  screener_hint?: string;
}

interface BoardReactionMetric {
  t1_pct?: number | null;
  t5_pct?: number | null;
  t20_pct?: number | null;
  volume_ratio?: number | null;
}

interface PolicyReactionItem {
  id?: number;
  policy_event_id?: number | null;
  title?: string;
  published_date?: string;
  policy_grade?: string;
  policy_direction?: string;
  board_reactions?: Record<string, BoardReactionMetric>;
  board_reactions_json?: string;
  reaction_label?: string;
}

interface CycleSnapshot {
  updated_at?: string;
  board_states?: Partial<Record<BoardKey, BoardState>>;
  divergence?: BoardDivergence;
  overall_phase?: string;
  overall_phase_label?: string;
  analogs?: Partial<Record<BoardKey, AnalogItem[]>>;
  recent_policy_reactions?: PolicyReactionItem[];
  gearing_overlay?: Partial<Record<AccountModeKey, GearingOverlayItem>>;
  case_count?: number;
  verified_count?: number;
}

interface CycleCaseItem {
  id?: number;
  case_key: string;
  board: string;
  index_symbol?: string;
  cycle_group?: string;
  inflection_type?: string;
  node_date?: string;
  window_start?: string;
  window_end?: string;
  point_level?: number | null;
  point_confidence?: string;
  title?: string;
  policy_grade?: string;
  policy_direction?: string;
  policy_events?: PolicyEventItem[];
  catalysts?: string[];
  leading_sectors?: string[];
  lagging_sectors?: string[];
  market_state?: {
    valuation_pct_bucket?: string;
    turnover_state?: string;
    trend_state?: string;
    price_reaction?: string;
  };
  board_divergence?: string;
  subsequent_move?: SubsequentMove;
  lessons?: string[];
  action_playbook?: ActionPlaybook;
  source_note?: string;
  is_builtin?: boolean;
  is_auto_archived?: boolean;
  verified_status?: string;
  verified_point?: number | null;
  verified_note?: string;
}

const BOARD_ORDER: BoardKey[] = ['SH_MAIN', 'CHINEXT', 'STAR50'];

const BOARD_INFO: Record<BoardKey, { label: string; symbol: string; short: string; accent: string }> = {
  SH_MAIN: {
    label: '上证综指',
    symbol: 'sh000001',
    short: '上证',
    accent: 'border-indigo-500/35 bg-indigo-500/10 text-indigo-300',
  },
  CHINEXT: {
    label: '创业板指',
    symbol: 'sz399006',
    short: '创业板',
    accent: 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300',
  },
  STAR50: {
    label: '科创50',
    symbol: 'sh000688',
    short: '科创50',
    accent: 'border-cyan-500/35 bg-cyan-500/10 text-cyan-300',
  },
};

const ACCOUNT_MODES: { key: AccountModeKey; label: string; emoji: string }[] = [
  { key: 'SHORT_TERM', label: '短线', emoji: '⚡' },
  { key: 'MID_TERM', label: '中线', emoji: '📈' },
  { key: 'LONG_TERM', label: '长线', emoji: '🏛️' },
  { key: 'ETF_DCA', label: '定投', emoji: '🛡️' },
];

const INFLECTION_META: Record<string, { label: string; cls: string }> = {
  POLICY_BOTTOM: {
    label: '政策底',
    cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40',
  },
  MARKET_BOTTOM: {
    label: '市场底',
    cls: 'bg-teal-500/15 text-teal-300 border-teal-500/40',
  },
  BULL_LAUNCH: {
    label: '启动',
    cls: 'bg-sky-500/15 text-sky-300 border-sky-500/40',
  },
  MID_CORRECTION: {
    label: '中继回调',
    cls: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/40',
  },
  COOLING_SIGNAL: {
    label: '冷却信号',
    cls: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
  },
  BULL_TOP: {
    label: '大顶',
    cls: 'bg-rose-500/15 text-rose-300 border-rose-500/40',
  },
  BEAR_CAPITULATION: {
    label: '恐慌底',
    cls: 'bg-purple-500/15 text-purple-300 border-purple-500/40',
  },
};

const PHASE_STYLE: Record<string, { label: string; badge: string; border: string }> = {
  ICE_BOTTOM: {
    label: '❄️极度冰点磨底期',
    badge: 'bg-cyan-500/20 text-cyan-200 border-cyan-500/40',
    border: 'border-cyan-500/35',
  },
  POLICY_REVERSAL: {
    label: '🔥政策底反转启动期',
    badge: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/40',
    border: 'border-emerald-500/35',
  },
  MAIN_UPTREND: {
    label: '📈趋势主升扩散期',
    badge: 'bg-rose-500/20 text-rose-200 border-rose-500/40',
    border: 'border-rose-500/35',
  },
  RANGE_ROTATION: {
    label: '⚖️震荡结构轮动期',
    badge: 'bg-indigo-500/20 text-indigo-200 border-indigo-500/40',
    border: 'border-indigo-500/35',
  },
  OVERHEAT_COOLING: {
    label: '⚠️高位过热/监管降温期',
    badge: 'bg-amber-500/20 text-amber-200 border-amber-500/45',
    border: 'border-amber-500/40',
  },
  RETREAT_DEFENSE: {
    label: '🌧️退潮寻底防御期',
    badge: 'bg-slate-600/30 text-slate-200 border-slate-500/45',
    border: 'border-slate-600/45',
  },
};

const TURNOVER_LABEL: Record<string, { text: string; cls: string }> = {
  ICE: { text: '地量冰点', cls: 'text-cyan-300 bg-cyan-500/15 border-cyan-500/30' },
  NORMAL: { text: '温和常态', cls: 'text-slate-300 bg-slate-800 border-slate-700' },
  HOT: { text: '放量活跃', cls: 'text-amber-300 bg-amber-500/15 border-amber-500/30' },
  EXTREME: { text: '天量过热', cls: 'text-rose-300 bg-rose-500/15 border-rose-500/35' },
};

const DIVERGENCE_MODE_LABEL: Record<string, string> = {
  SYNC_UP: '三板共振上行',
  SYNC_DOWN: '三板同步承压',
  GROWTH_LEADS: '成长双创领涨',
  VALUE_LEADS: '主板权重护盘',
  MIXED: '结构分化轮动',
};

function fmtNum(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return '--';
  return Number(val).toFixed(digits);
}

function fmtSignedPct(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return '--';
  const n = Number(val);
  return `${n > 0 ? '+' : ''}${n.toFixed(digits)}%`;
}

function pctColor(val: number | null | undefined): string {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return 'text-slate-400';
  const n = Number(val);
  if (n > 0) return 'text-rose-400';
  if (n < 0) return 'text-emerald-400';
  return 'text-slate-300';
}

function parseBoardReactions(item: PolicyReactionItem): Record<string, BoardReactionMetric> {
  if (item.board_reactions && typeof item.board_reactions === 'object') {
    return item.board_reactions;
  }
  if (typeof item.board_reactions_json === 'string' && item.board_reactions_json.trim()) {
    try {
      const parsed = JSON.parse(item.board_reactions_json);
      if (parsed && typeof parsed === 'object') return parsed;
    } catch {
      return {};
    }
  }
  return {};
}

function getPolicyDirectionBadge(dir?: string): { text: string; cls: string } {
  if (dir === 'EASING') {
    return { text: '宽松利好', cls: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35' };
  }
  if (dir === 'TIGHTENING') {
    return { text: '收紧降温', cls: 'bg-rose-500/15 text-rose-300 border-rose-500/35' };
  }
  return { text: '中性观察', cls: 'bg-slate-800 text-slate-300 border-slate-700' };
}

function getPolicyGradeBadge(grade?: string): string {
  if (grade === 'S') return 'bg-amber-500/20 text-amber-200 border-amber-400/50 font-bold';
  if (grade === 'A') return 'bg-indigo-500/20 text-indigo-200 border-indigo-400/45 font-semibold';
  return 'bg-slate-800 text-slate-300 border-slate-700';
}

function getReactionBadge(label?: string): { text: string; hint?: string; cls: string } {
  const raw = (label || '待观察').trim();
  if (raw.includes('利空钝化')) {
    return {
      text: raw,
      hint: '见底信号',
      cls: 'bg-emerald-500/20 text-emerald-200 border-emerald-500/45',
    };
  }
  if (raw.includes('利好高开低走') || raw.includes('滞涨')) {
    return {
      text: raw,
      hint: '滞涨预警',
      cls: 'bg-rose-500/20 text-rose-200 border-rose-500/45',
    };
  }
  if (raw.includes('利好兑现')) {
    return {
      text: raw,
      cls: 'bg-teal-500/15 text-teal-200 border-teal-500/35',
    };
  }
  if (raw.includes('利空下跌')) {
    return {
      text: raw,
      cls: 'bg-orange-500/15 text-orange-200 border-orange-500/35',
    };
  }
  return {
    text: raw || '待观察',
    cls: 'bg-slate-800 text-slate-300 border-slate-700',
  };
}

function normalizeCasesResponse(data: unknown): CycleCaseItem[] {
  if (Array.isArray(data)) return data as CycleCaseItem[];
  if (data && typeof data === 'object') {
    const obj = data as Record<string, unknown>;
    if (Array.isArray(obj.cases)) return obj.cases as CycleCaseItem[];
    if (Array.isArray(obj.items)) return obj.items as CycleCaseItem[];
    if (Array.isArray(obj.data)) return obj.data as CycleCaseItem[];
  }
  return [];
}

function normalizeReactionsResponse(data: unknown): PolicyReactionItem[] {
  if (Array.isArray(data)) return data as PolicyReactionItem[];
  if (data && typeof data === 'object') {
    const obj = data as Record<string, unknown>;
    if (Array.isArray(obj.reactions)) return obj.reactions as PolicyReactionItem[];
    if (Array.isArray(obj.items)) return obj.items as PolicyReactionItem[];
    if (Array.isArray(obj.records)) return obj.records as PolicyReactionItem[];
    if (Array.isArray(obj.data)) return obj.data as PolicyReactionItem[];
  }
  return [];
}

export const CycleAtlasModal: React.FC<CycleAtlasModalProps> = ({ isOpen, onClose }) => {
  const [activeTab, setActiveTab] = useState<ActiveTab>('current');

  // Snapshot & Analogs state
  const [snapshot, setSnapshot] = useState<CycleSnapshot | null>(null);
  const [analogsFallback, setAnalogsFallback] = useState<Partial<Record<BoardKey, AnalogItem[]>>>({});
  const [loadingSnapshot, setLoadingSnapshot] = useState(false);

  // Cases state
  const [cases, setCases] = useState<CycleCaseItem[]>([]);
  const [loadingCases, setLoadingCases] = useState(false);
  const [boardFilter, setBoardFilter] = useState<'ALL' | BoardKey>('ALL');
  const [inflectionFilter, setInflectionFilter] = useState<string>('ALL');
  const [keyword, setKeyword] = useState<string>('');
  const [expandedPlaybooks, setExpandedPlaybooks] = useState<Record<string, boolean>>({});
  const [isVerifying, setIsVerifying] = useState(false);
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [isSubmittingCase, setIsSubmittingCase] = useState(false);

  // Custom case form fields
  const [formBoard, setFormBoard] = useState<BoardKey>('SH_MAIN');
  const [formNodeDate, setFormNodeDate] = useState<string>(() => new Date().toISOString().slice(0, 10));
  const [formTitle, setFormTitle] = useState<string>('');
  const [formInflection, setFormInflection] = useState<string>('POLICY_BOTTOM');
  const [formPolicyGrade, setFormPolicyGrade] = useState<string>('A');
  const [formPolicyDirection, setFormPolicyDirection] = useState<string>('EASING');
  const [formPointLevel, setFormPointLevel] = useState<string>('');
  const [formCycleGroup, setFormCycleGroup] = useState<string>('');
  const [formLessons, setFormLessons] = useState<string>('');

  // Policy reactions state
  const [reactions, setReactions] = useState<PolicyReactionItem[]>([]);
  const [loadingReactions, setLoadingReactions] = useState(false);
  const [isTrackingReactions, setIsTrackingReactions] = useState(false);
  const [isAutoArchiving, setIsAutoArchiving] = useState(false);

  // Toast notification
  const [toast, setToast] = useState<{ type: 'success' | 'error' | 'info'; message: string } | null>(null);

  const showToast = useCallback((type: 'success' | 'error' | 'info', message: string) => {
    setToast({ type, message });
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(null), 4500);
    return () => clearTimeout(timer);
  }, [toast]);

  // ESC to close
  useEffect(() => {
    if (!isOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isOpen, onClose]);

  const fetchSnapshot = useCallback(
    async (forceRefresh = false) => {
      setLoadingSnapshot(true);
      try {
        const res = await axios.get('/api/v1/cycle/snapshot', {
          params: forceRefresh ? { force_refresh: true } : undefined,
        });
        const data = (res.data || {}) as CycleSnapshot;
        setSnapshot(data);
        if (!data.analogs || Object.keys(data.analogs).length === 0) {
          try {
            const aRes = await axios.get('/api/v1/cycle/analogs', {
              params: { board: 'ALL', top_k: 3 },
            });
            const aData = aRes.data;
            if (aData && typeof aData === 'object') {
              setAnalogsFallback((aData.analogs || aData) as Partial<Record<BoardKey, AnalogItem[]>>);
            }
          } catch {
            // ignore fallback failure
          }
        }
        if (forceRefresh) {
          showToast('success', '已强制刷新三大板指周期定位与相似拐点');
        }
      } catch (err: any) {
        console.error('Failed to load cycle snapshot:', err);
        showToast('error', `加载周期定位失败：${err?.response?.data?.detail || err?.message || '网络异常'}`);
      } finally {
        setLoadingSnapshot(false);
      }
    },
    [showToast]
  );

  const fetchCases = useCallback(async () => {
    setLoadingCases(true);
    try {
      const params: Record<string, string> = {};
      if (boardFilter !== 'ALL') params.board = boardFilter;
      if (inflectionFilter !== 'ALL') params.inflection_type = inflectionFilter;
      if (keyword.trim()) params.keyword = keyword.trim();
      const res = await axios.get('/api/v1/cycle/cases', { params });
      setCases(normalizeCasesResponse(res.data));
    } catch (err: any) {
      console.error('Failed to load cycle cases:', err);
      showToast('error', `加载历史拐点库失败：${err?.response?.data?.detail || err?.message || '网络异常'}`);
    } finally {
      setLoadingCases(false);
    }
  }, [boardFilter, inflectionFilter, keyword, showToast]);

  const fetchReactions = useCallback(async () => {
    setLoadingReactions(true);
    try {
      const res = await axios.get('/api/v1/cycle/policy-reactions', { params: { limit: 20 } });
      setReactions(normalizeReactionsResponse(res.data));
    } catch (err: any) {
      console.error('Failed to load policy reactions:', err);
      showToast('error', `加载政策应激追踪失败：${err?.response?.data?.detail || err?.message || '网络异常'}`);
    } finally {
      setLoadingReactions(false);
    }
  }, [showToast]);

  useEffect(() => {
    if (!isOpen) return;
    fetchSnapshot(false);
    fetchCases();
    fetchReactions();
  }, [isOpen, fetchSnapshot, fetchCases, fetchReactions]);

  // Refetch cases when filters change while modal is open
  useEffect(() => {
    if (!isOpen) return;
    const timer = setTimeout(() => {
      fetchCases();
    }, 220);
    return () => clearTimeout(timer);
  }, [boardFilter, inflectionFilter, keyword, isOpen, fetchCases]);

  const handleVerifyCases = async () => {
    setIsVerifying(true);
    try {
      const params = boardFilter !== 'ALL' ? { board: boardFilter } : undefined;
      const res = await axios.post('/api/v1/cycle/cases/verify', null, { params });
      const d = res.data || {};
      const verified = d.verified ?? d.VERIFIED ?? 0;
      const mismatch = d.mismatch ?? d.MISMATCH ?? 0;
      const noData = d.no_data ?? d.NO_DATA ?? 0;
      showToast(
        'success',
        `K线核验完成：✅已核验 ${verified} 条 · ⚠️偏差 ${mismatch} 条 · 📡无数据 ${noData} 条`
      );
      await Promise.all([fetchCases(), fetchSnapshot(false)]);
    } catch (err: any) {
      showToast('error', `K线核验失败：${err?.response?.data?.detail || err?.message || '网络异常'}`);
    } finally {
      setIsVerifying(false);
    }
  };

  const handleCreateCase = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formTitle.trim() || !formNodeDate.trim()) {
      showToast('error', '请填写节点日期与拐点标题');
      return;
    }
    setIsSubmittingCase(true);
    try {
      const lessonsArr = formLessons
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter(Boolean);
      const parsedPoint = formPointLevel.trim() ? Number(formPointLevel.trim()) : null;
      const payload = {
        board: formBoard,
        index_symbol: BOARD_INFO[formBoard].symbol,
        node_date: formNodeDate.trim(),
        title: formTitle.trim(),
        inflection_type: formInflection,
        policy_grade: formPolicyGrade,
        policy_direction: formPolicyDirection,
        point_level: parsedPoint !== null && !Number.isNaN(parsedPoint) ? parsedPoint : undefined,
        point_confidence: parsedPoint !== null && !Number.isNaN(parsedPoint) ? 'EXACT' : 'APPROX',
        cycle_group: formCycleGroup.trim() || `${formNodeDate.slice(0, 4)} 自定义周期拐点`,
        lessons: lessonsArr.length > 0 ? lessonsArr : ['用户手动补充的历史拐点记录'],
      };
      await axios.post('/api/v1/cycle/cases', payload);
      showToast('success', `已新增自定义拐点：「${formTitle.trim()}」`);
      setFormTitle('');
      setFormPointLevel('');
      setFormCycleGroup('');
      setFormLessons('');
      setShowCreateForm(false);
      await Promise.all([fetchCases(), fetchSnapshot(false)]);
    } catch (err: any) {
      showToast('error', `保存自定义拐点失败：${err?.response?.data?.detail || err?.message || '请求错误'}`);
    } finally {
      setIsSubmittingCase(false);
    }
  };

  const handleDeleteCase = async (item: CycleCaseItem) => {
    if (!item.id || item.is_builtin) return;
    if (!window.confirm(`确认删除自定义拐点「${item.title || item.case_key}」？`)) return;
    try {
      await axios.delete(`/api/v1/cycle/cases/${item.id}`);
      showToast('success', `已删除拐点「${item.title || item.case_key}」`);
      await Promise.all([fetchCases(), fetchSnapshot(false)]);
    } catch (err: any) {
      showToast('error', `删除失败：${err?.response?.data?.detail || err?.message || '请求错误'}`);
    }
  };

  const handleTrackReactions = async () => {
    setIsTrackingReactions(true);
    try {
      const res = await axios.post('/api/v1/cycle/policy-reactions/track');
      const d = res.data || {};
      const count = d.tracked ?? d.count ?? d.updated ?? 0;
      showToast('success', `政策应激数据回填完成，本次处理 ${count} 条记录`);
      await Promise.all([fetchReactions(), fetchSnapshot(false)]);
    } catch (err: any) {
      showToast('error', `回填应激数据失败：${err?.response?.data?.detail || err?.message || '网络异常'}`);
    } finally {
      setIsTrackingReactions(false);
    }
  };

  const handleAutoArchive = async () => {
    setIsAutoArchiving(true);
    try {
      const res = await axios.post('/api/v1/cycle/auto-archive');
      const d = res.data || {};
      const count = d.archived ?? d.count ?? d.created ?? 0;
      showToast(
        'success',
        count > 0
          ? `自动归档完成，新发现并入库 ${count} 个阶段拐点`
          : '自动归档扫描完成，近期暂无新的未归档拐点'
      );
      await Promise.all([fetchCases(), fetchSnapshot(false)]);
    } catch (err: any) {
      showToast('error', `自动归档失败：${err?.response?.data?.detail || err?.message || '网络异常'}`);
    } finally {
      setIsAutoArchiving(false);
    }
  };

  // Group cases by cycle_group in chronological order
  const groupedCases = useMemo(() => {
    const groupsMap = new Map<string, CycleCaseItem[]>();
    for (const c of cases) {
      const g = (c.cycle_group || '未分组周期').trim();
      const arr = groupsMap.get(g) || [];
      arr.push(c);
      groupsMap.set(g, arr);
    }
    const groups = Array.from(groupsMap.entries()).map(([groupName, items]) => {
      const sortedItems = [...items].sort((a, b) =>
        String(a.node_date || '').localeCompare(String(b.node_date || ''))
      );
      const earliestDate = sortedItems[0]?.node_date || '9999-99-99';
      return { groupName, earliestDate, items: sortedItems };
    });
    groups.sort((a, b) => a.earliestDate.localeCompare(b.earliestDate));
    return groups;
  }, [cases]);

  const effectiveAnalogs = useMemo(() => {
    if (snapshot?.analogs && Object.keys(snapshot.analogs).length > 0) {
      return snapshot.analogs;
    }
    return analogsFallback;
  }, [snapshot, analogsFallback]);

  const effectiveReactions = useMemo(() => {
    if (reactions.length > 0) return reactions;
    return snapshot?.recent_policy_reactions || [];
  }, [reactions, snapshot]);

  if (!isOpen) return null;

  const overallPhaseCode = snapshot?.overall_phase || 'RANGE_ROTATION';
  const overallPhaseMeta = PHASE_STYLE[overallPhaseCode] || PHASE_STYLE.RANGE_ROTATION;
  const overallPhaseLabel = snapshot?.overall_phase_label || overallPhaseMeta.label;
  const divergence = snapshot?.divergence;
  const gearingOverlay = snapshot?.gearing_overlay || {};

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-2 sm:p-4 bg-black/80 backdrop-blur-md"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="relative w-full max-w-6xl max-h-[93vh] rounded-2xl border border-slate-800 bg-slate-950 text-slate-100 shadow-2xl flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Modal Header */}
        <div className="px-5 py-3.5 border-b border-slate-800 flex flex-wrap items-center justify-between gap-3 bg-slate-900/90 flex-shrink-0">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-cyan-500/25 to-indigo-500/25 border border-cyan-500/40 flex items-center justify-center text-cyan-300 shrink-0 text-lg">
              🌀
            </div>
            <div>
              <h2 className="text-sm sm:text-base font-bold text-slate-100 flex flex-wrap items-center gap-2">
                <span>🌀 A股牛熊周期图谱 & 政策拐点经验库</span>
                {typeof snapshot?.case_count === 'number' && (
                  <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">
                    {snapshot.case_count} 拐点 · 已核验 {snapshot.verified_count ?? 0}
                  </span>
                )}
              </h2>
              <p className="text-[11px] text-slate-400">
                上证 / 创业板 / 科创50 · 2005–2025 历史拐点 · 政策应激 · 六态周期换挡
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => fetchSnapshot(true)}
              disabled={loadingSnapshot}
              className="px-3 py-1.5 rounded-xl bg-gradient-to-r from-cyan-600 to-indigo-600 hover:from-cyan-500 hover:to-indigo-500 disabled:opacity-60 text-white text-xs font-bold flex items-center gap-1.5 shadow-md shadow-cyan-950/40 cursor-pointer transition-all"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loadingSnapshot ? 'animate-spin' : ''}`} />
              <span>{loadingSnapshot ? '刷新定位中...' : '刷新周期定位'}</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-slate-800 transition-colors cursor-pointer"
              title="关闭"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        {/* Toast Banner */}
        {toast && (
          <div
            className={`px-5 py-2 text-xs font-medium flex items-center justify-between border-b flex-shrink-0 ${
              toast.type === 'success'
                ? 'bg-emerald-950/80 border-emerald-700/50 text-emerald-200'
                : toast.type === 'error'
                ? 'bg-rose-950/80 border-rose-700/50 text-rose-200'
                : 'bg-indigo-950/80 border-indigo-700/50 text-indigo-200'
            }`}
          >
            <span>{toast.message}</span>
            <button
              type="button"
              onClick={() => setToast(null)}
              className="ml-3 text-slate-400 hover:text-white cursor-pointer"
            >
              ×
            </button>
          </div>
        )}

        {/* Tab Bar */}
        <div className="px-5 py-2.5 border-b border-slate-800/80 bg-slate-900/50 flex flex-wrap items-center justify-between gap-2 flex-shrink-0">
          <div className="flex items-center gap-1.5 bg-slate-950/90 p-1 rounded-xl border border-slate-800">
            <button
              type="button"
              onClick={() => setActiveTab('current')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold flex items-center gap-1.5 transition-all cursor-pointer ${
                activeTab === 'current'
                  ? 'bg-indigo-600 text-white shadow'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/60'
              }`}
            >
              <Compass className="w-3.5 h-3.5" />
              <span>🧭 当前周期定位</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('atlas')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold flex items-center gap-1.5 transition-all cursor-pointer ${
                activeTab === 'atlas'
                  ? 'bg-indigo-600 text-white shadow'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/60'
              }`}
            >
              <ScrollText className="w-3.5 h-3.5" />
              <span>📜 历史拐点图谱</span>
              <span className="text-[10px] font-mono opacity-80">({cases.length})</span>
            </button>
            <button
              type="button"
              onClick={() => setActiveTab('reactions')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold flex items-center gap-1.5 transition-all cursor-pointer ${
                activeTab === 'reactions'
                  ? 'bg-indigo-600 text-white shadow'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/60'
              }`}
            >
              <Zap className="w-3.5 h-3.5" />
              <span>⚡ 政策应激追踪</span>
              <span className="text-[10px] font-mono opacity-80">({effectiveReactions.length})</span>
            </button>
          </div>

          {snapshot?.updated_at && (
            <span className="text-[11px] font-mono text-slate-400">
              更新于：{snapshot.updated_at}
            </span>
          )}
        </div>

        {/* Scrollable Content */}
        <div className="flex-1 overflow-y-auto p-5 space-y-5">
          {/* ===================== TAB 1: CURRENT PHASE ===================== */}
          {activeTab === 'current' && (
            <>
              {/* 3 Board Cards */}
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3.5">
                {BOARD_ORDER.map((bKey) => {
                  const info = BOARD_INFO[bKey];
                  const st = snapshot?.board_states?.[bKey];
                  const phaseCode = st?.phase || 'RANGE_ROTATION';
                  const pStyle = PHASE_STYLE[phaseCode] || PHASE_STYLE.RANGE_ROTATION;
                  const pLabel = st?.phase_label || pStyle.label;
                  const tMeta = TURNOVER_LABEL[st?.turnover_state || 'NORMAL'] || TURNOVER_LABEL.NORMAL;
                  const pct3y = st?.hist_pct_3y;
                  const pctClamped =
                    pct3y !== null && pct3y !== undefined && !Number.isNaN(Number(pct3y))
                      ? Math.max(0, Math.min(100, Number(pct3y)))
                      : null;

                  return (
                    <div
                      key={bKey}
                      className={`rounded-2xl bg-slate-900/90 border ${pStyle.border} p-4 space-y-3 shadow-lg`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-bold text-slate-100">{info.label}</span>
                            <span className="text-[10px] font-mono text-slate-400">{info.symbol}</span>
                          </div>
                          <div className="text-xl font-mono font-bold text-white mt-0.5">
                            {fmtNum(st?.last_close, 2)}
                          </div>
                        </div>
                        <span
                          className={`text-[11px] font-semibold px-2.5 py-1 rounded-full border ${pStyle.badge}`}
                        >
                          {pLabel}
                        </span>
                      </div>

                      {st?.data_ok === false && (
                        <div className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-amber-950/60 border border-amber-600/40 text-amber-200 text-[11px]">
                          <WifiOff className="w-3.5 h-3.5 shrink-0" />
                          <span>指数行情暂不可用，当前为离线保守回退状态</span>
                        </div>
                      )}

                      {/* 3Y Percentile Bar */}
                      <div className="space-y-1">
                        <div className="flex items-center justify-between text-[11px]">
                          <span className="text-slate-400">近3年点位分位</span>
                          <span className="font-mono font-bold text-slate-200">
                            {pctClamped !== null ? `${pctClamped.toFixed(1)}%` : '--'}
                          </span>
                        </div>
                        <div className="w-full h-1.5 rounded-full bg-slate-800 overflow-hidden">
                          <div
                            className={`h-full rounded-full transition-all ${
                              pctClamped !== null && pctClamped >= 80
                                ? 'bg-rose-500'
                                : pctClamped !== null && pctClamped <= 25
                                ? 'bg-cyan-400'
                                : 'bg-indigo-400'
                            }`}
                            style={{ width: `${pctClamped ?? 0}%` }}
                          />
                        </div>
                      </div>

                      {/* Key Metrics Grid */}
                      <div className="grid grid-cols-2 gap-2 text-xs">
                        <div className="px-2.5 py-1.5 rounded-xl bg-slate-950/80 border border-slate-800/80">
                          <div className="text-[10px] text-slate-400">年线(MA250)偏离</div>
                          <div className={`font-mono font-bold ${pctColor(st?.ma250_diff_pct)}`}>
                            {fmtSignedPct(st?.ma250_diff_pct, 2)}
                          </div>
                        </div>
                        <div className="px-2.5 py-1.5 rounded-xl bg-slate-950/80 border border-slate-800/80">
                          <div className="text-[10px] text-slate-400">20日 / 60日涨幅</div>
                          <div className="font-mono font-semibold text-[11px]">
                            <span className={pctColor(st?.ret_20d_pct)}>
                              {fmtSignedPct(st?.ret_20d_pct, 1)}
                            </span>
                            <span className="text-slate-600 mx-1">/</span>
                            <span className={pctColor(st?.ret_60d_pct)}>
                              {fmtSignedPct(st?.ret_60d_pct, 1)}
                            </span>
                          </div>
                        </div>
                      </div>

                      {/* Turnover & Trend Footer */}
                      <div className="flex items-center justify-between pt-1 border-t border-slate-800/70 text-[11px]">
                        <div className="flex items-center gap-1.5">
                          <span className="text-slate-400">量能:</span>
                          <span className={`px-2 py-0.5 rounded-md border text-[10px] font-semibold ${tMeta.cls}`}>
                            {tMeta.text}
                            {st?.vol_ratio_20 !== null && st?.vol_ratio_20 !== undefined
                              ? ` (${fmtNum(st.vol_ratio_20, 2)}x)`
                              : ''}
                          </span>
                        </div>
                        <span className="text-slate-400 font-mono text-[10px]">
                          趋势: {st?.trend_state || '--'}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Board Divergence Banner */}
              {divergence && (
                <div className="rounded-2xl bg-gradient-to-r from-indigo-950/70 via-slate-900 to-cyan-950/60 border border-indigo-500/30 px-4 py-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-2.5">
                    <GitBranch className="w-4 h-4 text-cyan-300 shrink-0" />
                    <div className="text-xs">
                      <span className="font-bold text-cyan-200 mr-2">
                        板块分化监测 · {DIVERGENCE_MODE_LABEL[divergence.mode || ''] || divergence.mode || '综合评估'}
                      </span>
                      {divergence.leader_board && (
                        <span className="px-2 py-0.5 rounded-full text-[10px] bg-cyan-500/20 text-cyan-200 border border-cyan-500/35 mr-2">
                          领涨/主导：{BOARD_INFO[divergence.leader_board as BoardKey]?.label || divergence.leader_board}
                        </span>
                      )}
                      <span className="text-slate-300">{divergence.note || '三大指数暂未出现显著极端背离'}</span>
                    </div>
                  </div>
                </div>
              )}

              {/* Overall Phase & Per-Account Gearing Table */}
              <div className="rounded-2xl bg-slate-900/85 border border-slate-800 overflow-hidden">
                <div className="px-4 py-3 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2 bg-slate-900">
                  <div className="flex items-center gap-2">
                    <Activity className="w-4 h-4 text-indigo-400" />
                    <span className="text-xs sm:text-sm font-bold text-slate-100">
                      全市场综合周期定位 & 四账户换挡矩阵
                    </span>
                  </div>
                  <span
                    className={`text-xs font-bold px-3 py-1 rounded-full border ${overallPhaseMeta.badge}`}
                  >
                    综合判定：{overallPhaseLabel}
                  </span>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-950/70 text-[11px] text-slate-400 border-b border-slate-800">
                      <tr>
                        <th className="px-4 py-2.5 font-semibold">账户模式</th>
                        <th className="px-3 py-2.5 font-semibold">仓位系数</th>
                        <th className="px-3 py-2.5 font-semibold">新开仓闸门</th>
                        <th className="px-3 py-2.5 font-semibold">移动止盈调整</th>
                        <th className="px-3 py-2.5 font-semibold">换挡策略说明</th>
                        <th className="px-4 py-2.5 font-semibold">选股路由提示</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {ACCOUNT_MODES.map((m) => {
                        const ov = gearingOverlay[m.key];
                        const mult = ov?.position_cap_multiplier;
                        const allow = ov?.allow_new_entries;
                        const adj = ov?.trailing_trigger_adj;
                        return (
                          <tr key={m.key} className="hover:bg-slate-800/35 transition-colors">
                            <td className="px-4 py-2.5 font-bold text-slate-100 whitespace-nowrap">
                              {m.emoji} {m.label}
                            </td>
                            <td className="px-3 py-2.5 font-mono font-bold whitespace-nowrap">
                              {mult !== undefined && mult !== null ? (
                                <span
                                  className={
                                    mult < 0.7
                                      ? 'text-amber-300'
                                      : mult > 1.0
                                      ? 'text-emerald-300'
                                      : 'text-slate-200'
                                  }
                                >
                                  ×{Number(mult).toFixed(2)}
                                </span>
                              ) : (
                                '--'
                              )}
                            </td>
                            <td className="px-3 py-2.5 whitespace-nowrap">
                              {allow === undefined ? (
                                <span className="text-slate-500">--</span>
                              ) : allow ? (
                                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/35">
                                  ✅ 允许新开仓
                                </span>
                              ) : (
                                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-500/15 text-rose-300 border border-rose-500/35">
                                  🚫 暂停新开仓
                                </span>
                              )}
                            </td>
                            <td className="px-3 py-2.5 font-mono whitespace-nowrap">
                              {adj !== undefined && adj !== null ? (
                                <span className={adj < 0 ? 'text-amber-300' : adj > 0 ? 'text-cyan-300' : 'text-slate-400'}>
                                  {adj > 0 ? '+' : ''}
                                  {(Number(adj) * 100).toFixed(1)}%
                                </span>
                              ) : (
                                '--'
                              )}
                            </td>
                            <td className="px-3 py-2.5 text-slate-300 leading-relaxed max-w-xs">
                              {ov?.note || '--'}
                            </td>
                            <td className="px-4 py-2.5 text-cyan-200/90 leading-relaxed max-w-xs">
                              {ov?.screener_hint || '--'}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Most Similar Historical Analogs per Board */}
              <div className="space-y-3">
                <div className="flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-amber-300" />
                  <h3 className="text-xs sm:text-sm font-bold text-slate-100">
                    最相似历史拐点 Top（以史为鉴 · 注意类比边界）
                  </h3>
                </div>

                <div className="grid grid-cols-1 lg:grid-cols-3 gap-3.5">
                  {BOARD_ORDER.map((bKey) => {
                    const info = BOARD_INFO[bKey];
                    const list = effectiveAnalogs?.[bKey] || [];
                    return (
                      <div
                        key={bKey}
                        className="rounded-2xl bg-slate-900/80 border border-slate-800 p-3.5 space-y-3"
                      >
                        <div className="flex items-center justify-between border-b border-slate-800 pb-2">
                          <span className={`text-xs font-bold px-2 py-0.5 rounded-md border ${info.accent}`}>
                            {info.label}
                          </span>
                          <span className="text-[10px] text-slate-400 font-mono">
                            Top {list.length} 相似节点
                          </span>
                        </div>

                        {list.length === 0 ? (
                          <div className="text-xs text-slate-500 py-6 text-center">
                            暂无匹配的历史相似拐点
                          </div>
                        ) : (
                          <div className="space-y-2.5">
                            {list.map((an, idx) => {
                              const infMeta =
                                INFLECTION_META[an.inflection_type || ''] || {
                                  label: an.inflection_type || '拐点',
                                  cls: 'bg-slate-800 text-slate-300 border-slate-700',
                                };
                              return (
                                <div
                                  key={`${an.case_key || idx}`}
                                  className="rounded-xl bg-slate-950/85 border border-slate-800/90 p-3 space-y-2"
                                >
                                  <div className="flex items-start justify-between gap-2">
                                    <div className="space-y-1">
                                      <div className="text-xs font-bold text-slate-100 leading-snug">
                                        {an.title || an.case_key}
                                      </div>
                                      <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                                        <span className="font-mono text-slate-400">
                                          {an.node_date || '--'}
                                        </span>
                                        <span className={`px-1.5 py-0.5 rounded border ${infMeta.cls}`}>
                                          {infMeta.label}
                                        </span>
                                      </div>
                                    </div>
                                    <span className="shrink-0 px-2 py-0.5 rounded-full text-[11px] font-mono font-bold bg-amber-500/20 text-amber-200 border border-amber-500/40">
                                      {an.similarity !== undefined && an.similarity !== null
                                        ? `${Math.round(Number(an.similarity))}%`
                                        : '--'}
                                    </span>
                                  </div>

                                  {Array.isArray(an.lessons) && an.lessons.length > 0 && (
                                    <ul className="space-y-1 text-[11px] text-slate-300 list-disc pl-4">
                                      {an.lessons.slice(0, 3).map((ls, li) => (
                                        <li key={li} className="leading-relaxed">
                                          {ls}
                                        </li>
                                      ))}
                                    </ul>
                                  )}

                                  {an.subsequent_move && (
                                    <div className="px-2.5 py-1.5 rounded-lg bg-slate-900 border border-slate-800 text-[11px] text-slate-300">
                                      <span className="text-slate-400 font-semibold">后续演绎：</span>
                                      {an.subsequent_move.move_pct !== null &&
                                        an.subsequent_move.move_pct !== undefined && (
                                          <span
                                            className={`font-mono font-bold mr-1.5 ${pctColor(
                                              an.subsequent_move.move_pct
                                            )}`}
                                          >
                                            {fmtSignedPct(an.subsequent_move.move_pct, 1)}
                                          </span>
                                        )}
                                      <span>{an.subsequent_move.note || an.subsequent_move.next_extreme_date || '--'}</span>
                                    </div>
                                  )}
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            </>
          )}

          {/* ===================== TAB 2: HISTORICAL ATLAS ===================== */}
          {activeTab === 'atlas' && (
            <>
              {/* Filter & Action Toolbar */}
              <div className="rounded-2xl bg-slate-900/85 border border-slate-800 p-3.5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2.5">
                  {/* Board filter pills */}
                  <div className="flex flex-wrap items-center gap-1.5">
                    {(
                      [
                        { id: 'ALL', label: '全部板块' },
                        { id: 'SH_MAIN', label: '上证综指' },
                        { id: 'CHINEXT', label: '创业板指' },
                        { id: 'STAR50', label: '科创50' },
                      ] as const
                    ).map((b) => (
                      <button
                        key={b.id}
                        type="button"
                        onClick={() => setBoardFilter(b.id)}
                        className={`px-3 py-1 rounded-lg text-xs font-semibold border transition-all cursor-pointer ${
                          boardFilter === b.id
                            ? 'bg-indigo-600 text-white border-indigo-500'
                            : 'bg-slate-950 text-slate-400 border-slate-800 hover:text-slate-200'
                        }`}
                      >
                        {b.label}
                      </button>
                    ))}
                  </div>

                  {/* Action Buttons */}
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={handleVerifyCases}
                      disabled={isVerifying}
                      className="px-3 py-1.5 rounded-xl bg-emerald-600/20 hover:bg-emerald-600/35 border border-emerald-500/40 text-emerald-200 text-xs font-bold flex items-center gap-1.5 cursor-pointer disabled:opacity-60 transition-all"
                    >
                      <RefreshCw className={`w-3.5 h-3.5 ${isVerifying ? 'animate-spin' : ''}`} />
                      <span>{isVerifying ? '正在核验K线...' : '🔍 用真实K线核验点位'}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowCreateForm((v) => !v)}
                      className="px-3 py-1.5 rounded-xl bg-indigo-600/25 hover:bg-indigo-600/40 border border-indigo-500/45 text-indigo-200 text-xs font-bold flex items-center gap-1.5 cursor-pointer transition-all"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      <span>+ 补充自定义拐点</span>
                    </button>
                  </div>
                </div>

                {/* Inflection filter + keyword search */}
                <div className="flex flex-wrap items-center gap-2.5">
                  <select
                    value={inflectionFilter}
                    onChange={(e) => setInflectionFilter(e.target.value)}
                    className="bg-slate-950 border border-slate-800 rounded-xl px-3 py-1.5 text-xs text-slate-200 focus:outline-none focus:border-indigo-500"
                  >
                    <option value="ALL">全部拐点类型</option>
                    {Object.entries(INFLECTION_META).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v.label} ({k})
                      </option>
                    ))}
                  </select>

                  <div className="relative flex-1 min-w-[200px]">
                    <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      value={keyword}
                      onChange={(e) => setKeyword(e.target.value)}
                      placeholder="按关键词搜索标题、政策事件、领涨主线或复盘教训..."
                      className="w-full bg-slate-950 border border-slate-800 rounded-xl pl-8 pr-3 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-indigo-500"
                    />
                  </div>
                </div>

                {/* Inline Custom Case Form */}
                {showCreateForm && (
                  <form
                    onSubmit={handleCreateCase}
                    className="mt-2 p-4 rounded-xl bg-slate-950 border border-indigo-500/40 space-y-3"
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-bold text-indigo-300">
                        补充自定义历史/阶段拐点（写入经验库，支持后续删除）
                      </span>
                      <button
                        type="button"
                        onClick={() => setShowCreateForm(false)}
                        className="text-xs text-slate-400 hover:text-white cursor-pointer"
                      >
                        收起
                      </button>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-2.5">
                      <div>
                        <label className="block text-[11px] text-slate-400 mb-1">板块指数</label>
                        <select
                          value={formBoard}
                          onChange={(e) => setFormBoard(e.target.value as BoardKey)}
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        >
                          <option value="SH_MAIN">上证综指 (SH_MAIN)</option>
                          <option value="CHINEXT">创业板指 (CHINEXT)</option>
                          <option value="STAR50">科创50 (STAR50)</option>
                        </select>
                      </div>
                      <div>
                        <label className="block text-[11px] text-slate-400 mb-1">拐点日期 *</label>
                        <input
                          type="date"
                          required
                          value={formNodeDate}
                          onChange={(e) => setFormNodeDate(e.target.value)}
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100 font-mono"
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] text-slate-400 mb-1">拐点类型</label>
                        <select
                          value={formInflection}
                          onChange={(e) => setFormInflection(e.target.value)}
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        >
                          {Object.entries(INFLECTION_META).map(([k, v]) => (
                            <option key={k} value={k}>
                              {v.label}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="block text-[11px] text-slate-400 mb-1">指数点位 (选填)</label>
                        <input
                          type="number"
                          step="0.01"
                          value={formPointLevel}
                          onChange={(e) => setFormPointLevel(e.target.value)}
                          placeholder="如 3150.5"
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100 font-mono"
                        />
                      </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-2.5">
                      <div className="sm:col-span-2">
                        <label className="block text-[11px] text-slate-400 mb-1">拐点标题 *</label>
                        <input
                          type="text"
                          required
                          value={formTitle}
                          onChange={(e) => setFormTitle(e.target.value)}
                          placeholder="例如：重要会议定调稳增长触发放量反转"
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        />
                      </div>
                      <div>
                        <label className="block text-[11px] text-slate-400 mb-1">政策级别</label>
                        <select
                          value={formPolicyGrade}
                          onChange={(e) => setFormPolicyGrade(e.target.value)}
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        >
                          <option value="S">S 级 (制度/流动性拐点)</option>
                          <option value="A">A 级 (宏观/监管信号)</option>
                          <option value="B">B 级 (产业催化)</option>
                        </select>
                      </div>
                      <div>
                        <label className="block text-[11px] text-slate-400 mb-1">政策方向</label>
                        <select
                          value={formPolicyDirection}
                          onChange={(e) => setFormPolicyDirection(e.target.value)}
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        >
                          <option value="EASING">EASING (宽松利好)</option>
                          <option value="TIGHTENING">TIGHTENING (收紧降温)</option>
                          <option value="NEUTRAL">NEUTRAL (中性观察)</option>
                        </select>
                      </div>
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
                      <div>
                        <label className="block text-[11px] text-slate-400 mb-1">所属周期分组 (选填)</label>
                        <input
                          type="text"
                          value={formCycleGroup}
                          onChange={(e) => setFormCycleGroup(e.target.value)}
                          placeholder="如 2024-2025 新质生产力周期"
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        />
                      </div>
                      <div className="md:col-span-2">
                        <label className="block text-[11px] text-slate-400 mb-1">
                          核心教训与操盘经验（每行一条）
                        </label>
                        <textarea
                          rows={2}
                          value={formLessons}
                          onChange={(e) => setFormLessons(e.target.value)}
                          placeholder="第一条经验...&#10;第二条经验..."
                          className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-xs text-slate-100"
                        />
                      </div>
                    </div>

                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => setShowCreateForm(false)}
                        className="px-3 py-1.5 rounded-lg bg-slate-800 text-slate-300 text-xs hover:bg-slate-700 cursor-pointer"
                      >
                        取消
                      </button>
                      <button
                        type="submit"
                        disabled={isSubmittingCase}
                        className="px-4 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-bold disabled:opacity-60 cursor-pointer"
                      >
                        {isSubmittingCase ? '提交中...' : '保存拐点'}
                      </button>
                    </div>
                  </form>
                )}
              </div>

              {/* Vertical Timeline Grouped by cycle_group */}
              {loadingCases ? (
                <div className="py-12 text-center text-xs text-slate-400">正在加载历史拐点图谱...</div>
              ) : groupedCases.length === 0 ? (
                <div className="py-12 text-center text-xs text-slate-500 rounded-2xl border border-dashed border-slate-800">
                  没有符合当前筛选条件的历史拐点
                </div>
              ) : (
                <div className="space-y-6">
                  {groupedCases.map((grp) => (
                    <div key={grp.groupName} className="space-y-3">
                      <div className="flex items-center gap-2.5">
                        <span className="h-2.5 w-2.5 rounded-full bg-cyan-400 shadow shadow-cyan-400/50" />
                        <h3 className="text-xs sm:text-sm font-bold text-cyan-200">{grp.groupName}</h3>
                        <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-slate-900 border border-slate-800 text-slate-400">
                          {grp.items.length} 个关键节点
                        </span>
                      </div>

                      <div className="relative pl-5 border-l-2 border-slate-800 space-y-3.5 ml-1">
                        {grp.items.map((item) => {
                          const bInfo = BOARD_INFO[item.board as BoardKey];
                          const infMeta = INFLECTION_META[item.inflection_type || ''] || {
                            label: item.inflection_type || '拐点',
                            cls: 'bg-slate-800 text-slate-300 border-slate-700',
                          };
                          const dirBadge = getPolicyDirectionBadge(item.policy_direction);
                          const pbKey = item.case_key || String(item.id);
                          const isPbOpen = Boolean(expandedPlaybooks[pbKey]);
                          const hasPlaybook =
                            item.action_playbook && Object.values(item.action_playbook).some(Boolean);

                          return (
                            <div
                              key={pbKey}
                              className="relative rounded-2xl bg-slate-900/90 border border-slate-800 hover:border-slate-700 p-4 space-y-2.5 transition-colors"
                            >
                              {/* Timeline dot */}
                              <span className="absolute -left-[25px] top-5 w-3 h-3 rounded-full bg-slate-950 border-2 border-indigo-400" />

                              {/* Header Row */}
                              <div className="flex flex-wrap items-start justify-between gap-2">
                                <div className="space-y-1">
                                  <div className="flex flex-wrap items-center gap-1.5">
                                    <span className="text-xs font-mono font-bold text-indigo-300">
                                      {item.node_date || '--'}
                                    </span>
                                    {item.point_level !== null && item.point_level !== undefined && (
                                      <span className="text-xs font-mono font-bold text-white bg-slate-950 px-2 py-0.5 rounded border border-slate-800">
                                        {item.point_confidence === 'APPROX' ? '≈' : ''}
                                        {fmtNum(item.point_level, 0)} 点
                                      </span>
                                    )}
                                    <span
                                      className={`text-[10px] px-2 py-0.5 rounded border font-semibold ${
                                        bInfo?.accent || 'bg-slate-800 text-slate-300 border-slate-700'
                                      }`}
                                    >
                                      {bInfo?.short || item.board}
                                    </span>
                                    <span className={`text-[10px] px-2 py-0.5 rounded border font-semibold ${infMeta.cls}`}>
                                      {infMeta.label}
                                    </span>
                                    {item.policy_grade && (
                                      <span
                                        className={`text-[10px] px-1.5 py-0.5 rounded border ${getPolicyGradeBadge(
                                          item.policy_grade
                                        )}`}
                                      >
                                        {item.policy_grade}级
                                      </span>
                                    )}
                                    <span className={`text-[10px] px-2 py-0.5 rounded border ${dirBadge.cls}`}>
                                      {dirBadge.text}
                                    </span>
                                    {item.is_auto_archived && (
                                      <span className="text-[10px] px-2 py-0.5 rounded bg-purple-500/15 text-purple-300 border border-purple-500/35">
                                        自动归档
                                      </span>
                                    )}
                                  </div>
                                  <h4 className="text-sm font-bold text-slate-100">{item.title}</h4>
                                </div>

                                {/* Verification badge + Delete */}
                                <div className="flex items-center gap-2">
                                  {item.verified_status === 'VERIFIED' ? (
                                    <span
                                      className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/35"
                                      title={item.verified_note || '真实K线核验通过'}
                                    >
                                      <CheckCircle2 className="w-3 h-3" />
                                      ✅已核验
                                      {item.verified_point ? ` (${fmtNum(item.verified_point, 0)})` : ''}
                                    </span>
                                  ) : item.verified_status === 'MISMATCH' ? (
                                    <span
                                      className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-200 border border-amber-500/40"
                                      title={item.verified_note || '与K线极值存在偏差'}
                                    >
                                      <AlertTriangle className="w-3 h-3" />
                                      ⚠️偏差
                                    </span>
                                  ) : item.verified_status === 'NO_DATA' ? (
                                    <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-slate-800 text-slate-400 border border-slate-700">
                                      <WifiOff className="w-3 h-3" />
                                      📡无数据
                                    </span>
                                  ) : (
                                    <span className="inline-flex items-center gap-1 text-[10px] px-2 py-0.5 rounded-full bg-slate-800/80 text-slate-400 border border-slate-700">
                                      <Clock className="w-3 h-3" />
                                      ⏳未核验
                                    </span>
                                  )}

                                  {item.is_builtin === false && item.id && (
                                    <button
                                      type="button"
                                      onClick={() => handleDeleteCase(item)}
                                      className="p-1.5 rounded-lg text-slate-400 hover:text-rose-400 hover:bg-rose-950/50 transition-colors cursor-pointer"
                                      title="删除自定义拐点"
                                    >
                                      <Trash2 className="w-3.5 h-3.5" />
                                    </button>
                                  )}
                                </div>
                              </div>

                              {/* Mismatch detail note */}
                              {item.verified_status === 'MISMATCH' && item.verified_note && (
                                <div className="text-[11px] px-2.5 py-1.5 rounded-lg bg-amber-950/50 border border-amber-600/35 text-amber-200">
                                  ⚠️ 核验偏差说明：{item.verified_note}
                                </div>
                              )}

                              {/* Policy Events Chain */}
                              {Array.isArray(item.policy_events) && item.policy_events.length > 0 && (
                                <div className="space-y-1">
                                  <div className="text-[10px] font-semibold text-slate-400 uppercase tracking-wider">
                                    政策与催化链条
                                  </div>
                                  <div className="flex flex-wrap gap-1.5">
                                    {item.policy_events.map((pe, idx) => (
                                      <span
                                        key={idx}
                                        className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-lg bg-slate-950 border border-slate-800 text-slate-200"
                                      >
                                        {pe.date && (
                                          <span className="font-mono text-[10px] text-slate-400">
                                            {pe.date}
                                          </span>
                                        )}
                                        <span>{pe.title}</span>
                                        {pe.grade && (
                                          <span className="text-[10px] font-mono text-amber-300">
                                            [{pe.grade}]
                                          </span>
                                        )}
                                      </span>
                                    ))}
                                  </div>
                                </div>
                              )}

                              {/* Leading Sectors & Board Divergence */}
                              <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11px]">
                                {Array.isArray(item.leading_sectors) && item.leading_sectors.length > 0 && (
                                  <div className="flex flex-wrap items-center gap-1">
                                    <span className="text-slate-400">领涨主线：</span>
                                    {item.leading_sectors.map((sec, si) => (
                                      <span
                                        key={si}
                                        className="px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-200 border border-indigo-500/30 text-[10px]"
                                      >
                                        {sec}
                                      </span>
                                    ))}
                                  </div>
                                )}
                                {item.board_divergence && (
                                  <div className="text-cyan-200/90">
                                    <span className="text-slate-400">板块分化：</span>
                                    {item.board_divergence}
                                  </div>
                                )}
                              </div>

                              {/* Lessons */}
                              {Array.isArray(item.lessons) && item.lessons.length > 0 && (
                                <div className="rounded-xl bg-slate-950/75 border border-slate-800/80 p-2.5">
                                  <div className="text-[10px] font-semibold text-amber-300 mb-1">
                                    核心经验与教训
                                  </div>
                                  <ul className="space-y-1 text-xs text-slate-200 list-disc pl-4">
                                    {item.lessons.map((ls, li) => (
                                      <li key={li} className="leading-relaxed">
                                        {ls}
                                      </li>
                                    ))}
                                  </ul>
                                </div>
                              )}

                              {/* Collapsible Action Playbook */}
                              {hasPlaybook && (
                                <div className="border-t border-slate-800/70 pt-2">
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setExpandedPlaybooks((prev) => ({
                                        ...prev,
                                        [pbKey]: !prev[pbKey],
                                      }))
                                    }
                                    className="flex items-center gap-1.5 text-[11px] font-semibold text-indigo-300 hover:text-indigo-200 cursor-pointer"
                                  >
                                    {isPbOpen ? (
                                      <ChevronUp className="w-3.5 h-3.5" />
                                    ) : (
                                      <ChevronDown className="w-3.5 h-3.5" />
                                    )}
                                    <span>{isPbOpen ? '收起四账户应对剧本' : '展开四账户应对剧本'}</span>
                                  </button>

                                  {isPbOpen && (
                                    <div className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-2">
                                      {ACCOUNT_MODES.map((m) => {
                                        const txt = item.action_playbook?.[m.key];
                                        if (!txt) return null;
                                        return (
                                          <div
                                            key={m.key}
                                            className="p-2.5 rounded-xl bg-slate-950 border border-slate-800 text-[11px]"
                                          >
                                            <div className="font-bold text-slate-200 mb-0.5">
                                              {m.emoji} {m.label}账户
                                            </div>
                                            <div className="text-slate-300 leading-relaxed">{txt}</div>
                                          </div>
                                        );
                                      })}
                                    </div>
                                  )}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </>
          )}

          {/* ===================== TAB 3: POLICY REACTIONS ===================== */}
          {activeTab === 'reactions' && (
            <>
              <div className="rounded-2xl bg-slate-900/85 border border-slate-800 p-4 flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-0.5">
                  <h3 className="text-xs sm:text-sm font-bold text-slate-100">
                    政策发布后市场应激追踪（T+1 / T+5 / T+20 涨跌幅定性）
                  </h3>
                  <p className="text-[11px] text-slate-400">
                    识别「利空钝化=见底信号」与「利好高开低走=滞涨预警」，辅助判断市场真实强弱
                  </p>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={handleTrackReactions}
                    disabled={isTrackingReactions}
                    className="px-3.5 py-1.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 disabled:opacity-60 text-white text-xs font-bold flex items-center gap-1.5 cursor-pointer transition-all"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${isTrackingReactions ? 'animate-spin' : ''}`} />
                    <span>{isTrackingReactions ? '回填中...' : '立即回填应激数据'}</span>
                  </button>
                  <button
                    type="button"
                    onClick={handleAutoArchive}
                    disabled={isAutoArchiving}
                    className="px-3.5 py-1.5 rounded-xl bg-purple-600/25 hover:bg-purple-600/40 border border-purple-500/45 disabled:opacity-60 text-purple-200 text-xs font-bold flex items-center gap-1.5 cursor-pointer transition-all"
                  >
                    <Sparkles className="w-3.5 h-3.5" />
                    <span>{isAutoArchiving ? '扫描归档中...' : '自动归档新拐点'}</span>
                  </button>
                </div>
              </div>

              <div className="rounded-2xl bg-slate-900/85 border border-slate-800 overflow-hidden">
                {loadingReactions ? (
                  <div className="py-12 text-center text-xs text-slate-400">正在加载政策应激记录...</div>
                ) : effectiveReactions.length === 0 ? (
                  <div className="py-12 text-center text-xs text-slate-500">
                    暂无政策应激追踪记录，可点击上方「立即回填应激数据」触发统计
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-950/75 text-[11px] text-slate-400 border-b border-slate-800">
                        <tr>
                          <th className="px-4 py-2.5 font-semibold whitespace-nowrap">日期</th>
                          <th className="px-3 py-2.5 font-semibold">政策事件</th>
                          <th className="px-3 py-2.5 font-semibold whitespace-nowrap">级别/方向</th>
                          <th className="px-3 py-2.5 font-semibold whitespace-nowrap">上证 T+1/5/20</th>
                          <th className="px-3 py-2.5 font-semibold whitespace-nowrap">创业板 T+1/5/20</th>
                          <th className="px-3 py-2.5 font-semibold whitespace-nowrap">科创50 T+1/5/20</th>
                          <th className="px-4 py-2.5 font-semibold whitespace-nowrap">应激定性</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/70">
                        {effectiveReactions.map((rec, idx) => {
                          const br = parseBoardReactions(rec);
                          const dirBadge = getPolicyDirectionBadge(rec.policy_direction);
                          const reactBadge = getReactionBadge(rec.reaction_label);

                          const renderBoardCell = (bKey: BoardKey) => {
                            const m = br[bKey];
                            if (!m) return <span className="text-slate-500 font-mono">--</span>;
                            return (
                              <div className="font-mono text-[11px] whitespace-nowrap space-x-1">
                                <span className={pctColor(m.t1_pct)}>{fmtSignedPct(m.t1_pct, 1)}</span>
                                <span className="text-slate-600">/</span>
                                <span className={pctColor(m.t5_pct)}>{fmtSignedPct(m.t5_pct, 1)}</span>
                                <span className="text-slate-600">/</span>
                                <span className={pctColor(m.t20_pct)}>{fmtSignedPct(m.t20_pct, 1)}</span>
                              </div>
                            );
                          };

                          return (
                            <tr
                              key={rec.id ?? `${rec.published_date}-${idx}`}
                              className="hover:bg-slate-800/35 transition-colors"
                            >
                              <td className="px-4 py-3 font-mono text-slate-300 whitespace-nowrap">
                                {rec.published_date || '--'}
                              </td>
                              <td className="px-3 py-3 font-medium text-slate-100 max-w-xs leading-snug">
                                {rec.title || '--'}
                              </td>
                              <td className="px-3 py-3 whitespace-nowrap">
                                <div className="flex items-center gap-1">
                                  <span
                                    className={`text-[10px] px-1.5 py-0.5 rounded border ${getPolicyGradeBadge(
                                      rec.policy_grade
                                    )}`}
                                  >
                                    {rec.policy_grade || 'B'}级
                                  </span>
                                  <span className={`text-[10px] px-1.5 py-0.5 rounded border ${dirBadge.cls}`}>
                                    {dirBadge.text}
                                  </span>
                                </div>
                              </td>
                              <td className="px-3 py-3">{renderBoardCell('SH_MAIN')}</td>
                              <td className="px-3 py-3">{renderBoardCell('CHINEXT')}</td>
                              <td className="px-3 py-3">{renderBoardCell('STAR50')}</td>
                              <td className="px-4 py-3 whitespace-nowrap">
                                <span
                                  className={`inline-flex items-center gap-1 text-[11px] font-bold px-2.5 py-0.5 rounded-full border ${reactBadge.cls}`}
                                >
                                  <span>{reactBadge.text}</span>
                                  {reactBadge.hint && !reactBadge.text.includes(reactBadge.hint) && (
                                    <span className="text-[10px] opacity-90">({reactBadge.hint})</span>
                                  )}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
};

export default CycleAtlasModal;
