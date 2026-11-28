import React, { useState, useEffect, useCallback } from 'react';
import axios from 'axios';
import {
  Scale,
  ArrowRightLeft,
  FlaskConical,
  RefreshCw,
  AlertTriangle,
  CheckCircle2,
  Check,
  RotateCcw,
  History,
  Shield,
} from 'lucide-react';
import {
  ACCOUNT_META,
  ACCOUNT_MODE_ORDER,
  AccountBookData,
  AccountMode,
  EvolutionAuditLogItem,
  RegimeRow,
  fmtSignedPct,
  normalizeRegimeRows,
  parseMaybeJson,
  regimeBadgeClass,
} from './types';

interface EvolutionWorkbenchProps {
  accounts: Partial<Record<AccountMode, AccountBookData>>;
  realVsPaper: any;
  fallbackByRegime?: RegimeRow[];
  combinedRetPct: number;
  initialMode?: AccountMode;
  onAfterApplyOrRollback: () => Promise<void>;
  onToast: (msg: string) => void;
}

const PARAM_LABELS: Record<string, string> = {
  default_stop_loss_pct: '默认硬止损 (%)',
  hard_sl_cap: '硬止损上限比例',
  hard_stop_loss_pct: '硬止损开关 (定投零止损)',
  default_take_profit_pct: '默认目标止盈 (%)',
  exit_ma_period: '趋势防守均线 (MA)',
  ma_break_tol: '破均线容忍系数',
  max_holding_bars: '最大持仓周期 (交易日)',
  trailing_trigger_pct: '移动止盈触发阈值',
  trailing_drawdown_pct: '移动止盈回撤比例',
  risk_per_trade_pct: '单笔ATR风险预算',
  max_single_pos_pct: '单只最大仓位占比',
  short_momentum_high: '短线动量过热上限 (%)',
  min_amount_wan: '最小日成交额 (万)',
  require_weekly_ma20: '强制周线MA20过滤',
  max_entry_pct: '定投允许最高历史分位 (%)',
  tp1_pct: '定投一档分批止盈',
  tp2_pct: '定投二档分批止盈',
};

const formatParamVal = (key: string, val: any): string => {
  if (val === null || val === undefined) {
    if (key === 'hard_stop_loss_pct' || key === 'default_stop_loss_pct') {
      return '永久零止损 (None)';
    }
    return '-';
  }
  if (typeof val === 'boolean') return val ? '开启 (True)' : '关闭 (False)';
  if (typeof val === 'object') return JSON.stringify(val);
  return String(val);
};

const statusBadgeClass = (status: string): string => {
  const s = String(status || '').toUpperCase();
  if (s === 'APPLIED') return 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40';
  if (s === 'ROLLED_BACK') return 'bg-amber-500/20 text-amber-300 border-amber-500/40';
  if (s === 'REJECTED') return 'bg-rose-500/20 text-rose-300 border-rose-500/40';
  return 'bg-indigo-500/20 text-indigo-300 border-indigo-500/40';
};

export const EvolutionWorkbench: React.FC<EvolutionWorkbenchProps> = ({
  accounts,
  realVsPaper,
  fallbackByRegime = [],
  combinedRetPct,
  initialMode = 'MID_TERM',
  onAfterApplyOrRollback,
  onToast,
}) => {
  const [selectedMode, setSelectedMode] = useState<AccountMode>(initialMode);

  // Proposal states per mode
  const [proposalsByMode, setProposalsByMode] = useState<Partial<Record<AccountMode, any>>>({});
  const [isProposing, setIsProposing] = useState(false);
  const [evoError, setEvoError] = useState<string | null>(null);
  const [forceConfirmApply, setForceConfirmApply] = useState(false);
  const [isApplying, setIsApplying] = useState(false);
  const [applyResult, setApplyResult] = useState<any>(null);

  // History & Rollback states
  const [historyList, setHistoryList] = useState<EvolutionAuditLogItem[]>([]);
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);
  const [rollingBackId, setRollingBackId] = useState<number | 'latest' | null>(null);

  const loadHistory = useCallback(async (mode: AccountMode) => {
    setIsLoadingHistory(true);
    try {
      const res = await axios.get(
        `/api/v1/paper-center/evolution/history?account_mode=${mode}&limit=15`
      );
      const rows = Array.isArray(res.data)
        ? res.data
        : Array.isArray(res.data?.history)
        ? res.data.history
        : Array.isArray(res.data?.logs)
        ? res.data.logs
        : [];
      setHistoryList(rows);
    } catch (err) {
      console.error('Failed loading evolution history:', err);
      setHistoryList([]);
    } finally {
      setIsLoadingHistory(false);
    }
  }, []);

  useEffect(() => {
    setEvoError(null);
    setApplyResult(null);
    setForceConfirmApply(false);
    loadHistory(selectedMode);
  }, [selectedMode, loadHistory]);

  const activeAccount = accounts[selectedMode];
  const activeMeta = ACCOUNT_META[selectedMode];
  const activeDiag = activeAccount?.diagnostics || {};
  const evoProposal = proposalsByMode[selectedMode] || null;

  // Compute attribution rows for the selected mode
  const byRegimeRows: RegimeRow[] = (() => {
    const modeRows = normalizeRegimeRows(activeDiag?.by_regime);
    if (modeRows.length > 0) return modeRows;
    if (selectedMode === 'MID_TERM' && fallbackByRegime.length > 0) return fallbackByRegime;
    return [];
  })();

  const handleProposeEvolution = async () => {
    setIsProposing(true);
    setEvoError(null);
    setApplyResult(null);
    setForceConfirmApply(false);
    try {
      const res = await axios.post(
        `/api/v1/paper-center/evolution/propose?account_mode=${selectedMode}`
      );
      setProposalsByMode((prev) => ({ ...prev, [selectedMode]: res.data || null }));
    } catch (err: any) {
      setEvoError(err.response?.data?.detail || err.message || '运行历史回测闸门失败');
    } finally {
      setIsProposing(false);
    }
  };

  const handleApplyEvolution = async () => {
    if (!evoProposal?.proposed_config) return;
    setIsApplying(true);
    try {
      const summaryText =
        evoProposal.proposed_summary ||
        evoProposal.summary ||
        evoProposal.diagnosis_summary ||
        (Array.isArray(evoProposal.findings) && evoProposal.findings.length > 0
          ? evoProposal.findings.join('；')
          : Array.isArray(evoProposal.diagnosis)
          ? evoProposal.diagnosis.join('；')
          : evoProposal.diagnosis) ||
        `${activeMeta.shortLabel}回测闸门参数进化`;

      const gateStatus =
        evoProposal.gate_status ||
        evoProposal.backtest_gate?.gate_status ||
        (evoProposal.approved_by_gate ? 'APPROVED' : 'REJECTED');

      const res = await axios.post('/api/v1/paper-center/evolution/apply', {
        account_mode: selectedMode,
        proposed_config: evoProposal.proposed_config,
        proposed_summary: String(summaryText).slice(0, 450),
        gate_status: gateStatus,
        force_apply: !evoProposal.approved_by_gate || forceConfirmApply,
        metrics: evoProposal.backtest_comparison || evoProposal.metrics || null,
      });
      setApplyResult(res.data || { status: 'success', message: '进化参数已写入实盘参数配置' });
      onToast(
        res.data?.message ||
          `✅ ${activeMeta.label} 进化参数已应用并写入生效参数！`
      );
      await Promise.all([onAfterApplyOrRollback(), loadHistory(selectedMode)]);
    } catch (err: any) {
      alert('应用进化参数失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setIsApplying(false);
    }
  };

  const handleRollback = async (auditLogId?: number) => {
    const confirmMsg = auditLogId
      ? `确定将【${activeMeta.label}】回滚撤销版本记录 #${auditLogId}，恢复到进化前参数吗？`
      : `确定将【${activeMeta.label}】一键回滚至上一已应用版本吗？`;
    if (!confirm(confirmMsg)) return;

    setRollingBackId(auditLogId ?? 'latest');
    try {
      const payload: Record<string, any> = { account_mode: selectedMode };
      if (auditLogId !== undefined) payload.audit_log_id = auditLogId;
      const res = await axios.post('/api/v1/paper-center/evolution/rollback', payload);
      onToast(res.data?.message || `⏪ ${activeMeta.label} 已成功回滚至历史参数`);
      await Promise.all([onAfterApplyOrRollback(), loadHistory(selectedMode)]);
    } catch (err: any) {
      alert('参数回滚失败: ' + (err.response?.data?.detail || err.message));
    } finally {
      setRollingBackId(null);
    }
  };

  // Derived proposal fields
  const evoBaseline =
    evoProposal?.backtest_comparison?.baseline ||
    evoProposal?.baseline_metrics ||
    evoProposal?.before_metrics ||
    evoProposal?.backtest_gate?.baseline ||
    null;
  const evoCandidate =
    evoProposal?.backtest_comparison?.candidate ||
    evoProposal?.candidate_metrics ||
    evoProposal?.after_metrics ||
    evoProposal?.backtest_gate?.candidate ||
    null;
  const evoScoreDelta = evoProposal?.backtest_comparison?.score_delta;
  const evoDdDelta = evoProposal?.backtest_comparison?.drawdown_delta;
  const evoApproved = Boolean(evoProposal?.approved_by_gate);
  const evoGateStatus =
    evoProposal?.gate_status ||
    evoProposal?.backtest_gate?.gate_status ||
    (evoApproved ? 'APPROVED' : 'REJECTED');
  const evoSampleGate = evoProposal?.sample_gate || null;
  const evoSampleReady = evoSampleGate ? Boolean(evoSampleGate.ready) : true;
  const evoCurrentVersion = evoProposal?.evolution_version ?? evoProposal?.current_version;
  const evoAppliedVersion = applyResult?.version ?? applyResult?.evolution_version;

  // Build unified before/after diff keys
  const diffKeys: string[] = (() => {
    if (!evoProposal?.proposed_config) return [];
    const keys = new Set<string>([
      ...Object.keys(evoProposal.current_config || {}),
      ...Object.keys(evoProposal.proposed_config || {}),
    ]);
    return Array.from(keys);
  })();

  const hasAppliedHistory = historyList.some(
    (item) => String(item.status || '').toUpperCase() === 'APPLIED'
  );

  return (
    <div className="space-y-4">
      {/* Top 4-Mode Selector Pills with Sample Readiness Progress Badge */}
      <div className="p-2.5 rounded-xl bg-slate-900/90 border border-slate-800 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          {ACCOUNT_MODE_ORDER.map((mode) => {
            const meta = ACCOUNT_META[mode];
            const acc = accounts[mode];
            const d = acc?.diagnostics || {};
            const currentSample = Number(d.settled_count ?? 0);
            const requiredSample = Number(d.min_sample_required ?? meta.defaultMinSample);
            const isSelected = selectedMode === mode;
            const isReady = requiredSample === 0 || currentSample >= requiredSample;

            return (
              <button
                key={mode}
                type="button"
                onClick={() => setSelectedMode(mode)}
                className={`px-3 py-1.5 rounded-xl text-xs font-bold flex items-center gap-2 border transition-all cursor-pointer ${
                  isSelected
                    ? `${meta.activeCardClass} text-white shadow`
                    : 'bg-slate-950/70 border-slate-800 text-slate-400 hover:text-slate-200 hover:border-slate-700'
                }`}
              >
                <span>{meta.evoPillLabel}</span>
                <span
                  className={`text-[10px] font-mono px-1.5 py-0.2 rounded-full border ${
                    requiredSample === 0
                      ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                      : isReady
                      ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40'
                      : 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                  }`}
                  title={
                    requiredSample === 0
                      ? '由长期历史回测与组合健康度驱动，不强制结案笔数'
                      : `已结案样本 ${currentSample} / 门槛 ${requiredSample}`
                  }
                >
                  {requiredSample === 0 ? '回测驱动' : `${currentSample}/${requiredSample}`}
                </span>
              </button>
            );
          })}
        </div>

        <span className="text-[10px] text-slate-400 font-mono">
          分层进化防污染：各账户独立参数键 · 互不串台 · 全程审计可回滚
        </span>
      </div>

      {/* Mode-Specific Real vs Paper Card */}
      <div className="p-4 rounded-xl bg-slate-900/90 border border-slate-800 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Scale className="w-4 h-4 text-indigo-400" />
            <h3 className="text-xs sm:text-sm font-bold text-slate-100">
              {activeMeta.label} · 模拟盘 vs 实盘交割偏差对照卡
            </h3>
          </div>
          <span className="text-[10px] text-slate-400">
            {activeAccount?.cadence_label || activeMeta.defaultCadence} · 识别策略本身有效 vs 实盘追高/拿不住的执行偏差
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {/* Paper sleeve baseline */}
          <div className="p-3 rounded-xl bg-slate-950/70 border border-indigo-500/30">
            <div className="text-[10px] text-indigo-300 font-semibold">
              {activeMeta.label} 模拟纪律基线
            </div>
            <div className="mt-1.5 flex items-baseline justify-between font-mono">
              <span className="text-xs text-slate-400">
                {selectedMode === 'ETF_DCA' ? '累计收益 / XIRR' : '账户累计收益'}
              </span>
              <span
                className={`text-base font-bold ${
                  Number(activeAccount?.total_return_pct ?? combinedRetPct) >= 0
                    ? 'text-rose-400'
                    : 'text-emerald-400'
                }`}
              >
                {fmtSignedPct(activeAccount?.total_return_pct ?? 0)}
                {selectedMode === 'ETF_DCA' &&
                  activeAccount?.xirr_pct !== null &&
                  activeAccount?.xirr_pct !== undefined && (
                    <span className="text-[11px] text-emerald-300 ml-1">
                      ({fmtSignedPct(activeAccount.xirr_pct, 1)}年化)
                    </span>
                  )}
              </span>
            </div>
            <div className="mt-1 flex items-baseline justify-between font-mono text-[11px]">
              <span className="text-slate-400">
                {selectedMode === 'ETF_DCA' ? '运行计划 / 在持市值' : '模拟胜率 / 已结案'}
              </span>
              <span className="text-slate-200">
                {selectedMode === 'ETF_DCA'
                  ? `${activeAccount?.open_count ?? 0} 个 · ¥${Number(
                      activeAccount?.market_value ?? 0
                    ).toLocaleString('zh-CN', { maximumFractionDigits: 0 })}`
                  : `${Number(activeDiag.win_rate ?? 0).toFixed(1)}% (${
                      activeDiag.settled_count ?? 0
                    }笔)`}
              </span>
            </div>
          </div>

          {/* Real delivery book */}
          <div className="p-3 rounded-xl bg-slate-950/70 border border-purple-500/30">
            <div className="text-[10px] text-purple-300 font-semibold">实盘交割账本 (真实成交)</div>
            <div className="mt-1.5 flex items-baseline justify-between font-mono">
              <span className="text-xs text-slate-400">实盘配对均收益</span>
              <span
                className={`text-base font-bold ${
                  Number(realVsPaper?.real_return_pct ?? 0) >= 0
                    ? 'text-rose-400'
                    : 'text-emerald-400'
                }`}
              >
                {(realVsPaper?.real_matched_sells ?? 0) > 0 &&
                realVsPaper?.real_return_pct !== null &&
                realVsPaper?.real_return_pct !== undefined
                  ? fmtSignedPct(realVsPaper.real_return_pct)
                  : '暂无配对结案'}
              </span>
            </div>
            <div className="mt-1 flex items-baseline justify-between font-mono text-[11px]">
              <span className="text-slate-400">实盘胜率 / 计划内执行率</span>
              <span className="text-slate-200">
                {Number(realVsPaper?.real_win_rate ?? 0).toFixed(1)}% /{' '}
                {Number(realVsPaper?.planned_execution_rate_pct ?? 100).toFixed(1)}%
              </span>
            </div>
            <div className="mt-0.5 text-[10px] font-mono text-slate-500 text-right">
              配对卖出 {realVsPaper?.real_matched_sells ?? 0} 笔 · 累计交割{' '}
              {realVsPaper?.real_trade_count ?? realVsPaper?.real_trades_count ?? 0} 笔
            </div>
          </div>

          {/* Execution gap diagnosis */}
          <div className="p-3 rounded-xl bg-slate-950/70 border border-amber-500/30">
            <div className="text-[10px] text-amber-300 font-semibold flex items-center gap-1">
              <ArrowRightLeft className="w-3 h-3" /> 执行偏差诊断
            </div>
            <div className="mt-1.5 flex items-baseline justify-between font-mono">
              <span className="text-xs text-slate-400">实盘 − 模拟差值</span>
              <span
                className={`text-base font-bold ${
                  Number(realVsPaper?.execution_gap_pct ?? realVsPaper?.return_gap_pct ?? 0) >= 0
                    ? 'text-rose-400'
                    : 'text-amber-300'
                }`}
              >
                {realVsPaper?.execution_gap_pct !== undefined
                  ? fmtSignedPct(realVsPaper.execution_gap_pct)
                  : realVsPaper?.return_gap_pct !== undefined
                  ? fmtSignedPct(realVsPaper.return_gap_pct)
                  : '-'}
              </span>
            </div>
            <p className="text-[10px] text-slate-400 mt-1 leading-relaxed">
              {realVsPaper?.diagnosis ||
                realVsPaper?.note ||
                '使用顶部「今日镜像跟单信号栏」一键记入实盘交割，系统将自动量化心理与执行偏差。'}
            </p>
          </div>
        </div>
      </div>

      {/* Mode-Specific (strategy × macro_regime) Attribution Table */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 overflow-hidden">
        <div className="px-4 py-2.5 bg-slate-900 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-bold text-slate-200">
            📊 {activeMeta.shortLabel} (策略战法 × 宏观周期) 分桶归因表现 ({byRegimeRows.length} 组)
          </span>
          <span className="text-[10px] text-slate-400">
            {selectedMode === 'ETF_DCA'
              ? 'ETF 定投以 3 年历史分位与资金加权 XIRR 评估，严禁以短线胜率误杀低位吸筹'
              : '按独立账本 × 宏观周期分桶，防止熊市回撤误杀牛市高期望战法'}
          </span>
        </div>

        {byRegimeRows.length === 0 ? (
          <div className="py-7 text-center text-xs text-slate-500">
            {selectedMode === 'ETF_DCA'
              ? '定投模式以 750 日多策略定投回测 PK（下方回测闸门）为核心归因依据，永久保持零硬止损。'
              : `${activeMeta.label} 暂无已结案的宏观分桶归因样本，待模拟盘产生平仓记录后自动生成。`}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-300">
              <thead className="bg-slate-950/70 text-[11px] text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="py-2 px-3">策略战法</th>
                  <th className="py-2 px-3">宏观环境</th>
                  <th className="py-2 px-3">样本数</th>
                  <th className="py-2 px-3">胜率</th>
                  <th className="py-2 px-3">均收益 / 期望收益</th>
                  <th className="py-2 px-3">止损被扫率</th>
                  <th className="py-2 px-3">冲高落袋率</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-mono text-[11px]">
                {byRegimeRows.map((row, idx) => (
                  <tr
                    key={`${row.strategy_id}-${row.macro_regime}-${idx}`}
                    className="hover:bg-slate-900/60"
                  >
                    <td className="py-2 px-3 font-sans font-semibold text-slate-200">
                      {row.strategy_name || row.strategy_id}
                    </td>
                    <td className="py-2 px-3">
                      <span
                        className={`text-[10px] px-2 py-0.5 rounded border font-bold ${regimeBadgeClass(
                          row.macro_regime
                        )}`}
                      >
                        {row.macro_regime}
                      </span>
                    </td>
                    <td className="py-2 px-3 text-slate-300">
                      {row.settled ?? row.sample_count ?? row.count ?? row.total ?? 0}
                    </td>
                    <td className="py-2 px-3 text-indigo-300 font-bold">
                      {Number(row.win_rate ?? 0).toFixed(1)}%
                    </td>
                    <td className="py-2 px-3">
                      <span
                        className={
                          (row.expectancy_pct ?? row.avg_return_pct ?? 0) >= 0
                            ? 'text-rose-400 font-bold'
                            : 'text-emerald-400 font-bold'
                        }
                      >
                        {fmtSignedPct(row.expectancy_pct ?? row.avg_return_pct ?? 0)}
                      </span>
                    </td>
                    <td className="py-2 px-3 text-amber-300">
                      {row.sl_sweep_rate_pct !== null && row.sl_sweep_rate_pct !== undefined
                        ? `${Number(row.sl_sweep_rate_pct).toFixed(1)}%`
                        : '-'}
                    </td>
                    <td className="py-2 px-3 text-teal-300">
                      {row.avg_mfe_capture_pct !== null && row.avg_mfe_capture_pct !== undefined
                        ? `${Number(row.avg_mfe_capture_pct).toFixed(1)}%`
                        : '-'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Mode-Specific Backtest-Gated Evolution Proposal Panel */}
      <div className="p-4 rounded-xl bg-gradient-to-br from-purple-950/30 via-slate-900 to-slate-950 border border-purple-500/35 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-xs sm:text-sm font-bold text-purple-200 flex items-center gap-2">
              <FlaskConical className="w-4 h-4 text-purple-400" />
              <span>
                {activeMeta.label} · 回测闸门参数进化工作台
              </span>
              {selectedMode === 'ETF_DCA' && (
                <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 font-semibold inline-flex items-center gap-1">
                  <Shield className="w-3 h-3" /> 永久零硬止损锁死
                </span>
              )}
            </h3>
            <p className="text-[11px] text-slate-400 mt-0.5">
              {selectedMode === 'SHORT_TERM' &&
                '周度进化 (冷却7天)：基于短线止损被扫与移动止盈诊断，经 250 日龙头回测对比，严控单笔止损区间 [-6.5%, -3.5%]'}
              {selectedMode === 'MID_TERM' &&
                '月度进化 (冷却20天)：基于中线波段期望收益与 MA 防守诊断，经 365 日沪深300回测闸门校验'}
              {selectedMode === 'LONG_TERM' &&
                '季度体检：以 500 日红利低波回测与组合回撤体检驱动，锁死 require_weekly_ma20=False 与宽止损区间 [-15%, -10%]'}
              {selectedMode === 'ETF_DCA' &&
                '半年回测 PK：运行 750 日核心 ETF 定投多策略回测对比，仅调优吸筹百分位与分批止盈档位，严禁引入任何硬止损'}
            </p>
          </div>

          <button
            type="button"
            onClick={handleProposeEvolution}
            disabled={isProposing}
            className="px-4 py-2 rounded-xl bg-gradient-to-r from-purple-600 to-indigo-600 hover:from-purple-500 hover:to-indigo-500 disabled:opacity-50 text-white text-xs font-bold flex items-center gap-1.5 shadow-lg shadow-purple-950/40 cursor-pointer transition-all"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isProposing ? 'animate-spin' : ''}`} />
            <span>
              {isProposing ? `正在回测校验 ${activeMeta.shortLabel} 参数...` : '🧪 生成该模式进化提案'}
            </span>
          </button>
        </div>

        {evoError && (
          <div className="p-3 rounded-xl bg-rose-950/60 border border-rose-500/40 text-rose-200 text-xs flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0" />
            <span>{evoError}</span>
          </div>
        )}

        {evoProposal && (
          <div className="space-y-3 pt-2 border-t border-slate-800/80">
            {/* Badges Row: approved_by_gate + sample_gate + version */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                {evoApproved ? (
                  <span className="px-2.5 py-1 rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 text-xs font-bold flex items-center gap-1">
                    <CheckCircle2 className="w-3.5 h-3.5" /> ✅ 已通过历史回测闸门 ({evoGateStatus})
                  </span>
                ) : (
                  <span className="px-2.5 py-1 rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/40 text-xs font-bold flex items-center gap-1">
                    <AlertTriangle className="w-3.5 h-3.5" /> ⚠️ 闸门未自动放行 ({evoGateStatus})
                  </span>
                )}

                {evoSampleGate && (
                  <span
                    className={`px-2.5 py-1 rounded-full border text-[11px] font-mono font-bold ${
                      evoSampleReady
                        ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
                        : 'bg-amber-500/15 text-amber-300 border-amber-500/40'
                    }`}
                  >
                    样本闸门: {evoSampleGate.current ?? 0}/{evoSampleGate.required ?? 0}{' '}
                    {evoSampleReady ? '✓ 达标' : '⏳ 积累中'}
                  </span>
                )}

                {evoProposal.cadence_label && (
                  <span className="text-[11px] text-slate-400">
                    {evoProposal.cadence_label}
                  </span>
                )}
              </div>

              {evoCurrentVersion !== undefined && (
                <span className="text-[11px] font-mono text-slate-400">
                  当前模式版本: v{evoCurrentVersion}
                </span>
              )}
            </div>

            {/* Findings / Diagnosis */}
            <div className="p-3 rounded-xl bg-slate-950/80 border border-slate-800 space-y-2 text-xs">
              <div className="font-bold text-slate-200">🔍 诊断结论与关键发现</div>
              {Array.isArray(evoProposal.findings) && evoProposal.findings.length > 0 ? (
                <ul className="list-disc pl-4 space-y-1 text-slate-300 text-[11px]">
                  {evoProposal.findings.map((line: string, i: number) => (
                    <li key={i}>{line}</li>
                  ))}
                </ul>
              ) : evoProposal.proposed_summary || evoProposal.summary ? (
                <p className="text-slate-300 text-[11px] leading-relaxed">
                  {evoProposal.proposed_summary || evoProposal.summary}
                </p>
              ) : null}
            </div>

            {/* Baseline vs Candidate Backtest Metrics */}
            {(evoBaseline || evoCandidate) && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800">
                  <div className="text-[11px] font-bold text-slate-400 mb-2">
                    📌 进化前基线回测 (Baseline)
                  </div>
                  <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                    <div>
                      <span className="text-slate-500">累计收益: </span>
                      <span className="text-slate-200 font-bold">
                        {fmtSignedPct(evoBaseline?.total_return_pct ?? evoBaseline?.return_pct)}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">最大回撤: </span>
                      <span className="text-emerald-300 font-bold">
                        {Number(evoBaseline?.max_drawdown_pct ?? 0).toFixed(2)}%
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">胜率: </span>
                      <span className="text-slate-200">
                        {Number(evoBaseline?.win_rate ?? 0).toFixed(1)}%
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">综合分: </span>
                      <span className="text-indigo-300 font-bold">
                        {Number(evoBaseline?.composite_score ?? evoBaseline?.score ?? 0).toFixed(2)}
                      </span>
                    </div>
                  </div>
                </div>

                <div className="p-3 rounded-xl bg-slate-950/70 border border-purple-500/40">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[11px] font-bold text-purple-300">
                      🚀 进化后候选回测 (Candidate)
                    </span>
                    {evoScoreDelta !== undefined && (
                      <span className="text-[10px] font-mono text-slate-400">
                        评分Δ{' '}
                        {Number(evoScoreDelta) >= 0
                          ? `+${Number(evoScoreDelta).toFixed(2)}`
                          : Number(evoScoreDelta).toFixed(2)}
                        {evoDdDelta !== undefined &&
                          ` · 回撤Δ ${
                            Number(evoDdDelta) >= 0
                              ? `+${Number(evoDdDelta).toFixed(2)}%`
                              : `${Number(evoDdDelta).toFixed(2)}%`
                          }`}
                      </span>
                    )}
                  </div>
                  <div className="grid grid-cols-2 gap-2 font-mono text-[11px]">
                    <div>
                      <span className="text-slate-500">累计收益: </span>
                      <span className="text-rose-300 font-bold">
                        {fmtSignedPct(evoCandidate?.total_return_pct ?? evoCandidate?.return_pct)}
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">最大回撤: </span>
                      <span className="text-emerald-300 font-bold">
                        {Number(evoCandidate?.max_drawdown_pct ?? 0).toFixed(2)}%
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">胜率: </span>
                      <span className="text-slate-200">
                        {Number(evoCandidate?.win_rate ?? 0).toFixed(1)}%
                      </span>
                    </div>
                    <div>
                      <span className="text-slate-500">综合分: </span>
                      <span className="text-purple-300 font-bold">
                        {Number(evoCandidate?.composite_score ?? evoCandidate?.score ?? 0).toFixed(2)}
                      </span>
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* Before/After Parameter Diff Table */}
            {diffKeys.length > 0 && (
              <div className="rounded-xl bg-slate-950/80 border border-slate-800 overflow-hidden">
                <div className="px-3 py-2 bg-slate-900/90 border-b border-slate-800 text-[11px] font-bold text-slate-200">
                  ⚙️ 进化前后参数对比表 (Before vs After Diff)
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-[11px]">
                    <thead className="bg-slate-950 text-[10px] text-slate-500 border-b border-slate-800">
                      <tr>
                        <th className="py-1.5 px-3">参数项</th>
                        <th className="py-1.5 px-3">当前生效值 (Before)</th>
                        <th className="py-1.5 px-3">候选建议值 (After)</th>
                        <th className="py-1.5 px-3 text-right">变更状态</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/50 font-mono">
                      {diffKeys.map((k) => {
                        const prevVal = evoProposal.current_config?.[k];
                        const nextVal = evoProposal.proposed_config?.[k];
                        const prevStr = formatParamVal(k, prevVal);
                        const nextStr = formatParamVal(k, nextVal);
                        const changed = prevStr !== nextStr;
                        return (
                          <tr
                            key={k}
                            className={changed ? 'bg-amber-950/15' : 'hover:bg-slate-900/40'}
                          >
                            <td className="py-1.5 px-3 font-sans">
                              <span className="text-slate-200 font-semibold">
                                {PARAM_LABELS[k] || k}
                              </span>
                              <span className="text-[10px] font-mono text-slate-500 ml-1.5">
                                {k}
                              </span>
                            </td>
                            <td className="py-1.5 px-3 text-slate-400">{prevStr}</td>
                            <td
                              className={`py-1.5 px-3 font-bold ${
                                changed ? 'text-amber-300' : 'text-indigo-300'
                              }`}
                            >
                              {nextStr}
                            </td>
                            <td className="py-1.5 px-3 text-right font-sans">
                              {changed ? (
                                <span className="px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40 text-[10px] font-bold">
                                  待调整
                                </span>
                              ) : (
                                <span className="text-[10px] text-slate-500">保持不变</span>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {/* Confirm Apply Bar */}
            {evoProposal.proposed_config && (
              <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                {!(evoApproved && evoSampleReady) ? (
                  <label className="flex items-center gap-2 text-xs text-amber-200 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={forceConfirmApply}
                      onChange={(e) => setForceConfirmApply(e.target.checked)}
                      className="rounded border-amber-500 bg-slate-900 text-amber-500"
                    />
                    <span>
                      {!evoSampleReady
                        ? '样本数尚未达标，但我已审阅回测对比，仍需人工确认强制应用'
                        : '回测闸门未自动放行，但我已审阅详情，仍需人工确认应用'}
                    </span>
                  </label>
                ) : (
                  <span className="text-xs text-emerald-300 flex items-center gap-1">
                    <Check className="w-4 h-4" /> 回测闸门与样本数均已通过，应用后将即时写入 {activeMeta.label} 实盘与选股引擎
                  </span>
                )}

                {((evoApproved && evoSampleReady) || forceConfirmApply) && (
                  <button
                    type="button"
                    onClick={handleApplyEvolution}
                    disabled={isApplying}
                    className="px-4 py-2 rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 disabled:opacity-50 text-white text-xs font-bold flex items-center gap-1.5 shadow-lg cursor-pointer"
                  >
                    <CheckCircle2 className="w-4 h-4" />
                    <span>
                      {isApplying ? '正在写入实盘参数...' : '✅ 确认应用并写入实盘参数'}
                    </span>
                  </button>
                )}
              </div>
            )}

            {applyResult && (
              <div className="p-2.5 rounded-lg bg-emerald-950/70 border border-emerald-500/40 text-emerald-200 text-xs font-semibold">
                🎉 {applyResult.message || '进化参数已应用并写入运行配置'}
                {evoAppliedVersion ? `（最新生效版本: v${evoAppliedVersion}）` : ''}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Evolution Audit History & One-Click Rollback */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 overflow-hidden">
        <div className="px-4 py-2.5 bg-slate-900 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <History className="w-4 h-4 text-sky-400" />
            <span className="text-xs font-bold text-slate-200">
              {activeMeta.label} · 进化历史审计 & 一键回滚 ({historyList.length})
            </span>
          </div>

          <div className="flex items-center gap-2">
            {hasAppliedHistory && (
              <button
                type="button"
                onClick={() => handleRollback(undefined)}
                disabled={rollingBackId !== null}
                className="px-2.5 py-1 rounded-lg bg-amber-600/25 hover:bg-amber-600 text-amber-200 hover:text-white border border-amber-500/40 text-[11px] font-bold flex items-center gap-1 cursor-pointer disabled:opacity-50 transition-colors"
              >
                <RotateCcw className={`w-3 h-3 ${rollingBackId === 'latest' ? 'animate-spin' : ''}`} />
                <span>{rollingBackId === 'latest' ? '回滚中...' : '⏪ 回滚至上一版本'}</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => loadHistory(selectedMode)}
              disabled={isLoadingHistory}
              className="p-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-400 hover:text-slate-100 cursor-pointer"
              title="刷新进化历史"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isLoadingHistory ? 'animate-spin' : ''}`} />
            </button>
          </div>
        </div>

        {isLoadingHistory && historyList.length === 0 ? (
          <div className="py-6 text-center text-xs text-slate-500">正在加载进化审计日志...</div>
        ) : historyList.length === 0 ? (
          <div className="py-6 text-center text-xs text-slate-500">
            {activeMeta.label} 暂无历史进化记录。应用进化提案后，所有前后参数快照均会永久留痕并支持一键回滚。
          </div>
        ) : (
          <div className="divide-y divide-slate-800/60 max-h-72 overflow-y-auto">
            {historyList.map((item) => {
              const beforeObj = item.before_params || parseMaybeJson(item.before_params_json);
              const afterObj = item.after_params || parseMaybeJson(item.after_params_json);
              const isApplied = String(item.status || '').toUpperCase() === 'APPLIED';
              const changedEntries = afterObj
                ? Object.entries(afterObj).filter(([k, v]) => {
                    if (!beforeObj) return true;
                    return JSON.stringify(beforeObj[k]) !== JSON.stringify(v);
                  })
                : [];

              return (
                <div
                  key={item.id}
                  className="px-4 py-2.5 hover:bg-slate-900/60 flex flex-wrap items-center justify-between gap-3 text-xs"
                >
                  <div className="min-w-0 space-y-1 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono font-bold text-slate-200">
                        v{item.version ?? 1}
                      </span>
                      <span
                        className={`text-[10px] px-1.5 py-0.2 rounded border font-bold ${statusBadgeClass(
                          item.status
                        )}`}
                      >
                        {item.status}
                      </span>
                      <span className="text-[10px] font-mono text-slate-500">
                        {item.created_at || '-'}
                      </span>
                      <span className="text-[10px] font-mono text-slate-500">#{item.id}</span>
                    </div>
                    {item.summary && (
                      <div className="text-[11px] text-slate-300 leading-relaxed">
                        {item.summary}
                      </div>
                    )}
                    {changedEntries.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 pt-0.5 font-mono text-[10px]">
                        {changedEntries.slice(0, 6).map(([k, v]) => (
                          <span
                            key={k}
                            className="px-1.5 py-0.5 rounded bg-slate-950 border border-slate-800 text-slate-300"
                          >
                            <span className="text-slate-500">{k}:</span>{' '}
                            {beforeObj && beforeObj[k] !== undefined && (
                              <span className="line-through text-slate-500 mr-1">
                                {formatParamVal(k, beforeObj[k])}
                              </span>
                            )}
                            <span className="text-amber-300">{formatParamVal(k, v)}</span>
                          </span>
                        ))}
                      </div>
                    )}
                  </div>

                  {isApplied && (
                    <button
                      type="button"
                      onClick={() => handleRollback(item.id)}
                      disabled={rollingBackId !== null}
                      className="shrink-0 px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-amber-600/30 border border-slate-700 hover:border-amber-500/50 text-slate-300 hover:text-amber-200 text-[10px] font-bold flex items-center gap-1 cursor-pointer disabled:opacity-50 transition-colors"
                    >
                      <RotateCcw
                        className={`w-3 h-3 ${rollingBackId === item.id ? 'animate-spin' : ''}`}
                      />
                      <span>{rollingBackId === item.id ? '回滚中...' : '一键回滚'}</span>
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
