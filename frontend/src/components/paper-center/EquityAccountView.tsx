import React, { useState } from 'react';
import {
  TrendingUp,
  RotateCcw,
  ChevronDown,
  ChevronUp,
  Sliders,
  Shield,
} from 'lucide-react';
import {
  ACCOUNT_META,
  AccountBookData,
  EquityAccountMode,
  StockPaperLogItem,
  StockPaperPositionItem,
  fmtMoney,
  fmtSignedMoney,
  fmtSignedPct,
  regimeBadgeClass,
} from './types';

interface EquityAccountViewProps {
  mode: EquityAccountMode;
  account: AccountBookData;
  isLoadingOverview: boolean;
  closingPosId: number | null;
  isResetting: boolean;
  onSelectStock?: (symbol: string) => void;
  onManualClose: (pos: StockPaperPositionItem) => void;
  onResetAccount: (mode: EquityAccountMode) => void;
}

export const EquityAccountView: React.FC<EquityAccountViewProps> = ({
  mode,
  account,
  isLoadingOverview,
  closingPosId,
  isResetting,
  onSelectStock,
  onManualClose,
  onResetAccount,
}) => {
  const [showLogs, setShowLogs] = useState(false);
  const [showParamsDetail, setShowParamsDetail] = useState(false);

  const meta = ACCOUNT_META[mode];
  const diag = account.diagnostics || {};
  const openPositions: StockPaperPositionItem[] = account.open_positions || [];
  const tradeLogs: StockPaperLogItem[] = account.trade_logs || [];
  const runtimeParams = account.runtime_params || {};

  const initialCapital = account.initial_capital ?? meta.defaultCapital;
  const totalEquity = account.total_equity ?? initialCapital;
  const cash = account.cash ?? initialCapital;
  const marketValue = account.market_value ?? 0;
  const unrealizedPnl = account.unrealized_pnl ?? 0;
  const realizedPnl = account.realized_pnl ?? 0;
  const totalReturnPct = account.total_return_pct ?? 0;
  const maxPositions = account.max_positions ?? meta.defaultMaxPositions;

  const defaultMaPeriod =
    Number(runtimeParams.exit_ma_period) ||
    (mode === 'SHORT_TERM' ? 10 : mode === 'LONG_TERM' ? 60 : 20);
  const defaultMaxBars =
    Number(runtimeParams.max_holding_bars) ||
    (mode === 'SHORT_TERM' ? 10 : mode === 'LONG_TERM' ? 250 : 45);
  const maBreakTol =
    Number(runtimeParams.ma_break_tol) || (mode === 'LONG_TERM' ? 0.97 : 0.992);
  const maBreakDropPct = ((1 - maBreakTol) * 100).toFixed(1);

  const settledCount = Number(diag.settled_count ?? 0);
  const minSampleReq = Number(diag.min_sample_required ?? meta.defaultMinSample);
  const profitFactor = diag.profit_factor;

  const slPctDisplay =
    runtimeParams.default_stop_loss_pct !== undefined
      ? `${Number(runtimeParams.default_stop_loss_pct).toFixed(1)}%`
      : runtimeParams.hard_sl_cap !== undefined
      ? `-${(Number(runtimeParams.hard_sl_cap) * 100).toFixed(1)}%`
      : mode === 'SHORT_TERM'
      ? '-4.5%'
      : mode === 'LONG_TERM'
      ? '-12.0%'
      : '-6.0%';

  const tpPctDisplay =
    runtimeParams.default_take_profit_pct !== undefined
      ? `+${Number(runtimeParams.default_take_profit_pct).toFixed(0)}%`
      : mode === 'SHORT_TERM'
      ? '+10%'
      : mode === 'LONG_TERM'
      ? '+35%'
      : '+18%';

  const trailingTrigPct =
    runtimeParams.trailing_trigger_pct !== undefined
      ? (Number(runtimeParams.trailing_trigger_pct) * 100).toFixed(0)
      : mode === 'SHORT_TERM'
      ? '7'
      : mode === 'LONG_TERM'
      ? '25'
      : '12';
  const trailingDdPct =
    runtimeParams.trailing_drawdown_pct !== undefined
      ? (Number(runtimeParams.trailing_drawdown_pct) * 100).toFixed(0)
      : mode === 'SHORT_TERM'
      ? '4'
      : mode === 'LONG_TERM'
      ? '10'
      : '6';

  return (
    <div className="space-y-3.5">
      {/* Mode Banner & Live Runtime Params Pill + Reset Button */}
      <div className="p-3 rounded-xl bg-slate-900/90 border border-slate-800 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className={`px-2 py-0.5 rounded-lg border font-bold ${meta.badgeClass}`}>
              {account.label || meta.label}
            </span>
            <span className="px-2 py-0.5 rounded-lg bg-slate-950 border border-slate-800 text-slate-300 text-[11px]">
              {account.cadence_label || meta.defaultCadence}
            </span>
            <span className="text-slate-300 text-[11px]">
              {account.exit_rule_summary || meta.defaultExitRule}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setShowParamsDetail((v) => !v)}
              className="px-2.5 py-1 rounded-lg bg-indigo-950/70 hover:bg-indigo-900/70 border border-indigo-500/35 text-indigo-200 text-[11px] font-mono flex items-center gap-1.5 cursor-pointer transition-colors"
              title="查看当前生效的实时运行参数（进化应用后自动同步）"
            >
              <Sliders className="w-3 h-3 text-indigo-400" />
              <span>
                生效参数: SL {slPctDisplay} · TP {tpPctDisplay} · MA{defaultMaPeriod} · {defaultMaxBars}日
              </span>
              {showParamsDetail ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
            </button>

            <button
              type="button"
              onClick={() => onResetAccount(mode)}
              disabled={isResetting}
              className="px-2.5 py-1 rounded-lg bg-slate-950 hover:bg-rose-950/70 border border-slate-700 hover:border-rose-500/50 text-slate-300 hover:text-rose-200 text-[11px] font-semibold flex items-center gap-1 transition-colors cursor-pointer disabled:opacity-50"
            >
              <RotateCcw className={`w-3 h-3 ${isResetting ? 'animate-spin' : ''}`} />
              <span>{isResetting ? '重置中...' : '重置本账本'}</span>
            </button>
          </div>
        </div>

        {/* Macro Gate Summary Row */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400 pt-1 border-t border-slate-800/70">
          <div className="flex items-center gap-1.5">
            <Shield className="w-3.5 h-3.5 text-sky-400 shrink-0" />
            <span>宏观闸门：{account.macro_gate_summary || meta.defaultMacroGate}</span>
          </div>
          <div className="font-mono text-[10px] text-slate-500">
            移动止盈：浮盈≥{trailingTrigPct}% 触发回撤 {trailingDdPct}% 保护 · 破 MA{defaultMaPeriod}(-{maBreakDropPct}%) 离场
          </div>
        </div>

        {/* Expanded Live Runtime Params Grid */}
        {showParamsDetail && (
          <div className="pt-2 border-t border-slate-800/70 flex flex-wrap gap-1.5 font-mono text-[10px]">
            {Object.keys(runtimeParams).length === 0 ? (
              <span className="text-slate-500">使用默认模式参数</span>
            ) : (
              Object.entries(runtimeParams).map(([k, v]) => {
                if (typeof v === 'object' && v !== null) {
                  return (
                    <span
                      key={k}
                      className="px-2 py-0.5 rounded bg-slate-950 border border-slate-800 text-slate-300"
                    >
                      <span className="text-slate-500">{k}:</span> {JSON.stringify(v)}
                    </span>
                  );
                }
                return (
                  <span
                    key={k}
                    className="px-2 py-0.5 rounded bg-slate-950 border border-slate-800 text-indigo-200"
                  >
                    <span className="text-slate-500">{k}:</span> {String(v)}
                  </span>
                );
              })
            )}
          </div>
        )}
      </div>

      {/* 8 Mode-Specific KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-2.5">
        <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
          <div className="text-[10px] text-slate-400">独立本金 / 当前总权益</div>
          <div className="text-base font-bold font-mono text-slate-100 mt-0.5">
            ¥{fmtMoney(totalEquity, 0)}
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5 font-mono">
            初始本金 ¥{fmtMoney(initialCapital, 0)}
          </div>
        </div>

        <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
          <div className="text-[10px] text-slate-400">可用虚拟现金</div>
          <div className="text-base font-bold font-mono text-emerald-300 mt-0.5">
            ¥{fmtMoney(cash, 0)}
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5">
            并发槽位 {openPositions.length} / {maxPositions} 只
          </div>
        </div>

        <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
          <div className="text-[10px] text-slate-400">在持市值 / 实时浮盈</div>
          <div className="text-base font-bold font-mono text-sky-300 mt-0.5">
            ¥{fmtMoney(marketValue, 0)}
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5 font-mono">
            浮盈:{' '}
            <span className={unrealizedPnl >= 0 ? 'text-rose-400' : 'text-emerald-400'}>
              {fmtSignedMoney(unrealizedPnl, 0)}
            </span>
          </div>
        </div>

        <div className="p-3 rounded-xl bg-slate-900 border border-slate-800">
          <div className="text-[10px] text-slate-400">本账本累计收益率</div>
          <div
            className={`text-base font-bold font-mono mt-0.5 ${
              totalReturnPct >= 0 ? 'text-rose-400' : 'text-emerald-400'
            }`}
          >
            {fmtSignedPct(totalReturnPct)}
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5 font-mono">
            已落袋 {fmtSignedMoney(realizedPnl, 0)}
          </div>
        </div>

        <div className="p-3 rounded-xl bg-slate-900/80 border border-slate-800">
          <div className="text-[10px] text-slate-400">已结案胜率 / 样本进度</div>
          <div className="text-base font-bold font-mono text-indigo-300 mt-0.5">
            {Number(diag.win_rate ?? 0).toFixed(1)}%
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5 font-mono">
            已结案 {settledCount} 笔
            {minSampleReq > 0 && (
              <span className={settledCount >= minSampleReq ? ' text-emerald-400' : ' text-amber-400'}>
                {' '}
                (进化门槛 {settledCount}/{minSampleReq})
              </span>
            )}
          </div>
        </div>

        <div className="p-3 rounded-xl bg-slate-900/80 border border-slate-800">
          <div className="text-[10px] text-slate-400">期望收益 / 盈亏比 (PF)</div>
          <div
            className={`text-base font-bold font-mono mt-0.5 ${
              Number(diag.expectancy_pct ?? 0) >= 0 ? 'text-rose-400' : 'text-emerald-400'
            }`}
          >
            {fmtSignedPct(diag.expectancy_pct ?? 0)}
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5 font-mono">
            Profit Factor:{' '}
            <strong className="text-slate-300">
              {profitFactor !== null && profitFactor !== undefined && Number.isFinite(Number(profitFactor))
                ? Number(profitFactor).toFixed(2)
                : '-'}
            </strong>
          </div>
        </div>

        <div className="p-3 rounded-xl bg-slate-900/80 border border-slate-800">
          <div className="text-[10px] text-slate-400">止损被扫率 (SL Sweep)</div>
          <div
            className={`text-base font-bold font-mono mt-0.5 ${
              Number(diag.sl_sweep_rate_pct ?? 0) > 35 ? 'text-amber-400' : 'text-slate-200'
            }`}
          >
            {diag.sl_sweep_rate_pct !== null && diag.sl_sweep_rate_pct !== undefined
              ? `${Number(diag.sl_sweep_rate_pct).toFixed(1)}%`
              : '0.0%'}
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5">止损后10日内反包成本比例</div>
        </div>

        <div className="p-3 rounded-xl bg-slate-900/80 border border-slate-800">
          <div className="text-[10px] text-slate-400">冲高落袋率 (MFE Capture)</div>
          <div className="text-base font-bold font-mono text-teal-300 mt-0.5">
            {diag.avg_mfe_capture_pct !== null && diag.avg_mfe_capture_pct !== undefined
              ? `${Number(diag.avg_mfe_capture_pct).toFixed(1)}%`
              : '0.0%'}
          </div>
          <div className="text-[10px] text-slate-500 mt-0.5">最终收益占最高浮盈比例</div>
        </div>
      </div>

      {/* Open Positions Table */}
      <div className="rounded-xl border border-slate-800 overflow-hidden bg-slate-900/50">
        <div className="px-4 py-2.5 bg-slate-900 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-bold text-slate-200">
            {meta.emoji} {meta.shortLabel}在持模拟仓位 ({openPositions.length} / {maxPositions})
          </span>
          <span className="text-[10px] text-slate-400">
            退出引擎: 硬止损({slPctDisplay}) → 浮盈≥{trailingTrigPct}%回撤{trailingDdPct}% → 破MA{defaultMaPeriod}(-{maBreakDropPct}%) → 目标止盈({tpPctDisplay}) → {defaultMaxBars}日周期
          </span>
        </div>

        {isLoadingOverview && openPositions.length === 0 ? (
          <div className="py-10 text-center text-xs text-slate-400">
            正在同步 {meta.label} 模拟持仓与实时市价...
          </div>
        ) : openPositions.length === 0 ? (
          <div className="py-10 text-center space-y-1.5">
            <TrendingUp className="w-7 h-7 text-slate-600 mx-auto" />
            <p className="text-xs text-slate-400">{meta.label} 暂无在持模拟仓位</p>
            <p className="text-[11px] text-slate-500">
              AI 选股命中该模式战法时将自动按本账本独立资金与风控参数建仓，也可在「🎯 机会与入账候选」中一键手动入账
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs text-slate-300">
              <thead className="bg-slate-950/70 text-[11px] text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="py-2.5 px-3">标的 / 战法 / 宏观</th>
                  <th className="py-2.5 px-3">现价 / 成本</th>
                  <th className="py-2.5 px-3">股数 / 市值</th>
                  <th className="py-2.5 px-3">浮盈% (MFE/MAE)</th>
                  <th className="py-2.5 px-3">止损 / 目标</th>
                  <th className="py-2.5 px-3">均线防守</th>
                  <th className="py-2.5 px-3">持仓周期</th>
                  <th className="py-2.5 px-3 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-mono text-[11px]">
                {openPositions.map((pos) => {
                  const currPrice = Number(pos.current_price ?? pos.entry_price ?? 0);
                  const entryPrice = Number(pos.entry_price ?? 0);
                  const retPct =
                    pos.unrealized_return_pct ??
                    pos.return_pct ??
                    (entryPrice > 0 ? ((currPrice - entryPrice) / entryPrice) * 100 : 0);
                  const mktVal = pos.market_value ?? currPrice * (pos.shares || 0);
                  const maPeriod = pos.exit_ma_period || defaultMaPeriod;
                  const maVal = pos.ma_defense_price ?? pos.ma20 ?? null;
                  const maxBars = pos.max_holding_bars ?? defaultMaxBars;

                  return (
                    <tr key={pos.id} className="hover:bg-slate-900/70">
                      <td className="py-2.5 px-3 font-sans">
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => onSelectStock?.(pos.symbol)}
                            className="font-bold text-slate-100 hover:text-indigo-300 cursor-pointer"
                          >
                            {pos.name}
                          </button>
                          <span className="text-[10px] font-mono text-slate-400">{pos.symbol}</span>
                        </div>
                        <div className="flex items-center gap-1.5 mt-0.5 flex-wrap">
                          <span className="text-[10px] text-indigo-300">
                            {pos.strategy_name || pos.strategy_id || `${meta.shortLabel}策略`}
                          </span>
                          {pos.macro_regime && (
                            <span
                              className={`text-[9px] px-1.5 py-0.2 rounded border ${regimeBadgeClass(
                                pos.macro_regime
                              )}`}
                            >
                              {pos.macro_regime}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="py-2.5 px-3">
                        <div className="font-bold text-slate-100">¥{currPrice.toFixed(2)}</div>
                        <div className="text-[10px] text-slate-400">成本 ¥{entryPrice.toFixed(2)}</div>
                      </td>
                      <td className="py-2.5 px-3">
                        <div className="text-slate-200">{pos.shares} 股</div>
                        <div className="text-[10px] text-slate-400">¥{fmtMoney(mktVal, 0)}</div>
                      </td>
                      <td className="py-2.5 px-3">
                        <div className={`font-bold ${retPct >= 0 ? 'text-rose-400' : 'text-emerald-400'}`}>
                          {fmtSignedPct(retPct)}
                        </div>
                        {(pos.mfe_pct !== undefined || pos.mae_pct !== undefined) && (
                          <div className="text-[10px] text-slate-500">
                            <span className="text-amber-400">+{Number(pos.mfe_pct || 0).toFixed(1)}%</span>
                            {' / '}
                            <span className="text-emerald-400">{Number(pos.mae_pct || 0).toFixed(1)}%</span>
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 px-3">
                        {pos.stop_loss_price ? (
                          <span className="px-1.5 py-0.5 rounded bg-rose-950/70 text-rose-300 border border-rose-800/50">
                            SL ¥{Number(pos.stop_loss_price).toFixed(2)}
                          </span>
                        ) : (
                          <span className="text-slate-500">-</span>
                        )}
                        {pos.target_price && (
                          <div className="text-[10px] text-teal-400 mt-0.5">
                            TP ¥{Number(pos.target_price).toFixed(2)}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 px-3">
                        <div className="text-sky-300 font-semibold">
                          MA{maPeriod}
                          {maVal ? ` ¥${Number(maVal).toFixed(2)}` : ' 跟踪'}
                        </div>
                        <div className="text-[10px] text-slate-500">破位 -{maBreakDropPct}% 离场</div>
                      </td>
                      <td className="py-2.5 px-3">
                        <div className="text-slate-200">
                          {pos.bars_held ?? 0} / {maxBars} 天
                        </div>
                        <div className="text-[10px] text-slate-500">{pos.entry_date || '-'}</div>
                      </td>
                      <td className="py-2.5 px-3 text-right">
                        <button
                          type="button"
                          onClick={() => onManualClose(pos)}
                          disabled={closingPosId === pos.id}
                          className="px-2.5 py-1 rounded-lg bg-rose-600/25 hover:bg-rose-600 text-rose-200 hover:text-white border border-rose-500/40 text-[10px] font-sans font-bold cursor-pointer disabled:opacity-50 transition-colors"
                        >
                          {closingPosId === pos.id ? '平仓中...' : '一键模拟平仓'}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Collapsible Account Trade Logs */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/40 overflow-hidden">
        <button
          type="button"
          onClick={() => setShowLogs((v) => !v)}
          className="w-full px-4 py-2.5 flex items-center justify-between text-xs font-bold text-slate-200 hover:bg-slate-900/80 transition-colors cursor-pointer"
        >
          <span>
            📜 {meta.label} 模拟成交流水 ({tradeLogs.length} 笔)
          </span>
          <span className="flex items-center gap-1 text-[11px] text-slate-400 font-normal">
            <span>{showLogs ? '收起流水' : '展开查看'}</span>
            {showLogs ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </span>
        </button>

        {showLogs && (
          <div className="border-t border-slate-800 overflow-x-auto max-h-72">
            {tradeLogs.length === 0 ? (
              <div className="py-6 text-center text-xs text-slate-500">本账本暂无模拟成交流水</div>
            ) : (
              <table className="w-full text-left text-[11px] font-mono text-slate-300">
                <thead className="bg-slate-950/80 text-[10px] text-slate-500 border-b border-slate-800 sticky top-0">
                  <tr>
                    <th className="py-2 px-3">日期</th>
                    <th className="py-2 px-3">动作</th>
                    <th className="py-2 px-3">标的 / 宏观</th>
                    <th className="py-2 px-3">成交价 × 股数</th>
                    <th className="py-2 px-3">费用</th>
                    <th className="py-2 px-3">盈亏 / 收益率</th>
                    <th className="py-2 px-3">触发说明</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/40">
                  {tradeLogs.map((lg) => (
                    <tr key={lg.id} className="hover:bg-slate-900/50">
                      <td className="py-2 px-3 text-slate-400">{lg.trade_date}</td>
                      <td className="py-2 px-3">
                        {lg.action === 'BUY' ? (
                          <span className="px-1.5 py-0.5 rounded bg-indigo-500/20 text-indigo-300 text-[10px] font-bold">
                            🟢 建仓
                          </span>
                        ) : (
                          <span className="px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300 text-[10px] font-bold">
                            🔴 平仓
                          </span>
                        )}
                      </td>
                      <td className="py-2 px-3 font-sans">
                        <span className="font-semibold text-slate-200">{lg.name}</span>{' '}
                        <span className="text-[10px] font-mono text-slate-400">{lg.symbol}</span>
                        {lg.macro_regime && (
                          <span
                            className={`ml-1.5 text-[9px] px-1 py-0.2 rounded border ${regimeBadgeClass(
                              lg.macro_regime
                            )}`}
                          >
                            {lg.macro_regime}
                          </span>
                        )}
                      </td>
                      <td className="py-2 px-3">
                        ¥{Number(lg.price || 0).toFixed(2)} × {lg.shares}股
                      </td>
                      <td className="py-2 px-3 text-slate-400">¥{Number(lg.fee || 0).toFixed(2)}</td>
                      <td className="py-2 px-3">
                        {lg.net_profit !== null && lg.net_profit !== undefined ? (
                          <span
                            className={
                              lg.net_profit >= 0
                                ? 'text-rose-400 font-bold'
                                : 'text-emerald-400 font-bold'
                            }
                          >
                            {fmtSignedMoney(lg.net_profit, 0)} ({fmtSignedPct(lg.return_pct)})
                          </span>
                        ) : (
                          <span className="text-slate-500">-</span>
                        )}
                      </td>
                      <td className="py-2 px-3 font-sans text-slate-400">{lg.reason || '-'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
