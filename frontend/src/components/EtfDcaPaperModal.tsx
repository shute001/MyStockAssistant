import React, { useState, useEffect, useCallback, useMemo } from 'react';
import axios from 'axios';
import {
  X,
  RefreshCw,
  Plus,
  Play,
  Pause,
  Trash2,
  Shield,
  TrendingUp,
  Layers,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Sparkles,
  FlaskConical,
  Activity,
  AlertTriangle,
  Compass,
} from 'lucide-react';
import {
  ACCOUNT_META,
  ACCOUNT_MODE_ORDER,
  AccountBookData,
  AccountMode,
  CrossSleeveRisk,
  DcaCandidate,
  EquityAccountMode,
  MirrorSignalItem,
  PaperPlan,
  ScreenerDcaCandidate,
  ScreenerRoutingItem,
  StockPaperPositionItem,
  fmtMoney,
  fmtSignedMoney,
  fmtSignedPct,
  normalizeAccountMode,
  normalizeRegimeRows,
} from './paper-center/types';
import { AccountSwitcherStrip } from './paper-center/AccountSwitcherStrip';
import { MirrorSignalBar } from './paper-center/MirrorSignalBar';
import { EquityAccountView } from './paper-center/EquityAccountView';
import { EvolutionWorkbench } from './paper-center/EvolutionWorkbench';

interface EtfDcaPaperModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSelectStock?: (symbol: string) => void;
}

type TopTab = 'accounts' | 'opportunities' | 'evolution';
type OpportunitySubTab = 'etf_scanner' | 'routing_queue';
type RoutingFilterMode = 'ALL' | AccountMode;

export const EtfDcaPaperModal: React.FC<EtfDcaPaperModalProps> = ({
  isOpen,
  onClose,
  onSelectStock,
}) => {
  // Top-level 3 tabs + active account + opportunity sub-switcher
  const [topTab, setTopTab] = useState<TopTab>('accounts');
  const [activeAccount, setActiveAccount] = useState<AccountMode>('MID_TERM');
  const [oppSubTab, setOppSubTab] = useState<OpportunitySubTab>('etf_scanner');
  const [routingFilter, setRoutingFilter] = useState<RoutingFilterMode>('ALL');

  // Unified Overview state
  const [overview, setOverview] = useState<any>(null);
  const [isLoadingOverview, setIsLoadingOverview] = useState(false);

  // ETF Scanner state
  const [candidates, setCandidates] = useState<DcaCandidate[]>([]);
  const [isScanning, setIsScanning] = useState(false);

  // Stepping & toast notices
  const [isStepping, setIsStepping] = useState(false);
  const [stepNotice, setStepNotice] = useState<string | null>(null);

  // Equity account action states
  const [closingPosId, setClosingPosId] = useState<number | null>(null);
  const [isResettingAccount, setIsResettingAccount] = useState(false);

  // Manual open state for routing queue
  const [manualOpeningKey, setManualOpeningKey] = useState<string | null>(null);

  // ETF DCA Book states (preserving inline edit & create config)
  const [expandedPlanId, setExpandedPlanId] = useState<number | null>(null);
  const [editingPlanId, setEditingPlanId] = useState<number | null>(null);
  const [editPlanPerAmt, setEditPlanPerAmt] = useState<number>(1500);
  const [editPlanTranches, setEditPlanTranches] = useState<number>(20);
  const [editPlanBudget, setEditPlanBudget] = useState<number>(30000);
  const [editPlanInterval, setEditPlanInterval] = useState<number>(10);
  const [isSavingPlanEdit, setIsSavingPlanEdit] = useState(false);

  const [creatingSym, setCreatingSym] = useState<string | null>(null);
  const [budgetInput, setBudgetInput] = useState<number>(30000);
  const [intervalInput, setIntervalInput] = useState<number>(5);
  const [tranchesInput, setTranchesInput] = useState<number>(20);
  const [perInstallmentInput, setPerInstallmentInput] = useState<number>(1500);

  const showToast = useCallback((msg: string, ms = 4500) => {
    setStepNotice(msg);
    setTimeout(() => {
      setStepNotice((prev) => (prev === msg ? null : prev));
    }, ms);
  }, []);

  const handlePerInstallmentChange = (rawVal: number) => {
    const val = Math.max(100, Math.round(rawVal || 100));
    setPerInstallmentInput(val);
    setBudgetInput(Math.max(1000, Math.round(val * Math.max(tranchesInput, 2))));
  };

  const handleTranchesChange = (rawVal: number) => {
    const val = Math.max(2, Math.min(200, Math.round(rawVal || 2)));
    setTranchesInput(val);
    setBudgetInput(Math.max(1000, Math.round(perInstallmentInput * val)));
  };

  const handleBudgetChange = (rawVal: number) => {
    const val = Math.max(1000, Math.round(rawVal || 1000));
    setBudgetInput(val);
    setPerInstallmentInput(Math.max(100, Math.round(val / Math.max(tranchesInput, 2))));
  };

  const loadOverview = useCallback(async () => {
    setIsLoadingOverview(true);
    try {
      const res = await axios.get('/api/v1/paper-center/overview');
      setOverview(res.data || null);
    } catch (err) {
      console.error('Failed loading unified paper center overview:', err);
      // Graceful fallback to ETF plans endpoint if unified endpoint temporarily unavailable
      try {
        const etfRes = await axios.get('/api/v1/etf-dca/plans');
        setOverview((prev: any) => ({
          ...(prev || {}),
          etf_track: {
            summary: etfRes.data?.summary || null,
            plans: etfRes.data?.plans || [],
            dca_candidates_from_screener: [],
          },
        }));
      } catch {
        // ignore secondary fallback error
      }
    } finally {
      setIsLoadingOverview(false);
    }
  }, []);

  const loadCandidates = useCallback(async () => {
    setIsScanning(true);
    try {
      const res = await axios.get('/api/v1/etf-dca/candidates?limit=20');
      setCandidates(res.data?.candidates || []);
    } catch (err) {
      console.error('Failed scanning ETF DCA candidates:', err);
    } finally {
      setIsScanning(false);
    }
  }, []);

  useEffect(() => {
    if (!isOpen) return;
    loadOverview();
    loadCandidates();
  }, [isOpen, loadOverview, loadCandidates]);

  // Step all 4 accounts
  const handleStepAllAccounts = async () => {
    setIsStepping(true);
    try {
      const res = await axios.post('/api/v1/paper-center/step-all?push_wechat=false');
      const data = res.data || {};
      const stockTriggered = (data.stock_step?.triggered_actions || []).length;
      const etfTriggered = (data.etf_step?.triggered_actions || []).length;
      const totalTriggered = data.total_triggered ?? stockTriggered + etfTriggered;
      if (totalTriggered > 0) {
        showToast(
          `✅ 四账户巡检完成：触发 ${totalTriggered} 笔调仓（个股三账本 ${stockTriggered} 笔 / ETF定投 ${etfTriggered} 笔），已在顶部信号栏就绪`
        );
      } else {
        const sEval = data.stock_step?.evaluated ?? 0;
        const eEval = data.etf_step?.evaluated ?? 0;
        showToast(
          `✅ 四账户巡检完成：已核验 ${sEval} 只股票持仓 + ${eEval} 个ETF定投计划，今日暂无新触发。`
        );
      }
      await loadOverview();
    } catch (err: any) {
      alert('四账户模拟盘巡检失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setIsStepping(false);
    }
  };

  // Manual close stock paper position
  const handleManualCloseStock = async (pos: StockPaperPositionItem) => {
    if (!confirm(`确定按当前实时市价模拟平仓 ${pos.name}(${pos.symbol}) × ${pos.shares}股 吗？`)) {
      return;
    }
    setClosingPosId(pos.id);
    try {
      const res = await axios.post(`/api/v1/paper-center/stock-track/close/${pos.id}`);
      showToast(res.data?.message || `✅ 已模拟平仓 ${pos.name}(${pos.symbol})`);
      await loadOverview();
    } catch (err: any) {
      alert('模拟平仓失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setClosingPosId(null);
    }
  };

  // Single-account reset (SHORT_TERM | MID_TERM | LONG_TERM)
  const handleResetEquityAccount = async (mode: EquityAccountMode) => {
    const meta = ACCOUNT_META[mode];
    if (
      !confirm(
        `⚠️ 确定仅重置【${meta.label}】吗？\n这将清空该账本的模拟持仓与历史成交流水，恢复 ¥${fmtMoney(
          meta.defaultCapital,
          0
        )} 初始本金（不会影响其他三个账户）。`
      )
    ) {
      return;
    }
    setIsResettingAccount(true);
    try {
      const res = await axios.post(
        `/api/v1/paper-center/stock-track/reset?account_mode=${mode}`
      );
      showToast(
        res.data?.message ||
          `✅ ${meta.label} 已重置为 ¥${fmtMoney(meta.defaultCapital, 0)}`
      );
      await loadOverview();
    } catch (err: any) {
      alert('重置模拟账本失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setIsResettingAccount(false);
    }
  };

  // Manual open from AI Screener 4-mode routing queue
  const handleManualOpenRouting = async (item: ScreenerRoutingItem) => {
    const mode = normalizeAccountMode(item.resolved_account_mode);
    const key = `${item.symbol}-${mode}-${item.id ?? ''}`;
    setManualOpeningKey(key);
    try {
      const res = await axios.post('/api/v1/paper-center/manual-open', {
        symbol: item.symbol,
        name: item.name,
        account_mode: mode,
        strategy_id: item.strategy_id || undefined,
        stop_loss_price: item.stop_loss_price ?? null,
        target_price: item.target_price ?? null,
      });
      showToast(
        res.data?.message ||
          `✅ 已将 ${item.name}(${item.symbol}) 手动入账至【${ACCOUNT_META[mode].label}】`
      );
      await Promise.all([loadOverview(), loadCandidates()]);
      setActiveAccount(mode);
      setTopTab('accounts');
    } catch (err: any) {
      alert('手动入账失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setManualOpeningKey(null);
    }
  };

  // ETF DCA inline plan editor
  const openPlanEditor = (plan: PaperPlan) => {
    if (editingPlanId === plan.id) {
      setEditingPlanId(null);
      return;
    }
    const perAmt =
      plan.per_installment_amount && plan.per_installment_amount > 0
        ? Math.round(plan.per_installment_amount)
        : Math.max(100, Math.round(plan.total_budget / Math.max(plan.base_tranches || 1, 1)));
    setEditPlanPerAmt(perAmt);
    setEditPlanTranches(plan.base_tranches || 20);
    setEditPlanBudget(Math.round(plan.total_budget || perAmt * (plan.base_tranches || 20)));
    setEditPlanInterval(plan.dca_interval_days || 10);
    setEditingPlanId(plan.id);
  };

  const handleSavePlanEdit = async (planId: number) => {
    setIsSavingPlanEdit(true);
    try {
      await axios.put(`/api/v1/etf-dca/plans/${planId}`, {
        total_budget: Math.max(1000, editPlanBudget),
        base_tranches: Math.max(2, Math.min(200, editPlanTranches)),
        per_installment_amount: Math.max(100, editPlanPerAmt),
        dca_interval_days: Math.max(1, editPlanInterval),
      });
      setEditingPlanId(null);
      showToast(
        `✅ 定投计划参数已更新：每次基准 ¥${fmtMoney(editPlanPerAmt, 0)} × ${editPlanTranches} 份`
      );
      await loadOverview();
    } catch (err: any) {
      alert('更新定投参数失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setIsSavingPlanEdit(false);
    }
  };

  // Start ETF DCA plan (from scanner or from AI screener candidate)
  const handleStartPaperPlan = async (item: {
    symbol: string;
    name: string;
    recommended_strategy_id?: string;
    strategy_id?: string;
  }) => {
    setCreatingSym(item.symbol);
    try {
      const rawStrat =
        item.recommended_strategy_id || item.strategy_id || 'ETF_WEEKLY_INFLECTION_DCA';
      const strat = rawStrat.endsWith('_DCA') ? rawStrat : 'ETF_WEEKLY_INFLECTION_DCA';
      const res = await axios.post('/api/v1/etf-dca/plans', {
        symbol: item.symbol,
        name: item.name,
        strategy_id: strat,
        total_budget: budgetInput,
        base_tranches: tranchesInput,
        per_installment_amount: perInstallmentInput,
        dca_interval_days: intervalInput,
        max_entry_pct:
          strat === 'ETF_WEEKLY_INFLECTION_DCA'
            ? 55
            : strat === 'ETF_VALUE_PYRAMID_DCA'
            ? 50
            : 45,
        buy_initial_now: true,
      });
      showToast(res.data?.message || `✅ 已开启 ${item.name} 定投模拟盘`);
      await Promise.all([loadOverview(), loadCandidates()]);
      setActiveAccount('ETF_DCA');
      setTopTab('accounts');
    } catch (err: any) {
      alert('开启ETF定投模拟盘失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setCreatingSym(null);
    }
  };

  const handleTogglePlanStatus = async (plan: PaperPlan) => {
    const nextStatus = plan.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE';
    try {
      await axios.put(`/api/v1/etf-dca/plans/${plan.id}`, { status: nextStatus });
      await loadOverview();
    } catch {
      alert('更新定投计划状态失败');
    }
  };

  const handleDeletePlan = async (planId: number) => {
    if (!confirm('确定删除该 ETF 定投模拟盘计划及全部模拟流水吗？')) return;
    try {
      await axios.delete(`/api/v1/etf-dca/plans/${planId}`);
      await Promise.all([loadOverview(), loadCandidates()]);
    } catch {
      alert('删除计划失败');
    }
  };

  // Build resilient 4-account dictionary with fallback to legacy stock_track/etf_track
  const accountsMap: Record<AccountMode, AccountBookData> = useMemo(() => {
    const rawAccounts = overview?.accounts || {};
    const legacyStock = overview?.stock_track || {};
    const legacyEtf = overview?.etf_track || {};
    const legacyEtfSummary = legacyEtf?.summary || {};

    const buildAccount = (mode: AccountMode): AccountBookData => {
      const meta = ACCOUNT_META[mode];
      if (rawAccounts[mode]) {
        return {
          account_mode: mode,
          label: meta.label,
          initial_capital: meta.defaultCapital,
          max_positions: meta.defaultMaxPositions,
          exit_rule_summary: meta.defaultExitRule,
          macro_gate_summary: meta.defaultMacroGate,
          cadence_label: meta.defaultCadence,
          ...rawAccounts[mode],
        };
      }
      if (mode === 'ETF_DCA') {
        const plans: PaperPlan[] = legacyEtf?.plans || [];
        return {
          account_mode: 'ETF_DCA',
          label: meta.label,
          initial_capital: meta.defaultCapital,
          cash: Math.max(0, meta.defaultCapital - Number(legacyEtfSummary.total_invested || 0)),
          market_value: Number(legacyEtfSummary.total_market_value || 0),
          total_equity:
            meta.defaultCapital + Number(legacyEtfSummary.total_pnl || 0),
          total_invested: Number(legacyEtfSummary.total_invested || 0),
          unrealized_pnl: Number(legacyEtfSummary.total_unrealized_pnl || 0),
          realized_pnl: Number(legacyEtfSummary.total_realized_pnl || 0),
          total_pnl: Number(legacyEtfSummary.total_pnl || 0),
          total_return_pct: Number(legacyEtfSummary.total_return_pct || 0),
          open_count:
            legacyEtfSummary.active_count ??
            plans.filter((p) => p.status === 'ACTIVE').length,
          max_positions: meta.defaultMaxPositions,
          exit_rule_summary: meta.defaultExitRule,
          macro_gate_summary: meta.defaultMacroGate,
          cadence_label: meta.defaultCadence,
          plans,
          xirr_pct: legacyEtfSummary.xirr_pct ?? null,
        };
      }
      if (mode === 'MID_TERM') {
        return {
          account_mode: 'MID_TERM',
          label: meta.label,
          initial_capital: legacyStock.initial_capital ?? meta.defaultCapital,
          cash: legacyStock.cash ?? meta.defaultCapital,
          market_value: legacyStock.market_value ?? 0,
          total_equity: legacyStock.equity ?? legacyStock.initial_capital ?? meta.defaultCapital,
          unrealized_pnl: legacyStock.unrealized_pnl ?? 0,
          realized_pnl: legacyStock.realized_pnl ?? 0,
          total_pnl:
            Number(legacyStock.realized_pnl || 0) + Number(legacyStock.unrealized_pnl || 0),
          total_return_pct: legacyStock.total_return_pct ?? 0,
          open_count: (legacyStock.open_positions || []).length,
          max_positions: legacyStock.max_positions ?? meta.defaultMaxPositions,
          exit_rule_summary: meta.defaultExitRule,
          macro_gate_summary: meta.defaultMacroGate,
          cadence_label: meta.defaultCadence,
          diagnostics: legacyStock.diagnostics || {},
          open_positions: legacyStock.open_positions || [],
          trade_logs: legacyStock.trade_logs || [],
        };
      }
      return {
        account_mode: mode,
        label: meta.label,
        initial_capital: meta.defaultCapital,
        cash: meta.defaultCapital,
        market_value: 0,
        total_equity: meta.defaultCapital,
        unrealized_pnl: 0,
        realized_pnl: 0,
        total_pnl: 0,
        total_return_pct: 0,
        open_count: 0,
        max_positions: meta.defaultMaxPositions,
        exit_rule_summary: meta.defaultExitRule,
        macro_gate_summary: meta.defaultMacroGate,
        cadence_label: meta.defaultCadence,
        diagnostics: {},
        open_positions: [],
        trade_logs: [],
      };
    };

    return {
      SHORT_TERM: buildAccount('SHORT_TERM'),
      MID_TERM: buildAccount('MID_TERM'),
      LONG_TERM: buildAccount('LONG_TERM'),
      ETF_DCA: buildAccount('ETF_DCA'),
    };
  }, [overview]);

  const todayMirrorSignals: MirrorSignalItem[] = overview?.today_mirror_signals || [];

  const todaySignalsByMode = useMemo(() => {
    const counts: Partial<Record<AccountMode, number>> = {};
    for (const sig of todayMirrorSignals) {
      const m = normalizeAccountMode(sig.account_mode);
      counts[m] = (counts[m] || 0) + 1;
    }
    return counts;
  }, [todayMirrorSignals]);

  const crossSleeveRisk: CrossSleeveRisk = overview?.cross_sleeve_risk || {
    duplicate_symbols: [],
    sector_exposures: [],
    warnings: [],
  };
  const overweightSectors = (crossSleeveRisk.sector_exposures || []).filter((s) =>
    Boolean(s.is_overweight)
  );
  const showCrossSleeveAlert =
    (crossSleeveRisk.warnings || []).length > 0 ||
    (crossSleeveRisk.duplicate_symbols || []).length > 0 ||
    overweightSectors.length > 0;

  const screenerRoutingQueue: ScreenerRoutingItem[] = overview?.screener_routing_queue || [];
  const filteredRoutingQueue = useMemo(() => {
    if (routingFilter === 'ALL') return screenerRoutingQueue;
    return screenerRoutingQueue.filter(
      (item) => normalizeAccountMode(item.resolved_account_mode) === routingFilter
    );
  }, [screenerRoutingQueue, routingFilter]);

  if (!isOpen) return null;

  // Derived combined summary & ETF DCA data
  const combined = overview?.combined_summary || {};
  const etfAccount = accountsMap.ETF_DCA;
  const etfTrack = overview?.etf_track || {};
  const etfSummary = etfTrack?.summary || null;
  const etfPlans: PaperPlan[] = etfAccount.plans || etfTrack?.plans || [];
  const screenerDcaCandidates: ScreenerDcaCandidate[] =
    etfTrack?.dca_candidates_from_screener || [];
  const activeEtfSymbols = new Set(etfPlans.map((p) => p.symbol));
  const etfAggregateXirr = etfAccount.xirr_pct ?? etfSummary?.xirr_pct ?? null;

  const combinedEquity =
    combined.total_virtual_equity ??
    combined.total_equity ??
    ACCOUNT_MODE_ORDER.reduce(
      (acc, m) => acc + Number(accountsMap[m]?.total_equity ?? 0),
      0
    );
  const combinedMarketVal =
    combined.total_market_value ??
    ACCOUNT_MODE_ORDER.reduce(
      (acc, m) => acc + Number(accountsMap[m]?.market_value ?? 0),
      0
    );
  const combinedPnl =
    combined.total_pnl ??
    ACCOUNT_MODE_ORDER.reduce((acc, m) => acc + Number(accountsMap[m]?.total_pnl ?? 0), 0);
  const combinedRetPct =
    combined.total_return_pct ??
    (combinedEquity > 0
      ? Number(((combinedPnl / Math.max(combinedEquity - combinedPnl, 1)) * 100).toFixed(2))
      : 0);
  const activeStockPosCount =
    combined.active_positions_count ??
    Number(accountsMap.SHORT_TERM.open_count || 0) +
      Number(accountsMap.MID_TERM.open_count || 0) +
      Number(accountsMap.LONG_TERM.open_count || 0);
  const activeDcaPlansCount =
    combined.active_dca_plans_count ??
    etfPlans.filter((p) => p.status === 'ACTIVE').length;

  const totalEquityMaxSlots =
    Number(accountsMap.SHORT_TERM.max_positions || 3) +
    Number(accountsMap.MID_TERM.max_positions || 4) +
    Number(accountsMap.LONG_TERM.max_positions || 5);

  const fallbackByRegime = normalizeRegimeRows(overview?.stock_track?.diagnostics?.by_regime);
  const suitableEtfCount = candidates.filter((c) => c.suitable_now).length;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-2 sm:p-4 bg-black/80 backdrop-blur-md">
      <div className="relative w-full max-w-6xl max-h-[93vh] rounded-2xl border border-slate-800 bg-slate-950 text-slate-100 shadow-2xl flex flex-col overflow-hidden">
        {/* Modal Header */}
        <div className="px-5 py-3.5 border-b border-slate-800 flex flex-wrap items-center justify-between gap-3 bg-slate-900/90 flex-shrink-0">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-indigo-500/25 to-emerald-500/25 border border-emerald-500/40 flex items-center justify-center text-emerald-300 shrink-0">
              <Shield className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-sm sm:text-base font-bold text-slate-100 flex flex-wrap items-center gap-2">
                <span>四账户模拟盘 & 分层进化中心</span>
                <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-indigo-500/15 text-indigo-300 border border-indigo-500/30">
                  短线 · 中线 · 长线 · ETF定投
                </span>
              </h2>
              <p className="text-[11px] text-slate-400">
                短线 / 中线 / 长线 / ETF定投独立资金·槽位·出场引擎 · 跨账本风控 · 回测闸门真闭环
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleStepAllAccounts}
              disabled={isStepping}
              className="px-3.5 py-1.5 rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 disabled:opacity-60 text-white text-xs font-bold flex items-center gap-1.5 shadow-md shadow-emerald-950/40 cursor-pointer transition-all"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isStepping ? 'animate-spin' : ''}`} />
              <span>{isStepping ? '四账户行情巡检中...' : '🔄 一键巡检四账户'}</span>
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

        {/* Combined Assets Strip */}
        <div className="px-5 py-2.5 border-b border-slate-800/80 bg-gradient-to-r from-slate-950 via-slate-900/70 to-slate-950 flex-shrink-0">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
            <div className="px-3 py-2 rounded-xl bg-slate-900/90 border border-slate-800/90 flex items-center justify-between">
              <div>
                <div className="text-[10px] text-slate-400">四账户合并虚拟总资产</div>
                <div className="text-sm sm:text-base font-bold font-mono text-slate-100">
                  ¥{fmtMoney(combinedEquity, 0)}
                </div>
              </div>
              <Activity className="w-4 h-4 text-indigo-400 opacity-75" />
            </div>

            <div className="px-3 py-2 rounded-xl bg-slate-900/90 border border-slate-800/90 flex items-center justify-between">
              <div>
                <div className="text-[10px] text-slate-400">四账户合并在持市值</div>
                <div className="text-sm sm:text-base font-bold font-mono text-sky-300">
                  ¥{fmtMoney(combinedMarketVal, 0)}
                </div>
              </div>
              <Layers className="w-4 h-4 text-sky-400 opacity-75" />
            </div>

            <div className="px-3 py-2 rounded-xl bg-slate-900/90 border border-slate-800/90 flex items-center justify-between">
              <div>
                <div className="text-[10px] text-slate-400">合并累计盈亏 / 收益率</div>
                <div
                  className={`text-sm sm:text-base font-bold font-mono ${
                    combinedPnl >= 0 ? 'text-rose-400' : 'text-emerald-400'
                  }`}
                >
                  {fmtSignedMoney(combinedPnl, 0)}{' '}
                  <span className="text-[11px]">({fmtSignedPct(combinedRetPct)})</span>
                </div>
              </div>
              <TrendingUp
                className={`w-4 h-4 ${
                  combinedPnl >= 0 ? 'text-rose-400' : 'text-emerald-400'
                } opacity-75`}
              />
            </div>

            <div className="px-3 py-2 rounded-xl bg-slate-900/90 border border-slate-800/90 flex items-center justify-between">
              <div>
                <div className="text-[10px] text-slate-400">四账户活跃头寸</div>
                <div className="text-xs sm:text-sm font-bold font-mono text-slate-200 mt-0.5">
                  <span className="text-indigo-300">
                    股票 {activeStockPosCount}/{totalEquityMaxSlots}
                  </span>
                  <span className="text-slate-600 mx-1.5">·</span>
                  <span className="text-emerald-300">定投 {activeDcaPlansCount}</span>
                </div>
              </div>
              <button
                type="button"
                onClick={loadOverview}
                disabled={isLoadingOverview}
                className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-400 hover:text-slate-100 cursor-pointer"
                title="刷新四账户资产总览"
              >
                <RefreshCw
                  className={`w-3.5 h-3.5 ${isLoadingOverview ? 'animate-spin text-indigo-400' : ''}`}
                />
              </button>
            </div>
          </div>

          {stepNotice && (
            <div className="mt-2 px-3 py-1.5 rounded-lg bg-emerald-950/70 border border-emerald-500/40 text-emerald-300 text-[11px] font-semibold flex items-center justify-between">
              <span>{stepNotice}</span>
              <button
                type="button"
                onClick={() => setStepNotice(null)}
                className="text-emerald-400/70 hover:text-emerald-200 ml-2 cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          )}
        </div>

        {/* Cross-Sleeve Risk Alert Strip (duplicate symbols & sector > 35%) */}
        {showCrossSleeveAlert && (
          <div className="px-5 py-2 border-b border-amber-500/35 bg-amber-950/35 flex flex-wrap items-center gap-2 text-[11px] flex-shrink-0">
            <span className="inline-flex items-center gap-1 font-bold text-amber-300 shrink-0">
              <AlertTriangle className="w-3.5 h-3.5 text-amber-400" />
              跨账本风控预警:
            </span>

            {(crossSleeveRisk.duplicate_symbols || []).map((dup) => (
              <button
                key={dup.symbol}
                type="button"
                onClick={() => onSelectStock?.(dup.symbol)}
                className="px-2 py-0.5 rounded-full bg-rose-500/20 border border-rose-500/45 text-rose-200 font-semibold hover:bg-rose-500/30 cursor-pointer"
                title={dup.warning || '多账本重复持有同一标的'}
              >
                重复持仓: {dup.name || dup.symbol} ({dup.accounts.map((a) => ACCOUNT_META[normalizeAccountMode(a)].shortLabel).join('+')})
              </button>
            ))}

            {overweightSectors.map((sec) => (
              <span
                key={sec.sector}
                className="px-2 py-0.5 rounded-full bg-amber-500/20 border border-amber-500/45 text-amber-200 font-mono font-semibold"
              >
                板块集中超限: {sec.sector} {Number(sec.weight_pct).toFixed(1)}%
              </span>
            ))}

            {(crossSleeveRisk.warnings || [])
              .filter(
                (w) =>
                  (crossSleeveRisk.duplicate_symbols || []).length === 0 &&
                  overweightSectors.length === 0
              )
              .map((w, idx) => (
                <span key={idx} className="text-amber-200">
                  {w}
                </span>
              ))}
          </div>
        )}

        {/* Persistent Collapsible Mirror Signal Bar */}
        <MirrorSignalBar
          signals={todayMirrorSignals}
          onSelectStock={onSelectStock}
          onMirrored={(msg) => showToast(msg)}
        />

        {/* 3 Top-Level Navigation Tabs (Zero Tab Explosion) */}
        <div className="px-5 py-2 border-b border-slate-800/80 bg-slate-900/40 flex flex-wrap items-center justify-between gap-2 flex-shrink-0">
          <div className="flex items-center gap-1 bg-slate-950 p-1 rounded-xl border border-slate-800 overflow-x-auto max-w-full">
            <button
              type="button"
              onClick={() => setTopTab('accounts')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold flex items-center gap-1.5 whitespace-nowrap transition-all cursor-pointer ${
                topTab === 'accounts'
                  ? 'bg-indigo-600 text-white shadow'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <Layers className="w-3.5 h-3.5" />
              <span>📊 四账户账本 ({activeStockPosCount + activeDcaPlansCount})</span>
            </button>

            <button
              type="button"
              onClick={() => setTopTab('opportunities')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold flex items-center gap-1.5 whitespace-nowrap transition-all cursor-pointer ${
                topTab === 'opportunities'
                  ? 'bg-teal-600 text-white shadow'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <Sparkles className="w-3.5 h-3.5" />
              <span>
                🎯 机会与入账候选 ({suitableEtfCount + screenerRoutingQueue.length})
              </span>
            </button>

            <button
              type="button"
              onClick={() => setTopTab('evolution')}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-bold flex items-center gap-1.5 whitespace-nowrap transition-all cursor-pointer ${
                topTab === 'evolution'
                  ? 'bg-purple-600 text-white shadow'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              <FlaskConical className="w-3.5 h-3.5" />
              <span>🧬 分账归因 & 分层闭环进化</span>
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {/* ===================== TAB 1: FOUR ACCOUNT BOOKS ===================== */}
          {topTab === 'accounts' && (
            <>
              <AccountSwitcherStrip
                accounts={accountsMap}
                activeAccount={activeAccount}
                onSelectAccount={setActiveAccount}
                todaySignalsByMode={todaySignalsByMode}
              />

              {activeAccount !== 'ETF_DCA' ? (
                <EquityAccountView
                  mode={activeAccount}
                  account={accountsMap[activeAccount]}
                  isLoadingOverview={isLoadingOverview}
                  closingPosId={closingPosId}
                  isResetting={isResettingAccount}
                  onSelectStock={onSelectStock}
                  onManualClose={handleManualCloseStock}
                  onResetAccount={handleResetEquityAccount}
                />
              ) : (
                /* ===================== ETF DCA PAPER BOOK (ALL FEATURES + XIRR) ===================== */
                <div className="space-y-3.5">
                  {/* AI Screener ETF DCA Candidates Banner */}
                  {screenerDcaCandidates.length > 0 && (
                    <div className="p-3.5 rounded-xl bg-gradient-to-r from-indigo-950/60 via-emerald-950/40 to-slate-900 border border-emerald-500/35 space-y-2.5">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 text-[10px] font-bold">
                            🛡️ AI选股零止损定投候选 ({screenerDcaCandidates.length})
                          </span>
                          <span className="text-xs text-slate-300 font-semibold">
                            以下低位 ETF 已自动免除硬止损误杀，可一键转入定投账本长期跟踪：
                          </span>
                        </div>
                      </div>
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                        {screenerDcaCandidates.map((cand) => {
                          const alreadyIn = Boolean(
                            cand.is_in_paper_plan || activeEtfSymbols.has(cand.symbol)
                          );
                          return (
                            <div
                              key={`${cand.symbol}-${cand.id || cand.recommend_date || ''}`}
                              className="p-2.5 rounded-lg bg-slate-950/75 border border-slate-800 flex items-center justify-between gap-2"
                            >
                              <div className="min-w-0">
                                <div className="flex items-center gap-1.5">
                                  <button
                                    type="button"
                                    onClick={() => onSelectStock?.(cand.symbol)}
                                    className="font-bold text-xs text-slate-100 hover:text-emerald-300 truncate cursor-pointer"
                                  >
                                    {cand.name}
                                  </button>
                                  <span className="text-[10px] font-mono text-slate-400">
                                    {cand.symbol}
                                  </span>
                                  {cand.recommend_date && (
                                    <span className="text-[10px] text-slate-500 font-mono">
                                      {cand.recommend_date}
                                    </span>
                                  )}
                                </div>
                                <div
                                  className="text-[10px] text-slate-400 truncate mt-0.5"
                                  title={cand.core_thesis}
                                >
                                  {cand.strategy_name || cand.strategy_id || 'ETF低位定投'} · 现价 ¥
                                  {Number(
                                    cand.latest_price ||
                                      cand.current_price ||
                                      cand.recommend_price ||
                                      0
                                  ).toFixed(3)}
                                  {cand.core_thesis ? ` · ${cand.core_thesis}` : ''}
                                </div>
                              </div>
                              {alreadyIn ? (
                                <span className="shrink-0 inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-slate-800 text-emerald-400 text-[10px] font-semibold">
                                  <CheckCircle2 className="w-3 h-3" /> 定投盘中
                                </span>
                              ) : (
                                <button
                                  type="button"
                                  onClick={() => handleStartPaperPlan(cand)}
                                  disabled={creatingSym === cand.symbol}
                                  className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-[10px] font-bold cursor-pointer disabled:opacity-50"
                                >
                                  <span>
                                    {creatingSym === cand.symbol
                                      ? '转入中...'
                                      : '+ 一键转入定投模拟盘'}
                                  </span>
                                </button>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}

                  {/* ETF DCA Summary Strip (with 资金加权 XIRR alongside cumulative ROI!) */}
                  <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5">
                    <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
                      <div className="text-[10px] text-slate-400">运行中定投计划</div>
                      <div className="text-base sm:text-lg font-bold font-mono text-indigo-300 mt-0.5">
                        {etfSummary?.active_count ?? activeDcaPlansCount} /{' '}
                        {etfSummary?.total_plans ?? etfPlans.length}
                      </div>
                    </div>
                    <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
                      <div className="text-[10px] text-slate-400">模拟累计总投入</div>
                      <div className="text-base sm:text-lg font-bold font-mono text-slate-100 mt-0.5">
                        ¥{fmtMoney(etfAccount.total_invested ?? etfSummary?.total_invested ?? 0, 0)}
                      </div>
                    </div>
                    <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
                      <div className="text-[10px] text-slate-400">当前在持市值</div>
                      <div className="text-base sm:text-lg font-bold font-mono text-sky-300 mt-0.5">
                        ¥{fmtMoney(etfAccount.market_value ?? etfSummary?.total_market_value ?? 0, 0)}
                      </div>
                    </div>
                    <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
                      <div className="text-[10px] text-slate-400">累计盈亏 / 累计ROI</div>
                      <div
                        className={`text-sm sm:text-base font-bold font-mono mt-0.5 ${
                          (etfAccount.total_pnl ?? etfSummary?.total_pnl ?? 0) >= 0
                            ? 'text-rose-400'
                            : 'text-emerald-400'
                        }`}
                      >
                        {fmtSignedMoney(etfAccount.total_pnl ?? etfSummary?.total_pnl ?? 0, 0)} (
                        {fmtSignedPct(
                          etfAccount.total_return_pct ?? etfSummary?.total_return_pct ?? 0
                        )}
                        )
                      </div>
                    </div>
                    <div className="p-3 rounded-xl bg-emerald-950/25 border border-emerald-500/35 col-span-2 sm:col-span-1">
                      <div className="text-[10px] text-emerald-300 font-semibold">
                        资金加权 XIRR (年化)
                      </div>
                      <div
                        className={`text-base sm:text-lg font-bold font-mono mt-0.5 ${
                          etfAggregateXirr !== null && etfAggregateXirr !== undefined
                            ? Number(etfAggregateXirr) >= 0
                              ? 'text-rose-400'
                              : 'text-emerald-400'
                            : 'text-slate-400'
                        }`}
                      >
                        {etfAggregateXirr !== null &&
                        etfAggregateXirr !== undefined &&
                        Number.isFinite(Number(etfAggregateXirr))
                          ? fmtSignedPct(etfAggregateXirr, 2)
                          : '待满7日'}
                      </div>
                      <div className="text-[9px] text-slate-500">现金流时间加权年化</div>
                    </div>
                  </div>

                  {isLoadingOverview && etfPlans.length === 0 ? (
                    <div className="py-12 text-center text-slate-400 text-xs">
                      正在加载 ETF 定投模拟盘计划...
                    </div>
                  ) : etfPlans.length === 0 ? (
                    <div className="py-12 text-center space-y-2 rounded-2xl border border-dashed border-slate-800 bg-slate-900/40">
                      <Shield className="w-8 h-8 text-slate-600 mx-auto" />
                      <p className="text-xs text-slate-400">定投账本还没有开启 ETF 定投模拟盘</p>
                      <button
                        type="button"
                        onClick={() => {
                          setOppSubTab('etf_scanner');
                          setTopTab('opportunities');
                        }}
                        className="px-4 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold cursor-pointer"
                      >
                        去【机会与入账候选 → ETF 低位定投排行】挑选开启
                      </button>
                    </div>
                  ) : (
                    <div className="space-y-3">
                      {etfPlans.map((p) => {
                        const isExpanded = expandedPlanId === p.id;
                        return (
                          <div
                            key={p.id}
                            className="rounded-xl bg-slate-900/90 border border-slate-800 overflow-hidden"
                          >
                            <div className="p-4 flex flex-wrap items-center justify-between gap-3">
                              <div className="space-y-1">
                                <div className="flex items-center gap-2 flex-wrap">
                                  <button
                                    type="button"
                                    onClick={() => onSelectStock?.(p.symbol)}
                                    className="font-bold text-sm text-slate-100 hover:text-emerald-300 cursor-pointer"
                                  >
                                    {p.name}
                                  </button>
                                  <span className="text-xs font-mono text-slate-400">
                                    {p.symbol}
                                  </span>
                                  <span
                                    className={`text-[10px] px-2 py-0.5 rounded-full font-bold ${
                                      p.status === 'ACTIVE'
                                        ? 'bg-emerald-500/20 text-emerald-300'
                                        : p.status === 'PAUSED'
                                        ? 'bg-amber-500/20 text-amber-300'
                                        : 'bg-slate-700 text-slate-300'
                                    }`}
                                  >
                                    {p.status === 'ACTIVE'
                                      ? '运行中'
                                      : p.status === 'PAUSED'
                                      ? '已暂停'
                                      : '已结案'}{' '}
                                    · {p.stage_label}
                                  </span>
                                  {p.xirr_pct !== null &&
                                    p.xirr_pct !== undefined &&
                                    Number.isFinite(Number(p.xirr_pct)) && (
                                      <span className="text-[10px] font-mono px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-500/35 font-bold">
                                        XIRR {fmtSignedPct(p.xirr_pct, 1)}
                                      </span>
                                    )}
                                </div>
                                <div className="text-[11px] font-mono text-slate-400 flex flex-wrap gap-x-3 gap-y-0.5">
                                  <span>
                                    现价:{' '}
                                    <strong className="text-slate-200">
                                      ¥{p.current_price.toFixed(3)}
                                    </strong>{' '}
                                    ({p.pct_chg})
                                  </span>
                                  <span>
                                    摊薄均价:{' '}
                                    <strong className="text-amber-300">
                                      ¥{p.avg_cost.toFixed(3)}
                                    </strong>
                                  </span>
                                  <span>
                                    持仓:{' '}
                                    <strong className="text-slate-200">
                                      {p.current_shares}股
                                    </strong>{' '}
                                    (已投 {p.tranches_bought} / {p.base_tranches} 份)
                                  </span>
                                  <span>
                                    每次基准:{' '}
                                    <strong className="text-emerald-300">
                                      ¥
                                      {fmtMoney(
                                        p.per_installment_amount ||
                                          p.total_budget / Math.max(p.base_tranches || 1, 1),
                                        0
                                      )}
                                    </strong>
                                    {' · '}每{p.dca_interval_days}交易日
                                  </span>
                                  {p.tp1_target_price && (
                                    <span>
                                      一档止盈目标:{' '}
                                      <strong className="text-rose-300">
                                        ¥{p.tp1_target_price.toFixed(3)}
                                      </strong>
                                    </span>
                                  )}
                                </div>
                              </div>

                              <div className="flex items-center gap-3">
                                <div className="text-right font-mono">
                                  <div
                                    className={`text-sm font-bold ${
                                      p.total_pnl >= 0 ? 'text-rose-400' : 'text-emerald-400'
                                    }`}
                                  >
                                    {fmtSignedMoney(p.total_pnl, 0)} (
                                    {fmtSignedPct(p.total_return_pct)})
                                  </div>
                                  <div className="text-[10px] text-slate-400">
                                    投入 ¥{p.total_invested.toFixed(0)} / 预算 ¥
                                    {p.total_budget.toFixed(0)}
                                  </div>
                                </div>

                                <div className="flex items-center gap-1.5">
                                  {p.status !== 'COMPLETED' && (
                                    <button
                                      type="button"
                                      onClick={() => handleTogglePlanStatus(p)}
                                      className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 cursor-pointer"
                                      title={p.status === 'ACTIVE' ? '暂停定投' : '恢复定投'}
                                    >
                                      {p.status === 'ACTIVE' ? (
                                        <Pause className="w-3.5 h-3.5" />
                                      ) : (
                                        <Play className="w-3.5 h-3.5" />
                                      )}
                                    </button>
                                  )}
                                  {p.status !== 'COMPLETED' && (
                                    <button
                                      type="button"
                                      onClick={() => openPlanEditor(p)}
                                      className={`px-2 py-1.5 rounded-lg text-[11px] cursor-pointer ${
                                        editingPlanId === p.id
                                          ? 'bg-emerald-600/35 text-emerald-200 border border-emerald-500/50'
                                          : 'bg-slate-800 hover:bg-slate-700 text-slate-300'
                                      }`}
                                      title="调整每次定投金额、计划份数与频率"
                                    >
                                      调参数
                                    </button>
                                  )}
                                  <button
                                    type="button"
                                    onClick={() =>
                                      setExpandedPlanId(isExpanded ? null : p.id)
                                    }
                                    className="px-2.5 py-1.5 rounded-lg bg-indigo-600/25 hover:bg-indigo-600/40 text-indigo-200 text-[11px] flex items-center gap-1 cursor-pointer"
                                  >
                                    <span>流水({p.logs.length})</span>
                                    {isExpanded ? (
                                      <ChevronUp className="w-3 h-3" />
                                    ) : (
                                      <ChevronDown className="w-3 h-3" />
                                    )}
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleDeletePlan(p.id)}
                                    className="p-1.5 rounded-lg bg-slate-800 hover:bg-rose-600/30 text-slate-400 hover:text-rose-300 cursor-pointer"
                                    title="删除计划"
                                  >
                                    <Trash2 className="w-3.5 h-3.5" />
                                  </button>
                                </div>
                              </div>
                            </div>

                            {editingPlanId === p.id && (
                              <div className="border-t border-slate-800 bg-slate-950/90 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
                                <div className="flex flex-wrap items-center gap-3">
                                  <label className="flex items-center gap-1.5 text-slate-300">
                                    <span>每次金额(元)</span>
                                    <input
                                      type="number"
                                      min={100}
                                      step={100}
                                      value={editPlanPerAmt}
                                      onChange={(e) => {
                                        const v = Math.max(100, Number(e.target.value) || 100);
                                        setEditPlanPerAmt(v);
                                        setEditPlanBudget(
                                          Math.max(1000, Math.round(v * editPlanTranches))
                                        );
                                      }}
                                      className="w-24 bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-emerald-300 font-mono text-xs"
                                    />
                                  </label>
                                  <label className="flex items-center gap-1.5 text-slate-300">
                                    <span>计划份数</span>
                                    <input
                                      type="number"
                                      min={2}
                                      max={200}
                                      value={editPlanTranches}
                                      onChange={(e) => {
                                        const v = Math.max(
                                          2,
                                          Math.min(200, Number(e.target.value) || 2)
                                        );
                                        setEditPlanTranches(v);
                                        setEditPlanBudget(
                                          Math.max(1000, Math.round(editPlanPerAmt * v))
                                        );
                                      }}
                                      className="w-20 bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-slate-100 font-mono text-xs"
                                    />
                                  </label>
                                  <label className="flex items-center gap-1.5 text-slate-300">
                                    <span>总预算(元)</span>
                                    <input
                                      type="number"
                                      min={1000}
                                      step={1000}
                                      value={editPlanBudget}
                                      onChange={(e) => {
                                        const v = Math.max(1000, Number(e.target.value) || 1000);
                                        setEditPlanBudget(v);
                                        setEditPlanPerAmt(
                                          Math.max(
                                            100,
                                            Math.round(v / Math.max(editPlanTranches, 2))
                                          )
                                        );
                                      }}
                                      className="w-28 bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-slate-100 font-mono text-xs"
                                    />
                                  </label>
                                  <label className="flex items-center gap-1.5 text-slate-300">
                                    <span>频率</span>
                                    <select
                                      value={editPlanInterval}
                                      onChange={(e) => setEditPlanInterval(Number(e.target.value))}
                                      className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-slate-100 text-xs"
                                    >
                                      <option value={1}>每日 (1交易日)</option>
                                      <option value={3}>每3日 (3交易日)</option>
                                      <option value={5}>每周 (5交易日)</option>
                                      <option value={10}>双周 (10交易日)</option>
                                      <option value={20}>每月 (20交易日)</option>
                                    </select>
                                  </label>
                                </div>
                                <div className="flex items-center gap-2">
                                  <button
                                    type="button"
                                    onClick={() => setEditingPlanId(null)}
                                    className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs cursor-pointer"
                                  >
                                    取消
                                  </button>
                                  <button
                                    type="button"
                                    disabled={isSavingPlanEdit}
                                    onClick={() => handleSavePlanEdit(p.id)}
                                    className="px-3 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-xs cursor-pointer disabled:opacity-50"
                                  >
                                    {isSavingPlanEdit ? '保存中...' : '保存调整'}
                                  </button>
                                </div>
                              </div>
                            )}

                            {isExpanded && (
                              <div className="border-t border-slate-800 bg-slate-950/70 p-3">
                                {p.logs.length === 0 ? (
                                  <div className="text-[11px] text-slate-500 text-center py-2">
                                    等待首次触发定投买入...
                                  </div>
                                ) : (
                                  <table className="w-full text-left text-[11px] font-mono text-slate-300">
                                    <thead className="text-[10px] text-slate-500 border-b border-slate-800">
                                      <tr>
                                        <th className="py-1.5 px-2">日期</th>
                                        <th className="py-1.5 px-2">动作</th>
                                        <th className="py-1.5 px-2">成交价 / 股数</th>
                                        <th className="py-1.5 px-2">摊薄均价</th>
                                        <th className="py-1.5 px-2">触发说明</th>
                                      </tr>
                                    </thead>
                                    <tbody className="divide-y divide-slate-800/40">
                                      {p.logs.map((lg) => (
                                        <tr key={lg.id}>
                                          <td className="py-1.5 px-2 text-slate-400">
                                            {lg.trade_date}
                                          </td>
                                          <td className="py-1.5 px-2">
                                            {lg.action === 'BUY' ? (
                                              <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 text-[10px] font-bold">
                                                🟢 买第{lg.tranche_no}笔
                                              </span>
                                            ) : (
                                              <span className="px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300 text-[10px] font-bold">
                                                🔴 止盈S{lg.tranche_no}
                                              </span>
                                            )}
                                          </td>
                                          <td className="py-1.5 px-2">
                                            ¥{lg.price.toFixed(3)} × {lg.shares}股
                                          </td>
                                          <td className="py-1.5 px-2 text-amber-300">
                                            ¥{lg.avg_cost_after.toFixed(3)}
                                          </td>
                                          <td className="py-1.5 px-2 font-sans text-slate-400">
                                            {lg.reason}
                                          </td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              )}
            </>
          )}

          {/* ===================== TAB 2: OPPORTUNITIES & ENTRY CANDIDATES ===================== */}
          {topTab === 'opportunities' && (
            <div className="space-y-4">
              {/* Clean 2-Pill Sub-Switcher */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="inline-flex items-center gap-1 p-1 rounded-xl bg-slate-900 border border-slate-800">
                  <button
                    type="button"
                    onClick={() => setOppSubTab('etf_scanner')}
                    className={`px-3.5 py-1.5 rounded-lg text-xs font-bold flex items-center gap-1.5 cursor-pointer transition-all ${
                      oppSubTab === 'etf_scanner'
                        ? 'bg-emerald-600 text-white shadow'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    <Shield className="w-3.5 h-3.5" />
                    <span>🛡️ ETF 低位定投排行 ({suitableEtfCount})</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setOppSubTab('routing_queue')}
                    className={`px-3.5 py-1.5 rounded-lg text-xs font-bold flex items-center gap-1.5 cursor-pointer transition-all ${
                      oppSubTab === 'routing_queue'
                        ? 'bg-indigo-600 text-white shadow'
                        : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    <Compass className="w-3.5 h-3.5" />
                    <span>🧭 AI 选股四模式路由队列 ({screenerRoutingQueue.length})</span>
                  </button>
                </div>

                {oppSubTab === 'routing_queue' && (
                  <div className="flex flex-wrap items-center gap-1">
                    {(['ALL', ...ACCOUNT_MODE_ORDER] as RoutingFilterMode[]).map((f) => {
                      const isSel = routingFilter === f;
                      const label =
                        f === 'ALL'
                          ? `全部 (${screenerRoutingQueue.length})`
                          : `${ACCOUNT_META[f].emoji} ${ACCOUNT_META[f].shortLabel} (${
                              screenerRoutingQueue.filter(
                                (it) => normalizeAccountMode(it.resolved_account_mode) === f
                              ).length
                            })`;
                      return (
                        <button
                          key={f}
                          type="button"
                          onClick={() => setRoutingFilter(f)}
                          className={`px-2.5 py-1 rounded-lg text-[11px] font-bold border cursor-pointer transition-colors ${
                            isSel
                              ? 'bg-indigo-600/30 border-indigo-500/60 text-indigo-200'
                              : 'bg-slate-900 border-slate-800 text-slate-400 hover:text-slate-200'
                          }`}
                        >
                          {label}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>

              {/* Sub-view 1: ETF Core 30 Scanner (Preserved 100%) */}
              {oppSubTab === 'etf_scanner' && (
                <>
                  <div className="p-3.5 rounded-xl bg-slate-900/90 border border-slate-800 space-y-2.5 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex flex-wrap items-center gap-3.5">
                        <span className="font-bold text-slate-200">新建模拟盘默认配置：</span>
                        <label className="flex items-center gap-1.5 text-slate-300">
                          <span>每次定投(元)</span>
                          <input
                            type="number"
                            min={100}
                            step={100}
                            value={perInstallmentInput}
                            onChange={(e) => handlePerInstallmentChange(Number(e.target.value))}
                            className="w-24 bg-slate-950 border border-emerald-600/50 rounded-lg px-2 py-1 text-emerald-300 font-mono text-xs font-bold"
                          />
                        </label>
                        <label className="flex items-center gap-1.5 text-slate-300">
                          <span>计划份数</span>
                          <input
                            type="number"
                            min={2}
                            max={200}
                            value={tranchesInput}
                            onChange={(e) => handleTranchesChange(Number(e.target.value))}
                            className="w-20 bg-slate-950 border border-slate-700 rounded-lg px-2 py-1 text-slate-100 font-mono text-xs"
                          />
                        </label>
                        <label className="flex items-center gap-1.5 text-slate-400">
                          <span>单只总预算(元)</span>
                          <input
                            type="number"
                            min={1000}
                            step={1000}
                            value={budgetInput}
                            onChange={(e) => handleBudgetChange(Number(e.target.value))}
                            className="w-28 bg-slate-950 border border-slate-700 rounded-lg px-2 py-1 text-slate-100 font-mono text-xs"
                          />
                        </label>
                        <label className="flex items-center gap-1.5 text-slate-400">
                          <span>定投频率</span>
                          <select
                            value={intervalInput}
                            onChange={(e) => setIntervalInput(Number(e.target.value))}
                            className="bg-slate-950 border border-slate-700 rounded-lg px-2 py-1 text-slate-100 text-xs"
                          >
                            <option value={1}>每日 (1交易日)</option>
                            <option value={3}>每3日 (3交易日)</option>
                            <option value={5}>每周 (5交易日)</option>
                            <option value={10}>双周 (10交易日)</option>
                            <option value={20}>每月 (20交易日)</option>
                          </select>
                        </label>
                      </div>

                      <button
                        type="button"
                        onClick={loadCandidates}
                        disabled={isScanning}
                        className="px-3 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold flex items-center gap-1.5 cursor-pointer"
                      >
                        <RefreshCw className={`w-3.5 h-3.5 ${isScanning ? 'animate-spin' : ''}`} />
                        <span>{isScanning ? '扫描30只核心ETF中...' : '重新扫描'}</span>
                      </button>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800/70 text-[11px]">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-slate-500">快捷每次金额:</span>
                        {[500, 1000, 1500, 2000, 5000].map((amt) => (
                          <button
                            key={amt}
                            type="button"
                            onClick={() => handlePerInstallmentChange(amt)}
                            className={`px-2 py-0.5 rounded border font-mono cursor-pointer ${
                              perInstallmentInput === amt
                                ? 'bg-emerald-600/30 border-emerald-500/60 text-emerald-200 font-bold'
                                : 'bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-200'
                            }`}
                          >
                            ¥{amt}
                          </button>
                        ))}
                        <span className="text-slate-500 ml-2">快捷份数:</span>
                        {[10, 20, 50, 100].map((cnt) => (
                          <button
                            key={cnt}
                            type="button"
                            onClick={() => handleTranchesChange(cnt)}
                            className={`px-2 py-0.5 rounded border font-mono cursor-pointer ${
                              tranchesInput === cnt
                                ? 'bg-indigo-600/30 border-indigo-500/60 text-indigo-200 font-bold'
                                : 'bg-slate-950 border-slate-800 text-slate-400 hover:text-slate-200'
                            }`}
                          >
                            {cnt}份
                          </button>
                        ))}
                      </div>
                      <div className="font-mono text-[11px] text-slate-400">
                        金字塔实投: 正常1x{' '}
                        <strong className="text-slate-200">
                          ¥{fmtMoney(perInstallmentInput, 0)}
                        </strong>
                        {' · '}偏低1.5x{' '}
                        <strong className="text-amber-300">
                          ¥{fmtMoney(perInstallmentInput * 1.5, 0)}
                        </strong>
                        {' · '}黄金坑2x{' '}
                        <strong className="text-emerald-300">
                          ¥{fmtMoney(perInstallmentInput * 2, 0)}
                        </strong>
                      </div>
                    </div>
                  </div>

                  <div className="overflow-x-auto rounded-xl border border-slate-800">
                    <table className="w-full text-left text-xs text-slate-300">
                      <thead className="bg-slate-900 text-[11px] text-slate-400 border-b border-slate-800">
                        <tr>
                          <th className="py-2.5 px-3">ETF 标的 / 板块</th>
                          <th className="py-2.5 px-3">现价 / 涨跌</th>
                          <th className="py-2.5 px-3">3年历史分位</th>
                          <th className="py-2.5 px-3">周线拐头 & 位置评估</th>
                          <th className="py-2.5 px-3">金字塔倍率</th>
                          <th className="py-2.5 px-3 text-right">操作</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60 font-mono text-[11px]">
                        {isScanning && candidates.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="py-10 text-center text-slate-400 font-sans">
                              正在并发拉取 30 只核心 ETF 的 3 年历史 K 线并计算百分位与周线拐头...
                            </td>
                          </tr>
                        ) : (
                          candidates.map((c) => (
                            <tr
                              key={c.symbol}
                              className={
                                c.suitable_now
                                  ? 'bg-emerald-950/15 hover:bg-emerald-950/25'
                                  : 'hover:bg-slate-900/60'
                              }
                            >
                              <td className="py-2.5 px-3 font-sans">
                                <button
                                  type="button"
                                  onClick={() => onSelectStock?.(c.symbol)}
                                  className="font-bold text-slate-100 hover:text-indigo-300 text-left cursor-pointer"
                                >
                                  {c.name}
                                </button>
                                <div className="text-[10px] text-slate-400 font-mono">
                                  {c.symbol} · {c.sector}
                                </div>
                              </td>
                              <td className="py-2.5 px-3">
                                <div className="font-bold text-slate-100">
                                  ¥{c.current_price.toFixed(3)}
                                </div>
                                <div className="text-[10px] text-slate-400">{c.pct_chg}</div>
                              </td>
                              <td className="py-2.5 px-3">
                                <span
                                  className={`px-2 py-0.5 rounded font-bold ${
                                    c.hist_pct_3y <= 25
                                      ? 'bg-emerald-500/20 text-emerald-300'
                                      : c.hist_pct_3y <= 55
                                      ? 'bg-amber-500/20 text-amber-300'
                                      : 'bg-rose-500/20 text-rose-300'
                                  }`}
                                >
                                  {c.hist_pct_3y.toFixed(1)}%
                                </span>
                                {c.ma250 && (
                                  <div className="text-[10px] text-slate-500 mt-0.5">
                                    年线{' '}
                                    {c.ma250_diff_pct >= 0
                                      ? `+${c.ma250_diff_pct}%`
                                      : `${c.ma250_diff_pct}%`}
                                  </div>
                                )}
                              </td>
                              <td className="py-2.5 px-3 font-sans">
                                <div className="font-semibold text-slate-200">{c.stage_tag}</div>
                                <div className="text-[10px] text-slate-400 mt-0.5">
                                  {c.weekly_inflection_note}
                                </div>
                              </td>
                              <td className="py-2.5 px-3">
                                {c.pyramid_multiplier > 0 ? (
                                  <span className="px-2 py-0.5 rounded bg-indigo-500/20 text-indigo-300 font-bold">
                                    {c.pyramid_multiplier.toFixed(1)}x 定投
                                  </span>
                                ) : (
                                  <span className="text-slate-500">暂停定投</span>
                                )}
                              </td>
                              <td className="py-2.5 px-3 text-right">
                                {c.is_in_paper_plan ? (
                                  <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 text-emerald-400 text-[10px] font-sans">
                                    <CheckCircle2 className="w-3 h-3" /> 模拟盘跟踪中
                                  </span>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => handleStartPaperPlan(c)}
                                    disabled={creatingSym === c.symbol}
                                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-600/30 hover:bg-emerald-600 text-emerald-200 hover:text-white border border-emerald-500/40 text-[10px] font-sans font-bold cursor-pointer disabled:opacity-50"
                                  >
                                    <Plus className="w-3 h-3" />
                                    <span>
                                      {creatingSym === c.symbol ? '建仓中...' : '开启模拟定投'}
                                    </span>
                                  </button>
                                )}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </>
              )}

              {/* Sub-view 2: AI Screener 4-Mode Routing Queue */}
              {oppSubTab === 'routing_queue' && (
                <div className="rounded-xl border border-slate-800 overflow-hidden bg-slate-900/50">
                  <div className="px-4 py-2.5 bg-slate-900 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-bold text-slate-200">
                      🧭 近7日 AI 选股推荐四模式路由队列 ({filteredRoutingQueue.length})
                    </span>
                    <span className="text-[10px] text-slate-400">
                      按战法自动归类到 短线 / 中线 / 长线 / 定投 账本，支持未入账标的一键手动建仓
                    </span>
                  </div>

                  {filteredRoutingQueue.length === 0 ? (
                    <div className="py-12 text-center space-y-1.5">
                      <Compass className="w-7 h-7 text-slate-600 mx-auto" />
                      <p className="text-xs text-slate-400">当前筛选条件下暂无 AI 选股路由候选</p>
                      <p className="text-[11px] text-slate-500">
                        在「交易复盘 Agent → 智能选股」生成推荐后，标的将自动按模式进入此处路由队列
                      </p>
                    </div>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full text-left text-xs text-slate-300">
                        <thead className="bg-slate-950/70 text-[11px] text-slate-400 border-b border-slate-800">
                          <tr>
                            <th className="py-2.5 px-3">标的 / 推荐日期</th>
                            <th className="py-2.5 px-3">路由账本 / 战法</th>
                            <th className="py-2.5 px-3">推荐价 / 现价</th>
                            <th className="py-2.5 px-3">止损 / 目标</th>
                            <th className="py-2.5 px-3">核心逻辑 & 状态提示</th>
                            <th className="py-2.5 px-3 text-right">操作</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/60 text-[11px]">
                          {filteredRoutingQueue.map((item, idx) => {
                            const mode = normalizeAccountMode(item.resolved_account_mode);
                            const meta = ACCOUNT_META[mode];
                            const key = `${item.symbol}-${mode}-${item.id ?? ''}`;
                            const isBusy = manualOpeningKey === key;
                            const recPrice = Number(item.recommend_price || 0);
                            const latPrice = Number(item.latest_price || recPrice || 0);
                            const diffPct =
                              recPrice > 0 ? ((latPrice - recPrice) / recPrice) * 100 : 0;

                            return (
                              <tr key={`${key}-${idx}`} className="hover:bg-slate-900/60">
                                <td className="py-2.5 px-3">
                                  <div className="flex items-center gap-1.5">
                                    <button
                                      type="button"
                                      onClick={() => onSelectStock?.(item.symbol)}
                                      className="font-bold text-slate-100 hover:text-indigo-300 cursor-pointer"
                                    >
                                      {item.name}
                                    </button>
                                    <span className="text-[10px] font-mono text-slate-400">
                                      {item.symbol}
                                    </span>
                                  </div>
                                  <div className="text-[10px] font-mono text-slate-500 mt-0.5">
                                    {item.recommend_date || '-'}
                                  </div>
                                </td>
                                <td className="py-2.5 px-3">
                                  <span
                                    className={`inline-block text-[10px] px-2 py-0.5 rounded-full border font-bold ${meta.badgeClass}`}
                                  >
                                    {meta.label}
                                  </span>
                                  <div className="text-[10px] text-slate-400 mt-0.5">
                                    {item.strategy_name || item.strategy_id || '-'}
                                  </div>
                                </td>
                                <td className="py-2.5 px-3 font-mono">
                                  <div className="font-bold text-slate-100">
                                    ¥{latPrice.toFixed(2)}
                                    {recPrice > 0 && (
                                      <span
                                        className={`ml-1 text-[10px] ${
                                          diffPct >= 0 ? 'text-rose-400' : 'text-emerald-400'
                                        }`}
                                      >
                                        ({fmtSignedPct(diffPct, 1)})
                                      </span>
                                    )}
                                  </div>
                                  <div className="text-[10px] text-slate-500">
                                    推荐价 ¥{recPrice.toFixed(2)}
                                  </div>
                                </td>
                                <td className="py-2.5 px-3 font-mono">
                                  {mode === 'ETF_DCA' || item.is_dca_candidate ? (
                                    <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/35">
                                      零硬止损定投
                                    </span>
                                  ) : (
                                    <>
                                      <div className="text-rose-300">
                                        SL{' '}
                                        {item.stop_loss_price
                                          ? `¥${Number(item.stop_loss_price).toFixed(2)}`
                                          : '自动ATR'}
                                      </div>
                                      <div className="text-[10px] text-teal-400">
                                        TP{' '}
                                        {item.target_price
                                          ? `¥${Number(item.target_price).toFixed(2)}`
                                          : '按模式默认'}
                                      </div>
                                    </>
                                  )}
                                </td>
                                <td className="py-2.5 px-3 max-w-xs">
                                  {item.skip_hint && (
                                    <span className="inline-block mb-0.5 px-1.5 py-0.2 rounded bg-slate-800 text-amber-300 border border-slate-700 text-[10px] font-semibold">
                                      {item.skip_hint}
                                    </span>
                                  )}
                                  <div
                                    className="text-[10px] text-slate-400 truncate"
                                    title={item.core_thesis}
                                  >
                                    {item.core_thesis || '-'}
                                  </div>
                                </td>
                                <td className="py-2.5 px-3 text-right">
                                  {item.in_paper_account ? (
                                    <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 text-emerald-400 text-[10px] font-semibold">
                                      <CheckCircle2 className="w-3 h-3" /> 已在盘中
                                    </span>
                                  ) : (
                                    <button
                                      type="button"
                                      disabled={isBusy}
                                      onClick={() => handleManualOpenRouting(item)}
                                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-indigo-600/30 hover:bg-indigo-600 text-indigo-200 hover:text-white border border-indigo-500/40 text-[10px] font-bold cursor-pointer disabled:opacity-50 transition-colors"
                                    >
                                      <Plus className="w-3 h-3" />
                                      <span>{isBusy ? '入账中...' : '+ 手动入账'}</span>
                                    </button>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* ===================== TAB 3: TIERED ATTRIBUTION & CLOSED-LOOP EVOLUTION ===================== */}
          {topTab === 'evolution' && (
            <EvolutionWorkbench
              accounts={accountsMap}
              realVsPaper={overview?.real_vs_paper || null}
              fallbackByRegime={fallbackByRegime}
              combinedRetPct={combinedRetPct}
              initialMode={activeAccount}
              onAfterApplyOrRollback={loadOverview}
              onToast={showToast}
            />
          )}
        </div>
      </div>
    </div>
  );
};
