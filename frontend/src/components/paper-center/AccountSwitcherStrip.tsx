import React from 'react';
import {
  ACCOUNT_META,
  ACCOUNT_MODE_ORDER,
  AccountBookData,
  AccountMode,
  fmtMoney,
  fmtSignedPct,
} from './types';

interface AccountSwitcherStripProps {
  accounts: Partial<Record<AccountMode, AccountBookData>>;
  activeAccount: AccountMode;
  onSelectAccount: (mode: AccountMode) => void;
  todaySignalsByMode: Partial<Record<AccountMode, number>>;
}

export const AccountSwitcherStrip: React.FC<AccountSwitcherStripProps> = ({
  accounts,
  activeAccount,
  onSelectAccount,
  todaySignalsByMode,
}) => {
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5">
      {ACCOUNT_MODE_ORDER.map((mode) => {
        const meta = ACCOUNT_META[mode];
        const acc = accounts[mode];
        const isActive = activeAccount === mode;
        const signalCount = todaySignalsByMode[mode] || 0;

        const retPct = Number(acc?.total_return_pct ?? 0);
        const openCount = acc?.open_count ?? (mode === 'ETF_DCA'
          ? (acc?.plans || []).filter((p) => p.status === 'ACTIVE').length
          : (acc?.open_positions || []).length);
        const maxPositions = acc?.max_positions ?? meta.defaultMaxPositions;
        const isEtf = mode === 'ETF_DCA';
        const equityOrInvested = isEtf
          ? Number(acc?.total_invested ?? acc?.market_value ?? 0)
          : Number(acc?.total_equity ?? acc?.initial_capital ?? meta.defaultCapital);
        const exitRule = acc?.exit_rule_summary || meta.defaultExitRule;
        const xirrPct = acc?.xirr_pct;

        return (
          <button
            key={mode}
            type="button"
            onClick={() => onSelectAccount(mode)}
            className={`text-left p-3 rounded-xl border transition-all cursor-pointer relative ${
              isActive
                ? `${meta.activeCardClass} shadow-lg`
                : 'border-slate-800 bg-slate-900/80 hover:bg-slate-900 hover:border-slate-700'
            }`}
          >
            {/* Top row: Label + Signal Dot + Slot usage */}
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 min-w-0">
                <span className="text-xs font-bold text-slate-100 truncate">
                  {acc?.label || meta.label}
                </span>
                {signalCount > 0 && (
                  <span
                    className="inline-flex items-center gap-1 px-1.5 py-0.2 rounded-full bg-rose-500/20 border border-rose-500/40 text-rose-300 text-[9px] font-bold shrink-0"
                    title={`今日新增 ${signalCount} 笔镜像调仓信号`}
                  >
                    <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" />
                    {signalCount}信号
                  </span>
                )}
              </div>
              <span
                className={`text-[10px] font-mono px-1.5 py-0.5 rounded border shrink-0 ${
                  openCount >= maxPositions
                    ? 'bg-amber-500/15 text-amber-300 border-amber-500/40'
                    : 'bg-slate-950/80 text-slate-300 border-slate-700'
                }`}
                title={isEtf ? '运行中计划 / 建议上限' : '在持仓位 / 槽位上限'}
              >
                {openCount}/{maxPositions}
              </span>
            </div>

            {/* Middle row: Return % + Equity/Invested */}
            <div className="mt-2 flex items-baseline justify-between gap-2 font-mono">
              <div className="flex items-baseline gap-1.5">
                <span
                  className={`text-base font-bold ${
                    retPct >= 0 ? 'text-rose-400' : 'text-emerald-400'
                  }`}
                >
                  {fmtSignedPct(retPct)}
                </span>
                {isEtf && xirrPct !== null && xirrPct !== undefined && Number.isFinite(Number(xirrPct)) && (
                  <span className="text-[10px] px-1 py-0.2 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                    XIRR {fmtSignedPct(xirrPct, 1)}
                  </span>
                )}
              </div>
              <div className="text-right">
                <div className="text-[11px] text-slate-200 font-semibold">
                  ¥{fmtMoney(equityOrInvested, 0)}
                </div>
                <div className="text-[9px] text-slate-500 font-sans">
                  {isEtf ? '累计投入' : '账户权益'}
                </div>
              </div>
            </div>

            {/* Bottom row: Exit rule summary pill */}
            <div className="mt-2 pt-1.5 border-t border-slate-800/70 flex items-center justify-between gap-1.5">
              <span
                className="text-[10px] text-slate-400 truncate"
                title={exitRule}
              >
                {exitRule}
              </span>
              {isActive && (
                <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${meta.dotClass}`} />
              )}
            </div>
          </button>
        );
      })}
    </div>
  );
};
